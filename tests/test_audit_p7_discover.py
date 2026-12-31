"""AUDIT-P7 item 5: Discover sends its shell at once; the search runs in a bounded worker that coalesces
identical searches; the page script polls a job endpoint and keeps prior results on screen while a new search
runs."""

import json
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from audiobind import catalog, discover, series, web
from audiobind.state import State

try:
    from discoverpage import wait_for
    from live import LiveServerCase
    from test_manual_outcome import function_source
except ImportError:
    from tests.discoverpage import wait_for
    from tests.live import LiveServerCase
    from tests.test_manual_outcome import function_source


def ok_result(title="", author=""):
    return {"ok": True, "error": "", "title": title, "author": author, "results": []}


class Blocker:
    """A stand-in for discover.search that holds every call until released, and counts what ran at once."""

    def __init__(self):
        self.release = threading.Event()
        self.calls = []
        self.running = 0
        self.peak = 0
        self.lock = threading.Lock()

    def __call__(self, state, title="", author="", narrator="", limit=50):
        with self.lock:
            self.calls.append((title, author))
            self.running += 1
            self.peak = max(self.peak, self.running)
        try:
            self.release.wait(10)
        finally:
            with self.lock:
                self.running -= 1
        return ok_result(title, author)


class JobsCase(LiveServerCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(series.REFRESHER, "schedule", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.jobs = discover.SearchJobs(workers=2, pending_max=4)
        self.addCleanup(lambda: self.jobs._pool and self.jobs._pool.shutdown(wait=False, cancel_futures=True))

    def spin(self, test, seconds=5.0):
        end = time.monotonic() + seconds
        while not test():
            if time.monotonic() > end:
                raise AssertionError("timed out waiting for the workers")
            time.sleep(0.005)


class ThePageIsOnlyAShell(JobsCase):
    def test_a_search_url_answers_without_touching_the_catalog(self):
        with mock.patch.object(catalog, "query", side_effect=AssertionError("the page searched")) as query, \
                mock.patch.object(discover, "search", side_effect=AssertionError("the page searched")):
            status, body = self.request("/discover?title=hail+mary&author=weir", raw=True)
            page = web.render_discover(self.state, "search", "hail mary", "weir")
        self.assertEqual(status, 200)
        query.assert_not_called()
        html = body.decode()
        self.assertIn('id="ab-disc-live"', html)
        self.assertIn('data-title="hail mary" data-author="weir"', html)
        self.assertIn('data-job="/api/discover/job"', html)
        self.assertIn("Searching the Audible catalog", html)
        self.assertIn('name="title"', html)
        self.assertNotIn('class="ab-disc-row"', html)
        self.assertEqual(page.count('id="ab-disc-live"'), 1)

    def test_a_page_with_no_query_has_no_live_area(self):
        page = web.render_discover(self.state, "search")
        self.assertNotIn("ab-disc-live", page)
        self.assertIn('name="title"', page)

    def test_the_query_is_escaped_in_the_shell(self):
        page = web.render_discover(self.state, "search", '"><script>x</script>', "a&b")
        self.assertNotIn("<script>x", page)
        self.assertIn("&quot;&gt;&lt;script&gt;x", page)


class TheWorkerCoalescesAndIsBounded(JobsCase):
    def test_identical_searches_share_one_job_and_one_catalog_call(self):
        block = Blocker()
        with mock.patch.object(discover, "search", block):
            first = self.jobs.start(self.state, "Project Hail Mary", "Weir")
            again = self.jobs.start(self.state, "  project   hail mary ", "WEIR")
            self.assertIs(first, again)
            self.spin(lambda: len(block.calls) == 1)
            third = self.jobs.start(self.state, "project hail mary", "weir")
            self.assertIs(first, third)
            block.release.set()
            snap = wait_for(self.jobs, first)
            self.assertEqual(snap["state"], "done")
            # finished a moment ago: still the same job, still no second call
            self.assertIs(self.jobs.start(self.state, "project hail mary", "weir"), first)
        self.assertEqual(len(block.calls), 1)
        self.assertEqual(self.jobs.started, 1)

    def test_retry_after_a_finish_is_a_new_search(self):
        block = Blocker()
        block.release.set()
        with mock.patch.object(discover, "search", block):
            first = self.jobs.start(self.state, "dune", "")
            wait_for(self.jobs, first)
            second = self.jobs.start(self.state, "dune", "", fresh=True)
            wait_for(self.jobs, second)
        self.assertIsNot(first, second)
        self.assertEqual(len(block.calls), 2)

    def test_a_finished_search_is_joined_only_briefly(self):
        now = [100.0]
        jobs = discover.SearchJobs(workers=1, pending_max=4, clock=lambda: now[0])
        self.addCleanup(lambda: jobs._pool and jobs._pool.shutdown(wait=False))
        block = Blocker()
        block.release.set()
        with mock.patch.object(discover, "search", block):
            first = jobs.start(self.state, "dune", "")
            wait_for(jobs, first)
            now[0] += discover.JOB_JOIN_SECONDS - 1
            self.assertIs(jobs.start(self.state, "dune", ""), first)
            now[0] += 2
            second = jobs.start(self.state, "dune", "")
            wait_for(jobs, second)
        self.assertIsNot(first, second)

    def test_different_searches_never_run_more_than_the_workers_at_once(self):
        block = Blocker()
        with mock.patch.object(discover, "search", block):
            jobs = [self.jobs.start(self.state, f"book {n}", "") for n in range(4)]
            self.spin(lambda: len(block.calls) == 2)
            time.sleep(0.05)  # a third would have started by now if the pool were not bounded
            self.assertEqual(len(block.calls), 2)
            self.assertEqual(block.peak, 2)
            self.assertEqual([self.jobs.snapshot(j)["state"] for j in jobs], ["running"] * 4)
            block.release.set()
            states = [wait_for(self.jobs, j)["state"] for j in jobs]
        self.assertEqual(states, ["done"] * 4)
        self.assertEqual(block.peak, 2)

    def test_searches_past_the_pending_cap_are_refused_at_once(self):
        block = Blocker()
        with mock.patch.object(discover, "search", block):
            jobs = [self.jobs.start(self.state, f"book {n}", "") for n in range(7)]
            snaps = [self.jobs.snapshot(j) for j in jobs]
            running = [s for s in snaps if s["state"] == "running"]
            refused = [s for s in snaps if s["state"] == "error"]
            self.assertEqual(len(running), 4)
            self.assertEqual(len(refused), 3)
            self.assertIn("busy", refused[0]["result"]["error"])
            block.release.set()
            for job in jobs:
                wait_for(self.jobs, job)
        self.assertEqual(self.jobs.started, 4)

    def test_a_search_that_raises_ends_the_job_as_an_error(self):
        with mock.patch.object(discover, "search", side_effect=RuntimeError("boom")), \
                self.assertLogs("audiobind", level="ERROR"):
            job = self.jobs.start(self.state, "dune", "")
            snap = wait_for(self.jobs, job)
        self.assertEqual(snap["state"], "error")
        self.assertIn("try again", snap["result"]["error"])

    def test_a_search_that_takes_too_long_is_reported_as_timed_out_and_can_be_retried(self):
        now = [0.0]
        jobs = discover.SearchJobs(workers=1, pending_max=4, clock=lambda: now[0])
        self.addCleanup(lambda: jobs._pool and jobs._pool.shutdown(wait=False, cancel_futures=True))
        block = Blocker()
        with mock.patch.object(discover, "search", block):
            slow = jobs.start(self.state, "dune", "")
            self.spin(lambda: len(block.calls) == 1)
            now[0] += discover.JOB_TIMEOUT_SECONDS + 1
            self.assertEqual(jobs.snapshot(slow)["state"], "timeout")
            retry = jobs.start(self.state, "dune", "", fresh=True)
            self.assertIsNot(retry, slow)
            block.release.set()
            wait_for(jobs, retry)

    def test_finished_jobs_are_dropped_after_a_while(self):
        now = [0.0]
        jobs = discover.SearchJobs(workers=1, pending_max=4, clock=lambda: now[0])
        self.addCleanup(lambda: jobs._pool and jobs._pool.shutdown(wait=False))
        block = Blocker()
        block.release.set()
        with mock.patch.object(discover, "search", block):
            job = jobs.start(self.state, "dune", "")
            wait_for(jobs, job)
            self.assertIs(jobs.get(job.id), job)
            now[0] += discover.JOB_KEEP_SECONDS + 1
            jobs.start(self.state, "something else", "")
        self.assertIsNone(jobs.get(job.id))


class TheJobEndpoint(JobsCase):
    def setUp(self):
        super().setUp()
        self.block = Blocker()
        patcher = mock.patch.object(discover, "search", self.block)
        patcher.start()
        self.addCleanup(patcher.stop)
        saved = discover.JOBS
        discover.JOBS = self.jobs
        self.addCleanup(setattr, discover, "JOBS", saved)

    def test_start_then_poll_until_done(self):
        status, job = self.request("/api/discover/job?title=weir&author=")
        self.assertEqual((status, job["state"]), (200, "running"))
        self.assertNotIn("html", job)
        joined = self.request("/api/discover/job?title=WEIR")[1]
        self.assertEqual(joined["id"], job["id"])  # joined, not repeated
        self.block.release.set()
        self.spin(lambda: self.request("/api/discover/job?id=" + job["id"])[1]["state"] == "done")
        status, done = self.request("/api/discover/job?id=" + job["id"])
        self.assertEqual(done["count"], 0)
        self.assertIn("Nothing in the Audible catalog", done["html"])
        self.assertEqual(len(self.block.calls), 1)

    def test_an_empty_query_an_unknown_id_and_a_stranger(self):
        status, body = self.request("/api/discover/job?title=&author=")
        self.assertEqual(status, 400)
        self.assertIn("Type a title", body["error"])
        status, body = self.request("/api/discover/job?id=nope")
        self.assertEqual((status, body["state"]), (404, "gone"))
        with self.assertRaises(urllib.error.HTTPError) as refused:
            urllib.request.build_opener().open(self.base + "/api/discover/job?title=weir", timeout=10)
        self.assertEqual(refused.exception.code, 401)
        refused.exception.close()
        self.assertEqual(self.block.calls, [])

    def test_a_failed_search_is_an_error_state_with_its_message(self):
        with mock.patch.object(discover, "search", return_value={
                "ok": False, "error": "The Audible catalog could not be reached - try again in a minute.",
                "title": "x", "author": "", "results": []}):
            status, job = self.request("/api/discover/job?title=x")
            self.spin(lambda: self.request("/api/discover/job?id=" + job["id"])[1]["state"] != "running")
            status, done = self.request("/api/discover/job?id=" + job["id"])
        self.assertEqual(done["state"], "error")
        self.assertIn("could not be reached", done["error"])

    def test_the_synchronous_api_is_unchanged(self):
        self.block.release.set()
        status, body = self.request("/api/discover/search?title=weir")
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 0)
        self.assertEqual(set(body), {"ok", "error", "title", "author", "results", "count"})
        self.assertEqual(self.jobs.started, 1)  # F11: it ran as a job in the pool

    def test_the_synchronous_api_joins_the_running_job(self):
        # F11: the legacy route used to call the catalog itself, so this was a second catalog request
        status, job = self.request("/api/discover/job?title=weir")
        self.spin(lambda: len(self.block.calls) == 1)
        answer = {}
        thread = threading.Thread(
            target=lambda: answer.update(r=self.request("/api/discover/search?title=WEIR")))
        thread.start()
        time.sleep(0.05)
        self.assertTrue(thread.is_alive())  # waiting on the job, not answering early
        self.block.release.set()
        thread.join(10)
        status, body = answer["r"]
        self.assertEqual((status, body["ok"]), (200, True))
        self.assertEqual(len(self.block.calls), 1)
        self.assertEqual(self.jobs.started, 1)

    def test_the_synchronous_api_is_refused_when_the_pool_is_full(self):
        held = [self.jobs.start(self.state, f"book {n}", "") for n in range(4)]  # pending_max=4
        self.spin(lambda: len(self.block.calls) == 2)
        status, body = self.request("/api/discover/search?title=weir")
        self.assertEqual(status, 503)
        self.assertFalse(body["ok"])
        self.assertIn("busy", body["error"])
        self.assertEqual((body["count"], body["results"]), (0, []))
        self.block.release.set()
        for job in held:
            wait_for(self.jobs, job)
        self.assertNotIn(("weir", ""), self.block.calls)

    def test_the_synchronous_api_times_out_like_the_job(self):
        with mock.patch.object(discover, "JOB_TIMEOUT_SECONDS", 0.2):
            status, body = self.request("/api/discover/search?title=weir")
        self.assertEqual(status, 504)
        self.assertFalse(body["ok"])
        self.assertIn("too long", body["error"])
        self.assertEqual(body["title"], "weir")
        self.block.release.set()

    def test_the_synchronous_api_with_no_query_starts_no_job(self):
        status, body = self.request("/api/discover/search?title=&author=")
        self.assertEqual((status, body["ok"], body["count"]), (200, True, 0))
        self.assertEqual(self.jobs.started, 0)
        self.assertEqual(self.block.calls, [])


HARNESS = """
const requests = [];
const waiters = [];
function fetch(url) {
  requests.push(url);
  return new Promise((res, rej) => waiters.push({url, res, rej}));
}
const say = (i, body, status) => waiters[i].res({status: status || 200, json: () => Promise.resolve(body)});
const realSetTimeout = setTimeout;
const tick = () => new Promise(r => realSetTimeout(r, 10));
setTimeout = (fn, ms) => realSetTimeout(fn, 0);
let now = 1000;
Date.now = () => now;
function node(name) {
  const e = {name, dataset: {}, classes: new Set(), attrs: {}, children: [], _text: '', _html: '',
    classList: {add: c => e.classes.add(c), remove: c => e.classes.delete(c),
                contains: c => e.classes.has(c)},
    setAttribute(k, v) { e.attrs[k] = String(v); }, removeAttribute(k) { delete e.attrs[k]; },
    appendChild(c) { e.children.push(c); return c; },
    set textContent(v) { e._text = v; e.children = []; }, get textContent() { return e._text; },
    set innerHTML(v) { e._html = v; e.writes = (e.writes || 0) + 1; },
    get innerHTML() { return e._html; },
    get childNodes() { return e._html ? [1] : []; }};
  return e;
}
const live = node('live'); live.dataset.job = '/api/discover/job';
const results = node('results'); results.attrs['aria-busy'] = 'true';
const line = node('line');
const document = {getElementById: id => ({'ab-disc-live': live, 'ab-disc-results': results,
                                          'ab-disc-state': line})[id] || null,
                  createElement: tag => node(tag), createTextNode: t => ({text: t})};
const location = {href: ''};
%s
"""


class ThePageScript(JobsCase):
    def run_harness(self, body: str) -> dict:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        source = "\n".join(function_source(web.DISCOVER_SCRIPT, name) for name in ("abDiscSay", "abDiscRun"))
        prelude = "const AB_DISC_DEADLINE_MS = 60000;\nlet abDiscSeq = 0;\n"
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "discover.js"
            js.write_text(HARNESS % (prelude + source) + "\n(async () => {\n" + body + "\n})();\n",
                          encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_a_search_polls_until_done_then_shows_the_results(self):
        out = self.run_harness("""
abDiscRun('hail mary', 'weir', '', false);
await tick();
say(0, {id: 'j1', state: 'running'});
await tick(); await tick();
const mid = {busy: results.attrs['aria-busy'], html: results.innerHTML, text: line.textContent};
say(1, {id: 'j1', state: 'done', html: '<section>5 results</section>', count: 5});
await tick(); await tick();
console.log(JSON.stringify({requests, mid, html: results.innerHTML, busy: results.attrs['aria-busy'] || null,
                            text: line.textContent, stale: results.classes.has('ab-disc-stale')}));
""")
        self.assertEqual(out["requests"], ["/api/discover/job?title=hail+mary&author=weir",
                                           "/api/discover/job?id=j1"])
        self.assertEqual(out["mid"], {"busy": "true", "html": "", "text": "Searching the Audible catalog…"})
        self.assertEqual(out["html"], "<section>5 results</section>")
        self.assertIsNone(out["busy"])
        self.assertEqual(out["text"], "")
        self.assertFalse(out["stale"])

    def test_prior_results_stay_while_a_new_search_runs(self):
        out = self.run_harness("""
results.innerHTML = '<section>old results</section>';
abDiscRun('dune', '', '', false);
await tick();
say(0, {id: 'j2', state: 'running'});
await tick(); await tick();
const mid = {html: results.innerHTML, stale: results.classes.has('ab-disc-stale')};
say(1, {id: 'j2', state: 'done', html: '<section>new results</section>'});
await tick(); await tick();
console.log(JSON.stringify({mid, html: results.innerHTML, stale: results.classes.has('ab-disc-stale'),
                            writes: results.writes}));
""")
        self.assertEqual(out["mid"], {"html": "<section>old results</section>", "stale": True})
        self.assertEqual(out["html"], "<section>new results</section>")
        self.assertFalse(out["stale"])
        self.assertEqual(out["writes"], 2)  # the seed and the answer: nothing cleared it in between

    def test_a_failure_says_so_with_retry_and_keeps_the_prior_results(self):
        out = self.run_harness("""
results.innerHTML = '<section>old results</section>';
abDiscRun('dune', '', '', false);
await tick();
say(0, {id: 'j3', state: 'error',
        error: 'The Audible catalog could not be reached - try again in a minute.'});
await tick(); await tick();
const retry = line.children.find(c => c.name === 'button');
const shown = {text: line.textContent, html: results.innerHTML, hasRetry: !!retry,
               stale: results.classes.has('ab-disc-stale')};
retry.onclick();
await tick();
console.log(JSON.stringify({shown, requests}));
""")
        self.assertIn("could not be reached", out["shown"]["text"])
        self.assertEqual(out["shown"]["html"], "<section>old results</section>")
        self.assertTrue(out["shown"]["hasRetry"])
        self.assertFalse(out["shown"]["stale"])
        self.assertEqual(out["requests"][-1], "/api/discover/job?title=dune&author=&retry=1")

    def test_a_search_that_never_finishes_times_out_with_retry(self):
        out = self.run_harness("""
abDiscRun('dune', '', '', false);
await tick();
say(0, {id: 'j4', state: 'running'});
await tick(); await tick();
now += 61000;
say(1, {id: 'j4', state: 'running'});
await tick(); await tick();
console.log(JSON.stringify({text: line.textContent, retry: line.children.some(c => c.name === 'button'),
                            requests: requests.length}));
""")
        self.assertIn("taking too long", out["text"])
        self.assertTrue(out["retry"])
        self.assertEqual(out["requests"], 2)  # it stopped asking

    def test_a_server_timeout_state_and_a_dead_connection_both_end_in_retry(self):
        out = self.run_harness("""
abDiscRun('a', '', '', false);
await tick();
say(0, {id: 'j5', state: 'timeout'});
await tick(); await tick();
const timeout = line.textContent;
abDiscRun('b', '', '', false);
await tick();
waiters[1].rej(new Error('network down'));
await tick(); await tick();
console.log(JSON.stringify({timeout, down: line.textContent,
                            retry: line.children.some(c => c.name === 'button')}));
""")
        self.assertIn("taking too long", out["timeout"])
        self.assertIn("Could not reach Audiobind", out["down"])
        self.assertTrue(out["retry"])

    def test_a_later_poll_that_fails_ends_in_retry_not_stuck_busy(self):
        # 2026-12-28-web-6: only the first request had a catch; a poll from the timer that rejected (network
        # down, or a 503 whose body is not JSON) left the results dimmed, "Searching" up, and no Retry.
        out = self.run_harness("""
const ends = {};
for (const [name, lose] of [
    ['network', i => waiters[i].rej(new TypeError('Failed to fetch'))],
    ['not_json', i => waiters[i].res({status: 503,
                                      json: () => Promise.reject(new SyntaxError('bad json'))})]]) {
  results.innerHTML = '<section>old results</section>';
  const first = requests.length;
  abDiscRun('dune', '', '', false);
  await tick();
  say(first, {id: 'j9', state: 'running'});
  await tick(); await tick();
  lose(first + 1);
  await tick(); await tick();
  ends[name] = {text: line.textContent, retry: line.children.some(c => c.name === 'button'),
                busy: results.attrs['aria-busy'] || null, stale: results.classes.has('ab-disc-stale'),
                html: results.innerHTML, polls: requests.length - first};
}
// a later poll of a search the user moved on from says nothing over the current one
abDiscRun('old', '', '', false);
await tick();
const old = requests.length - 1;
say(old, {id: 'j10', state: 'running'});
await tick(); await tick();
abDiscRun('new', '', '', false);
await tick();
waiters[old + 1].rej(new TypeError('Failed to fetch'));
await tick(); await tick();
ends.moved_on = {text: line.textContent, busy: results.attrs['aria-busy'] || null};
console.log(JSON.stringify(ends));
""")
        for name in ("network", "not_json"):
            with self.subTest(name):
                end = out[name]
                self.assertEqual(end["polls"], 2)
                self.assertIn("Could not reach Audiobind", end["text"])
                self.assertTrue(end["retry"])
                self.assertIsNone(end["busy"])
                self.assertFalse(end["stale"])
                self.assertEqual(end["html"], "<section>old results</section>")
        self.assertEqual(out["moved_on"], {"text": "Searching the Audible catalog…", "busy": "true"})

    def test_an_answer_for_a_search_you_moved_on_from_is_dropped(self):
        out = self.run_harness("""
abDiscRun('first', '', '', false);
await tick();
abDiscRun('second', '', '', false);
await tick();
say(1, {id: 'b', state: 'done', html: '<section>second</section>'});
await tick(); await tick();
say(0, {id: 'a', state: 'done', html: '<section>first</section>'});
await tick(); await tick();
console.log(JSON.stringify({html: results.innerHTML, requests}));
""")
        self.assertEqual(out["html"], "<section>second</section>")

    def test_a_signed_out_answer_goes_to_the_login_page(self):
        out = self.run_harness("""
abDiscRun('a', '', '', false);
await tick();
say(0, {}, 401);
await tick(); await tick();
console.log(JSON.stringify({href: location.href}));
""")
        self.assertEqual(out["href"], "/login")


class TheFormStaysAPlainForm(JobsCase):
    def test_the_form_still_submits_by_get_to_discover_and_the_script_only_intercepts_a_live_page(self):
        page = web.render_discover(self.state, "search", "dune", "")
        self.assertIn('<form class="ab-disc-form" method="get" action="/discover" role="search">', page)
        script = web.DISCOVER_SCRIPT
        handler = script[script.index("document.addEventListener('submit'"):]
        handler = handler[:handler.index("window.addEventListener('popstate'")]
        self.assertIn("if (!document.getElementById('ab-disc-live')) return;", handler)
        self.assertIn("history.pushState", handler)
        self.assertIn("ev.preventDefault();", handler)
        self.assertTrue(State)  # the shell is built from the same state the library page uses

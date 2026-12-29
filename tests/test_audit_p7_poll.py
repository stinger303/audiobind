"""AUDIT-P7 item 4: status polls do not overlap, stop while the tab is hidden, back off while idle or
failing, and patch in place - a reload happens only when rows have to change."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from audiobind import web

try:
    from test_manual_outcome import function_source
except ImportError:
    from tests.test_manual_outcome import function_source

#: a virtual clock: timers fire in order as time is advanced, microtasks flushed between them
CLOCK = """
let now = 0, nextId = 1;
const timers = new Map();
function setTimeout(fn, ms) { const id = nextId++; timers.set(id, {at: now + (ms || 0), fn}); return id; }
function clearTimeout(id) { timers.delete(id); }
const flush = () => new Promise(r => setImmediate(r));
async function advance(ms) {
  const end = now + ms;
  for (;;) {
    await flush();
    let best = null;
    for (const [id, t] of timers) if (t.at <= end && (!best || t.at < best.t.at)) best = {id, t};
    if (!best) break;
    timers.delete(best.id);
    now = Math.max(now, best.t.at);
    best.t.fn();
  }
  now = end;
  await flush();
}
const listeners = {};
const document = {hidden: false, addEventListener(type, fn) {
  (listeners[type] = listeners[type] || []).push(fn);
}};
function visibility(hidden) {
  document.hidden = hidden;
  (listeners.visibilitychange || []).forEach(fn => fn());
}
"""


def node_run(body: str) -> dict:
    node = shutil.which("node")
    assert node, "node is required to run the page-script tests"
    # P8: a third failed poll raises the stale notice (tested in test_audit_p8_ux); here it is a stub
    stale = "const AB_STALE_AFTER = 3;\nfunction abStaleShow() {}\nfunction abStaleClear() {}\n"
    source = stale + function_source(web.NAV_SCRIPT, "abPollStart")
    with tempfile.TemporaryDirectory() as tmp:
        js = Path(tmp) / "poll.js"
        js.write_text(CLOCK + source + "\n(async () => {\n" + body + "\n})();\n", encoding="utf-8")
        proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


class PollSchedulerTests(unittest.TestCase):
    def test_a_slow_answer_is_never_overlapped(self):
        # every poll takes 7 s to answer, base interval 2 s: a setInterval would have 3-4 in flight
        out = node_run("""
let open = 0, most = 0, starts = [];
const run = () => { open++; most = Math.max(most, open); starts.push(now);
  return new Promise(res => setTimeout(() => { open--; res('active'); }, 7000)); };
abPollStart(run, 2000);
await advance(60000);
console.log(JSON.stringify({most, starts: starts.slice(0, 4)}));
""")
        self.assertEqual(out["most"], 1)
        # the next poll starts one base interval after the previous one SETTLED (2 s wait + 7 s answer)
        self.assertEqual(out["starts"], [2000, 11000, 20000, 29000])

    def test_nothing_is_polled_while_the_tab_is_hidden_and_it_resumes_at_once(self):
        out = node_run("""
let polls = 0;
abPollStart(() => { polls++; return 'active'; }, 2000);
await advance(4500);
const before = polls;
visibility(true);
await advance(10 * 60 * 1000);
const whileHidden = polls;
visibility(false);
await advance(1);
console.log(JSON.stringify({before, whileHidden, resumed: polls}));
""")
        self.assertEqual(out["before"], 2)
        self.assertEqual(out["whileHidden"], 2, "polled while hidden")
        self.assertEqual(out["resumed"], 3, "did not poll on becoming visible")

    def test_an_answer_that_lands_while_hidden_does_not_rearm(self):
        out = node_run("""
let polls = 0;
abPollStart(() => { polls++; return new Promise(res => setTimeout(() => res('active'), 5000)); }, 2000);
await advance(3000);       // first poll started at 2 s, still waiting
visibility(true);
await advance(60000);      // it settles while hidden
console.log(JSON.stringify({polls}));
""")
        self.assertEqual(out["polls"], 1)

    def test_an_idle_page_backs_off_to_30_seconds(self):
        out = node_run("""
const starts = [];
abPollStart(() => { starts.push(now); return 'idle'; }, 2000);
await advance(300000);
const gaps = starts.slice(1).map((t, i) => t - starts[i]);
console.log(JSON.stringify({polls: starts.length, gaps: gaps.slice(0, 7), last: gaps[gaps.length - 1]}));
""")
        self.assertEqual(out["gaps"][:6], [4000, 8000, 16000, 30000, 30000, 30000])
        self.assertEqual(out["last"], 30000)
        # setInterval(tick, 2000) is 150 polls in 300 s
        self.assertEqual(out["polls"], 13, out)

    def test_a_dead_connection_does_not_keep_hammering(self):
        out = node_run("""
const starts = [];
abPollStart(() => { starts.push(now); return Promise.reject(new Error('down')); }, 2000);
await advance(300000);
const gaps = starts.slice(1).map((t, i) => t - starts[i]);
console.log(JSON.stringify({polls: starts.length, gaps: gaps.slice(0, 6), min: Math.min(...gaps.slice(4))}));
""")
        self.assertEqual(out["gaps"], [4000, 8000, 16000, 30000, 30000, 30000])
        self.assertGreaterEqual(out["min"], 30000)
        self.assertEqual(out["polls"], 13, out)

    def test_activity_and_recovery_go_back_to_the_base_interval(self):
        out = node_run("""
const answers = ['idle', 'idle', 'idle', 'active', 'active'];
const starts = [];
let n = 0;
abPollStart(() => { starts.push(now); return answers[Math.min(n++, answers.length - 1)]; }, 2000);
await advance(40000);
const gaps = starts.slice(1).map((t, i) => t - starts[i]);
// failures, then an answer
const again = [];
let m = 0;
abPollStart(() => { again.push(now); return ++m < 4 ? Promise.reject(new Error('x')) : 'active'; }, 2000);
await advance(120000);
const g2 = again.slice(1).map((t, i) => t - again[i]);
console.log(JSON.stringify({gaps: gaps.slice(0, 6), recovered: g2.slice(0, 6)}));
""")
        self.assertEqual(out["gaps"][:6], [4000, 8000, 16000, 2000, 2000, 2000])
        self.assertEqual(out["recovered"][:6], [4000, 8000, 16000, 2000, 2000, 2000])


TICK = """
let reloads = 0, busy = false, lastCounts = null, calls = 0;
const els = {};
const document = {getElementById: id => els[id] || null};
const window = {};
const location = {href: ''};
let answers = [];
function fetch(url, init) {
  calls++;
  return Promise.resolve(answers[Math.min(calls - 1, answers.length - 1)]);
}
function abScanFinishedToast() {}
function abMarkEncoding() {}
const seen = {scanUI: 0, idle: 0, bar: 0};
function abScanUI() { seen.scanUI++; }
function abScanIdle() { seen.idle++; }
function abQBar() { seen.bar++; }
function abBusy() { return busy; }
function abReloadKeepPlace() { reloads++; }
%s
const ok = body => ({ok: true, status: 200, json: () => Promise.resolve(body)});
const BASE = {counts: {review: 2}, running: false, rev: 'r1', scan: {scanning: false}, waiting: [],
              rail: {total: 5, attention: 2}};
"""


class TickTests(unittest.TestCase):
    def run_tick(self, body: str) -> dict:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        names = ("abAuthed", "abPatchRail", "abCtlSig", "abWatchState", "tick")
        parts = [function_source(web.SCRIPT, name) for name in names]
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "tick.js"
            js.write_text((TICK % "\n".join(parts)) + "\n(async () => {\n" + body + "\n})();\n",
                          encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_a_scan_patches_the_rail_in_place_and_reloads_nothing(self):
        out = self.run_tick("""
els['ab-rail-total'] = {textContent: '5'};
const parent = {classList: {toggle(name, on) { parent.alert = on; }}};
els['ab-rail-attention'] = {textContent: '2', parentElement: parent};
const scanning = {...BASE, scan: {scanning: true, done: 1, total: 9}};
answers = [ok(BASE), ok({...scanning, rev: 'r2', rail: {total: 6, attention: 0}})];
await tick();
const first = await tick();
console.log(JSON.stringify({reloads, first, total: els['ab-rail-total'].textContent,
  attention: els['ab-rail-attention'].textContent, alert: parent.alert}));
""")
        self.assertEqual(out["reloads"], 0, "a scan in progress reloaded the page")
        self.assertEqual(out["first"], "active")
        self.assertEqual((out["total"], out["attention"], out["alert"]), ("6", "0", False))

    def test_new_rows_reload_once_and_only_once(self):
        out = self.run_tick("""
answers = [ok(BASE), ok({...BASE, rev: 'r2'})];
await tick();
const result = await tick();
console.log(JSON.stringify({reloads, result}));
""")
        self.assertEqual(out, {"reloads": 1, "result": "active"})

    def test_a_change_before_the_first_poll_is_not_swallowed_as_the_baseline(self):
        # ux-10: the page was built at r1; a conversion finished (r2) while the tab was hidden / a book
        # window was open, so the first poll sees r2. It used to become the baseline and the page showed
        # the old status until something else changed. Now it is pending until the page reloads.
        out = self.run_tick("""
window.AB_REV = 'r1';
answers = [ok({...BASE, rev: 'r2'})];
busy = true;
const first = await tick();
const whileOpen = reloads;
busy = false;
const later = [await tick(), await tick()];
console.log(JSON.stringify({first, whileOpen, reloads: reloads > 0, later}));
""")
        self.assertEqual(out, {"first": "active", "whileOpen": 0, "reloads": True,
                               "later": ["active", "active"]})

    def test_a_first_poll_matching_the_page_is_the_baseline(self):
        out = self.run_tick("""
window.AB_REV = 'r1';
answers = [ok(BASE)];
const results = [await tick(), await tick()];
console.log(JSON.stringify({reloads, results}));
""")
        self.assertEqual(out, {"reloads": 0, "results": ["idle", "idle"]})

    def test_a_conversion_that_ends_behind_the_book_window_reloads_when_it_closes(self):
        # the scenario the review described: the change lands while the window is open
        out = self.run_tick("""
window.AB_REV = 'r1';
answers = [ok({...BASE, running: 'A/1'}), ok({...BASE, rev: 'r2'})];
await tick();
busy = true;
await tick();
const whileOpen = reloads;
busy = false;
await tick();
console.log(JSON.stringify({whileOpen, after: reloads}));
""")
        self.assertEqual(out, {"whileOpen": 0, "after": 1})

    def test_a_queue_entry_that_ended_before_the_first_poll_is_not_the_baseline(self):
        # 2026-12-26-web-6: the page drew a waiting strip for A/1 (no ab-qfill) and hid its row; the entry
        # left the queue before the first poll without moving the revision. The empty queue used to become
        # the baseline, so the strip stayed and the book stayed hidden. Now the page reloads.
        out = self.run_tick("""
window.AB_REV = 'r1';
window.AB_CTL = {running: false, current_unit: '', queue: {units: ['A/1']}, waiting: [{unit: 'A/1'}]};
answers = [ok({...BASE, current_unit: '', queue: {units: [], count: 0}})];
const first = await tick();
console.log(JSON.stringify({first, reloads}));
""")
        self.assertEqual(out, {"first": "active", "reloads": 1})

    def test_an_encode_that_ended_before_the_first_poll_is_not_the_baseline(self):
        # the same with the book that was encoding when the page was built: running is part of the baseline
        out = self.run_tick("""
window.AB_REV = 'r1';
window.AB_CTL = {running: true, current_unit: 'A/1', queue: {units: []}, waiting: []};
answers = [ok({...BASE, current_unit: '', queue: {units: [], count: 0}})];
busy = true;
const first = await tick();
const whileOpen = reloads;
busy = false;
await tick();
console.log(JSON.stringify({first, whileOpen, after: reloads}));
""")
        self.assertEqual(out, {"first": "active", "whileOpen": 0, "after": 1})

    def test_a_first_poll_matching_the_drawn_strip_is_the_baseline(self):
        out = self.run_tick("""
window.AB_REV = 'r1';
window.AB_CTL = {running: false, current_unit: '', queue: {units: ['A/1']}, waiting: [{unit: 'A/1'}]};
const same = {...BASE, current_unit: '', queue: {units: ['A/1'], count: 1},
              waiting: [{unit: 'A/1', action: 'convert', position: 1}]};
answers = [ok(same)];
const results = [await tick(), await tick()];
console.log(JSON.stringify({reloads, results}));
""")
        self.assertEqual(out, {"reloads": 0, "results": ["active", "active"]})

    def test_the_page_draws_its_strip_rows_and_baseline_from_one_control_reading(self):
        from unittest import mock

        from audiobind.state import State, UnitState

        calls = []
        real = web.CONTROL.queue_snapshot

        def counted():
            calls.append(1)
            return real()

        with tempfile.TemporaryDirectory() as tmp:
            state = State(Path(tmp))
            web.CONTROL.enqueue("A/1")
            try:
                state.save(UnitState(path="A/0", status="review"))
                state.save(UnitState(path="A/1", status="review", title="Queued Book"))
                with mock.patch.object(web.CONTROL, "queue_snapshot", counted):
                    page = web.render(state, "all")
            finally:
                web.CONTROL.dequeue("A/1")
                state.close()
        data = json.loads(page.split('id="ab-data">', 1)[1].split("</script>", 1)[0])
        self.assertEqual(data["AB_CTL"], {"running": False, "current_unit": "", "queue": {"units": ["A/1"]},
                                          "waiting": []})
        self.assertEqual(len(calls), 1, "the page read the queue more than once")
        self.assertIn("Getting ready to convert", page)
        self.assertIn('data-path="A/0"', page)
        self.assertNotIn('data-path="A/1"', page, "the queued book's row was drawn beside its strip")

    def test_the_library_page_carries_the_revision_it_was_built_from(self):
        from audiobind.state import State, UnitState

        with tempfile.TemporaryDirectory() as tmp:
            state = State(Path(tmp))
            try:
                state.save(UnitState(path="A/0", status="review"))
                page = web.render(state, "all")
                rev = web.snapshot(state)["rev"]
            finally:
                state.close()
        data = json.loads(page.split('id="ab-data">', 1)[1].split("</script>", 1)[0])
        self.assertEqual(data["AB_REV"], rev)

    def test_an_unchanged_idle_page_polls_and_reloads_nothing(self):
        out = self.run_tick("""
answers = [ok(BASE)];
const results = [await tick(), await tick(), await tick()];
console.log(JSON.stringify({reloads, results}));
""")
        self.assertEqual(out, {"reloads": 0, "results": ["idle", "idle", "idle"]})

    def test_the_encode_card_with_nothing_encoding_reloads_once_not_twice(self):
        out = self.run_tick("""
els['ab-qfill'] = {};
answers = [ok({...BASE, running: true}), ok({...BASE, running: false, rev: 'r2'})];
await tick();
await tick();
console.log(JSON.stringify({reloads}));
""")
        self.assertEqual(out["reloads"], 1)

    def test_the_encode_card_alone_reloads_when_the_books_did_not_move(self):
        out = self.run_tick("""
els['ab-qfill'] = {};
answers = [ok(BASE)];
await tick();
console.log(JSON.stringify({reloads}));
""")
        # first poll only records the signature; the card is stale (nothing encodes), so the page reloads
        self.assertEqual(out["reloads"], 1)

    def test_a_server_refusal_is_a_failed_poll_not_an_empty_answer(self):
        out = self.run_tick("""
answers = [{ok: false, status: 503, json: () => Promise.resolve({error: 'busy'})}];
let failed = false;
try { await tick(); } catch (e) { failed = true; }
console.log(JSON.stringify({failed, reloads}));
""")
        self.assertEqual(out, {"failed": True, "reloads": 0})


class WiringTests(unittest.TestCase):
    def test_neither_page_uses_a_fixed_interval(self):
        for name in ("SCRIPT", "SERIES_SCRIPT", "NAV_SCRIPT"):
            self.assertNotIn("setInterval(", getattr(web, name), name)
        self.assertIn("abPollStart(tick, 2000);", web.SCRIPT)
        self.assertIn("abPollStart(abSeriesWatch, 5000);", web.SERIES_SCRIPT)

    def test_state_carries_the_rail_numbers_the_page_prints(self):
        from audiobind.state import State, UnitState

        with tempfile.TemporaryDirectory() as tmp:
            state = State(Path(tmp))
            try:
                for n, status in enumerate(("review", "review", "converted", "held")):
                    state.save(UnitState(path=f"A/{n}", status=status))
                rail = web.snapshot(state)["rail"]
                page = web.render(state, "all")
            finally:
                state.close()
        self.assertEqual(rail, {"total": 4, "attention": 3})
        self.assertIn('id="ab-rail-total">4</span>', page)
        self.assertIn('id="ab-rail-attention">3</span>', page)


if __name__ == "__main__":
    unittest.main()

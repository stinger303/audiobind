"""AUDIT-P7 item 1: one empty dialog in the shell; a book's details are fetched when it is opened."""

import json
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from audiobind import web
from audiobind.state import State, UnitState

try:
    from live import LiveServerCase
    from test_manual_outcome import function_source
except ImportError:
    from tests.live import LiveServerCase
    from tests.test_manual_outcome import function_source

BOOKS = [f"Author/Book {n:02d}" for n in range(12)]


def boom(*args, **kwargs):
    raise AssertionError("a book window was built while a page rendered")


class DetailCase(LiveServerCase):
    def setUp(self):
        super().setUp()
        # 2026-12-17-ux-8: Re-download is offered only where a watcher can fetch the copy
        watching = mock.patch.object(web.watcher_mod, "configured", return_value=True)
        watching.start()
        self.addCleanup(watching.stop)
        for n, path in enumerate(BOOKS):
            self.state.save(UnitState(
                path=path, status="review" if n % 3 else "converted", title=f"Book {n:02d}", author="Someone",
                hours=5.5, files=2, confidence="HIGH" if n % 2 else "MEDIUM", asin=f"B0000000{n:02d}"))

    def fragment(self, path):
        return self.request("/api/detail?path=" + urllib.request.quote(path, safe=""), raw=True)


class ThePageCarriesNoBookDetail(DetailCase):
    def test_a_page_of_books_has_one_empty_dialog_and_no_detail_panels(self):
        page = web.render(self.state, "all")
        self.assertEqual(page.count('class="dd"'), 0)
        self.assertEqual(page.count('<section class="dd"'), 0)
        self.assertEqual(page.count('class="urow"'), len(BOOKS))
        self.assertEqual(len(re.findall(r'<div id="ab-bookwin-body"></div>', page)), 1)
        self.assertNotIn("ab-bookstore", page)

    def test_the_render_never_builds_a_detail_window(self):
        with mock.patch.object(web, "render_detail", side_effect=boom):
            for view in ("all", "review", "converted", "attention"):
                web.render(self.state, view)
            self.assertEqual(self.request("/?status=all", raw=True)[0], 200)
            link = "/?book=" + urllib.request.quote(BOOKS[3], safe="")
            self.assertEqual(self.request(link, raw=True)[0], 200)

    def test_only_the_opened_book_is_built(self):
        real = web.render_detail
        built = []

        def spy(state, unit):
            built.append(unit.path)
            return real(state, unit)

        with mock.patch.object(web, "render_detail", side_effect=spy):
            self.request("/?status=all", raw=True)
            self.assertEqual(built, [])
            status, body = self.fragment(BOOKS[4])
        self.assertEqual(status, 200)
        self.assertEqual(built, [BOOKS[4]])
        self.assertIn(f'<section class="dd" data-path="{BOOKS[4]}"', body.decode())


class TheFragment(DetailCase):
    def test_it_holds_what_the_page_used_to_ship_for_the_book(self):
        status, raw = self.fragment(BOOKS[1])
        html = raw.decode()
        self.assertEqual(status, 200)
        self.assertTrue(html.startswith(f'<section class="dd" data-path="{BOOKS[1]}"'), html[:120])
        for needle in ("ab-bw-actions", "abUnitAction(this,'recheck')", "abUnitAction(this,'force')",
                       "abUseAsin(this)", "unitDelete(this)", "data-delete-preflight=",
                       "unitRedownload(this)",
                       'data-tab="overview"', 'data-tab="match"', 'data-tab="files"', 'data-tab="history"',
                       'class="ab-edit"', "abSaveMeta(this)", 'data-asin="B000000001"', 'class="ab-bw-syn"'):
            self.assertIn(needle, html, needle)
        self.assertNotIn("<html", html)
        self.assertNotIn("<script", html)

    def test_it_is_exactly_what_render_detail_builds_and_is_never_cached(self):
        quoted = urllib.request.quote(BOOKS[2], safe="")
        req = urllib.request.Request(self.base + "/api/detail?path=" + quoted)
        with urllib.request.urlopen(req, timeout=10) as response:
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
            self.assertTrue(response.headers.get("Content-Type").startswith("text/html"))
            body = response.read().decode()
        # same markup but for the revision-sensitive age line, which is time-dependent
        want = web.render_detail(self.state, self.state.get(BOOKS[2]))
        strip = lambda text: re.sub(r'<div class="ab-meterhint ab-panel-age">.*?</div>', "", text)  # noqa: E731
        self.assertEqual(strip(body), strip(want))

    def test_an_unknown_book_is_a_404_and_a_stranger_is_refused(self):
        status, body = self.request("/api/detail?path=Nobody/Here")
        self.assertEqual(status, 404)
        self.assertIn("no longer here", body["error"])
        with self.assertRaises(urllib.error.HTTPError) as refused:
            urllib.request.build_opener().open(self.base + "/api/detail?path=" + BOOKS[0].replace(" ", "%20"),
                                               timeout=10)
        self.assertEqual(refused.exception.code, 401)
        refused.exception.close()

    def test_markup_in_a_title_is_escaped(self):
        self.state.save(UnitState(path="X/Evil", status="review", title='<img src=x onerror=alert(1)>"',
                                  author="<b>a</b>"))
        html = self.fragment("X/Evil")[1].decode()
        self.assertNotIn("<img src=x", html)
        self.assertNotIn("<b>a</b>", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)

    def test_a_book_with_a_series_and_a_pending_replacement_shows_both(self):
        # the pieces that used to come from library-wide lookups are read for this one book
        match = {"title": "One", "series": "Saga", "sequence": "1"}
        self.state.save(UnitState(path="S/One", status="review", title="One", asin="B0SERIES01",
                                  detail=json.dumps({"match": match})))
        html = self.fragment("S/One")[1].decode()
        self.assertIn('data-path="S/One"', html)
        self.assertIn("Saga", html)


class TheRecheckNoticeSurvives(DetailCase):
    def setUp(self):
        super().setUp()
        self.state.save(UnitState(path="A/Again", status="review", title="Again",
                                  detail=json.dumps({"reopen": True})))
        self.state.save(UnitState(path="A/Quiet", status="review", title="Quiet"))

    def rev(self, path):
        return State.reopen_rev(self.state.get(path).updated_at)

    def test_the_row_asks_the_page_to_open_it_and_only_that_row(self):
        page = web.render(self.state, "review")
        rows = re.findall(r'<tr class="urow"[^>]*>', page)
        marked = [row for row in rows if ' data-reopen="1"' in row]
        self.assertEqual(len(marked), 1)
        self.assertIn('data-path="A/Again"', marked[0])
        self.assertEqual(page.count(' data-reopen="1"'), 1)

    def test_the_window_carries_the_revision_it_shows_and_rendering_clears_nothing(self):
        html = self.fragment("A/Again")[1].decode()
        self.assertIn(f'data-reopen="1" data-reopen-rev="{self.rev("A/Again")}"', html)
        self.assertTrue(json.loads(self.state.get("A/Again").detail).get("reopen"))
        web.render(self.state, "review")
        self.assertTrue(json.loads(self.state.get("A/Again").detail).get("reopen"))

    def test_acknowledging_the_displayed_revision_clears_it_and_only_it(self):
        html = self.fragment("A/Again")[1].decode()
        shown = re.search(r'data-reopen-rev="([\d.]+)"', html).group(1)
        status, body = self.request("/api/recheck-ack", {"path": "A/Again", "rev": shown})
        self.assertEqual((status, body["cleared"]), (200, True))
        self.assertNotIn(' data-reopen="1"', web.render(self.state, "review"))
        self.assertNotIn("data-reopen=", self.fragment("A/Again")[1].decode())

    def test_a_newer_recheck_than_the_row_shows_is_not_acknowledged_by_the_old_revision(self):
        old = self.rev("A/Again")
        self.state.save(UnitState(path="A/Again", status="review", title="Again", updated_at=9e9,
                                  detail=json.dumps({"reopen": True, "v": 2})))
        stale = self.request("/api/recheck-ack", {"path": "A/Again", "rev": old})
        self.assertEqual(stale[1]["cleared"], False)
        # the window fetched now shows, and so acknowledges, the new revision
        fresh = re.search(r'data-reopen-rev="([\d.]+)"', self.fragment("A/Again")[1].decode()).group(1)
        self.assertNotEqual(fresh, old)
        current = self.request("/api/recheck-ack", {"path": "A/Again", "rev": fresh})
        self.assertEqual(current[1]["cleared"], True)


HARNESS = """
let focused = [];
function node(name) {
  const e = {name, hidden: false, children: [], dataset: {}, classes: new Set(), _text: '', attrs: {},
    focus() { focused.push(name); },
    classList: {add: c => e.classes.add(c), remove: c => e.classes.delete(c)},
    setAttribute(k, v) { e.attrs[k] = v; }, removeAttribute(k) { delete e.attrs[k]; },
    hasAttribute: k => k in e.attrs,
    appendChild(c) { e.children.push(c); return c; },
    set textContent(v) { e._text = v; e.children = []; }, get textContent() { return e._text; },
    set innerHTML(v) { e._html = v; e.children = []; e.section = sections[v] || null; },
    get innerHTML() { return e._html; },
    querySelector(sel) { return sel === 'section.dd' ? e.section : null; }};
  return e;
}
const closeBtn = node('close');
const win = node('win');
win.hidden = true;
win.querySelector = sel => sel === '.ab-bookwin-close' ? closeBtn : null;
const body = node('body');
const bodyEl = {classList: {add() {}, remove() {}}, contains: () => true};
const document = {getElementById: id => id === 'ab-bookwin' ? win : id === 'ab-bookwin-body' ? body : null,
                  createElement: tag => node(tag), createTextNode: t => ({text: t}), body: bodyEl};
const sections = {};
function section(path, extra) {
  const s = {dataset: {path, openTab: 'overview', ...(extra || {})}, attrs: {},
    hasAttribute(k) { return k in s.attrs; }, removeAttribute(k) { delete s.attrs[k]; },
    querySelector(sel) { return sel === 'input[data-asin]' ? s.input || null : null; },
    querySelectorAll() { return []; }};
  if (extra && extra.reopen) s.attrs['data-reopen'] = '1';
  return s;
}
const requests = [];
const waiters = [];
function fetch(url, init) {
  requests.push(url);
  return new Promise((res, rej) => waiters.push({url, res, rej}));
}
const answer = (i, html) => waiters[i].res({status: 200, ok: true, text: () => Promise.resolve(html)});
const tick = () => new Promise(r => setImmediate(r));
const tabs = [], acks = [];
function abBookTab(sec, name) { tabs.push([sec.dataset.path, name]); }
function abLoadSynopsis(sec) { sec.synopsis = (sec.synopsis || 0) + 1; }
const rows = {};
function abFindRow(path) { return rows[path] || null; }
function row(path) {
  const r = {dataset: {path}, attrs: {'data-reopen': '1'}, contains: () => false,
    removeAttribute(k) { delete r.attrs[k]; }, focus() { focused.push('row:' + path); }};
  rows[path] = r;
  return r;
}
%s
"""

FUNCTIONS = ("abBookWin", "abBookOpen", "abBookNote", "abOpenBook", "abLoadBook", "abCloseBook",
             "abFocusAsin", "abAckRecheck")


class TheOpenerScript(DetailCase):
    def run_harness(self, body_js: str) -> dict:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        source = "let abBookReturn = null;\nlet abBookSeq = 0;\n" + "\n".join(
            function_source(web.SCRIPT, name) for name in FUNCTIONS)
        # abAckRecheck posts; the fake fetch records it as a request and never answers
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "open.js"
            js.write_text(HARNESS % source + "\n(async () => {\n" + body_js + "\n})();\n", encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_opening_fetches_that_book_once_and_fills_the_dialog(self):
        out = self.run_harness("""
sections['<s1>'] = section('Author/One');
const r = row('Author/One');
const done = abOpenBook(r, null);
const during = {hidden: win.hidden, text: body.children[0].textContent, requests: requests.slice(),
                focus: focused.slice()};
answer(0, '<s1>');
const got = await done;
console.log(JSON.stringify({during, got: got && got.dataset.path, tabs, requests, hidden: win.hidden,
  syn: sections['<s1>'].synopsis}));
""")
        self.assertEqual(out["during"]["requests"], ["/api/detail?path=Author%2FOne"])
        self.assertFalse(out["during"]["hidden"])
        self.assertIn("Loading", out["during"]["text"])
        self.assertEqual(out["during"]["focus"], ["close"])
        self.assertEqual(out["got"], "Author/One")
        self.assertEqual(out["tabs"], [["Author/One", "overview"]])
        self.assertEqual(out["requests"], ["/api/detail?path=Author%2FOne"])
        self.assertEqual(out["syn"], 1)

    def test_nothing_is_fetched_for_a_book_nobody_opens(self):
        out = self.run_harness("""
row('Author/One'); row('Author/Two'); row('Author/Three');
await tick();
console.log(JSON.stringify({requests}));
""")
        self.assertEqual(out["requests"], [])

    def test_a_slow_answer_for_a_book_you_moved_on_from_is_dropped(self):
        out = self.run_harness("""
sections['<s1>'] = section('Author/One');
sections['<s2>'] = section('Author/Two');
const first = abOpenBook(row('Author/One'), null);
const second = abOpenBook(row('Author/Two'), null);
answer(1, '<s2>');
answer(0, '<s1>');
const a = await first, b = await second;
console.log(JSON.stringify({a: a && a.dataset.path, b: b && b.dataset.path,
                            shown: body.section.dataset.path}));
""")
        self.assertEqual(out, {"a": None, "b": "Author/Two", "shown": "Author/Two"})

    def test_an_answer_that_lands_after_the_window_was_closed_is_dropped(self):
        out = self.run_harness("""
sections['<s1>'] = section('Author/One');
const r = row('Author/One');
const pending = abOpenBook(r, null);
abCloseBook();
answer(0, '<s1>');
const got = await pending;
console.log(JSON.stringify({got, hidden: win.hidden, tabs, focus: focused.slice(), filled: !!body.section}));
""")
        self.assertIsNone(out["got"])
        self.assertTrue(out["hidden"])
        self.assertEqual(out["tabs"], [])
        self.assertFalse(out["filled"])
        self.assertEqual(out["focus"], ["close", "row:Author/One"], "focus must return to the row")

    def test_a_deleted_book_says_so_and_a_failure_offers_retry(self):
        out = self.run_harness("""
const r = row('Author/Gone');
const gone = abOpenBook(r, null);
waiters[0].res({status: 404, ok: false, text: () => Promise.resolve('')});
await gone;
const goneText = body.children[0].textContent;
const broken = abOpenBook(row('Author/Flaky'), null);
waiters[1].rej(new Error('down'));
await broken;
const note = body.children[0];
const retry = note.children.find(c => c.name === 'button');
sections['<ok>'] = section('Author/Flaky');
retry.onclick();
answer(2, '<ok>');
await tick();
console.log(JSON.stringify({goneText, failText: note.textContent, hasRetry: !!retry, requests,
                            shown: body.section && body.section.dataset.path}));
""")
        self.assertIn("no longer here", out["goneText"])
        self.assertIn("could not be loaded", out["failText"])
        self.assertTrue(out["hasRetry"])
        flaky = "/api/detail?path=Author%2FFlaky"
        self.assertEqual(out["requests"], ["/api/detail?path=Author%2FGone", flaky, flaky])
        self.assertEqual(out["shown"], "Author/Flaky")

    def test_the_recheck_notice_is_acknowledged_when_the_window_shows_it_and_the_row_stops_asking(self):
        out = self.run_harness("""
sections['<s>'] = section('Author/Again', {reopen: true, reopenRev: '12.500000'});
const r = row('Author/Again');
const done = abOpenBook(r, null);
answer(0, '<s>');
await done;
const ack = waiters.find(w => w.url === '/api/recheck-ack');
console.log(JSON.stringify({requests, rowStillAsks: 'data-reopen' in r.attrs,
                            sectionStillAsks: 'data-reopen' in sections['<s>'].attrs}));
""")
        self.assertEqual(out["requests"], ["/api/detail?path=Author%2FAgain", "/api/recheck-ack"])
        self.assertFalse(out["rowStillAsks"])
        self.assertFalse(out["sectionStillAsks"])

    def test_use_this_asin_opens_on_the_match_tab_and_focuses_the_box_once_it_has_arrived(self):
        out = self.run_harness("""
const s = section('Author/One');
let focusedAsin = 0;
s.input = {scrollIntoView() {}, focus() { focusedAsin++; }};
sections['<s1>'] = s;
const ok = abFocusAsin(row('Author/One'));
const before = focusedAsin;
answer(0, '<s1>');
await tick(); await tick();
console.log(JSON.stringify({ok, before, after: focusedAsin, tabs}));
""")
        self.assertTrue(out["ok"])
        self.assertEqual(out["before"], 0)
        self.assertEqual(out["after"], 1)
        self.assertEqual(out["tabs"], [["Author/One", "match"]])


class DeepLinksStillOpenTheirBook(DetailCase):
    def test_a_library_deep_link_puts_the_book_row_on_the_page_even_past_the_cap(self):
        page = web.render(self.state, "all", book=BOOKS[7])
        self.assertIn(f'data-path="{BOOKS[7]}"', page)

    def test_the_page_script_still_reads_book_and_open_from_the_address(self):
        script = web.SCRIPT
        ready = script[script.index("// ?open=<path> (Use this ASIN"):]
        ready = ready[:ready.index("});")]
        self.assertIn("qs.get('book')", ready)
        self.assertIn("qs.get('open')", ready)
        self.assertIn("abFocusAsin(row); return;", ready)
        self.assertIn("abOpenBookFromLink(book)", ready)
        self.assertIn("tr.urow[data-reopen]", ready)

    def test_a_series_tile_links_to_the_library_deep_link(self):
        tile = {"n": 1, "kind": "owned", "title": "T", "path": BOOKS[0], "has_output": False}
        html = web._series_tile(tile)
        self.assertIn("book=Author%2FBook%2000", html)

"""AUDIT-P8 UX items. One class per item; the page script is run under node where behaviour matters,
and the stylesheet is read as text where the fix is CSS (there is no browser in the test environment)."""

import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from audiobind import overrides as overrides_mod
from audiobind import web
from audiobind.state import State, UnitState, key_source

try:
    from test_manual_outcome import function_source
except ImportError:
    from tests.test_manual_outcome import function_source


def css_block(selector: str, within: str | None = None) -> str:
    """The declarations of the first rule whose selector list is exactly ``selector``."""
    text = web.STYLES if within is None else within
    match = re.search(r"(?:^|[}\n])\s*" + re.escape(selector) + r"\s*\{([^}]*)\}", text)
    assert match, f"no rule for {selector}"
    return match.group(1)


def run_node(source: str) -> dict:
    node = shutil.which("node")
    assert node, "node is required to run the page-script tests"
    done = subprocess.run([node, "-e", source], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def script_functions(script: str, names: list[str], preamble: str = "") -> str:
    return preamble + "\n".join(function_source(script, name) for name in names)


class DeletionChoicesFitTheViewport(unittest.TestCase):
    """Item 1: the legacy-file prompt scrolls its warning instead of pushing the choices off screen."""

    def test_dialog_is_capped_to_the_dynamic_viewport(self):
        dialog = css_block(".ab-modal-dialog")
        self.assertIn("max-height:calc(100dvh - 24px)", dialog)
        self.assertIn("max-height:calc(100vh - 24px)", dialog)  # fallback for browsers without dvh
        self.assertLess(dialog.index("100vh"), dialog.index("100dvh"))
        self.assertIn("display:flex", dialog)
        self.assertIn("flex-direction:column", dialog)

    def test_only_the_warning_scrolls_and_long_paths_break(self):
        warning = css_block(".ab-modal-dialog p")
        self.assertIn("overflow-y:auto", warning)
        self.assertIn("min-height:0", warning)
        self.assertIn("overflow-wrap:anywhere", warning)
        self.assertIn("flex:none", css_block(".ab-modal-actions"))
        self.assertIn("flex:none", css_block(".ab-modal-dialog h3"))

    def test_actions_wrap_and_stack_on_a_phone(self):
        actions = css_block(".ab-modal-actions")
        self.assertIn("flex-wrap:wrap", actions)
        button = css_block(".ab-modal-actions .btn")
        self.assertIn("height:auto", button)  # a wrapped label is not clipped by the 30 px button height
        self.assertIn("white-space:normal", button)
        # inside the stylesheet's one 480 px block (test_library_redesign reads the first such block)
        self.assertEqual(web.STYLES.count("@media(max-width:480px){"), 1)
        phone = web.STYLES.split("@media(max-width:480px){")[1]
        self.assertIn(".ab-modal-actions{flex-direction:column;align-items:stretch}", phone)

    def test_stop_keeps_the_initial_focus_and_the_dom_order(self):
        start = web.SCRIPT.index("function abAskLegacy(")
        body = web.SCRIPT[start : web.SCRIPT.index("return new Promise", start)]
        self.assertIn("cancel.textContent = 'Stop - delete nothing'", body)
        self.assertIn("cancel.focus()", body)
        self.assertNotIn("btn.focus()", body)
        self.assertNotIn("keep.focus()", body)


REMOVE_HARNESS = """
const focusLog = [];
const mk = (id) => ({id, textContent: '', disabled: false, hidden: true, style: {},
                     focus() { focusLog.push(id); }});
const els = {'ab-modal': mk('modal'), 'ab-modal-title': mk('title'), 'ab-modal-warning': mk('warning'),
             'ab-modal-confirm': mk('confirm'), 'ab-modal-cancel': mk('cancel')};
const listeners = {};
const document = {getElementById: id => els[id] || null,
                  addEventListener: (type, fn) => { listeners[type] = fn; }};
const posts = [];
function abToast() {}
function abRailWanted() {}
const AB_DOWN = 'down';
function confirm() { throw new Error('a native confirm cannot start on the safe answer'); }
function abPost(url, body) { posts.push(body.asin); return Promise.resolve({ok: true, res: {count: 4}}); }
function makeRow(status, opts) {
  const parts = {'.ab-disc-pill': {textContent: opts.pill || status.toUpperCase()},
                 '.ab-wl-note': opts.note ? {textContent: opts.note} : null,
                 '.ab-disc-t': {textContent: 'Dune'}};
  const row = {dataset: {asin: 'B000000001', status, custom: opts.custom || ''}, removed: false,
               querySelector: sel => parts[sel] || null, remove() { this.removed = true; }};
  const btn = {disabled: false, isConnected: true, closest: () => row, focus() { focusLog.push('trigger'); }};
  return {row, btn};
}
%s
const later = ms => new Promise(r => setTimeout(r, ms));
async function scenario(status, opts, answer) {
  posts.length = 0; focusLog.length = 0;
  const {row, btn} = makeRow(status, opts);
  abUnwant(btn);
  await later(5);
  const seen = {shown: !els['ab-modal'].hidden, title: els['ab-modal-title'].textContent,
                body: els['ab-modal-warning'].textContent, confirm: els['ab-modal-confirm'].textContent,
                cancel: els['ab-modal-cancel'].textContent, focus: focusLog.slice(), sentEarly: posts.length};
  if (seen.shown) {
    if (answer === 'escape') listeners.keydown({key: 'Escape', preventDefault() {}});
    else if (answer === 'confirm') abModalConfirm();
    else abModalCancel();
    await later(5);
  }
  return {...seen, sent: posts.length, removed: row.removed, closed: els['ab-modal'].hidden,
          focusAfter: focusLog.slice()};
}
(async () => {
  const out = {};
  out.plain = await scenario('wanted', {}, 'confirm');
  out.custom_cancel = await scenario('wanted', {custom: 'Dune Frank Herbert'}, 'cancel');
  out.custom_escape = await scenario('wanted', {custom: 'Dune Frank Herbert'}, 'escape');
  out.custom_confirm = await scenario('wanted', {custom: 'Dune Frank Herbert'}, 'confirm');
  out.failed = await scenario('not_found', {pill: 'NOT FOUND', note: 'no good match in 5 searches'},
    'cancel');
  out.flight = await scenario('downloading', {custom: 'X'}, 'cancel');
  console.log(JSON.stringify(out));
})();
"""


class RemovingARowThatHoldsInformationAsks(unittest.TestCase):
    """Item 2: a custom search title or a failure record is named before it is discarded."""

    @classmethod
    def setUpClass(cls):
        names = [
            "abWishlistInFlight",
            "abWishlistTitle",
            "abAsk",
            "abModalCancel",
            "abModalConfirm",
            "abWishlistLoses",
            "abUnwant",
        ]
        script = web.DISCOVER_SCRIPT
        start = script.index(
            "document.addEventListener('keydown', e => {\n  if (e.key === 'Escape' && abAskDone)"
        )
        escape = script[start : script.index("});", start) + 3]  # the page's own Escape listener
        source = script_functions(script, names, "let abAskDone = null;\n") + "\n" + escape
        cls.out = run_node(REMOVE_HARNESS % source)

    def test_a_row_with_nothing_to_lose_is_removed_without_asking(self):
        plain = self.out["plain"]
        self.assertFalse(plain["shown"])
        self.assertEqual((plain["sent"], plain["removed"]), (1, True))

    def test_a_custom_search_title_is_named_and_cancel_keeps_the_row(self):
        seen = self.out["custom_cancel"]
        self.assertTrue(seen["shown"])
        self.assertEqual(seen["title"], "Remove “Dune” from your wishlist?")
        self.assertIn("“Dune Frank Herbert”", seen["body"])
        self.assertIn("discarded", seen["body"])
        self.assertEqual((seen["confirm"], seen["cancel"]), ("Remove from wishlist", "Keep it"))
        self.assertEqual(seen["focus"], ["cancel"])  # the safe answer, not Remove
        self.assertEqual(seen["sentEarly"], 0)
        self.assertEqual((seen["sent"], seen["removed"], seen["closed"]), (0, False, True))
        self.assertEqual(seen["focusAfter"][-1], "trigger")  # focus returns to the Remove button

    def test_escape_is_the_safe_answer_too(self):
        seen = self.out["custom_escape"]
        self.assertEqual((seen["sent"], seen["removed"], seen["closed"]), (0, False, True))

    def test_confirming_sends_the_removal(self):
        seen = self.out["custom_confirm"]
        self.assertEqual((seen["sent"], seen["removed"]), (1, True))

    def test_a_failed_row_names_the_status_and_its_note(self):
        seen = self.out["failed"]
        self.assertTrue(seen["shown"])
        self.assertIn("NOT FOUND", seen["body"])
        self.assertIn("no good match in 5 searches", seen["body"])
        self.assertEqual(seen["sent"], 0)

    def test_the_torrent_warning_is_kept_and_joins_the_other_losses(self):
        seen = self.out["flight"]
        self.assertIn("does not stop or delete the torrent", seen["body"])
        self.assertIn("custom search title", seen["body"])

    def test_the_row_carries_its_custom_title_for_the_page(self):
        row = {
            "asin": "B000000001",
            "title": "Dune",
            "status": "wanted",
            "added_at": 1.0,
            "authors": [],
            "search_title": 'Dune "Frank" Herbert',
        }
        self.assertIn('data-custom="Dune &quot;Frank&quot; Herbert"', web._wishlist_row_html(row))
        row["search_title"] = ""
        self.assertIn('data-custom=""', web._wishlist_row_html(row))

    def test_the_wishlist_page_ships_the_dialog_the_script_needs(self):
        for needle in (
            'id="ab-modal"',
            'id="ab-modal-title"',
            'id="ab-modal-warning"',
            'id="ab-modal-confirm"',
            'id="ab-modal-cancel"',
        ):
            self.assertIn(needle, web.WISHLIST_CONFIRM_DIALOG)
        self.assertIn('data-on-click="abModalCancel()"', web.WISHLIST_CONFIRM_DIALOG)


class LibraryPagingFixture(unittest.TestCase):
    """36 books (10 per page): ten of series Alpha, five of series Zeta that sort onto the last page."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = State(pathlib.Path(self.tmp.name))
        self.addCleanup(self.state.close)
        for i in range(30):
            name = f"Book {i:02d}"
            detail = json.dumps({"match": {"series": "Alpha"}}) if i % 3 == 0 else ""
            self.state.save(UnitState(path=f"Shelf/{name}", status="converted", title=name, detail=detail))
        for i in range(30, 35):
            self.state.save(
                UnitState(
                    path=f"Shelf/Book {i}",
                    status="converted",
                    title=f"Book {i}",
                    detail=json.dumps({"match": {"series": "Zeta"}}),
                )
            )
        self.state.save(
            UnitState(path="ingest:Torrent One", status="review", title="Book 99", source="ingest")
        )
        for patch in (
            mock.patch.object(web, "MAX_ROWS", 10),
            mock.patch.object(web, "in_flight_units", return_value=set()),
            mock.patch.object(web, "read_sort", return_value=("title", "asc")),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def render(self, **kw):
        kw.setdefault("status", "all")
        return web.render(self.state, **kw)

    @staticmethod
    def paths(html):
        return re.findall(r'<tr class="urow"[^>]*data-path="([^"]+)"', html)

    @staticmethod
    def series_options(html):
        block = re.search(r'<select id="ab-f-series".*?</select>', html, re.S).group(0)
        return re.findall(r'<option value="([^"]*)"', block)


class TheLibraryIsBrowsableBeyondTheFirstPage(LibraryPagingFixture):
    """Item 3."""

    def test_pages_partition_the_whole_selection_in_order(self):
        seen = []
        for page in (1, 2, 3, 4):
            seen += self.paths(self.render(page=page))
        self.assertEqual(len(seen), 36)
        self.assertEqual(len(set(seen)), 36)
        self.assertEqual(seen, sorted(seen, key=lambda p: self.state.get(p).title.lower()))

    def test_the_range_and_previous_next_carry_every_filter(self):
        html = self.render(page=2, query="book", view_mode="list")
        self.assertIn("Showing 11&ndash;20 of 36 &middot; page 2 of 4", html)
        pager = re.search(r'<nav class="ab-pager".*?</nav>', html, re.S).group(0)
        self.assertIn('rel="prev" href="/?status=all&amp;q=book&amp;view=list"', pager)  # page 1 has no page=
        self.assertIn('rel="next" href="/?status=all&amp;q=book&amp;view=list&amp;page=3"', pager)

    def test_the_ends_have_no_dead_links(self):
        first = re.search(r'<nav class="ab-pager".*?</nav>', self.render(), re.S).group(0)
        self.assertIn('<span class="btn ab-pager-off" aria-disabled="true">&lsaquo; Previous</span>', first)
        self.assertNotIn('rel="prev"', first)
        last = re.search(r'<nav class="ab-pager".*?</nav>', self.render(page=4), re.S).group(0)
        self.assertIn('aria-disabled="true">Next &rsaquo;</span>', last)
        self.assertNotIn('rel="next"', last)
        self.assertIn("Showing 31&ndash;36 of 36", last)

    def test_a_page_past_the_end_is_the_last_page_and_a_bad_page_is_the_first(self):
        self.assertEqual(self.paths(self.render(page=99)), self.paths(self.render(page=4)))
        self.assertEqual([web._page_number(x) for x in ("abc", "-3", "0", "2", None, "")], [1, 1, 1, 2, 1, 1])

    def test_a_page_number_too_large_for_sqlite_is_the_last_page_not_a_crash(self):
        # 2026-12-19-web-15: (page - 1) * MAX_ROWS was handed to SQLite before the page was corrected;
        # past 2**63 the OFFSET literal is a REAL and the request died with "datatype mismatch"
        last = self.paths(self.render(page=4))
        for raw in ("1" + "0" * 30, "9" * 4000):
            with self.subTest(digits=len(raw)):
                self.assertEqual(self.paths(self.render(page=web._page_number(raw))), last)
        # a filtered selection (13 rows, 2 pages) still lands on its own last page, as page=99 does
        self.assertEqual(self.paths(self.render(page=10**30, query="Book 0")),
                         self.paths(self.render(page=99, query="Book 0")))
        self.assertEqual(len(self.paths(self.render(page=10**30, query="Book 0"))), 3)

    def test_library_page_keeps_limit_and_offset_inside_sqlites_integer_range(self):
        shown, rows = self.state.library_page(limit=10**30, offset=10**30)
        self.assertEqual((shown, rows), (36, []))
        shown, rows = self.state.library_page(limit=10**30, offset=0, sort=("title", "asc"))
        self.assertEqual(len(rows), 36)

    def test_one_page_has_no_pager(self):
        with mock.patch.object(web, "MAX_ROWS", 400):
            self.assertNotIn('class="ab-pager"', self.render())

    def test_the_series_filter_lists_a_series_that_is_only_on_a_later_page(self):
        first_page = self.render()
        shown = self.paths(first_page)
        self.assertFalse(any("Zeta" in (self.state.get(p).detail or "") for p in shown))  # no Zeta book here
        self.assertEqual(self.series_options(first_page), ["", "Alpha", "Zeta"])  # ... yet it is offered

    def test_the_series_list_follows_the_other_filters_but_not_its_own(self):
        self.assertEqual(self.series_options(self.render(series="Alpha")), ["", "Alpha", "Zeta"])
        self.assertEqual(self.series_options(self.render(query="Book 31")), ["", "Zeta"])
        self.assertEqual(self.series_options(self.render(source="ingest")), [""])

    def test_a_series_selection_filters_the_whole_library_and_survives_paging(self):
        html = self.render(series="Zeta")
        self.assertEqual(sorted(self.paths(html)), [f"Shelf/Book {i}" for i in range(30, 35)])
        self.assertIn('<option value="Zeta" selected>Zeta</option>', html)
        self.assertNotIn('class="ab-pager"', html)  # 5 books: one page
        with mock.patch.object(web, "MAX_ROWS", 4):
            two = self.render(series="Alpha", page=2)
        self.assertIn("series=Alpha", re.search(r'rel="next" href="([^"]+)"', two).group(1))
        self.assertIn("Showing 5&ndash;8 of 10", two)

    def test_a_series_in_the_address_that_matches_nothing_is_still_shown(self):
        html = self.render(series="Gone")
        self.assertEqual(self.paths(html), [])
        self.assertIn('<option value="Gone" selected>Gone</option>', html)

    def test_source_is_a_server_filter_too(self):
        ingest = self.render(source="ingest")
        self.assertEqual(self.paths(ingest), ["ingest:Torrent One"])
        self.assertIn('<option value="ingest" selected>Watch folder</option>', ingest)
        library = self.render(source="library")
        self.assertNotIn("ingest:Torrent One", library)
        self.assertIn("Showing 1&ndash;10 of 35", library)
        self.assertEqual(self.paths(self.render(source="bogus")), self.paths(self.render()))

    def test_the_filter_selects_submit_with_the_form_and_the_page_knows_its_filters(self):
        html = self.render(series="Alpha", source="library", query="book", page=1)
        for select in ("ab-f-series", "ab-f-source"):
            tag = re.search(rf'<select id="{select}"[^>]*>', html).group(0)
            self.assertIn("abStatusPick(this)", tag)
            self.assertRegex(tag, r'name="(series|source)"')
        data = json.loads(
            re.search(r'<script type="application/json" id="ab-data">(.*?)</script>', html, re.S).group(1)
        )
        self.assertEqual((data["AB_SERIES"], data["AB_SOURCE"], data["AB_PAGES"]), ("Alpha", "library", 1))


class SqlSeriesAgreesWithTheCode(LibraryPagingFixture):
    """The Series filter is SQL; a book must be found under the name the row shows (overrides.series_of)."""

    CASES = [
        ({"match": {"series": "Dune"}}, {}),
        ({"match": {"series": "  Dune  "}}, {}),
        ({"match": {"series": "Dune"}}, {"series": "Mine"}),
        ({"match": {"series": ""}}, {"series": "Mine"}),
        ({"match": {}}, {}),
        ({"match": None}, {"series": "Only override"}),
        ({"source": {"codecs": []}}, {}),
        ({"match": {"series": "Dune"}}, {"series_index": "3"}),
        ({"match": {"series": 7}}, {}),
    ]

    @staticmethod
    def recorded_match(detail: str):
        try:
            data = json.loads(detail or "")
        except ValueError:
            return {}
        return data.get("match") if isinstance(data, dict) else {}

    def test_every_case_reads_the_same_name_as_series_of(self):
        for i, (detail, override) in enumerate(self.CASES):
            path = f"Odd/{i}"
            self.state.save(
                UnitState(path=path, status="review", title=f"Odd {i}", detail=json.dumps(detail))
            )
            if override:
                self.state.set_overrides(path, override)
        self.state.save(UnitState(path="Odd/blank", status="review", title="Blank", detail=""))
        self.state.save(UnitState(path="Odd/broken", status="review", title="Broken", detail="{not json"))
        expected = {}
        for unit in self.state.all(blobs=True):
            name = overrides_mod.series_of(
                self.recorded_match(unit.detail), self.state.get_overrides(unit.path)
            )[0]
            if name:
                expected.setdefault(name, set()).add(unit.path)
        self.assertGreaterEqual(len(expected), 4)
        self.assertEqual(set(self.state.library_series()), set(expected))
        for name, paths in expected.items():
            _total, got = self.state.library_page(series=name)
            self.assertEqual({u.path for u in got}, paths, name)

    def test_ingest_is_decided_the_way_key_source_decides_it(self):
        self.state.save(UnitState(path="ingest:Another", status="review", title="x"))  # key says ingest only
        ingest = {
            u.path
            for u in self.state.all(blobs=False)
            if key_source(u.path) == "ingest" or u.source == "ingest"
        }
        every = {u.path for u in self.state.all(blobs=False)}
        self.assertGreaterEqual(len(ingest), 2)
        self.assertEqual({u.path for u in self.state.library_page(source="ingest")[1]}, ingest)
        self.assertEqual({u.path for u in self.state.library_page(source="library")[1]}, every - ingest)

    def test_offset_pages_do_not_overlap_and_total_is_the_whole(self):
        total, everything = self.state.library_page(sort=("title", "asc"))
        pages = [self.state.library_page(sort=("title", "asc"), limit=7, offset=o) for o in range(0, 40, 7)]
        self.assertTrue(all(t == total for t, _ in pages))
        self.assertEqual([u.path for _, rows in pages for u in rows], [u.path for u in everything])


SORT_HARNESS = """
const posts = [];
const nav = [];
let current = 'http://x/?status=all&series=A&page=3';
const location = {get href() { return current; }, set href(v) { nav.push(v); }};
const window = {AB_PAGES: %d};
const abSort = {column: 'title', dir: 'asc'};
function abApplyView() {}
function fetch(url, init) { posts.push(JSON.parse(init.body)); return Promise.resolve({ok: true}); }
%s
abSortSave();
setTimeout(() => console.log(JSON.stringify({posts, nav})), 20);
"""


class SortingAPagedLibraryAsksForTheNewOrder(unittest.TestCase):
    """The server chose each page's books by the sort; a client-side re-sort of one page is not a re-sort."""

    def run_with(self, pages):
        return run_node(SORT_HARNESS % (pages, function_source(web.SCRIPT, "abSortSave")))

    def test_a_paged_library_reloads_the_first_page_with_the_same_filters(self):
        out = self.run_with(3)
        self.assertEqual(len(out["posts"]), 1)
        self.assertEqual(out["nav"], ["http://x/?status=all&series=A"])

    def test_a_single_page_keeps_the_instant_client_side_sort(self):
        self.assertEqual(self.run_with(1)["nav"], [])


STALE_HARNESS = r"""
let now = 1000000;
Date.now = () => now;
const timers = [];
let seq = 0;
globalThis.setTimeout = (fn, ms) => { const t = {id: ++seq, at: now + ms, fn}; timers.push(t); return t.id; };
globalThis.clearTimeout = id => {
  const i = timers.findIndex(t => t.id === id);
  if (i >= 0) timers.splice(i, 1);
};
const intervals = new Map();
globalThis.setInterval = (fn, ms) => { intervals.set(++seq, fn); return seq; };
globalThis.clearInterval = id => intervals.delete(id);
async function advance(ms) {
  const end = now + ms;
  for (;;) {
    timers.sort((a, b) => a.at - b.at);
    if (!timers.length || timers[0].at > end) break;
    const t = timers.shift();
    now = t.at;
    t.fn();
    for (let i = 0; i < 5; i++) await new Promise(r => setImmediate(r));
  }
  now = end;
  for (let i = 0; i < 5; i++) await new Promise(r => setImmediate(r));
}
const node = (tag) => ({tag, children: [], hidden: false, disabled: false, textContent: '', title: '',
  attrs: {},
  setAttribute(k, v) { this.attrs[k] = v; }, append(...kids) { this.children.push(...kids); },
  querySelector(sel) { return this.children.find(c => sel === 'button' ? c.tag === 'button'
    : c.className === sel.slice(1)) || null; }});
const main = node('main');
const header = node('header');
header.parentNode = main;
header.after = el => { document.inserted = el; };
main.querySelector = sel => sel === 'header' ? header : null;
main.prepend = el => { document.inserted = el; };
const document = {hidden: false, inserted: null, listeners: {},
  getElementById: id => id === 'ab-stale' ? document.inserted : null,
  createElement: tag => node(tag), querySelector: sel => sel === 'main' ? main : null, body: node('body'),
  addEventListener(type, fn) { this.listeners[type] = fn; }};
const stale = () => document.inserted;
const shown = () => !!stale() && !stale().hidden;
const say = () => (stale() ? stale().querySelector('.ab-stale-text').textContent : '');
%s
"""

POLL_BODY = r"""
async function main_() {
  const out = {};
  let answers = [];
  let calls = 0;
  const run = () => { calls += 1; const next = answers.length ? answers.shift()
    : 'fail'; return next === 'fail' ? Promise.reject(new Error('x')) : Promise.resolve(next || 'idle'); };
  const poller = abPollStart(run, 2000);
  answers = ['fail', 'fail'];
  await advance(2000 + 4000);
  out.afterTwo = {calls, shown: shown()};
  answers = ['fail'];
  await advance(8000);
  out.afterThree = {calls, shown: shown(), text: say(), button: stale().querySelector('button').textContent};
  await advance(5 * 60000);  // every poll in between fails too
  const before = calls;
  answers = ['fail'];
  stale().querySelector('button').onclick();
  await advance(1);
  out.retryFailed = {asked: calls - before, shown: shown(), text: say(),
    button: stale().querySelector('button').textContent};
  answers = ['active'];
  stale().querySelector('button').onclick();
  await advance(1);
  out.recovered = {shown: shown()};
  return out;
}
main_().then(o => console.log(JSON.stringify(o)));
"""

RECS_BODY = r"""
const live = [];
function abRecsLive(on) { live.push(on); }
const reloads = [];
const location = {reload() { reloads.push(1); }, set href(v) {}};
let replies = [];
function fetch() {
  const next = replies.length ? replies.shift() : 'down';
  return next === 'down' ? Promise.reject(new Error('down'))
    : Promise.resolve({status: next.status, ok: next.status < 400, json: () => Promise.resolve(next.body)});
}
(async () => {
  const out = {};
  replies = [{status: 503, body: {}}, {status: 503, body: {}}, {status: 200, body: {refreshing: true}}];
  abRecsPoll('1');
  await advance(1);
  out.oneRefusal = {shown: shown(), live, reloads: reloads.length};  // a 503 is not "finished"
  await advance(6000);
  out.twoRefusals = {shown: shown()};
  replies = ['down', 'down'];
  await advance(30000);
  out.afterMany = {shown: shown(), text: say()};
  replies = [{status: 200, body: {refreshing: false, fetched_at: 0}}];
  stale().querySelector('button').onclick();
  await advance(1);
  out.recovered = {shown: shown(), live: live.slice(), reloads: reloads.length};
  console.log(JSON.stringify(out));
})();
"""


class StaleProgressIsShown(unittest.TestCase):
    """Item 4: a dead connection must not look like a stuck job."""

    @classmethod
    def setUpClass(cls):
        names = ["abStaleEl", "abAgo", "abStaleShow", "abStaleClear", "abPollStart"]
        nav = script_functions(web.NAV_SCRIPT, names, "const AB_STALE_AFTER = 3;\nlet abStaleTimer = 0;\n")
        recs = script_functions(
            web.DISCOVER_SCRIPT,
            ["abRecsPoll"],
            "let abRecsFails = 0, abRecsOk = Date.now(), abRecsTimer = 0;\n",
        )
        cls.poll = run_node(STALE_HARNESS % nav + POLL_BODY)
        cls.recs = run_node(STALE_HARNESS % (nav + "\n" + recs) + RECS_BODY)

    def test_two_failed_polls_say_nothing_three_do(self):
        self.assertFalse(self.poll["afterTwo"]["shown"])
        three = self.poll["afterThree"]
        self.assertTrue(three["shown"])
        self.assertEqual(three["button"], "Retry")

    def test_the_notice_names_the_last_update_and_does_not_claim_the_job_failed(self):
        text = self.poll["afterThree"]["text"]
        self.assertIn("Last updated less than a minute ago", text)
        self.assertIn("not necessarily stuck", text)
        for claim in ("failed", "Failed", "error", "stopped"):
            self.assertNotIn(claim, text)
        # five minutes later the same notice reads the age from the last answer that arrived
        self.assertIn("Last updated 5 minutes ago", self.poll["retryFailed"]["text"])

    def test_retry_asks_again_at_once_and_a_failed_retry_keeps_the_notice(self):
        retry = self.poll["retryFailed"]
        self.assertEqual(retry["asked"], 1)
        self.assertTrue(retry["shown"])
        self.assertEqual(retry["button"], "Retry")  # ready for another try, not stuck on "Retrying"

    def test_the_first_answer_clears_it(self):
        self.assertFalse(self.poll["recovered"]["shown"])

    def test_recommendation_polling_checks_the_status_and_stops_looking_finished_on_an_error(self):
        one = self.recs["oneRefusal"]
        self.assertEqual(one["live"], [])  # a 503 did not end "refreshing"
        self.assertEqual(one["reloads"], 0)
        self.assertFalse(one["shown"])
        self.assertFalse(self.recs["twoRefusals"]["shown"])

    def test_recommendation_polling_says_when_it_stopped_hearing_and_recovers(self):
        many = self.recs["afterMany"]
        self.assertTrue(many["shown"])
        self.assertIn("Suggestions is not updating", many["text"])
        self.assertFalse(self.recs["recovered"]["shown"])

    def test_recommendation_polling_waits_longer_after_each_failure(self):
        body = web.DISCOVER_SCRIPT
        self.assertIn("Math.min(30000, 6000 * abRecsFails)", body)
        self.assertEqual(body.count("setTimeout(() => abRecsPoll(before)"), 2)
        self.assertIn("clearTimeout(abRecsTimer)", body)  # Retry never starts a second chain

    def test_the_notice_is_one_persistent_live_region_in_the_page_styles(self):
        self.assertIn("role", web.NAV_SCRIPT[web.NAV_SCRIPT.index("function abStaleEl") :][:400])
        rule = css_block(".ab-stale")
        self.assertIn("display:flex", rule)
        self.assertIn("flex-wrap:wrap", rule)


class WishlistRowsSurvivePhoneWidths(unittest.TestCase):
    """Item 5. No browser here: the stylesheet and the row's structure are what can be checked."""

    ROW = {
        "asin": "B000000001",
        "title": "A Very Long Title " * 6 + "Volume One",
        "status": "error",
        "added_at": 1.0,
        "authors": ["Somebody With A Rather Long Name"],
        "note": "tracker said no",
        "search_title": "a custom title",
    }

    @staticmethod
    def phone() -> str:
        block = web.STYLES.split("@media(max-width:640px){", 1)[1]
        return block[: block.index("\n}\n")]

    def test_the_rules_apply_at_the_phone_breakpoint_and_only_to_wishlist_rows(self):
        phone = self.phone()
        for rule in (
            ".ab-disc-row[data-status]{flex-wrap:wrap",
            ".ab-disc-row[data-status] .ab-wl-acts{flex:1 1 ",
            ".ab-disc-row[data-status] .ab-disc-pill{margin-left:40px}",
        ):
            self.assertIn(rule, phone)
        # none of it leaks to the desktop layout or to the search results' rows
        desktop = web.STYLES.split("@media(max-width:640px){", 1)[0]
        self.assertNotIn("[data-status]", desktop.split(".ab-disc-row{", 1)[1].split(".ab-wl-edit", 1)[0])
        self.assertNotIn(
            "data-status=", re.sub(r"\s+", " ", web._disc_row({"asin": "B000000002", "title": "T"}, "search"))
        )

    def test_the_title_wraps_to_two_lines_instead_of_one_clipped_line(self):
        phone = self.phone()
        title = css_block(".ab-disc-row[data-status] .ab-disc-t", phone)
        self.assertIn("white-space:normal", title)
        self.assertIn("-webkit-line-clamp:2", title)
        self.assertIn("overflow-wrap:anywhere", title)
        self.assertIn("white-space:normal", css_block(".ab-disc-row[data-status] .ab-disc-a", phone))
        # the full title is still on hover
        self.assertIn('title="A Very Long Title', web._wishlist_row_html(self.ROW))

    def test_the_title_keeps_the_line_beside_the_cover_and_the_rest_wraps_under_it(self):
        phone = self.phone()
        self.assertIn(
            "flex:1 1 calc(100% - 40px)", css_block(".ab-disc-row[data-status] .ab-disc-meta", phone)
        )
        acts = css_block(".ab-disc-row[data-status] .ab-wl-acts", phone)
        self.assertIn("flex:1 1 calc(100% - 40px)", acts)  # 40 px margin + this = one whole line
        self.assertIn("margin-left:40px", acts)
        self.assertIn("flex-wrap:wrap", acts)
        html = web._wishlist_row_html(self.ROW)
        order = [
            html.index(part)
            for part in ("<img", 'class="ab-disc-meta"', 'class="ab-disc-pill', 'class="ab-wl-acts"')
        ]
        self.assertEqual(order, sorted(order))
        acts_html = html[html.index('class="ab-wl-acts"') :]
        for label in (">Retry<", "Edit title</button>", ">Remove<"):
            self.assertIn(label, acts_html)  # the three actions of a failed row, all in the one group

    def test_buttons_are_a_44px_target_on_a_phone(self):
        button = css_block(".ab-disc-row[data-status] button", self.phone())
        self.assertIn("min-height:44px", button)
        self.assertIn("height:auto", button)
        self.assertIn("height:28px", css_block(".ab-disc-row button"))  # the desktop size is untouched

    def test_the_page_gives_the_row_the_width_it_needs_at_320(self):
        phone = self.phone()
        self.assertIn(".ab-disc-wrap{padding:12px 12px 20px}", phone)
        self.assertIn(".ab-disc-panel{padding:10px}", phone)


class DiscoverBookDialogSurvivesPhoneWidths(unittest.TestCase):
    """2026-12-25-ux-14. At 320 the dialog's 40 px outer padding, 50 px of border and inner padding, the
    64 px kept clear for Close, the 96 px cover and the 16 px gap left the title and Add to wishlist 54 px.
    No browser here: the stylesheet arithmetic and the panel's structure are what can be checked."""

    ITEM = {"asin": "B000000003", "title": "A Rather Long Discover Title " * 4, "subtitle": "Book One"}

    @staticmethod
    def px(declarations: str, name: str) -> int:
        return int(re.search(r"(?:^|;)" + re.escape(name) + r":(\d+)(?:px)?(?:;|$)", declarations).group(1))

    def test_on_a_phone_the_text_goes_under_the_cover_with_no_close_margin(self):
        phone = WishlistRowsSurvivePhoneWidths.phone()
        head = css_block(".ab-bk-head", phone)
        self.assertIn("flex-direction:column", head)
        self.assertIn("margin-right:0", head)
        self.assertIn("align-self:stretch", css_block(".ab-bk-top", phone))
        button = css_block(".ab-bk-act .btn", phone)
        for rule in ("white-space:normal", "max-width:100%", "height:auto"):
            self.assertIn(rule, button)
        # the desktop header is unchanged: cover beside the text, Close's 64 px kept clear
        desktop = css_block(".ab-bk-head")
        self.assertIn("margin-right:64px", desktop)
        self.assertNotIn("flex-direction", desktop)

    def test_the_text_column_is_the_whole_content_width_at_320(self):
        phone = WishlistRowsSurvivePhoneWidths.phone()
        box = css_block(".ab-bkm-box")
        outer = 2 * 20  # .ab-bkm padding
        content = 320 - outer - 2 * 1 - 2 * 24
        self.assertIn("padding:20px", css_block(".ab-bkm:not([hidden])"))
        self.assertIn("padding:22px 24px", box)
        head = css_block(".ab-bk-head", phone)
        text = content - self.px(head, "margin-right")  # stacked: no cover, no gap beside the text
        self.assertEqual(text, 230)
        self.assertGreater(text, 54 * 4)
        # Close (absolute, 14 px in from the box's right edge) shares only the cover's line, and the cover
        # leaves it room there: 96 px of cover plus a ~60 px button fit in the content width
        self.assertEqual(self.px(css_block(".ab-bk-cov"), "width"), 96)
        self.assertLess(96 + 60 - (24 - 14), content)

    def test_the_cover_comes_first_and_the_title_and_action_share_the_text_block(self):
        with mock.patch.object(web.watcher_mod, "configured", return_value=True):
            html = web._disc_book_panel(dict(self.ITEM), "search")
        top = html[html.index('class="ab-bk-top"') :]
        self.assertLess(html.index(" ab-bk-cov"), html.index('class="ab-bk-top"'))
        for part in ('class="ab-bk-title"', 'class="ab-bk-sub"', 'class="ab-bk-act"', ">Add to wishlist<"):
            self.assertIn(part, top[: top.index('class="ab-bk-facts"')])


REFRESH_HARNESS = r"""
const focused = [];
const mkEl = (cls) => ({className: cls, textContent: '', tabIndex: 0, removed: false, children: [],
  focus() { focused.push(this.className); },
    remove() { this.removed = true; panel.children = panel.children.filter(c => c !== this); },
  querySelector() { return null; }});
const total = mkEl('ab-wl-total'), why = mkEl('ab-disc-why'), head = mkEl('head');
head.querySelector = sel => sel === '.ab-wl-total' ? total : null;
const panel = {rows: [], children: [head],
  querySelectorAll(sel) { return sel === '.ab-disc-row[data-status]' ? this.rows : []; },
  querySelector(sel) {
    if (sel === 'h3') return this.children.includes(head) ? head : null;
    if (sel === '.ab-wl-total') return total;
    if (sel === '.ab-disc-why') return why;
    if (sel === '.ab-disc-empty') return this.children.find(c => c.className === 'ab-disc-empty') || null;
    return null;
  },
  appendChild(el) { this.children.push(el); }};
const document = {querySelector: () => panel, createElement: () => mkEl('')};
%s
const setRows = statuses => { panel.rows = statuses.map(s => ({dataset: {status: s}})); };
const out = {};
setRows(['wanted', 'wanted', 'error', 'not_found', 'in_library']);
abWishlistRefresh(false);
out.five = {total: total.textContent, why: why.textContent, focused: focused.length};
setRows(['error']);
abWishlistRefresh(true);
out.one = {total: total.textContent, why: why.textContent, focused: focused.slice()};
setRows([]);
focused.length = 0;
abWishlistRefresh(true);
const empty = panel.children.find(c => c.className === 'ab-disc-empty');
out.none = {headGone: !panel.children.includes(head), empty: empty && empty.textContent,
  focused: focused.slice(),
            tabIndex: empty && empty.tabIndex};
console.log(JSON.stringify(out));
"""


class WishlistCountsAndEmptyState(unittest.TestCase):
    """Item 6."""

    @classmethod
    def setUpClass(cls):
        source = script_functions(
            web.DISCOVER_SCRIPT,
            ["abWishlistRefresh"],
            "const AB_WL_ORDER = ['wanted', 'downloading', 'downloaded', 'in_library', "
            "'not_found', 'error'];\n",
        )
        cls.out = run_node(REFRESH_HARNESS % source)

    def test_the_breakdown_counts_every_status_wanted_included_in_chip_order(self):
        five = self.out["five"]
        self.assertEqual(five["total"], "5 books")
        self.assertEqual(five["why"], "2 wanted · 1 in library · 1 not found · 1 error")
        self.assertEqual(five["focused"], 0)  # a refresh alone never moves focus

    def test_one_row_left_is_singular_and_focus_goes_to_the_heading(self):
        one = self.out["one"]
        self.assertEqual((one["total"], one["why"]), ("1 book", "1 error"))
        self.assertEqual(one["focused"], ["head"])

    def test_the_last_row_leaves_an_empty_note_that_takes_focus(self):
        none = self.out["none"]
        self.assertTrue(none["headGone"])
        self.assertEqual(none["empty"], "Your wishlist is empty.")  # the sentence the server already uses
        self.assertEqual(none["focused"], ["ab-disc-empty"])
        self.assertEqual(none["tabIndex"], -1)

    def test_every_change_that_moves_a_row_refreshes_the_heading(self):
        script = web.DISCOVER_SCRIPT

        def body(name):
            return function_source(script, name)

        self.assertIn("abWishlistRefresh(true)", body("abUnwant"))
        self.assertIn("abWishlistRefresh(false)", body("abRetry"))
        self.assertIn("abWishlistRefresh(false)", body("abRequeue"))
        self.assertIn("abWishlistRefresh(false)", body("abEditTitle"))
        for name in ("abRetry", "abRequeue"):
            self.assertIn(
                "abWishlistKeepFocus(row)", body(name)
            )  # the Retry button is gone: focus stays in the row

    def test_the_server_heading_is_wishlist_with_a_total_and_no_wanted_claim(self):
        state_dir = tempfile.TemporaryDirectory()
        self.addCleanup(state_dir.cleanup)
        state = State(pathlib.Path(state_dir.name))
        self.addCleanup(state.close)
        state.wishlist_add({"asin": "B000000001", "title": "One", "authors": ["A"], "origin": "search"})
        state.wishlist_add({"asin": "B000000002", "title": "Two", "authors": ["A"], "origin": "search"})
        state.connection.execute("UPDATE wishlist SET status='in_library' WHERE asin='B000000002'")
        html = web._discover_wishlist_body(state)
        self.assertIn(
            '<h3 id="ab-wl-head" tabindex="-1">Wishlist<span class="ab-wl-total">2 books</span>'
            '<span class="ab-disc-why">1 wanted &#183; 1 in library</span></h3>',
            html,
        )
        self.assertNotIn("books wanted", html)
        state.wishlist_remove("B000000001")
        state.wishlist_remove("B000000002")
        self.assertIn("Your wishlist is empty.", web._discover_wishlist_body(state))


EDIT_HARNESS = r"""
let active = null;
const log = [];
class El {
  constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.className = '';
                     this.hidden = false;
                     this.disabled = false; this.textContent = ''; this.value = ''; this.parent = null;
                     this.dataset = {}; this.isConnected = true; this.id = ''; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  getAttribute(k) { return this.attrs[k]; }
  append(...kids) { kids.forEach(k => this.appendChild(k)); }
  appendChild(k) { k.parent = this; this.children.push(k); return k; }
  after(k) {
    k.parent = this.parent;
    this.parent.children.splice(this.parent.children.indexOf(this) + 1, 0, k);
  }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter(c => c !== this);
             this.parent = null; this.isConnected = false; }
  focus() { active = this; log.push(this.label()); }
  select() {}
  label() { return this.tag === 'button' ? 'button:' + this.textContent : this.tag + (this.className
    ? '.' + this.className.split(' ')[0] : ''); }
  all() { return this.children.flatMap(c => [c, ...c.all()]); }
  querySelector(sel) {
    const want = sel.startsWith('.') ? c => c.className.split(' ').includes(sel.slice(1))
      : c => c.tag === sel;
    return this.all().find(want) || null;
  }
  closest() { return rowEl; }
  click() { if (this.onclick) this.onclick(); }
}
const document = {createElement: tag => new El(tag)};
const rowEl = new El('div');
rowEl.dataset = {asin: 'B000000001', search: 'Dune', status: 'not_found', custom: ''};
const meta = new El('div'); meta.className = 'ab-disc-meta';
const title = new El('div'); title.className = 'ab-disc-t';
meta.append(title);
rowEl.append(meta);
const editBtn = new El('button'); editBtn.textContent = 'Edit title';
const toasts = [];
function abToast(t) { toasts.push(t); }
const AB_DOWN = 'down';
function abWishlistRefresh() {}
const posts = [];
let answer = {ok: true, res: {item: {status: 'wanted', search_title: 'Dune Frank Herbert'}}};
function abPost(url, body) { posts.push(body.title); return Promise.resolve(answer); }
%s
const later = () => new Promise(r => setTimeout(r, 5));
const key = (el, k) => el.onkeydown({key: k});
(async () => {
  const out = {};
  abEditTitle(editBtn);
  const form = meta.querySelector('.ab-wl-edit');
  const input = form.querySelector('input');
  const hint = form.querySelector('.ab-wl-hint');
  const err = form.querySelector('.ab-wl-err');
  out.opened = {focus: active === input, hint: hint.textContent,
    describedby: input.getAttribute('aria-describedby'),
                hintId: hint.id, errHidden: err.hidden, errRole: err.getAttribute('role'),
                  prefilled: input.value};
  abEditTitle(editBtn);  // a second press goes to the open editor, not a second editor
  out.second = {editors: meta.all().filter(c => c.className === 'ab-wl-edit').length,
    focus: active === input};
  // 300 two-code-unit characters: 300 characters for the server, 600 for String.length
  input.value = '\u{1F4D6}'.repeat(300);
  key(input, 'Enter');
  await later();
  out.exactly300 = {posts: posts.length, closed: !form.isConnected, focus: log[log.length - 1]};
  abEditTitle(editBtn);
  const input2 = meta.querySelector('.ab-wl-edit').querySelector('input');
  const err2 = meta.querySelector('.ab-wl-edit').querySelector('.ab-wl-err');
  input2.value = 'x'.repeat(312);
  key(input2, 'Enter');
  await later();
  out.tooLong = {posts: posts.length, errHidden: err2.hidden, text: err2.textContent,
    invalid: input2.getAttribute('aria-invalid'),
                 describedby: input2.getAttribute('aria-describedby'), focus: active === input2};
  input2.value = 'x'.repeat(300);
  input2.oninput();
  out.corrected = {errHidden: err2.hidden, invalid: input2.getAttribute('aria-invalid') || null,
                   describedby: input2.getAttribute('aria-describedby')};
  answer = {ok: false, res: {error: 'The title must be at most 300 characters. Shorten it and save again.'}};
  const t0 = toasts.length;
  key(input2, 'Enter');
  await later();
  out.serverRefusal = {errHidden: err2.hidden, text: err2.textContent,
    saveEnabled: !meta.querySelector('.ab-wl-edit').querySelector('button').disabled,
                       focus: active === input2, toasts: toasts.length - t0};
  answer = {ok: true, res: {item: {status: 'wanted', search_title: 'x'}}};
  key(input2, 'Enter');
  await later();
  out.saved = {closed: !meta.querySelector('.ab-wl-edit'), focus: active === editBtn, posts: posts.length};
  abEditTitle(editBtn);
  key(meta.querySelector('.ab-wl-edit').querySelector('input'), 'Escape');
  out.escaped = {closed: !meta.querySelector('.ab-wl-edit'), focus: active === editBtn, posts: posts.length};
  abEditTitle(editBtn);
  meta.querySelector('.ab-wl-edit').all().filter(c => c.tag === 'button')[1].click();
  out.cancelled = {closed: !meta.querySelector('.ab-wl-edit'), focus: active === editBtn};
  answer = null;
  abEditTitle(editBtn);
  const input3 = meta.querySelector('.ab-wl-edit').querySelector('input');
  abPost = () => Promise.reject(new Error('down'));
  key(input3, 'Enter');
  await later();
  out.down = {text: meta.querySelector('.ab-wl-edit').querySelector('.ab-wl-err').textContent,
    focus: active === input3};
  console.log(JSON.stringify(out));
})();
"""


class SearchTitleEditing(unittest.TestCase):
    """Item 7: limits, hint, error and focus - driven the way a keyboard-only user drives it."""

    @classmethod
    def setUpClass(cls):
        source = script_functions(web.DISCOVER_SCRIPT, ["abEditTitle"], "const AB_TITLE_MAX = 300;\n")
        cls.out = run_node(
            EDIT_HARNESS.replace(
                "function abPost(url, body)", "let abPost = function (url, body)", 1
            ).replace("return Promise.resolve(answer); }", "return Promise.resolve(answer); };", 1)
            % source
        )

    def test_the_hint_is_always_there_and_describes_the_box(self):
        opened = self.out["opened"]
        self.assertEqual(
            opened["hint"], "Up to 300 characters. Leave it blank to search for the catalog title again."
        )
        self.assertEqual(opened["describedby"], opened["hintId"])
        self.assertTrue(opened["errHidden"])
        self.assertEqual(opened["errRole"], "alert")
        self.assertEqual(
            opened["prefilled"], "Dune"
        )  # the box starts filled, which is why a placeholder is not enough

    def test_opening_focuses_the_box_and_a_second_press_does_not_open_a_second_editor(self):
        self.assertTrue(self.out["opened"] and self.out["second"]["focus"])
        self.assertEqual(self.out["second"]["editors"], 1)

    def test_length_is_counted_in_characters_the_way_the_server_counts_them(self):
        # 300 emoji are 600 UTF-16 units but 300 characters: the server accepts them, so does the page
        self.assertEqual(self.out["exactly300"]["posts"], 1)
        self.assertTrue(self.out["exactly300"]["closed"])

    def test_a_title_over_the_limit_is_refused_before_it_is_sent_with_an_error_tied_to_the_box(self):
        long = self.out["tooLong"]
        self.assertEqual(long["posts"], 1)  # still only the earlier valid save
        self.assertFalse(long["errHidden"])
        self.assertIn("312 characters", long["text"])
        self.assertIn("Shorten it by 12", long["text"])
        self.assertEqual(long["invalid"], "true")
        self.assertEqual(len(long["describedby"].split()), 2)  # the hint and the error
        self.assertTrue(long["focus"])

    def test_correcting_the_title_clears_the_error_as_you_type(self):
        fixed = self.out["corrected"]
        self.assertTrue(fixed["errHidden"])
        self.assertIsNone(fixed["invalid"])
        self.assertEqual(len(fixed["describedby"].split()), 1)

    def test_a_refusal_from_the_server_lands_on_the_box_not_only_in_a_toast(self):
        refused = self.out["serverRefusal"]
        self.assertFalse(refused["errHidden"])
        self.assertIn("at most 300 characters", refused["text"])
        self.assertTrue(refused["saveEnabled"])
        self.assertTrue(refused["focus"])
        self.assertEqual(refused["toasts"], 0)

    def test_save_cancel_and_escape_all_return_focus_to_edit_title(self):
        for name in ("saved", "escaped", "cancelled"):
            with self.subTest(name):
                self.assertTrue(self.out[name]["closed"])
                self.assertTrue(self.out[name]["focus"])
        self.assertEqual(self.out["escaped"]["posts"], self.out["saved"]["posts"])  # Escape sent nothing

    def test_a_dead_connection_is_said_on_the_box(self):
        self.assertEqual(self.out["down"]["text"], "down")  # AB_DOWN in the harness
        self.assertTrue(self.out["down"]["focus"])

    def test_the_editor_styles_exist(self):
        self.assertIn("flex:1 1 100%", css_block(".ab-wl-hint,.ab-wl-err"))
        self.assertIn("var(--ab-red)", css_block(".ab-wl-err"))
        self.assertIn(".ab-wl-err[hidden]{display:none}", web.STYLES)

    def test_the_server_limit_the_page_mirrors_is_still_300_characters(self):
        import inspect

        source = inspect.getsource(web.Handler._handle_wishlist_title)
        self.assertIn("len(title) > 300", source)  # len() of a str counts characters, as Array.from does


if __name__ == "__main__":
    unittest.main()

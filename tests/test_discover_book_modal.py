"""Click a book in Discover and read its summary.

2a  discover.product_dict carries the description (and the publisher the window shows)
2b  GET /api/discover/book?asin= answers a finished fragment from catalog_seen, 404 for an unknown ASIN
2c  #ab-disc-book is a hidden dialog on the page; the script opens it on a click, closes on Escape / Close,
    moves focus in and back, shows "Loading" while it waits, and asks for nothing at page load
2d  Discover still works: rows keep their other actions, and the wishlist page is untouched

The page script is read as text and, where behaviour matters, run under node against a fake document.
"""

import json
import re
import shutil
import subprocess
import unittest
from html.parser import HTMLParser
from unittest import mock

from audiobind import catalog, discover, series, web
from audiobind.catalog import Product
from audiobind.config import CONFIG
from audiobind.state import UnitState
from tests.tracker_cfg import tracker_cfg

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase

ASIN = "B08G9PRS1K"
SUMMARY = "Ryland Grace wakes alone on a spaceship.\nHe must save <b>everyone</b> & the Earth."


def full_product(**extra) -> Product:
    fields = dict(
        asin=ASIN, title="Project Hail Mary", subtitle="A Novel", authors=["Andy Weir"],
        narrators=["Ray Porter"], series="Hail Mary", sequence="1", hours=16.2, language="english",
        year="2021", publisher="Audible Studios", summary=SUMMARY,
        image="https://m.media-amazon.com/images/I/x.jpg", genres=["Science Fiction", "Space Opera"],
    )
    fields.update(extra)
    return Product(**fields)


class TestProductDict(unittest.TestCase):
    """2a"""

    def test_the_summary_is_carried_and_json_safe(self):
        row = discover.product_dict(full_product())
        self.assertEqual(row["summary"], SUMMARY)
        self.assertEqual(row["publisher"], "Audible Studios")
        self.assertEqual(json.loads(json.dumps(row))["summary"], SUMMARY)

    def test_a_product_without_one_gets_an_empty_string_not_none(self):
        row = discover.product_dict(Product(asin=ASIN, title="T"))
        self.assertEqual((row["summary"], row["publisher"]), ("", ""))
        row = discover.product_dict(full_product(summary=None))
        self.assertEqual(row["summary"], "")

    def test_an_enormous_summary_is_capped(self):
        row = discover.product_dict(full_product(summary="x" * 50_000))
        self.assertEqual(len(row["summary"]), discover.MAX_SUMMARY)


class BookCase(LiveServerCase):
    def setUp(self):
        super().setUp()
        patch = tracker_cfg("x")  # the watcher is on: Add to wishlist exists
        patch.start()
        self.addCleanup(patch.stop)
        refresh = mock.patch.object(series.REFRESHER, "schedule", return_value=False)
        refresh.start()
        self.addCleanup(refresh.stop)
        saved = CONFIG.state_dir
        CONFIG.state_dir = self.root / "state"
        self.addCleanup(setattr, CONFIG, "state_dir", saved)
        # the catalogue must never be asked by anything in these tests
        net = mock.patch.object(catalog, "_get_json", side_effect=AssertionError("the catalog was asked"))
        net.start()
        self.addCleanup(net.stop)

    def seen(self, **extra) -> None:
        self.state.catalog_seen_put([discover.product_dict(full_product(**extra))])

    def book(self, asin=ASIN, query=""):
        return self.request(f"/api/discover/book?asin={asin}{query}", headers={})


class TestBookEndpoint(BookCase):
    """2b"""

    def test_it_returns_every_field_as_a_finished_fragment(self):
        self.seen()
        status, body = self.book()
        self.assertEqual(status, 200)
        self.assertEqual(body["asin"], ASIN)
        html = body["html"]
        for text in ("Project Hail Mary", "A Novel", "Andy Weir", "Ray Porter", "Hail Mary #1", "16.2 hours",
                     "2021", "Audible Studios", "Science Fiction, Space Opera",
                     "Ryland Grace wakes alone on a spaceship."):
            with self.subTest(text=text):
                self.assertIn(text, html)
        self.assertIn("<dt>Narrator</dt>", html)
        self.assertIn("ab-cover-ph", html)  # the same placeholder treatment as the rows
        self.assertIn(f"/cover?asin={ASIN}", html)
        self.assertIn(f'data-asin="{ASIN}"', html)  # what Add to wishlist reads

    def test_the_summary_is_escaped_and_split_into_paragraphs(self):
        self.seen(title="<script>alert(1)</script>")
        html = self.book()[1]["html"]
        self.assertNotIn("<script>", html)
        self.assertNotIn("<b>everyone</b>", html)
        self.assertIn("&lt;b&gt;everyone&lt;/b&gt; &amp; the Earth.", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertEqual(html.count("<p>"), 2)
        self.assertNotRegex(html, r"(?i)\sstyle\s*=")
        self.assertNotRegex(html, r"(?i)\sonclick\s*=")

    def test_an_attribute_hostile_title_stays_inside_its_attribute(self):
        self.seen(title='x" onmouseover="alert(1)')
        html = self.book()[1]["html"]
        names = set()

        class Collect(HTMLParser):
            def handle_starttag(self, tag, attrs):
                names.update(name for name, _ in attrs)

        Collect().feed(html)
        self.assertNotIn("onmouseover", names)  # the quote did not end an attribute and start a new one
        self.assertIn("aria-label=\"Add to wishlist: x&quot; onmouseover=&quot;alert(1)\"", html)

    def test_add_to_wishlist_is_offered_for_a_book_nobody_owns(self):
        self.seen()
        html = self.book()[1]["html"]
        self.assertIn(">Add to wishlist</button>", html)
        self.assertIn("data-on-click=\"abWant(this,'search')\"", html)
        self.assertNotIn("In your library", html)

    def test_the_origin_is_one_the_page_uses_and_nothing_else(self):
        self.seen()
        self.assertIn("abWant(this,'for_you')", self.book(query="&origin=for_you")[1]["html"])
        self.assertIn("abWant(this,'search')", self.book(query="&origin=%27%29%3Balert%281")[1]["html"])

    def test_an_owned_book_says_so_and_offers_no_add(self):
        self.seen()
        detail = json.dumps({"match": {"asin": ASIN, "title": "Project Hail Mary", "authors": ["Andy Weir"]}})
        self.state.save(UnitState(path="Weir/PHM", status="converted", asin=ASIN, title="Project Hail Mary",
                                  author="Andy Weir", detail=detail, output=""))
        html = self.book()[1]["html"]
        self.assertIn("In your library", html)
        self.assertNotIn("Add to wishlist", html)

    def test_a_wanted_book_shows_the_marker_not_the_button(self):
        self.seen()
        self.state.wishlist_add({"asin": ASIN, "title": "Project Hail Mary", "authors": ["Andy Weir"]})
        html = self.book()[1]["html"]
        self.assertIn("On your wishlist", html)
        self.assertNotIn("Add to wishlist", html)

    def test_a_row_stored_before_summaries_existed_still_renders(self):
        old = discover.product_dict(full_product())
        for key in ("summary", "publisher"):
            old.pop(key)
        self.state.catalog_seen_put([old])
        status, body = self.book()
        self.assertEqual(status, 200)
        self.assertIn("The catalog gave no description", body["html"])

    def test_an_unknown_asin_is_a_readable_404(self):
        for asin in ("B0NOTSEEN1", "not-an-asin", ""):
            with self.subTest(asin=asin):
                status, body = self.book(asin)
                self.assertEqual(status, 404)
                self.assertIn("Search for it again", body["error"])
                self.assertNotIn("html", body)

    def test_the_lookup_is_case_insensitive_and_never_asks_the_catalog(self):
        self.seen()
        status, body = self.book(ASIN.lower())
        self.assertEqual((status, body["asin"]), (200, ASIN))  # _get_json raises if anything asked

    def test_a_signed_out_request_is_refused(self):
        self.seen()
        status, _ = self.request(f"/api/discover/book?asin={ASIN}", headers={"Cookie": ""}, raw=True)
        self.assertEqual(status, 401)


class TestModalMarkup(BookCase):
    """2c: the dialog on the page, and what a result row carries to open it"""

    def page(self, tab="search") -> str:
        return web.render_discover(self.state, tab)

    def test_the_dialog_is_hidden_on_load_and_labelled(self):
        html = self.page()
        tag = re.search(r'<div[^>]*\bid="ab-disc-book"[^>]*>', html)
        self.assertIsNotNone(tag)
        tag = tag.group(0)
        self.assertRegex(tag, r"\bhidden\b")
        self.assertIn('role="dialog"', tag)
        self.assertIn('aria-modal="true"', tag)
        self.assertIn('aria-labelledby="ab-disc-book-title"', tag)
        self.assertIn('aria-label="Book details"', tag)  # the name until a book's own heading arrives
        self.assertIn('id="ab-disc-book-close"', html)
        self.assertIn('data-on-click="abDiscBookClose()"', html)

    def test_the_dialog_markup_has_no_style_inline_handler_or_javascript_url(self):
        html = self.page()
        start = html.index('id="ab-disc-book"')
        piece = html[start: html.index("</div></div>", start) + 12]
        self.assertNotRegex(piece, r"(?i)\sstyle\s*=")
        self.assertNotRegex(piece, r"(?i)\son[a-z]+\s*=")
        self.assertNotIn("javascript:", html)
        self.assertNotRegex(html, r"(?i)\sonclick\s*=")

    def test_the_dialog_is_on_discover_and_not_on_the_wishlist(self):
        self.assertIn('id="ab-disc-book"', self.page("search"))
        self.assertNotIn('id="ab-disc-book"', self.page("wishlist"))

    def test_a_result_row_opens_the_window_from_its_title_and_its_cover(self):
        item = {"asin": ASIN, "title": "Project Hail Mary", "authors": ["Andy Weir"], "hours": 16.2}
        row = web._disc_row(item, "for_you")
        self.assertIn('<a class="ab-disc-link" href="#ab-disc-book" aria-haspopup="dialog" '
                      'data-prevent-click data-on-click="abDiscBook(this)" data-origin="for_you">'
                      "Project Hail Mary</a>", row)
        self.assertRegex(row, r'<span class="ab-cover-ph ab-disc-cov" data-on-click="abDiscBook\(this\)" '
                              r'data-origin="for_you">')
        self.assertNotRegex(row, r"(?i)\sonclick\s*=|\sstyle\s*=")
        # the row's own action is still the only <button> in it
        self.assertEqual(row.count("<button"), 1)
        self.assertIn('data-on-click="abWant(this,\'for_you\')"', row)

    def test_a_row_with_no_asin_has_nothing_to_open(self):
        row = web._disc_row({"asin": "", "title": "Mystery", "authors": []}, "search")
        self.assertNotIn("abDiscBook", row)
        self.assertIn("Mystery", row)

    def test_a_hostile_title_cannot_leave_the_link(self):
        row = web._disc_row({"asin": ASIN, "title": '<img src=x onerror=alert(1)>"', "authors": []}, "search")
        self.assertNotIn("<img src=x", row)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", row)

    def test_the_handler_names_are_ones_the_delegate_will_call(self):
        # delegated handlers only run for names the page delegate allows: ab + capital letter
        allowed = re.compile(r"^ab[A-Z][A-Za-z0-9_]*$")
        for name in ("abDiscBook", "abDiscBookClose", "abDiscBookBackdrop"):
            self.assertRegex(name, allowed)
            self.assertIn(f"function {name}(", web.DISCOVER_SCRIPT)

    def test_the_stylesheet_hides_the_dialog_until_it_is_shown(self):
        self.assertRegex(web.STYLES, r"\.ab-bkm:not\(\[hidden\]\)\s*\{display:flex;position:fixed")
        # a cover that fails inside the window leaves the placeholder, not a broken-image icon
        self.assertIn(".ab-bk-cov img.ab-gone{visibility:hidden}", web.STYLES)


class TestModalScript(unittest.TestCase):
    """2c, read from the generated script"""

    script = web.DISCOVER_SCRIPT

    def test_nothing_asks_for_a_book_at_page_load(self):
        # the only mention of the route is inside abDiscBook, which only a click calls
        self.assertEqual(self.script.count("fetch('/api/discover/book"), 1)
        start = self.script.index("function abDiscBook(")
        end = self.script.index("function abDiscBookClose(")
        self.assertIn("fetch('/api/discover/book", self.script[start:end])
        loaders = re.findall(r"addEventListener\('(?:DOMContentLoaded|load)'[\s\S]*?\n\}\);", self.script)
        for loader in loaders:
            self.assertNotIn("abDiscBook", loader)
            self.assertNotIn("/api/discover/book", loader)

    def test_it_handles_escape_and_close_and_says_loading(self):
        self.assertIn("e.key === 'Escape'", self.script)
        self.assertIn("abDiscBookClose()", self.script)
        self.assertIn("'Loading\\u2026'", self.script)
        self.assertIn("close.focus()", self.script)
        self.assertIn("back.focus()", self.script)

    def test_the_page_script_has_no_inline_handler_or_javascript_url_for_it(self):
        start = self.script.index("function abBookSay(")
        end = self.script.index("// ---- a search is a job")
        block = self.script[start:end]
        self.assertNotIn("javascript:", block)
        self.assertNotIn(".onclick", block)
        self.assertNotIn("eval(", block)

    def test_a_wishlist_add_from_the_window_updates_the_rows_behind_it(self):
        self.assertIn("function abWantRows(", self.script)
        self.assertIn("abWantRows(row.dataset.asin, row)", self.script)


HARNESS = r"""
const focusLog = [], fetches = [], listeners = {};
let pending = [];
function mk(id) {
  return {id, hidden: true, innerHTML: '', className: '', attrs: {}, children: [], _t: '',
          get textContent() { return this._t; },
          set textContent(v) { this._t = v; if (v === '') this.children = []; },
          isConnected: true, focus() { focusLog.push(id); },
          setAttribute(k, v) { this.attrs[k] = v; }, appendChild(c) { this.children.push(c); },
          contains() { return true; }, querySelectorAll() { return []; }};
}
const els = {'ab-disc-book': mk('modal'), 'ab-disc-book-body': mk('body'), 'ab-disc-book-close': mk('close')};
const document = {getElementById: id => els[id] || null, createElement: () => mk('p'),
                  addEventListener: (type, fn) => { listeners[type] = fn; }, activeElement: null};
const AB_DOWN = 'Audiobind did not answer';
const location = {href: ''};
function fetch(url) { fetches.push(url); return new Promise(resolve => pending.push(resolve)); }
const answer = (status, body) => ({status, ok: status < 400, json: () => Promise.resolve(body)});
%s
const later = () => new Promise(r => setTimeout(r, 5));
function opener(asin, origin) {
  const link = mk('title-link');
  const row = {dataset: {asin}, querySelector: sel => (sel === '.ab-disc-link' ? link : null)};
  return {link, el: {closest: () => row, dataset: {origin: origin || ''}, focus() { focusLog.push('cover'); },
                      isConnected: true}};
}
(async () => {
  const out = {};
  out.fetchesAtLoad = fetches.length;
  const a = opener('B08G9PRS1K', 'for_you');
  abDiscBook(a.el);
  out.loading = {hidden: els['ab-disc-book'].hidden, text: els['ab-disc-book-body'].children[0].textContent,
                 role: els['ab-disc-book-body'].children[0].attrs.role, focus: focusLog.slice(),
                 fetches: fetches.slice()};
  pending.shift()(answer(200, {html: '<p>the panel</p>'}));
  await later();
  out.filled = els['ab-disc-book-body'].innerHTML;
  listeners.keydown({key: 'Escape', preventDefault() { focusLog.push('prevented'); }});
  out.closed = {hidden: els['ab-disc-book'].hidden, focus: focusLog.slice()};
  // an answer that arrives after the window was closed is dropped
  els['ab-disc-book-body'].innerHTML = 'untouched';
  abDiscBook(a.el);
  abDiscBookClose();
  pending.shift()(answer(200, {html: '<p>late</p>'}));
  await later();
  out.late = els['ab-disc-book-body'].innerHTML;
  // a 404 is said in the window, readable
  abDiscBook(opener('B0NOTSEEN1').el);
  pending.shift()(answer(404, {error: 'That book is not in what Discover has shown here.'}));
  await later();
  const err = els['ab-disc-book-body'].children[0];
  out.notFound = {text: err.textContent, cls: err.className, role: err.attrs.role,
                  hidden: els['ab-disc-book'].hidden};
  // the network is down
  abDiscBookClose();
  abDiscBook(opener('B08G9PRS1K').el);
  pending.shift()(Promise.reject(new Error('down')));
  await later();
  out.down = els['ab-disc-book-body'].children[0].textContent;
  abDiscBookBackdrop({target: {id: 'something-inside'}});
  out.insideClickKeepsItOpen = !els['ab-disc-book'].hidden;
  abDiscBookBackdrop({target: {id: 'ab-disc-book'}});
  out.backdropCloses = els['ab-disc-book'].hidden;
  out.fetchUrls = fetches.slice();
  console.log(JSON.stringify(out));
})();
"""


def node_script(source: str) -> dict:
    node = shutil.which("node")
    assert node, "node is required to run the page-script tests"
    done = subprocess.run([node, "-e", source], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


class TestModalRunsUnderNode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        script = web.DISCOVER_SCRIPT
        start = script.index("let abBookSeq = 0;")
        end = script.index("// ---- a search is a job")
        cls.out = node_script(HARNESS % script[start:end])

    def test_nothing_was_fetched_by_loading_the_script(self):
        self.assertEqual(self.out["fetchesAtLoad"], 0)

    def test_opening_shows_loading_moves_focus_in_and_asks_once(self):
        loading = self.out["loading"]
        self.assertFalse(loading["hidden"])
        self.assertEqual(loading["text"], "Loading…")
        self.assertEqual(loading["role"], "status")
        self.assertEqual(loading["focus"], ["close"])
        self.assertEqual(loading["fetches"], ["/api/discover/book?asin=B08G9PRS1K&origin=for_you"])

    def test_the_answer_replaces_the_loading_line(self):
        self.assertEqual(self.out["filled"], "<p>the panel</p>")

    def test_escape_closes_and_gives_focus_back_to_the_clicked_title(self):
        self.assertTrue(self.out["closed"]["hidden"])
        self.assertEqual(self.out["closed"]["focus"], ["close", "prevented", "title-link"])

    def test_an_answer_after_close_is_dropped(self):
        self.assertEqual(self.out["late"], "untouched")

    def test_a_404_is_shown_in_the_window_as_an_alert(self):
        nf = self.out["notFound"]
        self.assertEqual(nf["text"], "That book is not in what Discover has shown here.")
        self.assertEqual((nf["cls"], nf["role"], nf["hidden"]), ("ab-bkm-err", "alert", False))

    def test_a_dropped_connection_is_said_in_the_window(self):
        self.assertEqual(self.out["down"], "Audiobind did not answer")

    def test_the_backdrop_closes_it_and_a_click_inside_does_not(self):
        self.assertTrue(self.out["insideClickKeepsItOpen"])
        self.assertTrue(self.out["backdropCloses"])

    def test_an_origin_the_row_does_not_name_is_search(self):
        self.assertIn("/api/discover/book?asin=B0NOTSEEN1&origin=search", self.out["fetchUrls"])


class TestDiscoverStillWorks(BookCase):
    """2d"""

    def test_the_search_shell_chips_and_wishlist_page_still_render(self):
        search = web.render_discover(self.state, "search")
        self.assertIn('class="ab-disc-genres"', search)
        self.assertIn('class="ab-disc-form"', search)
        wishlist = web.render_discover(self.state, "wishlist")
        self.assertIn("Your wishlist is empty.", wishlist)
        self.assertNotIn("abDiscBook(", wishlist)

    def test_a_search_result_row_keeps_its_actions_and_series_text(self):
        row = web._disc_row({"asin": ASIN, "title": "Project Hail Mary", "authors": ["Andy Weir"],
                             "series": "Hail Mary", "sequence": "1", "hours": 16.2, "year": "2021"}, "search")
        self.assertIn("Hail Mary #1", row)
        self.assertIn(">Add to wishlist</button>", row)
        self.assertIn('data-asin="%s"' % ASIN, row)

    def test_the_script_asks_for_nothing_new_at_load(self):
        # the page-load fetches are the same two as before: recommendations and the search job
        for url in re.findall(r"fetch\('(/api/[a-z/-]+)'", web.DISCOVER_SCRIPT):
            self.assertNotEqual(url, "/api/discover/book")


if __name__ == "__main__":
    unittest.main()

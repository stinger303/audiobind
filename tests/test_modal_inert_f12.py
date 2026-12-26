"""audiobind-F12: an open window makes the page behind it inert.

The permanent-delete confirm, the library book window, the Discover book window, the wishlist confirm and the
Settings layout confirm are all ``aria-modal`` divs. A keydown Tab handler wraps focus inside each, but only
for a Tab pressed inside the page: Tab back from the address bar, a screen reader's browse mode and
find-in-page still reached the buttons behind the delete confirm. NAV_SCRIPT's ``abInertSync`` now sets
``inert`` on everything outside the topmost open window, and every open and close path calls it - a close
BEFORE focus goes back, since focus() on an inert element does nothing.

The real script text runs under node against a small fake document.
"""

import json
import re
import shutil
import subprocess
import unittest

from audiobind import web


def _slice(script: str, start: str, end: str) -> str:
    a = script.index(start)
    return script[a:script.index(end, a)]


HELPER = _slice(web.NAV_SCRIPT, "const AB_MODAL_IDS", "function abPlaceLocked")

DOM = r"""
const focusLog = [];
const byId = {};
function el(tag, id, kids) {
  const e = {tagName: tag, id: id || '', hidden: false, inert: false, parentElement: null, children: [],
             isConnected: true, disabled: false, dataset: {}, style: {}, textContent: '',
             setAttribute() {}, appendChild() {}, contains: () => true, querySelectorAll: () => [],
             focus() { focusLog.push({id: this.id, inert: this.inert || inertUp(this)}); }};
  (kids || []).forEach(k => { k.parentElement = e; e.children.push(k); });
  if (id) byId[id] = e;
  return e;
}
// focus() is refused when the element or any ancestor is inert
function inertUp(e) {
  for (let p = e.parentElement; p; p = p.parentElement) if (p.inert) return true;
  return false;
}
function inertIds() {
  const out = [];
  (function walk(e) { if (e.inert) out.push(e.id || e.tagName); e.children.forEach(walk); })(document.body);
  return out.sort();
}
let document = {addEventListener() {}, getElementById: () => null};  // the page is built later
function page(kids) {
  const body = el('BODY', 'body', kids);
  document = {body, getElementById: id => byId[id] || null, addEventListener() {}, activeElement: null};
}
"""

LIBRARY = DOM + HELPER + r"""
let abDeleteTrigger = null;
""" + _slice(web.SCRIPT, "let abDeleteBusy = false;", "function abModalConfirm()") + r"""
const row = el('TR', 'row');
const kebabDelete = el('BUTTON', 'row-delete');
const bookDelete = el('BUTTON', 'book-delete');
const already = el('DIV', 'already-inert');
page([el('ASIDE', 'rail'), el('DIV', 'scrim'),
      el('MAIN', 'main', [el('HEADER', 'top'), el('TABLE', 'books', [row, kebabDelete]), already]),
      el('DIV', 'ab-toast'),
      el('DIV', 'ab-bookwin', [el('DIV', 'bw-scrim'), el('DIV', 'bw-dialog', [bookDelete])]),
      el('DIV', 'ab-modal', [el('DIV', 'm-backdrop'), el('DIV', 'm-dialog', [el('BUTTON', 'ab-modal-cancel'),
        el('BUTTON', 'ab-modal-confirm'), el('BUTTON', 'ab-modal-keep')])]),
      el('SCRIPT', 's1')]);
byId['ab-modal-title'] = el('H3'); byId['ab-modal-warning'] = el('P');
already.inert = true;  // someone else's inert is not ours to clear
byId['ab-bookwin'].hidden = true;
byId['ab-modal'].hidden = true;
const out = {};
abInertSync();
out.closed = inertIds();
// the confirm opened from a row
byId['ab-modal'].hidden = false; abInertSync();
out.confirm = inertIds();
abDeleteTrigger = kebabDelete;
abModalCancel();
out.afterCancel = inertIds();
out.cancelFocus = focusLog.slice();
// the book window, then the confirm over it, then the confirm closes: the window is live again
byId['ab-bookwin'].hidden = false; abInertSync();
out.book = inertIds();
byId['ab-modal'].hidden = false; abInertSync();
out.confirmOverBook = inertIds();
abDeleteTrigger = bookDelete;
focusLog.length = 0;
abModalCancel();
out.backToBook = inertIds();
out.bookFocus = focusLog.slice();
console.log(JSON.stringify(out));
"""

DISCOVER = DOM + HELPER + r"""
const AB_DOWN = 'down';
function fetch() { return new Promise(() => {}); }
""" + _slice(web.DISCOVER_SCRIPT, "let abBookSeq = 0;", "// ---- a search is a job") \
    + _slice(web.DISCOVER_SCRIPT, "let abAskDone = null;", "function abModalCancel()") + r"""
const link = el('A', 'title-link');
const unwant = el('BUTTON', 'unwant');
page([el('ASIDE', 'rail'), el('DIV', 'scrim'),
      el('MAIN', 'main', [el('HEADER', 'top'), el('DIV', 'wrap', [el('SECTION', 'results', [link, unwant]),
        el('DIV', 'ab-disc-book', [el('DIV', 'box', [el('BUTTON', 'ab-disc-book-close'),
                                                       el('DIV', 'ab-disc-book-body')])]),
        el('DIV', 'ab-modal', [el('DIV', 'm-dialog', [el('BUTTON', 'ab-modal-cancel'),
                                                     el('BUTTON', 'ab-modal-confirm')])])])]),
      el('DIV', 'ab-toast')]);
byId['ab-modal-title'] = el('H3'); byId['ab-modal-warning'] = el('P');
byId['ab-disc-book'].hidden = true;
byId['ab-modal'].hidden = true;
document.createElement = () => el('P');
const out = {};
const rowEl = {dataset: {asin: 'B08G9PRS1K'}, querySelector: () => link};
abDiscBook({closest: () => rowEl, dataset: {}});
out.book = inertIds();
out.openFocus = focusLog.slice();
focusLog.length = 0;
abDiscBookClose();
out.afterClose = inertIds();
out.closeFocus = focusLog.slice();
focusLog.length = 0;
abAsk(unwant, 'Remove?', ['It goes.'], 'Remove');
out.ask = inertIds();
abAskDone(false);
out.afterAsk = inertIds();
out.askFocus = focusLog.slice();
console.log(JSON.stringify(out));
"""


def run_node(source: str) -> dict:
    node = shutil.which("node")
    assert node, "node is required to run the page-script tests"
    done = subprocess.run([node, "-e", source], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


class TestLibraryPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run_node(LIBRARY)

    def test_nothing_is_inert_while_no_window_is_open(self):
        self.assertEqual(self.out["closed"], ["already-inert"])

    def test_the_delete_confirm_makes_the_rail_page_and_book_window_inert(self):
        self.assertEqual(self.out["confirm"], ["ab-bookwin", "already-inert", "main", "rail", "scrim"])

    def test_cancel_clears_only_its_own_inert_and_then_returns_focus(self):
        self.assertEqual(self.out["afterCancel"], ["already-inert"])
        self.assertEqual(self.out["cancelFocus"], [{"id": "row-delete", "inert": False}])

    def test_the_book_window_makes_the_page_inert_but_not_itself(self):
        # the hidden confirm is inert too: the next sync clears it before it can open
        self.assertEqual(self.out["book"], ["ab-modal", "already-inert", "main", "rail", "scrim"])

    def test_a_confirm_over_the_book_window_makes_the_window_inert_too(self):
        self.assertEqual(self.out["confirmOverBook"],
                         ["ab-bookwin", "already-inert", "main", "rail", "scrim"])

    def test_closing_the_confirm_gives_the_book_window_back_with_focus(self):
        self.assertEqual(self.out["backToBook"], ["ab-modal", "already-inert", "main", "rail", "scrim"])
        self.assertEqual(self.out["bookFocus"], [{"id": "book-delete", "inert": False}])


class TestDiscoverPage(unittest.TestCase):
    """The Discover book window and the wishlist confirm sit inside <main>: main itself must stay live."""

    @classmethod
    def setUpClass(cls):
        cls.out = run_node(DISCOVER)

    def test_the_book_window_inerts_its_surroundings_not_its_ancestors(self):
        self.assertEqual(self.out["book"], ["ab-modal", "rail", "results", "scrim", "top"])
        self.assertEqual(self.out["openFocus"], [{"id": "ab-disc-book-close", "inert": False}])

    def test_closing_it_clears_inert_before_focus_goes_back(self):
        self.assertEqual(self.out["afterClose"], [])
        self.assertEqual(self.out["closeFocus"], [{"id": "title-link", "inert": False}])

    def test_the_wishlist_confirm_does_the_same(self):
        self.assertEqual(self.out["ask"], ["ab-disc-book", "rail", "results", "scrim", "top"])
        self.assertEqual(self.out["afterAsk"], [])
        self.assertEqual(self.out["askFocus"], [{"id": "ab-modal-cancel", "inert": False},
                                                {"id": "unwant", "inert": False}])


class TestEveryOpenAndCloseSyncs(unittest.TestCase):
    """Every line that shows or hides one of the windows is followed by abInertSync before anything else."""

    TOGGLE = re.compile(
        r"(?:modal|win|getElementById\('ab-(?:modal|bookwin|disc-book)'\))\.hidden = (?:true|false);")

    def test_each_toggle_is_followed_by_a_sync(self):
        seen = 0
        for name in ("SCRIPT", "DISCOVER_SCRIPT", "LIBRARY_SCRIPT"):
            lines = getattr(web, name).splitlines()
            for i, line in enumerate(lines):
                if not self.TOGGLE.search(line):
                    continue
                seen += 1
                with self.subTest(script=name, line=line.strip()):
                    self.assertIn("abInertSync()", lines[i + 1])
        self.assertGreaterEqual(seen, 12)

    def test_the_helper_is_on_every_page(self):
        self.assertIn("function abInertSync()", web.NAV_SCRIPT)
        for page in (web.PAGE, web.SETTINGS_PAGE):
            self.assertIn("{nav_src}", page)


if __name__ == "__main__":
    unittest.main()

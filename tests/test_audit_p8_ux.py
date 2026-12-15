"""AUDIT-P8 UX items. One class per item; the page script is run under node where behaviour matters,
and the stylesheet is read as text where the fix is CSS (there is no browser in the test environment)."""

import json
import re
import shutil
import subprocess
import unittest

from audiobind import web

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
        body = web.SCRIPT[start:web.SCRIPT.index("return new Promise", start)]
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
  out.failed = await scenario('not_found', {pill: 'NOT FOUND', note: 'no good match in 5 searches'}, 'cancel');
  out.flight = await scenario('downloading', {custom: 'X'}, 'cancel');
  console.log(JSON.stringify(out));
})();
"""


class RemovingARowThatHoldsInformationAsks(unittest.TestCase):
    """Item 2: a custom search title or a failure record is named before it is discarded."""

    @classmethod
    def setUpClass(cls):
        names = ["abWishlistInFlight", "abWishlistTitle", "abAsk", "abModalCancel", "abModalConfirm",
                 "abWishlistLoses", "abUnwant"]
        script = web.DISCOVER_SCRIPT
        start = script.index("document.addEventListener('keydown', e => {\n  if (e.key === 'Escape' && abAskDone)")
        escape = script[start:script.index("});", start) + 3]  # the page's own Escape listener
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
        row = {"asin": "B000000001", "title": "Dune", "status": "wanted", "added_at": 1.0, "authors": [],
               "search_title": 'Dune "Frank" Herbert'}
        self.assertIn('data-custom="Dune &quot;Frank&quot; Herbert"', web._wishlist_row_html(row))
        row["search_title"] = ""
        self.assertIn('data-custom=""', web._wishlist_row_html(row))

    def test_the_wishlist_page_ships_the_dialog_the_script_needs(self):
        for needle in ('id="ab-modal"', 'id="ab-modal-title"', 'id="ab-modal-warning"',
                       'id="ab-modal-confirm"', 'id="ab-modal-cancel"'):
            self.assertIn(needle, web.WISHLIST_CONFIRM_DIALOG)
        self.assertIn('data-on-click="abModalCancel()"', web.WISHLIST_CONFIRM_DIALOG)


if __name__ == "__main__":
    unittest.main()

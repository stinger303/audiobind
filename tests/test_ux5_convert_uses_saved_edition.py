"""2026-12-25-ux-5: Convert never ignores an ASIN the operator just pasted.

The advice said "paste its ASIN, then press Convert", but only Choose the exact Audible edition
(set_asin) reads the ASIN box and saves it. Convert sends the book path alone, so a corrected
narrator or edition was silently converted with the previous match, and its confirmation named the
book but not the edition. Now a pasted, unapplied ASIN turns Convert off and refuses the click. The
advice says to apply it, and the confirmation names the saved edition.
"""

import html
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from audiobind import advice, web
from audiobind.state import State, UnitState

try:
    from test_manual_outcome import function_source
except ImportError:
    from tests.test_manual_outcome import function_source

KEY = "Author/Held Book"
OLD = "B000OLD001"
NEW = "B000NEW002"
DETAIL = {"match": {"asin": OLD, "title": "Held Book", "narrators": ["Jane Reader"]}}

HARNESS = """
const toasts = [];
const sent = [];
const asked = [];
let focused = '';
function abToast(t) { toasts.push(t); }
function abBookTitle(path) { return 'Held Book'; }
function abSettleUnit(path, done) { done(); }
function confirm(text) { asked.push(text); return true; }
function fetch(url, init) {
  sent.push(JSON.parse(init.body));
  return Promise.resolve({ok: true, status: 200,
    headers: {get: () => 'application/json'}, json: () => Promise.resolve({ok: true})});
}
const location = {reload() {}};
function abActionReloader() { return () => location.reload(); }  // 2026-12-26-web-8
const SETUP = %s;
function attrs(map) { return {getAttribute: k => (k in map ? map[k] : null)}; }
const input = Object.assign(attrs({'data-saved-asin': SETUP.saved}), {value: SETUP.typed});
const choose = {focus() { focused = 'choose'; }};
const convert = {disabled: false, title: 'Convert this book', dataset: {edition: SETUP.edition},
                 textContent: 'Convert'};
const section = {
  dataset: {path: 'Author/Held Book'},
  querySelector: sel => sel === 'input[data-asin]' ? (SETUP.withInput ? input : null)
                      : sel === '.ab-pinrow button[data-enter]' ? choose : null,
  querySelectorAll: sel => sel === 'button[data-force]' ? [convert] : [],
};
input.closest = sel => sel === 'section.dd' ? section : null;
convert.closest = () => section;
%s
if (SETUP.typedEvent) abAsinTyped(input);
const disabledAfterTyping = convert.disabled;
const titleAfterTyping = convert.title;
if (SETUP.press) abUnitAction(convert, 'force');
setTimeout(() => console.log(JSON.stringify({toasts, sent, asked, focused,
  disabledAfterTyping, titleAfterTyping})), 30);
"""


class ConvertScript(unittest.TestCase):
    def setUp(self):
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node, "node is required to run the page-script tests")

    def run_harness(self, **setup) -> dict:
        base = {"saved": OLD, "typed": OLD, "edition": "", "withInput": True, "typedEvent": False,
                "press": True}
        base.update(setup)
        m = re.search(r"^const AB_DOWN = '([^']*)';", web.NAV_SCRIPT, re.M)
        parts = ["const AB_DOWN = %r;" % (m.group(1) if m else "down"),
                 function_source(web.SCRIPT, "abJson"), function_source(web.SCRIPT, "abAsinPending"),
                 function_source(web.SCRIPT, "abAsinTyped"), function_source(web.SCRIPT, "abUnitAction")]
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "ux5.js"
            js.write_text(HARNESS % (json.dumps(base), "\n".join(parts)), encoding="utf-8")
            proc = subprocess.run([self.node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_convert_with_an_unapplied_asin_sends_nothing_and_says_to_apply_it(self):
        out = self.run_harness(typed=NEW)
        self.assertEqual(out["sent"], [], "Convert must not run with the old match")
        self.assertEqual(out["asked"], [])
        self.assertTrue(any("Choose the exact Audible edition" in t and NEW in t for t in out["toasts"]),
                        out["toasts"])
        self.assertEqual(out["focused"], "choose")

    def test_typing_a_different_asin_turns_convert_off_and_back_on(self):
        out = self.run_harness(typed=NEW, typedEvent=True, press=False)
        self.assertTrue(out["disabledAfterTyping"])
        self.assertIn(NEW, out["titleAfterTyping"])
        back = self.run_harness(typed=" " + OLD.lower() + " ", typedEvent=True, press=False)
        self.assertFalse(back["disabledAfterTyping"], "the saved ASIN, in any case, is not pending")
        self.assertEqual(back["titleAfterTyping"], "Convert this book")

    def test_the_confirmation_names_the_saved_edition(self):
        label = f"{OLD} (“Held Book”, read by Jane Reader)"
        out = self.run_harness(edition=label)
        self.assertEqual(len(out["asked"]), 1)
        self.assertIn("with the Audible edition " + label, out["asked"][0])
        self.assertEqual(out["sent"], [{"action": "force", "path": "Author/Held Book"}])

    def test_a_row_menu_convert_without_an_asin_box_still_confirms(self):
        out = self.run_harness(withInput=False, edition=OLD)
        self.assertIn("with the Audible edition " + OLD, out["asked"][0])
        self.assertEqual(len(out["sent"]), 1)


class EditionLabel(unittest.TestCase):
    def test_label_names_asin_title_and_narrator(self):
        unit = UnitState(path=KEY, status="held", asin=OLD)
        self.assertEqual(web.edition_label(unit, DETAIL), f"{OLD} (“Held Book”, read by Jane Reader)")

    def test_a_recorded_match_for_another_asin_is_not_borrowed(self):
        unit = UnitState(path=KEY, status="held", asin=NEW)
        self.assertEqual(web.edition_label(unit, DETAIL), NEW)

    def test_no_asin_no_label(self):
        self.assertEqual(web.edition_label(UnitState(path=KEY, status="held"), DETAIL), "")


class RenderedControls(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state = State(self.tmp / "config")
        self.addCleanup(self.state.close)
        self.state.save(UnitState(path=KEY, status="held", title="Held Book", author="Author", asin=OLD,
                                  detail=json.dumps(DETAIL)))

    def test_book_window_wires_the_asin_box_to_convert(self):
        page = web.render_detail(self.state, self.state.get(KEY))
        self.assertIn(f'data-saved-asin="{OLD}"', page)
        self.assertIn('data-on-input="abAsinTyped(this)"', page)
        convert = re.search(r"<button[^>]*abUnitAction\(this,'force'\)[^>]*>", page).group(0)
        self.assertIn("data-force", convert)
        self.assertIn(f'data-edition="{OLD} (“Held Book”, read by Jane Reader)"',
                      html.unescape(convert))

    def test_row_menu_convert_names_the_edition(self):
        menu = web.kebab_menu(self.state.get(KEY), DETAIL)
        item = re.search(r'<button[^>]*data-act="force"[^>]*>', menu).group(0)
        self.assertIn(f'data-edition="{OLD} (“Held Book”, read by Jane Reader)"',
                      html.unescape(item))


class AdviceCopy(unittest.TestCase):
    CASES = [
        ("held", "", "no catalog match for this folder", {}),
        ("held", "MEDIUM", "", {}),
        ("review", "NONE", "", {}),
        ("review", "COLLECTION", "", {}),
        ("review", "LOW", "", {}),
    ]

    def test_no_advice_says_paste_an_asin_then_press_convert(self):
        for status, conf, note, detail in self.CASES:
            _why, todo = advice.explain(status, conf, note, detail)
            with self.subTest(status=status, conf=conf, note=note):
                self.assertNotRegex(todo, r"ASIN,? (then|and) press Convert")
                self.assertIn("ASIN and press Choose the exact Audible edition", todo)


if __name__ == "__main__":
    unittest.main()

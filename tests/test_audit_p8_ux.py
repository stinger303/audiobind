"""AUDIT-P8 UX items. One class per item; the page script is run under node where behaviour matters,
and the stylesheet is read as text where the fix is CSS (there is no browser in the test environment)."""

import re
import unittest

from audiobind import web


def css_block(selector: str, within: str | None = None) -> str:
    """The declarations of the first rule whose selector list is exactly ``selector``."""
    text = web.STYLES if within is None else within
    match = re.search(r"(?:^|[}\n])\s*" + re.escape(selector) + r"\s*\{([^}]*)\}", text)
    assert match, f"no rule for {selector}"
    return match.group(1)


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


if __name__ == "__main__":
    unittest.main()

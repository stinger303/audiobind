"""First run, pass 2: the first bubble says Start, not 0."""

import html
import re
import unittest

from audiobind import web, wizard

try:
    from test_first_run_checklist import FreshInstall
except ImportError:
    from tests.test_first_run_checklist import FreshInstall


class TestStartBubble(FreshInstall):
    def bar(self, step, mode=""):
        if mode:
            self.state.set_meta(wizard.META_MODE, mode)
        page = web.render_wizard(self.state, step)
        return re.search(r'<ol class="ab-wiz-steps">.*?</ol>', page, re.S).group(0)

    def test_the_first_bubble_reads_start_and_the_rest_keep_their_numbers(self):
        bar = self.bar("0", wizard.MODE_TRACKER)
        labels = [html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", li))).strip()
                  for li in re.findall(r"<li[^>]*>(.*?)</li>", bar, re.S)]
        self.assertEqual(labels, ["Start", "1 How books arrive", "2 Download client",
                                  "3 The address the tracker sees", "4 Your tracker", "✓ Done"])

    def test_the_bubble_the_link_text_and_the_aria_label_agree(self):
        bar = self.bar("2", wizard.MODE_TRACKER)
        first = re.search(r'<li[^>]*><a href="/setup/downloading\?step=0"[^>]*>(.*?)</a></li>', bar, re.S)
        self.assertIsNotNone(first, "step 0 is still addressed by step=0")
        link = first.group(0)
        self.assertEqual(re.sub(r"<[^>]+>", "", first.group(1)).strip(), "Start")
        self.assertIn('class="ab-wiz-n">Start</span>', link)
        self.assertIn('aria-label="Start"', link)
        self.assertNotIn("0", re.sub(r'href="[^"]*"', "", link))

    def test_start_is_marked_when_it_is_the_step_shown(self):
        bar = self.bar("0")
        self.assertRegex(bar, r'<li class="ab-on" aria-current="step"[^>]*>.*?Start')
        self.assertEqual(bar.count('aria-current="step"'), 1)

    def test_no_number_zero_is_printed_anywhere_in_the_indicator(self):
        for mode in ("", wizard.MODE_LIBRARY, wizard.MODE_FILES, wizard.MODE_TRACKER):
            with self.subTest(mode=mode):
                bar = self.bar("0", mode)
                self.assertNotRegex(re.sub(r'href="[^"]*"', "", bar), r">\s*0\s*<")

    def test_the_ids_and_the_addresses_are_unchanged(self):
        self.assertEqual([n for n, _ in wizard.STEPS], [0, 1, 2, 3, 4])
        bar = self.bar("2", wizard.MODE_TRACKER)
        for target in ("0", "1", "3", "4", "done"):
            self.assertIn(f'href="{wizard.PATH}?step={target}"', bar)

    def test_a_step_stored_by_the_previous_build_still_lands_on_the_same_screen(self):
        # the previous build stored the bare number; nothing about reading it or resolving it changed
        self.state.set_meta(wizard.META_MODE, wizard.MODE_TRACKER)
        for stored, want in ((0, "Your folders"), (1, "Step 1 of 4: How books arrive"),
                             (2, "Step 2 of 4: Download client"),
                             (3, "Step 3 of 4: The address the tracker sees"),
                             (4, "Step 4 of 4: Your tracker"), (5, "Done")):
            with self.subTest(stored=stored):
                self.state.set_meta(wizard.META_STEP, stored)
                progress = wizard.read(self.state)
                self.assertEqual(progress["step"], stored)
                self.assertEqual(wizard.resolve_step(None, progress["mode"], progress["step"]), stored)
                page = web.render_wizard(self.state)
                self.assertEqual(re.search(r'id="ab-wiz-title">([^<]*)<', page).group(1), want)
                self.assertEqual(self.state.get_meta(wizard.META_STEP), stored, "and it is not rewritten")


if __name__ == "__main__":
    unittest.main()

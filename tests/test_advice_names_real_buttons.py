"""Advice must name buttons that are actually on the screen.

The card said "press Retry now" while the button in front of the owner was labelled **Convert** - the
only place a real Retry button exists is a wishlist row. Copy that sends someone hunting for a control
that is not there is the same class of defect as a dead end: it costs a round trip with the owner and
makes a working feature look broken.
"""

import pathlib
import re
import unittest

from audiobind import advice, web

ADVICE = pathlib.Path(advice.__file__).read_text()
PAGE = (pathlib.Path(web.__file__).parent / "web.py").read_text()


class VocabularyTests(unittest.TestCase):
    def test_book_advice_never_says_retry_now(self):
        """A book card has Convert, not Retry - 'Retry now' only exists on a wishlist row."""
        offenders = [line.strip() for line in ADVICE.splitlines() if "Retry now" in line]
        self.assertEqual(offenders, [], "a book card has no Retry now button")

    def test_the_failure_block_names_convert(self):
        self.assertIn("Convert runs the conversion again", PAGE)
        self.assertNotIn("Retry now runs the conversion again", PAGE)

    def test_every_button_the_copy_names_exists_on_the_card(self):
        card = PAGE.split('redownload_button = (', 1)[1].split('ab-bw-actions-end', 1)[0]
        card = PAGE.split('actions_row = (', 1)[1].split('ab-bw-actions-end', 1)[0] + card
        for label in ("Convert", "Check match", "Use this ASIN", "Re-download"):
            self.assertIn(label, card, f"{label} is named in the copy but not on the card")

    def test_the_wishlist_row_is_the_one_with_retry(self):
        """So the wishlist copy may say Retry - it is the row's own button."""
        self.assertRegex(PAGE, r">Retry<")


if __name__ == "__main__":
    unittest.main()

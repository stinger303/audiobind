"""2026-12-26-web-9: the book window's ASIN box shows the pin (asin_override), not the last match.

A queued or unsuccessful edition change leaves ``asin`` (the last match) and ``asin_override`` (the
pin) different. The box used to show ``asin``, beside a locked ASIN chip, so it read as the current
pin, and pressing Choose again re-pinned the old edition."""

import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from audiobind import web
from audiobind.state import State, UnitState

KEY = "Author/Held Book"
OLD = "B000OLD001"
NEW = "B000NEW002"
DETAIL = {"match": {"asin": OLD, "title": "Held Book", "narrators": ["Jane Reader"]}}


def asin_input(page: str) -> str:
    return re.search(r"<input data-asin [^>]*>", page).group(0)


class AsinBoxShowsThePin(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state = State(self.tmp / "config")
        self.addCleanup(self.state.close)
        self.state.save(UnitState(path=KEY, status="held", title="Held Book", author="Author", asin=OLD,
                                  detail=json.dumps(DETAIL)))

    def page(self) -> str:
        return web.render_detail(self.state, self.state.get(KEY))

    def test_a_queued_pin_fills_the_box_and_names_the_last_match(self):
        self.state.set_asin_override(KEY, NEW)
        self.assertEqual(self.state.get(KEY).asin, OLD)  # the pin write leaves the last match alone
        box = asin_input(self.page())
        self.assertIn(f'value="{NEW}"', box)
        self.assertIn(f'data-saved-asin="{NEW}"', box)
        self.assertNotIn(OLD, box)
        self.assertIn(f'<span class="ab-pinmatched">Last matched edition: {OLD}</span>', self.page())

    def test_no_pin_shows_the_match_and_no_second_label(self):
        page = self.page()
        self.assertIn(f'value="{OLD}"', asin_input(page))
        self.assertNotIn("ab-pinmatched", page.split("</style>")[-1])

    def test_a_pin_that_matched_needs_no_second_label(self):
        self.state.set_asin_override(KEY, OLD.lower())
        page = self.page()
        self.assertIn(f'value="{OLD.lower()}"', asin_input(page))
        self.assertNotIn("Last matched edition", page)

    def test_a_pin_with_no_match_yet_fills_the_box(self):
        self.state.save(UnitState(path=KEY, status="review", title="Held Book", author="Author", asin=None))
        self.state.set_asin_override(KEY, NEW)
        page = self.page()
        self.assertIn(f'value="{NEW}"', asin_input(page))
        self.assertNotIn("Last matched edition", page)


if __name__ == "__main__":
    unittest.main()

"""A book that is waiting on a decision opens on the decision.

A book in review or held exists in that state because its match needs a person. Opening it on
Overview (a synopsis of a book the reader has not agreed is the right book) makes the reader find the
Match tab to see why it is there at all. So the window opens on Match, and the tab carries a red flag
so the reason is visible before the window is even opened.
"""

import json
import pathlib
import re
import tempfile
import unittest
from dataclasses import replace

from audiobind import web

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.state import State, UnitState

try:
    from pageassets import inline_assets
except ImportError:
    from tests.pageassets import inline_assets

MATCH = {"asin": "B00LOWLOW1", "title": "Echo Burning", "authors": ["Lee Child"],
         "narrators": ["Dick Hill"], "score": 0.42, "title_sim": 0.5, "author_sim": 1.0,
         "confidence": "LOW"}


def unit(status: str) -> UnitState:
    return UnitState(
        path="Child/Echo Burning", status=status, title="Echo Burning", author="Lee Child",
        confidence="LOW", asin="B00LOWLOW1", hours=14.5, files=12, src_mb=420.0,
        detail=json.dumps({"match": MATCH, "source": {"files": 12, "parts": 12, "mb": 420.0,
                                                     "hours": 14.5, "codecs": ["mp3"]}}),
    )


class BookTabDefaultTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def page(self, status: str) -> str:
        self.state.save(unit(status))
        return render_with_details(self.state)

    def section(self, status: str) -> str:
        page = self.page(status)
        start = page.index('<section class="dd"')
        return page[start:page.index("</section>", start)]

    def test_review_and_held_open_on_the_match_tab(self):
        for status in ("review", "held"):
            with self.subTest(status=status):
                section = self.section(status)
                self.assertIn('data-open-tab="match"', section)
                self.assertRegex(section, r'id="ab-bwp-[^"]*-match" aria-labelledby="[^"]*" tabindex="0">')
                self.assertRegex(section, r'id="ab-bwp-[^"]*-overview" aria-labelledby="[^"]*" tabindex="0" hidden>')

    def test_a_finished_book_still_opens_on_the_overview(self):
        for status in ("converted", "ready"):
            with self.subTest(status=status):
                section = self.section(status)
                self.assertIn('data-open-tab="overview"', section)
                self.assertRegex(section, r'id="ab-bwp-[^"]*-overview" aria-labelledby="[^"]*" tabindex="0">')

    def test_the_match_tab_is_the_selected_one(self):
        section = self.section("review")
        tab = re.search(r'<button[^>]*data-tab="match"[^>]*>', section).group(0)
        self.assertIn('aria-selected="true"', tab)
        self.assertIn('tabindex="0"', tab)

    def test_only_a_waiting_book_flags_the_match_tab(self):
        waiting = self.section("review")
        self.assertEqual(waiting.count("ab-tab-issue"), 1)
        finished = self.section("converted")
        self.assertNotIn("ab-tab-issue", finished)

    def test_the_flag_does_not_put_markup_inside_the_tab_label(self):
        """The dot is a pseudo-element: the button stays `>Match</button>`, which is what the tab
        strip reader and the accessibility tree expect."""
        waiting = self.section("review")
        self.assertRegex(waiting, r'data-tab="match"[^>]*>Match</button>')

    def test_the_page_script_follows_the_sections_default(self):
        page = inline_assets(self.page("review"))
        self.assertIn("tab || section.dataset.openTab || 'overview'", page)

    def test_the_colour_is_the_theme_token_not_a_literal(self):
        css = web.STYLES
        self.assertIn('.ab-bw-tabs [role="tab"].ab-tab-issue{color:var(--ab-red)}', css)
        dot = re.search(r'\.ab-bw-tabs \[role="tab"\]\.ab-tab-issue::after\{[^}]*\}', css)
        self.assertIsNotNone(dot, "the dot rule is missing")
        self.assertIn("var(--ab-red)", dot.group(0))


if __name__ == "__main__":
    unittest.main()

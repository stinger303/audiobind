"""2026-12-17-ux-14: the guide names the book window's tabs as the window renders them.

docs/using.md listed Overview, Files and History, left out Match, and sent operators to Overview to
choose an edition. The edition list, the ASIN box and the metadata overrides are on Match. These tests
read the tab strip and the panels from the rendered window, so a tab that is added, renamed or moved
fails here until the guide follows.
"""

import json
import pathlib
import re
import tempfile
import unittest

from audiobind.state import State, UnitState

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details

ROOT = pathlib.Path(__file__).resolve().parent.parent
USING = (ROOT / "docs" / "using.md").read_text(encoding="utf-8")

MATCH = {"asin": "B00LOWLOW1", "title": "Echo Burning", "authors": ["Lee Child"],
         "narrators": ["Dick Hill"], "score": 0.42, "title_sim": 0.5, "author_sim": 1.0,
         "confidence": "LOW"}
ALTERNATES = [{"asin": "B00OTHER01", "title": "Echo Burning", "authors": ["Lee Child"],
               "runtime_length_min": 870, "score": 0.4}]


def _paragraph(text: str, needle: str) -> str:
    """The blank-line-separated block of ``text`` that holds ``needle``, list items included."""
    start = text.index(needle)
    begin = text.rfind("\n\n", 0, start) + 2
    end = text.find("\n\n", start)
    # the tab list hangs off the sentence that introduces it: take the list and the line after it
    while end != -1 and text[end + 2:end + 4] in ("- ", "A "):
        end = text.find("\n\n", end + 2)
    return text[begin:end if end != -1 else None]


class BookTabsDocTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        state = State(pathlib.Path(tmp.name))
        try:
            state.save(UnitState(
                path="Child/Echo Burning", status="review", title="Echo Burning", author="Lee Child",
                confidence="LOW", asin="B00LOWLOW1", hours=14.5, files=12, src_mb=420.0,
                alternates=json.dumps(ALTERNATES),
                detail=json.dumps({"match": MATCH, "source": {"files": 12, "parts": 12, "mb": 420.0,
                                                             "hours": 14.5, "codecs": ["mp3"]}}),
            ))
            page = render_with_details(state)
        finally:
            state.close()
            tmp.cleanup()
        start = page.index('<section class="dd"')
        cls.section = page[start:page.index("</section>", start)]
        cls.tabs = re.findall(r'role="tab"[^>]*data-tab="([a-z]+)"[^>]*>([^<]+)</button>', cls.section)
        cls.window_doc = _paragraph(USING, "Clicking a book (or Enter on a focused row) opens its window")

    def panel(self, key: str) -> str:
        m = re.search(rf'<div class="ab-bw-panel" role="tabpanel" id="ab-bwp-[^"]*-{key}"', self.section)
        self.assertIsNotNone(m, key)
        start = m.start()
        nxt = re.search(r'<div class="ab-bw-panel" role="tabpanel"', self.section[start + 1:])
        return self.section[start:start + 1 + nxt.start()] if nxt else self.section[start:]

    def test_the_window_has_the_four_tabs_the_guide_describes(self):
        self.assertEqual([label for _key, label in self.tabs], ["Overview", "Match", "Files", "History"])

    def test_the_guide_names_every_rendered_tab(self):
        for _key, label in self.tabs:
            with self.subTest(tab=label):
                self.assertRegex(self.window_doc, rf"(?m)^- \*\*{label}\*\* - ")

    def test_edition_and_override_controls_render_on_match_not_overview(self):
        match, overview = self.panel("match"), self.panel("overview")
        for marker in ('class="ab-edit"', "data-asin", "Use this edition"):
            with self.subTest(marker=marker):
                self.assertIn(marker, match)
                self.assertNotIn(marker, overview)

    def test_the_guide_sends_edition_decisions_to_match(self):
        match_item = re.search(r"(?ms)^- \*\*Match\*\* - .*?(?=^- |\Z)", self.window_doc).group(0)
        for words in ("Use this edition", "**Metadata**", "ASIN box", "Decide which edition"):
            with self.subTest(words=words):
                self.assertIn(words, match_item)
        overview_item = re.search(r"(?ms)^- \*\*Overview\*\* - .*?(?=^- |\Z)", self.window_doc).group(0)
        self.assertNotIn("edition", overview_item)

    def test_the_guide_names_the_tab_a_waiting_book_opens_on(self):
        self.assertIn('data-open-tab="match"', self.section)
        self.assertIn("A book in **Review** or **Held** opens on **Match**", self.window_doc)

    def test_the_review_queue_advice_points_at_match(self):
        advice = _paragraph(USING, "In the review queue, open a book to see why it is waiting")
        self.assertIn("opens on the **Match** tab", advice)
        self.assertNotIn("the Overview tab: the conversion error, the\nruntime comparison", advice)
        self.assertIn("Choose another edition or edit overrides there.", advice)
        # "there" must refer to Match: no other tab is named before the instruction
        before = advice[:advice.index("Choose another edition")]
        self.assertNotIn("Overview", before)


if __name__ == "__main__":
    unittest.main()

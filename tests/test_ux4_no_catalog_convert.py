"""2026-12-25-ux-4: Convert needs a catalog entry; the copy must not promise a folder-name fallback."""

import pathlib
import tempfile
import unittest
from unittest import mock

from audiobind import advice, matching, pipeline, web
from audiobind.control import CONTROL
from audiobind.state import State
from audiobind.units import BookUnit, Part


def unit():
    return BookUnit(
        path="/library/A/B", name="B", parent="/library/A",
        parts=[Part("B", ["/library/A/B/01.mp3"])], rel_path="A/B",
    )


def unmatched_audit(u):
    # an empty Audible search: a Match with no product, as match_unit returns for it
    audit = pipeline.Audit(unit=u)
    audit.match = matching.Match()
    audit.confidence = "NONE"
    audit.action = "review"
    return audit


class TestNoCatalogCopy(unittest.TestCase):
    def test_review_advice_does_not_promise_a_folder_name_conversion(self):
        why, todo = advice.explain("review", "NONE", "", {})
        self.assertIn("couldn't find this book on Audible", why)
        self.assertNotIn("go with the folder name", todo)
        self.assertIn("needs an Audible entry", todo)
        self.assertIn("ASIN", todo)
        self.assertIn("leave it here in Review", todo)

    def test_group_reason_does_not_promise_a_folder_name_conversion(self):
        _title, line = advice.GROUP_REASONS["not_on_audible"]
        self.assertNotIn("convert them with the folder name", line)
        self.assertIn("needs an Audible entry", line)
        self.assertIn("ASIN", line)

    def test_convert_confirm_says_an_unmatched_book_is_not_converted(self):
        src = pathlib.Path(web.__file__).read_text(encoding="utf-8")
        start = src.index("} else if (action === 'force') {")
        block = src[start:src.index("} else if (action === 'replace')", start)]
        self.assertIn("no Audible entry is not converted", block)
        self.assertIn("paste its ASIN first", block)


class TestForcedWithoutProduct(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name) / "state")
        self.saved_dry = CONTROL._dry_run

    def tearDown(self):
        CONTROL._dry_run = self.saved_dry
        self.state.close()
        self.dir.cleanup()

    def test_convert_on_an_unmatched_book_says_why_it_stayed_in_review(self):
        u = unit()
        lines = []
        CONTROL.set_dry_run(False)
        with (
            mock.patch.object(pipeline, "audit_unit", return_value=unmatched_audit(u)),
            mock.patch.object(pipeline.encode, "encode", side_effect=AssertionError("encoded")),
        ):
            pipeline.process_unit(self.state, u, log=lines.append, force=True, manual=True)
        row = self.state.get("A/B")
        self.assertEqual(row.status, "review")
        self.assertTrue(any("Convert needs an Audible entry" in line for line in lines), lines)
        self.assertFalse(any("forced by operator" in line for line in lines), lines)

    def test_an_unreachable_catalogue_does_not_get_the_no_entry_line(self):
        u = unit()
        lines = []
        audit = unmatched_audit(u)
        audit.catalogue_unreachable = "catalogue unreachable: timed out"
        with mock.patch.object(pipeline, "audit_unit", return_value=audit):
            pipeline.process_unit(self.state, u, log=lines.append, force=True, manual=True)
        # an outage is not "no entry": the retry-later line is the only explanation
        self.assertFalse(any("Convert needs an Audible entry" in line for line in lines), lines)


if __name__ == "__main__":
    unittest.main()

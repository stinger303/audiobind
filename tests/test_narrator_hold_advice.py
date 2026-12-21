"""2026-12-17-ux-3: a book held because its narrator disagrees is explained as a narrator question.

pipeline holds it with the note provenance.narrator_conflict_note writes and the evidence in
detail.match.narrator_conflict. Before this fix every held row that was not unsafe, uncatalogued or
damaged was called "Runtime differs", and a re-check said "still not a runtime match".
"""

import json
import pathlib
import tempfile
import unittest

from audiobind import advice, provenance, web
from audiobind.state import State, UnitState

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details

ASIN = "B0KFBBBBBB"
NOTE = provenance.narrator_conflict_note("Jeff Hays", ASIN, ["Dick Hill"]) + "; 2 parts combined"
CONFLICT = {"file": "Jeff Hays", "source": "name", "asin": ASIN, "catalog": ["Dick Hill"]}


def detail(conflict=CONFLICT, hours=17.2, catalog_hours=17.0, reopen=False):
    match = {"asin": ASIN, "title": "Killing Floor", "authors": ["Lee Child"], "narrators": ["Dick Hill"],
             "hours": catalog_hours, "confidence": "LOW", "image": "", "asin_pin_failed": ""}
    if conflict:
        match["narrator_conflict"] = conflict
    return {"reopen": reopen, "action": "convert", "hours": hours, "match": match,
            "source": {"parts": 2, "files": 2, "mb": 500, "hours": hours, "codecs": [], "channels": []},
            "output": None}


class NarratorHoldWords(unittest.TestCase):
    def test_the_short_reason_is_the_narrator_not_the_runtime(self):
        self.assertEqual(advice.short_reason("held", "LOW", NOTE, detail()),
                         ("narrator_conflict", "Different narrator"))

    def test_the_short_reason_holds_even_when_the_lengths_also_differ(self):
        # the narrator is what held it; a length gap beside it is not the reason
        key, label = advice.short_reason("held", "LOW", NOTE, detail(hours=12.0))
        self.assertEqual(key, "narrator_conflict")
        self.assertNotIn("Runtime", label)

    def test_the_numbers_name_both_narrators(self):
        self.assertEqual(advice.reason_numbers("held", "LOW", NOTE, detail()), "Jeff Hays vs Dick Hill")

    def test_the_explanation_names_both_and_the_edition_decision(self):
        why, todo = advice.explain("held", "LOW", NOTE, detail())
        for words in ("Jeff Hays", "Dick Hill", ASIN, "from the folder name", "which edition you have"):
            self.assertIn(words, why)
        self.assertNotIn("That gap usually means", why)
        self.assertNotIn("Your files run", why)
        self.assertIn("Choose the exact Audible edition", todo)
        self.assertIn("read by Jeff Hays", todo)
        self.assertIn(f"Convert anyway to keep {ASIN}", todo)
        self.assertNotIn("Sure the files are complete", todo)

    def test_a_tag_sourced_narrator_says_where_it_came_from(self):
        why, _todo = advice.explain("held", "LOW", NOTE, detail({**CONFLICT, "source": "tags"}))
        self.assertIn("from the files' tags", why)

    def test_several_catalogue_narrators_are_all_named(self):
        note = provenance.narrator_conflict_note("Jeff Hays", ASIN, ["Kate Reading", "Michael Kramer"])
        d = detail({**CONFLICT, "catalog": ["Kate Reading", "Michael Kramer"]})
        self.assertEqual(advice.reason_numbers("held", "LOW", note, d),
                         "Jeff Hays vs Kate Reading and Michael Kramer")
        why, _todo = advice.explain("held", "LOW", note, d)
        self.assertIn("read by Kate Reading and Michael Kramer", why)

    def test_a_row_without_the_detail_blob_reads_the_note(self):
        self.assertEqual(advice.short_reason("held", "LOW", NOTE, None)[0], "narrator_conflict")
        why, _todo = advice.explain("held", "LOW", NOTE, None)
        self.assertIn("Jeff Hays", why)
        self.assertIn("Dick Hill", why)

    def test_the_group_sentence_is_about_the_edition(self):
        title, sentence = advice.GROUP_REASONS["narrator_conflict"]
        self.assertEqual(title, "Held")
        self.assertIn("different narrator", sentence)
        self.assertNotIn("runtime", sentence.lower())


class OtherHoldsKeepTheirReason(unittest.TestCase):
    def test_a_runtime_hold_is_still_a_runtime_hold(self):
        d = detail(conflict=None, hours=12.0)
        self.assertEqual(advice.short_reason("held", "HIGH", "", d)[0], "runtime_short")
        self.assertEqual(advice.short_reason("held", "HIGH", "", detail(conflict=None))[0], "runtime_long")
        why, _todo = advice.explain("held", "HIGH", "", d)
        self.assertIn("That gap usually means", why)

    def test_evidence_without_the_narrator_note_is_not_the_reason(self):
        # held for something else (e.g. a provenance stop) while the detail carries the evidence
        note = "Killing Floor (B0KFBBBBBB) - its length could not be measured"
        self.assertNotEqual(advice.short_reason("held", "LOW", note, detail())[0], "narrator_conflict")
        why, _todo = advice.explain("held", "LOW", note, detail())
        self.assertNotIn("different recording", why)

    def test_a_review_row_is_not_a_narrator_hold(self):
        self.assertEqual(advice.short_reason("review", "LOW", NOTE, detail())[0], "low_match")


class NarratorHoldOnThePage(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def save(self, note=NOTE, d=None):
        self.state.save(UnitState(path="Lee Child/Killing Floor (Read by Jeff Hays)", status="held",
                                  confidence="LOW", asin=ASIN, note=note,
                                  detail=json.dumps(d or detail(reopen=True))))

    def test_a_recheck_says_still_a_different_narrator(self):
        self.save()
        page = render_with_details(self.state)
        self.assertIn("Re-checked &mdash; still a different narrator.", page)
        self.assertIn(f"Your files are read by Jeff Hays; {ASIN} is read by Dick Hill.", page)
        self.assertNotIn("still not a runtime match", page)

    def test_the_row_and_group_name_the_narrator(self):
        self.save()
        page = render_with_details(self.state)
        self.assertIn("Different narrator", page)
        self.assertIn("Jeff Hays vs Dick Hill", page)
        self.assertNotIn("Runtime differs", page)
        rows = web.grouped_rows(self.state.all(), lambda u, **kw: "", lambda u: "")
        self.assertIn("different narrator than the Audible edition", rows)
        self.assertNotIn("tolerance", rows)

    def test_a_runtime_recheck_keeps_the_runtime_banner(self):
        self.save(note="", d=detail(conflict=None, hours=12.0, reopen=True))
        page = render_with_details(self.state)
        self.assertIn("Re-checked &mdash; still not a runtime match", page)


if __name__ == "__main__":
    unittest.main()

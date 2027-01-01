"""2027-01-01-ux-3: a folder several wishlist downloads claim is explained as a question of which book.

pipeline holds it with provenance.conflict_note, before any match. Before this fix the note matched no
hold reason, so the row said "Runtime differs", the explanation blamed a runtime gap and offered "Sure
the files are complete? Press Convert." - and a re-check said "still not a runtime match".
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

ASIN, OTHER = "B0PVAAAAAA", "B0VNBBBBBB"
CLAIM = provenance.Claim(asins=[ASIN, OTHER], titles={ASIN: "Private Vegas", OTHER: "Vegas Nights"})
NOTE = provenance.conflict_note(CLAIM)


def detail(reopen=False):
    # the hold is recorded before any match: an empty match, no catalog runtime
    match = {"asin": "", "title": "", "authors": [], "narrators": [], "hours": 0, "confidence": "",
             "image": "", "asin_pin_failed": ""}
    return {"reopen": reopen, "action": "hold", "hours": 0, "match": match,
            "source": {"parts": 1, "files": 12, "mb": 500, "hours": 9.5, "codecs": [], "channels": []},
            "output": None}


class TheNoteReadsBack(unittest.TestCase):
    def test_both_claims_come_back_in_order(self):
        self.assertTrue(provenance.is_conflict_note(NOTE))
        self.assertEqual(provenance.conflict_claims(NOTE),
                         [(ASIN, "Private Vegas"), (OTHER, "Vegas Nights")])

    def test_a_title_with_a_comma_and_brackets_survives(self):
        claim = provenance.Claim(asins=[ASIN, OTHER],
                                 titles={ASIN: "Vegas, Baby (Book 2)", OTHER: 'The "Other" One'})
        self.assertEqual(provenance.conflict_claims(provenance.conflict_note(claim)),
                         [(ASIN, "Vegas, Baby (Book 2)"), (OTHER, 'The "Other" One')])

    def test_a_missing_title_comes_back_empty(self):
        claim = provenance.Claim(asins=[ASIN, OTHER], titles={ASIN: "Private Vegas"})
        self.assertEqual(provenance.conflict_claims(provenance.conflict_note(claim)),
                         [(ASIN, "Private Vegas"), (OTHER, "")])

    def test_other_notes_are_not_conflicts(self):
        for note in ("", "runtime 1.38h vs catalog 7.72h", "no catalog match for 'x'",
                     provenance.narrator_conflict_note("Jeff Hays", ASIN, ["Dick Hill"])):
            self.assertFalse(provenance.is_conflict_note(note), note)
            self.assertEqual(provenance.conflict_claims(note), [])


class ConflictHoldWords(unittest.TestCase):
    def test_the_short_reason_is_the_shared_folder_not_the_runtime(self):
        self.assertEqual(advice.short_reason("held", "", NOTE, detail()),
                         ("download_conflict", "Downloads share a folder"))
        self.assertEqual(advice.short_reason("held", "", NOTE, None)[0], "download_conflict")

    def test_the_numbers_name_the_competing_titles(self):
        self.assertEqual(advice.reason_numbers("held", "", NOTE, detail()), "Private Vegas vs Vegas Nights")

    def test_the_explanation_names_both_and_asks_for_the_asin(self):
        why, todo = advice.explain("held", "", NOTE, detail())
        for words in ('"Private Vegas" (B0PVAAAAAA)', '"Vegas Nights" (B0VNBBBBBB)',
                      "which book the folder holds"):
            self.assertIn(words, why)
        self.assertNotIn("That gap usually means", why)
        self.assertIn("paste its ASIN and press Choose the exact Audible edition", todo)
        self.assertNotIn("Sure the files are complete", todo)
        self.assertNotIn("Convert", todo.replace("Choose the exact Audible edition", ""))

    def test_three_claims_are_all_named(self):
        third = "B0THCCCCCC"
        claim = provenance.Claim(asins=[ASIN, OTHER, third],
                                 titles={ASIN: "Private Vegas", OTHER: "Vegas Nights"})
        why, _todo = advice.explain("held", "", provenance.conflict_note(claim), None)
        self.assertIn(f'"Private Vegas" ({ASIN}), "Vegas Nights" ({OTHER}) and {third}', why)

    def test_the_group_sentence_is_about_which_book(self):
        title, sentence = advice.GROUP_REASONS["download_conflict"]
        self.assertEqual(title, "Held")
        self.assertIn("Choose the exact Audible edition", sentence)
        self.assertNotIn("runtime", sentence.lower())
        self.assertNotIn("Convert", sentence.replace("Choose the exact Audible edition", ""))


class ConflictHoldOnThePage(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def save(self, d=None):
        self.state.save(UnitState(path="_ingest/Private Vegas", status="held", confidence="", asin="",
                                  note=NOTE, detail=json.dumps(d or detail(reopen=True))))

    def test_a_recheck_names_the_competing_titles(self):
        self.save()
        page = render_with_details(self.state)
        self.assertIn("Re-checked &mdash; still claimed by more than one download.", page)
        self.assertIn('The wishlist downloaded "Private Vegas" (B0PVAAAAAA) and "Vegas Nights" '
                      "(B0VNBBBBBB) into this folder. Choose the right ASIN", page)
        self.assertNotIn("still not a runtime match", page)
        self.assertNotIn("Sure the files are complete", page)

    def test_the_row_and_group_name_the_shared_folder(self):
        self.save()
        page = render_with_details(self.state)
        self.assertIn("Downloads share a folder", page)
        self.assertIn("Private Vegas vs Vegas Nights", page)
        self.assertNotIn("Runtime differs", page)
        rows = web.grouped_rows(self.state.all(), lambda u, **kw: "", lambda u: "")
        self.assertIn("landed in the same folder", rows)
        self.assertNotIn("tolerance", rows)


if __name__ == "__main__":
    unittest.main()

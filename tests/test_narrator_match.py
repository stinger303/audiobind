"""AB-NARRATOR-MATCH: the file's narrator is evidence.

The folder name ("(Read by Jeff Hays)") and the file's embedded tags can say who reads the book, and
every catalogue candidate lists its narrators. Three effects, each only when BOTH sides name a
narrator: agreement may break a tie between same-work candidates (never promote), disagreement
blocks HIGH (the unit is held with a note naming both), and absence changes nothing at all.

Numbered tests (1-8) are the brief's; the rest pin the normalisation and the tie-break's guards.
"""

import json
import tempfile
import unittest
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from unittest import mock

from audiobind import catalog, matching, pipeline
from audiobind.catalog import Product
from audiobind.config import CONFIG
from audiobind.probe import Probe
from audiobind.state import State
from audiobind.units import BookUnit, Part, discover_units

AUTHOR = "Lee Child"
FILE_HOURS = 17.2
A = Product("B0KFAAAAAA", "Killing Floor", authors=[AUTHOR], narrators=["Jeff Hays"], hours=17.0,
            language="english")
OTHER_READER = replace(A, asin="B0KFBBBBBB", narrators=["Dick Hill"])


def unit(title="Killing Floor", narrator="", author=AUTHOR, name=None):
    """A library unit built directly, for match_unit."""
    return BookUnit(path="/lib/x", name=name or title, parent="/lib", parts=[Part(name="x", files=["a.mp3"])],
                    author_guess=author, title_guess=title, narrator_guess=narrator, rel_path="x")


def run_match(products, the_unit, hours=FILE_HOURS):
    with (
        mock.patch.object(catalog, "search", return_value=list(products)),
        mock.patch.object(catalog, "book", return_value={}),
        mock.patch.object(catalog, "cached_book", return_value=None),
    ):
        return matching.match_unit(the_unit, local_hours=hours)


class PipelineCase(unittest.TestCase):
    """audit_unit / process_unit on a real folder under a temporary library root."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "lib"
        self.root.mkdir()
        self.state = State(Path(tmp.name) / "config")
        self.addCleanup(self.state.close)
        self.tag_calls = []
        self.tags = {}

    def folder(self, name):
        path = self.root / AUTHOR / name
        path.mkdir(parents=True)
        (path / "01.mp3").touch()
        found, = discover_units(self.root, [])
        return found

    def probe_tags(self, path, *a, **k):
        self.tag_calls.append(path)
        return dict(self.tags)

    def patches(self, products, hours=FILE_HOURS):
        probe = Probe(duration=hours * 3600, codec="mp3", channels="2")
        return [
            mock.patch.object(CONFIG, "library_root", self.root),
            mock.patch.object(catalog, "search", return_value=list(products)),
            mock.patch.object(catalog, "book", return_value={}),
            mock.patch.object(catalog, "cached_book", return_value=None),
            mock.patch.object(catalog, "chapters", return_value=[]),
            mock.patch.object(pipeline, "probe", return_value=probe),
            # create=True: before this pass the pipeline never read tags, so the call count is 0
            mock.patch.object(pipeline, "probe_tags", side_effect=self.probe_tags, create=True),
        ]

    def audit(self, the_unit, products, hours=FILE_HOURS):
        with self._enter(self.patches(products, hours)):
            return pipeline.audit_unit(the_unit)

    def process(self, the_unit, products, hours=FILE_HOURS):
        converts = []
        extra = [mock.patch.object(pipeline, "convert_unit",
                                   side_effect=lambda audit, **k: converts.append(audit) or None)]
        with self._enter(self.patches(products, hours) + extra):
            pipeline.process_unit(self.state, the_unit, log=lambda *_: None)
        return self.state.get(the_unit.state_key), converts

    def detail(self, audit):
        with mock.patch.object(catalog, "cached_book", return_value=None):
            row = pipeline._record_row(self.state, audit, "review")
        return row, json.loads(row.detail)

    @staticmethod
    def _enter(patches):
        stack = ExitStack()
        for p in patches:
            stack.enter_context(p)
        return stack


# ---------------------------------------------------------------------------------------- 1
class Test1TieBreak(unittest.TestCase):
    def test_the_candidate_read_by_the_files_narrator_is_chosen_over_a_better_title(self):
        a = replace(A, asin="B0KFAAAAAA")
        b = replace(OTHER_READER, subtitle="Reacher", narrators=["Someone Else"])
        # "Killing Floor Reacher": B's title + subtitle is the exact string, A's title alone is not
        self.assertGreater(matching.title_score("Killing Floor Reacher", b),
                           matching.title_score("Killing Floor Reacher", a))
        match = run_match([b, a], unit(title="Killing Floor Reacher", narrator="Jeff Hays"))
        self.assertEqual(match.asin, a.asin)
        self.assertIn("Jeff Hays", match.narrator_rank_note)
        self.assertIn("Someone Else", match.narrator_rank_note)
        # it ranks the agreeing one first; it does not invent a score for it
        self.assertEqual(match.score, matching._score_product(a, "Killing Floor Reacher", AUTHOR, FILE_HOURS)
                         ["score"])
        self.assertEqual(match.alternates[0]["asin"], b.asin)

    def test_without_a_file_narrator_the_better_title_still_wins(self):
        b = replace(OTHER_READER, subtitle="Reacher", narrators=["Someone Else"])
        match = run_match([b, A], unit(title="Killing Floor Reacher"))
        self.assertEqual(match.asin, b.asin)
        self.assertEqual(match.narrator_rank_note, "")


# ---------------------------------------------------------------------------------------- 2
class Test2ConflictBlocksHigh(PipelineCase):
    def test_a_same_work_candidate_read_by_someone_else_is_held_not_published(self):
        the_unit = self.folder("Killing Floor (Read by Jeff Hays)")
        audit = self.audit(the_unit, [OTHER_READER])
        self.assertEqual(audit.match.asin, OTHER_READER.asin)
        self.assertNotEqual(audit.confidence, "HIGH")
        note = ("this file is read by Jeff Hays, and B0KFBBBBBB is read by Dick Hill. "
                "Is this the right recording?")
        self.assertEqual(audit.notes[0], note)
        self.assertEqual(audit.narrator_conflict, {"file": "Jeff Hays", "source": "name",
                                                    "asin": "B0KFBBBBBB", "catalog": ["Dick Hill"]})
        _row, detail = self.detail(audit)
        self.assertEqual(detail["match"]["narrator_conflict"], audit.narrator_conflict)
        self.assertEqual(self.tag_calls, [])  # the name already said it: no probe

    def test_the_row_is_held_with_the_note_and_nothing_is_converted(self):
        the_unit = self.folder("Killing Floor (Read by Jeff Hays)")
        row, converts = self.process(the_unit, [OTHER_READER])
        self.assertEqual(converts, [])
        self.assertEqual(row.status, "held")
        self.assertNotEqual(row.confidence, "HIGH")
        self.assertTrue(row.note.startswith("this file is read by Jeff Hays, and B0KFBBBBBB is read by "
                                            "Dick Hill. Is this the right recording?"), row.note)
        self.assertEqual(json.loads(row.detail)["match"]["narrator_conflict"]["asin"], "B0KFBBBBBB")


# ---------------------------------------------------------------------------------------- 3
#: what dev32 (before this pass) records for "Lee Child/Killing Floor" against OTHER_READER: captured
#: by running this fixture on 9315f69 and pasted here, so the comparison is against the old code
BASELINE_NOTES = []
BASELINE_DETAIL = {
    "reopen": False, "action": "convert", "hours": 17.2,
    "match": {
        "asin": "B0KFBBBBBB", "title": "Killing Floor", "authors": ["Lee Child"], "narrators": ["Dick Hill"],
        "hours": 17.0, "confidence": "HIGH", "image": "", "asin_pin_failed": "", "asin_hint_conflict": {},
        "asin_pin_abandoned": "", "score": 1.0, "margin": 1.0, "title_sim": 1.0, "author_sim": 1.0,
        "author_known": True, "author_from_series": False, "pinned": False, "language": "english",
        "language_penalized": False, "runtime_delta_pct": 1, "knockoff": False, "corroborated": None,
        "unasked_adaptation": "", "missing_adaptation": "", "edition_conflict": "", "veto": "",
        "query_title": "Killing Floor", "query_author": "Lee Child", "name_source": "folder",
        "series": "", "sequence": "", "series_source": "catalog", "audnex_checked": False,
    },
    "overrides": {},
    "source": {"parts": 1, "files": 1, "mb": 0.0, "hours": 17.2, "codecs": ["mp3"], "channels": ["2"]},
    "output": None,
}


class Test3NoEvidenceNoChange(PipelineCase):
    def assert_baseline(self, audit):
        self.assertEqual((audit.confidence, audit.action, audit.match.asin),
                         ("HIGH", "convert", "B0KFBBBBBB"))
        self.assertEqual(audit.notes, BASELINE_NOTES)
        row, detail = self.detail(audit)
        detail["source"].pop("ownership")  # the temporary folder's inode numbers
        self.assertEqual(detail, BASELINE_DETAIL)
        self.assertEqual((row.confidence, row.note), ("HIGH", ""))
        self.assertEqual(audit.match.alternates, [])

    def test_no_narrator_in_name_or_tags_is_byte_identical_to_dev32(self):
        the_unit = self.folder("Killing Floor")
        audit = self.assert_baseline_audit(the_unit)
        # the one probe the brief allows ran, found nothing, and changed nothing
        self.assertEqual(len(self.tag_calls), 1)
        self.assertFalse(audit.narrator_conflict)

    def assert_baseline_audit(self, the_unit):
        audit = self.audit(the_unit, [OTHER_READER])
        self.assert_baseline(audit)
        return audit

    def test_tags_with_only_unrelated_keys_change_nothing(self):
        self.tags = {"title": "Killing Floor", "artist": "Lee Child", "album": "Killing Floor",
                     "genre": "Thriller"}
        self.assert_baseline_audit(self.folder("Killing Floor"))

    def test_the_held_and_converted_decision_is_unchanged(self):
        row, converts = self.process(self.folder("Killing Floor"), [OTHER_READER])
        self.assertEqual(len(converts), 1)
        self.assertEqual((row.status, row.confidence, row.note),
                         ("ready", "HIGH", "dry run - nothing written"))


# ---------------------------------------------------------------------------------------- 4
class Test4CandidateWithoutNarrators(PipelineCase):
    def test_a_candidate_that_lists_no_narrator_cannot_disagree(self):
        silent = replace(A, narrators=[])
        audit = self.audit(self.folder("Killing Floor (Read by Jeff Hays)"), [silent])
        self.assertEqual(audit.confidence, "HIGH")
        self.assertEqual(audit.notes, [])
        self.assertFalse(audit.narrator_conflict)
        self.assertEqual(self.tag_calls, [])
        _row, detail = self.detail(audit)
        self.assertNotIn("narrator_conflict", detail["match"])

    def test_a_candidate_listing_only_full_cast_names_nobody(self):
        cast = replace(A, narrators=["Full Cast"])
        audit = self.audit(self.folder("Killing Floor (Read by Jeff Hays)"), [cast])
        self.assertEqual(audit.confidence, "HIGH")
        self.assertFalse(audit.narrator_conflict)


# ---------------------------------------------------------------------------------------- 5
class Test5TagSource(PipelineCase):
    def test_the_embedded_narrator_tag_is_read_once_and_agrees(self):
        self.tags = {"title": "Killing Floor", "artist": "Lee Child", "narrator": "Jeff Hays"}
        the_unit = self.folder("Killing Floor")
        first = self.audit(the_unit, [A])
        second = self.audit(the_unit, [A])  # the cache: no second probe for the same file
        for audit in (first, second):
            self.assertEqual(audit.confidence, "HIGH")
            self.assertFalse(audit.narrator_conflict)
            self.assertEqual(audit.narrator_check, {"file": "Jeff Hays", "source": "tags", "asin": A.asin,
                                                    "catalog": ["Jeff Hays"], "agrees": True})
        self.assertEqual(len(self.tag_calls), 1)
        self.assertEqual(Path(self.tag_calls[0]).name, "01.mp3")

    def test_the_embedded_narrator_tag_also_blocks(self):
        self.tags = {"narrator": "Jeff Hays"}
        audit = self.audit(self.folder("Killing Floor"), [OTHER_READER])
        self.assertNotEqual(audit.confidence, "HIGH")
        self.assertEqual(audit.narrator_conflict["source"], "tags")
        self.assertEqual(len(self.tag_calls), 1)


# ---------------------------------------------------------------------------------------- 6
class Test6ComposerAloneIsNoNarrator(PipelineCase):
    def test_a_composer_holding_the_author_is_no_evidence(self):
        self.tags = {"composer": AUTHOR, "artist": "Dick Hill", "album_artist": "Someone"}
        audit = self.audit(self.folder("Killing Floor"), [OTHER_READER])
        self.assertEqual(audit.confidence, "HIGH")
        self.assertFalse(audit.narrator_conflict)
        self.assertEqual(audit.notes, [])

    def test_a_composer_or_comment_that_says_read_by_is_evidence(self):
        self.tags = {"composer": AUTHOR, "comment": "Unabridged. Read by Jeff Hays. (P) 2010 Brilliance"}
        audit = self.audit(self.folder("Killing Floor"), [OTHER_READER])
        self.assertNotEqual(audit.confidence, "HIGH")
        self.assertEqual(audit.narrator_conflict["file"], "Jeff Hays")


# ---------------------------------------------------------------------------------------- 7
class Test7RuntimeStillWins(PipelineCase):
    def test_an_agreeing_narrator_never_lifts_a_runtime_veto(self):
        audit = self.audit(self.folder("Killing Floor (Read by Jeff Hays)"), [A], hours=9.0)
        self.assertEqual(audit.confidence, "LOW")
        self.assertTrue(audit.match.runtime_note)
        self.assertIn(audit.match.runtime_note, audit.notes)
        self.assertFalse(audit.narrator_conflict)
        self.assertEqual(self.tag_calls, [])

    def test_an_agreeing_candidate_with_a_runtime_conflict_is_not_lifted_over_one_that_fits(self):
        fits = replace(OTHER_READER, subtitle="Reacher")
        wrong_length = replace(A, hours=9.0)
        match = run_match([fits, wrong_length], unit(title="Killing Floor Reacher", narrator="Jeff Hays"))
        self.assertEqual(match.asin, fits.asin)
        self.assertEqual(match.narrator_rank_note, "")


# ---------------------------------------------------------------------------------------- 8
class Test8AgreementDoesNotPromote(unittest.TestCase):
    def test_a_low_candidate_read_by_the_files_narrator_stays_low(self):
        weak = replace(A, authors=["Somebody Different"])
        with_narrator = run_match([weak], unit(narrator="Jeff Hays"))
        without = run_match([weak], unit())
        self.assertEqual(with_narrator.confidence, "LOW")
        self.assertEqual((with_narrator.confidence, with_narrator.score, with_narrator.margin),
                         (without.confidence, without.score, without.margin))

    def test_an_agreeing_candidate_under_the_title_floor_is_never_lifted(self):
        top = replace(OTHER_READER, title="Killing Floor", subtitle="")
        stub = replace(A, title="Killing", narrators=["Jeff Hays"])
        match = run_match([top, stub], unit(narrator="Jeff Hays"))
        self.assertEqual(match.asin, top.asin)

    def test_another_work_read_by_the_same_narrator_is_never_lifted(self):
        other_book = replace(A, asin="B0DIEHARD1", title="Die Trying")
        match = run_match([OTHER_READER, other_book], unit(narrator="Jeff Hays"))
        self.assertEqual(match.asin, OTHER_READER.asin)
        self.assertEqual(match.narrator_rank_note, "")


# ---------------------------------------------------------------------------------- the rules
class TestNormalisation(unittest.TestCase):
    def test_agreement_on_surname_and_first_initial(self):
        agree = matching.narrators_agree
        self.assertTrue(agree("Jeff Hays", ["Jeff Hays"]))
        self.assertTrue(agree("read by J. Hays", ["Jeff Hays"]))
        self.assertTrue(agree("Narrated by: JEFF HAYS", ["Jeff  Hays."]))
        self.assertTrue(agree("Zoë Wanamaker", ["Zoe Wanamaker"]))
        self.assertTrue(agree("Ian McKellen", ["Sir Ian McKellen"]))
        self.assertFalse(agree("Jeff Hays", ["Dick Hill"]))
        self.assertFalse(agree("Jeff Hays", ["Kate Hays"]))  # same surname, another first initial
        self.assertFalse(agree("Stanley Lombardo", ["Ian McKellen"]))

    def test_multi_narrator_strings_split(self):
        agree = matching.narrators_agree
        for text in ("Kate Reading & Michael Kramer", "Kate Reading; Michael Kramer",
                     "Kate Reading, Michael Kramer", "Kate Reading and Michael Kramer"):
            with self.subTest(text=text):
                self.assertTrue(agree(text, ["Michael Kramer"]))
                self.assertFalse(agree(text, ["Tim Gerard Reynolds"]))
        self.assertTrue(agree("Jeff Hays", ["Someone Else", "Jeff Hays"]))

    def test_nothing_on_either_side_is_unknown_not_disagreement(self):
        agree = matching.narrators_agree
        self.assertIsNone(agree("", ["Jeff Hays"]))
        self.assertIsNone(agree("Jeff Hays", []))
        self.assertIsNone(agree("Jeff Hays", ["Full Cast"]))
        self.assertIsNone(agree("Various", ["Jeff Hays"]))

    def test_tag_reading(self):
        from audiobind.units import narrator_from_tags
        self.assertEqual(narrator_from_tags({"narrator": "Jeff Hays"}), "Jeff Hays")
        self.assertEqual(narrator_from_tags({"narrator": "Read by Jeff Hays"}), "Jeff Hays")
        self.assertEqual(narrator_from_tags({"composer": "Read by Jeff Hays"}), "Jeff Hays")
        self.assertEqual(narrator_from_tags({"comment": "Narrated by J. Hays."}), "J. Hays")
        self.assertEqual(narrator_from_tags({"composer": "Lee Child"}), "")
        self.assertEqual(narrator_from_tags({"artist": "Read by Jeff Hays"}), "")  # never artist
        self.assertEqual(narrator_from_tags({"comment": "A gripping thriller."}), "")
        self.assertEqual(narrator_from_tags({}), "")
        # the explicit tag wins over a phrase elsewhere
        self.assertEqual(narrator_from_tags({"narrator": "Jeff Hays", "comment": "Read by Dick Hill"}),
                         "Jeff Hays")


if __name__ == "__main__":
    unittest.main()

"""An adaptation (Dramatized Adaptation / GraphicAudio / full cast / audio drama) the folder did
not ask for must never grade HIGH; one the folder does ask for must not be punished.

From the live library: three Riyria Revelations folders converted from the plain Tim Gerard
Reynolds editions now pick the GraphicAudio dramatizations, and "Rise of Empire" did so at HIGH
(its catalog search returned the dramatization alone, so the margin was 0.978).
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from audiobind import catalog, matching, pipeline
from audiobind.catalog import Product
from audiobind.matching import Match, grade
from audiobind.probe import Probe
from audiobind.state import State
from audiobind.units import BookUnit, Part
from tests.test_match_fixtures import FIXTURES, RANK, case_hours, case_problems, library_unit, run_case

REPO = Path(__file__).resolve().parent.parent
CACHE = REPO / "docs" / "match-catalog-cache.json"
S = "Michael J. Sullivan/"

#: (name, library folder, catalog product keys, expectation) - see test_match_fixtures.case_problems
CASES = [
    # 1. a plain folder whose search finds only the dramatization: never HIGH
    ("plain_folder_dramatized_only", S + "Micheal J. Sullivan - Rise of Empire - Riyria Revelations, Book 2",
     ["rise_dramatized"], {"max_tier": "MEDIUM", "asin": "B09P49F6J7"}),
    ("plain_short_folder_dramatized_only", S + "Michael J. Sullivan - Rise of Empire",
     ["rise_dramatized"], {"max_tier": "MEDIUM", "asin": "B09P49F6J7"}),
    # ... and MEDIUM, not LOW: title and author genuinely match, so it stays a suggestion
    ("unasked_adaptation_is_still_medium", S + "Michael J. Sullivan - Rise of Empire",
     ["rise_dramatized"], {"tier": "MEDIUM", "asin": "B09P49F6J7"}),
    # 2. a folder that says it is the dramatization keeps HIGH
    ("folder_says_dramatized", S + "Michael J. Sullivan - Rise of Empire [Dramatized Adaptation]",
     ["rise_dramatized"], {"tier": "HIGH", "asin": "B09P49F6J7"}),
    # 3. GraphicAudio is who makes the [Dramatized Adaptation] titles: any marker asks for one
    ("folder_says_graphicaudio", S + "Michael J. Sullivan - Rise of Empire (GraphicAudio)",
     ["rise_dramatized"], {"tier": "HIGH", "asin": "B09P49F6J7"}),
    # 4. the marker may sit in the subtitle or a parenthetical
    ("full_cast_subtitle", S + "Michael J. Sullivan - Rise of Empire",
     ["rise_full_cast"], {"max_tier": "MEDIUM", "asin": "B0TESTFULC"}),
    ("audio_drama_title", S + "Michael J. Sullivan - Rise of Empire",
     ["rise_audio_drama"], {"max_tier": "MEDIUM", "asin": "B0TESTDRAM"}),
    ("folder_says_full_cast", S + "Michael J. Sullivan - Rise of Empire (Full Cast)",
     ["rise_full_cast"], {"tier": "HIGH", "asin": "B0TESTFULC"}),
    # 5. no regression where a plain edition is the pick
    ("plain_only", S + "Michael J. Sullivan - Rise of Empire",
     ["rise_plain"], {"tier": "HIGH", "asin": "B0081IIZ6Y"}),
    ("theft_plain_only", S + "Michael J. Sullivan - Theft of Swords",
     ["theft_plain"], {"tier": "HIGH", "asin": "B007KSJKI8"}),
]

#: 5. the same title/author with a plain candidate present: the numbers must not move. Pinned
#: from 0.21.0-dev11. (name, folder, keys, (tier, asin, score, title_sim, author_sim, margin))
#: 0.21.0-dev13 moved both of its cases out, on purpose - the tie-break below fixes them:
#: "plain_and_dramatized" (LOW, margin 0) is now TIEBREAK_CASES "tie_plain_wins" (HIGH), and
#: "theft_live_shape" (MEDIUM on the dramatization) is "theft_live_shape_plain_wins"
UNCHANGED: list = []


#: extra catalog entries for the tie-break cases: an adaptation of a *different* book than the
#: folder's, which must keep counting as a rival like any other work
EXTRA = {
    "dune_messiah_dramatized": dict(FIXTURES["dune_messiah"], asin="B0TESTDMDA",
                                    title="Dune Messiah [Dramatized Adaptation]", runtime_length_min=500),
}
FIXTURES_PLUS = {**FIXTURES, **EXTRA}

#: the tie-break: an adaptation the folder did not ask for never outranks a plain edition of the
#: same book and never counts as its rival; a folder that asks for one gets it.
#: (name, library folder, catalog product keys - in catalog order, expectation)
TIEBREAK_CASES = [
    # 1. a plain folder, the plain edition and an adaptation scoring identically: the plain one,
    #    at HIGH. Both catalog orders, so the pick never rides on which came back first
    ("tie_plain_wins", S + "Michael J. Sullivan - Rise of Empire",
     ["rise_dramatized", "rise_plain"], {"tier": "HIGH", "asin": "B0081IIZ6Y"}),
    ("tie_plain_wins_other_order", S + "Michael J. Sullivan - Rise of Empire",
     ["rise_plain", "rise_dramatized"], {"tier": "HIGH", "asin": "B0081IIZ6Y"}),
    ("heir_tie_plain_wins", S + "Michael J. Sullivan - Heir of Novron",
     ["heir_dramatized", "heir_novron"], {"tier": "HIGH", "asin": "B008UCYCSQ"}),
    # ... also when the marker is only in the subtitle, so the titles are identical
    ("tie_same_title_plain_wins", S + "Michael J. Sullivan - Rise of Empire",
     ["rise_full_cast", "rise_plain"], {"tier": "HIGH", "asin": "B0081IIZ6Y"}),
    # ... and when the adaptation's "Book 1" subtitle out-scores the plain "Volume 1" (the live
    #     Theft of Swords shape, 1.0 vs 0.978): a different production of the same book must not
    #     beat the plain edition outright either
    #     (HIGH since the " - <Series> - Book N" tail is dropped as a title reading: before that,
    #     "Theft of Swords" was only a window of this folder title and graded LOW)
    ("theft_live_shape_plain_wins", S + "Michael J. Sullivan - Theft of Swords - Riyria Revelations - Book 1",
     ["theft_dramatized", "theft_plain"], {"tier": "HIGH", "asin": "B007KSJKI8"}),
    # 2. a folder that asks for the adaptation gets it, and may reach HIGH
    ("asked_dramatized_tie", S + "Michael J. Sullivan - Rise of Empire [Dramatized Adaptation]",
     ["rise_plain", "rise_dramatized"], {"tier": "HIGH", "asin": "B09P49F6J7"}),
    ("asked_graphicaudio_tie", S + "Michael J. Sullivan - Rise of Empire (GraphicAudio)",
     ["rise_plain", "rise_dramatized"], {"tier": "HIGH", "asin": "B09P49F6J7"}),
    ("asked_full_cast_tie", S + "Michael J. Sullivan - Rise of Empire (Full Cast)",
     ["rise_plain", "rise_full_cast"], {"tier": "HIGH", "asin": "B0TESTFULC"}),
    # 3. the adaptation alone is still returned, still capped at MEDIUM - also beside a plain
    #    book that is a different work (the author's other titles): that one must not take its place
    ("adaptation_alone_medium", S + "Michael J. Sullivan - Rise of Empire",
     ["rise_dramatized"], {"tier": "MEDIUM", "asin": "B09P49F6J7"}),
    ("adaptation_beside_other_plain_book", S + "Michael J. Sullivan - Rise of Empire",
     ["rise_dramatized", "hollow_world"], {"tier": "MEDIUM", "asin": "B09P49F6J7"}),
]

#: 4. a plain edition that genuinely scores better: pick and numbers pinned from 0.21.0-dev12.
#: (name, folder, keys, (tier, asin, score, title_sim, author_sim, margin))
TIEBREAK_UNCHANGED = [
    ("plain_better_than_other_books_adaptation", S + "Michael J. Sullivan - Hollow World",
     ["rise_dramatized", "hollow_world"], ("HIGH", "B00IFL59DO", 1.0, 1.0, 1.0, 0.461)),
    ("dune_beside_messiah_adaptation", "Frank Herbert/Frank Herbert - Dune",
     ["dune_messiah_dramatized", "dune", "dune_messiah", "children_of_dune"],
     ("HIGH", "B002V1OF70", 1.0, 1.0, 1.0, 0.2)),
    # an adaptation of a different book is still a rival: it alone sets this margin
    ("other_books_adaptation_still_a_rival", "Frank Herbert/Frank Herbert - Dune",
     ["dune_messiah_dramatized", "dune"], ("HIGH", "B002V1OF70", 1.0, 1.0, 1.0, 0.2)),
]


#: cases that fail today, and why. The test asserts they STILL fail, so a fix has to move the
#: case out of here (and say so) rather than pass unnoticed.
#: (0.21.0-dev12 moved every Step-1 case out: an unasked adaptation is capped at MEDIUM)
#: (0.21.0-dev13 moved every tie-break case out: the unasked production ranks below the asked
#: one of the same work and is not its rival)
KNOWN_GAPS: dict[str, str] = {}


def run_products(rel: str, keys: list[str], local_hours: float = 0.0) -> matching.Match:
    """run_case over FIXTURES plus this file's EXTRA entries, in the given catalog order."""
    products = [Product.from_audible(FIXTURES_PLUS[k]) for k in keys]
    with mock.patch.object(catalog, "search", lambda *a, **k: list(products)), \
            mock.patch.object(catalog, "book", lambda asin: {}):
        return matching.match_unit(library_unit(rel), local_hours=local_hours)


def _cache_hours(data: dict, asin: str) -> float:
    """The frozen catalogue's runtime for ``asin`` (MATCH-HOLES: the files' runtime in a frozen case)."""
    for payload in data.values():
        for product in (payload or {}).get("products") or []:
            if product.get("asin") == asin and product.get("runtime_length_min"):
                return round(float(product["runtime_length_min"]) / 60, 2)
    raise AssertionError(f"{asin} has no runtime in the frozen catalog cache")


def frozen_match(rel: str, expected_asin: str) -> matching.Match:
    """match_unit for library folder ``rel`` against the committed catalog cache, offline. The files
    are given the expected pick's catalogue runtime (MATCH-HOLES)."""
    data = json.loads(CACHE.read_text(encoding="utf-8"))
    hours = _cache_hours(data, expected_asin)
    with mock.patch.object(catalog, "_get_json", lambda url, *a, **k: data.get(url)):
        return matching.match_unit(library_unit(rel), local_hours=hours)


class TestAdaptationFixtures(unittest.TestCase):
    def check(self, name: str, problems: list[str], got: str) -> None:
        if name in KNOWN_GAPS:
            self.assertTrue(problems, f"{name} now passes ({got}): move it out of KNOWN_GAPS")
        else:
            self.assertFalse(problems, f"{problems}: {got}")

    def test_cases(self):
        for name, rel, keys, want in CASES:
            with self.subTest(name):
                match = run_case(rel, keys, case_hours(keys, want))
                got = f"{match.confidence} {match.asin or '-'} t={match.title_sim} margin={match.margin}"
                self.check(name, case_problems(match, want), got)

    def test_plain_candidate_present_unchanged(self):
        for name, rel, keys, want in UNCHANGED:
            with self.subTest(name):
                m = run_case(rel, keys, case_hours(keys, {"asin": want[1]}))
                self.assertEqual((m.confidence, m.asin, m.score, m.title_sim, m.author_sim, m.margin), want)

    def test_tiebreak_cases(self):
        for name, rel, keys, want in TIEBREAK_CASES:
            with self.subTest(name):
                match = run_products(rel, keys, case_hours(keys, want, FIXTURES_PLUS))
                got = f"{match.confidence} {match.asin or '-'} score={match.score} margin={match.margin}"
                self.check(name, case_problems(match, want), got)

    def test_tiebreak_plain_better_unchanged(self):
        for name, rel, keys, want in TIEBREAK_UNCHANGED:
            with self.subTest(name):
                m = run_products(rel, keys, case_hours(keys, {"asin": want[1]}, FIXTURES_PLUS))
                self.assertEqual((m.confidence, m.asin, m.score, m.title_sim, m.author_sim, m.margin), want)

    def test_live_rise_of_empire_from_frozen_cache(self):
        # the real catalog responses. The author search finds nothing ("Micheal"), so the
        # dramatization was the only candidate: HIGH, then (0.21.0-dev12) MEDIUM. The bare-title
        # reading now also finds the plain edition, which ties it and wins the tie (0.21.0-dev13)
        want = {"tier": "HIGH", "asin": "B0081IIZ6Y"}
        match = frozen_match(S + "Micheal J. Sullivan - Rise of Empire - Riyria Revelations, Book 2",
                             want["asin"])
        self.check("live_rise_of_empire", case_problems(match, want), f"{match.confidence} {match.asin}")

    def test_live_riyria_from_frozen_cache(self):
        # the other two live folders: each picks its plain edition, never the dramatization
        for rel, asin in [
            (S + "Michael J. Sullivan - Theft of Swords - Riyria Revelations - Book 1", "B007KSJKI8"),
            (S + "Michael J. Sullivan - Heir of Novron - Riyira Revelations Book 03", "B008UCYCSQ"),
        ]:
            with self.subTest(rel):
                match = frozen_match(rel, asin)
                self.assertEqual((match.confidence, match.asin), ("HIGH", asin))


class TestAdaptationLabel(unittest.TestCase):
    def test_markers(self):
        for text, label in [
            ("Rise of Empire [Dramatized Adaptation]", "a Dramatized Adaptation"),
            ("Rise of Empire (dramatised adaptation)", "a Dramatized Adaptation"),
            ("Rise of Empire GraphicAudio", "a GraphicAudio production"),
            ("Rise.of.Empire.Graphic_Audio", "a GraphicAudio production"),
            ("A Full-Cast Production", "a full-cast production"),
            ("Full.Cast", "a full-cast production"),
            ("The BBC Audio Drama", "an audio drama"),
            ("Audio Dramas Collection", "an audio drama"),
            # the scene's abbreviation, in brackets only (live: "02 The Rose and the Thorn [GA]")
            ("02 The Rose and the Thorn [GA]", "a GraphicAudio production"),
            ("The Rose and the Thorn (GA)", "a GraphicAudio production"),
            ("The Rose and the Thorn [ga] [Unabridged]", "a GraphicAudio production"),
        ]:
            with self.subTest(text):
                self.assertEqual(matching.adaptation_label(text), label)

    def test_not_markers(self):
        for text in ["Rise of Empire", "The Graphic Novel", "Castaway", "Broadcast News",
                     "Dramatic Audio", "Full Castle", "The Adaptation", "Audio Dramatics",
                     # a bare GA is two letters of prose, never a marker on its own
                     "GA", "Gatsby", "The Ganges", "Rise of Empire GA"]:
            with self.subTest(text):
                self.assertEqual(matching.adaptation_label(text), "")

    def test_marker_is_not_part_of_the_work(self):
        a = ["Michael J. Sullivan"]
        for title in ["Rise of Empire [Dramatized Adaptation]", "Rise of Empire (Audio Drama)",
                      "Rise of Empire GraphicAudio", "Rise of Empire"]:
            with self.subTest(title):
                self.assertTrue(matching._same_work(Product(asin="1", title=title, authors=a),
                                                    Product(asin="2", title="Rise of Empire", authors=a)))
        # only marker groups go: other brackets still tell works apart
        self.assertFalse(matching._same_work(Product(asin="1", title="Rise (Book 2)", authors=a),
                                             Product(asin="2", title="Rise (Book 3)", authors=a)))
        self.assertFalse(matching._same_work(Product(asin="1", title="Rise of Empire [Dramatized Adaptation]",
                                                     authors=["Someone Else"]),
                                             Product(asin="2", title="Rise of Empire", authors=a)))

    def test_subtitle_counts_and_the_folder_cancels(self):
        product = Product(asin="B0X", title="Rise of Empire", subtitle="A Full Cast Production")
        self.assertEqual(matching.unasked_adaptation(product, ("Rise of Empire",)), "a full-cast production")
        # any marker on the folder side asks for an adaptation, not only the same one
        self.assertEqual(matching.unasked_adaptation(product, ("Rise of Empire (GraphicAudio)",)), "")
        self.assertEqual(matching.unasked_adaptation(Product(asin="B0Y", title="Rise of Empire"), ("x",)), "")


class TestGradeCap(unittest.TestCase):
    PRODUCT = Product(asin="B0TEST", title="Anything", authors=["Someone"], hours=10.0, language="english")

    def grade(self, **kwargs):
        return grade(Match(product=self.PRODUCT, **kwargs))

    def test_high_numbers_capped_at_medium(self):
        strong = dict(title_sim=1.0, author_sim=1.0, margin=0.9, author_known=True)
        self.assertEqual(self.grade(**strong), "HIGH")
        self.assertEqual(self.grade(**strong, unasked_adaptation="a Dramatized Adaptation"), "MEDIUM")

    def test_cap_never_lifts_or_drops_a_lower_grade(self):
        weak = dict(title_sim=0.86, author_sim=0.7, margin=0.01, author_known=True)
        self.assertEqual(self.grade(**weak), self.grade(**weak, unasked_adaptation="an audio drama"))
        low = dict(title_sim=0.5, author_sim=1.0, margin=0.5, author_known=True)
        self.assertEqual(self.grade(**low, unasked_adaptation="an audio drama"), "LOW")
        # MATCH-HOLES: a title-only match is LOW (was MEDIUM); the cap leaves it there
        title_only = dict(title_sim=1.0, margin=0.5, author_known=False)
        self.assertEqual(self.grade(**title_only, unasked_adaptation="an audio drama"), "LOW")
        self.assertEqual(self.grade(**title_only),
                         self.grade(**title_only, unasked_adaptation="an audio drama"))


RISE_BOOK = {"asin": "B09P49F6J7", "title": "Rise of Empire [Dramatized Adaptation]",
             "authors": [{"name": "Michael J. Sullivan"}], "runtimeLengthMin": 1225, "language": "english"}


class TestWantedSide(unittest.TestCase):
    def test_a_pinned_adaptation_stays_high(self):
        # the operator chose it: a pin is never searched and never flagged
        with mock.patch.object(catalog, "book", lambda asin: dict(RISE_BOOK)):
            m = matching.match_unit(library_unit(S + "Michael J. Sullivan - Rise of Empire"), "B09P49F6J7")
        self.assertEqual((m.asin, m.confidence, m.unasked_adaptation), ("B09P49F6J7", "HIGH", ""))

    def test_embedded_tag_title_asks_for_it(self):
        # the ingest retry puts the tag title in title_guess while name stays the folder's
        unit = library_unit(S + "Michael J. Sullivan - Rise of Empire")
        products = [Product.from_audible(FIXTURES["rise_dramatized"])]
        hours = case_hours(["rise_dramatized"], {})  # MATCH-HOLES: the files' runtime agrees
        with mock.patch.object(catalog, "search", lambda *a, **k: list(products)), \
                mock.patch.object(catalog, "book", lambda asin: {}):
            plain = matching.match_unit(unit, local_hours=hours)
            unit.title_guess = "Rise of Empire [Dramatized Adaptation]"
            tagged = matching.match_unit(unit, local_hours=hours)
        self.assertEqual((plain.confidence, plain.unasked_adaptation), ("MEDIUM", "a Dramatized Adaptation"))
        self.assertEqual((tagged.confidence, tagged.unasked_adaptation), ("HIGH", ""))


KEY = S + "Michael J. Sullivan - Rise of Empire"


class TestPipelineNote(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(Path(self.dir.name) / "state")
        self.converted = []
        products = [Product.from_audible(FIXTURES["rise_dramatized"])]
        patches = [
            # the catalog's own runtime, so the runtime hold cannot be what stops the conversion
            mock.patch.object(pipeline, "probe", return_value=Probe(duration=1225 * 60, codec="mp3", channels="2")),
            mock.patch.object(pipeline.os.path, "getsize", return_value=1),
            mock.patch.object(matching.catalog, "book", lambda asin: {}),
            mock.patch.object(matching.catalog, "search", lambda *a, **k: list(products)),
            mock.patch.object(pipeline.catalog, "chapters", return_value=[]),
            mock.patch.object(pipeline, "effective_auto_tiers", return_value={"HIGH"}),
            mock.patch.object(pipeline, "convert_unit", side_effect=lambda audit, **_k: self.converted.append(1)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_note_evidence_and_no_auto_convert(self):
        path = "/library/" + KEY
        unit = BookUnit(path=path, name="Michael J. Sullivan - Rise of Empire", parent=str(Path(path).parent),
                        parts=[Part("x", [path + "/01.mp3"])], rel_path=KEY,
                        author_guess="Michael J. Sullivan", title_guess="Rise of Empire")
        audit = pipeline.process_unit(self.state, unit, log=lambda *_: None)
        row = self.state.get(KEY)
        self.assertEqual(audit.confidence, "MEDIUM")
        self.assertIn("catalog hit is a Dramatized Adaptation and your folder does not say so", row.note)
        self.assertEqual(json.loads(row.detail)["match"]["unasked_adaptation"], "a Dramatized Adaptation")
        self.assertEqual(self.converted, [])
        self.assertEqual(row.status, "review")


if __name__ == "__main__":
    unittest.main()

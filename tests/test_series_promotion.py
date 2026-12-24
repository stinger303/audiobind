"""AB-MATCH-L23: below the title floor, promote only on independent agreement.

The 0.60 title floor stays the publish gate for title evidence. A candidate under it is still scored
and ranked, and is published when it corroborates the folder on every independent signal at once:
catalog series name, explicit series position, author and language. Runtime is checked last and only
ever refuses. A promoted match is graded LOW and carries a note naming the corroboration.

The pools are real rows of the LibraForge capture (/opt/data/ab-bench/capture-misses.json), trimmed to
the fields matching reads.
"""

import unittest
from dataclasses import replace
from unittest import mock

from audiobind import catalog, matching
from audiobind.catalog import Product
from tests.test_match_fixtures import library_unit


def p(asin, title, author, series="", pos="", hours=0.0, language="english"):
    return Product(asin=asin, title=title, authors=[author], series=series, sequence=pos, hours=hours,
                   language=language)


ARROWS = "Mark Arrows"
TMB = "12 Miles Below"
TMB_FOLDER = f"{ARROWS}/{TMB}/Book 1 - The Frozen Realm"
TMB_ANSWER = "B0C1PZR5TS"
#: the right series, the wrong volume (positions 2-7); B0CJKKMBNX is inside the runtime tolerance
TMB_SIBLINGS = {"B0CJKKMBNX", "B0CN1XVFSC", "B0CV6547GB", "B0FG8HRTP3", "B0FJSXNW32", "B0GP3J241V"}
FROZEN_RIVER = "B0BXK22XJV"


def tmb_pool(answer=True):
    pool = [
        p(FROZEN_RIVER, "The Frozen River", "Ariel Lawhon", hours=15.08),
        p("B08Z73RSVM", "The Frozen Deep", "Wilkie Collins", hours=3.08),
        p("B0CKZH2Y5F", "The Briar Club", "Kate Quinn", hours=15.05),
        p("B0FJSXNW32", "12 Miles Below VI: The Icon of Stars", ARROWS, TMB, "6", 22.42),
        p("B0CV6547GB", "12 Miles Below IV: The Mite Forge", ARROWS, TMB, "4", 17.38),
        p("B0FG8HRTP3", "12 Miles Below V: The Warlock", ARROWS, TMB, "5", 17.57),
        p("B0GP3J241V", "12 Miles Below VII: Path of the Mitespeaker", ARROWS, TMB, "7", 20.45),
        p("B0CJKKMBNX", "12 Miles Below II: A House Reborn", ARROWS, TMB, "2", 16.22),
        p("B0CN1XVFSC", "12 Miles Below III: Grand Design", ARROWS, TMB, "3", 17.30),
    ]
    if answer:
        pool.insert(2, p(TMB_ANSWER, "12 Miles Below", ARROWS, TMB, "1", 14.48))
    return pool


RING = "Seth Ring"
BMF_FOLDER = f"{RING}/Battle Mage Farmer/Book 7 - Separation"
BMF_ANSWER = "B0CQQGL5YH"
BMF_GERMAN = "B0D2FSHN2Q"


def bmf_pool():
    return [
        p(BMF_GERMAN, "Trennung [Separation]", RING, "Kampfmagischer Farmer [Battle Mage Farmer]", "7",
          13.87, "german"),
        p(BMF_ANSWER, "Separation: A Fantasy LitRPG Adventure", RING, "Battle Mage Farmer", "7", 11.75),
        p("B0DYWLBRSL", "Separation of Church and Hate", "Jane Doe", hours=9.4),
        p("B0B75K91ZL", "Germination", RING, "Battle Mage Farmer", "2", 12.0),
        p("B09WRTK4DS", "Domestication", RING, "Battle Mage Farmer", "1", 12.02),
        p("B0BJW6XXFM", "Cultivation", RING, "Battle Mage Farmer", "3", 12.47),
    ]


DINNIMAN = "Matt Dinniman"
DCC = "Dungeon Crawler Carl"
DCC_FOLDER = f"{DINNIMAN}/{DCC}/Book 1 - The Apocalypse Will be Televised"
DCC_ANSWER = "B08V8B2CGV"


def dcc_pool():
    return [
        p(DCC_ANSWER, DCC, DINNIMAN, DCC, "1", 13.52),
        p("B0FBJ2WFHK", "Operation Bounce House", DINNIMAN, hours=10.8),
        p("B0CDXWSS5D", "The Eye of the Bedlam Bride", DINNIMAN, DCC, "6", 26.77),
        p("B0934GTSGT", "Carl's Doomsday Scenario", DINNIMAN, DCC, "2", 11.47),
        p("B094XCNV6G", "The Dungeon Anarchist's Cookbook", DINNIMAN, DCC, "3", 16.9),
        p("B0HQZB8HKK", "El ojo de la novia demencial", DINNIMAN, f"{DCC} (Spanish)", "6", 30.2, "spanish"),
    ]


def run(folder, products, local_hours):
    unit = library_unit(folder)
    with mock.patch.object(catalog, "search", lambda *a, **k: list(products)), \
            mock.patch.object(catalog, "book", lambda asin: {}):
        return matching.match_unit(unit, local_hours=local_hours)


class Base(unittest.TestCase):
    def setUp(self):
        catalog.cache_clear()
        self.addCleanup(catalog.cache_clear)


class TestPositiveFixtures(Base):
    """The answer is in the pool, scored below the floor, and is published on series agreement."""

    def test_the_frozen_realm_publishes_book_1_not_the_frozen_river(self):
        unit = library_unit(TMB_FOLDER)
        self.assertEqual((unit.author_guess, unit.series_guess), (ARROWS, TMB))
        m = run(TMB_FOLDER, tmb_pool(), 14.5)
        self.assertEqual(m.asin, TMB_ANSWER)
        self.assertEqual(m.confidence, "LOW")
        self.assertLess(m.title_sim, matching.TITLE_FLOOR)
        self.assertIn("catalog series '12 Miles Below' Book 1", m.series_promotion)
        self.assertIn("over 'The Frozen River' (its author agrees 0.", m.series_promotion)
        self.assertIn("graded LOW", m.series_promotion)
        # every other candidate is still kept for the panel, the replaced pick among them
        self.assertIn(FROZEN_RIVER, [a["asin"] for a in m.alternates])

    def test_battle_mage_farmer_prefers_the_english_original(self):
        m = run(BMF_FOLDER, bmf_pool(), 11.76)
        self.assertEqual(m.asin, BMF_ANSWER)
        self.assertEqual(m.confidence, "LOW")
        self.assertIn("over 'Trennung [Separation]' (its language is german)", m.series_promotion)

    def test_dungeon_crawler_carl_is_published_instead_of_nothing(self):
        m = run(DCC_FOLDER, dcc_pool(), 13.53)
        self.assertEqual(m.asin, DCC_ANSWER)
        self.assertEqual(m.confidence, "LOW")
        self.assertEqual(m.rejected, "")
        self.assertIn("catalog series 'Dungeon Crawler Carl' Book 1", m.series_promotion)
        self.assertNotIn(" over ", m.series_promotion.split(", not on its title")[0])
        self.assertIn("runtime 13:31 vs your 13:32 files within 15%", m.series_promotion)


class TestNegativeFixtures(Base):
    def test_the_right_series_the_wrong_volume_is_never_promoted(self):
        # without the answer, nothing in the pool agrees on position: no promotion at all
        m = run(TMB_FOLDER, tmb_pool(answer=False), 14.5)
        self.assertNotIn(m.asin, TMB_SIBLINGS)
        self.assertEqual(m.series_promotion, "")

    def test_a_sibling_inside_the_runtime_tolerance_is_still_refused_on_position(self):
        # B0CJKKMBNX (Book 2) runs 16.22h: files of 15.0h are within 15% of it, so runtime alone
        # would let it through - the position is what rejects it
        pool = tmb_pool(answer=False)
        m = run(TMB_FOLDER, pool, 15.0)
        self.assertTrue(matching.runtime_ok(15.0, 16.22, 0.15))
        self.assertNotIn(m.asin, TMB_SIBLINGS)
        self.assertEqual(m.series_promotion, "")

    def test_a_runtime_conflict_vetoes_however_well_the_series_agrees(self):
        pool = [replace(x, hours=25.0) if x.asin == TMB_ANSWER else x for x in tmb_pool()]
        m = run(TMB_FOLDER, pool, 14.5)
        self.assertNotEqual(m.asin, TMB_ANSWER)
        self.assertEqual(m.series_promotion, "")

    def test_a_runtime_conflicting_pick_is_never_lifted_over_the_answer(self):
        # the old pick with a conflicting runtime: no new rule puts it first
        pool = [replace(x, hours=30.0) if x.asin == FROZEN_RIVER else x for x in tmb_pool()]
        m = run(TMB_FOLDER, pool, 14.5)
        self.assertEqual(m.asin, TMB_ANSWER)


class TestNoSingleSignalPromotes(Base):
    """Each signal alone - or every signal but one - leaves today's decision untouched."""

    def decision(self, folder, pool, hours):
        m = run(folder, pool, hours)
        return m.asin, m.series_promotion

    def test_no_position_in_the_folder(self):
        asin, note = self.decision(f"{ARROWS}/{TMB}/The Frozen Realm", tmb_pool(), 14.5)
        self.assertEqual(note, "")
        self.assertNotEqual(asin, TMB_ANSWER)

    def test_no_series_in_the_folder(self):
        asin, note = self.decision(f"{ARROWS}/Book 1 - The Frozen Realm", tmb_pool(), 14.5)
        self.assertEqual(note, "")
        self.assertNotEqual(asin, TMB_ANSWER)

    def test_the_catalog_series_name_disagrees(self):
        pool = [replace(x, series="Twelve Leagues Under") if x.asin == TMB_ANSWER else x for x in tmb_pool()]
        asin, note = self.decision(TMB_FOLDER, pool, 14.5)
        self.assertEqual((asin == TMB_ANSWER, note), (False, ""))

    def test_the_catalog_position_is_missing(self):
        pool = [replace(x, sequence="") if x.asin == TMB_ANSWER else x for x in tmb_pool()]
        asin, note = self.decision(TMB_FOLDER, pool, 14.5)
        self.assertEqual((asin == TMB_ANSWER, note), (False, ""))

    def test_another_language(self):
        pool = [replace(x, language="german") if x.asin == TMB_ANSWER else x for x in tmb_pool()]
        asin, note = self.decision(TMB_FOLDER, pool, 14.5)
        self.assertEqual((asin == TMB_ANSWER, note), (False, ""))

    def test_another_author(self):
        pool = [replace(x, authors=["Someone Else"]) if x.asin == TMB_ANSWER else x for x in tmb_pool()]
        asin, note = self.decision(TMB_FOLDER, pool, 14.5)
        self.assertEqual((asin == TMB_ANSWER, note), (False, ""))

    def test_no_author_in_the_folder(self):
        asin, note = self.decision(f"{TMB}/Book 1 - The Frozen Realm", tmb_pool(), 14.5)
        self.assertEqual(note, "")

    def test_runtime_agreement_alone_promotes_nothing(self):
        # Frozen River's runtime is made exact: still not promoted over the answer, and with the
        # answer gone it stays the title pick it always was - never a series promotion
        pool = [replace(x, hours=14.5) if x.asin == FROZEN_RIVER else x for x in tmb_pool(answer=False)]
        m = run(TMB_FOLDER, pool, 14.5)
        self.assertEqual(m.series_promotion, "")


class TestTitleEvidenceStillGoverns(Base):
    def test_an_above_floor_pick_with_no_catalog_series_keeps_its_place(self):
        # the catalog lists the right book with no series: silence is no contradiction
        pool = [p("B0RIGHT001", "The Frozen Realm", ARROWS, hours=14.5),
                p("B0SIBL0001", "12 Miles Below", ARROWS, TMB, "1", 14.48)]
        m = run(TMB_FOLDER, pool, 14.5)
        self.assertEqual(m.asin, "B0RIGHT001")
        self.assertEqual(m.series_promotion, "")

    def test_a_below_floor_pick_that_agrees_is_published_itself(self):
        # capture row 91: the answer ranks first at title 0.42 and used to be rejected outright
        m = run("Tao Wong/A Thousand Li/Book 5 - The Second Sect",
                [p("B09416PMN1", "A Thousand Li: The Second Sect: A Xianxia Cultivation Epic", "Tao Wong",
                   "A Thousand Li", "5", 11.85),
                 p("B09MR4KNBH", "A Thousand Li: The Second Storm", "Tao Wong", "A Thousand Li", "6", 9.6)],
                11.86)
        self.assertEqual(m.asin, "B09416PMN1")
        self.assertIn("published on series evidence, not on its title", m.series_promotion)

    def test_grade_holds_a_promotion_at_low_whatever_the_numbers(self):
        m = matching.Match(product=p("B0X", "T", "A"), title_sim=1.0, author_sim=1.0, margin=1.0,
                           author_known=True, language="english", series_promotion="why")
        self.assertEqual(matching.grade(m), "LOW")
        self.assertEqual(matching.grade(replace(m, series_promotion="")), "HIGH")

    def test_series_names_compare_without_articles_or_a_series_suffix(self):
        self.assertEqual(matching._series_key("American Dragons Series"), "american dragons")
        self.assertEqual(matching._series_key("An Outcast in Another World"),
                         matching._series_key("Outcast In Another World Series"))
        self.assertNotEqual(matching._series_key("Dungeon Crawler Carl (Spanish)"),
                            matching._series_key(DCC))


class TestRuntimePerturbation(Base):
    """The decision must not lean on an exact runtime: nudged a few percent, it stands."""

    def test_the_promotions_are_stable_under_a_few_percent(self):
        cases = ((TMB_FOLDER, tmb_pool, 14.5, TMB_ANSWER), (BMF_FOLDER, bmf_pool, 11.76, BMF_ANSWER),
                 (DCC_FOLDER, dcc_pool, 13.53, DCC_ANSWER))
        for folder, pool, hours, answer in cases:
            for nudge in (-0.06, -0.03, 0.03, 0.06):
                with self.subTest(folder=folder, nudge=nudge):
                    m = run(folder, pool(), hours * (1 + nudge))
                    self.assertEqual(m.asin, answer)
                    self.assertTrue(m.series_promotion)


class TestSeriesConflictGate(Base):
    """2026-12-23-matching-3: a pick whose catalog series contradicts the folder's is never HIGH, on
    title evidence or not - independent of whether another candidate could be promoted over it."""

    def test_an_exact_title_and_author_in_another_series_is_held_at_low(self):
        m = run(TMB_FOLDER, [p("B0OTHER001", "The Frozen Realm", ARROWS, "Twelve Leagues Under", "1", 14.5)],
                14.5)
        self.assertEqual(m.asin, "B0OTHER001")
        self.assertEqual(m.series_promotion, "")
        self.assertEqual(m.confidence, "LOW")
        self.assertIn("'Twelve Leagues Under'", m.series_conflict)
        self.assertIn("'12 Miles Below'", m.series_conflict)
        self.assertTrue(m.series_conflict.endswith(matching.NOT_AUTO))

    def test_the_same_pick_in_the_folders_series_still_grades_high(self):
        m = run(TMB_FOLDER, [p("B0RIGHT001", "The Frozen Realm", ARROWS, "12 Miles Below Series", "1", 14.5)],
                14.5)
        self.assertEqual((m.confidence, m.series_conflict), ("HIGH", ""))

    def test_catalog_silence_is_no_conflict(self):
        m = run(TMB_FOLDER, [p("B0RIGHT001", "The Frozen Realm", ARROWS, hours=14.5)], 14.5)
        self.assertEqual((m.confidence, m.series_conflict), ("HIGH", ""))

    def test_no_series_in_the_folder_is_no_conflict(self):
        m = run(f"{ARROWS}/The Frozen Realm",
                [p("B0OTHER001", "The Frozen Realm", ARROWS, "Twelve Leagues Under", "1", 14.5)], 14.5)
        self.assertEqual((m.confidence, m.series_conflict), ("HIGH", ""))

    def test_any_series_the_catalog_lists_may_agree(self):
        # a multi-series book: the catalog's first series is not the folder's, a later one is (and
        # the catalog does not keep that order stable between requests)
        product = Product.from_audible({
            "asin": "B0RIGHT001", "title": "The Frozen Realm", "authors": [{"name": ARROWS}],
            "series": [{"title": "Arrowverse", "sequence": "1"}, {"title": TMB, "sequence": "1"}],
            "runtime_length_min": 870, "language": "english"})
        self.assertEqual(product.series_names, ["Arrowverse", TMB])
        m = run(TMB_FOLDER, [product], 14.5)
        self.assertEqual((m.confidence, m.series_conflict), ("HIGH", ""))

    def test_a_shorter_or_longer_spelling_of_the_same_series_agrees(self):
        product = p("B0X", "T", "A")
        for folder, catalog_name in (("Reacher", "Jack Reacher"), ("Jack Reacher", "Reacher"),
                                     ("The Stormlight Archive", "Stormlight Archive"),
                                     ("Dungeon Crawler Carl", "Dungeon Crawler Carl (Spanish)"),
                                     # the match bench's Lincoln Lawyer rows: generic words, the author
                                     ("The Lincoln Lawyer Collection - Michael Connelly",
                                      "A Lincoln Lawyer Novel"),
                                     # nothing distinctive left on the folder side: no evidence either way
                                     ("Michael Connelly Collection", "Harry Bosch")):
            with self.subTest(folder=folder, catalog=catalog_name):
                listed = replace(product, authors=["Michael Connelly"], series=catalog_name)
                self.assertEqual(matching.series_conflict(folder, listed), "")
        self.assertTrue(matching.series_conflict(TMB, replace(product, series="Twelve Leagues Under")))

    def test_grade_holds_a_series_conflict_at_low_whatever_the_numbers(self):
        m = matching.Match(product=p("B0X", "T", "A"), title_sim=1.0, author_sim=1.0, margin=1.0,
                           author_known=True, language="english", series_conflict="why")
        self.assertEqual(matching.grade(m), "LOW")
        self.assertEqual(matching.grade(replace(m, series_conflict="")), "HIGH")


if __name__ == "__main__":
    unittest.main()

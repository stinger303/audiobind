"""RUNTIME-RANK: candidates are ranked on runtime agreement, not on title alone.

The catalogue search lists no runtime, so every candidate used to rank on its title only and the
bare-title abridged recording beat the full one. The matcher now reads the runtime of at most
RUNTIME_ENRICH_MAX candidates from the product detail (memoised), and a candidate whose runtime
conflicts with the files ranks below a title-matching candidate whose runtime does not.
"""

import unittest
from dataclasses import replace
from unittest import mock

from audiobind import catalog, matching
from audiobind.catalog import Product
from tests.test_match_fixtures import library_unit

AUTHOR = "Elena Varga"
TITLE = "Chronicles of the Northern Kingdom"


def product(asin, title=TITLE, subtitle="", authors=(AUTHOR,), hours=0.0, language="english"):
    return Product(asin=asin, title=title, subtitle=subtitle, authors=list(authors), hours=hours,
                   language=language)


class Detail:
    """Stands in for catalog.book: an Audnex-shaped record per ASIN, every call counted."""

    def __init__(self, minutes, products):
        self.minutes = dict(minutes)
        self.titles = {p.asin: p.title for p in products}
        self.authors = {p.asin: list(p.authors) for p in products}
        self.calls = []

    def __call__(self, asin):
        self.calls.append(asin)
        if asin not in self.minutes:
            return {}
        return {"asin": asin, "title": self.titles.get(asin, ""),
                "authors": [{"name": a} for a in self.authors.get(asin, [])],
                "runtimeLengthMin": self.minutes[asin]}


def run(folder, products, local_hours, detail):
    unit = library_unit(folder)
    with mock.patch.object(catalog, "search", lambda *a, **k: list(products)), \
            mock.patch.object(catalog, "book", detail):
        return matching.match_unit(unit, local_hours=local_hours)


class Base(unittest.TestCase):
    def setUp(self):
        catalog.cache_clear()
        self.addCleanup(catalog.cache_clear)


class TestEnrichment(Base):
    """Item 1: runtime from the product detail, bounded and cached."""

    def eight(self):
        # one work, eight listings: no rival of another work, so nothing else asks Audnex
        return [product(f"B0RTRANK{i:02d}") for i in range(8)]

    def test_at_most_the_budget_of_detail_fetches_when_eight_lack_runtime(self):
        products = self.eight()
        detail = Detail({p.asin: 600 for p in products}, products)
        run(f"{AUTHOR}/{AUTHOR} - {TITLE}", products, 10.0, detail)
        self.assertEqual(len(detail.calls), matching.RUNTIME_ENRICH_MAX)
        self.assertEqual(matching.RUNTIME_ENRICH_MAX, 5)
        # the best preliminary ranks are the ones looked up (equal scores keep the search order)
        self.assertEqual(sorted(detail.calls), [p.asin for p in products[:5]])

    def test_a_warm_cache_costs_no_request(self):
        products = self.eight()[:3]
        for p in products:
            catalog.cache_put(catalog._book_url(p.asin),
                              {"asin": p.asin, "title": p.title, "runtimeLengthMin": 600})
        detail = Detail({}, products)
        entries = [matching._score_product(p, TITLE, AUTHOR, 10.0) for p in products]
        with mock.patch.object(catalog, "book", detail), \
                mock.patch.object(catalog, "_get_json", side_effect=AssertionError("no request")):
            matching._rank_productions(entries)
            matching._enrich_runtime(entries)
        self.assertEqual(detail.calls, [])
        self.assertEqual([e["rank_hours"] for e in entries], [10.0, 10.0, 10.0])

    def test_a_failed_or_empty_lookup_leaves_the_runtime_unknown(self):
        products = self.eight()[:2]

        def broken(asin):
            raise OSError("catalogue down")

        entries = [matching._score_product(p, TITLE, AUTHOR, 10.0) for p in products]
        with mock.patch.object(catalog, "book", broken):
            matching._rank_productions(entries)
            matching._enrich_runtime(entries)
        self.assertEqual([e["rank_hours"] for e in entries], [0.0, 0.0])
        with mock.patch.object(catalog, "book", lambda asin: {}):
            matching._enrich_runtime(entries)
        self.assertEqual([e["rank_hours"] for e in entries], [0.0, 0.0])

    def test_the_product_and_the_score_are_never_rewritten(self):
        products = self.eight()[:2]
        detail = Detail({p.asin: 600 for p in products}, products)
        match = run(f"{AUTHOR}/{AUTHOR} - {TITLE}", products, 10.0, detail)
        self.assertEqual(match.product.hours, 0.0)
        self.assertIsNone(match.runtime_delta_pct)


class TestUnknownFilesCostNothing(Base):
    """Item 2: no runtime for the files, no detail lookups - and the order of today."""

    def test_local_hours_zero_makes_no_enrichment_request(self):
        products = [product(f"B0RTZERO{i:02d}") for i in range(4)]
        detail = Detail({p.asin: 600 for p in products}, products)
        unknown = run(f"{AUTHOR}/{AUTHOR} - {TITLE}", products, 0.0, detail)
        self.assertEqual(detail.calls, [])
        # the control: the same pool with known files does look the runtimes up
        catalog.cache_clear()
        run(f"{AUTHOR}/{AUTHOR} - {TITLE}", products, 10.0, detail)
        self.assertEqual(len(detail.calls), 4)
        self.assertEqual(unknown.product.asin, products[0].asin)


WWZ = "World War Z"
BROOKS = "Max Brooks"
WWZ_FOLDER = f"{BROOKS}/{BROOKS} - {WWZ}"
#: the live catalogue's five answers for World War Z / Max Brooks, in its order, and the runtimes
#: their product details list (the search lists none). The owner's files run 12.21 h
WWZ_POOL = [
    product("B00BIKAVHS", "World War Z: The Complete Edition", "An Oral History of the Zombie War",
            authors=(BROOKS,)),
    product("B002V8DH36", WWZ, "An Oral History of the Zombie War", authors=(BROOKS,)),
    product("B00CDXKHEQ", "World War Z: The Lost Files", "A Zombie Anthology", authors=(BROOKS,)),
    product("B00TKMM52U", WWZ, "Operation Zombie", authors=(BROOKS,), language="german"),
    product("B0BKV7QJN8", WWZ, authors=(BROOKS,), language="french"),
]
WWZ_MINUTES = {"B00BIKAVHS": 725, "B002V8DH36": 359, "B00CDXKHEQ": 373, "B00TKMM52U": 843,
               "B0BKV7QJN8": 855}


class TestRuntimeTier(Base):
    """Item 3: runtime agreement is a ranking tier, applied narrowly."""

    def test_sibling_recordings_with_one_title_go_to_the_runtime_that_agrees(self):
        # the World War Z shape where the title is no obstacle: the abridged recording listed first,
        # the full one (12.09 h) beside it under the same title
        pool = [
            product("B002V8DH36", WWZ, "An Oral History of the Zombie War", authors=(BROOKS,)),
            product("B00BIKAVHS", WWZ, "The Complete Edition", authors=(BROOKS,)),
        ]
        detail = Detail({"B002V8DH36": 359, "B00BIKAVHS": 725}, pool)
        match = run(WWZ_FOLDER, pool, 12.21, detail)
        self.assertEqual(match.product.asin, "B00BIKAVHS")
        self.assertEqual([a["asin"] for a in match.alternates], ["B002V8DH36"])

    def test_world_war_z_live_titles_never_turn_into_no_match_or_a_translation(self):
        detail = Detail(WWZ_MINUTES, WWZ_POOL)
        match = run(WWZ_FOLDER, WWZ_POOL, 12.21, detail)
        self.assertFalse(match.rejected)
        self.assertEqual(match.product.language, "english")

    def test_unknown_runtimes_leave_the_pick_and_score_of_today(self):
        # base (0.26.7-dev18) on this pool: B002V8DH36, score 1.0, margin 0.113, LOW, and this order
        detail = Detail({}, WWZ_POOL)
        match = run(WWZ_FOLDER, WWZ_POOL, 12.21, detail)
        self.assertEqual(len(detail.calls), 5)  # the five detail lookups; nothing else asks
        self.assertEqual((match.product.asin, match.score, match.margin, match.confidence),
                         ("B002V8DH36", 1.0, 0.113, "LOW"))
        self.assertEqual([a["asin"] for a in match.alternates],
                         ["B00BIKAVHS", "B00TKMM52U", "B0BKV7QJN8", "B00CDXKHEQ"])

    def entry(self, asin, title, score, title_sim, author_sim, hours, language_penalized=False):
        return {"product": product(asin, title), "score": score, "rank_score": score,
                "title_sim": title_sim, "author_sim": author_sim, "rank_hours": hours,
                "language_penalized": language_penalized, "whole_sim": title_sim,
                "runtime_delta_pct": None}

    def ranked(self, entries, local_hours=12.0):
        matching._rank_runtime(entries, TITLE, local_hours, 0.15)
        return [e["product"].asin for e in sorted(entries, key=matching._rank_key, reverse=True)]

    def test_a_title_under_the_floor_is_never_promoted_however_well_its_runtime_fits(self):
        conflict = self.entry("B0RTCONF01", TITLE, 0.95, 1.0, 1.0, 6.0)
        other = self.entry("B0RTOTHR01", "Ashes of a Different Kingdom", 0.90, 0.55, 1.0, 12.0)
        self.assertEqual(self.ranked([conflict, other]), ["B0RTCONF01", "B0RTOTHR01"])
        self.assertIsNone(other["runtime_over"])
        # the control: the same runtime on a genuine title match is promoted
        sibling = self.entry("B0RTSIBL01", TITLE, 0.80, 0.9, 1.0, 12.0)
        self.assertEqual(self.ranked([conflict, other, sibling]), ["B0RTSIBL01", "B0RTCONF01", "B0RTOTHR01"])

    def test_a_worse_author_is_never_promoted(self):
        conflict = self.entry("B0RTCONF02", TITLE, 0.95, 1.0, 1.0, 6.0)
        weaker = self.entry("B0RTWEAK02", TITLE, 0.70, 1.0, 0.4, 12.0)
        self.assertEqual(self.ranked([conflict, weaker]), ["B0RTCONF02", "B0RTWEAK02"])
        # both unknown counts as equal
        conflict["author_sim"] = weaker["author_sim"] = 0.0
        self.assertEqual(self.ranked([conflict, weaker]), ["B0RTWEAK02", "B0RTCONF02"])

    def test_a_translation_is_never_promoted_over_an_unpenalised_listing(self):
        conflict = self.entry("B0RTCONF03", TITLE, 1.0, 1.0, 1.0, 6.0)
        foreign = self.entry("B0RTFORN03", TITLE, 0.85, 1.0, 1.0, 12.0, language_penalized=True)
        self.assertEqual(self.ranked([conflict, foreign]), ["B0RTCONF03", "B0RTFORN03"])

    def test_a_promotion_never_passes_an_agreeing_candidate_that_ranked_above_the_conflict(self):
        # Moneyball in the frozen catalogue: the right edition and an abridged one tie at 1.0
        right = self.entry("B0RTRGHT04", TITLE, 1.0, 1.0, 1.0, 12.1)
        abridged = self.entry("B0RTABRG04", TITLE, 1.0, 1.0, 1.0, 5.7)
        lower = self.entry("B0RTLOWR04", TITLE, 0.9, 1.0, 1.0, 11.5)
        self.assertEqual(self.ranked([right, abridged, lower]), ["B0RTRGHT04", "B0RTLOWR04", "B0RTABRG04"])

    def test_no_conflict_anywhere_is_exactly_the_order_of_today(self):
        scores = (0.7, 0.9, 0.8)
        entries = [self.entry(f"B0RTSAME{i}", TITLE, s, 1.0, 1.0, 12.0) for i, s in enumerate(scores)]
        before = [e["product"].asin for e in sorted(entries, key=matching._base_rank_key, reverse=True)]
        self.assertEqual(self.ranked(entries), before)
        self.assertTrue(all(e["runtime_over"] is None for e in entries))


SENTINEL = "The Sentinel A Jack Reacher Novel"


class TestSameWorkGuard(Base):
    """RUNTIME-RANK-2: a runtime that fits never lifts a different book over a closer title."""

    entry = TestRuntimeTier.entry

    def ranked(self, entries, folder_title, local_hours):
        matching._rank_runtime(entries, folder_title, local_hours, 0.15)
        return [e["product"].asin for e in sorted(entries, key=matching._rank_key, reverse=True)]

    def test_title_head_is_the_edition_stripped_part_before_the_colon(self):
        self.assertEqual(matching._title_head("World War Z: The Complete Edition"), "world war z")
        self.assertEqual(matching._title_head("World War Z"), "world war z")
        self.assertEqual(matching._title_head("The Secret"), "the secret")
        self.assertEqual(matching._title_head("Mr. Mercedes!"), "mr mercedes")

    def test_a_same_author_different_work_inside_tolerance_is_never_lifted_over_a_closer_title(self):
        # The Sentinel / The Secret at 30 %: same author, 9.23 h fits, title 0.875 under 1.000
        sentinel = self.entry("0593339991", "The Sentinel", 0.882, 1.0, 0.71, 6.05)
        secret = self.entry("B0BRQRHHZN", "The Secret", 0.807, 0.875, 0.71, 9.23)
        self.assertFalse(matching._may_lift(secret, sentinel))
        self.assertEqual(self.ranked([sentinel, secret], SENTINEL, 10.66),
                         ["0593339991", "B0BRQRHHZN"])
        self.assertIsNone(secret["runtime_over"])

    def test_the_wwz_shape_passes_the_guard(self):
        # asserted on the guard, not the pick: the floor question (known-issues) decides the pick
        complete = self.entry("B00BIKAVHS", "World War Z: The Complete Edition", 0.85, 0.811, 1.0, 12.09)
        abridged = self.entry("B002V8DH36", "World War Z", 1.0, 1.0, 1.0, 5.98)
        self.assertTrue(matching._may_lift(complete, abridged))
        lost = self.entry("B00CDXKHEQ", "Lost Files", 0.7, 0.7, 1.0, 12.0)
        self.assertFalse(matching._may_lift(lost, abridged))

    def test_a_skipped_closer_title_is_never_carried_past(self):
        # a same-work conflict higher up may be taken only when it is at least as close a title as
        # every conflict skipped on the way: here the skipped one (1.00) is closer than the top (0.90)
        top = self.entry("B0RTTOPP05", "Ashes Rising", 1.0, 0.90, 1.0, 6.0)
        closer = self.entry("B0RTCLOS05", "Embers Rising", 0.97, 1.0, 1.0, 6.0)
        mover = self.entry("B0RTMOVR05", "Ashes Rising: Unabridged", 0.95, 0.85, 1.0, 12.0)
        self.assertEqual(self.ranked([top, closer, mover], "Ashes Rising", 12.0),
                         ["B0RTTOPP05", "B0RTCLOS05", "B0RTMOVR05"])
        self.assertIsNone(mover["runtime_over"])
        self.assertTrue(matching._may_lift(mover, top))  # the same work: only the skipped one holds it
        # the control: with nothing closer in between it takes the top one's place
        top2 = self.entry("B0RTTOPP06", "Ashes Rising", 1.0, 0.90, 1.0, 6.0)
        mover2 = self.entry("B0RTMOVR06", "Ashes Rising: Unabridged", 0.95, 0.85, 1.0, 12.0)
        self.assertEqual(self.ranked([top2, mover2], "Ashes Rising", 12.0), ["B0RTMOVR06", "B0RTTOPP06"])

    def test_the_sentinel_at_the_default_tolerance_still_reaches_its_own_edition(self):
        # the right edition (0.818) passes The Secret (0.875, conflict) only because the edition it
        # takes the place of - The Sentinel, 1.000 - is the closer title of the two
        sentinel = self.entry("0593339991", "The Sentinel", 0.882, 1.0, 0.71, 6.05)
        secret = self.entry("B0BRQRHHZN", "The Secret", 0.807, 0.875, 0.71, 9.23)
        right = self.entry("059333972X", "The Sentinel", 0.773, 0.818, 0.71, 10.65)
        self.assertEqual(self.ranked([sentinel, secret, right], SENTINEL, 10.66),
                         ["059333972X", "0593339991", "B0BRQRHHZN"])

    def test_private_moscow_is_never_promoted_to_private_rome(self):
        # the frozen catalogue's pool at 15 % (all one _conflicted tier): Rome 8.62 h fits 9.02 h but
        # is another book (0.655 under Monaco's 0.733); the label is Private Moscow, B0BK2QTNK9
        def conflicted(*args):
            e = self.entry(*args)
            e["veto"] = "series"
            return e
        pool = [conflicted("B0GX7MH2TQ", "Private Monaco", 0.733, 0.733, 0.73, 7.00),
                conflicted("B0FH5NRBDW", "Private Rome", 0.686, 0.655, 0.73, 8.62),
                conflicted("B0BK2QTNK9", "Private Moscow", 0.680, 0.645, 0.73, 9.03),
                conflicted("B0H7RGY4GG", "Private Dublin", 0.653, 0.600, 0.73, 12.00)]
        order = self.ranked(pool, "Private Moscow Private, Book 15", 9.02)
        self.assertIn(order[0], ("B0BK2QTNK9", "B0GX7MH2TQ"))  # the label, or where it stood
        self.assertNotEqual(order[0], "B0FH5NRBDW")
        self.assertIsNone(pool[1]["runtime_over"])


class TestPublishGateDoesNotMove(Base):
    """Item 4: the order changes, the grade rules do not."""

    def test_a_runtime_conflict_that_still_wins_is_graded_as_today(self):
        # the abridged recording conflicts (5.98 h vs 12.21 h) and nothing may pass it: the only
        # other listing is a translation. Base (0.26.7-dev18) answers exactly this
        pool = [
            product("B002V8DH36", WWZ, "An Oral History of the Zombie War", authors=(BROOKS,)),
            product("B0BKV7QJN8", WWZ, authors=(BROOKS,), language="french"),
        ]
        detail = Detail({"B002V8DH36": 359, "B0BKV7QJN8": 855}, pool)
        match = run(WWZ_FOLDER, pool, 12.21, detail)
        self.assertEqual((match.product.asin, match.score, match.margin, match.confidence),
                         ("B002V8DH36", 1.0, 1.0, "LOW"))
        self.assertEqual(match.runtime_note,
                         "runtime could not be compared (your files 12.21h, catalog unknown) - "
                         "graded LOW, not converted automatically")
        self.assertIsNone(match.runtime_delta_pct)

    def test_a_detail_runtime_that_agrees_never_clears_the_runtime_gate(self):
        # the search listed no runtime for the pick; the detail lookup's agreeing 12.09 h orders the
        # candidates but the gate still reads the search's answer, as it always has
        pool = [
            product("B002V8DH36", WWZ, "An Oral History of the Zombie War", authors=(BROOKS,)),
            product("B00BIKAVHS", WWZ, "The Complete Edition", authors=(BROOKS,)),
        ]
        detail = Detail({"B002V8DH36": 359, "B00BIKAVHS": 725}, pool)
        match = run(WWZ_FOLDER, pool, 12.21, detail)
        self.assertEqual(match.product.hours, 0.0)
        self.assertTrue(match.runtime_note.startswith("runtime could not be compared"))
        self.assertEqual(match.confidence, "LOW")


class TestExplainThePick(Base):
    """Item 5: the panel names the runtime agreement that decided the order."""

    # no edition words: "Abridged" would demote the short one on its own (edition_conflict)
    POOL = [product("B0RTABRG05", TITLE), product("B0RTFULL05", TITLE)]
    #: Audnex-shaped detail records: the abridged 5:00, the full 10:05 (the files run 10:00)
    AUDNEX = {
        "B0RTABRG05": {"asin": "B0RTABRG05", "title": TITLE, "authors": [{"name": AUTHOR}],
                       "runtimeLengthMin": 300},
        "B0RTFULL05": {"asin": "B0RTFULL05", "title": TITLE, "authors": [{"name": AUTHOR}],
                       "runtimeLengthMin": 605},
    }
    LINE = f"ranked first on length: 10:05 matches your 10:00 files ('{TITLE}' runs 5:00)"

    def test_the_match_names_both_runtimes(self):
        detail = Detail({"B0RTABRG05": 300, "B0RTFULL05": 605}, self.POOL)
        match = run(f"{AUTHOR}/{AUTHOR} - {TITLE}", self.POOL, 10.0, detail)
        self.assertEqual(match.product.asin, "B0RTFULL05")
        self.assertEqual(match.runtime_rank_note, self.LINE)

    def test_the_line_reaches_the_note_and_the_evidence_panel_once(self):
        from audiobind import web
        from tests.test_match_gates import pipeline_run

        from pathlib import Path

        from audiobind.config import CONFIG

        # pipeline_run's units live under /library; an earlier test in the full run can leave the
        # library root elsewhere, and the pipeline then refuses the source as outside it
        with mock.patch.object(CONFIG, "library_root", Path("/library")):
            note, detail, status, _converted = pipeline_run(f"{AUTHOR}/{AUTHOR} - {TITLE}", self.POOL,
                                                            audnex=self.AUDNEX)
        self.assertEqual(detail["match"]["asin"], "B0RTFULL05", (status, note))
        self.assertEqual(note.count(self.LINE), 1, note)
        row = mock.Mock(asin="B0RTFULL05", path=f"/library/{TITLE}", output="", title=TITLE, note=note)
        html = web.evidence_html(row, detail, [])
        self.assertIn(web._html(self.LINE), html)

    def test_no_line_when_runtime_decided_nothing(self):
        detail = Detail({"B0RTABRG05": 605, "B0RTFULL05": 605}, self.POOL)
        match = run(f"{AUTHOR}/{AUTHOR} - {TITLE}", self.POOL, 10.0, detail)
        self.assertEqual(match.runtime_rank_note, "")


class TestTitleFloorEdition(Base):
    def live_pool(self):
        minutes = {**WWZ_MINUTES, "B00BIKAVHS": 729}
        return [replace(p, hours=round(minutes[p.asin] / 60, 2)) for p in WWZ_POOL]

    def test_world_war_z_live_titles_choose_the_complete_edition(self):
        match = run(WWZ_FOLDER, self.live_pool(), 12.21, Detail({}, WWZ_POOL))
        self.assertEqual(match.asin, "B00BIKAVHS")

    def test_lost_files_cannot_beat_the_complete_edition(self):
        complete, _, lost, *_ = self.live_pool()
        self.assertEqual(matching.floor_sim(WWZ, lost), 1.0)
        pool = [lost, complete]
        match = run(WWZ_FOLDER, pool, 12.21, Detail({}, pool))
        self.assertEqual(match.asin, complete.asin)
        self.assertEqual([a["asin"] for a in match.alternates], [lost.asin])

    def test_star_wars_head_with_wrong_author_and_runtime_stays_low(self):
        heir = product("B00TESTHEIR", "Star Wars: Heir to the Empire", authors=("Timothy Zahn",), hours=13.2)
        match = run("James Luceno/Star Wars", [heir], 8.0, Detail({}, [heir]))
        self.assertEqual(matching.floor_sim("Star Wars", heir), 1.0)
        self.assertEqual(match.asin, heir.asin)
        self.assertTrue(match.author_known)
        self.assertLess(match.author_sim, 0.60)
        self.assertTrue(match.runtime_note)
        self.assertEqual(match.confidence, "LOW")

    def test_head_without_author_can_only_suggest_an_edition(self):
        complete = self.live_pool()[0]
        match = run(WWZ, [complete], 12.21, Detail({}, [complete]))
        self.assertEqual(match.asin, complete.asin)
        self.assertFalse(match.author_known)
        self.assertFalse(match.runtime_note)
        self.assertEqual(match.confidence, "LOW")

    def test_martian_bare_title_and_close_runtimes_keep_the_closer_recording(self):
        short = product("B00B5HZGUG", "The Martian", authors=("Andy Weir",), hours=10 + 53 / 60)
        long = product("B082BHJMFF", "The Martian", authors=("Andy Weir",), hours=10 + 59 / 60)
        for pool in ([short, long], [long, short]):
            with self.subTest(first=pool[0].asin):
                match = run("Andy Weir/The Martian", pool, short.hours, Detail({}, pool))
                self.assertEqual((match.asin, match.confidence), (short.asin, "HIGH"))
                self.assertEqual([a["asin"] for a in match.alternates], [long.asin])

    def test_spaced_dash_head_counts_only_for_a_strong_whole_title_match(self):
        edition = product("B00TESTDASH", "Dune - The Complete Edition")
        self.assertEqual(matching.floor_sim("Dune", edition), 1.0)
        self.assertLess(matching.floor_sim("Dune Messiah", edition), matching.TITLE_FLOOR)


if __name__ == "__main__":
    unittest.main()

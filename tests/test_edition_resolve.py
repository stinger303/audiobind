"""AB-EDITION-RESOLVE: a downloaded edition the files contradict resolves itself or offers the choice.

The app pins the ASIN it downloaded. When the files are another edition of the same work, the pin's
known runtime disagrees and the row is held (dev29: a known mismatch always vetoes). The hold used to
be a dead end - a pin never searched, so there was nothing to choose from. Now a disagreeing pin
searches once: the other editions of its work ride on the match as alternates, and a download pin is
moved to one of them only when the title head, the author and a unique runtime fit all agree.

Worked example, read live 2026-12-03: files 13.95 h; pinned B002V8DH36 is the 5.98 h abridgement;
B00BIKAVHS "World War Z: The Complete Edition" is 12.15 h - 14.8%, inside max_runtime_delta 0.15.
"""

import json
import unittest
from unittest import mock

from audiobind import catalog, matching

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.catalog import Product
from audiobind.state import SOURCE_INGEST
from audiobind.units import BookUnit, Part

try:
    from test_provenance import FakeClient, ProvenanceCase, place
except ImportError:
    from tests.test_provenance import FakeClient, ProvenanceCase, place

H1 = "a" * 40
FOLDER = "Max Brooks - World War Z - An Oral History of the Zombie War"
KEY = "ingest:" + FOLDER
PIN = "B002V8DH36"
COMPLETE = "B00BIKAVHS"
OTHER = "B0WWZOTHER"
GUIDE = "B0ZOMBIEGD"
AUTHOR = "Max Brooks"
FILE_HOURS = 13.95
TITLES = {
    PIN: ("World War Z: An Oral History of the Zombie War", 5.98),
    COMPLETE: ("World War Z: The Complete Edition", 12.15),
    OTHER: ("World War Z: An Oral History of the Zombie War (Unabridged)", 13.4),
    GUIDE: ("The Zombie Survival Guide: Complete Protection from the Living Dead", 13.5),
}


def record(asin, authors=(AUTHOR,)):
    """The Audnex record for one of the editions above (camelCase, as Audnex answers)."""
    if asin not in TITLES:
        return {}
    title, hours = TITLES[asin]
    return {"asin": asin, "title": title, "authors": [{"name": a} for a in authors],
            "runtimeLengthMin": round(hours * 60), "language": "english"}


def product(asin, authors=(AUTHOR,), hours=None):
    title, listed = TITLES[asin]
    return Product(asin=asin, title=title, authors=list(authors), language="english",
                   hours=listed if hours is None else hours)


def unit(author=AUTHOR, title="World War Z - An Oral History of the Zombie War"):
    return BookUnit(path="/ingest/x", name=FOLDER, parent="/ingest", parts=[Part(name="x", files=["a.mp3"])],
                    author_guess=author, title_guess=title, rel_path=FOLDER, source=SOURCE_INGEST)


class MatchingCase(unittest.TestCase):
    """match_unit on a download pin, the catalogue faked at catalog.search / book / book_strict."""

    def run_match(self, products, *, the_unit=None, hours=FILE_HOURS, books=record, resolve=True):
        self.searches = []

        def search(**query):
            self.searches.append(query)
            return list(products)

        with (
            mock.patch.object(catalog, "search", side_effect=search),
            mock.patch.object(catalog, "book", side_effect=books),
            mock.patch.object(catalog, "book_strict", side_effect=books),
            mock.patch.object(catalog, "cached_book", return_value=None),
        ):
            return matching.match_unit(the_unit or unit(), PIN, local_hours=hours, strict_pin=True,
                                       resolve_edition=resolve)

    def alt_asins(self, match):
        return [a["asin"] for a in match.alternates]


class TestPositive(MatchingCase):
    def test_world_war_z_resolves_to_the_complete_edition(self):
        match = self.run_match([product(PIN), product(COMPLETE)])
        self.assertEqual(match.asin, COMPLETE)
        self.assertTrue(match.asin_override)
        self.assertEqual(match.confidence, "HIGH")
        self.assertEqual(match.edition_resolved["from_asin"], PIN)
        resolved = match.edition_resolved
        self.assertEqual((resolved["from_hours"], resolved["hours"]), (5.98, 12.15))
        self.assertEqual(match.edition_resolved["title"], "World War Z: The Complete Edition")
        # the edition it replaced is offered back first, with its length
        self.assertEqual(match.alternates[0]["asin"], PIN)
        self.assertEqual(match.alternates[0]["hours"], 5.98)

    def test_an_operator_pin_is_never_moved_but_lists_the_editions(self):
        match = self.run_match([product(PIN), product(COMPLETE)], resolve=False)
        self.assertEqual(match.asin, PIN)
        self.assertEqual(match.edition_resolved, {})
        self.assertEqual(self.alt_asins(match), [COMPLETE])
        self.assertEqual(match.alternates[0]["hours"], 12.15)


class TestAmbiguous(MatchingCase):
    def test_two_same_work_editions_inside_tolerance_hold_with_both_listed(self):
        match = self.run_match([product(PIN), product(COMPLETE), product(OTHER)])
        self.assertEqual(match.asin, PIN)
        self.assertEqual(match.edition_resolved, {})
        self.assertEqual(set(self.alt_asins(match)), {COMPLETE, OTHER})

    def test_a_same_work_edition_with_no_runtime_anywhere_leaves_the_fit_unproven(self):
        # "the only one" must be proven: an edition whose length nobody lists might fit as well
        books = lambda a: {} if a == OTHER else record(a)  # noqa: E731
        match = self.run_match([product(PIN), product(COMPLETE), product(OTHER, hours=0)], books=books)
        self.assertEqual(match.asin, PIN)
        self.assertEqual(set(self.alt_asins(match)), {COMPLETE, OTHER})


class TestWrongWork(MatchingCase):
    def test_a_fitting_runtime_under_another_title_head_is_never_chosen(self):
        match = self.run_match([product(PIN), product(GUIDE)])
        self.assertEqual(match.asin, PIN)
        self.assertEqual(match.edition_resolved, {})
        self.assertNotIn(GUIDE, self.alt_asins(match))

    def test_another_authors_book_of_the_same_name_is_never_chosen(self):
        match = self.run_match([product(PIN), product(COMPLETE, authors=("Someone Else",))])
        self.assertEqual(match.asin, PIN)
        self.assertEqual(match.alternates, [])


COREY = "James S. A. Corey"
EXPANSE = {
    PIN: {"asin": PIN, "title": "The Expanse: Leviathan Wakes", "authors": [{"name": COREY}],
          "runtimeLengthMin": 15 * 60, "language": "english"},
    "B0CALIBANS": {"asin": "B0CALIBANS", "title": "The Expanse: Caliban's War", "authors": [{"name": COREY}],
                   "runtimeLengthMin": 21 * 60, "language": "english"},
}


def expanse(asin, **fields):
    raw = EXPANSE[asin]
    return Product(asin=asin, title=raw["title"], authors=[COREY], language="english",
                   hours=raw["runtimeLengthMin"] / 60, **fields)


class TestAnotherWorkUnderTheSameHead(MatchingCase):
    """2026-12-30-matching-1: a shared title head is not the same work. "The Expanse: Leviathan Wakes"
    and "The Expanse: Caliban's War" share the head "the expanse" and the author; when only the second
    fits the files, the pin must stay - never move to it at HIGH as "another edition"."""

    def run_expanse(self, products, books=EXPANSE.get, **kwargs):
        return self.run_match(products, the_unit=unit(COREY, "The Expanse - Leviathan Wakes"), hours=21.5,
                              books=lambda a: books(a) or {}, **kwargs)

    def assert_kept(self, match):
        self.assertEqual(match.asin, PIN)
        self.assertEqual(match.edition_resolved, {})

    def test_the_next_book_by_title_alone_is_never_adopted(self):
        match = self.run_expanse([expanse(PIN), expanse("B0CALIBANS")])
        self.assert_kept(match)
        # still offered: the owner can choose it
        self.assertEqual(self.alt_asins(match), ["B0CALIBANS"])

    def test_the_series_name_as_head_is_never_the_work(self):
        # the head is the series the catalogue lists: the tails name the works, and they differ
        products = [expanse(PIN, series="The Expanse", sequence="1"),
                    expanse("B0CALIBANS", series="The Expanse", sequence="2")]
        self.assert_kept(self.run_expanse(products))

    def test_another_series_position_is_another_work(self):
        books = dict(EXPANSE)
        books[PIN] = {**EXPANSE[PIN], "title": "Leviathan Wakes",
                      "seriesPrimary": {"name": "The Expanse", "position": "1"}}
        books["B0LEVIA2ND"] = {**EXPANSE["B0CALIBANS"], "asin": "B0LEVIA2ND", "title": "Leviathan Wakes",
                               "seriesPrimary": {"name": "The Expanse", "position": "2"}}
        candidate = Product(asin="B0LEVIA2ND", title="Leviathan Wakes", authors=[COREY], language="english",
                            hours=21.0, series="The Expanse", sequence="2")
        match = self.run_match([candidate], the_unit=unit(COREY, "Leviathan Wakes"), hours=21.5,
                               books=lambda a: books.get(a) or {})
        self.assert_kept(match)


class TestResolvedRecordRechecked(MatchingCase):
    """2026-12-30-matching-1: the search listing chose the edition; the record behind it must say the
    same work, author, language and edition before the pin moves."""

    def run_record(self, **changed):
        def books(asin):
            raw = record(asin)
            return {**raw, **changed} if asin == COMPLETE else raw
        return self.run_match([product(PIN), product(COMPLETE)], books=books)

    def assert_kept(self, match):
        self.assertEqual(match.asin, PIN)
        self.assertEqual(match.edition_resolved, {})
        self.assertEqual(self.alt_asins(match), [COMPLETE])

    def test_a_record_naming_another_work_keeps_the_pin(self):
        self.assert_kept(self.run_record(title="World War Z: The Next Chapter"))

    def test_a_record_naming_another_author_keeps_the_pin(self):
        self.assert_kept(self.run_record(authors=[{"name": "Someone Else"}]))

    def test_a_record_in_another_language_keeps_the_pin(self):
        self.assert_kept(self.run_record(language="german"))

    def test_a_record_at_another_series_position_keeps_the_pin(self):
        def books(asin):
            raw = record(asin)
            position = "2" if asin == COMPLETE else "1"
            return {**raw, "seriesPrimary": {"name": "Zombie Chronicles", "position": position}}
        self.assert_kept(self.run_match([product(PIN), product(COMPLETE)], books=books))

    def test_a_record_for_a_summary_keeps_the_pin(self):
        self.assert_kept(self.run_record(title="World War Z: The Complete Edition (Summary)"))

    def test_a_record_for_another_asin_keeps_the_pin(self):
        self.assert_kept(self.run_record(asin="B0REDIRECT"))


class TestUnknownAuthor(MatchingCase):
    def test_a_folder_that_names_no_author_holds_with_the_candidates_listed(self):
        match = self.run_match([product(PIN), product(COMPLETE)], the_unit=unit(author=""))
        self.assertEqual(match.asin, PIN)
        self.assertEqual(match.edition_resolved, {})
        self.assertEqual(self.alt_asins(match), [COMPLETE])

    def test_a_candidate_that_lists_no_author_holds_with_it_listed(self):
        match = self.run_match([product(PIN), product(COMPLETE, authors=())])
        self.assertEqual(match.asin, PIN)
        self.assertEqual(match.edition_resolved, {})
        self.assertEqual(self.alt_asins(match), [COMPLETE])


class TestNoCandidate(MatchingCase):
    def test_nothing_inside_tolerance_holds_unchanged(self):
        # the live Private Dublin shape: a 7.43 h file, a catalogue that only knows a 12.00 h edition
        dublin = Product(asin="B0DUBLIN12", title="Private Dublin", authors=["James Patterson"], hours=12.0,
                         language="english")
        pinned = {"asin": PIN, "title": "Private Dublin", "authors": [{"name": "James Patterson"}],
                  "runtimeLengthMin": 720, "language": "english"}
        match = self.run_match([dublin], the_unit=unit("James Patterson", "Private 20 - Private Dublin"),
                               hours=7.43, books=lambda a: pinned if a == PIN else {})
        self.assertEqual(match.asin, PIN)
        self.assertTrue(match.edition_searched)
        self.assertEqual(match.edition_resolved, {})
        self.assertEqual(self.alt_asins(match), ["B0DUBLIN12"])
        self.assertEqual(match.alternates[0]["hours"], 12.0)


class TestAgreeingPin(MatchingCase):
    def test_a_pin_that_agrees_never_searches(self):
        match = self.run_match([product(COMPLETE)], hours=6.0)
        baseline = self.run_match([], hours=6.0)
        self.assertEqual(self.searches, [])
        self.assertFalse(match.edition_searched)
        self.assertEqual(match, baseline)
        self.assertEqual(match.alternates, [])
        self.assertEqual(match.asin, PIN)

    def test_an_unknown_file_length_never_searches(self):
        match = self.run_match([product(COMPLETE)], hours=0.0)
        self.assertEqual(self.searches, [])
        self.assertFalse(match.edition_searched)


class EditionScanCase(ProvenanceCase):
    """The whole scan: claim, audit, the pin write and the recorded row."""

    def want_wwz(self):
        self.state.wishlist_add({"asin": PIN, "title": TITLES[PIN][0], "authors": [AUTHOR], "hours": 5.98})
        self.state.wishlist_set_status(PIN, "downloading", torrent_hash=H1, expect="wanted")
        self.state.wishlist_set_status(PIN, "downloaded", expect="downloading")

    def scan_wwz(self, products, hours=FILE_HOURS):
        self.add_torrent(FOLDER)
        self.want_wwz()
        with mock.patch.object(catalog, "cached_book", return_value=None):
            return self.scan_with(FakeClient({H1: place(FOLDER)}), files_hours=hours / 2, book=record,
                                  products=products)


class TestScanResolves(EditionScanCase):
    def test_world_war_z_converts_at_high_on_the_complete_edition(self):
        summary = self.scan_wwz([product(PIN), product(COMPLETE)])
        row = self.row(KEY)
        self.assertEqual(summary["converted"], 1)
        self.assertEqual((row.status, row.confidence, row.asin), ("converted", "HIGH", COMPLETE))
        self.assertEqual(self.state.get_asin_override(KEY), COMPLETE)
        self.assertEqual(self.state.get_pin_source(KEY), "download")
        self.assertEqual(len(self.encode_calls), 1)
        for figure in ("13.95h", "5.98h", "12.15h", "World War Z: The Complete Edition", PIN, COMPLETE):
            self.assertIn(figure, row.note)
        detail = json.loads(row.detail)["match"]
        self.assertEqual(detail["edition_resolved"]["from_asin"], PIN)
        self.assertEqual(detail["edition_resolved"]["hours"], 12.15)
        self.assertEqual(json.loads(row.alternates)[0]["asin"], PIN)

    def test_two_fitting_editions_hold_exactly_as_today_with_both_listed(self):
        self.scan_wwz([product(PIN), product(COMPLETE), product(OTHER)])
        row = self.row(KEY)
        self.assertEqual(row.status, "held")
        self.assertEqual(row.note, f'Downloaded as "{TITLES[PIN][0]}" ({PIN}) - this file is 13.9h and that '
                                   "edition is 6.0h. Is this the right file?")
        self.assertEqual(self.state.get_asin_override(KEY), PIN)
        self.assertEqual({a["asin"] for a in json.loads(row.alternates)}, {COMPLETE, OTHER})
        self.assertNotIn("edition_resolved", json.loads(row.detail)["match"])
        self.assertEqual(self.encode_calls, [])

    def test_an_agreeing_download_pin_records_byte_identical_detail_and_never_searches(self):
        self.scan_wwz([product(COMPLETE)], hours=6.0)
        row = self.row(KEY)
        self.assertEqual((row.status, row.asin), ("converted", PIN))
        self.assertEqual(self.search_calls, [])
        self.assertEqual(json.loads(row.alternates), [])
        self.assertNotIn("edition_resolved", json.loads(row.detail)["match"])


class TestEditionRowsShowTheNumber(unittest.TestCase):
    """Show the number: each edition's runtime, and which ones fit the files."""

    ALTERNATES = [
        {"asin": COMPLETE, "title": TITLES[COMPLETE][0], "authors": [AUTHOR], "score": 0.8, "hours": 12.15,
         "title_sim": 0.7, "author_sim": 1.0, "language": "english", "runtime_delta_pct": 15},
        {"asin": GUIDE, "title": TITLES[GUIDE][0], "authors": [AUTHOR], "score": 0.5, "hours": 4.0,
         "title_sim": 0.3, "author_sim": 1.0, "language": "english", "runtime_delta_pct": 249},
    ]

    def held_pin_panel(self):
        from audiobind import web
        from audiobind.state import UnitState

        unit = UnitState(path=KEY, status="held", confidence="HIGH", asin=PIN, title=TITLES[PIN][0])
        match = {"asin": PIN, "title": TITLES[PIN][0], "pinned": True, "pin_source": "download", "score": 1.0,
                 "title_sim": 1.0, "author_sim": 1.0, "hours": 5.98, "runtime_delta_pct": 133}
        return web.evidence_html(unit, {"match": match, "source": {"hours": FILE_HOURS}}, self.ALTERNATES)

    def test_a_held_pin_lists_each_edition_with_its_runtime_and_marks_the_fit(self):
        panel = self.held_pin_panel()
        self.assertIn("Other editions of this book", panel)
        self.assertIn("12.2 hrs &middot; your files are 15% longer &mdash; fits, inside the 15% tolerance",
                      panel)
        self.assertIn("4.0 hrs &middot; your files are 249% longer</span>", panel)
        self.assertEqual(panel.count("ab-edfit"), 1)
        self.assertEqual(panel.count("Use this edition</button>"), 2)
        self.assertNotIn("why they lost", panel)

    def test_the_old_editions_list_carries_the_runtime_too(self):
        import pathlib
        import tempfile

        from audiobind.state import State, UnitState

        detail = {"action": "hold", "hours": FILE_HOURS, "match": {"asin": PIN, "title": TITLES[PIN][0]},
                  "source": {"hours": FILE_HOURS}, "output": None}
        keys = ("asin", "title", "authors", "score", "hours")
        old_shape = [{k: a[k] for k in keys} for a in self.ALTERNATES]
        with tempfile.TemporaryDirectory() as root:
            state = State(pathlib.Path(root))
            try:
                state.save(UnitState(path=KEY, status="held", confidence="HIGH", asin=PIN,
                                     detail=json.dumps(detail), alternates=json.dumps(old_shape)))
                page = render_with_details(state)
            finally:
                state.close()
        self.assertIn("Other editions seen", page)
        self.assertIn("fits, inside the 15% tolerance", page)
        self.assertIn("4.0 hrs &middot; your files are 249% longer", page)

    def test_the_resolved_pin_says_audiobind_chose_it_to_fit(self):
        from audiobind import web
        from audiobind.state import UnitState

        unit = UnitState(path=KEY, status="converted", confidence="HIGH", asin=COMPLETE)
        match = {"asin": COMPLETE, "title": TITLES[COMPLETE][0], "pinned": True, "pin_source": "download",
                 "score": 1.0, "title_sim": 1.0, "author_sim": 1.0, "hours": 12.15,
                 "edition_resolved": {"from_asin": PIN, "from_hours": 5.98, "hours": 12.15}}
        panel = web.evidence_html(unit, {"match": match, "source": {"hours": FILE_HOURS}}, [])
        self.assertIn("chosen by Audiobind to fit your files", panel)
        self.assertNotIn("fetched for your wishlist", panel)


if __name__ == "__main__":
    unittest.main()

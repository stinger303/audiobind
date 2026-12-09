"""AB-EDITION-GUARD: a download is never adopted as the abridged edition unless the pin itself is abridged.

Live case, measured 2026-12-08: ingest:David Baldacci - Divine Justice, one file of 5.98 h. The app had
pinned the unabridged B002V8KKTK (11.55 h); the rip was the abridged reading, so the only edition that
fit was B002V0Q7SG (5.97 h, Audible format_type "abridged"), and AB-EDITION-RESOLVE moved the pin onto
it. The book was published as the abridgement. Now the pin stays, the editions are listed, the row is
held by the runtime gate and the note says to delete the file and fetch the full reading.
"""

import json
import unittest
from unittest import mock

from audiobind import catalog, matching, provenance
from audiobind.catalog import Product
from audiobind.state import SOURCE_INGEST
from audiobind.units import BookUnit, Part

try:
    from test_provenance import FakeClient, ProvenanceCase, place
except ImportError:
    from tests.test_provenance import FakeClient, ProvenanceCase, place

H1 = "b" * 40
FOLDER = "David Baldacci - Divine Justice"
KEY = "ingest:" + FOLDER
FULL = "B002V8KKTK"
SHORT = "B002V0Q7SG"
AUTHOR = "David Baldacci"
FILE_HOURS = 5.98

#: asin -> (title, hours, format_type as Audible labels it)
EDITIONS = {
    FULL: ("Divine Justice", 11.55, "unabridged"),
    SHORT: ("Divine Justice", 5.97, "abridged"),
}


def record(editions):
    """Audnex records for ``editions`` (camelCase; Audnex normally carries no format_type)."""
    def book(asin):
        if asin not in editions:
            return {}
        title, hours, _fmt = editions[asin]
        return {"asin": asin, "title": title, "authors": [{"name": AUTHOR}],
                "runtimeLengthMin": round(hours * 60), "language": "english"}
    return book


def product(editions, asin):
    title, hours, fmt = editions[asin]
    return Product(asin=asin, title=title, authors=[AUTHOR], language="english", hours=hours,
                   format_type=fmt)


def unit():
    return BookUnit(path="/ingest/x", name=FOLDER, parent="/ingest", parts=[Part(name="x", files=["a.mp3"])],
                    author_guess=AUTHOR, title_guess="Divine Justice", rel_path=FOLDER, source=SOURCE_INGEST)


class MatchingCase(unittest.TestCase):
    def run_match(self, pin, editions, hours=FILE_HOURS, books=None):
        with (
            mock.patch.object(catalog, "search", return_value=[product(editions, a) for a in editions]),
            mock.patch.object(catalog, "book", side_effect=books or record(editions)),
            mock.patch.object(catalog, "book_strict", side_effect=books or record(editions)),
            mock.patch.object(catalog, "cached_book", return_value=None),
        ):
            return matching.match_unit(unit(), pin, local_hours=hours, strict_pin=True, resolve_edition=True)


class TestTheGuard(MatchingCase):
    def test_divine_justice_keeps_the_unabridged_pin(self):
        match = self.run_match(FULL, EDITIONS)
        self.assertEqual(match.asin, FULL)
        self.assertEqual(match.edition_resolved, {})
        self.assertEqual(match.edition_abridged, {
            "from_asin": FULL, "from_title": "Divine Justice", "from_hours": 11.55,
            "asin": SHORT, "title": "Divine Justice", "hours": 5.97,
            "file_hours": FILE_HOURS, "author": AUTHOR,
        })
        # the abridged edition is still offered, and the pipeline's runtime gate holds the row
        self.assertEqual([a["asin"] for a in match.alternates], [SHORT])

    def test_an_unabridged_fit_still_resolves_exactly_as_before(self):
        # AB-EDITION-RESOLVE regression: the pin is the (unlabelled) short edition, the file is the
        # full reading, the one fitting edition is unabridged - the pin moves
        editions = {SHORT: ("Divine Justice", 5.97, ""), FULL: ("Divine Justice", 11.6, "unabridged")}
        match = self.run_match(SHORT, editions, hours=11.55)
        self.assertEqual(match.asin, FULL)
        self.assertEqual(match.edition_abridged, {})
        self.assertEqual(match.edition_resolved["from_asin"], SHORT)
        self.assertEqual(match.edition_resolved["hours"], 11.6)
        self.assertEqual(match.confidence, "HIGH")

    def test_an_abridged_pin_may_resolve_onto_an_abridged_edition(self):
        other = "B0ABRIDGE2"
        editions = {FULL: ("Divine Justice (Abridged)", 3.0, ""), other: ("Divine Justice", 5.97, "abridged")}
        match = self.run_match(FULL, editions)
        self.assertEqual(match.asin, other)
        self.assertEqual(match.edition_abridged, {})
        self.assertEqual(match.edition_resolved["from_asin"], FULL)

    def test_a_pin_labelled_abridged_on_its_record_counts_as_abridged(self):
        base = record(EDITIONS)

        def books(asin):
            got = base(asin)
            if asin == FULL:
                got["format_type"] = "Abridged"
            return got

        match = self.run_match(FULL, EDITIONS, books=books)
        self.assertEqual(match.asin, SHORT)
        self.assertEqual(match.edition_abridged, {})

    def test_an_unlabelled_edition_with_an_abridged_title_counts_as_abridged(self):
        editions = {FULL: EDITIONS[FULL], SHORT: ("Divine Justice (Abridged)", 5.97, "")}
        match = self.run_match(FULL, editions)
        self.assertEqual(match.asin, FULL)
        self.assertEqual(match.edition_abridged["asin"], SHORT)
        self.assertEqual(match.edition_resolved, {})

    def test_an_unlabelled_edition_with_no_marker_is_not_abridged(self):
        editions = {FULL: EDITIONS[FULL], SHORT: ("Divine Justice", 5.97, "")}
        match = self.run_match(FULL, editions)
        self.assertEqual(match.asin, SHORT)
        self.assertEqual(match.edition_abridged, {})
        self.assertEqual(match.edition_resolved["from_asin"], FULL)

    def test_unabridged_in_a_title_is_not_abridged(self):
        self.assertFalse(matching.is_abridged(Product(title="Divine Justice (Unabridged)")))
        self.assertFalse(matching.is_abridged(Product(title="Divine Justice", format_type="unabridged")))
        self.assertTrue(matching.is_abridged(Product(title="Divine Justice", subtitle="Abridged")))
        self.assertTrue(matching.is_abridged(Product(title="Divine Justice", format_type=" ABRIDGED ")))


class TestNoteAndProduct(unittest.TestCase):
    def test_the_note_names_both_lengths_both_asins_and_the_action(self):
        note = provenance.abridged_hold_note({
            "from_asin": FULL, "from_title": "Divine Justice", "from_hours": 11.55,
            "asin": SHORT, "title": "Divine Justice", "hours": 5.97, "file_hours": 5.98, "author": AUTHOR,
        })
        for figure in (FULL, SHORT, "11.55h", "5.97h", "5.98h", "abridged"):
            self.assertIn(figure, note)
        self.assertTrue(note.endswith("Delete the file and Retry to fetch the full reading."))

    def test_from_audible_reads_format_type_and_defaults_to_empty(self):
        labelled = Product.from_audible({"asin": SHORT, "format_type": "abridged"})
        self.assertEqual(labelled.format_type, "abridged")
        self.assertEqual(Product.from_audible({"asin": SHORT}).format_type, "")
        self.assertEqual(Product.from_audible({"asin": SHORT, "format_type": None}).format_type, "")

    def test_product_from_book_passes_a_record_format_type_through_and_never_guesses(self):
        self.assertEqual(matching._product_from_book({"asin": FULL, "format_type": "unabridged"}).format_type,
                         "unabridged")
        self.assertEqual(matching._product_from_book({"asin": FULL}).format_type, "")


class TestScanHolds(ProvenanceCase):
    """The whole scan: the download pin is kept, the row is held with the note and the stored detail."""

    def scan(self, editions):
        self.add_torrent(FOLDER)
        title, hours, _fmt = editions[FULL]
        self.state.wishlist_add({"asin": FULL, "title": title, "authors": [AUTHOR], "hours": hours})
        self.state.wishlist_set_status(FULL, "downloading", torrent_hash=H1, expect="wanted")
        self.state.wishlist_set_status(FULL, "downloaded", expect="downloading")
        with mock.patch.object(catalog, "cached_book", return_value=None):
            return self.scan_with(FakeClient({H1: place(FOLDER)}), files_hours=FILE_HOURS / 2,
                                  book=record(editions), products=[product(editions, a) for a in editions])

    def test_divine_justice_is_held_on_the_unabridged_pin_and_never_converted(self):
        self.scan(EDITIONS)
        row = self.row(KEY)
        self.assertEqual(row.status, "held")
        self.assertEqual(row.asin, FULL)
        self.assertEqual(self.state.get_asin_override(KEY), FULL)
        self.assertEqual(self.encode_calls, [])
        for figure in (FULL, SHORT, "11.55h", "5.97h", "5.98h", "Retry to fetch the full reading"):
            self.assertIn(figure, row.note)
        detail = json.loads(row.detail)["match"]
        self.assertEqual(detail["edition_abridged"]["asin"], SHORT)
        self.assertNotIn("edition_resolved", detail)
        self.assertEqual(row.note.count(SHORT), 2)  # once in the sentence, once in "not re-pinned to"

    def test_an_unlabelled_fit_resolves_and_stores_no_edition_abridged(self):
        self.scan({FULL: EDITIONS[FULL], SHORT: ("Divine Justice", 5.97, "")})
        row = self.row(KEY)
        self.assertEqual((row.status, row.asin), ("converted", SHORT))
        detail = json.loads(row.detail)["match"]
        self.assertNotIn("edition_abridged", detail)
        self.assertEqual(detail["edition_resolved"]["asin"], SHORT)


if __name__ == "__main__":
    unittest.main()

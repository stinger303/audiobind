"""AB-EDITION-GUARD: a download is never adopted as the abridged edition unless the pin itself is abridged.

Live case, measured 2026-12-08: ingest:David Baldacci - Divine Justice, one file of 5.98 h. The app had
pinned the unabridged B002V8KKTK (11.55 h); the rip was the abridged reading, so the only edition that
fit was B002V0Q7SG (5.97 h, Audible format_type "abridged"), and AB-EDITION-RESOLVE moved the pin onto
it. The book was published as the abridgement. Now the pin stays, the editions are listed, the row is
held by the runtime gate and the note says how to fetch the full reading (2026-12-25-ux-3: remove the
torrent and its files in the download client, then Re-queue - the held row offers no Retry).

AB-EDITION-GUARD-B: catalog.search never asks Audible for format_type, so on live data every candidate
arrives unlabelled and plainly titled; the guard decides by length (matching.is_short_edition). World War
Z: The Complete Edition (B00BIKAVHS, 12.15 h) carries format_type "abridged" in Audible's own data and must
keep replacing a 5.98 h pin: length overrules a label on an edition longer than the pin.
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
            "file_hours": FILE_HOURS, "author": AUTHOR, "signal": "label",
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
        # the label alone: no format_type and no marker is not abridged (length decides the guard)
        self.assertFalse(matching.is_abridged(Product(title="Divine Justice", format_type="")))

    def test_unabridged_in_a_title_is_not_abridged(self):
        self.assertFalse(matching.is_abridged(Product(title="Divine Justice (Unabridged)")))
        self.assertFalse(matching.is_abridged(Product(title="Divine Justice", format_type="unabridged")))
        self.assertTrue(matching.is_abridged(Product(title="Divine Justice", subtitle="Abridged")))
        self.assertTrue(matching.is_abridged(Product(title="Divine Justice", format_type=" ABRIDGED ")))


WWZ_PIN = "B002V8DH36"
WWZ = "B00BIKAVHS"


class TestLengthDecides(MatchingCase):
    """AB-EDITION-GUARD-B: the shapes measured against the live Audible API on 2026-12-08."""

    def test_the_live_shape_label_free_is_refused_on_length(self):
        editions = {FULL: ("Divine Justice", 11.55, ""), SHORT: ("Divine Justice", 5.97, "")}
        match = self.run_match(FULL, editions)
        self.assertEqual(match.asin, FULL)
        self.assertEqual(match.edition_resolved, {})
        self.assertEqual(match.edition_abridged["asin"], SHORT)
        self.assertEqual(match.edition_abridged["signal"], "length")
        self.assertEqual(match.edition_abridged["hours"], 5.97)
        self.assertEqual(match.edition_abridged["from_hours"], 11.55)
        self.assertEqual([a["asin"] for a in match.alternates], [SHORT])

    def test_world_war_z_complete_edition_labelled_abridged_still_resolves(self):
        # the regression that matters: Audible labels the 12.15h Complete Edition "abridged"; it is
        # twice the pin's length, so it is no cut-down reading of it and the pin moves exactly as today
        editions = {WWZ_PIN: ("World War Z", 5.98, ""),
                    WWZ: ("World War Z: The Complete Edition", 12.15, "abridged")}
        base = record(editions)

        def books(asin):
            return {**base(asin), "authors": [{"name": "Max Brooks"}]}

        with (
            mock.patch.object(catalog, "search", return_value=[
                Product(asin=a, title=t, authors=["Max Brooks"], language="english", hours=h, format_type=f)
                for a, (t, h, f) in editions.items()]),
            mock.patch.object(catalog, "book", side_effect=books),
            mock.patch.object(catalog, "book_strict", side_effect=books),
            mock.patch.object(catalog, "cached_book", return_value=None),
        ):
            wwz = BookUnit(path="/ingest/w", name="Max Brooks - World War Z", parent="/ingest",
                           parts=[Part(name="w", files=["a.mp3"])], author_guess="Max Brooks",
                           title_guess="World War Z", rel_path="Max Brooks - World War Z",
                           source=SOURCE_INGEST)
            match = matching.match_unit(wwz, WWZ_PIN, local_hours=12.2, strict_pin=True, resolve_edition=True)
        self.assertEqual(match.asin, WWZ)
        self.assertEqual(match.edition_abridged, {})
        self.assertEqual(match.edition_resolved["from_asin"], WWZ_PIN)
        self.assertEqual(match.edition_resolved["hours"], 12.15)

    def test_a_labelled_shorter_abridgement_is_refused_with_signal_label(self):
        match = self.run_match(FULL, EDITIONS)  # 5.97h labelled abridged against 11.55h
        self.assertEqual(match.asin, FULL)
        self.assertEqual(match.edition_abridged["signal"], "label")
        # a label on an edition shorter than the pin but not short by length (0.796) holds, as "label"
        editions = {FULL: ("Divine Justice", 7.5, ""), SHORT: ("Divine Justice", 5.97, "abridged")}
        match = self.run_match(FULL, editions)
        self.assertEqual(match.asin, FULL)
        self.assertEqual(match.edition_abridged["signal"], "label")

    def test_a_pick_exactly_at_the_fraction_is_not_short(self):
        self.assertEqual(matching.SHORT_EDITION_FRACTION, 0.75)
        self.assertFalse(matching.is_short_edition(6.0, 8.0))  # exactly 0.75: boundary is exclusive
        self.assertTrue(matching.is_short_edition(5.99, 8.0))
        self.assertTrue(matching.is_short_edition(5.97, 11.55))
        self.assertFalse(matching.is_short_edition(12.15, 5.98))
        editions = {FULL: ("Divine Justice", 8.0, ""), SHORT: ("Divine Justice", 6.0, "")}
        match = self.run_match(FULL, editions, hours=6.0)
        self.assertEqual(match.asin, SHORT)
        self.assertEqual(match.edition_abridged, {})
        self.assertEqual(match.edition_resolved["from_asin"], FULL)

    def test_a_pin_with_no_known_runtime_never_refuses_on_length_alone(self):
        self.assertFalse(matching.is_short_edition(5.97, 0))
        self.assertFalse(matching.is_short_edition(5.97, None))
        self.assertFalse(matching.is_short_edition(0, 11.55))
        pin = Product(asin=FULL, title="Divine Justice", hours=0)
        pick = {"product": Product(asin=SHORT, title="Divine Justice"), "edition_hours": 5.97}
        self.assertEqual(matching._cut_down_signal(pick, pin), "")
        # the label still counts when length cannot decide (pass A's tie-break)
        pick["product"] = Product(asin=SHORT, title="Divine Justice", format_type="abridged")
        self.assertEqual(matching._cut_down_signal(pick, pin), "label")

    def test_an_abridged_pin_never_refuses_on_length(self):
        pin = Product(asin=FULL, title="Divine Justice (Abridged)", hours=11.55)
        pick = {"product": Product(asin=SHORT, title="Divine Justice"), "edition_hours": 3.0}
        self.assertEqual(matching._cut_down_signal(pick, pin), "")


def assert_recovery(case, note, client="qBittorrent"):
    """2026-12-25-ux-3: the note's action names the download client, the files that stay and Re-queue
    - never Retry, which a held download's ``downloaded`` Wishlist row does not offer."""
    for figure in (f"first remove this torrent and its files in {client}",
                   "keeps the files in the watch folder and the torrent seeding",
                   "press Re-queue on its Wishlist row", "a second copy"):
        case.assertIn(figure, note)
    case.assertNotIn("Retry", note)
    case.assertNotIn("Delete the file", note)


class TestNoteAndProduct(unittest.TestCase):
    def test_the_note_names_both_lengths_both_asins_and_the_action(self):
        note = provenance.abridged_hold_note({
            "from_asin": FULL, "from_title": "Divine Justice", "from_hours": 11.55,
            "asin": SHORT, "title": "Divine Justice", "hours": 5.97, "file_hours": 5.98, "author": AUTHOR,
        })
        for figure in (FULL, SHORT, "11.55h", "5.97h", "5.98h", "abridged"):
            self.assertIn(figure, note)
        assert_recovery(self, note)
        self.assertTrue(note.endswith(provenance.cut_down_recovery()))

    BLOCKED = {"from_asin": FULL, "from_title": "Divine Justice", "from_hours": 11.55,
               "asin": SHORT, "title": "Divine Justice", "hours": 5.97, "file_hours": 5.98, "author": AUTHOR}

    def test_the_length_note_gives_both_numbers_and_never_claims_a_label(self):
        note = provenance.abridged_hold_note({**self.BLOCKED, "signal": "length"})
        for figure in (FULL, SHORT, "5.97h against the 11.55h this book is listed at", "5.98h",
                       "a cut-down reading, not another edition of the same book"):
            self.assertIn(figure, note)
        self.assertNotIn("abridged", note.lower())
        self.assertNotIn("label", note.lower())
        self.assertEqual(note.count(SHORT), 2)
        assert_recovery(self, note)

    def test_the_label_note_says_the_catalogue_labels_it_abridged(self):
        note = provenance.abridged_hold_note({**self.BLOCKED, "signal": "label"})
        for figure in (FULL, SHORT, "11.55h", "5.97h", "5.98h", "which the catalogue labels abridged",
                       "cut-down reading"):
            self.assertIn(figure, note)
        self.assertEqual(note.count(SHORT), 2)
        assert_recovery(self, note)
        # a detail stored by pass A has no signal: it was a label, and reads as one
        self.assertEqual(provenance.abridged_hold_note(self.BLOCKED), note)

    def test_the_action_names_the_download_client_the_watcher_uses(self):
        # 2026-12-25-ux-3: the torrent is removed in the client the watcher sent it to, not always qBittorrent
        with mock.patch.object(provenance.watcher, "client_kind", return_value="deluge"):
            for signal in ("length", "label"):
                note = provenance.abridged_hold_note({**self.BLOCKED, "signal": signal})
                assert_recovery(self, note, client="Deluge")
                self.assertNotIn("qBittorrent", note)

    def test_every_action_the_held_wishlist_row_names_is_a_button_on_that_row(self):
        # 2026-12-25-ux-3: the held download's row is ``downloaded`` and carries the book's note as its
        # second line (AB-WISHLIST-HELD). It said "Retry", which that row never shows; it names Re-queue
        from audiobind import watcher, web
        for signal in ("length", "label"):
            note = provenance.abridged_hold_note({**self.BLOCKED, "signal": signal})
            html = web._wishlist_row_html({
                "asin": FULL, "title": "Divine Justice", "status": "downloaded", "added_at": 1.0,
                "authors": [AUTHOR], "note": f"{watcher.HELD_NOTE}\n{note}",
            })
            self.assertIn("press Re-queue on its Wishlist row", html)
            self.assertIn('data-on-click="abRequeue(this)">Re-queue</button>', html)
            self.assertNotIn("abRetry(this)", html)
            self.assertNotIn("Retry", html)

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
        for figure in (FULL, SHORT, "11.55h", "5.97h", "5.98h"):
            self.assertIn(figure, row.note)
        assert_recovery(self, row.note)
        detail = json.loads(row.detail)["match"]
        self.assertEqual(detail["edition_abridged"]["asin"], SHORT)
        self.assertNotIn("edition_resolved", detail)
        self.assertEqual(row.note.count(SHORT), 2)  # once in the sentence, once in "not re-pinned to"

    def test_divine_justice_label_free_is_held_by_length(self):
        # AB-EDITION-GUARD-B: the live shape - search carries no format_type and the titles are equal
        self.scan({FULL: EDITIONS[FULL], SHORT: ("Divine Justice", 5.97, "")})
        row = self.row(KEY)
        self.assertEqual((row.status, row.asin), ("held", FULL))
        self.assertEqual(self.state.get_asin_override(KEY), FULL)
        self.assertEqual(self.encode_calls, [])
        detail = json.loads(row.detail)["match"]
        self.assertEqual(detail["edition_abridged"]["asin"], SHORT)
        self.assertEqual(detail["edition_abridged"]["signal"], "length")
        self.assertNotIn("edition_resolved", detail)
        for figure in (FULL, SHORT, "5.97h against the 11.55h", "5.98h", "cut-down reading"):
            self.assertIn(figure, row.note)
        assert_recovery(self, row.note)
        self.assertNotIn("abridged", row.note.lower())

    def test_an_unlabelled_fit_of_comparable_length_resolves_and_stores_no_edition_abridged(self):
        self.scan({FULL: ("Divine Justice", 7.5, ""), SHORT: ("Divine Justice", 5.97, "")})
        row = self.row(KEY)
        self.assertEqual((row.status, row.asin), ("converted", SHORT))
        detail = json.loads(row.detail)["match"]
        self.assertNotIn("edition_abridged", detail)
        self.assertEqual(detail["edition_resolved"]["asin"], SHORT)


if __name__ == "__main__":
    unittest.main()

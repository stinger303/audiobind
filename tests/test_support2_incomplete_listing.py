"""2026-12-24-support-2: one failed directory entry must not silently omit a disc.

A failed stat used to empty the whole folder's listing (``except OSError: return []``), and an
unreadable folder was skipped by the walk, so ``Disc 1`` + ``Disc 3`` grouped into a book with no
Disc 2 and no error anywhere. Now the readable tracks are kept, the book an unreadable folder or
entry belongs to carries a ``listing_error`` and is held, and a gap in the part numbers is held too.
"""

import os
import pathlib
import tempfile
import unittest
from unittest import mock

from audiobind import advice, pipeline, units
from audiobind.state import State
from audiobind.units import BookUnit, Part, discover_units, find_unit

REAL_SCANDIR = os.scandir


class _Entry:
    """A DirEntry whose is_file()/is_dir() raise, as a stat on a flaky share does."""

    def __init__(self, entry):
        self._entry = entry
        self.name, self.path = entry.name, entry.path

    def _fail(self, *_a, **_k):
        raise OSError(5, "Input/output error", self.path)

    is_file = is_dir = is_symlink = stat = _fail


class _Listing:
    """Stand-in for os.scandir's iterator; os.walk drives it with next(), not just for."""

    def __init__(self, path, bad_entries):
        self._it = REAL_SCANDIR(path)
        self._bad = bad_entries
        self._entries = self._walk()

    def _walk(self):
        for entry in self._it:
            yield _Entry(entry) if os.path.abspath(entry.path) in self._bad else entry

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._it.close()

    def close(self):
        self._it.close()

    def __iter__(self):
        return self

    def __next__(self):
        return next(self._entries)


def flaky_scandir(unlistable=(), bad_entries=()):
    """os.scandir that cannot open the ``unlistable`` folders and cannot stat ``bad_entries``."""
    unlistable = {os.path.abspath(p) for p in unlistable}
    bad_entries = {os.path.abspath(p) for p in bad_entries}

    def scandir(path="."):
        if os.path.abspath(path) in unlistable:
            raise PermissionError(13, "Permission denied", str(path))
        return _Listing(path, bad_entries)

    return mock.patch("os.scandir", scandir)


def audio(path: pathlib.Path, size: int = 1000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"a" * size)


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "Lib"
        self.book = self.root / "Author" / "Book"
        for disc in ("Disc 1", "Disc 2", "Disc 3"):
            for track in ("01.mp3", "02.mp3", "03.mp3"):
                audio(self.book / disc / track)
        audio(self.root / "Author" / "Other Book" / "01.mp3")

    def tearDown(self):
        self.tmp.cleanup()

    def book_unit(self, found):
        return next(u for u in found if u.rel_path == "Author/Book")

    def test_a_clean_listing_has_no_hold(self):
        unit = self.book_unit(discover_units(self.root, []))
        self.assertEqual([p.name for p in unit.parts], ["Disc 1", "Disc 2", "Disc 3"])
        self.assertEqual((unit.listing_error, unit.part_gap), ("", ""))

    def test_an_unreadable_disc_marks_the_book_it_belonged_to(self):
        with flaky_scandir(unlistable=[self.book / "Disc 2"]):
            found = discover_units(self.root, [])
            scoped = find_unit(self.root, [], "Author/Book")
        unit = self.book_unit(found)
        self.assertEqual([p.name for p in unit.parts], ["Disc 1", "Disc 3"])
        self.assertTrue(unit.listing_error.startswith("incomplete book: could not read"), unit.listing_error)
        self.assertIn("Disc 2", unit.listing_error)
        # the manual-action path lists only this book's folders and must see the same
        self.assertEqual(scoped.listing_error, unit.listing_error)
        other = next(u for u in found if u.rel_path == "Author/Other Book")
        self.assertEqual(other.listing_error, "", "an unrelated book is not held")

    def test_one_failed_stat_keeps_the_rest_of_the_folder(self):
        bad = self.book / "Disc 2" / "02.mp3"
        with flaky_scandir(bad_entries=[bad]):
            unit = self.book_unit(discover_units(self.root, []))
            scoped = find_unit(self.root, [], "Author/Book")
        disc2 = next(p for p in unit.parts if p.name == "Disc 2")
        self.assertEqual([os.path.basename(f) for f in disc2.files], ["01.mp3", "03.mp3"])
        self.assertIn("Disc 2/02.mp3", unit.listing_error)
        self.assertEqual(scoped.listing_error, unit.listing_error)
        self.assertEqual(units.audio_listing(str(self.book / "Disc 1"))[1], [])

    def test_a_disc_whose_every_entry_fails_still_marks_the_book(self):
        bad = [self.book / "Disc 2" / t for t in ("01.mp3", "02.mp3", "03.mp3")]
        with flaky_scandir(bad_entries=bad):
            unit = self.book_unit(discover_units(self.root, []))
        self.assertEqual([p.name for p in unit.parts], ["Disc 1", "Disc 3"])
        self.assertIn("could not read", unit.listing_error)

    def test_an_entry_whose_type_cannot_be_read_marks_its_siblings(self):
        # os.walk files a directory whose is_dir() fails as a non-directory, and never enters it
        with flaky_scandir(bad_entries=[self.book / "Disc 2"]):
            unit = self.book_unit(discover_units(self.root, []))
            scoped = find_unit(self.root, [], "Author/Book")
        self.assertEqual([p.name for p in unit.parts], ["Disc 1", "Disc 3"])
        self.assertIn("Disc 2", unit.listing_error)
        self.assertEqual(scoped.listing_error, unit.listing_error)

    def test_an_unreadable_disc_marks_every_unit_an_uneven_set_splits_into(self):
        # 2026-12-31-support-2: Disc 1 and Disc 3 differ more than sixfold, so they split into
        # units of their own; the unreadable Disc 2 must still hold both, not neither
        audio(self.book / "Disc 3" / "01.mp3", size=50_000)
        with flaky_scandir(unlistable=[self.book / "Disc 2"]):
            found = discover_units(self.root, [])
            scoped = find_unit(self.root, [], "Author/Book/Disc 1")
        split = {u.rel_path: u for u in found if u.rel_path.startswith("Author/Book/")}
        self.assertEqual(sorted(split), ["Author/Book/Disc 1", "Author/Book/Disc 3"])
        for rel, unit in split.items():
            self.assertTrue(unit.listing_error.startswith("incomplete book: could not read"), rel)
            self.assertIn("Disc 2", unit.listing_error, rel)
        self.assertEqual(scoped.listing_error, split["Author/Book/Disc 1"].listing_error)
        other = next(u for u in found if u.rel_path == "Author/Other Book")
        self.assertEqual(other.listing_error, "", "an unrelated book is not held")

    def test_an_unreadable_folder_is_not_a_unit(self):
        with flaky_scandir(unlistable=[self.root / "Author" / "Other Book"]):
            found = discover_units(self.root, [])
        self.assertNotIn("Author/Other Book", [u.rel_path for u in found])
        self.assertEqual(self.book_unit(found).listing_error, "")


class PartGapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "Lib"

    def tearDown(self):
        self.tmp.cleanup()

    def unit(self, *discs):
        book = self.root / "Author" / "Book"
        for disc in discs:
            audio(book / disc / "01.mp3")
        (unit,) = discover_units(self.root, [])
        return unit

    def test_a_missing_middle_disc_is_a_gap(self):
        unit = self.unit("Disc 1", "Disc 3")
        self.assertEqual(unit.listing_error, "")
        self.assertEqual(unit.part_gap, "incomplete book: Disc 2 missing - found Disc 1, 3")

    def test_a_missing_first_part_is_a_gap(self):
        self.assertIn("Part 1 missing", self.unit("Part 2", "Part 3").part_gap)

    def test_contiguous_sets_from_zero_or_one_are_not(self):
        self.assertEqual(self.unit("CD 0", "CD 1", "CD 2").part_gap, "")

    def test_one_based_set_is_not(self):
        self.assertEqual(self.unit("CD1", "CD2", "CD3", "CD4").part_gap, "")

    def test_a_huge_ordinal_stays_short(self):
        gap = self.unit("Part 1", "Part 999999999").part_gap
        self.assertIn("Part 2, 3, 4, ... missing", gap)


def held_unit(**fields):
    return BookUnit(path="/library/Author/Book", name="Book", parent="/library/Author",
                    parts=[Part("Disc 1", ["/library/Author/Book/Disc 1/01.mp3"]),
                           Part("Disc 3", ["/library/Author/Book/Disc 3/01.mp3"])],
                    rel_path="Author/Book", **fields)


class Reached(Exception):
    pass


class HoldTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.tmp.name))

    def tearDown(self):
        self.state.close()
        self.tmp.cleanup()

    def test_an_unreadable_listing_is_held_even_when_forced(self):
        unit = held_unit(listing_error="incomplete book: could not read Disc 2")
        for force in (False, True):
            with self.subTest(force=force):
                with mock.patch.object(pipeline, "audit_unit") as audit:
                    pipeline.process_unit(self.state, unit, log=lambda *_: None, force=force)
                audit.assert_not_called()
                row = self.state.get("Author/Book")
                self.assertEqual(row.status, "held")
                self.assertEqual(row.note, "incomplete book: could not read Disc 2")

    def test_a_gap_is_held_unless_the_owner_converts_anyway(self):
        unit = held_unit(part_gap="incomplete book: Disc 2 missing - found Disc 1, 3")
        with mock.patch.object(pipeline, "audit_unit") as audit:
            pipeline.process_unit(self.state, unit, log=lambda *_: None)
        audit.assert_not_called()
        self.assertEqual(self.state.get("Author/Book").status, "held")
        with mock.patch.object(pipeline, "audit_unit", side_effect=Reached), self.assertRaises(Reached):
            pipeline.process_unit(self.state, unit, log=lambda *_: None, force=True)


class AdviceTests(unittest.TestCase):
    def test_the_hold_is_named_for_what_it_is(self):
        for note in ("incomplete book: could not read Disc 2",
                     "incomplete book: Disc 2 missing - found Disc 1, 3"):
            with self.subTest(note=note):
                self.assertEqual(advice.short_reason("held", "HIGH", note),
                                 ("incomplete_book", "Disc or part missing"))
                why, what = advice.explain("held", "HIGH", note)
                self.assertIn("Disc 2", why)
                self.assertIn("Check match", what)


if __name__ == "__main__":
    unittest.main()

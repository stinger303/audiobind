"""AB-MULTIBOOK-SPLIT: splitting one flat folder into the books its files make up (units layer)."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from audiobind import units
from audiobind.config import CONFIG
from audiobind.state import SOURCE_LIBRARY


def touch(folder: Path, *names: str) -> list[str]:
    folder.mkdir(parents=True, exist_ok=True)
    made = []
    for name in names:
        (folder / name).write_bytes(b"x" * 10)
        made.append(str(folder / name))
    return made


def reader(table: dict):
    """A tag reader over {basename: tags}; a file not in the table has no tags, None = unreadable."""
    return lambda path: table.get(os.path.basename(path), {})


class DetectorTest(unittest.TestCase):
    def files(self, *names):
        return [f"/lib/Pack/{n}" for n in names]

    def test_album_tag_groups(self):
        names = ["a1.mp3", "a2.mp3", "b1.mp3", "b2.mp3", "b3.mp3"]
        table = {n: {"album": "Hero" if n[0] == "a" else "Well"} for n in names}
        got = units.split_groups(self.files(*names), reader(table))
        self.assertEqual([(g[0], [os.path.basename(f) for f in g[1]]) for g in got],
                         [("Hero", ["a1.mp3", "a2.mp3"]), ("Well", ["b1.mp3", "b2.mp3", "b3.mp3"])])

    def test_album_tag_is_case_and_punctuation_blind(self):
        table = {"1.mp3": {"album": "The Hero"}, "2.mp3": {"album": "the hero!"},
                 "3.mp3": {"album": "Well"}, "4.mp3": {"album": "Well"}}
        got = units.split_groups(self.files(*table), reader(table))
        self.assertEqual(len(got), 2)

    def test_shared_title_groups_when_no_album(self):
        table = {"1.mp3": {"title": "Hero"}, "2.mp3": {"title": "Hero"},
                 "3.mp3": {"title": "Well"}, "4.mp3": {"title": "Well"}}
        got = units.split_groups(self.files(*table), reader(table))
        self.assertEqual([g[0] for g in got], ["Hero", "Well"])

    def test_album_wins_over_title(self):
        table = {f"{i}.mp3": {"album": "Hero" if i < 3 else "Well", "title": "Same"} for i in range(1, 5)}
        got = units.split_groups(self.files(*table), reader(table))
        self.assertEqual([g[0] for g in got], ["Hero", "Well"])

    def test_filename_runs(self):
        books = ((1, "Hero"), (2, "Well"))
        names = [f"Mistborn 0{b} - {t} - ch0{c}.mp3" for b, t in books for c in (3, 1, 2)]
        got = units.split_groups(self.files(*names), reader({}))
        self.assertEqual([g[0] for g in got], ["Mistborn 01 - Hero", "Mistborn 02 - Well"])
        self.assertEqual([os.path.basename(f) for f in got[0][1]],
                         [f"Mistborn 01 - Hero - ch0{c}.mp3" for c in (1, 2, 3)])

    def test_filename_markers_variants(self):
        names = ["Alpha CD1-05.mp3", "Alpha CD1-06.mp3", "Beta Chapter 12.mp3", "Beta Track 3.mp3"]
        got = units.split_groups(self.files(*names), reader({}))
        self.assertEqual([g[0] for g in got], ["Alpha", "Beta"])

    def test_leading_track_numbers(self):
        names = ["01 - Hero.mp3", "02 - Hero.mp3", "01 - Well.mp3", "02 - Well.mp3"]
        got = units.split_groups(self.files(*names), reader({}))
        self.assertEqual([g[0] for g in got], ["Hero", "Well"])

    def test_track_order_inside_group_is_numeric_not_lexical(self):
        names = ["Hero ch10.mp3", "Hero ch2.mp3", "Hero ch1.mp3", "Well ch1.mp3", "Well ch2.mp3"]
        got = units.split_groups(self.files(*names), reader({}))
        self.assertEqual([os.path.basename(f) for f in got[0][1]],
                         ["Hero ch1.mp3", "Hero ch2.mp3", "Hero ch10.mp3"])

    def test_untracked_names_fall_back_to_natural_order(self):
        table = {n: {"album": "Hero"} for n in ("b.mp3", "a.mp3", "c.mp3")}
        table.update({n: {"album": "Well"} for n in ("w2.mp3", "w1.mp3")})
        got = dict(units.split_groups(self.files(*table), reader(table)))
        self.assertEqual([os.path.basename(f) for f in got["Hero"]], ["a.mp3", "b.mp3", "c.mp3"])

    # ---- fail closed
    def test_one_group_is_not_a_split(self):
        table = {f"{i}.mp3": {"album": "One Book"} for i in range(4)}
        self.assertIsNone(units.split_groups(self.files(*table), reader(table)))

    def test_one_unassigned_file_refuses(self):
        table = {"1.mp3": {"album": "Hero"}, "2.mp3": {"album": "Hero"},
                 "3.mp3": {"album": "Well"}, "4.mp3": {"album": "Well"}, "5.mp3": {"album": "Lone"}}
        self.assertIsNone(units.split_groups(self.files(*table), reader(table)))

    def test_unreadable_file_refuses(self):
        table = {"1.mp3": {"album": "Hero"}, "2.mp3": {"album": "Hero"},
                 "3.mp3": {"album": "Well"}, "4.mp3": None}
        self.assertIsNone(units.split_groups(self.files(*table), lambda p: table[os.path.basename(p)]))

    def test_empty_group_name_refuses(self):
        names = ["01.mp3", "02.mp3", "03.mp3", "04.mp3"]
        self.assertIsNone(units.split_groups(self.files(*names), reader({})))

    def test_mixed_tagged_and_untagged_refuses(self):
        table = {"a.mp3": {"album": "Hero"}, "b.mp3": {"album": "Hero"}, "c.mp3": {}, "d.mp3": {}}
        self.assertIsNone(units.split_groups(self.files(*table), reader(table)))

    def test_part_marked_unit_refuses(self):
        table = {f"{i}.mp3": {"album": "Hero" if i < 3 else "Well"} for i in range(1, 5)}
        files = self.files(*table)
        marked = units.BookUnit(path="/lib/Pack", name="Pack", parent="/lib",
                                parts=[units.Part("Disc 1", files[:2]), units.Part("Disc 2", files[2:])])
        self.assertIsNone(units.split_groups(files, reader(table), marked))
        bucket = units.BookUnit(path="/lib/Pack", name="Pack", parent="/lib", key="g:x",
                                parts=[units.Part("Pack", files)])
        self.assertIsNone(units.split_groups(files, reader(table), bucket))
        flat = units.BookUnit(path="/lib/Pack", name="Pack", parent="/lib", parts=[units.Part("Pack", files)])
        self.assertIsNotNone(units.split_groups(files, reader(table), flat))

    def test_too_many_files_refuses_before_reading(self):
        reads = []
        files = [f"/lib/Pack/{i:04d}.mp3" for i in range(units.SPLIT_MAX_FILES + 1)]
        self.assertEqual(units.SPLIT_MAX_FILES, 400)
        self.assertIsNone(units.split_groups(files, lambda p: reads.append(p) or {"album": "x"}))
        self.assertEqual(reads, [])

    def test_one_tag_read_per_file(self):
        reads = []

        def read(path):
            reads.append(path)
            return {}
        names = [f"Hero ch{i}.mp3" for i in (1, 2)] + [f"Well ch{i}.mp3" for i in (1, 2)]
        files = self.files(*names)
        self.assertIsNotNone(units.split_groups(files, read))
        self.assertEqual(sorted(reads), sorted(files))

    def test_fewer_than_two_files(self):
        self.assertIsNone(units.split_groups(self.files("a.mp3"), reader({})))
        self.assertIsNone(units.split_groups([], reader({})))


class SplitUnitsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.lib = self.tmp / "lib"
        self.hero = ["Hero ch1.mp3", "Hero ch2.mp3", "Hero ch3.mp3"]
        self.well = ["Well ch1.mp3", "Well ch2.mp3"]
        touch(self.lib / "Author" / "Pack", *self.hero, *self.well)
        self.record = [{"name": "Hero", "files": self.hero}, {"name": "Well", "files": self.well}]
        self.split = {"folder": "Author/Pack", "source": SOURCE_LIBRARY, "groups": self.record}

    def discover(self):
        return units.discover_units(self.lib, CONFIG.ignore_globs)

    def applied(self, splits=None):
        return units.apply_splits(self.discover(), [self.split] if splits is None else splits,
                                  self.lib)

    def test_key_shape(self):
        books, forget = self.applied()
        self.assertEqual(forget, [])
        self.assertEqual(sorted(u.rel_path for u in books),
                         [f"Author/Pack{units.BUCKET_SEPARATOR}book:hero",
                          f"Author/Pack{units.BUCKET_SEPARATOR}book:well"])
        book = next(u for u in books if u.name == "Hero")
        self.assertEqual((book.title_guess, book.key, book.source), ("Hero", "book:hero", SOURCE_LIBRARY))
        self.assertEqual(units.split_unit_key(book.rel_path), ("Author/Pack", "//#", "book:hero"))

    def test_folder_unit_is_hidden_and_files_are_exactly_the_groups(self):
        before = self.discover()
        self.assertEqual([u.rel_path for u in before], ["Author/Pack"])
        books, _ = self.applied()
        self.assertNotIn("Author/Pack", [u.rel_path for u in books])
        got = {u.name: [os.path.basename(f) for f in u.files] for u in books}
        self.assertEqual(got, {"Hero": self.hero, "Well": self.well})

    def test_no_stored_split_is_base_behaviour(self):
        books, forget = self.applied(splits=[])
        self.assertEqual(([u.rel_path for u in books], forget), (["Author/Pack"], []))

    def test_rescan_gives_the_same_keys(self):
        first = sorted(u.rel_path for u in self.applied()[0])
        second = sorted(u.rel_path for u in self.applied()[0])
        self.assertEqual(first, second)

    def test_missing_files_drop_out(self):
        (self.lib / "Author" / "Pack" / "Hero ch2.mp3").unlink()
        got = {u.name: [os.path.basename(f) for f in u.files] for u in self.applied()[0]}
        self.assertEqual(got["Hero"], ["Hero ch1.mp3", "Hero ch3.mp3"])

    def test_group_with_no_files_left_is_not_a_unit(self):
        for name in self.well:
            (self.lib / "Author" / "Pack" / name).unlink()
        books, forget = self.applied()
        self.assertEqual([u.name for u in books], ["Hero"])
        self.assertEqual(forget, [])

    def test_no_files_left_forgets_the_split(self):
        for name in self.hero + self.well:
            (self.lib / "Author" / "Pack" / name).unlink()
        touch(self.lib / "Author" / "Pack", "unrelated.mp3")
        books, forget = self.applied()
        self.assertEqual(forget, ["Author/Pack"])
        self.assertEqual([u.rel_path for u in books], ["Author/Pack"])

    def test_vanished_folder_forgets_the_split(self):
        shutil.rmtree(self.lib / "Author" / "Pack")
        touch(self.lib / "Author" / "Other", "x.mp3")
        books, forget = self.applied()
        self.assertEqual(forget, ["Author/Pack"])
        self.assertEqual([u.rel_path for u in books], ["Author/Other"])

    def test_ingest_split_is_not_applied_to_the_library(self):
        other = dict(self.split, source="ingest")
        books, forget = self.applied(splits=[other])
        self.assertEqual(([u.rel_path for u in books], forget), (["Author/Pack"], []))

    def test_group_units_carry_the_folders_listing_error(self):
        base = self.discover()
        base[0].listing_error = "incomplete book: could not read x"
        books, _ = units.apply_splits(base, [self.split], self.lib)
        self.assertTrue(all(u.listing_error for u in books))


class BookBucketPresentTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.folder = self.tmp / "Author" / "Pack"
        touch(self.folder, "Hero ch1.mp3", "Well ch1.mp3")
        self.key = f"Author/Pack{units.BUCKET_SEPARATOR}book:hero"

    def present(self, files):
        return units.bucket_present(self.tmp, CONFIG.ignore_globs, self.key, split_files=files)

    def test_true_when_one_file_of_the_group_is_there(self):
        self.assertIs(self.present(["Hero ch1.mp3", "Hero ch2.mp3"]), True)

    def test_false_when_the_folder_is_listed_and_none_is(self):
        (self.folder / "Hero ch1.mp3").unlink()
        self.assertIs(self.present(["Hero ch1.mp3"]), False)

    def test_none_when_the_folder_is_unreadable(self):
        shutil.rmtree(self.folder)
        self.assertIsNone(self.present(["Hero ch1.mp3"]))

    def test_none_without_the_stored_names(self):
        self.assertIsNone(self.present(None))


if __name__ == "__main__":
    unittest.main()

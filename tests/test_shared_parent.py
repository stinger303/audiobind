"""v0.14.4: multi-part units that share a parent folder.

Before: ``Author/{Foo Part 1, Foo Part 2, Bar Part 1, Bar Part 2, Baz}`` gave Foo and Bar
the same rel_path ("Author"), so they overwrote each other's row, and Delete on either one
ran rmtree(/library/Author) - removing Foo, Bar *and* Baz.
"""

import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from audiobind import daemon
from audiobind.config import CONFIG
from audiobind.control import CONTROL
from audiobind.state import State, UnitState
from audiobind.units import discover_ingest_units, discover_units, owned_paths

try:
    from live import LiveServerCase, audited_row  # unittest discover -s tests
except ImportError:  # python -m unittest tests.test_shared_parent
    from tests.live import LiveServerCase, audited_row


def touch(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(b"audio")


def shared_author(root):
    for book in ("Foo", "Bar"):
        for part in (1, 2):
            touch(os.path.join(root, "Author", f"{book} Part {part}", "01.mp3"))
    touch(os.path.join(root, "Author", "Baz", "01.mp3"))


class TestSharedParentKeys(unittest.TestCase):
    def test_two_series_in_one_author_folder_get_unique_keys(self):
        with tempfile.TemporaryDirectory() as root:
            shared_author(root)
            units = discover_units(root, [])
            rels = sorted(u.rel_path for u in units)
            self.assertEqual(len(rels), 3)
            self.assertEqual(len(set(rels)), 3)
            self.assertIn("Author/Baz", rels)
            self.assertIn("Author//#foo", rels)
            self.assertIn("Author//#bar", rels)

    def test_shared_units_guess_their_own_title(self):
        with tempfile.TemporaryDirectory() as root:
            shared_author(root)
            by_rel = {u.rel_path: u for u in discover_units(root, [])}
            self.assertEqual(by_rel["Author//#foo"].title_guess, "Foo")
            self.assertEqual(by_rel["Author//#bar"].title_guess, "Bar")
            self.assertEqual(len(by_rel["Author//#foo"].parts), 2)

    def test_shared_unit_owns_only_its_part_folders(self):
        with tempfile.TemporaryDirectory() as root:
            shared_author(root)
            foo = next(u for u in discover_units(root, []) if u.rel_path == "Author//#foo")
            owned = sorted(os.path.basename(p) for p in owned_paths(foo))
            self.assertEqual(owned, ["Foo Part 1", "Foo Part 2"])

    def test_a_lone_disc_set_still_owns_its_wrapper_folder(self):
        with tempfile.TemporaryDirectory() as root:
            for disc in (1, 2):
                touch(os.path.join(root, "Orwell - 1984", f"Disc {disc}", "01.mp3"))
            (unit,) = discover_units(root, [])
            self.assertEqual(unit.rel_path, "Orwell - 1984")
            self.assertEqual(owned_paths(unit), [os.path.join(root, "Orwell - 1984")])

    def test_parent_with_its_own_audio_does_not_collide_with_its_disc_set(self):
        with tempfile.TemporaryDirectory() as root:
            touch(os.path.join(root, "Book", "intro.mp3"))
            for disc in (1, 2):
                touch(os.path.join(root, "Book", f"Disc {disc}", "01.mp3"))
            rels = sorted(u.rel_path for u in discover_units(root, []))
            self.assertEqual(rels, ["Book", "Book//#parts"])

    def test_keys_survive_adding_and_removing_a_colliding_folder(self):
        for discover in (discover_units, discover_ingest_units):
            with self.subTest(discover=discover.__name__), tempfile.TemporaryDirectory() as root:
                literal = os.path.join(root, "Author#foo", "01.mp3")
                touch(literal)
                (unit,) = discover(root, [])
                literal_key = unit.state_key
                shared_author(root)
                units = discover(root, [])
                by_file = {file: u.state_key for u in units for file in u.files}
                self.assertEqual(by_file[literal], literal_key)
                group_file = os.path.join(root, "Author", "Foo Part 1", "01.mp3")
                group_key = by_file[group_file]
                self.assertNotEqual(group_key, literal_key)
                os.unlink(literal)
                self.assertEqual(next(u.state_key for u in discover(root, []) if group_file in u.files),
                                 group_key)
                touch(literal)
                self.assertEqual(next(u.state_key for u in discover(root, []) if literal in u.files),
                                 literal_key)

    def test_numbered_bucket_keeps_its_key_when_a_sequel_is_added(self):
        with tempfile.TemporaryDirectory() as root:
            touch(os.path.join(root, "Author", "Baz", "01.mp3"))
            for n in (1, 2):
                touch(os.path.join(root, "Author", f"Foo 1 Part {n}", "01.mp3"))
            first = next(u.state_key for u in discover_units(root, []) if u.multi_part)
            for n in (1, 2):
                touch(os.path.join(root, "Author", f"Foo 2 Part {n}", "01.mp3"))
            groups = [u for u in discover_units(root, []) if u.multi_part]
            self.assertEqual(len({u.state_key for u in groups}), 2)
            self.assertEqual(next(u.state_key for u in groups if u.parts[0].name == "Foo 1 Part 1"), first)

    def test_scan_skips_the_converted_literal_but_processes_the_new_group(self):
        with tempfile.TemporaryDirectory() as tmp, closing(State(Path(tmp) / "state")) as state:
            root = Path(tmp) / "library"
            literal = str(root / "Author#foo" / "01.mp3")
            touch(literal)
            (unit,) = discover_units(root, [])
            state.save(UnitState(path=unit.state_key, status="converted", title="Literal"))
            shared_author(str(root))
            CONTROL.resume()
            with (
                mock.patch.object(CONFIG, "library_root", root),
                mock.patch.object(daemon.ingest, "discover", return_value=[]),
                mock.patch.object(daemon.PREFETCH, "schedule"),
                mock.patch.object(daemon, "process_unit") as process,
                mock.patch.object(daemon, "resolve_wishlist"),
            ):
                daemon.scan_once(state)
            processed = [call.args[1] for call in process.call_args_list]
            self.assertEqual(len(processed), 3)
            self.assertFalse(any(literal in u.files for u in processed))
            self.assertTrue(any(u.multi_part and u.title_guess == "Foo" for u in processed))
            self.assertEqual(state.get(unit.state_key).title, "Literal")

    def test_lone_named_part_set_guesses_like_its_shared_twin(self):
        # 2026-12-24-support-4: alone, "Frank Herbert/Dune Part 1/2" guessed title "Frank Herbert"
        for discover in (discover_units, discover_ingest_units):
            with self.subTest(discover=discover.__name__), tempfile.TemporaryDirectory() as root:
                for part in (1, 2):
                    touch(os.path.join(root, "Frank Herbert", f"Dune Part {part}", "01.mp3"))
                (lone,) = discover(root, [])
                self.assertEqual((lone.author_guess, lone.title_guess), ("Frank Herbert", "Dune"))
                self.assertEqual(lone.path, os.path.join(root, "Frank Herbert"))
                self.assertEqual(lone.name, "Frank Herbert")
                lone_key = lone.state_key
                self.assertEqual(lone_key, ("ingest:" if discover is discover_ingest_units else "")
                                 + "Frank Herbert")
                touch(os.path.join(root, "Frank Herbert", "Children of Dune", "01.mp3"))
                shared = next(u for u in discover(root, []) if u.multi_part)
                self.assertEqual((shared.author_guess, shared.title_guess, shared.series_guess),
                                 (lone.author_guess, lone.title_guess, lone.series_guess))

    def test_lone_part_set_whose_wrapper_names_the_book_guesses_from_the_wrapper(self):
        cases = (
            (("Stephen King", "The Stand (Unabridged)"), "The Stand Part {}",
             ("Stephen King", "The Stand", "")),
            (("Frank Herbert", "Dune"), "Dune Part {}", ("Frank Herbert", "Dune", "")),
            (("Frank Herbert - Dune",), "Disc {}", ("Frank Herbert", "Dune", "")),
        )
        for wrapper, part_name, expected in cases:
            with self.subTest(wrapper=wrapper), tempfile.TemporaryDirectory() as root:
                for part in (1, 2):
                    touch(os.path.join(root, *wrapper, part_name.format(part), "01.mp3"))
                (unit,) = discover_units(root, [])
                self.assertEqual(unit.rel_path, "/".join(wrapper))
                self.assertEqual((unit.author_guess, unit.title_guess, unit.series_guess), expected)

    def test_legacy_ambiguous_key_is_preserved_for_owner_review(self):
        with tempfile.TemporaryDirectory() as tmp, closing(State(Path(tmp) / "state")) as state:
            root = Path(tmp) / "library"
            shared_author(str(root))
            touch(str(root / "Author#foo" / "01.mp3"))
            state.save(UnitState(path="Author#foo", status="converted", title="Unknown owner"))
            with self.assertLogs("audiobind", level="WARNING") as logs:
                remaining = daemon.skip_legacy_keys(state, discover_units(root, []))
            self.assertEqual(len(remaining), 2)
            self.assertEqual(state.get("Author#foo").title, "Unknown owner")
            self.assertEqual(sum("legacy key ownership needs review" in line for line in logs.output), 2)


class TestSharedParentDelete(LiveServerCase):
    def test_rows_do_not_overwrite_each_other(self):
        shared_author(str(self.lib))
        for unit in discover_units(self.lib, []):
            self.state.save(UnitState(path=unit.rel_path, status="review", title=unit.title_guess))
        self.assertEqual(self.state.get("Author//#foo").title, "Foo")
        self.assertEqual(self.state.get("Author//#bar").title, "Bar")

    def test_deleting_one_series_leaves_the_siblings_intact(self):
        shared_author(str(self.lib))
        self.state.save(audited_row(self.lib, UnitState(path="Author//#foo", status="review")))
        self.state.save(UnitState(path="Author//#bar", status="review"))
        status, body = self.post({"action": "delete", "path": "Author//#foo", "confirm": True})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["source_removed"])
        author = self.lib / "Author"
        self.assertFalse((author / "Foo Part 1").exists())
        self.assertFalse((author / "Foo Part 2").exists())
        self.assertTrue((author / "Bar Part 1" / "01.mp3").exists())
        self.assertTrue((author / "Bar Part 2" / "01.mp3").exists())
        self.assertTrue((author / "Baz" / "01.mp3").exists())
        self.assertIsNone(self.state.get("Author//#foo"))
        self.assertIsNotNone(self.state.get("Author//#bar"))

    def test_a_legacy_shared_parent_row_never_rmtrees_the_author_folder(self):
        # rows written by <=0.14.3 used "Author" for both series; that path is no longer a
        # unit on disk, so delete must preserve the row and leave the folder alone
        shared_author(str(self.lib))
        self.state.save(UnitState(path="Author", status="review"))
        status, body = self.post({"action": "delete", "path": "Author", "confirm": True})
        self.assertEqual(status, 409, body)
        self.assertIsNotNone(self.state.get("Author"))
        for name in ("Foo Part 1", "Foo Part 2", "Bar Part 1", "Bar Part 2", "Baz"):
            self.assertTrue((self.lib / "Author" / name / "01.mp3").exists(), name)

    def test_refuses_when_the_folder_holds_another_books_audio(self):
        touch(str(self.lib / "Book" / "intro.mp3"))
        for disc in (1, 2):
            touch(str(self.lib / "Book" / f"Disc {disc}" / "01.mp3"))
        self.state.save(audited_row(self.lib, UnitState(path="Book", status="review")))
        status, body = self.post({"action": "delete", "path": "Book", "confirm": True})
        self.assertEqual(status, 409)
        self.assertIn("other books", body["error"])
        self.assertTrue((self.lib / "Book" / "Disc 1" / "01.mp3").exists())
        self.assertIsNotNone(self.state.get("Book"))


if __name__ == "__main__":
    unittest.main()

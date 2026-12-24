"""2026-12-19-web-13: a manual action finds its one book without walking the whole library.

Before, find_unit() ran discover_units() over the entire library root and kept the one unit whose
rel_path matched - on the HTTP request thread, for every Retry / Re-check / Convert anyway, even one
the full waiting list then refused. It now lists only the folder the key names and that folder's
parent, which is all group() looks at, and must return exactly what the full walk returned.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from audiobind import units, web
from audiobind.control import CONTROL
from audiobind.units import discover_ingest_units, discover_units, find_ingest_unit_under, find_unit

try:
    from test_queue_depth import QueueDepthCase, wait_for
except ImportError:
    from tests.test_queue_depth import QueueDepthCase, wait_for


def audio(path: Path, size: int = 10) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"a" * size)


class Recorder:
    """Wraps units.audio_listing and remembers every folder it was asked to read."""

    def __init__(self):
        self.dirs = []
        self.real = units.audio_listing

    def __call__(self, directory):
        self.dirs.append(os.path.abspath(directory))
        return self.real(directory)


class ScopedFindEquivalenceTests(unittest.TestCase):
    """find_unit() answers exactly what searching discover_units() answers, for every shape group() makes."""

    IGNORE = ["Skipme"]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "Lib"
        r = self.root
        audio(r / "Author A" / "Book1" / "01.mp3")  # a single folder
        audio(r / "Author A" / "Book2" / "CD1" / "a.mp3")  # parts of one book, nothing else there
        audio(r / "Author A" / "Book2" / "CD2" / "b.mp3")
        audio(r / "Author A" / "Book3" / "own.mp3")  # a parent with audio of its own: shared
        audio(r / "Author A" / "Book3" / "Disc 1" / "a.mp3")
        audio(r / "Author A" / "Book3" / "Disc 2" / "b.mp3")
        for name in ("Foo Part 1", "Foo Part 2", "Bar Part 1", "Bar Part 2"):  # two buckets, one parent
            audio(r / "Author A" / "Box" / name / "a.mp3")
        audio(r / "Author A" / "Saga Vol 1" / "a.mp3")  # volumes are books of their own
        audio(r / "Author A" / "Saga Vol 2" / "a.mp3")
        audio(r / "Author A" / "Series" / "Deep" / "Book" / "01.mp3")
        audio(r / "Uneven" / "Part 1" / "a.mp3", 1)  # sizes outside the spread bound: two units
        audio(r / "Uneven" / "Part 2" / "a.mp3", 100)
        audio(r / "Author C" / "c.mp3")  # a folder that is a book and holds another
        audio(r / "Author C" / "Child" / "01.mp3")
        audio(r / "Loose.mp3")
        audio(r / "Tale Part 1.mp3")  # loose parts at the root, and a part folder beside them
        audio(r / "Tale Part 2.mp3")
        audio(r / "Tale Part 3" / "a.mp3")
        audio(r / "Hash#Dir" / "01.mp3")  # a literal "#" in the path
        audio(r / "ingest:weird" / "01.mp3")  # a name that looks like an ingest key
        audio(r / "Hash#Box" / "Pt 1" / "a.mp3")  # both, in a grouped unit's key
        audio(r / "Hash#Box" / "Pt 2" / "a.mp3")
        audio(r / "Hash#Box" / "x.mp3")
        audio(r / ".hidden" / "Book" / "01.mp3")  # never discovered
        audio(r / "Skipme" / "Book" / "01.mp3")
        audio(r / "Author A" / ".Hidden Book" / "01.mp3")
        (r / "Author A" / "Notes").mkdir()
        (r / "Author A" / "Notes" / "readme.txt").write_text("not audio")
        os.symlink(r / "Author A" / "Book1", r / "Linked")  # a symlinked folder is never walked into
        os.symlink(r / "Author A", r / "Linked Author")

    def tearDown(self):
        self.tmp.cleanup()

    def full(self, rel, root=None, ignore=None):
        root = self.root if root is None else root
        ignore = self.IGNORE if ignore is None else ignore
        return next((u for u in discover_units(root, ignore) if u.rel_path == rel), None)

    def test_every_discovered_unit_is_found_identically(self):
        found = discover_units(self.root, self.IGNORE)
        self.assertGreater(len(found), 15)
        rels = {u.rel_path for u in found}
        # the layout really has the shapes this test claims to cover
        self.assertIn("Author A/Book2", rels)
        self.assertTrue(any(r.startswith("Author A/Book3//#") for r in rels), rels)
        self.assertTrue(any(r.startswith(".//#") for r in rels), rels)
        self.assertIn("././Hash#Dir", rels)
        self.assertIn("./ingest:weird", rels)
        for unit in found:
            with self.subTest(rel=unit.rel_path):
                self.assertEqual(find_unit(self.root, self.IGNORE, unit.rel_path), unit)

    def test_keys_the_walk_never_produces_find_nothing(self):
        for rel in ("", ".", "..", "../Lib/Author A/Book1", "/etc", str(self.root / "Loose.mp3"),
                    "Linked", "Linked Author/Book1", ".hidden/Book", "Skipme/Book",
                    "Author A/.Hidden Book", "Author A//Book1", "Author A/Book1/", "Author A/./Book1",
                    "Author A/Book2/CD1", "Author A/Book3/Disc 1", "Hash#Dir", "Author A/Nope",
                    "Author A/Notes",
                    "Author A/Book2//#parts", "Author C#x", "Lib"):
            with self.subTest(rel=rel):
                self.assertIsNone(self.full(rel))
                self.assertIsNone(find_unit(self.root, self.IGNORE, rel))

    def test_parts_directly_under_the_root_are_keyed_on_the_root_name(self):
        root = Path(self.tmp.name) / "Only Parts"
        audio(root / "CD1" / "a.mp3")
        audio(root / "CD2" / "b.mp3")
        (unit,) = discover_units(root, [])
        self.assertEqual(unit.rel_path, "Only Parts")
        self.assertEqual(find_unit(root, [], "Only Parts"), unit)

    def test_a_trailing_slash_or_relative_root_reads_the_same(self):
        rel = "Author A/Book2"
        expected = self.full(rel)
        self.assertEqual(find_unit(str(self.root) + "/", self.IGNORE, rel), expected)
        cwd = os.getcwd()
        os.chdir(self.tmp.name)
        try:
            self.assertEqual(find_unit("Lib", self.IGNORE, rel), self.full(rel, root="Lib"))
        finally:
            os.chdir(cwd)

    def test_a_missing_root_finds_nothing(self):
        self.assertIsNone(find_unit(Path(self.tmp.name) / "gone", [], "Author A/Book1"))


class ScopedIngestFindTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "watch"
        r = self.root
        audio(r / "Torrent" / "CD1" / "a.mp3")
        audio(r / "Torrent" / "CD2" / "b.mp3")
        audio(r / "Other Torrent [B0CLGF5CFH]" / "a.mp3")
        audio(r / "Nested" / "Inner" / "Deep" / "a.mp3")
        audio(r / "Single (Unabridged).m4b")
        audio(r / "Two Part 1.mp3")  # loose files are never grouped with their neighbours
        audio(r / "Two Part 2.mp3")
        audio(r / ".partial.m4b")
        audio(r / ".incomplete" / "a.mp3")

    def tearDown(self):
        self.tmp.cleanup()

    def test_every_ingest_unit_is_found_identically(self):
        found = discover_ingest_units(self.root, [])
        self.assertGreaterEqual(len(found), 6)
        for unit in found:
            with self.subTest(rel=unit.rel_path):
                self.assertEqual(find_ingest_unit_under(self.root, [], unit.rel_path), unit)
                self.assertEqual(find_ingest_unit_under(self.root, [], unit.rel_path).source, unit.source)

    def test_unknown_or_hidden_keys_find_nothing(self):
        for rel in ("Torrent/CD1", ".partial.m4b", ".incomplete", "Gone", "", ".."):
            with self.subTest(rel=rel):
                self.assertIsNone(find_ingest_unit_under(self.root, [], rel))
        self.assertIsNone(find_ingest_unit_under(Path(self.tmp.name) / "missing", [], "Torrent"))


class ScopedFindReadsOneCornerTests(unittest.TestCase):
    """The perf half of the finding: a lookup reads the book's own corner, never the rest."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "Lib"
        audio(self.root / "Author" / "Book" / "01.mp3")
        for i in range(30):
            audio(self.root / "Other" / f"Book {i}" / "01.mp3")
        self.other = os.path.abspath(self.root / "Other")

    def tearDown(self):
        self.tmp.cleanup()

    def test_find_unit_reads_no_other_author(self):
        recorder = Recorder()
        with mock.patch.object(units, "audio_listing", recorder), \
                mock.patch.object(units, "discover", side_effect=AssertionError("walked the library")):
            unit = find_unit(self.root, [], "Author/Book")
        self.assertEqual(unit.rel_path, "Author/Book")
        self.assertFalse([d for d in recorder.dirs if d.startswith(self.other)], recorder.dirs)
        self.assertLessEqual(len(recorder.dirs), 3, recorder.dirs)


class ManualActionDoesNotWalkTheLibraryTests(QueueDepthCase):
    """Through the real HTTP handler: an action the full waiting list refuses never walked the library."""

    def setUp(self):
        super().setUp()
        for i in range(20):
            audio(self.lib / "Other" / f"Book {i}" / "01.mp3")
        self.other = os.path.abspath(self.lib / "Other")

    def test_a_refused_action_reads_only_its_own_book(self):
        web.MANUAL_QUEUE.configure(capacity=0)
        self.assertEqual(self.act("Book00")[0], 200)  # takes the one slot
        recorder = Recorder()
        walks = []
        real_discover = units.discover

        def discover(root, ignore):
            walks.append(str(root))
            return real_discover(root, ignore)

        with mock.patch.object(units, "audio_listing", recorder), \
                mock.patch.object(units, "discover", discover):
            status, body = self.act("Book01")
        self.assertEqual(status, 429, body)
        self.assertEqual(walks, [], "the request thread walked the library")
        self.assertFalse([d for d in recorder.dirs if d.startswith(self.other)], recorder.dirs)
        self.assertNotIn("Author/Book01", CONTROL.queue_snapshot()["units"])

    def test_an_admitted_action_still_gets_the_same_unit(self):
        self.assertEqual(self.act("Book03")[0], 200)
        self.gate.set()
        self.assertTrue(wait_for(lambda: self.started == ["Author/Book03"]), self.started)


if __name__ == "__main__":
    unittest.main()

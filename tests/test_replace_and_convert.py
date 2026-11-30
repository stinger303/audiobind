"""Replace and convert: move the existing file aside, encode, then keep or put it back.

A book whose output path already holds a file Audiobind cannot prove it wrote is refused - correctly,
that is the data-safety rule. This is the escape hatch the owner asked for: he decided the old file is
not what he wants, so it is moved aside (never deleted up front), a fresh encode runs, and the old file
is discarded only after a new one has landed. A failed conversion leaves the library exactly as it was.
"""

import pathlib
import tempfile
import unittest

from audiobind import web
from audiobind.state import UnitState


def book(output: str, note: str = "") -> UnitState:
    return UnitState(path="Zusak/The Book Thief", status="review", title="The Book Thief",
                     author="Markus Zusak", confidence="LOW", asin="B002V00YSK", output=output,
                     note=note)


class StageTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.folder = pathlib.Path(self.dir.name) / "Markus Zusak" / "The Book Thief"
        self.folder.mkdir(parents=True)
        self.m4b = self.folder / "The Book Thief.m4b"
        self.m4b.write_bytes(b"x" * 1024)

    def tearDown(self):
        self.dir.cleanup()

    def test_the_existing_file_is_moved_aside_not_deleted(self):
        moved = web.stage_replacement(book(str(self.m4b)))
        self.assertEqual(len(moved), 1)
        self.assertFalse(self.m4b.exists())
        aside = moved[0][1]
        self.assertTrue(aside.exists())
        self.assertIn(".replaced-", aside.name)

    def test_a_folder_with_no_audio_moves_nothing(self):
        self.m4b.unlink()
        (self.folder / "notes.txt").write_text("nothing to do")
        self.assertEqual(web.stage_replacement(book(str(self.m4b))), [])

    def test_a_folder_that_is_not_there_is_not_an_error(self):
        self.assertEqual(web.stage_replacement(book("/nowhere/at/all/Book.m4b")), [])

    def test_a_new_file_landing_discards_the_old_one(self):
        moved = web.stage_replacement(book(str(self.m4b)))
        self.m4b.write_bytes(b"y" * 2048)  # the fresh encode
        self.assertEqual(web.settle_replacement(moved), "replaced")
        self.assertTrue(self.m4b.exists())
        self.assertFalse(moved[0][1].exists())

    def test_a_failed_conversion_puts_the_old_file_back(self):
        moved = web.stage_replacement(book(str(self.m4b)))
        self.assertEqual(web.settle_replacement(moved), "restored")
        self.assertTrue(self.m4b.exists())
        self.assertEqual(self.m4b.stat().st_size, 1024)
        self.assertFalse(moved[0][1].exists())

    def test_two_successful_replaces_leave_no_copies_behind(self):
        for size in (2048, 4096):
            moved = web.stage_replacement(book(str(self.m4b)))
            self.m4b.write_bytes(b"y" * size)  # the fresh encode lands
            self.assertEqual(web.settle_replacement(moved), "replaced")
        leftovers = [p.name for p in self.folder.iterdir() if ".replaced-" in p.name]
        self.assertEqual(leftovers, [], "a replaced file must not accumulate aside copies")
        self.assertEqual(self.m4b.stat().st_size, 4096)


class ButtonTests(unittest.TestCase):
    def page(self, note: str) -> str:
        state_dir = tempfile.TemporaryDirectory()
        self.addCleanup(state_dir.cleanup)
        from audiobind.state import State
        state = State(pathlib.Path(state_dir.name))
        self.addCleanup(state.close)
        state.save(book("/output/Markus Zusak/The Book Thief/The Book Thief.m4b", note=note))
        return web.render(state)

    def test_the_action_appears_only_for_an_output_collision(self):
        refusal = self.page("Output collision: The Book Thief.m4b already exists, but Audiobind "
                            "cannot verify that it belongs to this book and edition (B002V00YSK).")
        self.assertIn("Replace and convert", refusal)
        self.assertIn("abUnitAction(this,'replace')", refusal)

        other = self.page("matched on title alone")
        self.assertNotIn("Replace and convert", other)

    def test_the_confirm_is_one_sentence_per_fact(self):
        script = web.SCRIPT
        start = script.index("action === 'replace'")
        block = script[start:script.index("action === 'recheck'", start)]
        self.assertIn("moved aside first, not deleted", block)
        self.assertIn("goes back where it was", block)
        self.assertIn("dataset.replaceFolder", block)

    def test_the_server_accepts_the_action(self):
        source = (pathlib.Path(web.__file__).parent / "web.py").read_text()
        self.assertIn('"set_asin", "replace"', source)
        self.assertIn('stage_replacement(unit) if action == "replace"', source)


if __name__ == "__main__":
    unittest.main()

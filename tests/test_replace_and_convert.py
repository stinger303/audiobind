"""Replace and convert: the files in the way are renamed aside, then the collision is judged again.

A book whose output path already holds a file Audiobind cannot prove it wrote is refused - that guard
is the reason a carried-over library never gets silently destroyed. Two things had to be true for the
escape hatch to be honest:

- the staging happens where the destinations are actually known (the pipeline's own paths), because a
  review row that never published records no output path at all - the first attempt read the row's
  ``output`` field and silently staged nothing;
- nothing is deleted up front. Each blocking file keeps its bytes under ``.bak-<stamp>``, the same
  convention Convert anyway already uses, so a failed encode leaves the library recoverable.
"""

import pathlib
import tempfile
import unittest

from audiobind import pipeline, web
from audiobind.state import UnitState


def book(note: str = "", output: str = "") -> UnitState:
    return UnitState(path="Child/Better Off Dead", status="review", title="Better Off Dead",
                     author="Lee Child", confidence="LOW", asin="0593452747", output=output,
                     note=note)


COLLISION = ("Output collision: Better Off Dead.m4b already exists, but Audiobind cannot verify that "
             "it belongs to this book and edition (0593452747). Review the existing file before trying "
             "again.")


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.folder = pathlib.Path(self.dir.name) / "Lee Child" / "26 - Better Off Dead"
        self.folder.mkdir(parents=True)
        self.m4b = self.folder / "Better Off Dead.m4b"
        self.m4b.write_bytes(b"x" * 512)
        self.cover = self.folder / "cover.jpg"
        self.cover.write_bytes(b"c")

    def tearDown(self):
        self.dir.cleanup()

    def stage(self):
        return pipeline._stage_collisions([self.m4b], self.m4b)

    def test_the_file_in_the_way_is_moved_aside_with_its_bytes_intact(self):
        moved = self.stage()
        originals = [original for original, _aside in moved]
        self.assertIn(self.m4b, originals)
        self.assertFalse(self.m4b.exists())
        aside = dict(moved)[self.m4b]
        self.assertTrue(aside.exists())
        self.assertIn(".bak-", aside.name)
        self.assertEqual(aside.read_bytes(), b"x" * 512)

    def test_the_sidecars_go_too(self):
        moved = self.stage()
        self.assertEqual(sorted(original.name for original, _aside in moved),
                         ["Better Off Dead.m4b", "cover.jpg"])

    def test_nothing_to_move_is_not_an_error(self):
        self.m4b.unlink()
        self.cover.unlink()
        self.assertEqual(self.stage(), [])

    def test_a_second_attempt_does_not_overwrite_the_first_backup(self):
        self.stage()
        self.m4b.write_bytes(b"y")
        self.assertTrue(self.stage())
        backups = [p.name for p in self.folder.iterdir() if ".bak-" in p.name]
        self.assertGreaterEqual(len(backups), 2, backups)
        self.assertEqual(len(set(backups)), len(backups), "a backup name must never be reused")


class WiringTests(unittest.TestCase):
    def test_replace_travels_from_the_request_to_the_collision_gate(self):
        web_source = (pathlib.Path(web.__file__).parent / "web.py").read_text()
        self.assertIn('"set_asin", "replace"', web_source)
        self.assertIn('replace=action == "replace"', web_source)
        pipeline_source = pathlib.Path(pipeline.__file__).read_text()
        for needle in ("replace: bool = False",
                       "state: State, replace: bool = False",
                       "_convert_unit(audit, log, cancelled, heartbeat, reencode, at, state, replace)"):
            self.assertIn(needle, pipeline_source)

    def test_every_hop_of_the_chain_forwards_the_flag(self):
        """The first attempt threaded the flag through three signatures and stopped one call short:
        process_unit called convert_unit without it, so the gate never saw it and the action was a
        no-op that still reported a collision. Check the CALL, not just the signatures."""
        source = pathlib.Path(pipeline.__file__).read_text()
        after_call = source.split("result = convert_unit(", 1)[1]
        call = after_call.split("if result is None", 1)[0]
        self.assertIn("replace=replace", call, "the audit step must pass the flag to convert_unit")
        # process_unit is a thin wrapper around _process_unit, and the nested convert() lives in the
        # inner one: a flag that stops at the wrapper is a NameError at the first real click
        self.assertIn("replace: bool = False) -> Audit:", source)
        self.assertIn("_process_unit(state, unit, log, force, manual, reencode, claims, replace)", source)

    def test_the_gate_stages_only_when_asked_then_judges_again(self):
        source = pathlib.Path(pipeline.__file__).read_text()
        self.assertIn("if audit.output_collision and replace:", source)
        after = source.split("if audit.output_collision and replace:", 1)[1][:900]
        self.assertIn("_stage_collisions(", after)
        self.assertIn("_output_collision(", after)

    def test_a_refusal_without_replace_still_refuses(self):
        source = pathlib.Path(pipeline.__file__).read_text()
        self.assertIn("        if audit.output_collision:\n            return None", source)


class ButtonTests(unittest.TestCase):
    def page(self, note: str) -> str:
        state_dir = tempfile.TemporaryDirectory()
        self.addCleanup(state_dir.cleanup)
        from audiobind.state import State
        state = State(pathlib.Path(state_dir.name))
        self.addCleanup(state.close)
        state.save(book(note=note))
        return web.render(state)

    def test_the_action_appears_only_for_an_output_collision(self):
        self.assertIn("Replace and convert", self.page(COLLISION))
        self.assertNotIn("Replace and convert", self.page("matched on title alone"))

    def test_the_confirm_says_what_happens_to_the_old_file(self):
        block = web.SCRIPT.split("action === 'replace'", 1)[1].split("action === 'recheck'", 1)[0]
        self.assertIn("nothing is deleted", block)
        self.assertIn(".bak-", block)
        self.assertIn("put back under its own name", block)

    def test_the_run_puts_the_old_file_back_when_nothing_was_published(self):
        source = (pathlib.Path(web.__file__).parent / "web.py").read_text()
        self.assertIn("pipeline_mod.settle_replacement(audit, _log)", source)
        pipeline_source = pathlib.Path(pipeline.__file__).read_text()
        self.assertIn("aside.rename(original)", pipeline_source)


if __name__ == "__main__":
    unittest.main()

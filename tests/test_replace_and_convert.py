"""Replace and convert: approve the file in the way, never move it before the new one exists.

The first two attempts renamed the blocking file aside before encoding. That looked safe - the bytes
were still there - but it opened a window: while the encode ran, the book had no audio under its own
name, and anything that killed the process (the VPN guard recreates Gluetun, and this container shares
its netns, so an encode dies with it) left the book looking broken.

So the approval does not touch the filesystem. Publication already backs every existing destination up
to ``<name>.bak-<stamp>`` and swaps the new file in under a sealed plan with recovery, so an approved
replace simply stops the ownership refusal from stopping that step. The old file is in place until the
new one is ready, in one motion.

What must never be approved away: a quarantined folder, which is Audiobind's own interrupted write, not
a stranger's file.
"""

import pathlib
import tempfile
import unittest

from audiobind import pipeline, web

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.state import State, UnitState


def book(note: str = "", output: str = "") -> UnitState:
    return UnitState(path="Child/Better Off Dead", status="review", title="Better Off Dead",
                     author="Lee Child", confidence="LOW", asin="0593452747", output=output,
                     note=note)


COLLISION = ("Output collision: Better Off Dead.m4b already exists, but Audiobind cannot verify that "
             "it belongs to this book and edition (0593452747). Review the existing file before trying "
             "again.")

SOURCE = pathlib.Path(pipeline.__file__).read_text()


class NoEarlyMoveTests(unittest.TestCase):
    def test_nothing_is_renamed_before_the_encode(self):
        """The staging helpers are gone; a rename before publication is the defect this replaces."""
        self.assertNotIn("_stage_collisions", SOURCE)
        self.assertNotIn("settle_replacement", SOURCE)
        self.assertNotIn("audit.replaced", SOURCE)

    def test_the_approval_is_a_flag_not_a_move(self):
        self.assertIn("audit.replace_approved = True", SOURCE)
        line = next(l for l in SOURCE.splitlines() if "audit.replace_approved = True" in l)
        self.assertNotIn("rename", line)

    def test_the_backup_still_happens_at_publication(self):
        self.assertIn("backups = {str(path): str(_backup_path(path, stamp))", SOURCE)
        # and the swap back into place is what makes an approved replace reversible
        self.assertIn("os.rename(name, backup)", SOURCE)


class GateTests(unittest.TestCase):
    def test_an_unapproved_collision_still_refuses(self):
        self.assertIn("        if audit.output_collision and not audit.replace_approved:\n            return None",
                      SOURCE)

    def test_the_second_look_before_publishing_honours_the_approval(self):
        block = SOURCE.split("audit.output_collision = _output_collision(state, audit, destinations.values(), before)", 1)[1]
        self.assertIn("if audit.output_collision and not audit.replace_approved", block[:200])

    def test_a_quarantine_cannot_be_approved_away(self):
        self.assertIn("def _quarantined(audit: Audit) -> bool:", SOURCE)
        self.assertIn("and not _quarantined(audit)", SOURCE)

    def test_the_approved_replace_clears_the_message_so_the_run_continues(self):
        self.assertIn('audit.output_collision = ""', SOURCE)


class WiringTests(unittest.TestCase):
    def test_replace_travels_from_the_request_to_the_gate(self):
        web_source = (pathlib.Path(web.__file__).parent / "web.py").read_text()
        for needle in ('"set_asin", "replace"', 'replace=action == "replace"',
                       "reencode=reencode, replace=replace)"):
            self.assertIn(needle, web_source)
        for needle in ("replace: bool = False",
                       "state: State, replace: bool = False",
                       "claims: provenance.Claims | None = None, replace: bool = False) -> Audit:",
                       "_process_unit(state, unit, log, force, manual, reencode, claims, replace)",
                       "_convert_unit(audit, log, cancelled, heartbeat, reencode, at, state, replace)",
                       "replace=replace)"):
            self.assertIn(needle, SOURCE)

    def test_the_audit_step_passes_it_to_convert_unit(self):
        after_call = SOURCE.split("result = convert_unit(", 1)[1]
        self.assertIn("replace=replace", after_call.split("if result is None", 1)[0])


class ButtonTests(unittest.TestCase):
    def page(self, note: str) -> str:
        state_dir = tempfile.TemporaryDirectory()
        self.addCleanup(state_dir.cleanup)
        state = State(pathlib.Path(state_dir.name))
        self.addCleanup(state.close)
        state.save(book(note=note))
        return render_with_details(state)

    def test_the_action_appears_only_for_an_output_collision(self):
        self.assertIn("Replace and convert", self.page(COLLISION))
        self.assertNotIn("Replace and convert", self.page("matched on title alone"))

    def test_the_confirm_names_the_file_never_a_bare_dot(self):
        page = self.page(COLLISION)
        self.assertIn('data-replace-file="Better Off Dead.m4b"', page)
        self.assertIn('data-replace-folder=""', page, "a review row has no output path to show")
        self.assertNotIn('data-replace-folder="."', page)

    def test_the_confirm_promises_the_swap_at_publication(self):
        block = web.SCRIPT.split("action === 'replace'", 1)[1].split("action === 'recheck'", 1)[0]
        self.assertIn("is replaced only once the new file is finished", block)
        self.assertIn("stays exactly where", block)
        self.assertIn("nothing is moved before the encode", block)
        self.assertNotIn("is renamed beside itself", block)


if __name__ == "__main__":
    unittest.main()

"""AB-CLAIM-RACE-PROD: a duplicate delete of the same book is answered as done, not as an error.

/api/unit writes the delete's response while the ``unit_writer`` and its ``ExitStack`` are still
open, and releases the ``begin_delete`` claim in a ``finally`` after the response is on the wire.
A second delete that arrives in that window used to get 409 "this book is already being deleted";
one that arrives after the first finished used to get 404 "That book is no longer here". Both are
the same request and the book is gone, which is what was asked for.

These cases talk to the real threaded server and deliberately do **not** call ``settle()`` between
the two requests: ``LiveServerCase.request`` waits out the handler after every response, and that
wait is exactly what hides the window. The "still unwinding" case holds the first handler inside
``CONTROL.end_delete`` (its claim still taken, its response already read) so the window is
deterministic rather than a timing lottery. Production locking is not touched.
"""

import dataclasses
import json
import threading
import urllib.error
import urllib.request
from unittest import mock

from audiobind import control as control_mod
from audiobind import pipeline, web
from audiobind.control import CONTROL
from audiobind.probe import Probe
from audiobind.state import State
from audiobind.units import find_unit
from tests.live import LiveServerCase

BOOK = "Author/Book"
NOT_HERE = "That book is no longer here - it may have been deleted in another tab. Reload the page."
#: the keys a successful single delete answered with before this pass (no output, no ingest)
SINGLE_DELETE_KEYS = {
    "ok", "deleted", "source_removed", "source_kind", "source_kept", "source_kept_reason",
    "output", "output_kept_reason",
}


class ClaimRaceProdTests(LiveServerCase):
    def audited_book(self, rel=BOOK):
        source = self.lib / rel / "01.mp3"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"original")
        unit = find_unit(self.lib, [], rel)
        with mock.patch.object(pipeline, "probe", return_value=Probe()), mock.patch.object(
            pipeline.matching, "match_unit", return_value=pipeline.matching.Match()
        ):
            pipeline.record(self.state, pipeline.audit_unit(unit), "review")
        return source

    def wire(self, payload):
        """POST /api/unit and read the response off the wire - no settle(): the handler that served
        it may still be unwinding when this returns."""
        req = urllib.request.Request(self.base + "/api/unit", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read() or b"{}")
            finally:
                exc.close()

    def delete(self, rel=BOOK):
        return self.wire({"action": "delete", "path": rel, "confirm": True})

    def held_release(self):
        """Patch CONTROL.end_delete so the first handler stops just before releasing its claim.

        Returns (patcher, release event, released event). The claim stays taken until ``release``
        is set; ``released`` is set once the real end_delete has run."""
        release, released = threading.Event(), threading.Event()
        real = CONTROL.end_delete

        def end_delete(rel):
            try:
                release.wait(10)
                real(rel)
            finally:
                released.set()

        return mock.patch.object(CONTROL, "end_delete", side_effect=end_delete), release, released

    def disk(self):
        return sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*")
                      if not p.is_relative_to(self.root / "state"))

    def rows(self):
        return [dataclasses.asdict(unit) for unit in self.state.all()]

    # ------------------------------------------------------------------ the two duplicates
    def test_second_delete_while_first_unwinds_is_200_already_deleting(self):
        self.audited_book()
        patcher, release, released = self.held_release()
        with patcher:
            first = self.delete()
            try:
                self.assertTrue(CONTROL.deleting(BOOK), "the first delete's claim should still be held")
                second = self.delete()  # back to back, no settle()
            finally:
                release.set()
            self.assertTrue(released.wait(10))
        self.assertEqual(first[0], 200, first)
        self.assertNotIn("already", first[1])
        self.assertEqual(second, (200, {"ok": True, "already": "deleting"}))

    def test_second_delete_after_first_finished_is_200_already_gone(self):
        self.audited_book()
        released = threading.Event()
        real = CONTROL.end_delete

        def end_delete(rel):
            try:
                real(rel)
            finally:
                released.set()

        with mock.patch.object(CONTROL, "end_delete", side_effect=end_delete):
            first = self.delete()
            self.assertTrue(released.wait(10))  # the first has released its claim; no settle()
            second = self.delete()
        self.assertEqual(first[0], 200, first)
        self.assertEqual(second, (200, {"ok": True, "already": "gone"}))

    def test_duplicate_delete_has_no_second_side_effect(self):
        source = self.audited_book()
        moves, deletes = [], []
        real_move, real_delete = web.move_aside, State.delete

        def move_aside(paths, journal):
            moves.append(list(paths))
            return real_move(paths, journal)

        def state_delete(state, path, **kw):
            deletes.append(path)
            return real_delete(state, path, **kw)

        patcher, release, released = self.held_release()
        with self.assertNoLogs("audiobind", level="ERROR"), \
                mock.patch.object(web, "move_aside", side_effect=move_aside), \
                mock.patch.object(State, "delete", autospec=True, side_effect=state_delete), patcher:
            first = self.delete()
            try:
                during = self.delete()
            finally:
                release.set()
            self.assertTrue(released.wait(10))
            after = self.delete()
            self.settle()
        self.assertEqual(first[0], 200, first)
        self.assertTrue(first[1]["source_removed"], first)
        self.assertEqual(during, (200, {"ok": True, "already": "deleting"}))
        self.assertEqual(after, (200, {"ok": True, "already": "gone"}))
        self.assertEqual(moves, [[source.parent]], "the source folder was moved aside more than once")
        self.assertEqual(deletes, [BOOK], "the book was removed from the database more than once")
        self.assertFalse(source.parent.exists())
        self.assertIsNone(self.state.get(BOOK))

    # ------------------------------------------------------------------ refusals that stay refusals
    def test_encoding_book_is_still_refused(self):
        source = self.audited_book()
        CONTROL.current_unit = BOOK
        try:
            status, body = self.delete()
        finally:
            CONTROL.end_unit()
        self.assertEqual((status, body), (409, {"error": "cannot delete a book that is currently encoding"}))
        self.assertTrue(source.exists())
        self.assertIsNotNone(self.state.get(BOOK))

    def test_queued_book_is_still_refused(self):
        source = self.audited_book()
        CONTROL.enqueue(BOOK)
        try:
            status, body = self.delete()
        finally:
            CONTROL.dequeue(BOOK)
        self.assertEqual((status, body),
                         (409, {"error": "this book is being checked or waiting for a manual action"}))
        self.assertTrue(source.exists())
        self.assertIsNotNone(self.state.get(BOOK))

    def test_auditing_book_is_still_refused(self):
        source = self.audited_book()
        self.assertTrue(CONTROL.begin_audit(BOOK))
        try:
            status, body = self.delete()
        finally:
            CONTROL.end_audit(BOOK)
        self.assertEqual((status, body),
                         (409, {"error": "this book is being checked or waiting for a manual action"}))
        self.assertTrue(source.exists())
        self.assertIsNotNone(self.state.get(BOOK))

    # ------------------------------------------------------------------ never there / ordinary
    def test_never_there_path_is_200_already_gone_and_changes_nothing(self):
        self.audited_book()  # another book, so "changes nothing" has something to change
        disk, rows = self.disk(), self.rows()
        status, body = self.delete("Nobody/Nothing")
        self.settle()
        self.assertEqual((status, body), (200, {"ok": True, "already": "gone"}))
        self.assertEqual(self.disk(), disk)
        self.assertEqual(self.rows(), rows)
        self.assertEqual(CONTROL.claims(), {"deleting": [], "auditing": []})

    def test_ordinary_single_delete_keeps_its_body_shape(self):
        source = self.audited_book()
        status, body = self.delete()
        self.assertEqual(status, 200, body)
        self.assertEqual(set(body), SINGLE_DELETE_KEYS)
        self.assertNotIn("already", body)
        self.assertIs(body["ok"], True)
        self.assertEqual(body["deleted"], BOOK)
        self.assertFalse(source.parent.exists())

    def test_row_gone_after_recovery_reread_is_200_already_gone(self):
        """The delete branch's second ``unit_state is None`` (the re-read under the publication
        lock, after journal recovery) is the same "already gone" case as the first."""
        source = self.audited_book()
        real = pipeline._recover_publications

        def recover(state):
            result = real(state)
            State.delete(state, BOOK)  # someone else finished this book meanwhile
            return result

        with mock.patch.object(pipeline, "_recover_publications", side_effect=recover):
            status, body = self.delete()
        self.assertEqual((status, body), (200, {"ok": True, "already": "gone"}))
        self.assertTrue(source.exists(), "nothing on disk is removed for a book that is already gone")

    # ------------------------------------------------------------------ other actions keep their 404
    def test_new_responses_never_appear_for_a_non_delete_action(self):
        for action in ("describe", "recheck", "retry", "force", "set_asin"):
            with self.subTest(action=action):
                status, body = self.wire({"action": action, "path": "Nobody/Nothing", "asin": "B000000000"})
                self.settle()
                self.assertEqual(status, 404, body)
                self.assertEqual(body, {"error": NOT_HERE})
                self.assertNotIn("already", body)

    def test_constant_names_the_duplicate_refusal(self):
        self.assertEqual(control_mod.DELETE_IN_FLIGHT, "this book is already being deleted")
        ctl = control_mod.Control()
        self.assertEqual(ctl.begin_delete(BOOK), "")
        self.assertIs(ctl.begin_delete(BOOK), control_mod.DELETE_IN_FLIGHT)
        ctl.end_delete(BOOK)
        self.assertEqual(ctl.begin_delete(BOOK), "")

"""2026-12-27-core-3: a Resume made while Stop is killing ffmpeg must not turn the stop into a failure.

Stop sets the flag and terminates ffmpeg; Resume clears the flag. When Resume landed before the
encoder looked, the encoder saw ``stop_requested`` False, then a process ended by SIGTERM, and raised
"ffmpeg was killed by SIGTERM". The pipeline recorded that as ``failed`` - and the scan Resume asks
for skips failed books, so the operator's Stop became a permanent failure.

The cancellation is now recorded on the running attempt, before its process is terminated, and kept
until that attempt ends (Control.end_unit).
"""

import pathlib
import threading
import unittest
from unittest import mock

from audiobind import encode
from audiobind.control import CONTROL, Control, Stopped
from audiobind.prefetch import DECIDED
from tests import test_d1_data_safety as d1
from tests.test_encode_correctness import EncodeHarness, FakeProc


class AttemptCancellationTests(unittest.TestCase):
    """The record on a private Control."""

    def test_a_stop_during_an_attempt_outlives_a_resume_until_the_attempt_ends(self):
        control = Control()
        control.begin_unit("A/B")
        control.stop()
        control.resume()
        self.assertFalse(control.paused)
        self.assertTrue(control.stop_requested, "Resume erased the Stop of the attempt it killed")
        control.end_unit()
        self.assertFalse(control.stop_requested, "the record outlived its attempt")

    def test_the_record_is_taken_before_the_process_is_terminated(self):
        control = Control()
        seen = []
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.terminate.side_effect = lambda: (control.resume(), seen.append(control.stop_requested))
        control.begin_unit("A/B")
        control.attach_process(proc)
        control.stop()
        self.assertEqual(seen, [True])
        self.assertTrue(control.stop_requested)

    def test_a_stop_and_resume_between_attempts_do_not_cancel_the_next_one(self):
        control = Control()
        control.stop()
        control.resume()
        control.begin_unit("A/B")
        self.assertFalse(control.stop_requested)

    def test_a_new_attempt_starts_without_the_previous_ones_record(self):
        control = Control()
        control.begin_unit("A/B")
        control.stop()
        control.resume()
        control.begin_unit("C/D")  # no end_unit in between: still a fresh attempt
        self.assertFalse(control.stop_requested)


class KilledProc(FakeProc):
    """ffmpeg terminated by the Stop: it exits on SIGTERM."""

    def terminate(self):
        pass

    def kill(self):
        pass


class EncoderSeesTheStopAfterAResume(EncodeHarness):
    """The real encoder: Stop kills ffmpeg, Resume lands before the encoder checks the flag."""

    def setUp(self):
        super().setUp()
        self.addCleanup(CONTROL.clear_stop)
        self.addCleanup(CONTROL.resume)
        self.addCleanup(CONTROL.end_unit)
        CONTROL.begin_unit("Author/Book")

    def test_a_resume_during_termination_still_raises_stopped_not_a_signal_failure(self):
        def popen(cmd, **kw):
            pathlib.Path(cmd[-1]).write_bytes(b"audio")
            proc = KilledProc(returncode=-15)
            real_wait = proc.wait

            def wait(timeout=None):
                CONTROL.stop()    # the operator's Stop terminates ffmpeg ...
                CONTROL.resume()  # ... and Resume arrives before the encoder looks
                return real_wait(timeout)

            proc.wait = wait
            return proc

        with self.assertRaises(Stopped):
            self.run_encode(popen=popen)


class PipelineRecordsTheStopNotAFailure(d1.PublishCase):
    """convert_unit's attempt bracket: Stop + Resume while ffmpeg runs leaves the book retryable."""

    def setUp(self):
        super().setUp()
        for name in ("_stop", "_paused", "_scan"):
            patcher = mock.patch.object(CONTROL, name, threading.Event())
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(CONTROL.clear_stop)

    def fake_encode(self, unit, match, book, work_dir, out_path, **kw):
        self.encode_calls.append(kw["fmt"])
        CONTROL.change_stop(self.state)            # Stop terminates the running ffmpeg ...
        CONTROL.change_paused(self.state, False)   # ... and Resume lands before the encoder looks
        # what _encode does once its ffmpeg has exited on the Stop's SIGTERM
        if CONTROL.stop_requested:
            raise Stopped("stopped by operator")
        raise RuntimeError(encode._signalled(encode.killed_by_signal(-15), "encoding"))

    def test_the_book_is_interrupted_and_retried_not_failed(self):
        self.run_process(d1.KEY, "new", force=True, manual=True)
        row = self.state.get(d1.KEY)
        self.assertEqual(row.status, "interrupted", row.note)
        self.assertNotIn(row.status, DECIDED, "the scan Resume requested would skip this book")
        self.assertFalse(CONTROL.paused, "the Resume must still win over the old Stop's hold")
        self.assertFalse(CONTROL.stop_requested, "the record outlived its attempt")


if __name__ == "__main__":
    unittest.main()

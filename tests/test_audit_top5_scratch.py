"""AUDIT-TOP5-2: a killed encode's scratch is reclaimed at start; a live one never is."""

import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from audiobind import daemon, encode
from audiobind.control import CONTROL

OLD = time.time() - 3600


class StaleAttemptReclaim(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = pathlib.Path(self.tmp.name) / "work"
        self.work.mkdir()

    def attempt(self, name: str, *, owner: bool = True, age: float | None = None) -> pathlib.Path:
        """A hand-made attempt dir, as a hard-killed run leaves it (owner file present, unlocked)."""
        path = self.work / f"attempt-{name}"
        (path / "m4b").mkdir(parents=True)
        (path / "m4b" / "book.m4b").write_bytes(b"half an encode")
        if owner:
            (path / "attempt.owner").touch()
        when = OLD if age is None else time.time() - age
        os.utime(path, (when, when))
        return path

    def test_an_unlocked_attempt_is_reclaimed(self):
        killed = self.attempt("deadbeef")
        unowned = self.attempt("0ld0ld", owner=False)  # from before owner files existed
        self.assertEqual(encode.reclaim_stale_attempts(self.work), sorted([killed, unowned]))
        self.assertFalse(killed.exists())
        self.assertFalse(unowned.exists())

    def test_a_young_unowned_attempt_is_left_alone(self):
        young = self.attempt("cafe", owner=False, age=1.0)  # being claimed this very moment
        self.assertEqual(encode.reclaim_stale_attempts(self.work), [])
        self.assertTrue(young.exists())

    def test_an_attempt_locked_by_another_process_survives(self):
        held = self.attempt("c0ffee00")
        locker = subprocess.Popen(
            [sys.executable, "-I", "-c",
             "import fcntl, os, sys\n"
             "fd = os.open(sys.argv[1], os.O_RDWR)\n"
             "fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
             "print('locked', flush=True)\n"
             "sys.stdin.read()\n",
             str(held / "attempt.owner")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        self.addCleanup(locker.wait, 10)
        self.addCleanup(locker.stdin.close)
        self.assertEqual(locker.stdout.readline().strip(), "locked")
        stale = self.attempt("deadbeef")
        self.assertEqual(encode.reclaim_stale_attempts(self.work), [stale])
        self.assertTrue((held / "m4b" / "book.m4b").exists())

    def test_a_claimed_attempt_is_locked_not_just_listed(self):
        live = self.work / "attempt-11ve"
        encode.claim_attempt(live)
        self.addCleanup(encode.release_attempt, live)
        os.utime(live, (OLD, OLD))
        self.assertEqual(sorted(p.name for p in live.iterdir()), ["attempt.owner"])
        # hide it from this process's own claim list: only the flock itself protects it now,
        # exactly as it protects a live attempt of a concurrent CLI process
        fd = encode._ATTEMPT_CLAIMS.pop(str(live))
        try:
            self.assertEqual(encode.reclaim_stale_attempts(self.work), [])
        finally:
            encode._ATTEMPT_CLAIMS[str(live)] = fd
        self.assertTrue(live.exists())

    def test_release_removes_the_attempt(self):
        live = self.work / "attempt-done"
        encode.claim_attempt(live)
        encode.release_attempt(live)
        self.assertFalse(live.exists())
        encode.release_attempt(live)  # safe twice

    def test_a_missing_work_root_is_nothing_to_reclaim(self):
        self.assertEqual(encode.reclaim_stale_attempts(self.work / "nowhere"), [])


class SigtermRunsTheFinallyBlocks(unittest.TestCase):
    def setUp(self):
        saved = signal.getsignal(signal.SIGTERM)
        self.addCleanup(signal.signal, signal.SIGTERM, saved)

    def test_the_handler_is_installed_and_raises_systemexit(self):
        daemon.install_sigterm()
        handler = signal.getsignal(signal.SIGTERM)
        self.assertIs(handler, daemon._on_sigterm)
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)
        with mock.patch.object(CONTROL, "stop") as stop, self.assertRaises(SystemExit) as raised:
            handler(signal.SIGTERM, None)
        stop.assert_called_once_with()  # the running ffmpeg is killed through CONTROL
        self.assertEqual(raised.exception.code, 0)

    def test_run_installs_it_before_anything_else(self):
        with mock.patch.object(daemon, "install_sigterm", side_effect=RuntimeError("stop")) as install, \
                mock.patch.object(daemon, "State") as state:
            with self.assertRaises(RuntimeError):
                daemon.run()
        install.assert_called_once_with()
        state.assert_not_called()

    def test_run_reclaims_stale_attempts_at_start(self):
        with mock.patch.object(daemon, "install_sigterm"), mock.patch.object(daemon, "State"), \
                mock.patch.object(daemon.CONFIG, "ensure_dirs"), \
                mock.patch.object(daemon.encode, "reclaim_stale_attempts",
                                  side_effect=RuntimeError("stop")) as reclaim:
            with self.assertRaises(RuntimeError):
                daemon.run()
        reclaim.assert_called_once_with()

    def test_a_signalled_attempt_still_cleans_its_scratch(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = pathlib.Path(tmp.name) / "attempt-sig"
        daemon.install_sigterm()
        with mock.patch.object(CONTROL, "stop"):
            try:
                encode.claim_attempt(work)
                try:
                    os.kill(os.getpid(), signal.SIGTERM)
                    time.sleep(5)  # the handler interrupts this
                    self.fail("SIGTERM did not interrupt the attempt")
                finally:
                    encode.release_attempt(work)
            except SystemExit:
                pass
        self.assertFalse(work.exists())


if __name__ == "__main__":
    unittest.main()

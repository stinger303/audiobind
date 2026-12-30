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

from audiobind import daemon, encode, pipeline
from audiobind.control import CONTROL

OLD = time.time() - 3600


class StaleAttemptReclaim(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = pathlib.Path(self.tmp.name) / "work"
        self.work.mkdir()

    def attempt(self, name: str, *, owner: bool = True, age: float | None = None) -> pathlib.Path:
        """A hand-made attempt dir, as a hard-killed run leaves it (marked owner file, unlocked).

        ``name`` is padded to the 32 hex digits pipeline.attempt_work_dir gives a real attempt."""
        path = self.work / f"attempt-{name.ljust(32, '0')}"
        (path / "m4b").mkdir(parents=True)
        (path / "m4b" / "book.m4b").write_bytes(b"half an encode")
        if owner:
            (path / "attempt.owner").write_bytes(encode._attempt_marker(path))
        when = OLD if age is None else time.time() - age
        os.utime(path, (when, when))
        return path

    def test_an_unlocked_attempt_is_reclaimed(self):
        killed = self.attempt("deadbeef")
        self.assertEqual(encode.reclaim_stale_attempts(self.work), [killed])
        self.assertFalse(killed.exists())

    def test_the_real_attempt_name_is_a_candidate(self):
        with mock.patch.object(pipeline.CONFIG, "work_dir", self.work):
            real = pipeline.attempt_work_dir()
        self.assertRegex(real.name, encode._ATTEMPT_NAME)
        encode.claim_attempt(real)
        os.close(encode._ATTEMPT_CLAIMS.pop(str(real)))  # as a hard kill leaves it
        os.utime(real, (OLD, OLD))
        self.assertEqual(encode.reclaim_stale_attempts(self.work), [real])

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
        live = self.work / ("attempt-" + "11fe" * 8)  # a real candidate: only the lock protects it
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

    def test_claim_writes_the_marker_for_its_own_directory(self):
        live = self.work / ("attempt-" + "a" * 32)
        encode.claim_attempt(live)
        self.addCleanup(encode.release_attempt, live)
        self.assertEqual((live / "attempt.owner").read_bytes(), encode._attempt_marker(live))

    # 2026-12-29-core-4: a shared work mount's own ``attempt-*`` directories are never deleted

    def old_dir(self, name: str, *files: str) -> pathlib.Path:
        path = self.work / name
        (path / "keep").mkdir(parents=True)
        (path / "keep" / "photo.jpg").write_bytes(b"someone else's data")
        for f in files:
            (path / f).touch()
        os.utime(path, (OLD, OLD))
        return path

    def assertKept(self, *paths):
        self.assertEqual(encode.reclaim_stale_attempts(self.work), [])
        for path in paths:
            self.assertTrue((path / "keep" / "photo.jpg").exists(), path)

    def test_an_unrelated_attempt_archive_is_not_deleted(self):
        self.assertKept(self.old_dir("attempt-archive"), self.old_dir("attempt-2019"))

    def test_an_unrelated_dir_with_an_owner_file_is_not_deleted(self):
        self.assertKept(self.old_dir("attempt-archive", "attempt.owner"))

    def test_an_ownerless_dir_with_contents_is_not_deleted(self):
        # a real attempt name, but nothing proves Audiobind made it (or it predates the marker)
        self.assertKept(self.old_dir("attempt-" + "b" * 32))

    def test_an_unmarked_owner_file_is_not_proof(self):
        empty = self.old_dir("attempt-" + "c" * 32, "attempt.owner")  # v0.26.17 wrote it empty
        foreign = self.old_dir("attempt-" + "d" * 32)
        (foreign / "attempt.owner").write_bytes(encode._attempt_marker(empty))  # names another dir
        self.assertKept(empty, foreign)

    def test_an_owner_symlink_or_directory_is_not_proof(self):
        linked = self.old_dir("attempt-" + "e" * 32)
        target = self.work / "elsewhere"
        target.write_bytes(encode._attempt_marker(linked))
        (linked / "attempt.owner").symlink_to(target)
        dirred = self.old_dir("attempt-" + "f" * 32)
        (dirred / "attempt.owner").mkdir()
        self.assertKept(linked, dirred)

    def test_a_dir_killed_while_claiming_is_reclaimed_without_recursion(self):
        empty = self.work / ("attempt-" + "1" * 32)  # killed between mkdir and the claim
        claiming = self.work / ("attempt-" + "2" * 32)  # killed between the write and the rename
        unmarked = self.work / ("attempt-" + "3" * 32)
        for path in (empty, claiming, unmarked):
            path.mkdir()
        (claiming / ".attempt.owner.4242").write_bytes(encode._attempt_marker(claiming))
        (unmarked / ".attempt.owner.4243").touch()
        for path in (empty, claiming, unmarked):
            os.utime(path, (OLD, OLD))
        self.assertEqual(encode.reclaim_stale_attempts(self.work), [empty, claiming])
        self.assertTrue(unmarked.exists())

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

"""First run, pass 3: pressing Check updates what the empty Library page shows."""

import unittest
from unittest import mock

from audiobind import overview, web

try:
    from test_first_run_checklist import FreshInstall
except ImportError:
    from tests.test_first_run_checklist import FreshInstall


class TestCheckIsBelieved(FreshInstall):
    def setUp(self):
        super().setUp()
        overview.reset_output_probe()
        self.addCleanup(overview.reset_output_probe)

    def spy(self):
        """Count the probe files actually created, whoever asks for them. ``deny`` makes them fail."""
        counter = type("Probes", (), {"call_count": 0, "deny": False})()
        real_open = overview.os.open

        def counting_open(path, *args, **kwargs):
            if overview.PROBE_PREFIX in str(path):
                counter.call_count += 1
                if counter.deny:
                    raise PermissionError(13, "Permission denied")
            return real_open(path, *args, **kwargs)

        patcher = mock.patch.object(overview.os, "open", counting_open)
        patcher.start()
        self.addCleanup(patcher.stop)
        return counter

    def key(self):
        return str(self.out.resolve())

    def test_a_successful_check_replaces_a_remembered_failure(self):
        self.mount()
        overview._probe_memo[self.key()] = (overview.time.monotonic(), False)
        spy = self.spy()
        # the empty page is red until Check runs ...
        self.assertEqual([k for k, _ in self.rows(self.checklist())][1], "ab-bad")
        self.assertEqual(spy.call_count, 0, "the red row came from the memo, no probe")
        # ... then the person presses Check, which is the route's own callable
        self.assertTrue(overview.CHECKS["library"]()["ok"])
        self.assertEqual(spy.call_count, 1)
        page = web.render(self.state)
        self.assertEqual(spy.call_count, 1, "the next page render read the memo and did not probe again")
        rows = self.rows(self.checklist(page))
        self.assertEqual([k for k, _ in rows][:2], ["ab-good", "ab-good"])
        self.assertIn("wrote a test file and removed it again", self.words(rows[1][1]))
        self.assertTrue(overview.first_run_folders()["output"]["ok"])
        self.assertEqual(spy.call_count, 1)

    def test_a_failed_check_replaces_a_remembered_success(self):
        self.mount()
        self.assertTrue(overview.first_run_folders()["output"]["ok"])
        spy = self.spy()
        spy.deny = True
        self.assertFalse(overview.CHECKS["library"]()["ok"])
        self.assertEqual(spy.call_count, 1)
        self.assertFalse(overview.first_run_folders()["output"]["ok"])
        self.assertEqual(spy.call_count, 1, "the page believed the failed Check, no second probe")

    def test_check_stays_unconditional_and_writes_the_memo_in_the_pages_shape(self):
        self.mount()
        spy = self.spy()
        overview.first_run_folders()
        overview.CHECKS["library"]()
        overview.CHECKS["library"]()
        self.assertEqual(spy.call_count, 3, "the page probed once, each press of Check probed itself")
        stamp, ok = overview._probe_memo[self.key()]
        self.assertIs(ok, True)
        self.assertIsInstance(stamp, float)
        self.assertEqual(list(overview._probe_memo), [self.key()])

    def test_the_memo_the_check_writes_gets_the_same_minute(self):
        self.mount()
        spy = self.spy()
        clock = [5000.0]
        with mock.patch.object(overview.time, "monotonic", lambda: clock[0]):
            overview.CHECKS["library"]()
            clock[0] += 59.0
            overview.first_run_folders()
            self.assertEqual(spy.call_count, 1)
            clock[0] += 2.0
            overview.first_run_folders()
            self.assertEqual(spy.call_count, 2)

    def test_a_check_with_nothing_to_probe_does_not_leave_a_memo(self):
        self.mount(lib=True, out=False)
        self.assertFalse(overview.CHECKS["library"]()["ok"])
        self.assertEqual(overview._probe_memo, {})

    def test_the_other_tile_is_untouched(self):
        self.assertIs(overview.CHECKS["incoming"], overview.check_incoming)


if __name__ == "__main__":
    unittest.main()

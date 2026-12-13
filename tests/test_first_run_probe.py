"""First run, pass 2: the output probe does not write on every page load."""

import os
import pathlib
import unittest
from unittest import mock

from audiobind import overview, web
from audiobind.config import CONFIG

try:
    from test_first_run_checklist import FreshInstall
except ImportError:
    from tests.test_first_run_checklist import FreshInstall


class TestOutputProbeOncePerMinute(FreshInstall):
    def setUp(self):
        super().setUp()
        overview.reset_output_probe()
        self.addCleanup(overview.reset_output_probe)

    def probe(self):
        real = overview.check_library
        patcher = mock.patch.object(overview, "check_library", wraps=real)
        spy = patcher.start()
        self.addCleanup(patcher.stop)
        return spy

    def test_two_renders_in_a_row_probe_once(self):
        self.mount()
        spy = self.probe()
        first, second = web.render(self.state), web.render(self.state)
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(self.checklist(first), self.checklist(second))
        self.assertIn("wrote a test file and removed it again", self.words(self.checklist(second)))

    def test_the_guide_step_shares_the_same_answer(self):
        self.mount()
        spy = self.probe()
        web.render(self.state)
        web.render_wizard(self.state, "0")
        self.assertEqual(spy.call_count, 1)

    def test_a_missing_output_folder_is_never_probed(self):
        self.mount(lib=True, out=False)
        spy = self.probe()
        page = web.render(self.state)
        self.assertEqual(spy.call_count, 0)
        self.assertIn("was not found", self.words(self.checklist(page)))

    def test_an_unset_output_folder_is_never_probed(self):
        CONFIG.output_root = pathlib.Path("")
        spy = self.probe()
        self.assertEqual(overview.first_run_folders()["output"]["why"], "unset")
        self.assertEqual(spy.call_count, 0)

    def test_the_answer_is_kept_for_at_least_a_minute_and_then_asked_again(self):
        self.mount()
        spy = self.probe()
        clock = [1000.0]
        with mock.patch.object(overview.time, "monotonic", lambda: clock[0]):
            overview.first_run_folders()
            clock[0] += 59.0
            overview.first_run_folders()
            self.assertEqual(spy.call_count, 1, "59 s later: reused")
            clock[0] += 2.0
            overview.first_run_folders()
            self.assertEqual(spy.call_count, 2, "past the minute: asked again")

    def test_a_different_output_path_is_a_different_answer(self):
        self.mount()
        spy = self.probe()
        overview.first_run_folders()
        other = self.root / "elsewhere"
        other.mkdir()
        CONFIG.output_root = other
        overview.first_run_folders()
        self.assertEqual(spy.call_count, 2)

    def test_a_folder_that_appears_is_seen_at_once_not_after_the_minute(self):
        self.mount(lib=True, out=False)
        spy = self.probe()
        self.assertEqual(overview.first_run_folders()["output"]["why"], "missing")
        self.out.mkdir()
        self.assertTrue(overview.first_run_folders()["output"]["ok"])
        self.assertEqual(spy.call_count, 1)

    def test_the_check_button_keeps_its_unconditional_probe(self):
        self.mount()
        created = []
        real_open = os.open

        def counting_open(path, *args, **kwargs):
            if overview.PROBE_PREFIX in str(path):
                created.append(str(path))
            return real_open(path, *args, **kwargs)

        with mock.patch.object(overview.os, "open", counting_open):
            overview.first_run_folders()
            overview.first_run_folders()
            self.assertEqual(len(created), 1, "the page probed once for two calls")
            for _ in range(2):
                self.assertTrue(overview.CHECKS["library"]()["ok"])
            self.assertEqual(len(created), 3, "each press of Check writes its own probe")
        self.assertEqual(list(self.out.iterdir()), [], "and every probe file is gone")


if __name__ == "__main__":
    unittest.main()

"""2026-12-17-support-5: the CLI honours saved Settings and the persisted switches, as the daemon does.

`audiobind convert` ran process_unit with the env defaults (a saved AUTO_CONVERT=OFF ignored) and both
`scan` and `convert` ran with the dry-run switch off whatever the UI had saved, so they could publish.
"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from audiobind import cli, config
from audiobind.config import CONFIG, effective_auto_tiers
from audiobind.control import CONTROL
from audiobind.state import State


class TestCliSavedControls(unittest.TestCase):
    def setUp(self):
        saved_dry, saved_paused, saved_effective = CONTROL._dry_run, CONTROL.paused, config._EFFECTIVE
        self.addCleanup(setattr, config, "_EFFECTIVE", saved_effective)
        self.addCleanup(setattr, CONTROL, "_dry_run", saved_dry)
        self.addCleanup(CONTROL.pause if saved_paused else CONTROL.resume)
        CONTROL._dry_run = None
        CONTROL.resume()
        config._EFFECTIVE = {}
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = State(Path(self.tmp.name))
        self.addCleanup(self.state.close)
        patches = [
            mock.patch.object(CONFIG, "dry_run", False),
            mock.patch.object(CONFIG, "auto_convert", "high"),
            mock.patch.object(cli, "State", lambda *_a, **_k: self.state),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.state.set_meta("dry_run", True)
        self.state.set_meta("setting_auto_convert", "OFF")

    def test_convert_runs_with_saved_settings_and_dry_run(self):
        seen = {}
        unit = SimpleNamespace(rel_path="Author/Book", name="Book", parts=[1], n_files=1)

        def fake_process(state, unit, log):
            seen["dry_run"] = CONTROL.dry_run
            seen["tiers"] = effective_auto_tiers()
            return SimpleNamespace(confidence="HIGH")

        with mock.patch.object(cli.abs_layout, "recover"), \
                mock.patch.object(cli, "discover_units", return_value=[unit]), \
                mock.patch.object(cli, "process_unit", side_effect=fake_process), \
                mock.patch("builtins.print"):
            cli.cmd_convert(SimpleNamespace(unit="Author/Book"))
        self.assertTrue(seen["dry_run"], "saved dry-run switch ignored: convert could publish")
        self.assertEqual(seen["tiers"], set(), "saved AUTO_CONVERT=OFF ignored by convert")

    def test_scan_runs_with_saved_dry_run(self):
        seen = {}

        def fake_scan(state, force=False):
            seen["dry_run"] = CONTROL.dry_run
            return {}

        with mock.patch.object(cli.daemon, "scan_once", side_effect=fake_scan), mock.patch("builtins.print"):
            cli.cmd_scan(SimpleNamespace(force=False))
        self.assertTrue(seen["dry_run"], "saved dry-run switch ignored: scan could publish")

    def test_env_dry_run_floor_still_applies(self):
        self.state.set_meta("dry_run", False)
        seen = {}

        def fake_scan(state, force=False):
            seen["dry_run"] = CONTROL.dry_run
            return {}

        with mock.patch.object(CONFIG, "dry_run", True), \
                mock.patch.object(cli.daemon, "scan_once", side_effect=fake_scan), \
                mock.patch("builtins.print"):
            cli.cmd_scan(SimpleNamespace(force=False))
        self.assertTrue(seen["dry_run"])


if __name__ == "__main__":
    unittest.main()

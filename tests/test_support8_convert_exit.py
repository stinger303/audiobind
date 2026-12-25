"""2026-12-24-support-8: `audiobind convert` exits on what was published, not on the match tier.

Red on c835491: cmd_convert returned 0 for any HIGH or MEDIUM match, so a HIGH book whose encode
failed and a MEDIUM book left for review (default AUTO_CONVERT=high) both reported success while
nothing was written. These drive the real process_unit; only the audit and the encoder are faked.
"""

import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from audiobind import cli, config, matching, pipeline
from audiobind.catalog import Product
from audiobind.config import CONFIG
from audiobind.control import CONTROL
from audiobind.state import State
from audiobind.units import BookUnit, Part


def encode_failure(*_a, **_kw):
    raise RuntimeError("ffmpeg exited 1")


class TestConvertExitStatus(unittest.TestCase):
    def setUp(self):
        saved_dry, saved_effective = CONTROL._dry_run, config._EFFECTIVE
        self.addCleanup(setattr, CONTROL, "_dry_run", saved_dry)
        self.addCleanup(setattr, config, "_EFFECTIVE", saved_effective)
        CONTROL._dry_run = False
        config._EFFECTIVE = {}
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.state = State(pathlib.Path(self.dir.name))
        self.addCleanup(self.state.close)
        self.unit = BookUnit(path="/library/A/B", name="B", parent="A",
                             parts=[Part("B", ["/library/A/B/01.mp3"])], rel_path="A/B")
        for patch in (
            mock.patch.object(CONFIG, "auto_convert", "high"),
            mock.patch.object(cli, "State", lambda *_a, **_k: self.state),
            mock.patch.object(cli, "_restore_saved"),
            mock.patch.object(cli.abs_layout, "recover"),
            mock.patch.object(cli, "discover_units", return_value=[self.unit]),
            mock.patch("builtins.print"),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def run_convert(self, confidence, convert_unit):
        audit = pipeline.Audit(unit=self.unit, action="convert", confidence=confidence)
        audit.match = matching.Match(product=Product(asin="B000000001", title="B", authors=["A"], hours=1.0))
        with mock.patch.object(pipeline, "audit_unit", return_value=audit), \
                mock.patch.object(pipeline, "convert_unit", **convert_unit) as fake:
            code = cli.cmd_convert(SimpleNamespace(unit="A/B"))
        return code, fake

    def test_high_match_whose_encode_fails_exits_failed(self):
        code, fake = self.run_convert("HIGH", {"side_effect": encode_failure})
        fake.assert_called_once()
        self.assertEqual(self.state.get("A/B").status, "failed")
        self.assertNotEqual(code, 0, "encode failed, nothing published, yet convert reported success")
        self.assertEqual(code, cli.EXIT_FAILED)

    def test_medium_match_waiting_for_review_exits_review(self):
        code, fake = self.run_convert("MEDIUM", {"return_value": None})
        fake.assert_not_called()
        self.assertEqual(self.state.get("A/B").status, "review")
        self.assertNotEqual(code, 0, "left for review, nothing published, yet convert reported success")
        self.assertEqual(code, cli.EXIT_REVIEW)

    def test_dry_run_exits_dry_run(self):
        CONTROL._dry_run = True
        code, fake = self.run_convert("HIGH", {"return_value": None})
        fake.assert_called_once()
        self.assertEqual(self.state.get("A/B").status, "ready")
        self.assertNotEqual(code, 0, "dry run wrote nothing, yet convert reported a conversion")
        self.assertEqual(code, cli.EXIT_DRY_RUN)

    def test_published_book_exits_zero(self):
        code, fake = self.run_convert("HIGH", {"return_value": SimpleNamespace(path="/out/A/B/B.m4b")})
        fake.assert_called_once()
        self.assertEqual(code, cli.EXIT_PUBLISHED)

    def test_the_four_outcomes_are_distinct_and_none_is_argparse_2(self):
        codes = {cli.EXIT_PUBLISHED, cli.EXIT_FAILED, cli.EXIT_DRY_RUN, cli.EXIT_REVIEW}
        self.assertEqual(len(codes), 4)
        self.assertNotIn(2, codes)

    def test_nothing_recorded_is_not_success(self):
        # busy, deferred, dismissed, quarantined: process_unit returns without recording anything
        self.assertEqual(cli.convert_exit_code(""), cli.EXIT_FAILED)
        self.assertEqual(cli.convert_exit_code("interrupted"), cli.EXIT_FAILED)
        self.assertEqual(cli.convert_exit_code("held"), cli.EXIT_REVIEW)

    def test_ready_outside_dry_run_is_not_reported_as_dry_run(self):
        CONTROL._dry_run = False
        self.assertEqual(cli.convert_exit_code("ready"), cli.EXIT_FAILED)


if __name__ == "__main__":
    unittest.main()

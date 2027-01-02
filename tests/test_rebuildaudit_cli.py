import io
import json
import shutil
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from audiobind import cli, rebuildaudit
from audiobind.config import CONFIG
from tests.test_rebuildaudit import META, RebuildFixture


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class TestRebuildCLI(RebuildFixture):
    def run_cli(self, *argv, state_dir=None):
        out, err = io.StringIO(), io.StringIO()
        directory = state_dir or self.state.path.parent
        with (
            patch.object(CONFIG, "state_dir", directory),
            patch.object(cli, "setup_logging", side_effect=AssertionError("a report must not open a log")),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_human_report_lists_counts_and_books_at_risk(self):
        self.book("Good", "B000000001")
        self.book("Bare", meta=None, cover=None)
        before = self.snapshot()
        code, text, _ = self.run_cli("library", "rebuild")
        self.assertEqual(code, 0)
        self.assertEqual(self.snapshot(), before)
        self.assertIn("Rebuild audit - 2 published books\n", text)
        self.assertIn("  ok                          1\n", text)
        self.assertIn("  metadata.json missing       1\n", text)
        self.assertIn("  cover.jpg missing           1\n", text)
        self.assertIn("Books at risk if Audiobookshelf's data is lost:\n"
                      "  Bare   metadata_missing, cover_missing\n", text)
        self.assertNotIn("Good   ", text)
        self.assertNotIn("self-describing", text)

    def test_clean_library_says_so_and_exits_zero(self):
        self.book("Good", "B000000001", meta={**META})
        code, text, _ = self.run_cli("library", "rebuild")
        self.assertEqual(code, 0)
        self.assertTrue(text.endswith("Every published book is self-describing.\n"))
        self.assertNotIn("at risk", text)

    def test_json_parses_to_the_report_shape(self):
        self.book("Good", "B000000001")
        self.book("Bare", meta=None)
        code, text, _ = self.run_cli("library", "rebuild", "--json")
        self.assertEqual(code, 0)
        report = json.loads(text)
        self.assertEqual(report, rebuildaudit.report(self.state))
        self.assertEqual(set(report), {"published", "counts", "offenders"})
        self.assertEqual(set(report["counts"]), {*rebuildaudit.PROBLEMS, "ok"})

    def test_bad_state_dir_behaves_like_the_other_library_subcommands(self):
        missing = self.root / "no-such-state"
        results = {name: self.run_cli("library", *name.split(), state_dir=missing)
                   for name in ("drift --json", "rebuild", "rebuild --json")}
        for name, (code, out, err) in results.items():
            with self.subTest(name=name):
                self.assertEqual((code, out), (2, ""))
                self.assertIn("audiobind: cannot read state:", err)

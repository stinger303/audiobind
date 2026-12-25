"""2026-12-24-support-9: a failed ffprobe run supplies no metadata, and a launch error is handled the
same way by all four wrappers."""

import json
import subprocess
import unittest
from unittest import mock

from audiobind import probe

#: valid JSON that would read as a real, tagged, chaptered book if it were trusted
PARTIAL = json.dumps(
    {
        "format": {"duration": "3600.0", "bit_rate": "64000", "tags": {"title": "Partial Title"}},
        "streams": [{"codec_type": "audio", "codec_name": "aac", "duration": "3600.0", "sample_rate": "44100",
                     "channels": 2, "tags": {"artist": "Partial Author"}}],
        "chapters": [{"start_time": "0.0", "end_time": "3600.0", "tags": {"title": "Chapter 1"}}],
    }
)


def ran(returncode):
    return subprocess.CompletedProcess(args=["ffprobe"], returncode=returncode, stdout=PARTIAL,
                                       stderr="Invalid data found when processing input")


def answers(result):
    """What each wrapper makes of one ffprobe result."""
    with mock.patch.object(probe.subprocess, "run", return_value=result):
        return {
            "probe": probe.probe("/x.m4b"),
            "tags": probe.probe_tags("/x.m4b"),
            "chapters": probe.probe_chapters("/x.m4b"),
            "streams": probe.probe_streams("/x.m4b"),
        }


class TestExitStatus(unittest.TestCase):
    def test_exit_zero_is_trusted(self):
        got = answers(ran(0))
        self.assertTrue(got["probe"].ok)
        self.assertEqual(got["probe"].duration, 3600.0)
        self.assertEqual(got["tags"]["title"], "Partial Title")
        self.assertEqual(len(got["chapters"]), 1)
        self.assertEqual(len(got["streams"]), 1)

    def test_nonzero_exit_with_valid_json_supplies_nothing(self):
        for code in (1, 255, -11):
            got = answers(ran(code))
            self.assertEqual(got["probe"], probe.Probe(), code)
            self.assertFalse(got["probe"].ok, code)
            self.assertEqual(got["tags"], {}, code)
            self.assertEqual(got["chapters"], [], code)
            self.assertEqual(got["streams"], [], code)

    def test_nonzero_exit_is_empty_even_when_asked_to_raise(self):
        # raise_on_timeout is about "never answered": a failed run did answer, with nothing usable
        with mock.patch.object(probe.subprocess, "run", return_value=ran(1)):
            self.assertEqual(probe.probe("/x.m4b", raise_on_timeout=True), probe.Probe())
            self.assertEqual(probe.probe_chapters("/x.m4b", raise_on_timeout=True), [])
            self.assertEqual(probe.probe_streams("/x.m4b", raise_on_timeout=True), [])

    def test_failed_cover_probe_is_no_cover(self):
        cover = json.dumps({"streams": [{"codec_type": "video", "disposition": {"attached_pic": 1}}]})
        failed = subprocess.CompletedProcess(args=[], returncode=1, stdout=cover, stderr="")
        with mock.patch.object(probe.subprocess, "run", return_value=failed):
            self.assertFalse(probe.has_embedded_cover("/x.m4b"))


class TestLaunchErrors(unittest.TestCase):
    def test_every_wrapper_survives_a_missing_or_unrunnable_ffprobe(self):
        for exc in (FileNotFoundError("ffprobe"), PermissionError("ffprobe"), OSError(24, "Too many files")):
            with mock.patch.object(probe.subprocess, "run", side_effect=exc), \
                    self.assertLogs("audiobind", level="WARNING"):  # chapters / streams say why
                self.assertEqual(probe.probe("/x.m4b"), probe.Probe(), exc)
                self.assertEqual(probe.probe_tags("/x.m4b"), {}, exc)
                self.assertEqual(probe.probe_chapters("/x.m4b"), [], exc)
                self.assertEqual(probe.probe_streams("/x.m4b"), [], exc)
                self.assertFalse(probe.has_embedded_cover("/x.m4b"), exc)


if __name__ == "__main__":
    unittest.main()

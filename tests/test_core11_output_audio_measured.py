"""2026-12-27-core-11: an output is verified against its audio, never against a missing reading.

The output's length used to fall back from the audio stream's duration to the container's. A chapter
track can carry the container to the planned length while the audio stops short, and when both
readings were 0 an eight-second book passed the ten-second slack. Now the audio stream's own
positive, finite duration counts; without one the audio's packets are counted; and an output whose
audio cannot be measured either way is refused.
"""

import pathlib
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from audiobind import encode, probe
from audiobind.control import CONTROL
from audiobind.units import BookUnit, Part

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


class FakeProc:
    returncode = 0
    stdout: list = []

    def wait(self, timeout=None):
        return 0


class OutputMeasurementTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = pathlib.Path(self.dir.name)
        self.unit = BookUnit(path="/src", name="Book", parent="", parts=[Part("Book", ["/src/a.mp3"])])
        self.match = mock.Mock(asin="B000000001", product=None)
        CONTROL.clear_stop()

    def run_encode(self, total, container, stream, packets):
        """``container`` is what probe() reports (the old fallback), ``stream`` the audio stream's
        duration field (None: absent), ``packets`` what counting the audio's packets gives."""

        def popen(cmd, **kw):
            pathlib.Path(cmd[-1]).write_bytes(b"audio")
            return FakeProc()

        audio = {"codec_name": "aac"}
        if stream is not None:
            audio["duration"] = stream
        plan = encode.ChapterPlan(chapters=[{"start": 0.0, "end": total, "title": "a"}],
                                  source="per-file (1 chapters)", durations={"/src/a.mp3": total})
        counted = mock.Mock(return_value=packets)
        with (
            mock.patch.object(encode.subprocess, "Popen", side_effect=popen),
            mock.patch.object(encode.catalog, "download", return_value=False),
            mock.patch.object(encode.catalog, "cover_url", return_value=""),
            mock.patch.object(encode, "probe", return_value=mock.Mock(duration=container)),
            mock.patch.object(encode, "probe_chapters", return_value=[{}]),
            mock.patch.object(encode, "probe_streams", return_value=[audio]),
            # create=True only so this file shows the old behaviour when run against the base; the
            # fallback test asserts the count is really called
            mock.patch.object(encode, "audio_packet_seconds", counted, create=True),
            mock.patch.object(encode, "tag_m4b"),  # the fake ffmpeg writes no real mp4
        ):
            result = encode.encode(self.unit, self.match, {"title": "T"}, self.root / "work",
                                   self.root / "o.m4b", log=lambda *_: None, plan=plan, publish=False)
        return result, counted

    def test_an_eight_second_book_measuring_zero_is_refused(self):
        # the finding: 0 s against 8 s is inside the 10 s floor, so it used to pass
        with self.assertRaises(RuntimeError) as ctx:
            self.run_encode(total=8.0, container=0.0, stream=None, packets=0.0)
        self.assertIn("could not be measured", str(ctx.exception))

    def test_a_container_the_chapter_track_carries_is_not_the_audio(self):
        # the container says the planned 600 s; the audio's packets add up to 300 s
        with self.assertRaises(RuntimeError) as ctx:
            self.run_encode(total=600.0, container=600.0, stream=None, packets=300.0)
        self.assertIn("files were dropped during the merge", str(ctx.exception))

    def test_unreadable_stream_durations_fall_back_to_the_packets(self):
        for stream in ("N/A", "nan", "inf", "-5", "0", "", "junk"):
            with self.subTest(stream=stream):
                result, counted = self.run_encode(total=600.0, container=600.0, stream=stream, packets=600.02)
                counted.assert_called_once()
                self.assertAlmostEqual(result.duration, 600.02)
                with self.assertRaises(RuntimeError):
                    self.run_encode(total=600.0, container=600.0, stream=stream, packets=0.0)

    def test_a_stream_duration_needs_no_packet_count(self):
        result, counted = self.run_encode(total=600.0, container=0.0, stream="599.98", packets=0.0)
        counted.assert_not_called()
        self.assertAlmostEqual(result.duration, 599.98)


def ran(stdout="", returncode=0):
    return mock.Mock(returncode=returncode, stdout=stdout, stderr="")


class PacketCountTests(unittest.TestCase):
    def test_packet_durations_are_summed(self):
        answer = ran("0.023220\n0.023220\n0.010000\n")
        with mock.patch.object(probe.subprocess, "run", return_value=answer) as run:
            self.assertAlmostEqual(probe.audio_packet_seconds("/o.m4b"), 0.05644)
        cmd = run.call_args.args[0]
        self.assertIn("a:0", cmd)
        self.assertIn("-format_whitelist", cmd, "an output is opened with the media demuxers only")

    def test_a_packet_without_a_duration_leaves_it_unmeasured(self):
        for bad in ("N/A", "nan", "inf", "-0.02"):
            with self.subTest(bad=bad), \
                    mock.patch.object(probe.subprocess, "run", return_value=ran(f"0.5\n{bad}\n0.5\n")):
                self.assertEqual(probe.audio_packet_seconds("/o.m4b"), 0.0)

    def test_no_answer_is_no_length(self):
        cases = {
            "no packets": mock.Mock(return_value=ran("")),
            "nonzero exit": mock.Mock(return_value=ran("0.5\n", returncode=1)),
            "timeout": mock.Mock(side_effect=subprocess.TimeoutExpired("ffprobe", 1)),
            "not runnable": mock.Mock(side_effect=OSError("no ffprobe")),
        }
        for name, run in cases.items():
            with self.subTest(name), mock.patch.object(probe.subprocess, "run", run):
                self.assertEqual(probe.audio_packet_seconds("/o.m4b"), 0.0)

    def test_finite_seconds(self):
        self.assertEqual(probe.finite_seconds("12.5"), 12.5)
        self.assertEqual(probe.finite_seconds(7), 7.0)
        for bad in (None, "", "N/A", "nan", "inf", "-inf", "-1", 0, object()):
            with self.subTest(bad=bad):
                self.assertEqual(probe.finite_seconds(bad), 0.0)


@unittest.skipUnless(HAVE_FFMPEG, "needs ffmpeg and ffprobe")
class PacketCountRealTests(unittest.TestCase):
    def test_a_real_m4a_counts_to_its_audio_length(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "book.m4a"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=12", "-c:a", "aac",
                            "-b:a", "64k", str(out)], check=True, timeout=120)
            self.assertAlmostEqual(probe.audio_packet_seconds(out), 12.0, delta=0.1)
            self.assertEqual(probe.audio_packet_seconds(pathlib.Path(tmp) / "missing.m4a"), 0.0)


if __name__ == "__main__":
    unittest.main()

"""2026-12-27-core-12: a missing cover never leaves another edition's art beside the new audio.

Each format used to call ``catalog.download`` for its own cover, so a dual-format run could embed art
in the m4b and not the mp3. Publication only wrote cover.jpg when some format had one and otherwise
left the folder's existing cover.jpg alone, so an approved edition replacement whose cover fetch
failed kept the previous edition's artwork beside the new audio. The cover is now fetched once per
attempt and shared by every format, and a book replaced without new artwork has the old cover.jpg
backed up and removed (unless it is provably the one Audiobind wrote for this same edition).
"""

import pathlib
import tempfile
import unittest
from unittest import mock

from audiobind import encode, ingest, matching, pipeline
from audiobind.control import CONTROL
from audiobind.units import BookUnit, Part

try:
    from test_d1_data_safety import PublishCase
    from test_ingest_pipeline import KEY, PHM
    from test_output_format import FakeProc
except ImportError:
    from tests.test_d1_data_safety import PublishCase
    from tests.test_ingest_pipeline import KEY, PHM
    from tests.test_output_format import FakeProc


class OneCoverFetchPerAttemptTests(unittest.TestCase):
    """encode.encode with a shared Artwork: the first format fetches, the next reuses the answer."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = pathlib.Path(self.dir.name)
        self.unit = BookUnit(path="/src", name="Book", parent="", parts=[Part("Book", ["/src/a.mp3"])])
        self.plan = encode.ChapterPlan(
            chapters=[{"start": 0.0, "end": 30.0, "title": "a"}, {"start": 30.0, "end": 60.0, "title": "b"}],
            source="per-file (2 chapters)",
            durations={"/src/a.mp3": 60.0},
        )
        self.match = mock.Mock(asin="B000000001", product=None)
        CONTROL.clear_stop()

    def run_both(self, answers):
        """Encode m4b then mp3 for one attempt; ``answers`` are what successive downloads return."""
        answers = list(answers)
        calls, commands = [], {}

        def download(url, dest):
            calls.append(dest)
            found = answers.pop(0)
            if found:
                pathlib.Path(dest).write_bytes(b"jpg")
            return found

        def fake_popen(cmd, **kw):
            pathlib.Path(cmd[-1]).write_bytes(b"audio")
            commands[pathlib.Path(cmd[-1]).suffix] = cmd
            return FakeProc()

        attempt = self.root / "attempt"
        attempt.mkdir()
        artwork = encode.Artwork(attempt / "cover.jpg")
        results = {}
        with (
            mock.patch.object(encode.subprocess, "Popen", side_effect=fake_popen),
            mock.patch.object(encode.catalog, "download", side_effect=download),
            mock.patch.object(encode.catalog, "cover_url", return_value=""),
            mock.patch.object(encode.id3, "write_chapters", return_value="appended"),
            mock.patch.object(encode, "probe", return_value=mock.Mock(duration=60.0)),
            mock.patch.object(encode, "probe_chapters", return_value=[{}] * 2),
            mock.patch.object(encode, "has_embedded_cover", return_value=True),
            mock.patch.object(encode, "tag_m4b"),
        ):
            for fmt, codec in (("m4b", "aac"), ("mp3", "mp3")):
                with mock.patch.object(encode, "probe_streams",
                                       return_value=[{"codec_name": codec, "duration": "60.0"}]):
                    results[fmt] = encode.encode(
                        self.unit, self.match, {"title": "T"}, attempt / fmt, self.root / "out" / f"B.{fmt}",
                        log=lambda *_: None, plan=self.plan, fmt=fmt, publish=False, artwork=artwork,
                    )
        return calls, commands, results, artwork

    def test_a_dual_format_attempt_fetches_the_cover_once(self):
        # a second fetch would have failed: before, the mp3 went out with no art beside an m4b with art
        calls, commands, results, artwork = self.run_both([True, False])
        self.assertEqual(len(calls), 1, "the cover was fetched once per format, not once per attempt")
        self.assertEqual(results["m4b"].cover, artwork.path)
        self.assertEqual(results["mp3"].cover, artwork.path)
        for cmd in commands.values():
            self.assertIn(str(artwork.path), cmd)

    def test_a_cover_not_found_is_not_found_for_every_format(self):
        calls, commands, results, _ = self.run_both([False, True])
        self.assertEqual(len(calls), 1)
        self.assertIsNone(results["m4b"].cover)
        self.assertIsNone(results["mp3"].cover)


class RetiredCoverTests(PublishCase):
    """Publication with no new artwork: what happens to the cover.jpg already in the folder."""

    def setUp(self):
        super().setUp()
        self.no_cover = False
        self.artworks = []

    def fake_encode(self, unit, match, book, work_dir, out_path, **kw):
        self.artworks.append(kw.get("artwork"))
        result = super().fake_encode(unit, match, book, work_dir, out_path, **kw)
        if self.no_cover:
            result.cover = None
        return result

    def m4b(self) -> pathlib.Path:
        return pipeline.library.m4b_path("", ["Andy Weir"], "Project Hail Mary")

    def other_edition_on_disk(self) -> pathlib.Path:
        m4b = self.m4b()
        m4b.parent.mkdir(parents=True)
        m4b.write_bytes(b"other-edition-m4b")
        (m4b.parent / "cover.jpg").write_bytes(b"other-edition-cover")
        return m4b

    def replace(self, **fail):
        self.tag = "new"
        audit = pipeline.Audit(unit=ingest.find_any_unit(KEY),
                               match=matching.Match(product=PHM, confidence="HIGH"), action="convert")
        logs = []
        patches = self.patches(**fail)
        for p in patches:
            p.start()
        try:
            result = pipeline.convert_unit(audit, state=self.state, log=logs.append,
                                           reencode=True, replace=True)
        finally:
            for p in reversed(patches):
                p.stop()
        return audit, result, logs

    def test_every_format_of_an_attempt_shares_one_artwork(self):
        self.convert(KEY, "first")
        self.assertEqual(len(self.artworks), 2)
        self.assertIsInstance(self.artworks[0], encode.Artwork)
        self.assertIs(self.artworks[0], self.artworks[1])

    def test_an_edition_replaced_without_artwork_retires_the_old_cover(self):
        self.output_format = "M4B"
        m4b = self.other_edition_on_disk()
        cover = m4b.parent / "cover.jpg"
        self.no_cover = True
        audit, result, logs = self.replace()
        self.assertIsNotNone(result, audit.output_collision)
        self.assertEqual(m4b.read_bytes(), b"new-m4b")
        self.assertFalse(cover.exists(), "the previous edition's cover was left beside the new audio")
        (backup,) = sorted(m4b.parent.glob("cover.jpg.bak-*"))
        self.assertEqual(backup.read_bytes(), b"other-edition-cover")
        self.assertTrue(any("removed cover.jpg" in line and str(backup) in line for line in logs), logs)
        manifest = pipeline._manifest_files(pipeline.recorded_output(self.state.get(KEY)))
        self.assertNotIn("cover.jpg", manifest)
        self.assertEqual(self.state.pending_publications(), [])

    def test_an_edition_replaced_with_artwork_still_replaces_the_cover(self):
        self.output_format = "M4B"
        m4b = self.other_edition_on_disk()
        audit, result, _ = self.replace()
        self.assertIsNotNone(result, audit.output_collision)
        self.assertEqual((m4b.parent / "cover.jpg").read_bytes(), b"new-cover")

    def test_an_interrupted_retirement_restores_the_previous_book_and_cover(self):
        self.output_format = "M4B"
        m4b = self.other_edition_on_disk()
        cover = m4b.parent / "cover.jpg"
        self.no_cover = True
        with self.assertRaises(OSError):
            self.replace(fail_place=lambda dest: dest == m4b)
        self.assertEqual(m4b.read_bytes(), b"other-edition-m4b")
        self.assertEqual(cover.read_bytes(), b"other-edition-cover")
        self.assertEqual(sorted(m4b.parent.glob("*.bak-*")), [])
        self.assertEqual(self.state.pending_publications(), [])

    def test_a_reencode_of_the_same_edition_keeps_its_own_cover(self):
        m4b = self.convert(KEY, "first")
        self.no_cover = True
        self.convert(KEY, "second", reencode=True)
        self.assertEqual(m4b.read_bytes(), b"second-m4b")
        self.assertEqual((m4b.parent / "cover.jpg").read_bytes(), b"first-cover")
        self.assertEqual(sorted(m4b.parent.glob("cover.jpg.bak-*")), [])

    def test_adding_a_missing_format_leaves_the_cover_alone(self):
        self.output_format = "M4B"
        m4b = self.convert(KEY, "first")
        cover = m4b.parent / "cover.jpg"
        cover.write_bytes(b"owner-chosen-cover")  # no longer provably Audiobind's
        self.output_format = "M4B + MP3"
        self.no_cover = True
        self.convert(KEY, "second")
        self.assertEqual(m4b.with_suffix(".mp3").read_bytes(), b"second-mp3")
        self.assertEqual(m4b.read_bytes(), b"first-m4b")
        self.assertEqual(cover.read_bytes(), b"owner-chosen-cover")


if __name__ == "__main__":
    unittest.main()

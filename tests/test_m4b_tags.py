"""2026-12-22-core-8: an m4b keeps its publisher and ASIN, and a book missing a tag is never published.

ffmpeg's plain mp4 muxer drops ``publisher`` and ``asin`` from the ffmetadata input and still exits 0
(``+use_metadata_tags`` would keep them but drops the cover). ``mp4tags`` adds them as iTunes atoms
after the encode, and ``encode.tag_m4b`` refuses an output ffprobe does not read them back from.
"""

import hashlib
import pathlib
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest import mock

from audiobind import encode, mp4tags
from audiobind.control import CONTROL
from audiobind.units import BookUnit, Part

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))

BOOK = {
    "title": "The Book",
    "asin": "B0TESTASIN",
    "publisherName": "Pub & Sons; Ltd",
    "authors": [{"name": "An Author"}],
    "narrators": [{"name": "A Narrator"}],
    "releaseDate": "2001-05-06",
    "seriesPrimary": {"name": "Saga", "position": "2"},
}


def box(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I4s", len(body) + 8, kind) + body


def chunk_table(kind: bytes, offsets: list[int]) -> bytes:
    fmt = "Q" if kind == b"co64" else "I"
    return box(kind, struct.pack(f">II{len(offsets)}{fmt}", 0, len(offsets), *offsets))


def moov_with(table: bytes) -> bytes:
    stbl = box(b"stbl", table)
    return box(b"moov", box(b"trak", box(b"mdia", box(b"minf", stbl))))


def read_table(data: bytes) -> tuple[bytes, list[int]]:
    for kind in (b"stco", b"co64"):
        at = data.find(kind)
        if at > 0:
            (count,) = struct.unpack_from(">I", data, at + 8)
            fmt = "Q" if kind == b"co64" else "I"
            return kind, list(struct.unpack_from(f">{count}{fmt}", data, at + 12))
    raise AssertionError("no chunk table")


class SyntheticMp4Tests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = pathlib.Path(self.dir.name) / "o.m4b"

    def test_faststart_chunk_offsets_follow_the_grown_moov(self):
        ftyp = box(b"ftyp", b"M4A \0\0\2\0isom")
        payload = b"SAMPLE-ONE" + b"SAMPLE-TWO"
        # the offsets are where the samples start once moov's own length is known
        moov = moov_with(chunk_table(b"stco", [0, 0]))
        start = len(ftyp) + len(moov) + 8
        moov = moov_with(chunk_table(b"stco", [start, start + 10]))
        self.path.write_bytes(ftyp + moov + box(b"mdat", payload))

        written = mp4tags.write_tags(self.path, {"asin": "B0TEST0001", "publisher": "Pub"})

        self.assertEqual(written, {"asin": "B0TEST0001", "publisher": "Pub"})
        data = self.path.read_bytes()
        kind, offsets = read_table(data)
        self.assertEqual(kind, b"stco")
        self.assertEqual([data[o:o + 10] for o in offsets], [b"SAMPLE-ONE", b"SAMPLE-TWO"])
        self.assertIn(b"com.apple.iTunes", data)
        self.assertEqual(data.count(b"ASIN"), 1)

    def test_a_32_bit_table_that_would_overflow_becomes_co64(self):
        near_limit = 0xFFFFFFF0
        moov = moov_with(chunk_table(b"stco", [near_limit]))
        self.path.write_bytes(moov + box(b"mdat", b"x" * 16))

        mp4tags.write_tags(self.path, {"asin": "B0TESTASIN"})

        data = self.path.read_bytes()
        kind, offsets = read_table(data)
        self.assertEqual(kind, b"co64")
        (new_moov,) = struct.unpack_from(">I", data, 0)
        self.assertEqual(offsets, [near_limit + new_moov - len(moov)])

    def test_moov_after_the_media_data_moves_no_chunk(self):
        mdat = box(b"mdat", b"SAMPLE")
        self.path.write_bytes(mdat + moov_with(chunk_table(b"stco", [8])))

        mp4tags.write_tags(self.path, {"publisher": "Pub"})

        data = self.path.read_bytes()
        self.assertEqual(read_table(data), (b"stco", [8]))
        self.assertEqual(data[8:14], b"SAMPLE")

    def test_writing_again_replaces_rather_than_duplicates(self):
        self.path.write_bytes(moov_with(chunk_table(b"stco", [])))
        mp4tags.write_tags(self.path, {"asin": "B0FIRST001", "publisher": "One"})
        mp4tags.write_tags(self.path, {"asin": "B0SECOND01", "publisher": "Two"})
        data = self.path.read_bytes()
        self.assertEqual((data.count(b"ASIN"), data.count(b"PUBLISHER"), data.count(b"\xa9pub")), (1, 1, 1))
        self.assertNotIn(b"B0FIRST001", data)
        self.assertIn(b"B0SECOND01", data)

    def test_a_file_without_moov_is_refused_untouched(self):
        original = box(b"mdat", b"audio")
        self.path.write_bytes(original)
        with self.assertRaises(mp4tags.Mp4Error):
            mp4tags.write_tags(self.path, {"asin": "B0TESTASIN"})
        self.assertEqual(self.path.read_bytes(), original)

    def test_nothing_to_write_leaves_the_file_alone(self):
        self.path.write_bytes(b"not an mp4")
        self.assertEqual(mp4tags.write_tags(self.path, {"asin": "", "publisher": None}), {})
        self.assertEqual(self.path.read_bytes(), b"not an mp4")


def pcm_digest(path) -> str:
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a", "-f", "s16le", "-"],
                         capture_output=True, check=True, timeout=120).stdout
    return hashlib.sha256(out).hexdigest()


@unittest.skipUnless(HAVE_FFMPEG, "needs ffmpeg")
class RealEncodeTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = pathlib.Path(self.dir.name)
        src = self.root / "src"
        src.mkdir()
        self.source = src / "01.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=4", "-ac", "2", "-ar", "44100",
                        str(self.source)], check=True, timeout=120)
        self.cover = self.root / "cover-src.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64", "-frames:v", "1",
                        str(self.cover)], check=True, timeout=120)
        self.unit = BookUnit(path=str(src), name="Book", parent=str(self.root),
                             parts=[Part("Book", [str(self.source)])])
        self.match = mock.Mock(asin="B0TESTASIN", product=None)
        CONTROL.clear_stop()

    def encode(self, publish=False):
        def download(url, dest):
            shutil.copyfile(self.cover, dest)
            return True

        plan = encode.ChapterPlan(
            chapters=[{"start": 0.0, "end": 2.0, "title": "One"}, {"start": 2.0, "end": 4.0, "title": "Two"}],
            source="test", durations={str(self.source): 4.0},
        )
        with (
            mock.patch.object(encode.catalog, "download", side_effect=download),
            mock.patch.object(encode.catalog, "cover_url", return_value="https://m.media-amazon.com/c.jpg"),
        ):
            return encode.encode(self.unit, self.match, dict(BOOK), self.root / "work", self.out,
                                 log=lambda *_: None, plan=plan, publish=publish)

    @property
    def out(self):
        return self.root / "out" / "Book.m4b"

    def test_published_m4b_carries_publisher_and_asin(self):
        result = self.encode(publish=True)
        tags = encode.probe_tags(result.path)
        self.assertEqual(tags.get("publisher"), "Pub & Sons; Ltd")
        self.assertEqual(tags.get("asin"), "B0TESTASIN")
        for key in ("title", "artist", "composer", "grouping", "date"):
            self.assertTrue(tags.get(key), key)
        # the rewrite kept everything else the output was verified for
        self.assertEqual(len(encode.probe_chapters(result.path)), 2)
        self.assertTrue(encode.has_embedded_cover(result.path))

    def test_the_rewrite_keeps_the_audio_sample_for_sample(self):
        tags = dict(BOOK)
        with mock.patch.object(encode, "tag_m4b") as skipped:
            untagged = self.encode()
        before = pcm_digest(untagged.path)
        written = encode.write_ffmetadata(self.root / "meta.txt", tags, self.match, [])
        self.assertTrue(skipped.called)
        encode.tag_m4b(untagged.path, written)
        self.assertEqual(pcm_digest(untagged.path), before)

    def test_an_output_whose_tags_did_not_land_is_never_published(self):
        with (
            mock.patch.object(mp4tags, "write_tags", return_value={}),
            self.assertRaises(RuntimeError) as ctx,
        ):
            self.encode(publish=True)
        self.assertIn("publisher missing", str(ctx.exception))
        self.assertIn("asin missing", str(ctx.exception))
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()

"""2026-12-19-web-14: a published cover (/cover?path=) is replaced in place when a book is reconverted,
under the same URL, so the browser must revalidate it instead of reusing a 24-hour copy."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from audiobind import web
from audiobind.config import CONFIG
from audiobind.state import UnitState


class PublishedCoverRevalidates(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        folder = self.root / "Book"
        folder.mkdir()
        self.cover = folder / "cover.jpg"
        self.cover.write_bytes(b"\xff\xd8old edition")
        os.utime(self.cover, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))
        patcher = mock.patch.object(CONFIG, "output_root", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.unit = UnitState(path="Book", status="converted", output=str(folder / "Book.m4b"))

    def serve(self, rel_path="Book", asin="", if_none_match=None):
        handler = object.__new__(web.Handler)
        handler.state = mock.Mock()
        handler.state.get.return_value = self.unit
        handler.headers = {} if if_none_match is None else {"If-None-Match": if_none_match}
        handler._send = mock.Mock()
        handler._send_cover(asin, rel_path)
        code, body, _kind, *rest = handler._send.call_args.args
        headers = rest[0] if rest else handler._send.call_args.kwargs.get("headers", {})
        return code, body, headers

    def test_published_cover_must_be_revalidated(self):
        code, body, headers = self.serve()
        self.assertEqual((code, body), (200, b"\xff\xd8old edition"))
        self.assertEqual(headers["Cache-Control"], "private, no-cache")  # P1-3: still never public
        self.assertTrue(headers["ETag"].startswith('"') and headers["ETag"].endswith('"'), headers)

    def test_unchanged_cover_answers_not_modified(self):
        _, _, first = self.serve()
        code, body, headers = self.serve(if_none_match=first["ETag"])
        self.assertEqual((code, body), (304, b""))
        self.assertEqual(headers["ETag"], first["ETag"])
        self.assertEqual(headers["Cache-Control"], "private, no-cache")
        self.assertEqual(self.serve(if_none_match="W/" + first["ETag"] + ', "x"')[0], 304)

    def test_reconverted_cover_is_sent_again(self):
        _, _, first = self.serve()
        self.cover.write_bytes(b"\xff\xd8new edition!")  # the reconversion replaced it in place
        code, body, headers = self.serve(if_none_match=first["ETag"])
        self.assertEqual((code, body), (200, b"\xff\xd8new edition!"))
        self.assertNotEqual(headers["ETag"], first["ETag"])

    def test_same_size_same_second_replacement_still_changes_the_tag(self):
        _, _, first = self.serve()
        self.cover.write_bytes(b"\xff\xd8new edition")  # same length as the old bytes
        os.utime(self.cover, ns=(1_000_000_000_000_000_001, 1_000_000_000_000_000_001))
        self.assertEqual(self.serve(if_none_match=first["ETag"])[0], 200)

    def test_catalog_cover_by_asin_keeps_its_day_cache(self):
        with mock.patch.object(web, "resolve_cover", return_value=self.cover):
            code, _, headers = self.serve(rel_path="", asin="B005EHN61O")
        self.assertEqual(code, 200)
        self.assertEqual(headers["Cache-Control"], "private, max-age=86400")


if __name__ == "__main__":
    unittest.main()

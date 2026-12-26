"""AB-COVER-THUMBS: a /cover URL may carry w=96|192|400 and is then answered with a downscaled JPEG, cached
on disk by source fingerprint; any other width, or any failure to scale, sends the original exactly as before.

The page's tiles are 30-190 px but used to download the full ~500 KB artwork each: /series was 132 MB."""

import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from audiobind import covers, web
from audiobind.config import CONFIG
from audiobind.state import UnitState

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase

ASIN = "B005EHN61O"
ORIGINAL = b"\xff\xd8\xff\xe0" + b"full-size artwork " * 200 + b"\xff\xd9"
THUMB = b"\xff\xd8\xff\xe0tiny\xff\xd9"  # what the stub scaler writes: a stand-in for a 1x1 JPEG


def stub_scale(calls: list | None = None, ok: bool = True):
    def scale(src, dst, width):
        if calls is not None:
            calls.append((Path(src), width))
        if not ok:
            return False
        Path(dst).write_bytes(THUMB)
        return True
    return scale


def raising_scale(src, dst, width):
    raise RuntimeError("ffmpeg exploded")


class ThumbDirCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        saved = CONFIG.state_dir
        CONFIG.state_dir = self.root / "state"
        self.addCleanup(setattr, CONFIG, "state_dir", saved)
        getattr(covers, "_THUMB_FAILED", {}).clear()
        self.source = self.root / "cover.jpg"
        self.source.write_bytes(ORIGINAL)

    def need(self, *names):
        for name in names:
            self.assertTrue(hasattr(covers, name), f"covers has no {name}: no thumbnail support")


class TestThumbCache(ThumbDirCase):
    def test_width_whitelist(self):
        self.need("parse_width")
        for good in (96, 192, 400, "96", "192", "400"):
            with self.subTest(good=good):
                self.assertEqual(covers.parse_width(good), int(good))
        for bad in (None, "", "0", "95", "96x", "1e3", "1024", " 96", "96 ", "-96", 0, 1024, True, 96.0):
            with self.subTest(bad=bad):
                self.assertIsNone(covers.parse_width(bad))

    def test_thumb_key_changes_with_source(self):
        self.need("thumb_path")
        os.utime(self.source, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))
        first = covers.thumb_path(self.source, 96)
        self.assertEqual(covers.thumb_path(self.source, 96), first)
        self.assertEqual(first.parent, Path(CONFIG.state_dir) / "cover-thumbs")
        self.assertRegex(first.name, r"^[0-9a-f]{24}-96\.jpg$")
        self.assertNotEqual(covers.thumb_path(self.source, 192), first)
        os.utime(self.source, ns=(1_000_000_000_000_000_001, 1_000_000_000_000_000_001))
        newer = covers.thumb_path(self.source, 96)
        self.assertNotEqual(newer, first)
        self.source.write_bytes(ORIGINAL + b"!")  # a different size at the same mtime
        os.utime(self.source, ns=(1_000_000_000_000_000_001, 1_000_000_000_000_000_001))
        self.assertNotIn(covers.thumb_path(self.source, 96), (first, newer))
        with self.assertRaises(OSError):
            covers.thumb_path(self.root / "gone.jpg", 96)

    def test_thumb_generated_once(self):
        self.need("thumb_for", "_scale")
        calls = []
        with mock.patch.object(covers, "_scale", stub_scale(calls)):
            first = covers.thumb_for(self.source, 96)
            second = covers.thumb_for(self.source, 96)
        self.assertEqual(len(calls), 1)
        self.assertIsNotNone(first)
        self.assertEqual(first, second)
        self.assertEqual(first.read_bytes(), THUMB)
        self.assertEqual([p.name for p in first.parent.iterdir()], [first.name])  # no temp file left
        self.assertIsNone(covers.thumb_for(self.source, 999))  # not on the whitelist: never scaled

    def test_prune_keeps_newest(self):
        self.need("_prune_thumbs", "thumb_dir")
        folder = covers.thumb_dir()
        folder.mkdir(parents=True)
        names = [f"{i:024x}-96.jpg" for i in range(5)]
        for i, name in enumerate(names):
            path = folder / name
            path.write_bytes(THUMB)
            os.utime(path, (1_700_000_000 + i * 60, 1_700_000_000 + i * 60))
        with mock.patch.object(covers, "MAX_THUMBS", 3):
            covers._prune_thumbs()
        self.assertEqual(sorted(p.name for p in folder.iterdir()), names[2:])


class CoverServer(LiveServerCase):
    def setUp(self):
        super().setUp()
        self._state_dir = CONFIG.state_dir
        CONFIG.state_dir = self.root / "state"
        self.addCleanup(setattr, CONFIG, "state_dir", self._state_dir)
        getattr(covers, "_THUMB_FAILED", {}).clear()
        covers.cache_dir().mkdir(parents=True, exist_ok=True)
        covers.cached_path(ASIN).write_bytes(ORIGINAL)  # a catalogue cover already on disk
        book = self.out / "Book"
        book.mkdir()
        (book / "cover.jpg").write_bytes(ORIGINAL)  # a published cover beside a converted book
        self.state.save(UnitState(path="Book", status="converted", asin=ASIN, title="Book",
                                  output=str(book / "Book.m4b")))

    def get(self, path, headers=None):
        """(status, body, headers) of one GET, an HTTP error answered like any other response."""
        req = urllib.request.Request(self.base + path, headers=headers or {})
        busy = self.server.open_connections()
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                result = response.status, response.read(), response.headers
        except urllib.error.HTTPError as exc:
            result = exc.code, exc.read(), exc.headers
            exc.close()
        self.settle(busy)
        return result


def same_headers(headers) -> dict:
    return {name: headers.get(name) for name in ("Content-Type", "Content-Length", "Cache-Control", "ETag")}


class TestCoverRouteThumbs(CoverServer):
    def test_thumb_failure_serves_original(self):
        source = covers.cached_path(ASIN)
        for label, scaler in (("false", stub_scale(ok=False)), ("raises", raising_scale)):
            with self.subTest(label), mock.patch.object(covers, "_scale", scaler, create=True):
                covers.__dict__.get("_THUMB_FAILED", {}).clear()
                self.assertTrue(hasattr(covers, "thumb_for"), "covers has no thumb_for")
                if label == "false":
                    self.assertIsNone(covers.thumb_for(source, 96))
                status, body, headers = self.get(f"/cover?asin={ASIN}&w=96")
                self.assertEqual((status, body), (200, ORIGINAL))
                self.assertEqual(headers["Cache-Control"], "private, max-age=86400")

    def test_unknown_width_serves_original(self):
        calls = []
        with mock.patch.object(covers, "_scale", stub_scale(calls), create=True):
            for route in (f"/cover?asin={ASIN}", "/cover?path=Book"):
                status, body, plain = self.get(route)
                self.assertEqual((status, body), (200, ORIGINAL))
                for junk in ("999", "abc", "", "96x", "1e3"):
                    with self.subTest(route=route, w=junk):
                        status, body, headers = self.get(f"{route}&w={junk}")
                        self.assertEqual((status, body), (200, ORIGINAL))
                        self.assertEqual(same_headers(headers), same_headers(plain))
        self.assertEqual(calls, [])

    def test_thumb_headers(self):
        calls = []
        with mock.patch.object(covers, "_scale", stub_scale(calls), create=True):
            status, body, headers = self.get("/cover?path=Book&w=400")
            self.assertEqual((status, body), (200, THUMB))
            self.assertEqual(headers["Cache-Control"], "private, no-cache")
            self.assertEqual(headers["Content-Type"], "image/jpeg")
            tag = headers["ETag"]
            self.assertTrue(tag)
            _, _, original = self.get("/cover?path=Book")
            self.assertNotEqual(original["ETag"], tag)  # the tag is the served file's, the thumb's
            status, body, again = self.get("/cover?path=Book&w=400", {"If-None-Match": tag})
            self.assertEqual((status, body), (304, b""))
            self.assertEqual(again["ETag"], tag)

            status, body, headers = self.get(f"/cover?asin={ASIN}&w=96")
            self.assertEqual((status, body), (200, THUMB))
            self.assertEqual(headers["Cache-Control"], "private, max-age=86400")
            self.assertEqual(headers["Content-Type"], "image/jpeg")
        self.assertEqual([w for _, w in calls], [400, 96])  # each picture scaled once


class TestUrlBuildersAskForWidths(unittest.TestCase):
    def test_series_tiles_ask_for_96(self):
        want = f"/cover?asin={ASIN}&amp;w=96"
        tile = {"n": 3, "kind": "have", "title": "Third Book", "asin": ASIN}
        self.assertIn(want, web._series_tile(tile))
        row = web._series_row({"asin": ASIN, "title": "Third Book", "owned": False}, "03", actions=False)
        self.assertIn(want, row)
        owned = web._series_tile({**tile, "kind": "owned", "path": "ingest:x", "has_output": True})
        self.assertIn("/cover?path=ingest%3Ax&amp;w=96", owned)
        self.assertNotIn("<img", web._series_tile({**tile, "asin": ""}))

    def test_library_tiles_ask_for_400(self):
        converted = UnitState(path="A/B", status="converted", asin=ASIN, output="/out/A/B.m4b")
        self.assertEqual(web.cover_src(converted), "/cover?path=A%2FB&w=400")
        matched = UnitState(path="A/C", status="ready", asin=ASIN)
        self.assertEqual(web.cover_src(matched), f"/cover?asin={ASIN}&w=400")
        self.assertEqual(web.cover_src(UnitState(path="A/D", status="ready")), "")

    def test_discover_rows_ask_for_96(self):
        item = {"asin": ASIN, "title": "Third Book", "authors": ["A. Writer"], "hours": 9.5}
        self.assertIn(f"/cover?asin={ASIN}&amp;w=96", web._disc_row(item, "search"))
        self.assertNotIn("<img", web._disc_row({**item, "asin": ""}, "search"))
        panel = web._disc_book_panel(item, "search")
        self.assertIn(f"/cover?asin={ASIN}&amp;w=192", panel)
        self.assertNotIn("&amp;w=96", panel)
        wish = web._wishlist_row_html({"asin": ASIN, "title": "Third Book", "authors": ["A. Writer"],
                                       "added_at": 1_700_000_000, "status": "wanted"})
        self.assertIn(f"/cover?asin={ASIN}&amp;w=96", wish)


def hold_scale_slots(case: unittest.TestCase) -> None:
    """Take every ffmpeg scaling slot until the test ends, as two long downscales would."""
    for _ in range(covers.THUMB_SCALE_SLOTS):
        case.assertTrue(covers._SCALE_SLOTS.acquire(blocking=False))
        case.addCleanup(covers._SCALE_SLOTS.release)


class TestThumbLimits(ThumbDirCase):
    """audiobind-F13: thumbnails ran ffmpeg on every request thread at once, at full CPU priority, and
    listed the whole cache folder after each new one."""

    def sources(self, n: int) -> list[Path]:
        made = []
        for i in range(n):
            path = self.root / f"cover-{i}.jpg"
            path.write_bytes(ORIGINAL + bytes([i]))
            made.append(path)
        return made

    def test_busy_slots_send_original_without_waiting(self):
        calls = []
        hold_scale_slots(self)
        with mock.patch.object(covers, "_scale", stub_scale(calls)):
            with self.assertRaises(covers.ThumbBusy):
                covers.thumb_for(self.source, 96)
        self.assertEqual(calls, [])
        self.assertEqual(covers._THUMB_FAILED, {})  # busy is not a failure: the next visit scales it
        self.assertFalse(covers.thumb_path(self.source, 96).exists())

    def test_at_most_two_scale_at_once(self):
        gate = threading.Event()
        lock = threading.Lock()
        running = [0, 0]  # now, most at once

        def slow_scale(src, dst, width):
            with lock:
                running[0] += 1
                running[1] = max(running[1], running[0])
            gate.wait(10)
            with lock:
                running[0] -= 1
            Path(dst).write_bytes(THUMB)
            return True

        results: dict[int, object] = {}

        def ask(i, path):
            try:
                results[i] = covers.thumb_for(path, 96)
            except covers.ThumbBusy:
                results[i] = "busy"

        with mock.patch.object(covers, "_scale", slow_scale):
            threads = [threading.Thread(target=ask, args=(i, p)) for i, p in enumerate(self.sources(6))]
            for t in threads[:2]:
                t.start()
            deadline = time.monotonic() + 5
            while running[0] < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            for t in threads[2:]:
                t.start()
                t.join(5)  # a busy request returns at once, it does not queue behind the slow two
                self.assertFalse(t.is_alive())
            gate.set()
            for t in threads[:2]:
                t.join(10)
        self.assertEqual(running[1], 2)
        self.assertEqual(sorted(str(results[i]) for i in range(2, 6)), ["busy"] * 4)
        self.assertTrue(all(isinstance(results[i], Path) for i in range(2)))
        self.assertTrue(covers._SCALE_SLOTS.acquire(blocking=False))  # every slot was given back
        covers._SCALE_SLOTS.release()

    def test_slot_released_when_scale_raises(self):
        for _ in range(covers.THUMB_SCALE_SLOTS + 1):
            with mock.patch.object(covers, "_scale", raising_scale), self.assertRaises(RuntimeError):
                covers.thumb_for(self.source, 96)
        with mock.patch.object(covers, "_scale", stub_scale()):
            self.assertIsNotNone(covers.thumb_for(self.source, 192))

    def test_scale_runs_at_the_configured_nice(self):
        seen = []

        def run(cmd, **kwargs):
            seen.append(cmd)
            Path(cmd[-1]).write_bytes(THUMB)
            return mock.Mock(returncode=0)

        dst = self.root / "out.jpg"
        with mock.patch.object(covers.subprocess, "run", run):
            with mock.patch.object(covers, "effective_val", return_value=10):
                self.assertTrue(covers._scale(self.source, dst, 96))
            with mock.patch.object(covers, "effective_val", return_value=0):
                self.assertTrue(covers._scale(self.source, dst, 96))
        self.assertEqual(seen[0][:4], ["nice", "-n", "10", "ffmpeg"])
        self.assertEqual(seen[1][0], "ffmpeg")

    def test_cache_listed_once_per_batch(self):
        pruned = []
        with mock.patch.object(covers, "_scale", stub_scale()), \
                mock.patch.object(covers, "THUMB_PRUNE_EVERY", 3), \
                mock.patch.object(covers, "_THUMBS_SINCE_PRUNE", 3), \
                mock.patch.object(covers, "_prune_thumbs", lambda: pruned.append(1)):
            for path in self.sources(7):
                self.assertIsNotNone(covers.thumb_for(path, 96))
            covers.thumb_for(self.root / "cover-0.jpg", 96)  # already on disk: no new thumb, no listing
        self.assertEqual(len(pruned), 3)  # the 1st (a start may find it over-full), the 4th, the 7th


class TestCoverRouteBusy(CoverServer):
    def test_busy_sends_original_uncached(self):
        calls = []
        hold_scale_slots(self)
        with mock.patch.object(covers, "_scale", stub_scale(calls)):
            for route in (f"/cover?asin={ASIN}&w=96", "/cover?path=Book&w=96"):
                with self.subTest(route=route):
                    status, body, headers = self.get(route)
                    self.assertEqual((status, body), (200, ORIGINAL))
                    self.assertEqual(headers["Cache-Control"], "no-store")
                    self.assertIsNone(headers["ETag"])
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()

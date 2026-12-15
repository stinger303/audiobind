"""Series and Discover covers never leave a hole, and no page request waits on the network for one.

1a  every container that holds a catalogue cover carries the placeholder class (ab-cover-ph)
1b  the series page asks for its images a screenful ahead with one observer, disconnected on pagehide
1c  /cover answers from disk only: a cover that is not there is a 404 at once and one background download
    is queued per ASIN (the assertions read covers.WARMED and the worker, never a sleep)
"""

import re
import threading
import unittest
from html.parser import HTMLParser

from audiobind import catalog, covers, series, web
from audiobind.config import CONFIG
from audiobind.state import UnitState

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase

ASIN = "B005EHN61O"
JPEG = b"\xff\xd8\xff\xe0" + b"x" * 400 + b"\xff\xd9"
PLACEHOLDER = "ab-cover-ph"


class ImgAncestors(HTMLParser):
    """For each <img>, whether some element above it carries the placeholder class."""

    def __init__(self):
        super().__init__()
        self.stack: list[bool] = []
        self.imgs: list[bool] = []

    def handle_starttag(self, tag, attrs):
        classes = (dict(attrs).get("class") or "").split()
        if tag == "img":
            self.imgs.append(any(self.stack))
            return
        if tag not in ("br", "input", "hr", "meta", "link"):
            self.stack.append(PLACEHOLDER in classes)

    def handle_endtag(self, tag):
        if tag not in ("br", "input", "hr", "meta", "link", "img") and self.stack:
            self.stack.pop()


def img_cover_flags(html: str) -> list[bool]:
    parser = ImgAncestors()
    parser.feed(html)
    return parser.imgs


def tile(**extra) -> dict:
    return {"n": 3, "kind": "have", "title": "Third Book", "asin": ASIN, **extra}


def disc_item(**extra) -> dict:
    return {"asin": ASIN, "title": "Third Book", "authors": ["A. Writer"], "hours": 9.5, **extra}


class TestPlaceholderMarkup(unittest.TestCase):
    """1a: the placeholder is on every tile that renders a cover image."""

    def test_series_tiles_carry_the_placeholder(self):
        for label, html in (
            ("loose tile", web._series_tile(tile())),
            ("owned tile (a link)", web._series_tile(tile(kind="owned", path="ingest:x", has_output=True))),
            ("tile with no ASIN", web._series_tile(tile(asin=""))),
        ):
            with self.subTest(label):
                self.assertIn(PLACEHOLDER, html)
                self.assertTrue(all(img_cover_flags(html)), html)

    def test_series_list_rows_carry_the_placeholder(self):
        html = web._series_row({"asin": ASIN, "title": "Third Book", "owned": False}, "03", actions=False)
        self.assertIn(PLACEHOLDER, html)
        flags = img_cover_flags(html)
        self.assertEqual(flags, [True])

    def test_discover_rows_carry_the_placeholder(self):
        html = web._disc_row(disc_item(), "search")
        self.assertIn(PLACEHOLDER, html)
        self.assertEqual(img_cover_flags(html), [True])
        # no ASIN, no image to ask for - and still the placeholder, never an empty slot
        bare = web._disc_row(disc_item(asin=""), "search")
        self.assertIn(PLACEHOLDER, bare)
        self.assertEqual(img_cover_flags(bare), [])

    def test_wishlist_rows_share_the_tile(self):
        html = web._cover_box("/cover?asin=" + ASIN, "ab-disc-cov")
        self.assertEqual(img_cover_flags(html), [True])

    def test_the_new_markup_has_no_style_or_inline_handler(self):
        pieces = [
            web._series_tile(tile()),
            web._series_tile(tile(kind="owned", path="ingest:x", has_output=True)),
            web._series_row({"asin": ASIN, "title": "T", "owned": False}, "03", actions=False),
            web._disc_row(disc_item(), "search"),
            web._cover_box("/cover?asin=" + ASIN, "ab-disc-cov"),
        ]
        for html in pieces:
            with self.subTest(html=html[:60]):
                self.assertNotRegex(html, r"(?i)\sstyle\s*=")
                self.assertNotRegex(html, r"(?i)\sonclick\s*=")
                self.assertNotIn("javascript:", html)

    def test_the_stylesheet_defines_the_placeholder_as_classes(self):
        self.assertRegex(web.STYLES, r"\.ab-cover-ph\s*\{")
        self.assertRegex(web.STYLES, r"\.ab-cover-ph::before\s*\{")
        # an image with its own opaque background would hide the placeholder while it loads
        rule = re.search(r"\.ab-cover-ph img\s*\{([^}]*)\}", web.STYLES)
        self.assertIsNotNone(rule)
        self.assertIn("background:none", rule.group(1))


class TestPrefetchAhead(unittest.TestCase):
    """1b: one observer, a margin of a screenful, disconnected when the page goes."""

    def test_the_series_script_declares_one_observer_and_disconnects_it(self):
        script = web.SERIES_SCRIPT
        self.assertEqual(script.count("new IntersectionObserver("), 1)
        margin = re.search(r"rootMargin:\s*'(\d+)px", script)
        self.assertIsNotNone(margin)
        self.assertGreaterEqual(int(margin.group(1)), 600)
        self.assertIn(".disconnect()", script)
        self.assertIn("'pagehide'", script)
        self.assertIn("img.loading = 'eager'", script)
        self.assertIn("img.decode", script)

    def test_images_stay_lazy_and_nothing_polls_for_them(self):
        html = web._series_tile(tile())
        self.assertIn('loading="lazy"', html)
        # one observer, no timer loop for covers: the only interval-ish call in the cover block is none
        block = web.SERIES_SCRIPT.split("function abCoversAhead", 1)[1].split("function abSeriesBusy", 1)[0]
        self.assertNotIn("setInterval", block)
        self.assertNotIn("setTimeout", block)

    def test_the_observer_is_wired_to_the_page_load(self):
        script = web.SERIES_SCRIPT
        self.assertIn("addEventListener('DOMContentLoaded', abCoversAhead)", script)
        self.assertIn("addEventListener('pagehide', abCoversStop)", script)


class CoverRoute(LiveServerCase):
    def setUp(self):
        super().setUp()
        self._state_dir = CONFIG.state_dir
        CONFIG.state_dir = self.root / "state"  # the cover cache lives here, not in /config
        series.REFRESHER.join(10)
        covers.WARMED.clear()
        self.downloads: list[str] = []
        self._download = catalog.download
        self.gate = threading.Event()  # set = downloads may finish
        self.gate.set()
        self.state.save(UnitState(path="A/B", status="ready", asin=ASIN, title="B"))

        def download(url, destination):
            self.downloads.append(url)
            if not self.gate.wait(10):
                return False
            with open(destination, "wb") as handle:
                handle.write(JPEG)
            return True

        catalog.download = download
        self._product_images = catalog.product_images
        catalog.product_images = lambda asin: {}

    def tearDown(self):
        self.gate.set()
        series.REFRESHER.join(10)
        catalog.download = self._download
        catalog.product_images = self._product_images
        covers.WARMED.clear()
        CONFIG.state_dir = self._state_dir
        super().tearDown()


class TestCoverNeverFetchesOnTheRequestPath(CoverRoute):
    def test_a_missing_cover_is_a_404_while_the_download_is_still_blocked(self):
        self.gate.clear()  # the worker's download hangs until we say so: the request must not wait for it
        status, _ = self.request(f"/cover?asin={ASIN}", raw=True)
        self.assertEqual(status, 404)
        self.assertIn(ASIN, covers.WARMED)
        self.gate.set()
        series.REFRESHER.join(10)
        self.assertEqual(len(self.downloads), 1)

    def test_the_warmed_cover_serves_on_the_next_load(self):
        status, _ = self.request(f"/cover?asin={ASIN}", raw=True)
        self.assertEqual(status, 404)
        series.REFRESHER.join(10)
        status, body = self.request(f"/cover?asin={ASIN}", raw=True)
        self.assertEqual((status, body), (200, JPEG))

    def test_a_warm_is_queued_once_per_asin(self):
        queued = []
        original = series.REFRESHER.warm
        series.REFRESHER.warm = queued.append  # capture the task instead of running it
        try:
            for _ in range(5):
                self.assertEqual(self.request(f"/cover?asin={ASIN}", raw=True)[0], 404)
        finally:
            series.REFRESHER.warm = original
        self.assertEqual(len(queued), 1)
        self.assertEqual(list(covers.WARMED), [ASIN])
        self.assertEqual(self.downloads, [])  # nothing was fetched by the requests themselves

    def test_a_path_request_for_a_unit_without_cover_jpg_warms_its_asin(self):
        status, _ = self.request("/cover?path=A%2FB", raw=True)
        self.assertEqual(status, 404)
        self.assertIn(ASIN, covers.WARMED)

    def test_an_asin_nobody_listed_is_neither_queued_nor_fetched(self):
        for asin in ("B0NOTMINE1", "not-an-asin", "../../etc/passwd"):
            with self.subTest(asin=asin):
                self.assertEqual(self.request("/cover?asin=" + asin, raw=True)[0], 404)
        series.REFRESHER.join(10)
        self.assertEqual(dict(covers.WARMED), {})
        self.assertEqual(self.downloads, [])

    def test_a_cover_already_on_disk_is_served_without_a_warm(self):
        covers.cache_dir().mkdir(parents=True, exist_ok=True)
        covers.cached_path(ASIN).write_bytes(JPEG)
        status, body = self.request(f"/cover?asin={ASIN}", raw=True)
        self.assertEqual((status, body), (200, JPEG))
        self.assertEqual(dict(covers.WARMED), {})

    def test_the_404_is_not_cached_by_the_browser(self):
        import urllib.error
        import urllib.request

        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(f"{self.base}/cover?asin={ASIN}", timeout=10)
        self.assertEqual(caught.exception.code, 404)
        self.assertEqual(caught.exception.headers.get("Cache-Control"), "no-store")
        caught.exception.close()

    def test_a_failed_download_is_not_asked_for_again_while_the_miss_is_remembered(self):
        catalog.download = lambda url, destination: False  # the worker's download fails: a .miss is written
        self.assertEqual(self.request(f"/cover?asin={ASIN}", raw=True)[0], 404)
        series.REFRESHER.join(10)
        covers.WARMED.clear()  # even a fresh process would not retry inside the miss window
        self.assertFalse(covers.request_warm(self.state, ASIN))
        self.assertEqual(dict(covers.WARMED), {})


class TestWorkerKeepsSeriesRefreshesApart(unittest.TestCase):
    """The one worker takes cover tasks without changing what ``busy`` and ``schedule`` mean."""

    def test_a_warm_task_is_not_a_series_refresh(self):
        worker = series.Refresher()
        ran = threading.Event()
        worker.warm(ran.set)
        worker.join(10)
        self.assertTrue(ran.is_set())
        self.assertFalse(worker.busy)

    def test_a_second_series_request_is_still_dropped_while_one_is_queued(self):
        worker = series.Refresher()
        hold = threading.Event()
        original = series.refresh_one
        series.refresh_one = lambda state, job: hold.wait(10)
        try:
            self.assertTrue(worker.schedule(None, [{"key": "a"}]))
            self.assertTrue(worker.busy)
            self.assertFalse(worker.schedule(None, [{"key": "b"}]))
            hold.set()
            worker.join(10)
            self.assertFalse(worker.busy)
        finally:
            hold.set()
            series.refresh_one = original

    def test_a_task_queued_behind_a_series_refresh_runs_after_it(self):
        worker = series.Refresher()
        order = []
        original = series.refresh_one
        series.refresh_one = lambda state, job: order.append("series")
        try:
            worker.schedule(None, [{"key": "a"}])
            worker.warm(lambda: order.append("cover"))
            worker.join(10)
        finally:
            series.refresh_one = original
        self.assertEqual(order, ["series", "cover"])


if __name__ == "__main__":
    unittest.main()

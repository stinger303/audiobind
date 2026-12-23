"""AUDIT P1 quick wins - one class per item; every test name says which item (P1-n) it proves."""

import json
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from audiobind import catalog, web
from audiobind.config import CONFIG
from audiobind.control import CONTROL
from audiobind.state import State, UnitState

try:
    from live import LiveServerCase
    from test_manual_outcome import function_source
except ImportError:
    from tests.live import LiveServerCase
    from tests.test_manual_outcome import function_source

ASIN = "B005EHN61O"


class RawServerCase(LiveServerCase):
    """LiveServerCase plus byte-level requests (the framing and cache tests need to say exactly
    what is on the wire) and a restore of the process-wide CONTROL switches."""

    def setUp(self):
        super().setUp()
        self._switches = (CONTROL._dry_run, CONTROL._watcher_dry_run)
        CONTROL._paused.clear()

    def tearDown(self):
        CONTROL._dry_run, CONTROL._watcher_dry_run = self._switches
        CONTROL._paused.clear()
        CONTROL.clear_scan()
        super().tearDown()

    def raw(self, request: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", CONFIG.web_port), timeout=10) as sock:
            sock.sendall(request)
            data = b""
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                data += chunk
        self.settle()
        return data

    def reply(self, request: bytes) -> tuple[int, dict, bytes]:
        data = self.raw(request)
        head, _, body = data.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        headers = {}
        for line in lines[1:]:
            name, _, value = line.partition(": ")
            headers[name.lower()] = value
        return int(lines[0].split(" ")[1]), headers, body

    def host(self, cookie: bool = True) -> bytes:
        jar = f"Cookie: {self.cookie}\r\n" if cookie else ""
        return f"Host: 127.0.0.1:{CONFIG.web_port}\r\n{jar}".encode()

    def post_bytes(self, path: str, body: bytes, extra: bytes = b"", length: bytes | None = None,
                   cookie: bool = True, close: bool = True) -> tuple[int, dict, bytes]:
        """One POST. ``close=False`` leaves the connection to the server: a reply that comes back
        at all (rather than timing out) then proves the server itself closed it."""
        head = (b"POST " + path.encode() + b" HTTP/1.1\r\n" + self.host(cookie)
                + b"Content-Type: application/json\r\n")
        if cookie and b"origin:" not in extra.lower() and b"referer:" not in extra.lower():
            head += f"Origin: http://127.0.0.1:{CONFIG.web_port}\r\n".encode()  # P2-3: as a browser sends
        if length is not None:
            head += b"Content-Length: " + length + b"\r\n"
        tail = b"Connection: close\r\n" if close else b""
        return self.reply(head + extra + tail + b"\r\n" + body)

    def get(self, path: str, cookie: bool = True) -> tuple[int, dict, bytes]:
        return self.reply(b"GET " + path.encode() + b" HTTP/1.1\r\n" + self.host(cookie)
                          + b"Connection: close\r\n\r\n")


class DryRunBooleanTests(RawServerCase):
    """P1-1: dry_run / watcher_dry_run need an explicit JSON boolean."""

    SWITCHES = (("dry_run", "dry_run"), ("watcher_dry_run", "watcher_dry_run"))

    def test_p1_1_a_real_boolean_sets_the_switch_and_the_meta_row(self):
        for action, attr in self.SWITCHES:
            for value in (True, False, True):
                with self.subTest(action=action, value=value):
                    status, body = self.post({"action": action, "value": value}, path="/api/control")
                    self.assertEqual(status, 200, body)
                    self.assertIs(getattr(CONTROL, attr), value)
                    self.assertIs(self.state.get_meta(action), value)

    def test_p1_1_anything_but_a_boolean_is_a_400_and_changes_nothing(self):
        bad = {"missing": {}, "null": {"value": None}, "string": {"value": "false"},
               "zero": {"value": 0}, "one": {"value": 1}, "text_true": {"value": "true"}}
        for action, attr in self.SWITCHES:
            for current in (True, False):
                # establish a known state through the valid path, then try to move it
                self.post({"action": action, "value": current}, path="/api/control")
                for name, extra in bad.items():
                    with self.subTest(action=action, current=current, shape=name):
                        status, body = self.post({"action": action, **extra}, path="/api/control")
                        self.assertEqual(status, 400, body)
                        self.assertIn("error", body)
                        self.assertIs(getattr(CONTROL, attr), current)
                        self.assertIs(self.state.get_meta(action), current)

    def test_p1_1_a_refused_request_leaves_an_unset_switch_unset(self):
        CONTROL._dry_run = CONTROL._watcher_dry_run = None
        for action, _attr in self.SWITCHES:
            status, _ = self.post({"action": action}, path="/api/control")
            self.assertEqual(status, 400)
            self.assertIsNone(self.state.get_meta(action))
        self.assertIsNone(CONTROL._dry_run)
        self.assertIsNone(CONTROL._watcher_dry_run)


class RequestFramingTests(RawServerCase):
    """P1-2: ambiguous framing is a 400 + close before any handler runs."""

    PAUSE = b'{"action":"pause"}'

    def assert_untouched(self):
        self.assertFalse(CONTROL.paused)
        self.assertIsNone(self.state.get_meta("paused"))

    def refused(self, *args, **kwargs):
        """A refusal must come back although the client never asked to close: the server hung up."""
        status, headers, body = self.post_bytes(*args, close=False, **kwargs)
        self.assertEqual(status, 400, body)
        self.assertEqual(headers.get("connection"), "close")
        self.assert_untouched()

    def test_p1_2_transfer_encoding_is_refused_and_runs_nothing(self):
        chunked = b"12\r\n" + self.PAUSE + b"\r\n0\r\n\r\n"
        for extra in (b"Transfer-Encoding: chunked\r\n", b"Transfer-Encoding: identity\r\n"):
            with self.subTest(extra=extra):
                self.refused("/api/control", chunked, extra)

    def test_p1_2_transfer_encoding_beside_a_content_length_is_refused(self):
        self.refused("/api/control", self.PAUSE, b"Transfer-Encoding: chunked\r\n",
                     length=str(len(self.PAUSE)).encode())

    def test_p1_2_conflicting_content_lengths_are_refused(self):
        size = len(self.PAUSE)
        self.refused("/api/control", self.PAUSE, b"Content-Length: " + str(size + 4).encode() + b"\r\n",
                     length=str(size).encode())

    def test_p1_2_a_content_length_that_is_not_a_plain_integer_is_refused(self):
        for value in (b"-1", b"lots", b"+18", b"1.5", b"0x12", b"", b"18, 18", b"\xd9\xa1"):
            with self.subTest(value=value):
                self.refused("/api/control", self.PAUSE, length=value)

    def test_p1_2_the_same_content_length_twice_is_not_a_conflict(self):
        body = json.dumps({"action": "sort", "column": "title", "direction": "asc"}).encode()
        size = str(len(body)).encode()
        twice = b"Content-Length: " + size + b"\r\n"
        status, _, _ = self.post_bytes("/api/control", body, twice, length=size)
        self.assertEqual(status, 200)

    def test_p1_2_a_normal_post_still_works(self):
        status, _, body = self.post_bytes("/api/control", self.PAUSE, length=str(len(self.PAUSE)).encode())
        self.assertEqual(status, 200, body)
        self.assertTrue(CONTROL.paused)
        self.assertIs(self.state.get_meta("paused"), True)

    def test_p1_2_a_get_with_framing_trouble_is_refused_too(self):
        status, _, _ = self.reply(b"GET /api/state HTTP/1.1\r\n" + self.host()
                                  + b"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n")
        self.assertEqual(status, 400)

    def test_p1_2_the_body_cap_is_unchanged(self):
        status, _, _ = self.post_bytes("/api/control", b"{}", length=str(web.MAX_BODY + 1).encode())
        self.assertEqual(status, 413)
        self.assert_untouched()
        ok = json.dumps({"action": "scan", "pad": "x" * (web.MAX_BODY - 40)}).encode()
        status, _, _ = self.post_bytes("/api/control", ok, length=str(len(ok)).encode())
        self.assertEqual(status, 200)


class CachePolicyTests(RawServerCase):
    """P1-3: owner-specific responses are never stored; covers are private, not public."""

    NO_STORE = "private, no-store"

    def test_p1_3_an_authenticated_page_is_no_store(self):
        for path in ("/", "/settings", "/series", "/account"):
            with self.subTest(path=path):
                status, headers, _ = self.get(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers.get("cache-control"), self.NO_STORE)

    def test_p1_3_authenticated_json_is_no_store(self):
        for path in ("/api/state", "/api/series", "/api/units"):
            with self.subTest(path=path):
                status, headers, _ = self.get(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers.get("cache-control"), self.NO_STORE)
        body = b'{"action":"sort"}'
        status, headers, _ = self.post_bytes("/api/control", body, length=str(len(body)).encode())
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("cache-control"), self.NO_STORE)

    def test_p1_3_a_cover_is_private_never_public(self):
        image = self.root / "cover.jpg"
        image.write_bytes(b"\xff\xd8\xff\xe0 a cover")
        with mock.patch.object(web, "resolve_cover", return_value=image):
            for query in (f"asin={ASIN}", "path=Child/Echo%20Burning"):
                with self.subTest(query=query):
                    status, headers, body = self.get("/cover?" + query)
                    self.assertEqual(status, 200)
                    self.assertTrue(body.startswith(b"\xff\xd8"))
                    cache = headers.get("cache-control", "")
                    # 2026-12-19-web-14: a published cover is replaced in place on reconversion, so it
                    # is revalidated every time; a catalogue (ASIN) cover keeps its day cache
                    wanted = "private, no-cache" if query.startswith("path=") else "private, max-age="
                    self.assertTrue(cache.startswith(wanted), cache)
                    self.assertNotIn("public", cache)

    def test_p1_3_signed_out_answers_carry_the_policy_too(self):
        cases = (("/", 303), ("/api/state", 401), ("/cover?asin=" + ASIN, 401), ("/login", 200))
        for path, expected in cases:
            with self.subTest(path=path):
                status, headers, _ = self.get(path, cookie=False)
                self.assertEqual(status, expected)
                self.assertEqual(headers.get("cache-control"), self.NO_STORE)

    def test_p1_3_vary_on_compressed_answers_is_untouched(self):
        status, headers, _ = self.reply(b"GET / HTTP/1.1\r\n" + self.host()
                                        + b"Accept-Encoding: gzip\r\nConnection: close\r\n\r\n")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("content-encoding"), "gzip")
        self.assertEqual(headers.get("vary"), "Accept-Encoding")
        self.assertEqual(headers.get("cache-control"), self.NO_STORE)


DESCRIBE_JS = """
class El {
  constructor(tag) {
    this.tag = tag; this.children = []; this.dataset = {}; this._text = '';
    this.hidden = false; this.className = ''; this.found = {};
  }
  set textContent(v) { this._text = v; if (v === '') this.children = []; }
  get textContent() { return this._text; }
  appendChild(c) { this.children.push(c); return c; }
  querySelector(sel) { return this.found[sel] || null; }
  all() { return [this._text].concat(...this.children.map(c => c.all())); }
}
const document = {createElement: tag => new El(tag)};
function abSynMoreState() {}
%s
async function run(response) {
  const box = new El('div');
  box.dataset.path = 'Author/Book';
  box.found['.ab-bw-syn-lede'] = new El('p');
  box.found['.ab-bw-syn-body'] = new El('div');
  global.fetch = () => (response === 'down' ? Promise.reject(new Error('down')) : Promise.resolve(response));
  abLoadSynopsis({querySelector: sel => (sel === '.ab-bw-syn' ? box : null)});
  await new Promise(r => setTimeout(r, 30));
  const body = box.found['.ab-bw-syn-body'];
  const retry = body.children.length && body.children[0].children[0];
  return {loaded: box.dataset.loaded || '', text: body.all().join('|'),
          retry: retry ? retry.textContent : null, lede: box.found['.ab-bw-syn-lede'].textContent};
}
const reply = (status, payload) => ({ok: status < 400, status, json: () => Promise.resolve(payload)});
(async () => {
  const out = {};
  out.unavailable = await run(reply(503, {unavailable: true, error: 'x'}));
  out.server_error = await run(reply(500, {error: 'boom'}));
  out.ok_but_error_payload = await run(reply(200, {error: 'x'}));
  out.malformed = await run(reply(200, {summary: 5, paragraphs: 'no'}));
  out.not_an_object = await run(reply(200, null));
  out.network = await run('down');
  out.empty = await run(reply(200, {summary: '', paragraphs: []}));
  out.good = await run(reply(200, {summary: 'Pitch.', paragraphs: ['One.', 'Two.']}));
  console.log(JSON.stringify(out));
})();
"""


class SynopsisStateTests(RawServerCase):
    """P1-4: an unreachable catalogue is not "no description"."""

    def setUp(self):
        super().setUp()
        self.state.save(UnitState(path="Child/Echo Burning", status="review", title="Echo Burning",
                                  author="Lee Child", confidence="LOW", asin=ASIN, hours=14.5))

    def describe(self):
        return self.post({"action": "describe", "path": "Child/Echo Burning"})

    def test_p1_4_a_catalogue_failure_is_unavailable_not_empty(self):
        for failure in (catalog.CatalogUnavailable("down"), RuntimeError("boom"), OSError("net")):
            with self.subTest(failure=type(failure).__name__), \
                    mock.patch.object(catalog, "cached_book", return_value=None), \
                    mock.patch.object(catalog, "book_strict", side_effect=failure):
                status, body = self.describe()
            self.assertEqual(status, 503)
            self.assertIs(body.get("unavailable"), True)
            self.assertNotIn("paragraphs", body)

    def test_p1_4_a_real_outage_reaches_the_answer_not_just_a_patched_one(self):
        # the unpatched lookup path: the HTTP layer fails, the synopsis must say unavailable
        with mock.patch.object(catalog, "cached_book", return_value=None), \
                mock.patch.object(catalog, "_get_json", side_effect=catalog.CatalogUnavailable("down")):
            status, body = self.describe()
        self.assertEqual(status, 503)
        self.assertIs(body.get("unavailable"), True)

    def test_p1_4_an_edition_with_no_description_still_reads_as_empty(self):
        with mock.patch.object(catalog, "cached_book", return_value=None), \
                mock.patch.object(catalog, "book_strict", return_value={}):
            status, body = self.describe()
        self.assertEqual(status, 200)
        self.assertEqual(body, {"summary": "", "paragraphs": []})

    def test_p1_4_the_browser_checks_status_and_shape_and_offers_retry(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "synopsis.js"
            js.write_text(DESCRIBE_JS % function_source(web.SCRIPT, "abLoadSynopsis"), encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        for failure in ("unavailable", "server_error", "ok_but_error_payload", "malformed", "not_an_object",
                        "network"):
            with self.subTest(failure=failure):
                self.assertEqual(out[failure]["loaded"], "", "the loaded flag must be cleared for Retry")
                self.assertEqual(out[failure]["retry"], "Retry")
                self.assertNotIn("No description is recorded", out[failure]["text"])
        self.assertIn("No description is recorded for this edition.", out["empty"]["text"])
        self.assertIsNone(out["empty"]["retry"])
        self.assertEqual(out["empty"]["loaded"], "1")
        self.assertEqual(out["good"]["lede"], "Pitch.")
        self.assertIn("One.", out["good"]["text"])
        self.assertEqual(out["good"]["loaded"], "1")


class ExactRouteTests(RawServerCase):
    """P1-5: settings, series and control match the whole path."""

    def test_p1_5_every_documented_route_still_resolves(self):
        cases = [
            ("/api/settings", {}),
            ("/api/settings/", {}),
            ("/api/settings?x=1", {}),
            ("/api/series", {"action": "refresh"}),
            ("/api/series/", {"action": "refresh"}),
            ("/api/series/prefer", {"series": "x", "preference": "any"}),
            ("/api/control", {"action": "sort"}),
            ("/api/control/", {"action": "sort"}),
            ("/api/control?x=1", {"action": "sort"}),
        ]
        for path, payload in cases:
            with self.subTest(path=path), \
                    mock.patch.object(web, "_series_shelf", return_value=web._EMPTY_SHELF):
                status, body = self.request(path, payload)
                # a handler may answer 404 for its own reasons (an unknown series); the router's
                # "not here" answer is the one that must not appear
                self.assertNotIn("not here any more", str(body.get("error", "")), (path, status))

    def test_p1_5_a_near_miss_on_control_is_a_404_and_changes_nothing(self):
        for path in ("/api/controls", "/api/control/pause", "/api/control-pause", "/api/controlx",
                     "/api/control//pause", "/api/Control"):
            with self.subTest(path=path):
                status, _ = self.request(path, {"action": "pause"})
                self.assertEqual(status, 404)
                self.assertFalse(CONTROL.paused)
                self.assertIsNone(self.state.get_meta("paused"))

    def test_p1_5_a_near_miss_on_settings_is_a_404_and_changes_nothing(self):
        self.state.set_meta("setting_watch_interval", 90)
        for path in ("/api/settingsx", "/api/settings/reset", "/api/settings-old"):
            with self.subTest(path=path):
                status, _ = self.request(path, {"reset": True})
                self.assertEqual(status, 404)
                self.assertEqual(self.state.get_meta("setting_watch_interval"), 90)

    def test_p1_5_a_near_miss_on_series_is_a_404_and_runs_nothing(self):
        for path in ("/api/seriesx", "/api/series/refresh", "/api/series/prefer/x", "/api/series/preferx"):
            with self.subTest(path=path), mock.patch.object(web, "_series_shelf") as shelf, \
                    mock.patch.object(self.state, "set_owned_mark") as mark:
                status, _ = self.request(path, {"action": "refresh", "series": "x", "preference": "any"})
                self.assertEqual(status, 404)
                shelf.assert_not_called()
                mark.assert_not_called()


class SortPairTests(RawServerCase):
    """P1-6: column and direction are written and read as one pair."""

    PAIRS = (("title", "asc"), ("status", "desc"))

    def sort(self, column, direction):
        return self.post({"action": "sort", "column": column, "direction": direction}, path="/api/control")

    def test_p1_6_the_pair_is_one_write_and_one_read(self):
        with mock.patch.object(State, "set_meta", side_effect=AssertionError("separate write")), \
                mock.patch.object(State, "get_meta", side_effect=AssertionError("separate read")):
            status, body = self.sort("title", "asc")
            self.assertEqual(status, 200, body)
            self.assertEqual(web.read_sort(self.state), ("title", "asc"))

    def test_p1_6_concurrent_opposing_updates_leave_one_coherent_pair(self):
        seen = []
        stop = threading.Event()

        def reader():
            while not stop.is_set():
                seen.append(web.read_sort(self.state))

        def writer(pair):
            for _ in range(25):
                self.sort(*pair)

        watcher = threading.Thread(target=reader)
        watcher.start()
        writers = [threading.Thread(target=writer, args=(pair,)) for pair in self.PAIRS]
        for t in writers:
            t.start()
        for t in writers:
            t.join()
        stop.set()
        watcher.join()
        allowed = set(self.PAIRS) | {("scan", "desc")}  # the default before the first write lands
        self.assertTrue(seen)
        self.assertLessEqual(set(seen), allowed)
        self.assertIn(web.read_sort(self.state), set(self.PAIRS))

    def test_p1_6_a_legacy_two_row_store_still_reads(self):
        self.state.set_meta("sort_column", "title")
        self.state.set_meta("sort_dir", "asc")
        self.assertEqual(web.read_sort(self.state), ("title", "asc"))
        self.state.set_meta("sort_dir", "sideways")  # a damaged half of the pair falls back alone
        self.assertEqual(web.read_sort(self.state), ("title", "desc"))
        self.state.set_meta("sort_column", ["nope"])
        self.assertEqual(web.read_sort(self.state), ("scan", "desc"))

    def test_p1_6_an_invalid_pair_is_a_400_and_writes_nothing(self):
        self.sort("title", "asc")
        for column, direction in (("nope", "asc"), ("title", "up"), ("", "asc"), ("title", "")):
            with self.subTest(column=column, direction=direction):
                status, _ = self.sort(column, direction)
                self.assertEqual(status, 400)
                self.assertEqual(web.read_sort(self.state), ("title", "asc"))

    def test_p1_6_a_failed_write_leaves_the_old_pair_whole(self):
        self.sort("title", "asc")
        with self.assertRaises(TypeError):
            self.state.set_meta_many({"sort_column": "status", "sort_dir": object()})
        self.assertEqual(web.read_sort(self.state), ("title", "asc"))


class RedownloadConfirmationTests(RawServerCase):
    """P1-7: "queued" is said only for a row confirmed pending."""

    def setUp(self):
        super().setUp()
        # 2026-12-17-ux-8: Re-download is offered only where a watcher can fetch the copy
        watching = mock.patch.object(web.watcher_mod, "configured", return_value=True)
        watching.start()
        self.addCleanup(watching.stop)
        self.state.save(UnitState(path="Child/Echo Burning", status="review", title="Echo Burning",
                                  author="Lee Child", confidence="LOW", asin=ASIN, hours=14.5))

    def redownload(self):
        return self.post({"action": "redownload", "path": "Child/Echo Burning"})

    def seed(self, status):
        self.state.wishlist_add({"asin": ASIN, "title": "Echo Burning", "origin": "search"})
        if status != "wanted":
            with self.state._lock:
                self.state.connection.execute("UPDATE wishlist SET status = ? WHERE asin = ?", (status, ASIN))

    def test_p1_7_the_happy_path_still_queues(self):
        status, body = self.redownload()
        self.assertEqual(status, 200, body)
        self.assertTrue(body["message"].startswith("queued for a fresh download"), body["message"])
        self.assertEqual(self.state.wishlist_get(ASIN)["status"], "wanted")
        for old, said in (("in_library", "queued again"), ("downloaded", "queued again"),
                          ("not_found", "queued again"), ("error", "queued again"),
                          ("wanted", "already waiting")):
            with self.subTest(old=old):
                self.state.wishlist_remove(ASIN)
                self.seed(old)
                status, body = self.redownload()
                self.assertEqual(status, 200, body)
                self.assertTrue(body["message"].startswith(said), body["message"])
                self.assertEqual(body["wishlist_status"], "wanted")
                self.assertEqual(self.state.wishlist_get(ASIN)["status"], "wanted")

    def test_p1_7_a_removal_between_the_read_and_the_transition_is_reported_honestly(self):
        self.seed("in_library")
        real_get = self.state.wishlist_get

        def get_then_lose_the_row(asin):
            row = real_get(asin)
            self.state.wishlist_remove(asin)  # another tab removes it right after this read
            return row

        with mock.patch.object(self.state, "wishlist_get", side_effect=get_then_lose_the_row):
            status, body = self.redownload()
        self.assertEqual(status, 409, body)
        self.assertIn("removed", body["error"])
        self.assertNotIn("message", body)
        self.assertIsNone(real_get(ASIN))
        self.assertEqual(self.state.wishlist_count(), 0)

    def test_p1_7_a_removal_right_after_a_fresh_add_is_reported_and_leaves_no_row(self):
        real_add = self.state.wishlist_add  # P3-replace: the action inserts through state.wishlist_add

        def add_then_lose_the_row(item):
            added = real_add(item)
            self.state.wishlist_remove(ASIN)
            return added

        with mock.patch.object(self.state, "wishlist_add", side_effect=add_then_lose_the_row):
            status, body = self.redownload()
        self.assertEqual(status, 409, body)
        self.assertIn("removed", body["error"])
        self.assertEqual(self.state.wishlist_count(), 0)

    def test_p1_7_the_state_transition_reports_every_outcome(self):
        self.assertEqual(self.state.wishlist_redownload(ASIN), ("removed", None))
        self.assertEqual(self.state.wishlist_count(), 0)  # asking about a missing row creates none
        for old, outcome in (("wanted", "pending"), ("in_library", "requeued"), ("downloading", "requeued"),
                             ("downloaded", "requeued"), ("not_found", "retried"), ("error", "retried")):
            with self.subTest(old=old):
                self.state.wishlist_remove(ASIN)
                self.seed(old)
                got, row = self.state.wishlist_redownload(ASIN)
                self.assertEqual(got, outcome)
                self.assertEqual(row["status"], "wanted")
        self.state.wishlist_remove(ASIN)
        self.seed("mystery")
        got, row = self.state.wishlist_redownload(ASIN)
        self.assertEqual(got, "conflict")
        self.assertEqual(row["status"], "mystery")

    def test_p1_7_a_conflicting_state_is_a_409_naming_it(self):
        self.seed("mystery")
        status, body = self.redownload()
        self.assertEqual(status, 409, body)
        self.assertIn("mystery", body["error"])
        self.assertEqual(self.state.wishlist_get(ASIN)["status"], "mystery")

    def race_once(self):
        """One removal racing one re-download, released together; the re-download's answer."""
        results = []
        gate = threading.Barrier(2)

        def remover():
            gate.wait()
            self.state.wishlist_remove(ASIN)

        def asker():
            gate.wait()
            results.append(self.state.wishlist_redownload(ASIN))

        threads = [threading.Thread(target=remover), threading.Thread(target=asker)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return results[0]

    def test_p1_7_concurrent_removal_and_redownload_never_leave_an_orphan_or_a_false_queue(self):
        for round_ in range(20):
            self.state.wishlist_remove(ASIN)
            self.seed("in_library")
            outcome, row = self.race_once()
            final = self.state.wishlist_get(ASIN)
            with self.subTest(round=round_, outcome=outcome):
                self.assertIsNone(final)  # the removal always wins in the end: no orphan
                if outcome == "removed":
                    self.assertIsNone(row)
                else:  # queued (and confirmed) before the removal landed
                    self.assertEqual(outcome, "requeued")
                    self.assertEqual(row["status"], "wanted")


if __name__ == "__main__":
    unittest.main()

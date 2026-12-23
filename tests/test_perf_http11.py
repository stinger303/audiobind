"""PERF-HTTP11: the UI is served over HTTP/1.1 keep-alive, framed by Content-Length, and gzip-compressed
for clients that ask. Transport only: what a page says does not change."""

import gzip
import http.client
import json
import pathlib
import socket
import threading
import time
import unittest
from unittest import mock

from audiobind import web
from audiobind.config import CONFIG

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase


def read_response(sock: socket.socket) -> tuple[bytes, dict, bytes]:
    """(status line, {lowercased header: value}, body) of ONE response, framed by its Content-Length.
    Fails the test (rather than hanging) when the response has no Content-Length."""
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(65536)
        if not chunk:
            raise AssertionError(f"connection closed before the headers ended: {buf!r}")
        buf += chunk
    head, _, rest = buf.partition(b"\r\n\r\n")
    lines = head.split(b"\r\n")
    headers = {}
    for line in lines[1:]:
        name, _, value = line.decode("latin-1").partition(":")
        headers[name.strip().lower()] = value.strip()
    if "content-length" not in headers:
        raise AssertionError(f"response without Content-Length: {lines[0]!r} {headers}")
    length = int(headers["content-length"])
    while len(rest) < length:
        chunk = sock.recv(65536)
        if not chunk:
            break
        rest += chunk
    return lines[0], headers, rest[:length]


class GzipHelperTests(unittest.TestCase):
    def test_accept_encoding_parsing(self):
        self.assertTrue(web.accepts_gzip("gzip, deflate, br, zstd"))
        self.assertTrue(web.accepts_gzip("deflate, GZIP;q=0.5"))
        self.assertTrue(web.accepts_gzip("*"))
        self.assertFalse(web.accepts_gzip(""))
        self.assertFalse(web.accepts_gzip("br, deflate"))
        self.assertFalse(web.accepts_gzip("gzip;q=0"))
        self.assertFalse(web.accepts_gzip("*, gzip;q=0"))
        self.assertFalse(web.accepts_gzip("gzip;q=bogus"))

    def test_protocol_is_http11(self):
        self.assertEqual(web.Handler.protocol_version, "HTTP/1.1")


class Http11LiveTests(LiveServerCase):
    def setUp(self):
        super().setUp()
        self.socks = []

    def tearDown(self):
        # a kept-alive socket holds its handler open; close ours before settle() counts them
        for sock in self.socks:
            sock.close()
        super().tearDown()

    def connect(self) -> socket.socket:
        sock = socket.create_connection(("127.0.0.1", CONFIG.web_port), timeout=10)
        self.socks.append(sock)
        return sock

    def raw(self, sock, method, path, headers=None, body=b""):
        lines = [f"{method} {path} HTTP/1.1", f"Host: 127.0.0.1:{CONFIG.web_port}", f"Cookie: {self.cookie}"]
        lines += [f"{k}: {v}" for k, v in (headers or {}).items()]
        if body:
            lines.append(f"Content-Length: {len(body)}")
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode() + body)
        return read_response(sock)

    def test_two_gets_over_one_http_client_connection(self):
        conn = http.client.HTTPConnection("127.0.0.1", CONFIG.web_port, timeout=10)
        self.socks.append(conn)
        headers = {"Cookie": self.cookie}
        conn.request("GET", "/api/state", headers=headers)
        first = conn.getresponse()
        self.assertEqual(first.status, 200)
        self.assertEqual(first.version, 11)
        json.loads(first.read())
        sock = conn.sock
        self.assertIsNotNone(sock, "the server closed a kept-alive connection")
        conn.request("GET", "/", headers=headers)
        second = conn.getresponse()
        self.assertEqual(second.status, 200)
        self.assertIn(b"<html", second.read().lower())
        self.assertIs(conn.sock, sock, "the second request opened a new connection")

    def test_several_requests_reuse_one_socket(self):
        sock = self.connect()
        for path in ("/", "/api/state", "/series", "/settings", "/cover?asin=B000000000", "/api/units"):
            status, headers, _ = self.raw(sock, "GET", path)
            self.assertNotEqual(headers.get("connection"), "close", path)
            self.assertIn(status.split()[1], (b"200", b"404"), path)

    def test_gzip_when_asked_and_identical_bytes_after_decompression(self):
        sock = self.connect()
        _, plain_headers, plain = self.raw(sock, "GET", "/series")
        _, gz_headers, packed = self.raw(sock, "GET", "/series", {"Accept-Encoding": "gzip, deflate, br"})
        self.assertNotIn("content-encoding", plain_headers)
        self.assertEqual(gz_headers.get("content-encoding"), "gzip")
        self.assertEqual(gz_headers.get("vary"), "Accept-Encoding")
        self.assertEqual(int(gz_headers["content-length"]), len(packed))
        self.assertLess(len(packed), len(plain))
        self.assertEqual(gzip.decompress(packed), plain)
        _, json_headers, packed_json = self.raw(sock, "GET", "/api/state", {"Accept-Encoding": "gzip"})
        if len(gzip.decompress(packed_json) if json_headers.get("content-encoding") else packed_json) >= 1024:
            self.assertEqual(json_headers.get("content-encoding"), "gzip")

    def test_small_bodies_are_not_compressed(self):
        sock = self.connect()
        _, headers, body = self.raw(sock, "GET", "/api/nothing-here", {"Accept-Encoding": "gzip"})
        self.assertLess(len(body), web.GZIP_MIN)
        self.assertNotIn("content-encoding", headers)

    def test_no_gzip_client_gets_todays_response(self):
        """Without Accept-Encoding the response is what the server sent before: the same body bytes and
        the same header set. (The status line now names HTTP/1.1 - that is the protocol change itself.)"""
        sock = self.connect()
        _, headers, body = self.raw(sock, "GET", "/series")
        page = web.render_series(self.state).encode()
        self.assertEqual(body, page)
        self.assertEqual(
            sorted(headers),
            # P1-3: an owner-specific page now also says it is never stored; P4: and that it is
            # a page that may be compressed, so a cache keys it on Accept-Encoding
            sorted(["server", "date", "content-type", "content-length", "cache-control", "vary"]
                   + [n.lower() for n, _ in web.SECURITY_HEADERS]),
        )

    def test_http10_client_is_answered_and_closed_as_before(self):
        sock = self.connect()
        sock.sendall(f"GET /series HTTP/1.0\r\nHost: 127.0.0.1\r\nCookie: {self.cookie}\r\n\r\n".encode())
        data = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
        head, _, body = data.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.1 200"))
        self.assertNotIn(b"Content-Encoding", head)
        self.assertNotIn(b"Connection:", head)
        self.assertEqual(body, web.render_series(self.state).encode())

    def test_cover_is_never_compressed(self):
        cover = self.root / "cover.jpg"
        cover.write_bytes(b"\xff\xd8" + b"A" * 20000)  # very compressible, and still not gzipped
        with mock.patch.object(web, "resolve_cover", return_value=pathlib.Path(cover)):
            sock = self.connect()
            _, headers, body = self.raw(sock, "GET", "/cover?asin=B005EHN61O", {"Accept-Encoding": "gzip"})
        self.assertEqual(headers["content-type"], "image/jpeg")
        self.assertNotIn("content-encoding", headers)
        self.assertEqual(headers["cache-control"], "private, max-age=86400")  # P1-3: never public
        self.assertEqual(body, cover.read_bytes())

    def test_published_cover_revalidates_with_a_bodiless_304_on_a_kept_alive_connection(self):
        """2026-12-19-web-14: /cover?path= must be asked again (a reconversion replaces the file under
        the same URL); an unchanged cover is a 304 with no body and no Content-Length, and the
        connection still frames the next answer."""
        cover = self.root / "cover.jpg"
        cover.write_bytes(b"\xff\xd8" + b"A" * 2000)
        conn = http.client.HTTPConnection("127.0.0.1", CONFIG.web_port, timeout=10)
        self.socks.append(conn)
        with mock.patch.object(web, "resolve_cover", return_value=pathlib.Path(cover)):
            conn.request("GET", "/cover?path=A%2FB", headers={"Cookie": self.cookie})
            first = conn.getresponse()
            self.assertEqual(first.status, 200)
            self.assertEqual(first.read(), cover.read_bytes())
            self.assertEqual(first.getheader("Cache-Control"), "private, no-cache")
            tag = first.getheader("ETag")
            self.assertTrue(tag)
            conn.request("GET", "/cover?path=A%2FB", headers={"Cookie": self.cookie, "If-None-Match": tag})
            again = conn.getresponse()
            self.assertEqual(again.status, 304)
            self.assertIsNone(again.getheader("Content-Length"))
            self.assertEqual(again.getheader("ETag"), tag)
            self.assertEqual(again.read(), b"")
            cover.write_bytes(b"\xff\xd8" + b"B" * 3000)  # reconverted: the same URL, a new picture
            conn.request("GET", "/cover?path=A%2FB", headers={"Cookie": self.cookie, "If-None-Match": tag})
            changed = conn.getresponse()
            self.assertEqual(changed.status, 200)
            self.assertEqual(changed.read(), cover.read_bytes())
            self.assertNotEqual(changed.getheader("ETag"), tag)

    def test_every_page_path_response_carries_content_length(self):
        sock = self.connect()
        for method, path, extra, code in (
            ("GET", "/", {}, b"200"),
            ("GET", "/series", {"Accept-Encoding": "gzip"}, b"200"),
            ("GET", "/login", {}, b"303"),  # signed-in setup is done: /login -> /setup or the page
            ("GET", "/api/control", {}, b"405"),
        ):
            status, headers, _ = self.raw(sock, method, path, extra)
            self.assertIn("content-length", headers, (path, status))
            if path != "/login":
                self.assertEqual(status.split()[1], code, path)
        anon = self.connect()
        anon.sendall(f"GET /api/state HTTP/1.1\r\nHost: 127.0.0.1:{CONFIG.web_port}\r\n\r\n".encode())
        status, headers, _ = read_response(anon)
        self.assertEqual(status.split()[1], b"401")
        self.assertIn("content-length", headers)
        anon.sendall(f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{CONFIG.web_port}\r\n\r\n".encode())
        status, headers, _ = read_response(anon)
        self.assertEqual(status.split()[1], b"303")
        self.assertIn("content-length", headers)

    def test_head_is_framed_like_get_without_a_body(self):
        sock = self.connect()
        _, get_headers, body = self.raw(sock, "GET", "/series")
        sock.sendall(
            f"HEAD /series HTTP/1.1\r\nHost: 127.0.0.1:{CONFIG.web_port}\r\n"
            f"Cookie: {self.cookie}\r\n\r\n".encode()
        )
        data = b""
        while b"\r\n\r\n" not in data:
            data += sock.recv(65536)
        head, _, after = data.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.1 200"), head[:40])
        self.assertIn(f"Content-Length: {len(body)}".encode(), head)
        self.assertEqual(after, b"")
        # no body followed: the next request's answer is the next thing on the socket
        status, _, _ = self.raw(sock, "GET", "/api/state")
        self.assertEqual(status.split()[1], b"200")

    def test_refused_post_with_unread_body_closes_the_connection(self):
        """A 401 answered before the body was read must not leave the body to be parsed as a request."""
        sock = self.connect()
        body = b'{"action":"pause"}GET /smuggled HTTP/1.1\r\n\r\n'
        sock.sendall(
            f"POST /api/control HTTP/1.1\r\nHost: 127.0.0.1:{CONFIG.web_port}\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body
        )
        status, headers, _ = read_response(sock)
        self.assertEqual(status.split()[1], b"401")
        self.assertEqual(headers.get("connection"), "close")
        sock.settimeout(5)
        self.assertEqual(sock.recv(100), b"")

    def test_post_with_bad_content_length_closes_the_connection(self):
        sock = self.connect()
        sock.sendall(
            f"POST /api/control HTTP/1.1\r\nHost: 127.0.0.1:{CONFIG.web_port}\r\nCookie: {self.cookie}\r\n"
            f"Origin: http://127.0.0.1:{CONFIG.web_port}\r\n"
            "Content-Type: application/json\r\nContent-Length: abc\r\n\r\n{}".encode()
        )
        status, headers, _ = read_response(sock)
        self.assertIn(status.split()[1], (b"400", b"403"))
        self.assertEqual(headers.get("connection"), "close")

    def test_read_post_keeps_the_connection(self):
        sock = self.connect()
        origin = {"Origin": f"http://127.0.0.1:{CONFIG.web_port}", "Content-Type": "application/json"}
        status, headers, body = self.raw(sock, "POST", "/api/control", origin, b'{"action":"bogus"}')
        self.assertEqual(status.split()[1], b"400", body)
        self.assertNotEqual(headers.get("connection"), "close")
        status, _, _ = self.raw(sock, "GET", "/api/state")
        self.assertEqual(status.split()[1], b"200")

    def test_connection_close_request_is_honoured(self):
        sock = self.connect()
        status, headers, _ = self.raw(sock, "GET", "/api/state", {"Connection": "close"})
        self.assertEqual(status.split()[1], b"200")
        self.assertEqual(headers.get("connection"), "close")
        sock.settimeout(5)
        self.assertEqual(sock.recv(100), b"")

    def test_unsupported_method_is_framed_and_closed(self):
        sock = self.connect()
        sock.sendall(
            f"PUT / HTTP/1.1\r\nHost: 127.0.0.1:{CONFIG.web_port}\r\nContent-Length: 0\r\n\r\n".encode()
        )
        status, headers, _ = read_response(sock)
        self.assertEqual(status.split()[1], b"501")
        self.assertEqual(headers.get("connection"), "close")


class Quiet(web.Handler):
    HEADER_DEADLINE = 0.5

    def do_GET(self):  # noqa: N802
        if self.path == "/silent":
            return  # a handler that forgets to answer
        self._send(200, b"ok", "text/plain")

    def log_message(self, *args):
        pass


class CapAndSilenceTests(unittest.TestCase):
    def setUp(self):
        self.server = web.BoundedServer(("127.0.0.1", 0), Quiet, 1)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]

    def test_503_from_the_cap_carries_content_length(self):
        held = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(held.close)
        end = time.time() + 5
        while self.server.open_connections() < 1 and time.time() < end:
            time.sleep(0.01)
        extra = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(extra.close)
        status, headers, _ = read_response(extra)
        self.assertEqual(status.split()[1], b"503")
        self.assertEqual(headers["content-length"], "0")

    def test_a_handler_that_never_answers_closes_instead_of_hanging(self):
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(sock.close)
        sock.sendall(b"GET /silent HTTP/1.1\r\nHost: localhost\r\n\r\n")
        started = time.monotonic()
        self.assertEqual(sock.recv(100), b"")
        self.assertLess(time.monotonic() - started, 0.4, "closed by the idle deadline, not by the handler")

    def test_idle_keep_alive_is_closed_by_the_header_deadline(self):
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.addCleanup(sock.close)
        sock.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
        status, _, body = read_response(sock)
        self.assertEqual((status.split()[1], body), (b"200", b"ok"))
        self.assertEqual(sock.recv(100), b"")  # idle past HEADER_DEADLINE: the slot comes back
        end = time.time() + 5
        while self.server.open_connections() and time.time() < end:
            time.sleep(0.01)
        self.assertEqual(self.server.open_connections(), 0)


if __name__ == "__main__":
    unittest.main()

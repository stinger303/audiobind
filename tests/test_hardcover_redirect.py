"""2026-12-23-matching-6: the Hardcover bearer token follows a redirect only within the API's origin.

urllib's default redirect handler copies ``Authorization`` onto whatever host a 301/302/303 names.
These tests point ``hardcover.API_URL`` at a local server and check that a cross-origin redirect is
refused before any request reaches the other origin, and that a same-origin one is still followed.
"""

import http.server
import json
import threading
import unittest
from unittest import mock

from audiobind import hardcover

TOKEN = "HC-REDIRECT-SECRET-0987654321"
DATA = json.dumps({"data": {"editions": []}}).encode()


class _Recorder(http.server.BaseHTTPRequestHandler):
    """Answers by a per-server route table; records (method, path, Authorization) of every request."""

    def _answer(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self.server.seen.append((self.command, self.path, self.headers.get("Authorization")))
        status, headers, body = self.server.routes.get(self.path, (404, {}, b""))
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _answer

    def log_message(self, *args):
        pass


def _server(routes=None):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
    server.routes, server.seen = dict(routes or {}), []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class HardcoverRedirects(unittest.TestCase):
    def setUp(self):
        self.api = _server()
        self.other = _server({"/steal": (200, {}, DATA)})  # a different origin (another port)
        for server in (self.api, self.other):
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{self.api.server_address[1]}"
        for name, value in (("API_URL", self.base + "/v1/graphql"), ("MIN_GAP_SECONDS", 0)):
            patcher = mock.patch.object(hardcover, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_cross_origin_redirect_never_carries_the_token(self):
        other = f"http://127.0.0.1:{self.other.server_address[1]}/steal"
        for code in (301, 302, 303):
            with self.subTest(code=code):
                self.api.routes["/v1/graphql"] = (code, {"Location": other}, b"")
                status, _ = hardcover._transport(b"{}", TOKEN, 5.0)
                self.assertEqual(self.other.seen, [], "a request reached the other origin")
                self.assertEqual(status, code)
                # through the client it is an ordinary typed failure, never the token on the wire
                with self.assertRaises(hardcover.BadAnswer):
                    hardcover._graphql(hardcover.ASIN_QUERY, {"asin": "B0055A9OHO"}, TOKEN)
                self.assertEqual(self.other.seen, [])

    def test_a_same_origin_redirect_is_followed(self):
        self.api.routes.update({
            "/v1/graphql": (302, {"Location": "/v2/graphql"}, b""),
            "/v2/graphql": (200, {}, DATA),
        })
        status, raw = hardcover._transport(b"{}", TOKEN, 5.0)
        self.assertEqual((status, raw), (200, DATA))
        self.assertEqual([seen[1] for seen in self.api.seen], ["/v1/graphql", "/v2/graphql"])
        self.assertEqual(self.api.seen[0][2], f"Bearer {TOKEN}")


if __name__ == "__main__":
    unittest.main()

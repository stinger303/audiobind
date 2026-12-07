"""AUDIT-TOP5-4: the ABS token follows a redirect only within the configured origin."""

import http.server
import json
import threading
import unittest

from audiobind import absscan, config

TOKEN = "abs-secret-token"


class _Recorder(http.server.BaseHTTPRequestHandler):
    """Answers by a per-server route table; records (method, path, Authorization) of every request."""

    def _answer(self):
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


LIBRARIES = json.dumps({"libraries": [{"id": "lib1", "name": "Books"}]}).encode()


class AbsRedirects(unittest.TestCase):
    def setUp(self):
        self.saved = (config.CONFIG.abs_url, config.CONFIG.abs_token)
        self.addCleanup(self.restore)
        self.abs = _server()
        self.other = _server({"/steal": (200, {}, LIBRARIES)})  # a different origin (another port)
        for server in (self.abs, self.other):
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{self.abs.server_address[1]}"
        config.CONFIG.abs_url, config.CONFIG.abs_token = self.base, TOKEN

    def restore(self):
        config.CONFIG.abs_url, config.CONFIG.abs_token = self.saved

    def test_a_same_origin_redirect_is_followed(self):
        self.abs.routes.update({
            "/api/libraries": (302, {"Location": "/abs/api/libraries"}, b""),
            "/abs/api/libraries": (200, {}, LIBRARIES),
        })
        self.assertEqual(absscan.check(), (True, "Connected. Libraries: Books"))
        self.assertEqual([seen[1] for seen in self.abs.seen], ["/api/libraries", "/abs/api/libraries"])

    def test_a_cross_origin_redirect_never_carries_the_token(self):
        other = f"http://127.0.0.1:{self.other.server_address[1]}/steal"
        self.abs.routes["/api/libraries"] = (302, {"Location": other}, b"")
        works, message = absscan.check()
        self.assertEqual(self.other.seen, [], "a request reached the other origin")
        # an ordinary failure, in the existing wording - not a traceback
        self.assertFalse(works)
        self.assertEqual(message, "Audiobookshelf answered 302.")
        self.assertEqual(absscan.request_scan(), "Audiobookshelf answered 302.")
        absscan.scan_quietly()
        self.assertEqual(self.other.seen, [])


if __name__ == "__main__":
    unittest.main()

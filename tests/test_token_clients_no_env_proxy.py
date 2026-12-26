"""audiobind-F05: the Hardcover and Audiobookshelf token clients never use a proxy from the environment.

urllib's default ``ProxyHandler`` reads HTTP_PROXY/HTTPS_PROXY/ALL_PROXY when the opener is built, i.e.
when the module is imported. So each case runs in a fresh interpreter whose environment points
``http_proxy`` at a local recorder before ``audiobind`` is imported, then sends one request to a
second local server standing in for the API. The proxy must see nothing; the API must see the token.
"""

import os
import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOKEN = "F05-PROXY-SECRET-1234567890"

CHILD = r"""
import http.server, json, sys, threading

class Recorder(http.server.BaseHTTPRequestHandler):
    def _answer(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self.server.seen.append([self.command, self.path, self.headers.get("Authorization")])
        body = self.server.body
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    do_GET = do_POST = _answer
    def log_message(self, *args):
        pass

def serve(body):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    server.seen, server.body = [], body
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server

import os
api = serve(json.dumps({"data": {"editions": []}, "libraries": []}).encode())
proxy = serve(b"{}")
proxy_url = "http://127.0.0.1:%d" % proxy.server_address[1]
for name in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
    os.environ[name] = proxy_url
for name in ("no_proxy", "NO_PROXY"):
    os.environ.pop(name, None)

base = "http://127.0.0.1:%d" % api.server_address[1]
token = sys.argv[2]
if sys.argv[1] == "hardcover":
    from audiobind import hardcover
    hardcover.API_URL = base + "/v1/graphql"
    status, _ = hardcover._transport(b"{}", token, 5.0)
else:
    from audiobind import absscan
    absscan._call(base + "/api/libraries", token)
    status = 200
print(json.dumps({"status": status, "api": api.seen, "proxy": proxy.seen}))
"""


def _run(client: str) -> dict:
    import json

    env = {key: value for key, value in os.environ.items() if "proxy" not in key.lower()}
    done = subprocess.run(
        [sys.executable, "-c", CHILD, client, TOKEN],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=60,
    )
    if done.returncode != 0:
        raise AssertionError(f"child failed rc={done.returncode}: {done.stderr[-2000:]}")
    return json.loads(done.stdout.strip().splitlines()[-1])


class TokenClientsIgnoreEnvProxies(unittest.TestCase):
    def check(self, client: str, path: str):
        seen = _run(client)
        self.assertEqual(seen["proxy"], [], f"{client}: the request (and its token) went to the env proxy")
        self.assertEqual(seen["api"], [["POST" if client == "hardcover" else "GET", path, f"Bearer {TOKEN}"]])
        self.assertEqual(seen["status"], 200)

    def test_hardcover_ignores_env_proxies(self):
        self.check("hardcover", "/v1/graphql")

    def test_audiobookshelf_ignores_env_proxies(self):
        self.check("absscan", "/api/libraries")


if __name__ == "__main__":
    unittest.main()

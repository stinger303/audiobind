#!/usr/bin/env python3
"""PERF-HTTP11: measure what the web UI costs on the wire, before and after keep-alive + gzip.

Boots two local servers on scratch 127.0.0.1 ports against a throwaway state directory seeded the
way the tests seed it (never the live instance, never real library data, no network: the cover
cache is pre-filled and catalog downloads are refused):

  before  HTTP/1.0, Connection: close after every response, no gzip (the old transport, reproduced
          by a Handler subclass with protocol_version 1.0, Nagle on and compression off)
  after   web.Handler as shipped: HTTP/1.1 keep-alive, gzip when the client asks

Per page it prints time to first byte, total time, bytes on the wire and connections used, for
before, after without Accept-Encoding, and after with Accept-Encoding: gzip (medians of --runs).
It then loads the series page plus every cover <img> on it over six parallel connections, the way a
browser does, and shows one socket carrying several requests in a row.

Run: python3 scripts/perf_pages.py [--runs 15] [--series 4] [--per-series 50]
"""
from __future__ import annotations

import argparse
import gzip
import html
import json
import os
import pathlib
import re
import socket
import statistics
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from audiobind import auth as auth_mod  # noqa: E402
from audiobind import catalog, covers, series, web  # noqa: E402
from audiobind.config import CONFIG  # noqa: E402
from audiobind.state import State, UnitState  # noqa: E402
from tests.live import seed_account  # noqa: E402

PAGES = ("/", "/series", "/settings", "/discover", "/api/state", "/api/units")


# ---------------------------------------------------------------- fixture state (scratch only)
def seed(tmp: pathlib.Path, n_series: int, per_series: int) -> State:
    CONFIG.state_dir = tmp / "state"
    CONFIG.library_root = tmp / "library"
    CONFIG.output_root = tmp / "output"
    for d in (CONFIG.state_dir, CONFIG.library_root, CONFIG.output_root):
        d.mkdir(parents=True, exist_ok=True)
    # the watcher surfaces (Series, Discover) only render with tracker settings - as verify-page.py
    for name, value in {"tracker_url": "https://tracker.example", "tracker_search_path": "/search.json",
                        "tracker_search_body": "{\"q\": \"{{title}} {{author}}\"}",
                        "tracker_download_path": "/download.php",
                        "tracker_cookie_name": "session_cookie"}.items():
        setattr(CONFIG, name, value)
    CONFIG.tracker_session = "PERF-SESSION"

    def no_network(url, destination):
        raise RuntimeError(f"perf_pages: network refused ({url})")

    catalog.download = no_network
    state = State(CONFIG.state_dir)
    covers.cache_dir().mkdir(parents=True, exist_ok=True)
    rng = __import__("random").Random(7)
    for s in range(n_series):
        name, author = f"Perf Saga {s + 1}", f"Author {s + 1}"
        listing = []
        for n in range(1, per_series + 1):
            asin = f"B0P{s:02d}{n:05d}"
            title = f"{name} Book {n}"
            listing.append({"asin": asin, "title": title, "sequence": str(n), "hours": 11.5,
                            "image": f"https://example.invalid/{asin}.jpg"})
            # a cover the size of a real Audible 500px JPEG; random bytes, so as incompressible as one
            covers.cached_path(asin).write_bytes(b"\xff\xd8\xff\xe0" + rng.randbytes(30_000) + b"\xff\xd9")
            if n % 5:  # four in five owned, the rest missing
                detail = {"match": {"asin": asin, "title": title, "authors": [author],
                                    "series": name, "sequence": str(n), "image": listing[-1]["image"]}}
                state.save(UnitState(path=f"{author}/{name}/{n:03d}", status="converted", confidence="HIGH",
                                     asin=asin, title=title, author=author, hours=11.5, files=1,
                                     src_mb=300, out_mb=250, chapters=30, detail=json.dumps(detail)))
        state.series_cache_put(series.group_key(name, author), True,
                               {"series_asin": f"B0SER{s:05d}", "title": name, "entries": listing,
                                "fetched_at": time.time()},
                               [(e["asin"], e["image"]) for e in listing])
    state.heartbeat()
    return state


class BeforeHandler(web.Handler):
    """The transport as it was before PERF-HTTP11: HTTP/1.0, close after each response, no gzip."""

    protocol_version = "HTTP/1.0"
    disable_nagle_algorithm = False

    def _wants_gzip(self, body, content_type):
        return False


def start(handler) -> web.BoundedServer:
    server = web.BoundedServer(("127.0.0.1", 0), handler, 64)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ---------------------------------------------------------------- a minimal counting HTTP client
class Client:
    """Raw-socket client: counts connections and bytes received; reuses its socket when it may."""

    def __init__(self, port: int, cookie: str, gzip_ok: bool):
        self.port, self.cookie, self.gzip_ok = port, cookie, gzip_ok
        self.sock: socket.socket | None = None
        self.connections = 0
        self.ports: list[int] = []

    def close(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def get(self, path: str) -> dict:
        start = time.perf_counter()
        if self.sock is None:
            self.sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # as browsers do
            self.connections += 1
        self.ports.append(self.sock.getsockname()[1])
        extra = "Accept-Encoding: gzip, deflate, br\r\n" if self.gzip_ok else ""
        self.sock.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nCookie: {self.cookie}\r\n"
                          f"{extra}\r\n".encode())
        buf, ttfb = b"", None
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(65536)
            if ttfb is None:
                ttfb = time.perf_counter() - start
            if not chunk:
                raise RuntimeError(f"{path}: closed before headers")
            buf += chunk
        head, _, body = buf.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        headers = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:])}
        version = lines[0].split()[0]
        length = int(headers["content-length"])
        while len(body) < length:
            chunk = self.sock.recv(65536)
            if not chunk:
                break
            body += chunk
        keep = version == "HTTP/1.1" and headers.get("connection", "").lower() != "close"
        if not keep:  # HTTP/1.0 (or close): wait for the server's FIN, as a 1.0 client must
            self.sock.recv(1)
            self.close()
        total = time.perf_counter() - start
        wire = len(head) + 4 + len(body)
        if headers.get("content-encoding") == "gzip":
            body = gzip.decompress(body)
        return {"status": int(lines[0].split()[1]), "ttfb": ttfb, "total": total, "wire": wire,
                "body": body, "gzip": headers.get("content-encoding") == "gzip"}


def page_row(port, cookie, path, runs, gzip_ok, keep) -> dict:
    client = Client(port, cookie, gzip_ok)
    ttfb, total, wire, body = [], [], [], b""
    client.get(path)  # warm-up (caches, first render)
    client.close()
    client.connections = 0
    for _ in range(runs):
        r = client.get(path)
        if not keep:
            client.close()
        ttfb.append(r["ttfb"])
        total.append(r["total"])
        wire.append(r["wire"])
        body = r["body"]
    client.close()
    return {"ttfb": statistics.median(ttfb) * 1000, "total": statistics.median(total) * 1000,
            "wire": statistics.median(wire), "conns": client.connections, "requests": runs, "body": body}


def page_load(port, cookie, gzip_ok, workers=6) -> dict:
    """The series page, then every cover on it fetched by six parallel connections (a browser's limit)."""
    first = Client(port, cookie, gzip_ok)
    start = time.perf_counter()
    page = first.get("/series")
    srcs = [html.unescape(s) for s in re.findall(r'<img[^>]+src="([^"]+)"', page["body"].decode())]
    queue = list(srcs)
    lock = threading.Lock()
    clients = [first] + [Client(port, cookie, gzip_ok) for _ in range(workers - 1)]
    wire = [page["wire"]]
    statuses: list[int] = []

    def work(client):
        while True:
            with lock:
                if not queue:
                    return
                src = queue.pop(0)
            r = client.get(src)
            with lock:
                wire.append(r["wire"])
                statuses.append(r["status"])

    threads = [threading.Thread(target=work, args=(c,)) for c in clients]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - start
    for c in clients:
        c.close()
    return {"images": len(srcs), "requests": len(srcs) + 1, "ms": elapsed * 1000, "wire": sum(wire),
            "conns": sum(c.connections for c in clients), "ok": statuses.count(200)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--runs", type=int, default=15)
    ap.add_argument("--series", type=int, default=4)
    ap.add_argument("--per-series", type=int, default=50)
    ap.add_argument("--loads", type=int, default=5, help="series page + covers loads per mode")
    args = ap.parse_args()

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="audiobind-perf-"))
    state = seed(tmp, args.series, args.per_series)
    web.Handler.state = state
    auth_mod.SESSIONS.attach(state)
    web.set_effective(state)
    cookie = seed_account(state)
    before, after = start(BeforeHandler), start(web.Handler)
    bport, aport = before.server_address[1], after.server_address[1]
    print(f"scratch state {tmp} - before on 127.0.0.1:{bport}, after on 127.0.0.1:{aport}; "
          f"{args.runs} requests per cell, medians\n")

    head = (f"{'page':<11} {'mode':<13} {'TTFB ms':>8} {'total ms':>9} {'wire bytes':>11} "
            f"{'conns/reqs':>11}")
    print(head)
    print("-" * len(head))
    ratios = {}
    for path in PAGES:
        rows = (("before", bport, False, False), ("after", aport, False, True),
                ("after+gzip", aport, True, True))
        results = {name: page_row(port, cookie, path, args.runs, gz, keep) for name, port, gz, keep in rows}
        if results["after"]["body"] != results["before"]["body"] or \
                results["after+gzip"]["body"] != results["after"]["body"]:
            # a page that embeds a per-request value would differ; say so rather than hide it
            print(f"  note: {path} body differs between modes")
        for name, r in results.items():
            print(f"{path:<11} {name:<13} {r['ttfb']:>8.2f} {r['total']:>9.2f} {r['wire']:>11,.0f} "
                  f"{r['conns']:>5}/{r['requests']:<5}")
        ratios[path] = (results["after"]["wire"], results["after+gzip"]["wire"])
    print()
    print("gzip ratio (wire bytes, identity -> gzip):")
    for path, (plain, packed) in ratios.items():
        print(f"  {path:<11} {plain:>9,.0f} -> {packed:>8,.0f}  "
              f"({packed / plain:.1%}, {plain / packed:.1f}x smaller)")

    print("\nseries page + every cover on it, 6 parallel connections (median of %d loads):" % args.loads)
    print(f"  {'mode':<13} {'requests':>8} {'conns':>6} {'200s':>5} {'wire bytes':>11} {'ms':>8}")
    for name, port, gz in (("before", bport, False), ("after", aport, False), ("after+gzip", aport, True)):
        loads = [page_load(port, cookie, gz) for _ in range(args.loads)]
        mid = sorted(loads, key=lambda x: x["ms"])[len(loads) // 2]
        print(f"  {name:<13} {mid['requests']:>8} {mid['conns']:>6} {mid['ok']:>5} {mid['wire']:>11,} "
              f"{mid['ms']:>8.1f}")

    print("\none socket, several requests in a row (after, gzip):")
    client = Client(aport, cookie, True)
    for path in ("/", "/series", "/api/state", "/settings", "/cover?asin=B0P0000001", "/discover"):
        r = client.get(path)
        print(f"  {path:<24} {r['status']}  local port {client.ports[-1]}  connections so far "
              f"{client.connections}  gzip={'yes' if r['gzip'] else 'no'}")
    client.close()
    same = len(set(client.ports)) == 1 and client.connections == 1
    print(f"  -> {len(client.ports)} requests over {client.connections} connection(s): "
          f"{'REUSED' if same else 'NOT REUSED'}")

    for server in (before, after):
        server.shutdown()
        server.server_close()
    state.close()
    auth_mod.SESSIONS.detach()
    __import__("shutil").rmtree(tmp, ignore_errors=True)
    return 0 if same else 1


if __name__ == "__main__":
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    sys.exit(main())

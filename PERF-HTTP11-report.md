# PERF-HTTP11: the UI answers over one connection, compressed

Branch `pass/perf-http11`, base `main` at `b0b2ef8` (0.26.10-dev12). No version bump, no CHANGELOG
entry, no tag, no push, no deploy.

## Why (measured 2026-12-10, read-only, inside the running container: the brief's numbers)

The owner reported "it takes a second to load the tabs when I click them". The server-side work is
already fast and was ruled out: `render_series` 8.4 ms, `render_settings` 10.6 ms, `render_discover`
10.1 ms, library section 0.5 ms, `web.snapshot` 0.3 ms / 2.5 KB, `resolve_cover` median 0.5 ms
(p90 0.7 ms, 0 misses over 24 units). There are no external CSS/JS/font references, no auto-reload,
and LAN transfer is fast (80 KB in 0.8 ms).

The transport is the problem. The live server answered `HTTP/1.0 501 Unsupported method ('HEAD')`
with `Connection: close`: `Handler` never set `protocol_version`, so every request was a fresh TCP
connect and close. A series page carries 202 `<img>` covers, a library page one per row, and a
browser opens at most six connections per host. A tab click therefore queued behind cover fetches
that were still connecting and closing. Nothing was compressed either: a series page was 195.8 KB,
76.2 KB of it inline CSS and 11.3 KB inline JS.

## What changed

All of it is in `audiobind/web.py`, `Handler` and `_send`. Page markup, CSS, JS, routing, the auth
gate, `BoundedServer` and the cover response with its `Cache-Control` header are unchanged.

### 1. HTTP/1.1 keep-alive (`80397c5`)

- `Handler.protocol_version = "HTTP/1.1"`.
- **Framing audit.** Every response leaves through one of three paths, and each one carries
  `Content-Length`:
  - `_send`: every route and every error branch goes through it, and it always sets the length.
  - The stdlib `send_error`: 400 bad request line, 414, 431, 501. It sets `Content-Length` and
    `Connection: close`.
  - The raw `BoundedServer` 503: it already sent `Content-Length: 0` and `Connection: close`.

  No other code writes to `wfile`.
- **`Connection: close` is sent only when** the request asked for it (`Connection: close`), or the
  request body was not fully consumed. The new `_body_unread()` treats a body as unconsumed when:
  - the request was refused before its body was read: 401, 403 origin/CSRF, 404, 405 and similar;
  - the body was read only in part;
  - `Content-Length` is not a number, or is negative;
  - the request uses `Transfer-Encoding` (the server never decodes chunked bodies).

  In each case `_send` sets `close_connection` and sends the header, so leftover body bytes can
  never be parsed as the next request.

  Before this change that guard was **not airtight**. For example, an unauthenticated POST answered
  401 without reading its body, and `_read_json`'s "bad Content-Length" 400 did not close. Under
  HTTP/1.0 that was harmless; under 1.1 it would not have been, so those paths now close.
  `_read_body` records the bytes it consumed, and a fully read body keeps the connection open.
- **HTTP/1.0 clients** get one request and then a close, exactly as before. They get no
  `Connection` header, because a 1.0 client already expects the close.
- **A handler that returns without answering** now closes the connection. Before, a 1.1 client
  would have been left waiting. No current route does this; it is a safety net.
- **`HEAD`** runs the GET route and sends its status and headers, including the GET's
  `Content-Length`, with no body. Before, it was an unframed 501.
- **`disable_nagle_algorithm = True`** (TCP_NODELAY). Headers and body are two writes, and on a
  kept-alive socket Nagle would hold the body's last segment until the peer's delayed ACK (about
  40 ms). Under HTTP/1.0 the close flushed it.
- **Idle connections** are closed by the existing `HEADER_DEADLINE` (10 s), which on a kept-alive
  socket is now also the idle limit between requests. A browser's idle sockets therefore give their
  `MAX_CONNECTIONS` slots back. `docs/configuration.md` says so (`0b35bea`).

### 2. gzip (`f160edd`)

`_send` compresses the body when all of these hold:

- the request's `Accept-Encoding` accepts `gzip` (by name or `*`, with q > 0; `gzip;q=0` is honoured);
- the body is between 1 KB and 5 MB;
- the content type is `text/html`, `application/json`, `text/css` or `application/javascript`.

It then sends `Content-Encoding: gzip`, `Vary: Accept-Encoding` and the compressed `Content-Length`.
It uses stdlib `gzip`, level 6 and `mtime=0`. Covers (`image/jpeg`/`image/png`), the icon
(`image/svg+xml`) and every other type are excluded by the allowlist. The web UI serves no `.torrent`
downloads, and none could match the allowlist anyway.

A client that does not send the header gets the same headers and body bytes as before. The test
pins the exact header set. The only difference anyone can see is the status line, which now reads
`HTTP/1.1`; that is the protocol change itself, and `tests/test_connection_cap.py` was updated for it.

Choosing the level, measured on the fixture pages:

| page | bytes | level 1 | level 6 | level 9 |
|---|---:|---:|---:|---:|
| `/series` | 170,935 | 32,183 / 0.61 ms | 25,478 / 1.85 ms | n/a |
| `/` (162 rows) | 2,649,302 | 187,824 / 4.7 ms | 85,070 / 8.2 ms | 82,508 / 11.8 ms |

### Tests (`tests/test_perf_http11.py`, 19 tests)

- **gzip when asked.** A 200 `/series` with `Accept-Encoding: gzip` carries `Content-Encoding: gzip`
  and `Vary`, its `Content-Length` equals the compressed size, and `gzip.decompress` gives exactly the
  uncompressed body.
- **No gzip when not asked.** A client without `Accept-Encoding` gets the body
  `render_series(state)` produces, byte for byte, with today's exact header set.
- **HTTP/1.0 clients.** A 1.0 request gets the same body, no `Content-Encoding`, no `Connection`
  header, and a close.
- **Covers.** A cover, even a very compressible one, is never gzipped, and it keeps
  `Cache-Control: public, max-age=86400`.
- **Content-Length on every page-path response:**
  - 200, 303 (`/login` signed in), 405 (`GET /api/control`);
  - 401 and 303 for an anonymous client;
  - the `BoundedServer` 503 cap;
  - 501 for an unsupported method.

  The reader fails the test if any response arrives without `Content-Length`.
- **Connection reuse.** `Handler.protocol_version == "HTTP/1.1"`. Two sequential GETs over one
  `http.client.HTTPConnection` both return 200, and `conn.sock` is the same object afterwards, which
  proves the connection was reused. Six requests also run over one raw socket.
- **HEAD.** It carries the GET's `Content-Length` and no body, and the next response on the socket
  is intact.
- **Unread bodies close the connection.** An unauthenticated POST with a body that contains a
  smuggled `GET /smuggled` gets a 401 with `Connection: close`, then EOF. A bad `Content-Length`
  gets `Connection: close`. A POST whose body was read (400 unknown action) keeps the connection,
  and the next GET is 200.
- **Other closes.** `Connection: close` from the client is honoured. A handler that never answers
  closes at once. An idle kept-alive connection is closed by the header deadline, and its cap slot
  comes back.

## Before / after: `python3 scripts/perf_pages.py`

The script boots two servers on scratch `127.0.0.1` ports against a throwaway state, seeded the way
the tests seed it:

- 4 series of 50 books, 160 owned;
- every cover pre-cached as a 30 KB incompressible JPEG;
- `catalog.download` replaced with a function that refuses.

It never touches the live instance, real library data or the network. "before" is a `Handler`
subclass that reproduces the old transport (HTTP/1.0, close, Nagle on, no gzip); "after" is
`web.Handler` as shipped. Each cell is the median of 15 requests.

```
page        mode           TTFB ms  total ms  wire bytes  conns/reqs
--------------------------------------------------------------------
/           before          102.55    105.79   2,649,687    15/15
/           after            99.64    103.11   2,649,668     1/15
/           after+gzip      113.38    113.43      85,466     1/15
/series     before            3.32      3.45     171,312    15/15
/series     after             2.81      2.88     171,293     1/15
/series     after+gzip        4.62      4.63      25,881     1/15
/settings   before            5.34      5.47     178,449    15/15
/settings   after             4.01      4.12     178,430     1/15
/settings   after+gzip        6.91      6.97      38,790     1/15
/discover   before            3.62      3.68      99,006    15/15
/discover   after             2.46      2.50      98,987     1/15
/discover   after+gzip        4.07      4.11      22,375     1/15
/api/state  before            0.90      0.97       2,561    15/15
/api/state  after             0.49      0.49       2,542     1/15
/api/state  after+gzip        0.46      0.47       1,303     1/15
/api/units  before            2.00      2.08      45,641    15/15
/api/units  after             1.07      1.10      45,622     1/15
/api/units  after+gzip        1.20      1.20       2,286     1/15

gzip ratio (wire bytes, identity -> gzip):
  /           2,649,668 ->   85,466  (3.2%, 31.0x smaller)
  /series       171,293 ->   25,881  (15.1%, 6.6x smaller)
  /settings     178,430 ->   38,790  (21.7%, 4.6x smaller)
  /discover      98,987 ->   22,375  (22.6%, 4.4x smaller)
  /api/state      2,542 ->    1,303  (51.3%, 2.0x smaller)
  /api/units     45,622 ->    2,286  (5.0%, 20.0x smaller)

series page + every cover on it, 6 parallel connections (median of 5 loads):
  mode          requests  conns  200s  wire bytes       ms
  before             201    201   200   6,252,512    111.7
  after              201      6   200   6,248,693     69.6
  after+gzip         201      6   200   6,103,281     72.6

one socket, several requests in a row (after, gzip):
  /                        200  local port 47936  connections so far 1  gzip=yes
  /series                  200  local port 47936  connections so far 1  gzip=yes
  /api/state               200  local port 47936  connections so far 1  gzip=yes
  /settings                200  local port 47936  connections so far 1  gzip=yes
  /cover?asin=B0P0000001   200  local port 47936  connections so far 1  gzip=no
  /discover                200  local port 47936  connections so far 1  gzip=yes
  -> 6 requests over 1 connection(s): REUSED
```

The script also printed `note: / body differs between modes` and `note: /api/state body differs
between modes`; see "Reading the numbers".

### Reading the numbers

- **Connections.** These are on loopback, where a TCP connect costs microseconds. The series page
  plus its 200 covers went from **201 connections to 6**, and from 111.7 ms to 69.6 ms even on
  loopback. On the owner's LAN or Wi-Fi every saved connection is also a saved round trip plus a
  slow-start ramp, so the gap there is larger than this table shows. A tab click no longer queues
  behind connect/close churn.
- **gzip** cuts the real series page from 171 KB to 26 KB (**6.6× smaller, 15.1%**). It cuts
  `/settings` 4.6× and `/discover` 4.4×. The fixture library page with 160 rows goes from 2.6 MB to
  85 KB (31×). On loopback compression costs about 1.7 ms per series page, which is why "after+gzip"
  is slower than "after" there. On a wired gigabit LAN the two roughly cancel. On Wi-Fi or a remote
  link the transfer saving dominates (171 KB at 100 Mbit/s is about 14 ms on the wire; 26 KB is
  about 2 ms).
- **Body differences.** The `/api/state` bodies differ between requests only by
  `heartbeat_age_seconds`. The `/` body occasionally differs by a time-relative value. Neither is a
  transport difference.

## Gate

**Full suite**: `python3 -m unittest discover -s tests -v`, run on the tree at `f160edd`, with both
code changes in:

```
Ran 3791 tests in 633.281s
OK
```

The commits after it don't touch the code the suite exercises:

- `660cb00` re-wraps three lines in `tests/test_perf_http11.py`. That file was rerun on its own
  afterwards: `Ran 19 tests in 9.249s / OK`.
- `5fe99ee` adds `scripts/perf_pages.py`.
- `0b35bea` edits `docs/configuration.md`.

`audiobind/` is identical between `f160edd` and the final commit.

**verify-page**: `python3 docs/verify-page.py` ran in-process on `VERIFY_PORT=8137`, because 8099 was
held by another worktree. 208 checks printed `ok`, and the last line was:

```
FAILURES: none
```

**ruff**: not run. `ruff` is not installed in this sandbox (`No module named ruff`) and is not in CI.
As a stand-in I checked the added lines by script:

- Lines over 110 columns: 0 new. The one long added line is the existing `test_connection_cap.py`
  assertion, where only `1.0` became `1.1` at the same length, so it was already in the baseline.
- Unused imports in `web.py`, `tests/test_perf_http11.py` and `scripts/perf_pages.py`: none.
- Imports are in stdlib order (`gzip` between `errno` and `ipaddress`).
- Everything compiles.

`ruff check .` is still owed against the baseline.

**matchbench**: not applicable. Matching, tiering and unit selection were not touched.

## Deliberately left out (follow-ups, not attempted here)

1. **Cacheable static CSS/JS.** Every navigation still re-sends and re-parses the inline styles
   (76.2 KB) and script (11.3 KB). The next step is serving them as `/static/app.<hash>.css|js` with
   a long `Cache-Control` and an immutable hashed name, so a tab click transfers only the page's own
   markup. This brief forbade it, because it changes the served markup.
2. **Page-specific CSS split.** Every page carries the CSS for every page. Splitting per page would
   shrink each one further, and would follow naturally from (1).
3. **Noticed while measuring, not changed.** The fixture library page renders 1,600 `<img>` tags for
   162 rows, which is 2.6 MB uncompressed. Most of them are probably in collapsed detail panels with
   `loading="lazy"`, which a browser does not fetch while they are hidden. The weight of that markup
   is a design matter for a later pass.

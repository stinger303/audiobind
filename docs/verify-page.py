#!/usr/bin/env python3
"""Boot the real web server against a throwaway DB, GET the page, check the rendered HTML/JS.

This is the "verify what the browser actually receives" step: the unit tests check the render
functions, this checks the served bytes - no unexpanded ``{placeholders}``, no CDN references,
and an inline script that ``node --check`` accepts.

Run: python3 docs/verify-page.py
"""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
TMP = tempfile.mkdtemp(prefix="audiobind-verify-")
os.environ.setdefault("STATE_DIR", TMP)
# shown in the ingest row's detail panel; the web server never scans it (only the daemon does)
os.environ.setdefault("INGEST_DIR", "/ingest")
os.environ["WEB_PORT"] = os.environ.get("VERIFY_PORT", "8099")
PORT = os.environ["WEB_PORT"]
# a fresh install with no legacy token: the page must walk through first-run setup
os.environ.pop("AUTH_TOKEN", None)

import dataclasses                                           # noqa: E402
import gzip                                                  # noqa: E402
import json                                                  # noqa: E402
import time                                                  # noqa: E402
import urllib.parse                                          # noqa: E402

from audiobind import catalog, config, discover, series, web  # noqa: E402
from audiobind.config import CONFIG                          # noqa: E402
from audiobind.state import State, UnitState                 # noqa: E402

# Discover / Series / wishlist checks below are the watcher surfaces, which only render once the
# tracker settings are complete. The watcher section turns it off again to prove an install
# without a tracker shows none of them.
TRACKER_SETTINGS = {"tracker_url": "https://tracker.example", "tracker_search_path": "/search.json",
                    "tracker_search_body": "{\"q\": \"{{title}} {{author}}\"}",
                    "tracker_download_path": "/download.php", "tracker_cookie_name": "session_cookie"}
for _name, _value in TRACKER_SETTINGS.items():
    setattr(CONFIG, _name, _value)
CONFIG.tracker_session = "VERIFY-SESSION"

state = State(pathlib.Path(TMP))
BOOKS = [
    ("Connelly/The Burning Room", "converted", "HIGH", "The Burning Room", "Michael Connelly", 12.3),
    ("Child/61 Hours", "review", "LOW", "61 Hours", "Lee Child", 14.1),
    ('Odd/A "Quoted" Book', "held", "MEDIUM", 'A "Quoted" Book', "Someone & Co", 3.0),
    ("Long/" + "x" * 60, "failed", "NONE", "A Very Long Title " * 4, "Nobody", 44.5),
    # an ingest row: a torrent folder from INGEST_DIR, with a brace in its name on purpose
    ("ingest:Andy Weir - Project Hail Mary [TRACKER] {B08G9PRS1K}", "review", "LOW", "Project Hail Mary",
     "Andy Weir", 16.2),
]
INGEST_KEY = BOOKS[-1][0]
for path, status, conf, title, author, hours in BOOKS:
    state.save(UnitState(path=path, status=status, confidence=conf, title=title, author=author,
                         hours=hours, files=3, src_mb=420, out_mb=310, chapters=31,
                         output="/output/x.m4b"))
# a series with a stored Audible listing, so /series renders cards and a missing list without
# touching the network (no ASIN on these rows: the library page must stay free of https links)
SERIES_BOOKS = [(n, f"Reacher Book {n}") for n in (1, 2, 3)]
for n, title in SERIES_BOOKS:
    detail = {"match": {"asin": "", "title": title, "authors": ["Lee Child"],
                        "series": "Jack Reacher", "sequence": str(n)}}
    state.save(UnitState(path=f"Lee Child/Jack Reacher/{n}", status="converted", confidence="HIGH",
                         title=title, author="Lee Child", hours=12.0, files=1, detail=json.dumps(detail)))
LISTING = [{"asin": f"B0000000J{n}", "title": ("Personal" if n == 4 else f"Reacher Book {n}"),
            "sequence": str(n), "hours": 12.9, "image": f"https://m.media-amazon.com/images/I/J{n}.jpg"}
           for n in range(1, 6)]
LISTING.append({"asin": "B0NOVELLA1", "title": "High Heat", "sequence": "", "hours": 2.0, "image": ""})
state.series_cache_put(series.group_key("Jack Reacher", "Lee Child"), True,
                       {"series_asin": "B0SERIES01", "title": "Jack Reacher", "entries": LISTING,
                        "fetched_at": time.time()},
                       [(e["asin"], e["image"]) for e in LISTING])
state.heartbeat()

server = web.serve(state)
problems: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(("  ok   " if condition else "  FAIL ") + name + ("" if condition else f"  <- {detail}"))
    if not condition:
        problems.append(name)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


NO_REDIRECT = urllib.request.build_opener(_NoRedirect)

# P4: the stylesheet and the page scripts are separate /assets/<name>.<hash>.<ext> responses. The checks
# below read the CSS and JS a browser ends up with, so a page that names an asset is fetched over HTTP -
# signed out, as the login page needs it - and spliced back in. ASSET_SEEN keeps what each fetch said.
ASSET_SEEN: dict[str, tuple[int, dict, str]] = {}
_ASSET_TAG = re.compile(
    r'<link rel="stylesheet" href="(/assets/[^"]+)">|<script src="(/assets/[^"]+)" defer></script>')


def _asset(path: str) -> tuple[int, dict, str]:
    if path not in ASSET_SEEN:
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}")
        try:
            with NO_REDIRECT.open(req, timeout=10) as resp:
                ASSET_SEEN[path] = (resp.status, dict(resp.headers), resp.read().decode())
        except urllib.error.HTTPError as exc:
            ASSET_SEEN[path] = (exc.code, dict(exc.headers), exc.read().decode())
            exc.close()
    return ASSET_SEEN[path]


def expand(page: str) -> str:
    """``page`` as a browser's DOM ends up: each stylesheet asset put back as <style>, and the shared script,
    the inline data blob and the page's own script folded into the one <script> at the end of <body> the
    pre-P4 page had, in the order they run (a missing asset becomes a visible marker)."""
    sources: list[str] = []

    def put(match):
        path = match.group(1) or match.group(2)
        status, _, body = _asset(path)
        if status != 200:
            return f"<!-- ASSET {path} -> {status} -->"
        if match.group(1):
            return f"<style>{body}</style>"
        sources.append(body)
        return ""
    page = _ASSET_TAG.sub(put, page)
    if not sources:
        return page
    inline = re.findall(r"<script>(.*?)</script>", page, re.S)
    page = re.sub(r"<script>.*?</script>\n?", "", page, flags=re.S)
    # P5: the per-request values are a JSON block; the shared script turns each AB_* key into window.AB_*
    for blob in re.findall(r'<script type="application/json" id="ab-data">(.*?)</script>', page, re.S):
        inline.append("\n".join(f"window.{k} = {json.dumps(v)};" for k, v in json.loads(blob).items()))
    page = re.sub(r'<script type="application/json" id="ab-data">.*?</script>\n?', "", page, flags=re.S)
    merged = "\n".join([sources[0], *inline, *sources[1:]])
    return page.replace("</body>", f"<script>\n{merged}\n</script>\n</body>", 1)


def fetch(path: str, data: bytes | None = None, headers: dict | None = None):
    """(status, headers, body text) without following redirects."""
    headers = dict(headers or {})
    if data is not None:  # P2-3: a browser always says where a POST came from
        headers.setdefault("Origin", f"http://127.0.0.1:{PORT}")
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=data, headers=headers)
    try:
        with NO_REDIRECT.open(req, timeout=10) as resp:
            return resp.status, resp.headers, expand(resp.read().decode())
    except urllib.error.HTTPError as exc:
        out = exc.code, exc.headers, exc.read().decode()
        exc.close()
        return out


def node_check(name: str, page: str, filename: str) -> None:
    scripts = re.findall(r"<script>(.*?)</script>", page, re.S)
    check(f"{name}: exactly one inline script", len(scripts) == 1, f"found {len(scripts)}")
    if scripts and shutil.which("node"):
        js = pathlib.Path(TMP) / filename
        js.write_text(scripts[0], encoding="utf-8")
        proc = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True)
        check(f"{name}: inline JS parses (node --check)", proc.returncode == 0, proc.stderr.strip()[:400])


# ---- first run (0.16.0-dev2): no account yet, so everything but /setup goes to /setup
print("first-run setup:")
status, headers, _ = fetch("/")
check("fresh DB: / redirects to /setup", status == 303 and headers.get("Location") == "/setup",
      f"{status} {headers.get('Location')}")
status, headers, _ = fetch("/settings")
check("fresh DB: /settings redirects to /setup", status == 303 and headers.get("Location") == "/setup")
status, _, body = fetch("/api/units")
check("fresh DB: the API is refused", status == 403 and "Connelly" not in body)
status, _, setup_page = fetch("/setup")
check("setup page served", status == 200)
check("setup: username, password and confirm fields",
      all(f'name="{n}"' in setup_page for n in ("username", "password", "confirm")))
check("setup: no unexpanded {placeholders}",
      not re.search(r"\{(styles|setup_error|setup_username|setup_min)\}", setup_page))
check("setup: own component class, numeric refs only",
      'class="ab-setup"' in setup_page and "&#183;" in setup_page and "&middot;" not in setup_page)
check("setup: no scripts, no CDN", "<script" not in setup_page and "http://" not in setup_page
      and "https://" not in setup_page)
check("setup: no setup-code field and no mention of a code",
      "setup_code" not in setup_page and "setup code" not in setup_page.lower()
      and "container log" not in setup_page)
SETUP_FIELDS = {"username": "verify", "password": "verify-pass-1", "confirm": "verify-pass-1"}
status, headers, _ = fetch(
    "/setup",
    urllib.parse.urlencode(SETUP_FIELDS).encode(),
    {"Content-Type": "application/x-www-form-urlencoded"},
)
COOKIE = (headers.get("Set-Cookie") or "").split(";", 1)[0]
check("setup creates the account and signs in", status == 303 and COOKIE.startswith("audiobind_session="),
      f"{status} {COOKIE[:20]}")
status, headers, _ = fetch("/setup", headers={"Cookie": COOKIE})
check("after setup /setup redirects to /", status == 303 and headers.get("Location") == "/")
status, _, login_page = fetch("/login")
check("login page has username + password", 'name="username"' in login_page and 'name="password"' in login_page)
check("login: no unexpanded {placeholders}",
      not re.search(r"\{(styles|login_error|login_username|login_hint)\}", login_page))


def get(path: str) -> str:
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", headers={"Cookie": COOKIE})
    return expand(urllib.request.urlopen(req, timeout=10).read().decode())


html = get("/")
print(f"rendered page: {len(html)} bytes")
check("no unexpanded {placeholders}",
      not re.search(r"\{(version|rows|headers|styles|script|colgroup|query|series_item)\}", html))
check("search box present", 'id="ab-search"' in html)
check("sortable headers present", html.count("ab-sort") >= 5)
check("fixed column widths", "<colgroup>" in html)
# ---- LIBRARY-REDESIGN: one filter bar, three views of one list, the book in a dialog
main_html = html.split('<main class="ab-main">')[1].split("</main>")[0]
check("one filter mechanism: no count chips, one form, one search box, one Clear",
      'class="chip' not in main_html and main_html.count("<form") == 1
      and main_html.count('type="search"') == 1
      and len(re.findall(r">\s*Clear\s*<", main_html)) == 1 and 'href="/?status=' not in main_html)
check("filter bar: status, source, series and sort controls, once each",
      all(main_html.count(f'id="ab-f-{k}"') == 1 for k in ("status", "source", "series", "sort")))
_switch = re.search(r'<div class="ab-viewswitch" role="radiogroup".*?</div>', html, re.S).group(0)
check("view switcher: three radios, grid is the default",
      _switch.count('role="radio"') == 3 and 'id="ab-books" data-view="grid"' in html
      and 'id="ab-books" data-view="table"' in get("/?view=table"))
check("the detail is a dialog, not an expanding row",
      "drow" not in html and "toggleRow" not in html
      and 'role="dialog" aria-modal="true" aria-labelledby="ab-book-title"' in html
      and html.split('<tbody id="ab-body">')[1].split("</tbody>")[0].count('class="dd"') == 0)
_styles = "".join(re.findall(r"<style>(.*?)</style>", html, re.S))
_root = re.search(r":root\s*\{[^}]*\}", _styles).group(0)
_outside = _styles.replace(_root, "") + " ".join(re.findall(r'style="([^"]*)"', html))
check("every colour literal in the served page is inside :root",
      not re.search(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(", _outside),
      str(re.findall(r"#[0-9a-fA-F]{3,8}\b|\brgba?\([^)]*\)", _outside)[:5]))
check("covers: lazy images with fixed dimensions on an initials tile",
      re.search(r'<div class="ab-cov ab-tile-\d"><span class="ab-cov-ini" aria-hidden="true">[^<]+</span>'
                r'<img class="ab-cov-img" [^>]*loading="lazy"[^>]*width="300" height="300"',
                html) is not None)
check("favicon link intact", "/favicon.svg" in html)
check("dark theme intact", "#08090a" in html)
check("quoted title escaped", "&quot;Quoted&quot;" in html)
# ---- 0.21.0 "Needs you": the default view is the triage list, grouped; the shelf is gone
check("no Needs-attention shelf (markup, script or styles)",
      "ab-shelf" not in html and "abShelfInit" not in html and "SHELF_KEY" not in html)
check("Needs your review is the default status, selected, its count in the option",
      '<option value="attention" selected>Needs your review (4)</option>' in html)
check("Needs your review rows are grouped by reason",
      all(f'<span class="ab-group-t">{t}</span>' in html for t in ("Conversion failed", "Held", "Review"))
      and 'class="ab-why"' in html and "ab-breason" not in html)
check("default view leaves converted books out", "The Burning Room" not in html.split('<tbody id="ab-body">')[1])
age_rule = re.search(r"\.ab-st-age\{([^}]*)\}", html)
label_rule = re.search(r"\.ab-st-label\{([^}]*)\}", html)
check(".ab-st-age is not the ellipsized element; the label is",
      age_rule is not None and "ellipsis" not in age_rule.group(1) and "flex:none" in age_rule.group(1)
      and label_rule is not None and "text-overflow:ellipsis" in label_rule.group(1))
check("the container paths left the Library page's rail",
      "<b>library</b>" not in html.split('<aside class="ab-rail">')[1].split("</aside>")[0]
      and "<b>output</b>" not in html.split('<aside class="ab-rail">')[1].split("</aside>")[0])
# the paths stay on the Settings page, where configuration lives
foot = get("/settings").split('<div class="ab-rail-foot">')[1].split("</div>")[0]
check("settings rail-foot path breaks at slashes (&#8203;), titles stay plain",
      "/&#8203;" in foot and all("&#8203;" not in t for t in re.findall(r'title="([^"]*)"', foot)))
check("the version appears in navigation, outside the working header",
      "Version v" in html.split('<div class="ab-rail-foot">')[1].split("</aside>")[0]
      and "Version v" not in html.split('<header class="ab-topbar">')[1].split("</header>")[0])
all_html = get("/?status=all")
converted_html = get("/?status=converted")
converted_table = converted_html.split("<colgroup>")[1].split("</table>")[0]
check("Converted uses the Why column space for Match",
      'data-column="why"' not in converted_table and 'class="ab-whycell"' not in converted_table
      and '<col class="ab-col-tier ab-cw-min-450px-36vw">' in converted_table
      and 'colspan="5"' in converted_table)
# 0.21.0-dev4 column budget: Book is the one column without a width, so it gets what the
# others leave; Match is a fixed 150 px (a meter and one word). A change that hands the slack
# back to Match fails here. Below 1360 px the stylesheet narrows Why; 9 px is the scrollbar.
colgroup = html.split("<colgroup>")[1].split("</colgroup>")[0]
def _col_width(classes: str):
    """P5: a column's width is a class (ab-cw-*) whose rule is in the stylesheet, not a style attribute."""
    for name in classes.split():
        found = re.search(r"\." + re.escape(name) + r"\{width:([^}]+)\}", html)
        if name.startswith("ab-cw-") and found:
            return found.group(1)
    return "48px" if "ab-actcol" in classes.split() else None


cols = []
for _cls in re.findall(r'<col(?: class="([^"]*)")?>', colgroup):
    _w = _col_width(_cls or "")
    if _w:
        cols.append((next((n for n in _cls.split() if n.startswith("ab-col-")), _cls), _w))
narrow_why = re.search(r"col\.ab-col-why\{width:([^!;}]+)", html)
check("Match is a fixed 150 px column", ("ab-col-tier", "150px") in cols)
check("Book has no width (bare <col>), so it absorbs the room; Status follows it",
      '<col class="ab-cw-50px"><col><col class="ab-col-status ab-cw-120px">'
      '<col class="ab-col-why' in colgroup)


def _px(width: str, viewport: int) -> float:
    found = re.fullmatch(r"min\((\d+)px,(\d+)vw\)", width)
    return min(float(found.group(1)), viewport * int(found.group(2)) / 100) if found else float(width[:-2])


book_at = {}
for vp in (1280, 1440):
    widths = [narrow_why.group(1) if (cls == "ab-col-why" and vp < 1360 and narrow_why) else w for cls, w in cols]
    book_at[vp] = vp - 212 - 1 - 48 - 9 - sum(_px(w, vp) for w in widths)
check("column budget at 1440: Book gets >= 380 px", book_at[1440] >= 380, f"{book_at[1440]:.0f} px")
check("column budget at 1280: Book keeps a usable width (>= 300 px)", book_at[1280] >= 300, f"{book_at[1280]:.0f} px")
check("the Match word never shrinks, the meter does",
      re.search(r"\.ab-match-word\{[^}]*flex:none", html) is not None
      and re.search(r"\.ab-mmeter\{[^}]*flex:0 1 auto;overflow:hidden;min-width:0", html) is not None)
match_cells = re.findall(r'<td class="ab-match"[^>]*>(.*?)</td>', all_html)
check("every Match cell with a meter carries its word",
      all(re.search(r'<span class="ab-match-word ab-conf-\w+">(High|Medium|Low)</span></span>$', c)
          for c in match_cells if "ab-mmeter" in c) and any("ab-mmeter" in c for c in match_cells),
      str([c for c in match_cells if "ab-mmeter" in c][:2])[:300])
check("?status=all: flat table, every book rendered", 'class="ab-group"' not in all_html and
      all(t in all_html for t in ("The Burning Room", "61 Hours", "Quoted", "Very Long Title", "Project Hail Mary")))
check("?status=all: no unexpanded {placeholders}",
      not re.search(r"\{(version|rows|headers|styles|script|colgroup|query|series_item|allclear)\}", all_html))
# ---- ingest rows (0.16.0): one badge per ingest row in the table (no shelf card since 0.21.0),
# the container source path in its panel, and Delete marked so it opens the remove-from-Audiobind modal
badges = html.count('class="ab-ingest-badge"')
check("ingest badge on the row (and nowhere else)", badges == 1, f"found {badges}")
check("ingest badge uses a numeric ref", "&#8675; watch folder" in html)
# P7: no page carries a book's window. It is fetched when the book is opened (GET /api/detail).
def detail(path: str) -> str:
    return get("/api/detail?path=" + urllib.parse.quote(path, safe=""))


ingest_row = re.search(r'<tr [^>]*data-source="ingest"[^>]*>', html)
ingest_path = (re.search(r'data-path="([^"]*)"', ingest_row.group(0)) if ingest_row else None)
ingest_path = ingest_path and ingest_path.group(1).replace("&amp;", "&")
ingest_window = detail(ingest_path) if ingest_path else ""
check("ingest detail shows the container source dir (fetched when the book opens)",
      'Watch folder source (read-only, still seeding): <span class="dim"><code>'
      "/ingest/Andy Weir - Project Hail Mary [TRACKER] {B08G9PRS1K}</code>" in ingest_window)
markers = html.count('data-source="ingest"')
check("ingest row and its kebab marked on the page, its Delete in the fetched window, no library row marked",
      markers == 2 and html.count('data-delete-preflight="') == 0 and "data-delete-summary" not in html
      and ingest_window.count('data-source="ingest"') == 1
      and ingest_window.count('data-delete-preflight="') == 1 and "data-delete-summary" not in ingest_window,
      f"found {markers} page markers, {html.count('data-delete-preflight=')} page delete buttons, "
      f"{ingest_window.count('data-delete-preflight=')} in the window")
check("no detail panels on the page: one empty dialog, none per book",
      all_html.count('class="dd"') == 0 and html.count('class="dd"') == 0
      and html.count('<div id="ab-bookwin-body"></div>') == 1 and "ab-bookstore" not in html,
      str(all_html.count("class=" + chr(34) + "dd" + chr(34))) + " on ?status=all")
check("a book's window is built for that book only, with its tabs",
      ingest_window.count('<section class="dd"') == 1 and ingest_window.count('role="tabpanel"') == 4)
check("no CDN references", "http://" not in html + all_html and "https://" not in html + all_html)

script = re.findall(r"<script>(.*?)</script>", html, re.S)
check("exactly one inline script", len(script) == 1, f"found {len(script)}")
if script and shutil.which("node"):
    js = pathlib.Path(TMP) / "page.js"
    js.write_text(script[0], encoding="utf-8")
    proc = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True)
    check("inline JS parses (node --check)", proc.returncode == 0, proc.stderr.strip()[:400])
elif script:
    print("  skip  node not installed - JS not parsed")

check("/api/state responds", '"counts"' in get("/api/state"))
units = get("/api/units?status=review")
check("/api/units filter works", '"61 Hours"' in units and "Burning" not in units)
api_units = {u["path"]: u for u in json.loads(get("/api/units"))["units"]}
check("/api/units carries source per unit",
      api_units[INGEST_KEY]["source"] == "ingest" and api_units["Child/61 Hours"]["source"] == "library")
# F03: a manual action's outcome poll asks for one book and reads the {count, units} body the server sends
SETTLE = "Child/61 Hours"
settle_url = "/api/units?path=" + urllib.parse.quote(SETTLE, safe="")
settle_before = json.loads(get(settle_url))
check("/api/units?path= answers that one book",
      [u["path"] for u in settle_before["units"]] == [SETTLE] and settle_before["count"] == 1)
check("/api/units?path= of an unknown book answers none",
      json.loads(get("/api/units?path=nobody%2Fnothing")) == {"count": 0, "units": []})
_settle_row = state.get(SETTLE)
state.save(dataclasses.replace(_settle_row, status="held", note="Runtime is 40% off. Check it"))
settle_after = json.loads(get(settle_url))
state.save(_settle_row)


def _js_function(source: str, name: str) -> str:
    start = source.index(f"function {name}(")
    return source[start:source.index("\n}\n", start) + 2]


if script and shutil.which("node"):
    harness = pathlib.Path(TMP) / "settle.js"
    harness.write_text("\n".join([
        _js_function(script[0], "abUnitOutcome"), _js_function(script[0], "abSettleUnit"),
        f"const answers = [{json.dumps(settle_before)}, {json.dumps(settle_after)}];",
        "const calls = [], toasts = [];",
        "function abToast(m) { toasts.push(m); }",
        "globalThis.fetch = url => { const a = answers[Math.min(calls.length, 1)]; calls.push(url);",
        "  return Promise.resolve({ok: true, json: () => Promise.resolve(a)}); };",
        "const realTimeout = setTimeout; globalThis.setTimeout = fn => realTimeout(fn, 0);",
        f"abSettleUnit({json.dumps(SETTLE)}, () => console.log(JSON.stringify({{calls, toasts}})));",
    ]), encoding="utf-8")
    proc = subprocess.run(["node", str(harness)], capture_output=True, text=True, timeout=30)
    try:
        ran = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        ran = {"calls": [], "toasts": [], "stderr": proc.stderr[:300]}
    check("abSettleUnit polls the one book and names what happened (real /api/units JSON)",
          ran["calls"][:1] == [settle_url] and ran["toasts"] == ["held - Runtime is 40% off."],
          str(ran)[:400])
api_state = json.loads(get("/api/state"))
check("/api/state reports the ingest dir", api_state.get("ingest_dir") == "/ingest" and "counts" in api_state)
def post_unit(payload: dict) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(urllib.request.Request(
                f"http://127.0.0.1:{PORT}/api/unit",
                headers={"Content-Type": "application/json", "Cookie": COOKIE, "Origin": f"http://127.0.0.1:{PORT}"},
                data=json.dumps(payload).encode()), timeout=10) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        answer = json.loads(exc.read() or b"{}")
        exc.close()
        return exc.code, answer


# 0.19.0-dev13: an ingest Delete removes only the converted copy and forgets (dismisses) the row;
# the torrent keeps seeding. Unconfirmed it changes nothing; confirmed it runs on a throwaway row
# so the rest of this script still sees the seeded ingest book.
status_code, answer = post_unit({"action": "delete", "path": INGEST_KEY})
check("Delete on an ingest row needs confirmation",
      status_code == 400 and state.get(INGEST_KEY) is not None and not state.is_dismissed(INGEST_KEY))
THROWAWAY = "ingest:Throwaway Torrent [TRACKER]"
state.save(UnitState(path=THROWAWAY, status="review", confidence="LOW", title="Throwaway", source="ingest"))
status_code, answer = post_unit({"action": "delete", "path": THROWAWAY, "confirm": True})
check("Delete on an ingest row forgets it and keeps the torrent seeding",
      status_code == 200 and answer.get("dismissed") is True and answer.get("source_kept") is True
      and "still seeding in qBittorrent" in answer.get("source_kept_reason", "")
      and state.get(THROWAWAY) is None and state.is_dismissed(THROWAWAY), f"{status_code} {answer}")
state.undismiss(THROWAWAY)
filtered = get("/?q=connelly")
table_body = re.search(r'<tbody id="ab-body">(.*?)</tbody>', filtered, re.S)
check("?q= narrows server-side",
      "Burning Room" in (table_body.group(1) if table_body else "") and
      (not table_body or "61 Hours" not in table_body.group(1)))

# ---- the Series page: same served-bytes checks, plus the approved copy and the deep link
print("series page:")
check("rail has a Series tab under Library with the missing badge",
      re.search(r'</span> Library.*?href="/series">\s*<span class="ab-glyph">&#9878;</span> Series\s*'
                r'<span class="ab-count"[^>]*>2</span>.*?</span> Settings', html, re.S) is not None)
reacher_window = detail("Lee Child/Jack Reacher/3")
check("a library book's window (fetched) carries the series hook",
      "Jack Reacher &mdash; you're 3 of 5" in reacher_window
      and 'href="/series#jack-reacher"' in reacher_window)
page = get("/series")
check("series: no unexpanded {placeholders}",
      not re.search(r"\{(version|styles|series_script|series_item|body|rail_total)\}", page))
check("series: Series tab is the active one", 'ab-active" href="/series" aria-current="page"' in page
      and 'ab-active ab-alert" href="/series"' not in page)
check("series: card shows owned of total", 'of 5 owned' in page and "2 MISSING" in page)
check("series: missing list heading", "Missing from Jack Reacher &mdash; 2 books" in page)
check("series: row copy", "Not in your library" in page and "I have this" in page
      and "Copy Audible link" in page and "next gap: #4 Personal" in page)
check("series: unnumbered entries hidden behind a toggle", '<details class="ab-series-extra">' in page)
check("series: deep-link target present", 'id="ab-series-jack-reacher"' in page)
check("series: covers go through the local proxy", '/cover?asin=B0000000J4' in page)
tile_hrefs = re.findall(r'<a class="ab-series-tile ab-cover-ph" href="([^"]+)"', page)
check("series: each owned tile links to its book in the library (AB-SERIES-TILE-LINK)",
      tile_hrefs[:3] == ["/?book=" + urllib.parse.quote(f"Lee Child/Jack Reacher/{n}", safe="")
                         for n in (1, 2, 3)]
      and '<a class="ab-series-tile ab-series-gap' not in page, str(tile_hrefs)[:300])
if tile_hrefs:
    linked = get(tile_hrefs[0])
    check("series: a tile's link lands on a library page that holds that row",
          '<tr class="urow" data-on-click="abOpenBook(this, event)" '
          'data-path="Lee Child/Jack Reacher/1"' in linked)
external = set(re.findall(r"https?://[^\"' <>]+", page))
check("series: the only external URLs are Audible book links",
      all(u.startswith("https://www.audible.com/pd/") for u in external), str(sorted(external))[:300])
check("series: no external scripts or stylesheets (the hashed /assets/ ones are put back inline here)",
      "<script src" not in page and 'rel="stylesheet"' not in page)
sscript = re.findall(r"<script>(.*?)</script>", page, re.S)
check("series: exactly one inline script", len(sscript) == 1, f"found {len(sscript)}")
if sscript and shutil.which("node"):
    js = pathlib.Path(TMP) / "series.js"
    js.write_text(sscript[0], encoding="utf-8")
    proc = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True)
    check("series: inline JS parses (node --check)", proc.returncode == 0, proc.stderr.strip()[:400])
api = json.loads(get("/api/series"))
check("/api/series responds", api.get("missing_total") == 2 and api["series"][0]["slug"] == "jack-reacher")

# ---- Discover (0.17.0-dev1): the catalog is faked in-process - this script never searches Audible
print("discover page:")
FAKE_RESULTS = [
    catalog.Product(asin="B00LIBRARY", title="The Burning Room", authors=["Michael Connelly"],
                    narrators=["Titus Welliver"], hours=10.4, year="2014",
                    image="https://m.media-amazon.com/images/I/burning.jpg"),
    catalog.Product(asin="B00NEWBOOK", title="The Late Show", authors=["Michael Connelly"],
                    narrators=["Katherine Moennig"], series="Renée Ballard", sequence="1", hours=10.2,
                    year="2017", image="https://m.media-amazon.com/images/I/late.jpg"),
]
catalog.query = lambda **kw: list(FAKE_RESULTS)
check("rail has a Discover tab between Series and Settings",
      re.search(r'</span> Series.*?href="/discover">\s*<span class="ab-glyph">&#8981;</span> Discover.*?</span> Settings',
                html, re.S) is not None)
disc = get("/discover")
check("discover: no unexpanded {placeholders}",
      not re.search(r"\{(version|styles|discover_script|discover_item|series_item|disc_tabs|disc_body)\}", disc))
check("discover: Discover tab is the active one", 'ab-active" href="/discover" aria-current="page"' in disc)
check("discover: title and author fields, no results before a search",
      'name="title"' in disc and 'name="author"' in disc and 'class="ab-disc-row"' not in disc)
check("discover: no CDN references", "http://" not in disc and "https://" not in disc)
node_check("discover", disc, "discover.js")
shell = get("/discover?title=connelly")
check("discover: a search URL is the shell - the catalog is asked by the job the page polls",
      'id="ab-disc-live"' in shell and "Searching the Audible catalog" in shell
      and 'class="ab-disc-row"' not in shell)
job = json.loads(get("/api/discover/job?title=connelly"))
for _ in range(400):
    if job["state"] != "running":
        break
    time.sleep(0.025)
    job = json.loads(get("/api/discover/job?id=" + job["id"]))
check("discover: the job finishes and carries the results panel",
      job["state"] == "done" and job["count"] == 2,
      str({k: v for k, v in job.items() if k != "html"}))
found = shell.replace('<div id="ab-disc-results" aria-busy="true"></div>',
                      '<div id="ab-disc-results">' + job.get("html", "") + "</div>")
check("discover: results rendered", "2 results for &#8220;connelly&#8221;" in found)
owned_row = re.search(r'data-asin="B00LIBRARY">.*?(?=<div class="ab-disc-row"|</section>)', found, re.S)
check("discover: a book already in the library is marked, with no Add to wishlist",
      owned_row is not None and "In your library" in owned_row.group(0)
      and "Add to wishlist" not in owned_row.group(0))
check("discover: other books get an Add to wishlist button",
      "abWant(this,'search')\">Add to wishlist</button>" in found)
check("discover: covers go through the local proxy, no external URLs",
      "/cover?asin=B00NEWBOOK" in found and "https://" not in found)
status, _, added = fetch("/api/wishlist", json.dumps({"asin": "B00NEWBOOK", "origin": "search"}).encode(),
                         {"Content-Type": "application/json", "Cookie": COOKIE})
check("Add to wishlist adds to the wishlist", status == 200 and json.loads(added).get("added") is True)
wish = get("/discover/wishlist")
check("wishlist tab lists it with Remove", "The Late Show" in wish and "abUnwant(this)" in wish)
check("rail shows the wishlist count", 'id="ab-rail-wanted" title="books on your wishlist">1</span>' in wish)
node_check("wishlist", wish, "wishlist.js")
check("/api/wishlist responds", json.loads(get("/api/wishlist")).get("count") == 1)

# ---- For you (0.17.0-dev1): suggestions from owned authors; again a faked catalog
print("for you page:")
FAKE_BY_AUTHOR = {
    "Lee Child": [catalog.Product(asin="B00MAKEME1", title="Make Me", authors=["Lee Child"],
                                  narrators=["Dick Hill"], hours=13.1, year="2015",
                                  image="https://m.media-amazon.com/images/I/makeme.jpg")],
    # one owned (title + author) and one already wishlisted: neither may be suggested
    "Michael Connelly": list(FAKE_RESULTS),
}
recs_calls: list[dict] = []


def fake_recs_query(**kw):
    recs_calls.append(kw)
    return list(FAKE_BY_AUTHOR.get(kw.get("author") or "", []))


catalog.query = fake_recs_query
before_refresh = get("/discover/for-you")
check("for you: no unexpanded {placeholders}",
      not re.search(r"\{(version|styles|discover_script|discover_item|series_item|disc_tabs|disc_body)\}",
                    before_refresh))
check("for you: Discover shows search and recommendations together",
      'name="title"' in before_refresh and 'id="ab-recs"' in before_refresh and ">For you</a>" not in before_refresh)
check("for you: a page load never queries the catalog", recs_calls == [])
check("for you: Refresh button and status bar", 'id="ab-recs"' in before_refresh
      and 'data-on-click="abRecsRefresh(true)">Refresh</button>' in before_refresh)
status, _, queued = fetch("/api/discover/recommendations", json.dumps({"action": "refresh", "force": True}).encode(),
                          {"Content-Type": "application/json", "Cookie": COOKIE})
check("for you: Refresh queues a background refresh", status == 200 and json.loads(queued).get("queued") is True)
discover.RECS_REFRESHER.join(10)
check("for you: one refresh stays within the call cap", 0 < len(recs_calls) <= discover.MAX_CALLS,
      f"{len(recs_calls)} calls")
recs_page = get("/discover/for-you")
check("for you: section and seed headings", "<h3>More by authors you own</h3>" in recs_page
      and "<h4>Lee Child<span>you own 4</span></h4>" in recs_page)
check("for you: a suggestion with Add to wishlist",
      'data-asin="B00MAKEME1"' in recs_page
      and "abWant(this,'for_you')\">Add to wishlist</button>" in recs_page)
check("for you: owned and wishlisted books are not suggested",
      'data-asin="B00LIBRARY"' not in recs_page and 'data-asin="B00NEWBOOK"' not in recs_page)
check("for you: nothing was added on its own", json.loads(get("/api/wishlist")).get("count") == 1)
check("for you: no CDN references", "http://" not in recs_page and "https://" not in recs_page)
node_check("for you", recs_page, "foryou.js")
recs_api = json.loads(get("/api/discover/recommendations"))
check("/api/discover/recommendations responds", recs_api.get("fetched_at") and recs_api.get("stale") is False)

# ---- series completion (0.17.0-dev1): Want / Want all missing on the Series page
print("series completion:")
spage = get("/series")
smissing = re.search(r'<section class="ab-series-panel" id="ab-series-missing-jack-reacher".*?</section>', spage, re.S)
smissing = smissing.group(0) if smissing else ""
check("series: card names the source of the total",
      '<div class="ab-series-src">total from the Audible catalog &#183; checked just now</div>' in spage)
check("series: each missing row has an Add to wishlist button",
      smissing.count('data-on-click="abSeriesWant(this)">Add to wishlist</button>') == 2)
check("series: one Want all missing button",
      'data-series="jack-reacher"' in smissing and '>Want all 2 missing</button>' in smissing)
check("series: missing rows show sequence and runtime",
      '<span class="ab-series-seq">4</span>' in smissing and "12.9 hrs" in smissing)
node_check("series completion", spage, "series-want.js")
before_all = json.loads(get("/api/wishlist")).get("count")
status, _, wanted_all = fetch("/api/wishlist", json.dumps({"series": "jack-reacher", "missing": "all"}).encode(),
                              {"Content-Type": "application/json", "Cookie": COOKIE})
wanted_all = json.loads(wanted_all or "{}")
check("Want all missing adds every missing entry",
      status == 200 and wanted_all.get("added") == ["B0000000J4", "B0000000J5"]
      and wanted_all.get("count") == before_all + 2)
spage = get("/series")
check("series: after Want all, the panel says they are all wanted",
      "All 2 on your wishlist" in spage and 'data-on-click="abSeriesWantAll(this)"' not in spage)
check("series: the wishlist lists them from the series", "Personal" in get("/discover/wishlist"))

# ---- Settings (0.21.0-dev5: five tabs; each check reads the tab it belongs to, inside its visible panel)
print("settings page:")


def active_panel(page: str) -> str:
    """The one tab panel the page shows (the others are in the page, hidden, for the one Save)."""
    found = re.search(r'<div class="ab-tabpanel" id="ab-tab-(\w+)" data-tab="\w+">', page)
    if not found:
        return ""
    rest = page[found.start():]
    end = re.search(r'<div class="ab-tabpanel" id=|<div class="ab-editbar"|</section>\s*</main>', rest[1:])
    return rest[: end.start() + 1] if end else rest


settings_page = get("/settings")
library_tab = active_panel(settings_page)
account_page = get("/settings?tab=account")
account_tab = active_panel(account_page)
advanced_tab = active_panel(get("/settings?tab=advanced"))
trash_tab = active_panel(get("/settings?tab=trash"))
check("settings: Trash retention and empty state",
      'data-setting="trash_retention_days"' in trash_tab and "Trash is empty." in trash_tab)
tab_bar = settings_page.split('<nav class="chips ab-tabs" aria-label="Settings sections">')[1].split("</nav>")[0]
check("settings: the tab bar lists Library, Watcher, Account, Advanced, Trash in order",
      re.findall(r'href="/settings\?tab=(\w+)"', tab_bar)
      == ["library", "watcher", "account", "advanced", "trash"]
      and '<a class="chip on" href="/settings?tab=library" aria-current="page">Library</a>' in tab_bar
      and tab_bar.count(" on\"") == 1, tab_bar[:300])
check("settings: ?tab=account marks Account and shows its panel",
      '<a class="chip on" href="/settings?tab=account" aria-current="page">Account</a>' in account_page
      and 'id="ab-tab-account" data-tab="account">' in account_page)
check("settings: an unknown tab opens Library", 'id="ab-tab-library" data-tab="library">' in get("/settings?tab=nonsense"))
check("settings: no unexpanded {placeholders}",
      not re.search(r"\{(styles|settings_tabs|library_panel|watcher_panel|advanced_panel|account_panel|savebar_hidden|"
                    r"settings_script|account_script|acct_user|acct_min)\}", settings_page + account_page))
check("settings: one form, one Save settings, every setting in it exactly once",
      settings_page.count(">Save settings</button>") == 1
      and settings_page.count('<button class="ab-save" type="submit">Save settings</button>') == 1
      and (lambda form: sorted(re.findall(r'data-setting="(\w+)"', form)) == sorted(set(re.findall(r'data-setting="(\w+)"', form)))
           and len(re.findall(r'data-setting="', form))
           == len(re.findall(r'data-setting="', re.sub(r"<script>.*?</script>", "", settings_page, flags=re.S))))(
          settings_page.split('<form id="ab-settings-form"')[1].split("</form>")[0]))
check("settings: Account tab names the signed-in user",
      'class="ab-acct"' in account_tab and '<b id="ab-acct-user">verify</b>' in account_tab)
check("settings: change-password and change-username forms",
      'data-acct="password"' in account_tab and 'data-acct="username"' in account_tab
      and account_tab.count('name="current"') == 3)  # password, username, and (P6) the new-credential form
check("settings: API credentials panel (list, new-credential form with label, scope and password, "
      "revoke asks first, token shown once and never in the page)",
      'id="ab-keys-head">API credentials<' in account_tab and 'id="ab-keys"' in account_tab
      and 'data-on-submit="abKeyCreate(this)"' in account_tab
      and 'name="label"' in account_tab and '<option value="read"' in account_tab
      and '<option value="write"' in account_tab
      and 'id="ab-key-new"' in account_tab and "id=\"ab-key-token\"" in account_tab
      and re.search(r"function abKeyRevoke[\s\S]*?confirm\(", web.ACCOUNT_SCRIPT)
      and "abk_" not in account_tab.replace("API credentials", ""))
check("settings: reset-password hint", "docker exec -it audiobind audiobind reset-password" in account_tab)
check("settings: sign-out is a POST form to /logout", 'method="post" action="/logout"' in account_tab)
check("settings: the Save bar is hidden on the Account tab (nothing to save there)",
      '<div class="ab-editbar ab-editbar-tight" hidden>' in account_page)
check("settings: output format select with the three choices and the player note",
      'data-setting="output_format"' in library_tab and '<option value="M4B + MP3"' in library_tab
      and '<option value="MP3"' in library_tab and "Audiobookshelf" in library_tab)
check("settings: Advanced holds the region and the container-only list (the egress pin is on Watcher)",
      all(t in advanced_tab for t in ('data-setting="region"', "<code>TRACKER_PROXY</code>",
                                      "<code>TRACKER_HOME_IP</code>"))
      and 'data-setting="expected_egress"' not in advanced_tab
      and 'data-setting="output_format"' not in advanced_tab and 'data-setting="qbit_url"' not in advanced_tab)
check("settings: the egress pin is on the Watcher tab",
      'data-setting="expected_egress"' in active_panel(get("/settings?tab=watcher")))
# 0.21.0-dev5: the Watcher fields hold typed URLs (the tracker, qBittorrent), so "no CDN" means what it
# guards: nothing is loaded from another host - no external src/href, CSS url() or @import
EXTERNAL_LOAD = re.compile(r"""(?:src|href)\s*=\s*["']https?://|url\(\s*["']?https?://|@import""", re.I)
check("settings: no CDN references", not EXTERNAL_LOAD.search(settings_page))
node_check("settings", settings_page, "settings.js")
check("settings: Library card with the layout warning, Preview, Apply and the confirm modal",
      'id="library"' in library_tab and "Match Audiobookshelf layout" in library_tab
      and "may treat a renamed folder as a new book and lose its listening progress" in library_tab
      and 'data-on-click="abAbsPreview()"' in library_tab and 'data-on-click="abAbsAsk()"' in library_tab
      and 'id="ab-modal"' in settings_page)

# ---- the wishlist watcher (0.18.0-dev1): state chips, Retry, Settings > Watcher. The web server
# never starts the watcher (only the daemon does) and the tracker client factory is replaced, so
# nothing here can reach a tracker or qBittorrent.
print("wishlist watcher:")
from audiobind import watcher                                # noqa: E402

def _no_tracker_client(route=None):
    raise AssertionError("verify-page must not build a tracker client")


watcher.make_tracker = _no_tracker_client
watcher.make_qbit = lambda: (_ for _ in ()).throw(AssertionError("verify-page must not build a qBittorrent client"))
CONFIG.tracker_session = ""
check("watcher: off without a tracker session", not watcher.configured() and not watcher.WATCHER.alive)
off_settings = get("/settings?tab=watcher")
check("watcher: Settings section, off, is one short block",
      'id="watcher"' in off_settings and "Acquisition source (optional)" in off_settings
      and "finish setting up your tracker and download client" in off_settings
      and 'id="ab-qbit-address"' in off_settings
      and 'id="ab-watch-run"' not in off_settings and 'id="ab-watch-toggle"' not in off_settings)
notracker_pages = get("/") + get("/discover") + get("/discover/for-you") + get("/discover/wishlist") + get("/series")
check("no tracker: no wishlist tab, rail count or Add to wishlist anywhere",
      "/discover/wishlist" not in notracker_pages and 'id="ab-rail-wanted"' not in notracker_pages
      and ">Add to wishlist</button>" not in notracker_pages
      and 'data-on-click="abSeriesWantAll(' not in notracker_pages
      and 'data-on-click="abSeriesWant(' not in notracker_pages)
# LIBRARY-REDESIGN: the ingest line is configuration, so it left the Library page's rail for Settings
check("no tracker: the ingest folder is said to work either way",
      "converted whether or not the watcher is configured" in get("/settings"))
status, _, refused = fetch("/api/watcher", json.dumps({"action": "run"}).encode(),
                           {"Content-Type": "application/json", "Cookie": COOKIE})
check("Run a cycle now is refused while the watcher is off", status == 409 and "TRACKER_SESSION" in refused)
CONFIG.tracker_session = "VERIFY-SESSION"
wl_rows = [("B0VERWANT1", "wanted", ""), ("B0VERDOWN1", "downloading", "sent to qBittorrent: #1 'x'"),
           ("B0VERDONE1", "downloaded", "downloaded - waiting for the converted book"),
           ("B0VERLIB01", "in_library", "in your library"), ("B0VERNF001", "not_found", "not found on the tracker in 3 searches"),
           ("B0VERERR01", "error", 'download of tracker torrent #9 failed <"boom">')]
for asin, wl_status, wl_note in wl_rows:
    state.wishlist_add({"asin": asin, "title": f"Verify {wl_status}", "authors": ["V. Writer"], "origin": "search"})
    if wl_status == "downloaded":  # only reachable through downloading
        state.wishlist_set_status(asin, "downloading")
    if wl_status != "wanted":
        state.wishlist_set_status(asin, wl_status, note=wl_note, checked=True)
wl_page = get("/discover/wishlist")
check("wishlist: one chip per state", all(f'class="ab-disc-pill ab-wl-{s}"' in wl_page for _, s, _ in wl_rows))
check("wishlist: downloaded row shows the DOWNLOADED badge and its note, no Retry",
      ">DOWNLOADED</span>" in wl_page and "downloaded - waiting for the converted book" in wl_page)
check("wishlist: Retry only on not found / error",
      wl_page.count('data-on-click="abRetry(this)">Retry</button>') == 2)
check("wishlist: notes escaped", 'failed &lt;"boom"&gt;' in wl_page and '<"boom">' not in wl_page)
check("wishlist: last checked shown", "never checked" in wl_page and "checked just now" in wl_page)
check("wishlist: rail item present with the tracker configured", 'href="/wishlist"' in get("/discover"))
check("wishlist: no unexpanded {placeholders}",
      not re.search(r"\{(version|styles|discover_script|discover_item|series_item|disc_tabs|disc_body)\}", wl_page))
check("wishlist: no external URLs", "http://" not in wl_page and "https://" not in wl_page)
node_check("wishlist watcher", wl_page, "wishlist-watcher.js")
status, _, retried = fetch("/api/wishlist/retry", json.dumps({"asin": "B0VERERR01"}).encode(),
                           {"Content-Type": "application/json", "Cookie": COOKIE})
check("Retry puts an error row back to wanted", status == 200 and json.loads(retried)["item"]["status"] == "wanted")
CONFIG.tracker_session, CONFIG.qbit_user, CONFIG.qbit_pass = "VERIFY-SECRET-COOKIE", "admin", "VERIFY-SECRET-PASS"
CONFIG.qbit_url = "http://qbit.example:8080"  # an empty address means "not set", and the watcher stays off
on_settings = get("/settings?tab=watcher")
check("watcher: Check IP, the search-title box and the folder-check detail are on the tab",
      'id="ab-checkip"' in on_settings and 'id="ab-checkip-ip" readonly' in on_settings
      and 'id="ab-watch-test-query"' in on_settings and 'id="ab-watch-test-fb-detail"' in on_settings)
check("watcher: enabled section with Run and Pause", '<span class="ok">Enabled</span>' in on_settings
      and 'data-on-click="abWatcher(\'run\')" title=' in on_settings and "Pause watcher" in on_settings)
status, _, paused = fetch("/api/watcher", json.dumps({"action": "pause"}).encode(),
                          {"Content-Type": "application/json", "Cookie": COOKIE})
check("Pause is persisted", status == 200 and state.get_meta(watcher.META_PAUSED) is True)
paused_settings = get("/settings?tab=watcher")
check("watcher: paused section offers Resume", "Resume watcher" in paused_settings)
watcher_served = on_settings + paused_settings + get("/api/watcher") + get("/discover/wishlist")
check("watcher: the session and QBIT_PASS are never served",
      "VERIFY-SECRET-COOKIE" not in watcher_served and "VERIFY-SECRET-PASS" not in watcher_served)

# ---- 0.21.0-dev5: the watcher's connection settings on the page
print("watcher connection settings:")
# pass 3: the Watcher tab is a status header and the tiles 1 Tracker, 2 Session, 3 Download client, 4 Watching
watch_block = on_settings[on_settings.index('<section class="ab-acct ab-watch" id="watcher"'):]
watch_block = watch_block[:watch_block.index('<div class="ab-tabpanel" id="ab-tab-advanced"')]
filled_buttons = watch_block.count('class="ab-save"')
watch_tiles = re.findall(r'data-tile="(\w+)"', watch_block)
check("watcher: tiles Tracker / Session / Download client / Watching, every setting once, no filled button",
      watch_tiles == ["tracker", "session", "client", "watching"]
      and all(watch_block.count(f'data-setting="{k}"') == 1 for k in config.WATCHER_SETTING_KEYS)
      and "How often it looks" in watch_block and "Test the tracker" in watch_block
      and filled_buttons == 0, f"tiles {watch_tiles}, {filled_buttons} filled buttons in the panel")
check("watcher: the secrets are empty password boxes that say a value is set",
      watch_block.count('type="password" class="ab-in" value="" data-initial="" placeholder="set - leave blank to keep it"') == 2
      and watch_block.count("data-clear") == 2,
      str(re.findall(r'<input type="password"[^>]*>', watch_block))[:300])
check("watcher: proxy and home IP are named as container-only",
      "<code>TRACKER_PROXY</code> and <code>TRACKER_HOME_IP</code>" in on_settings)


def post_json(path: str, payload: dict):
    return fetch(path, json.dumps(payload).encode(), {"Content-Type": "application/json", "Cookie": COOKIE})


# AB-AUTH-5: a session value must look like a cookie - 24+ characters, no spaces
GUI_SESSION = "VERIFY-GUI-SESSION-0123456789"
status, _, saved = post_json("/api/settings", {"settings": {"tracker_session": GUI_SESSION,
                                                            "qbit_pass": "VERIFY GUI PASS", "qbit_category": "books"}})
check("saving a session and a password from the page", status == 200
      and config.setting_effective("tracker_session") == GUI_SESSION
      and config.setting_effective("qbit_pass") == "VERIFY GUI PASS", f"{status} {saved}")
status, _, reset_answer = post_json("/api/settings", {"reset": True})
gui_served = get("/settings") + get("/api/state") + get("/api/watcher") + saved + reset_answer
check("the secrets saved from the page are never served (page, /api/state, /api/watcher, save and reset answers)",
      not any(secret in gui_served for secret in (GUI_SESSION, "VERIFY GUI PASS", "VERIFY-SECRET-COOKIE",
                                                  "VERIFY-SECRET-PASS")))
check("Reset conversion, scanning, catalog and Watcher limits and guard leaves connection settings alone",
      config.setting_effective("tracker_session") == GUI_SESSION and config.is_custom("qbit_category"))
status, _, _ = post_json("/api/settings", {"settings": {"tracker_session": ""}})
check("a blank secret keeps the saved one", status == 200 and config.setting_effective("tracker_session") == GUI_SESSION)
status, _, bad = post_json("/api/settings", {"settings": {"tracker_url": "not a url", "watch_interval": "often"}})
check("a bad URL and a non-number are refused with a plain message",
      status == 400 and "Tracker URL:" in bad and "Check the wishlist every:" in bad, f"{status} {bad}")
status, _, _ = post_json("/api/settings", {"reset_keys": ["tracker_session", "qbit_pass", "qbit_category"]})
check("Reset to container value hands each back", status == 200
      and config.setting_effective("tracker_session") == "VERIFY-SECRET-COOKIE" and not config.is_custom("qbit_category"))
for route in ("/api/watcher/test-qbit", "/api/watcher/test-tracker"):
    status, headers, _ = fetch(route, headers={"Cookie": COOKIE})
    check(f"{route}: GET is refused (POST only)", status == 405 and headers.get("Allow") == "POST", str(status))
    status, _, _ = fetch(route, b"{}", {"Content-Type": "application/json"})
    check(f"{route}: needs a signed-in session", status in (401, 403), str(status))
    status, _, answer = post_json(route, {})
    check(f"{route}: fails closed with a plain message when the target cannot be reached",
          status == 502 and json.loads(answer).get("ok") is False and json.loads(answer).get("message"), f"{status} {answer}")
check("watcher settings: no unexpanded {placeholders}",
      not re.search(r"\{(watcher_section|watcher_script|account_section)\}", on_settings))
check("watcher settings: no CDN references", not EXTERNAL_LOAD.search(on_settings))
node_check("watcher settings", on_settings, "watcher-settings.js")
CONFIG.tracker_session, CONFIG.qbit_user, CONFIG.qbit_pass = "", "", ""
CONFIG.qbit_url = ""  # a fresh install has no download client address: the wizard pre-fills one

# ---- the "Set up downloading" wizard (0.26.0, passes A and B): card, entry button, steps 1-4, end, guard
print("\nset up downloading wizard:")
WIZ = "/setup/downloading"
status, headers, _ = fetch(WIZ)
check("wizard: signed out, the page goes to the sign-in (F10: and back)",
      status == 303 and headers.get("Location") == "/login?next=%2Fsetup%2Fdownloading",
      f"{status} {headers.get('Location')}")
status, _, _ = fetch("/api/setup/downloading", b'{"action":"dismiss"}', {"Content-Type": "application/json"})
check("wizard: signed out, an answer is refused", status in (401, 403), str(status))
status, headers, _ = fetch("/api/setup/downloading", headers={"Cookie": COOKIE})
check("wizard: the answer route is POST only", status == 405 and headers.get("Allow") == "POST", str(status))
library_page = get("/")
watcher_tab = get("/settings?tab=watcher")
check("wizard: the one-time card is on the Watcher tab; the Library page keeps one line pointing there",
      'id="ab-wizcard"' in watcher_tab and ">No, just my library</button>" in watcher_tab
      and f'href="{WIZ}">Set up downloading</a>' in watcher_tab and 'id="ab-wizcard"' not in library_page
      and library_page.count('<p class="ab-feedline">') == 1
      and 'href="/settings?tab=watcher"' in library_page)
check("wizard: the Watcher tab has the Set up downloading button (hidden until the card is answered)",
      '<div class="ab-acct-row ab-wiz-open" hidden>' in watcher_tab and 'id="ab-wiz-open"' in watcher_tab)
step0 = get(WIZ)
check("wizard: a new install opens on step 0, Your folders, with both checks and a way on",
      ">Your folders</h2>" in step0 and 'id="ab-wiz-folders"' in step0
      and ">Library</dt>" in step0 and ">Output</dt>" in step0
      and f'href="{WIZ}?step=1">Next: how books arrive</a>' in step0 and "Step 1 of 4" not in step0)
step1 = get(WIZ + "?step=1")
check("wizard: step 1 is served with the three answers and the whole step list",
      "Step 1 of 4" in step1 and step1.count('<input type="radio" name="ab-arrive"') == 3
      and '<span class="ab-wiz-n">Start</span>' in step1 and "0 Your folders" not in step1
      and all(n in step1 for n in ("How books arrive", "Download client",
                                   "The address the tracker sees", "Your tracker", "Done")))
check("wizard: no unexpanded {placeholders}", not re.search(r"\{(disc_body|discover_script|page_title|styles)\}", step1))
check("wizard: no CDN references", not EXTERNAL_LOAD.search(step1))
node_check("wizard step 1", step1, "wizard-1.js")
status, _, answer = post_json("/api/setup/downloading", {"action": "mode", "mode": "tracker"})
check("wizard: the 'private tracker' answer is stored", status == 200 and json.loads(answer).get("mode") == "tracker",
      f"{status} {answer}")
step1_after = get(WIZ + "?step=1")
check("wizard: step 1 then shows the ingest status and the way on",
      'id="ab-wiz-ingest"' in step1_after and 'id="ab-wiz-next"' in step1_after and 'value="tracker" checked' in step1_after)
step2 = get(WIZ + "?step=2")
check("wizard: step 2 is served and the address is pre-filled from the Host the browser used",
      "Step 2 of 4" in step2 and 'id="ab-wiz-url" value="http://127.0.0.1:8080"' in step2)
check("wizard: step 2 has every box labelled", all(f'for="ab-wiz-{f}"' in step2
                                                  for f in ("client", "url", "user", "pass", "category")))
check("wizard: Back goes to step 1", f'id="ab-wiz-back" href="{WIZ}?step=1"' in step2)
node_check("wizard step 2", step2, "wizard-2.js")
status, _, _ = post_json("/api/settings", {"settings": {"qbit_pass": "VERIFY WIZ PASS", "qbit_url": "http://127.0.0.1:1",
                                                        "qbit_user": "verify-wiz-user"}})
status, _, tested = post_json("/api/setup/downloading", {"action": "test"})
test_answer = json.loads(tested)
check("wizard: Test answers in plain words and retries once on the loopback address",
      status == 502 and test_answer.get("ok") is False and test_answer.get("retried") is False
      and test_answer.get("message"), f"{status} {tested}")
check("wizard: the password is never served (step 2, the test answer, the Watcher tab)",
      "VERIFY WIZ PASS" not in get(WIZ + "?step=2") + tested + get("/settings?tab=watcher"))
step3 = get(WIZ + "?step=3")
check("wizard: step 3 is built: the address box, Check again, Back and Continue",
      "Step 3 of 4" in step3 and "is not built yet" not in step3 and 'id="ab-wiz-addr"' in step3
      and 'id="ab-wiz-recheck"' in step3 and f'href="{WIZ}?step=2"' in step3
      and f'href="{WIZ}?step=4"' in step3)
node_check("wizard step 3", step3, "wizard-3.js")
from audiobind import egress  # noqa: E402 - stubbed: the page check never asks a real address lookup
_real_egress_fetch = egress._fetch
egress._fetch = lambda url, proxy, timeout: "198.51.100.7"
status, _, rechecked = post_json("/api/setup/downloading", {"action": "address"})
egress._fetch = _real_egress_fetch
step3 = get(WIZ + "?step=3")
check("wizard: Check again finds the address (stubbed lookup) and step 3 then shows it with the time",
      status == 200 and json.loads(rechecked).get("ip") == "198.51.100.7"
      and "198.51.100.7" in step3 and "Last checked:" in step3, f"{status} {rechecked}")
step4 = get(WIZ + "?step=4")
check("wizard: step 4 is built: every box labelled and in order, Test, Back and Continue",
      "Step 4 of 4" in step4 and "is not built yet" not in step4
      and all(f'for="ab-wiz-{f}"' in step4 for f in ("turl", "tsession", "tcookie", "tpath", "tbody",
                                                     "tmethod", "tenc", "tcat", "tdl"))
      and step4.index('id="ab-wiz-turl"') < step4.index('id="ab-wiz-tsession"')
      < step4.index('id="ab-wiz-tpath"')
      and 'id="ab-wiz-test"' in step4 and f'href="{WIZ}?step=3"' in step4)
node_check("wizard step 4", step4, "wizard-4.js")
status, _, tracker_tested = post_json("/api/setup/downloading", {"action": "tracker_test"})
check("wizard: step 4's Test sends nothing while a box is missing, and says which",
      status == 502 and json.loads(tracker_tested).get("sent") is False
      and json.loads(tracker_tested).get("message", "").startswith("Fill in these first:"),
      f"{status} {tracker_tested}")
done = get(WIZ + "?step=done")
check("wizard: the end state renders, names what is missing and links on",
      'id="ab-wiz-summary"' in done and 'id="ab-wiz-title">Done</h2>' in done
      # 2026-12-25-ux-9: the tracker is unfinished here, so the way on is step 4, not a wishlist not there yet
      and f'id="ab-wiz-tracker" href="{WIZ}?step=4">Finish tracker setup</a>' in done
      and 'href="/discover/wishlist"' not in done
      and 'href="/?status=all"' in done and f'href="{WIZ}?step=4"' in done)
node_check("wizard end", done, "wizard-done.js")
_site = __import__("codecs").decode("zlnabanzbhfr", "rot13")  # spelled indirectly: this file ships too
_start = step4.find('id="ab-wiz-definitions"')
_box = step4[_start:step4.find('id="ab-wiz-preset', _start)] if _start >= 0 else ""
check("wizard: only the shipped definition names a tracker site, and only in step 4's Choose your site",
      not any(_site in page.lower() for page in (step1, step2, step3, done))
      and _site not in step4.replace(_box, "").lower()
      and "MyAnonamouse" in _box,
      f"others={[_site in p.lower() for p in (step1, step2, step3, done)]} "
      f"outside={_site in step4.replace(_box, '').lower()} box={len(_box)} {_box[:200]!r}")
status, _, _ = post_json("/api/settings", {"reset_keys": ["qbit_url", "qbit_user", "qbit_pass"]})
status, _, _ = post_json("/api/setup/downloading", {"action": "mode", "mode": "library"})
done_page = get(WIZ + "?step=1")
check("wizard: 'only my library' closes the flow with the plain sentence and goes back to the Library",
      "Audiobind will convert what is already in your library." in done_page and 'href="/?status=all"' in done_page
      and 'id="ab-wiz-title">Done</h2>' in get(WIZ + "?step=2"))
check("wizard: answering it also answers the card and the Library line",
      'id="ab-wizcard"' not in get("/settings?tab=watcher") and '<p class="ab-feedline">' not in get("/"))
status, _, _ = post_json("/api/setup/downloading", {"action": "mode", "mode": "teleport"})
check("wizard: an answer it does not know is refused", status == 400, str(status))

creds = state.get_credentials()
served = html + settings_page + get("/api/state") + get("/api/units")
check("no password, hash or salt in any served page",
      "verify-pass-1" not in served and creds.password_hash not in served and creds.salt not in served)

# ---- P4: assets. The pages name hashed /assets/ URLs; a browser gets code from there, not from the HTML
print("assets:")


def raw_page(path: str, cookie: str = "") -> str:
    headers = {"Cookie": cookie} if cookie else {}
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", headers=headers)
    return urllib.request.urlopen(req, timeout=10).read().decode()


for _name, _path, _cookie in (
    ("login", "/login", ""), ("library", "/", COOKIE), ("settings", "/settings", COOKIE),
    ("series", "/series", COOKIE), ("discover", "/discover", COOKIE),
):
    _raw = raw_page(_path, _cookie)
    _refs = re.findall(r'(?:href|src)="(/assets/[^"]+)"', _raw)
    check(f"{_name}: stylesheet is a hashed link, no <style> block",
          _refs[:1] == [web.STYLES_HREF] and "<style" not in _raw.lower(), str(_refs[:2]))
    check(f"{_name}: no executable inline script (the page data is a JSON block)",
          not re.findall(r"<script>", _raw)
          and all(m == ' type="application/json" id="ab-data"'
                  for m in re.findall(r"<script( [^>]*)?>", _raw) if m and "src=" not in m))
    check(f"{_name}: no on*= handler and no style= attribute",
          not re.search(r"<[^>]*\son[a-z]+\s*=", _raw) and not re.search(r"<[^>]*\sstyle\s*=", _raw))
    check(f"{_name}: no script payload inlined", "function abReloadKeepPlace" not in _raw)
    if _name != "login":
        check(f"{_name}: shared script and the page's own, both deferred",
              _raw.count("defer></script>") == 2 and web.NAV_SRC in _refs)
for _path, (_status, _headers, _body) in sorted(ASSET_SEEN.items()):
    _gz = len(gzip.compress(_body.encode(), compresslevel=web.GZIP_LEVEL, mtime=0))
    print(f"       {_path}  {len(_body.encode())} bytes, {_gz} gzip")
    _h = {k.lower(): v for k, v in _headers.items()}
    check(f"asset {_path.rsplit('/', 1)[1]}: 200, immutable year cache, Vary, type",
          _status == 200 and _h.get("cache-control") == "public, max-age=31536000, immutable"
          and _h.get("vary") == "Accept-Encoding"
          and _h.get("content-type", "").startswith(("text/css", "application/javascript")),
          str(_h))
_req = urllib.request.Request(
    f"http://127.0.0.1:{PORT}{web.STYLES_HREF}", headers={"Accept-Encoding": "gzip"})
with urllib.request.urlopen(_req, timeout=10) as _resp:
    _packed, _enc, _vary = _resp.read(), _resp.headers.get("Content-Encoding"), _resp.headers.get("Vary")
check("stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source",
      _enc == "gzip" and _vary == "Accept-Encoding" and gzip.decompress(_packed) == web.STYLES.encode())

server.shutdown()
state.close()
shutil.rmtree(TMP, ignore_errors=True)
print("\nFAILURES:", problems if problems else "none")
sys.exit(1 if problems else 0)

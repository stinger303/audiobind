"""AB-INDEX-RETRIEVAL: identify a recording from a local, community-maintained index.

The matcher asks a retailer's search box for one recording and sometimes the answer is not in the 10-25
rows it gets back. This module reads a bulk recording index (a CC0 SQLite file, rebuilt daily) from disk,
with no network call at lookup time, and returns candidates *with the evidence behind each*. It is
**evidence only**: nothing here is read by a grade, a confidence, an action or a publish gate.

Two halves, both stdlib only:

* **fetch / refresh** - ``refresh()`` downloads the newest ``meta.sqlite.gz`` the index's release API lists,
  verifies its sha256 *before anything else*, unpacks it beside the live file and swaps it in atomically.
  One previous *compressed* copy is kept for ``rollback()``. It never runs while a conversion or the manual
  queue is busy, and never at all while the setting is off (no directory, no file, no request).
* **lookup** - ``lookup()`` opens the file read-only (one connection, behind a lock) and walks four rungs,
  stopping at the first that yields candidates: embedded ASIN/ISBN, title + author, title, series + position.

Facts about the real file (schema_version 14, checked against the 2026-12-04 release):

* a recording's key is ``(work_id, id)``. ``recordings.id`` is a narrator/year slug *shared across works*,
  so every join to ``recording_asins`` / ``chapters`` / ``recording_narrators`` uses **both** columns;
* ``recordings.runtime_min`` is **minutes**; ``chapters.start_ms`` / ``length_ms`` are **milliseconds**.
  ``lookup(runtime_min=...)`` takes minutes and nothing here ever compares minutes to seconds;
* ``schema_version`` is a row of the ``meta`` key/value table, not a column;
* ``search_fts`` is FTS5 over ``kind`` (``work`` / ``series`` / ``person``), ``id``, ``title``, ``names``.

A missing, unreadable, corrupt or wrong-schema index is "unavailable until <time>": one log line, no
candidates, no exception.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__
from .config import CONFIG, INDEX_MAX_AGE_BOUNDS, effective_val

log = logging.getLogger("audiobind")

#: where the newest asset is found when INDEX_URL is blank: the index's own release API (newest first)
DEFAULT_RELEASES_API = "https://api.github.com/repos/Kodestar/audiosilo-meta/releases?per_page=10"
ASSET_NAME = "meta.sqlite.gz"
#: a compressed asset above this is refused with one log line (the real one is ~570 MB)
MAX_ASSET_BYTES = 2 * 1024**3
#: a decompression bomb guard: the real file is ~2.2 GB
MAX_UNPACKED_BYTES = 8 * 1024**3
#: the candidate's runtime must be within this many percent of the file's to count
RUNTIME_WINDOW_PCT = 2.0
#: schema_version the queries were written and checked against; later versions are accepted only while every
#: table and column below is still there
MIN_SCHEMA_VERSION = 14
#: one lookup may take this long before it is cut off (an over-common title can match half the index)
QUERY_BUDGET_S = 3.0
#: how long an unreadable index is left alone before it is looked at again
UNAVAILABLE_FOR_S = {"missing": 600.0, "broken": 3600.0}
#: after a failed refresh, the next automatic attempt waits this long
REFRESH_RETRY_S = 6 * 3600.0
MAX_CANDIDATES = 5

REQUIRED_TABLES = {
    "meta": ("key", "value"),
    "works": ("id", "title", "language"),
    "work_authors": ("work_id", "person_id", "ord"),
    "recordings": ("work_id", "id", "abridged", "language", "runtime_min", "release_date", "publisher",
                   "copyright_year"),
    "recording_asins": ("region", "asin", "work_id", "recording_id"),
    "recording_isbns": ("work_id", "recording_id", "isbn"),
    "work_isbns": ("work_id", "isbn"),
    "chapters": ("work_id", "recording_id", "idx", "start_ms", "length_ms"),
    "series": ("id", "name"),
    "series_works": ("series_id", "work_id", "position"),
    "recording_narrators": ("work_id", "recording_id", "person_id", "ord"),
    "people": ("id", "name"),
    "search_fts": ("kind", "id", "title", "names"),
}

# ---------------------------------------------------------------------------------------------- queries
#: the exact statements each rung issues
SQL_ASIN = "SELECT work_id, recording_id FROM recording_asins WHERE asin = ?"
SQL_ISBN_RECORDING = "SELECT work_id, recording_id FROM recording_isbns WHERE isbn = ?"
SQL_ISBN_WORK = "SELECT work_id FROM work_isbns WHERE isbn = ?"
SQL_WORKS_FTS = ("SELECT id FROM search_fts WHERE search_fts MATCH ? AND kind = 'work' "
                 "ORDER BY rank LIMIT ?")
SQL_SERIES_EXACT = "SELECT id FROM series WHERE name = ? COLLATE NOCASE LIMIT 10"
SQL_SERIES_FTS = ("SELECT id FROM search_fts WHERE search_fts MATCH ? AND kind = 'series' "
                  "ORDER BY rank LIMIT 5")
SQL_SERIES_WORKS = "SELECT work_id FROM series_works WHERE series_id = ? AND position = ?"
_SQL_RECORDING = ("SELECT r.work_id, r.id, r.abridged, r.language, r.runtime_min, r.release_date, "
                  "r.copyright_year, r.publisher, w.title FROM recordings r JOIN works w ON w.id = r.work_id")
SQL_RECORDINGS_OF_WORKS = _SQL_RECORDING + " WHERE r.work_id IN ({marks})"
SQL_RECORDING_ONE = _SQL_RECORDING + " WHERE r.work_id = ? AND r.id = ?"
SQL_ASINS_OF = "SELECT region, asin FROM recording_asins WHERE work_id = ? AND recording_id = ?"
SQL_NARRATORS_OF = ("SELECT p.name FROM recording_narrators n JOIN people p ON p.id = n.person_id "
                    "WHERE n.work_id = ? AND n.recording_id = ? ORDER BY n.ord")
SQL_CHAPTER_COUNT = "SELECT COUNT(*) FROM chapters WHERE work_id = ? AND recording_id = ?"

_ASIN_RE = re.compile(r"^B0[0-9A-Z]{8}$")
_ISBN_RE = re.compile(r"^(?:\d{9}[\dX]|\d{13})$")
_HEX64_RE = re.compile(r"\b[0-9a-fA-F]{64}\b")
#: words in a folder name that are not part of a title; dropping one only widens the match (an AND of the
#: rest), it can never exclude the right recording
_NOISE = frozenset({"unabridged", "abridged", "audiobook", "audio", "m4b", "mp3", "hd", "retail", "complete"})
_SERIES_NOISE = frozenset({"series", "saga", "trilogy", "book", "books", "novel", "novels", "cycle"})
_STOP = frozenset({"the", "a", "an", "of", "and", "to", "in", "on", "for", "or", "by", "at", "is"})
_NAME_SUFFIX = frozenset({"jr", "sr", "ii", "iii", "iv", "phd", "md"})


# ------------------------------------------------------------------------------------------------ paths
def index_dir() -> Path:
    return Path(CONFIG.state_dir) / "index"


def db_path() -> Path:
    return index_dir() / "meta.sqlite"


def _gz_path() -> Path:
    return index_dir() / "meta.sqlite.gz"


def _prev_path() -> Path:
    return index_dir() / "meta.sqlite.gz.prev"


def _part_path() -> Path:
    return index_dir() / "meta.sqlite.gz.part"


def _tmp_path() -> Path:
    return index_dir() / "meta.sqlite.tmp"


def _current_path() -> Path:
    return index_dir() / "current.json"


def _journal_path() -> Path:
    return index_dir() / "install.json"


#: the only names an installation journal may move; a journal naming anything else is not acted on
_INSTALL_NAMES = frozenset({"meta.sqlite", "meta.sqlite.tmp", "meta.sqlite.gz", "meta.sqlite.gz.prev",
                            "meta.sqlite.gz.part"})


# ---------------------------------------------------------------------------------------------- settings
def enabled() -> bool:
    return str(effective_val("index_enabled") or "off").strip().lower() == "on"


def max_age_days() -> int:
    lo, hi = INDEX_MAX_AGE_BOUNDS
    try:
        return max(lo, min(hi, int(effective_val("index_max_age_days"))))
    except (TypeError, ValueError):
        return lo


# --------------------------------------------------------------------------------------- shared state
_DB_LOCK = threading.RLock()
_conn: sqlite3.Connection | None = None
#: (monotonic deadline, reason): while set, lookups return nothing without touching the file
_unavailable: tuple[float, str] | None = None
_logged: set[str] = set()
_REFRESH_LOCK = threading.Lock()
_refresh_not_before = 0.0
_PROGRESS_LOCK = threading.RLock()
_progress: dict = {"active": False, "phase": "", "done": 0, "total": 0, "message": "", "outcome": ""}
_busy_probe: Callable[[], str] | None = None


def set_busy_probe(probe: Callable[[], str] | None) -> None:
    """Register ``probe() -> reason`` ("" when idle): the web layer knows about the manual queue and the
    daemon about scans; this module knows about neither."""
    global _busy_probe
    _busy_probe = probe


def busy_reason() -> str:
    probe = _busy_probe
    if probe is None:
        return ""
    try:
        return str(probe() or "")
    except Exception:  # noqa: BLE001 - a broken probe must not start a download
        return "the busy check failed"


def _log_once(key: str, message: str, *args) -> None:
    if key in _logged:
        return
    if len(_logged) > 200:
        _logged.clear()
    _logged.add(key)
    log.warning(message, *args)


def _set_progress(**values) -> None:
    with _PROGRESS_LOCK:
        _progress.update(values)


def progress() -> dict:
    with _PROGRESS_LOCK:
        return dict(_progress)


def _mark_unavailable(kind: str, reason: str) -> None:
    """Remember that the index cannot be used until a deadline; log the reason once."""
    global _unavailable
    _unavailable = (time.monotonic() + UNAVAILABLE_FOR_S.get(kind, 3600.0), reason)
    _log_once(f"unavailable:{reason}", "catalog index unavailable: %s", reason)


def _close() -> None:
    global _conn
    if _conn is not None:
        try:
            _conn.close()
        except sqlite3.Error:
            pass
        _conn = None


def reset() -> None:
    """Drop the connection and the "unavailable" memory (after a refresh, a rollback, or in a test)."""
    global _unavailable
    with _DB_LOCK:
        _close()
        _unavailable = None
        _logged.clear()


# ------------------------------------------------------------------------------------------ the schema
def schema_problem(con: sqlite3.Connection) -> str:
    """"" when the file is an index this module understands, else the reason it is not."""
    try:
        row = con.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    except sqlite3.DatabaseError as exc:
        return f"no readable meta table ({exc})"
    try:
        version = int(row[0]) if row else 0
    except (TypeError, ValueError):
        version = 0
    if version < MIN_SCHEMA_VERSION:
        found = row[0] if row else "missing"
        return f"schema_version {found} is older than the {MIN_SCHEMA_VERSION} this app reads"
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}
        for table, columns in REQUIRED_TABLES.items():
            if table not in tables:
                return f"table {table} is missing"
            have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            absent = [c for c in columns if c not in have]
            if absent:
                return f"table {table} has no column {absent[0]}"
    except sqlite3.DatabaseError as exc:
        return f"schema could not be read ({exc})"
    return ""


def _open_readonly(path: Path) -> sqlite3.Connection:
    uri = "file:" + str(path).replace("?", "%3f").replace("#", "%23") + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=5, check_same_thread=False)
    con.row_factory = None
    return con


def validate(path: Path) -> str:
    """"" when ``path`` opens read-only as a usable index; else why not. Never raises."""
    try:
        con = _open_readonly(path)
    except sqlite3.Error as exc:
        return f"cannot be opened ({exc})"
    try:
        return schema_problem(con)
    finally:
        con.close()


def _connection() -> sqlite3.Connection | None:
    """The one read-only connection, opened on first use. None = unavailable (already logged). Caller
    holds _DB_LOCK."""
    global _conn, _unavailable
    if _conn is not None:
        return _conn
    now = time.monotonic()
    if _unavailable is not None:
        if now < _unavailable[0]:
            return None
        _unavailable = None
    path = db_path()
    if not path.is_file():
        _mark_unavailable("missing", "no index file yet (not downloaded)")
        return None
    try:
        con = _open_readonly(path)
        problem = schema_problem(con)
    except sqlite3.Error as exc:
        _mark_unavailable("broken", f"the index file cannot be opened ({exc})")
        return None
    if problem:
        con.close()
        _mark_unavailable("broken", problem)
        return None
    _conn = con
    return con


# ---------------------------------------------------------------------------------------------- lookup
def _tokens(text: str | None) -> list[str]:
    folded = unicodedata.normalize("NFKD", str(text or "").casefold())
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return re.findall(r"[^\W_]+", folded)


def _title_tokens(title: str | None) -> list[str]:
    toks = [t for t in _tokens(title) if t not in _NOISE]
    # only filler ("The", "A"): a search on it would match half the index
    return toks if any(t not in _STOP for t in toks) else []


def _surname_token(author: str | None) -> str:
    text = str(author or "").strip()
    if not text:
        return ""
    first = re.split(r";|&|\band\b", text, maxsplit=1, flags=re.IGNORECASE)[0].strip()
    if "," in first:  # "Tolkien, J. R. R."
        first = first.split(",", 1)[0]
    toks = [t for t in _tokens(first) if t not in _NAME_SUFFIX]
    toks = [t for t in toks if len(t) >= 2]
    return toks[-1] if toks else ""


def _fts_and(column: str, tokens: list[str]) -> str:
    return " AND ".join(f'{column} : "{t}"' for t in tokens)


def norm_position(value) -> str:
    """"3", 3, "03", 3.0 -> "3"; "3.5" -> "3.5"; anything else -> "" (the index stores positions as text)."""
    text = str(value if value is not None else "").strip().lower()
    match = re.fullmatch(r"(\d{1,3})(?:\.(\d+))?", text)
    if not match:
        return ""
    number = float(text)
    return str(int(number)) if number == int(number) else f"{number:g}"


def _delta_pct(file_min: float | None, index_min: int | None) -> float | None:
    """(file - index) / index as a percent, both in MINUTES; None when either is unknown."""
    if not file_min or not index_min or index_min <= 0:
        return None
    return round((file_min - index_min) / index_min * 100, 1)


def _works_by_fts(con: sqlite3.Connection, match: str) -> list[str]:
    return [r[0] for r in con.execute(SQL_WORKS_FTS, (match, 60))]


def _recordings(con: sqlite3.Connection, works: list[str]) -> list[tuple]:
    rows: list[tuple] = []
    order = {w: i for i, w in enumerate(works)}
    for start in range(0, len(works), 40):
        chunk = works[start:start + 40]
        sql = SQL_RECORDINGS_OF_WORKS.format(marks=",".join("?" * len(chunk)))
        rows.extend(con.execute(sql, chunk).fetchall())
    # index's rank order for the works, then unabridged before abridged, then the slug
    rows.sort(key=lambda r: (order.get(r[0], 0), r[2], r[1]))
    return rows


def _series_works(con: sqlite3.Connection, name: str, position: str) -> list[str]:
    series_ids = [r[0] for r in con.execute(SQL_SERIES_EXACT, (name.strip(),))]
    if not series_ids:
        toks = [t for t in _tokens(name) if t not in _SERIES_NOISE]
        if toks and any(t not in _STOP for t in toks):
            series_ids = [r[0] for r in con.execute(SQL_SERIES_FTS, (_fts_and("title", toks),))]
    works: list[str] = []
    for sid in series_ids:
        for (work_id,) in con.execute(SQL_SERIES_WORKS, (sid, position)):
            if work_id not in works:
                works.append(work_id)
    return works


def _candidate(con: sqlite3.Connection, row: tuple, rung: str, runtime: float | None) -> dict:
    work_id, rec_id, abridged, language, runtime_min, release_date, copyright_year, publisher, title = row
    regions = sorted(con.execute(SQL_ASINS_OF, (work_id, rec_id)).fetchall(),
                     key=lambda r: (r[0] != "us", r[0]))
    year = None
    if release_date and re.match(r"\d{4}", str(release_date)):
        year = int(str(release_date)[:4])
    elif copyright_year:
        year = int(copyright_year)
    return {
        "work_id": work_id,
        "recording_id": rec_id,
        "asin": regions[0][1] if regions else "",
        "asin_region": regions[0][0] if regions else "",
        "title": title,
        "runtime_min": runtime_min,
        "abridged": bool(abridged),
        "language": language,
        "narrators": [r[0] for r in con.execute(SQL_NARRATORS_OF, (work_id, rec_id))],
        "publisher": publisher or "",
        "release_year": year,
        "chapter_count": con.execute(SQL_CHAPTER_COUNT, (work_id, rec_id)).fetchone()[0],
        "rung": rung,
        "runtime_delta_pct": _delta_pct(runtime, runtime_min),
    }


def _within_window(runtime: float, row: tuple) -> bool:
    delta = _delta_pct(runtime, row[4])
    return delta is not None and abs(delta) <= RUNTIME_WINDOW_PCT


def _rank(rows: list[tuple], runtime: float | None) -> list[tuple]:
    if not runtime:
        return rows
    def distance(row: tuple) -> float:
        delta = _delta_pct(runtime, row[4])
        return float("inf") if delta is None else abs(delta)  # 0.0 is the best, not "unknown"

    return sorted(rows, key=distance)  # stable: keeps the FTS order on ties


def _rung_rows(con: sqlite3.Connection, rung: str, *, runtime: float | None, ident: str,
               title_toks: list[str], surname: str, series: str, position: str) -> list[tuple]:
    """The recordings one rung finds, already narrowed to the runtime window (when the length is known)."""
    if rung == "asin":
        pairs = list(dict.fromkeys(con.execute(SQL_ASIN, (ident,)).fetchall()))
        # an ASIN is an identity, not a guess: no window, the delta is reported on the candidate
        return [r for p in pairs for r in con.execute(SQL_RECORDING_ONE, p).fetchall()]
    if rung == "isbn":
        pairs = list(dict.fromkeys(con.execute(SQL_ISBN_RECORDING, (ident,)).fetchall()))
        rows = [r for p in pairs for r in con.execute(SQL_RECORDING_ONE, p).fetchall()]
        if not rows:  # a print ISBN names the work: every recording of it, narrowed by the window
            works = list(dict.fromkeys(r[0] for r in con.execute(SQL_ISBN_WORK, (ident,))))
            rows = _recordings(con, works) if works else []
            if runtime:
                rows = [r for r in rows if _within_window(runtime, r)]
        return rows
    if rung == "title_author":
        works = _works_by_fts(con, _fts_and("title", title_toks) + " AND " + _fts_and("names", [surname]))
    elif rung == "title":
        works = _works_by_fts(con, _fts_and("title", title_toks))
    else:  # series_position
        works = _series_works(con, series, position)
        if not runtime and len(works) != 1:
            return []  # no length to tell several works apart by: say nothing rather than guess
    rows = _recordings(con, works) if works else []
    if runtime:
        rows = [r for r in rows if _within_window(runtime, r)]
    return rows


def lookup(title=None, author=None, series=None, position=None, asin=None, runtime_min=None,
           limit=MAX_CANDIDATES) -> list[dict]:
    """Candidate recordings, with evidence, from the local index. [] when the index is off, absent,
    unreadable, wrong-schema, or has nothing - never an exception, never a network call.

    ``runtime_min`` is the file's length in **minutes** (the index's own unit); a value in seconds finds
    nothing. Rungs, stopping at the first that yields candidates: embedded ``asin`` (an ASIN or ISBN),
    ``title`` + ``author``, ``title``, ``series`` + ``position``. With a length given, a title or series
    candidate must be within RUNTIME_WINDOW_PCT of it."""
    if not enabled():
        return []
    try:
        limit = max(1, min(int(limit), 20))
    except (TypeError, ValueError):
        limit = MAX_CANDIDATES
    try:
        runtime = float(runtime_min) if runtime_min else None
    except (TypeError, ValueError):
        runtime = None
    if runtime is not None and runtime <= 0:
        runtime = None

    ident = re.sub(r"[\s-]", "", str(asin or "")).upper()
    plan: list[str] = []
    if _ASIN_RE.match(ident):
        plan.append("asin")
    elif _ISBN_RE.match(ident):
        if len(ident) == 10:  # some Audible ASINs are ISBN-10-shaped (1467610453): the ASIN table first
            plan.append("asin")
        plan.append("isbn")
    title_toks = _title_tokens(title)
    surname = _surname_token(author)
    if title_toks:
        if surname:
            plan.append("title_author")
        plan.append("title")
    position_text = norm_position(position)
    series_text = str(series or "").strip()
    if series_text and position_text:
        plan.append("series_position")
    if not plan:
        return []

    with _DB_LOCK:
        con = _connection()
        if con is None:
            return []
        deadline = time.monotonic() + QUERY_BUDGET_S
        con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 20000)
        try:
            for rung in plan:
                rows = _rung_rows(con, rung, runtime=runtime, ident=ident, title_toks=title_toks,
                                  surname=surname, series=series_text, position=position_text)
                if not rows:
                    continue
                rows = _rank(rows, runtime)
                seen: set[tuple] = set()
                picked = []
                for row in rows:
                    key = (row[0], row[1])
                    if key not in seen:
                        seen.add(key)
                        picked.append(row)
                    if len(picked) == limit:
                        break
                return [_candidate(con, row, rung, runtime) for row in picked]
            return []
        except sqlite3.OperationalError as exc:
            if "interrupt" in str(exc).lower():
                _log_once("slow-query", "catalog index lookup abandoned after %.0f s", QUERY_BUDGET_S)
                return []
            _close()
            _mark_unavailable("broken", f"a query failed ({exc})")
            return []
        except sqlite3.DatabaseError as exc:
            _close()
            _mark_unavailable("broken", f"the index file is damaged ({exc})")
            return []
        finally:
            try:
                con.set_progress_handler(None, 0)
            except sqlite3.Error:
                pass


# ------------------------------------------------------------------------------------ fetch / refresh
class _HttpsOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """GitHub serves release assets from another host, so a redirect may change host - but never to
    anything but https (audiobind-F08: a plain-http hop lets anyone on the path swap the asset and its
    checksum together)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise urllib.error.HTTPError(
                req.full_url, code, "refused a redirect that leaves https", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_HttpsOnlyRedirects)


def _request(url: str, accept: str = "*/*"):
    # audiobind-F08: the checksum comes from the same place as the asset, so it means something only over
    # an authenticated transport. A plain-http INDEX_URL saved before this check is refused here.
    if urlsplit(url).scheme != "https":
        raise ValueError("the index address must be https://")
    req = urllib.request.Request(url, headers={"User-Agent": f"audiobind/{__version__}", "Accept": accept})
    return _opener.open(req, timeout=60)


def _read_small(url: str, accept: str, limit: int = 4_000_000) -> bytes:
    with _request(url, accept) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("an answer that should be small was not")
    return data


def _resolve_source() -> dict:
    """{"gz_url", "sha_url", "size", "tag"} for the newest asset. INDEX_URL ending in .gz is the asset
    itself (its checksum is that address + ".sha256"); any other INDEX_URL, or the default, is a releases
    API that lists assets by name."""
    override = str(effective_val("index_url") or "").strip()
    if override and urlsplit(override).path.lower().endswith(".gz"):
        return {"gz_url": override, "sha_url": override + ".sha256", "size": None, "tag": ""}
    payload = json.loads(_read_small(override or DEFAULT_RELEASES_API, "application/vnd.github+json"))
    releases = payload if isinstance(payload, list) else [payload]
    for release in releases:
        # audiobind-F08: a prerelease is the publisher's test build, not a release to install unattended
        if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
            continue
        assets = {a.get("name"): a for a in release.get("assets") or [] if isinstance(a, dict)}
        gz, sha = assets.get(ASSET_NAME), assets.get(ASSET_NAME + ".sha256")
        if gz and sha and gz.get("browser_download_url") and sha.get("browser_download_url"):
            return {"gz_url": gz["browser_download_url"], "sha_url": sha["browser_download_url"],
                    "size": gz.get("size"), "tag": str(release.get("tag_name") or "")}
    raise ValueError(f"no release lists {ASSET_NAME} with its .sha256")


def _read_current() -> dict:
    try:
        data = json.loads(_current_path().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_current(data: dict) -> None:
    tmp = _current_path().with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, sort_keys=True))
    os.replace(tmp, _current_path())


def _result(outcome: str, message: str, **extra) -> dict:
    return {"ok": outcome in ("downloaded", "current"), "outcome": outcome, "message": message, **extra}


def _discard(*paths: Path) -> None:
    for path in paths:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            log.warning("catalog index: could not remove %s (%s)", path.name, exc)


def _unpack(gz: Path, dest: Path) -> None:
    written = 0
    with gzip.open(gz, "rb") as src, open(dest, "wb") as out:
        while True:
            block = src.read(1 << 20)
            if not block:
                break
            written += len(block)
            if written > MAX_UNPACKED_BYTES:
                raise ValueError("the file unpacks to more than the 8 GB limit")
            out.write(block)
            _set_progress(done=written)


def _download(src: dict) -> tuple[int, str]:
    """Stream the asset to the .part file, hashing as it goes. Returns (bytes, sha256 hex)."""
    digest = hashlib.sha256()
    total = 0
    with _request(src["gz_url"]) as response:
        length = response.headers.get("Content-Length")
        if length and length.isdigit() and int(length) > MAX_ASSET_BYTES:
            raise ValueError(
                f"the asset is {int(length) / 1e6:.0f} MB, over the {MAX_ASSET_BYTES // 1024**3} GB cap")
        _set_progress(phase="downloading", done=0, total=int(length) if length and length.isdigit() else 0)
        with open(_part_path(), "wb") as out:
            while True:
                block = response.read(1 << 20)
                if not block:
                    break
                total += len(block)
                if total > MAX_ASSET_BYTES:
                    raise ValueError(f"the asset is over the {MAX_ASSET_BYTES // 1024**3} GB cap")
                digest.update(block)
                out.write(block)
                _set_progress(done=total)
    return total, digest.hexdigest()


def _fsync_dir() -> None:
    try:
        fd = os.open(index_dir(), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _write_journal(journal: dict) -> None:
    tmp = _journal_path().with_suffix(".json.tmp")
    with open(tmp, "w") as handle:
        handle.write(json.dumps(journal, sort_keys=True))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, _journal_path())
    _fsync_dir()


def _install(moves: list[tuple[Path, Path]], record: dict) -> None:
    """Move files into place and write the record that describes them, as one recoverable transaction.

    The live file, the two compressed copies and current.json are four things a crash can leave describing
    different releases (and a rollback then refuses a copy whose checksum no longer matches its record). So
    the whole plan - every move, in order, and the record - is written to install.json *first*; each move
    is noted there as it is made; the journal is removed only after the record is written. An interrupted
    installation is finished by ``_recover()`` before anything else touches the directory."""
    journal = {"moves": [[src.name, dst.name] for src, dst in moves], "record": record, "done": 0}
    _write_journal(journal)
    _apply(journal)


def _apply(journal: dict) -> None:
    with _DB_LOCK:
        _close()
        try:
            moves = journal["moves"]
            for step in range(int(journal.get("done") or 0), len(moves)):
                src, dst = (index_dir() / name for name in moves[step])
                # absent: this move was made and the interruption came before it was noted
                if src.exists():
                    os.replace(src, dst)
                journal = {**journal, "done": step + 1}
                _write_journal(journal)
            _write_current(journal["record"])
            _fsync_dir()
            _discard(_journal_path())
        finally:
            reset()


def _read_journal() -> dict | None:
    """The pending installation, or None. Raises ValueError for a journal that cannot be acted on."""
    try:
        journal = json.loads(_journal_path().read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise ValueError(f"the installation journal is unreadable ({exc})") from exc
    moves = journal.get("moves") if isinstance(journal, dict) else None
    if not (isinstance(moves, list) and isinstance(journal.get("record"), dict)
            and isinstance(journal.get("done", 0), int)
            and all(isinstance(m, list) and len(m) == 2 and all(n in _INSTALL_NAMES for n in m)
                    for m in moves)):
        raise ValueError("the installation journal is not a plan this version can finish")
    return journal


def _recover() -> None:
    """Finish an installation that was interrupted, so the live file, the compressed copies and the record
    describe the same releases again. A journal that cannot be read is dropped together with what the
    record claims (the next refresh downloads afresh and a rollback has nothing to trust); it is never
    guessed at."""
    _discard(_journal_path().with_suffix(".json.tmp"))  # a plan that was never written never started
    try:
        journal = _read_journal()
    except ValueError as exc:
        log.warning("catalog index: %s; the index record was cleared and will be fetched again", exc)
        with _DB_LOCK:
            _write_current({})
            _discard(_journal_path())
            reset()
        return
    if journal is not None:
        log.warning("catalog index: finishing an installation that was interrupted")
        _apply(journal)


def _discard_leftovers(*paths: Path) -> None:
    """Drop the .part / .tmp of a failed attempt, unless a pending installation still needs them."""
    if not _journal_path().exists():
        _discard(*paths)


def _commit(meta: dict, *, rotate: bool = True) -> None:
    """Swap the verified, unpacked index in. The live file is replaced atomically; the compressed copy it
    came from becomes the one rollback copy and the one before that is deleted. ``rotate=False`` (the same
    release fetched again over a damaged live file) replaces the compressed copy and leaves the rollback
    copy alone."""
    moves = [(_tmp_path(), db_path())]
    if rotate and _gz_path().exists():
        moves.append((_gz_path(), _prev_path()))
    moves.append((_part_path(), _gz_path()))
    _install(moves, meta)


def refresh(*, force: bool = False) -> dict:
    """Fetch the newest index if there is one. ``force`` skips the once-per-INDEX_MAX_AGE_DAYS gate (the
    "Update index now" button); neither it nor anything else skips the "setting is off" or "a run is in
    flight" checks. Returns {"ok", "outcome": downloaded|current|failed|skipped|running, "message", ...}."""
    global _refresh_not_before
    if not enabled():
        return _finish(_result("skipped", "Enhanced matching is off, so nothing was downloaded"))
    if not _REFRESH_LOCK.acquire(blocking=False):
        return _result("running", "an update is already running")
    _set_progress(active=True, phase="checking", done=0, total=0, message="", outcome="")
    try:
        _recover()
        why = busy_reason()
        if why:
            return _finish(_result("skipped", f"not now: {why}"))
        current = _read_current()
        now = time.time()
        if not force:
            if now < _refresh_not_before:
                return _finish(_result("skipped", "a recent attempt failed; trying again later"))
            if current.get("checked_at") and now - float(current["checked_at"]) < max_age_days() * 86400:
                return _finish(_result("skipped", "checked recently"))
        return _finish(_refresh_locked(current, now))
    except Exception as exc:  # noqa: BLE001 - never an error the owner sees; one line, one result
        _refresh_not_before = time.time() + REFRESH_RETRY_S
        _discard_leftovers(_part_path(), _tmp_path())
        log.warning("catalog index refresh failed: %s", exc)
        return _finish(_result("failed", f"failed: {exc}"))
    finally:
        _REFRESH_LOCK.release()


def _finish(result: dict) -> dict:
    _set_progress(active=False, phase="done", message=result["message"], outcome=result["outcome"])
    return result


def _refresh_locked(current: dict, now: float) -> dict:
    global _refresh_not_before
    index_dir().mkdir(parents=True, exist_ok=True)
    _discard(_part_path(), _tmp_path())  # leftovers of an interrupted run
    src = _resolve_source()
    found = _HEX64_RE.search(_read_small(src["sha_url"], "text/plain", limit=4096).decode("ascii", "replace"))
    if not found:
        raise ValueError("the checksum file has no sha256 in it")
    expected = found.group(0).lower()
    # a matching record only vouches for the bytes it was written for: a truncated or damaged live file of the
    # same release is fetched again (2026-12-30-matching-10), not reported current while lookups find nothing
    live_problem = validate(db_path()) if db_path().is_file() else "absent"
    same_release = current.get("sha256") == expected
    if same_release and not live_problem:
        _write_current({**current, "checked_at": now})
        return _result("current", f"already current ({current.get('tag') or 'latest'})")
    if same_release and live_problem != "absent":
        log.warning("catalog index: the installed copy is not usable (%s); fetching it again", live_problem)
    if current.get("skip_sha") == expected:
        _write_current({**current, "checked_at": now})
        return _result("current", "already current (that release was rolled back; waiting for a newer one)")
    size = src.get("size")
    if isinstance(size, int) and size > MAX_ASSET_BYTES:
        msg = (f"the asset is {size / 1e6:.0f} MB, over the {MAX_ASSET_BYTES // 1024**3} GB cap; "
               "not downloaded")
        _refresh_not_before = time.time() + REFRESH_RETRY_S
        log.warning("catalog index: %s", msg)
        return _result("failed", f"failed: {msg}")
    if isinstance(size, int) and shutil.disk_usage(index_dir()).free < size * 5:
        raise ValueError(f"not enough free space in {index_dir()} (need about {size * 5 / 1e9:.1f} GB)")

    total, actual = _download(src)
    # the checksum is judged before anything else is done with the bytes
    if actual != expected:
        _discard(_part_path())
        _refresh_not_before = time.time() + REFRESH_RETRY_S
        log.warning("catalog index: checksum mismatch; kept the existing index")
        return _result("failed", "failed: the download's checksum did not match; the existing index was kept")
    why = busy_reason()
    if why:  # unpacking 2 GB is the CPU-heavy part: not while a conversion has started
        _discard(_part_path())
        return _result("skipped", f"downloaded, then not unpacked: {why}")
    _set_progress(phase="unpacking", done=0, total=0)
    _unpack(_part_path(), _tmp_path())
    problem = validate(_tmp_path())
    if problem:
        _discard(_part_path(), _tmp_path())
        _refresh_not_before = time.time() + REFRESH_RETRY_S
        log.warning("catalog index: downloaded file refused: %s", problem)
        return _result("failed", "failed: the downloaded file is not a usable index "
                                 f"({problem}); the existing index was kept")
    # reinstalling the release already recorded keeps the one real previous copy (and its record) for rollback
    reinstall = actual == current.get("sha256")
    prev = current.get("prev") if reinstall else (
        {k: current.get(k) for k in ("tag", "sha256", "size")} if current.get("sha256") else None)
    meta = {"tag": src["tag"], "sha256": actual, "size": total, "fetched_at": now, "checked_at": now,
            "prev": prev}
    if reinstall and current.get("skip_sha"):
        meta["skip_sha"] = current["skip_sha"]
    _set_progress(phase="installing")
    _commit(meta, rotate=not reinstall)
    return _result("downloaded", f"downloaded {total / 1e6:.1f} MB ({src['tag'] or 'latest'})",
                   mb=round(total / 1e6, 1))


def rollback() -> dict:
    """Go back to the previous compressed copy: verified against the checksum recorded for it, unpacked,
    schema-checked, then swapped in. The release rolled back from is remembered so it is not fetched again."""
    if not _REFRESH_LOCK.acquire(blocking=False):
        return _result("running", "an update is already running")
    try:
        _recover()
        why = busy_reason()
        if why:
            return _result("skipped", f"not now: {why}")
        current = _read_current()
        prev = current.get("prev") or {}
        if not _prev_path().is_file() or not prev.get("sha256"):
            return _result("failed", "failed: there is no previous copy to go back to")
        digest = hashlib.sha256()
        with open(_prev_path(), "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        if digest.hexdigest() != prev["sha256"]:
            return _result("failed", "failed: the previous copy does not match its checksum")
        _discard(_tmp_path())
        _unpack(_prev_path(), _tmp_path())
        problem = validate(_tmp_path())
        if problem:
            _discard(_tmp_path())
            return _result("failed", f"failed: the previous copy is not a usable index ({problem})")
        # the copy rolled back from is replaced, not kept twice
        _install([(_tmp_path(), db_path()), (_prev_path(), _gz_path())],
                 {"tag": prev.get("tag") or "", "sha256": prev["sha256"], "size": prev.get("size"),
                  "fetched_at": time.time(), "checked_at": time.time(), "prev": None,
                  "skip_sha": current.get("sha256")})
        return _result("downloaded", "went back to the previous index")
    except Exception as exc:  # noqa: BLE001
        _discard_leftovers(_tmp_path())
        log.warning("catalog index rollback failed: %s", exc)
        return _result("failed", f"failed: {exc}")
    finally:
        _REFRESH_LOCK.release()


_bg_thread: threading.Thread | None = None


def start_refresh(*, force: bool = False) -> bool:
    """Run ``refresh`` on a background thread (one at a time). False when it was not started: the setting
    is off, or an update is already running. Progress is read with ``progress()``."""
    global _bg_thread
    if not enabled():
        return False
    with _PROGRESS_LOCK:
        if _bg_thread is not None and _bg_thread.is_alive():
            return False
        _set_progress(active=True, phase="checking", done=0, total=0, message="", outcome="")
        _bg_thread = threading.Thread(target=refresh, kwargs={"force": force}, daemon=True,
                                      name="audiobind-index-refresh")
        _bg_thread.start()
    return True


def maybe_refresh() -> bool:
    """The daemon's hook, called between scans: a cheap no-op unless the setting is on and the last check is
    older than INDEX_MAX_AGE_DAYS. Never raises."""
    try:
        return start_refresh(force=False)
    except Exception:  # noqa: BLE001
        log.exception("catalog index: could not start a refresh")
        return False


def status() -> dict:
    """What the Settings page shows. Reads two small things (the record file, a stat); no database open."""
    current = _read_current() if index_dir().is_dir() else {}
    on = enabled()
    present = db_path().is_file()
    if not on:
        state = "off"
    elif present:
        state = "ready"
    else:
        state = "missing"
    with _DB_LOCK:
        held = _unavailable is not None and time.monotonic() < _unavailable[0]
        unavailable = _unavailable[1] if held else ""
    return {"enabled": on, "state": state, "present": present, "unavailable": unavailable,
            "tag": current.get("tag") or "", "fetched_at": current.get("fetched_at"),
            "checked_at": current.get("checked_at"),
            "size_mb": round((current.get("size") or 0) / 1e6, 1), "progress": progress()}

"""SQLite manifest: what has been seen, matched and converted. Survives restarts."""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path, PurePosixPath

from .config import CONFIG
from .util import loads_dict

SCHEMA_GENERATION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS units (
    path        TEXT PRIMARY KEY,
    status      TEXT NOT NULL,
    confidence  TEXT,
    asin        TEXT,
    title       TEXT,
    author      TEXT,
    hours       REAL,
    files       INTEGER,
    output      TEXT,
    note        TEXT,
    updated_at  REAL,
    src_mb      REAL DEFAULT 0,
    out_mb      REAL DEFAULT 0,
    chapters    INTEGER DEFAULT 0,
    detail      TEXT DEFAULT '',
    asin_override TEXT DEFAULT '',
    overrides   TEXT DEFAULT '',
    alternates  TEXT DEFAULT '',
    source      TEXT DEFAULT 'library',
    pin_failures INTEGER DEFAULT 0,
    output_root TEXT NOT NULL DEFAULT '',
    pin_source  TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS publications (
    attempt INTEGER PRIMARY KEY AUTOINCREMENT,
    unit    TEXT NOT NULL UNIQUE,
    plan    TEXT NOT NULL,
    outcome TEXT
);
CREATE TABLE IF NOT EXISTS quarantined_publications (
    attempt INTEGER PRIMARY KEY,
    unit TEXT NOT NULL UNIQUE,
    plan TEXT NOT NULL,
    outcome TEXT,
    reason TEXT NOT NULL,
    previous_note TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  REAL,
    finished_at REAL,
    seen        INTEGER,
    converted   INTEGER,
    held        INTEGER,
    failed      INTEGER,
    planned     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS series_cache (
    key         TEXT PRIMARY KEY,
    fetched_at  REAL,
    ok          INTEGER,
    payload     TEXT
);
CREATE TABLE IF NOT EXISTS series_prefs (
    key         TEXT PRIMARY KEY,
    preference  TEXT,
    updated_at  REAL
);
CREATE TABLE IF NOT EXISTS series_asins (
    asin        TEXT PRIMARY KEY,
    series_key  TEXT,
    image       TEXT
);
CREATE TABLE IF NOT EXISTS owned_marks (
    asin        TEXT PRIMARY KEY,
    marked_at   REAL
);
CREATE TABLE IF NOT EXISTS field_locks (
    path        TEXT NOT NULL,
    field       TEXT NOT NULL,
    locked_at   REAL,
    PRIMARY KEY (path, field)
);
CREATE TABLE IF NOT EXISTS credentials (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    username      TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    salt          TEXT NOT NULL,
    algo          TEXT NOT NULL,
    iterations    INTEGER NOT NULL,
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL,
    version       INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS api_keys (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    key_id       TEXT NOT NULL UNIQUE,
    label        TEXT NOT NULL,
    scope        TEXT NOT NULL CHECK (scope IN ('read', 'write')),
    secret_hash  TEXT NOT NULL,
    salt         TEXT NOT NULL,
    algo         TEXT NOT NULL,
    iterations   INTEGER NOT NULL,
    created_at   REAL NOT NULL,
    last_used_at REAL
);
CREATE TABLE IF NOT EXISTS sessions (
    sid_hash   TEXT PRIMARY KEY,
    expires_at REAL NOT NULL,
    version    INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS blocked_releases (
    asin TEXT NOT NULL, release_key TEXT NOT NULL, tracker_tid TEXT NOT NULL DEFAULT '',
    torrent_hash TEXT NOT NULL DEFAULT '', release_name TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'manual', created_at REAL NOT NULL,
    PRIMARY KEY (asin, release_key)
);
CREATE TABLE IF NOT EXISTS wishlist_candidates (
    asin TEXT NOT NULL, tid TEXT NOT NULL, payload TEXT NOT NULL, seen_at REAL NOT NULL,
    PRIMARY KEY (asin, tid)
);
CREATE TABLE IF NOT EXISTS wishlist (
    asin        TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    authors     TEXT NOT NULL DEFAULT '[]',
    added_at    REAL NOT NULL,
    status      TEXT NOT NULL DEFAULT 'wanted',
    origin      TEXT NOT NULL DEFAULT '',
    series      TEXT NOT NULL DEFAULT '',
    sequence    TEXT NOT NULL DEFAULT '',
    hours       REAL NOT NULL DEFAULT 0,
    hours_source TEXT NOT NULL DEFAULT 'unknown'
);
CREATE TABLE IF NOT EXISTS tracker_handoffs (
    asin TEXT PRIMARY KEY,
    added_at REAL NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS catalog_seen (
    asin        TEXT PRIMARY KEY,
    image       TEXT NOT NULL DEFAULT '',
    payload     TEXT NOT NULL DEFAULT '{}',
    seen_at     REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS discover_cache (
    key         TEXT PRIMARY KEY,
    fetched_at  REAL NOT NULL,
    payload     TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS dismissed (
    state_key    TEXT PRIMARY KEY,
    dismissed_at REAL
);
CREATE TABLE IF NOT EXISTS splits (
    folder     TEXT NOT NULL,
    source     TEXT NOT NULL DEFAULT 'library',
    groups     TEXT NOT NULL DEFAULT '[]',
    origin     TEXT NOT NULL DEFAULT 'auto',
    created_at REAL,
    PRIMARY KEY (folder, source)
);
"""

#: a book a Discover page showed is remembered this long (its cover stays fetchable and a
#: "Add to wishlist" click can use the catalog's metadata); wishlist rows are never forgotten
CATALOG_SEEN_TTL_SECONDS = 90 * 24 * 3600

#: a wishlist row's life. Phase 2 only ever writes "wanted"; the Phase 3 watcher moves a row
#: on from there, and only along WISHLIST_TRANSITIONS:
#:
#:   wanted ──found on the tracker, torrent handed to qBittorrent──▶ downloading ──▶ downloaded ──▶ in_library
#:     │ └──three searches in a row found nothing──▶ not_found ──Retry──▶ wanted
#:     └────download / qBittorrent failed──────────▶ error ──────Retry──▶ wanted
#:
#: "in_library" is reached from any state, but only by a library match (a converted book with
#: the same ASIN, or the same title and author) - never by the watcher itself.
WISHLIST_WANTED = "wanted"
WISHLIST_DOWNLOADING = "downloading"
WISHLIST_IN_LIBRARY = "in_library"
WISHLIST_NOT_FOUND = "not_found"
WISHLIST_ERROR = "error"
#: the torrent finished in qBittorrent; the row waits for the converted book (never searched again)
WISHLIST_DOWNLOADED = "downloaded"
WISHLIST_STATUSES = (
    WISHLIST_WANTED, WISHLIST_DOWNLOADING, WISHLIST_DOWNLOADED, WISHLIST_IN_LIBRARY, WISHLIST_NOT_FOUND,
    WISHLIST_ERROR,
)
WISHLIST_TRANSITIONS: dict[str, frozenset[str]] = {
    WISHLIST_WANTED: frozenset({WISHLIST_DOWNLOADING, WISHLIST_NOT_FOUND, WISHLIST_ERROR, WISHLIST_IN_LIBRARY}),
    WISHLIST_DOWNLOADING: frozenset({WISHLIST_DOWNLOADED, WISHLIST_IN_LIBRARY, WISHLIST_ERROR}),
    WISHLIST_DOWNLOADED: frozenset({WISHLIST_IN_LIBRARY}),
    WISHLIST_NOT_FOUND: frozenset({WISHLIST_WANTED, WISHLIST_IN_LIBRARY}),
    WISHLIST_ERROR: frozenset({WISHLIST_WANTED, WISHLIST_IN_LIBRARY}),
    WISHLIST_IN_LIBRARY: frozenset(),
}
#: the states a Retry click resets to "wanted"
WISHLIST_RETRYABLE = frozenset({WISHLIST_NOT_FOUND, WISHLIST_ERROR})
#: the states where a watcher search would actually run (or could): saving a new search title
#: resets only these to "wanted"
WISHLIST_SEARCHABLE = frozenset({WISHLIST_WANTED}) | WISHLIST_RETRYABLE
#: the states past searching: only an explicit Re-queue (wishlist_requeue) moves them back to "wanted"
WISHLIST_REQUEUEABLE = frozenset({WISHLIST_DOWNLOADING, WISHLIST_DOWNLOADED, WISHLIST_IN_LIBRARY})
#: the states whose row has a torrent in the client that may already have written files
WISHLIST_CLAIMING = frozenset({WISHLIST_DOWNLOADING, WISHLIST_DOWNLOADED})
#: 2026-12-27-core-1: meta key of a torrent that left its wishlist row (removed, re-queued, moved on or
#: replaced) before the client confirmed it complete. Ingest keeps watching it so its partial files are
#: never published; provenance clears the key when the client reports the torrent complete.
TRACKED_TORRENT_PREFIX = "ingest_torrent:"

#: 2026-12-26-web-12: the most words a library search may have. Each word is one more AND in the WHERE
#: State._library_scope builds, and SQLite refuses an expression deeper than 1000 (SQLITE_MAX_EXPR_DEPTH),
#: so a pasted wall of text was an OperationalError instead of a page. web.render checks this first.
MAX_SEARCH_TERMS = 32


#: where a wishlist row's ``hours`` came from (RUNTIME-UNKNOWN). Only the first two are evidence: a
#: runtime of "unknown" origin is a number nobody can vouch for, so no gate reads it as one.
HOURS_CATALOG = "catalog"
HOURS_USER = "user"
HOURS_UNKNOWN = "unknown"
HOURS_SOURCES = (HOURS_CATALOG, HOURS_USER, HOURS_UNKNOWN)


def wishlist_transition_ok(current: str, new: str) -> bool:
    """True when a wishlist row may move from ``current`` to ``new``."""
    return new in WISHLIST_TRANSITIONS.get(current, frozenset())

#: Metadata fields the editor can lock, including the selected edition's ASIN.
#: A locked field is never overwritten by a rescan, re-check or re-rip; unlocking hands it
#: back to Audible's catalog.
LOCKABLE_FIELDS = ("title", "authors", "narrator", "series", "series_index", "asin")

#: where a unit's source files live. A library row's ``path`` is relative to LIBRARY_ROOT
#: (unchanged since 0.1); an ingest row's is ``ingest:`` + its path relative to INGEST_DIR.
#: The prefix keeps the two namespaces apart in the one primary key: the same folder name
#: in the library and in the torrent folder are two different rows, never one.
SOURCE_LIBRARY = "library"
SOURCE_INGEST = "ingest"
INGEST_KEY_PREFIX = "ingest:"
#: units.pin_source for a pin the app set itself from a wishlist download (see provenance.py)
PIN_SOURCE_DOWNLOAD = "download"


def key_source(path: str) -> str:
    """The source a state key belongs to - read from the key itself, so it can never drift."""
    return SOURCE_INGEST if str(path).startswith(INGEST_KEY_PREFIX) else SOURCE_LIBRARY


@dataclass
class UnitState:
    path: str
    status: str
    confidence: str = ""
    asin: str = ""
    title: str = ""
    author: str = ""
    hours: float = 0.0
    files: int = 0
    output: str = ""
    note: str = ""
    updated_at: float = 0.0
    src_mb: float = 0.0
    out_mb: float = 0.0
    chapters: int = 0
    detail: str = ""
    # no ``overrides`` field on purpose: operator metadata corrections are owned by
    # set_overrides()/get_overrides(). save() never writes that column, so a field here
    # would only be a stale copy that a re-save could be mistaken for
    alternates: str = ""
    #: "library" or "ingest". Informational on the way in: save() always stores the source
    #: the key says (key_source), so a row can never claim a source its path does not have
    source: str = SOURCE_LIBRARY
    #: SELF-CORRECT-1: the output folder (CONFIG.output_root) ``output`` was published under. ""
    #: on a row that predates the column. save() owns it: a new output records today's folder, a
    #: re-save of the same output keeps the folder it was written to; a non-empty value given
    #: here (a fresh publish) wins
    output_root: str = ""
    source_missed: int = 0
    gone_from: str = ""


_UNIT_FIELDS = frozenset(UnitState.__annotations__)


def _split_from_row(row) -> dict:
    try:
        groups = json.loads(row["groups"] or "[]")
    except ValueError:
        groups = []
    return {"folder": row["folder"], "source": row["source"],
            "groups": groups if isinstance(groups, list) else [],
            "origin": row["origin"], "created_at": row["created_at"]}


def _unit_from_row(row: sqlite3.Row) -> UnitState:
    """A units row as a UnitState; columns a UnitState has no field for (old or hand-made
    tables) are ignored. The one place a row becomes a UnitState."""
    return UnitState(**{k: row[k] for k in row.keys() if k in _UNIT_FIELDS})


def output_folder_key(output: str) -> PurePosixPath:
    """The folder of a stored output path, normalised as text: no disk access (F13)."""
    return PurePosixPath(os.path.normpath(str(output))).parent


def _sql_lower(value):
    """Python's str.lower() for SQL: the library search and the title order must match it for
    every script (SQLite's own lower() leaves "\u00c9" alone)."""
    return value.lower() if isinstance(value, str) else value


def _sql_output_under(output, folder) -> int:
    """1 when ``output``'s folder is ``folder`` or inside it (the books that count against one folder)."""
    if not output:
        return 0
    key = output_folder_key(output)
    wanted = PurePosixPath(folder)
    return int(key == wanted or wanted in key.parents)


#: the sort columns the library page orders by (anything else is "scan", newest first)
LIBRARY_SORTS = ("title", "why", "tier", "status", "runtime", "scan")


@dataclass(frozen=True)
class Credentials:
    """The one account (single-user app: the table holds at most one row, id = 1).

    ``password_hash``/``salt`` are hex PBKDF2 output (see auth.hash_password) and are left
    out of repr() so a log line or traceback can never print them. ``version`` goes up on
    every change; sessions created under an older version stop working.
    """

    username: str
    password_hash: str = field(repr=False)
    salt: str = field(repr=False)
    algo: str = ""
    iterations: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0
    version: int = 0


@dataclass(frozen=True)
class ApiKey:
    """One API credential (P6). ``secret_hash``/``salt`` are hex PBKDF2 output of the secret half
    of the token (auth.hash_password); the token itself is never stored. repr() hides them."""

    id: int
    key_id: str
    label: str
    scope: str
    secret_hash: str = field(repr=False)
    salt: str = field(repr=False)
    algo: str = ""
    iterations: int = 0
    created_at: float = 0.0
    last_used_at: float | None = None


WRITER_BUSY = "another run is working on this book"


class WriterBusy(Exception):
    def __init__(self, message: str = WRITER_BUSY):
        super().__init__(message)


def _owner_only(db: Path) -> None:
    """F02: the DB and its WAL/shared-memory files readable by their owner only (an older install
    made them 0644). Best effort: a file owned by someone else is left as it is, and logged."""
    for path in (db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
        try:
            if path.stat().st_mode & 0o077:
                os.chmod(path, 0o600)
        except FileNotFoundError:
            continue
        except OSError as exc:
            logging.getLogger("audiobind").warning("state: could not make %s owner-only: %s", path, exc)


@contextmanager
def file_claim(path: Path, *, shared: bool = False, blocking: bool = False):
    """Lock a stable inode. The kernel releases the claim when the last descriptor closes."""
    with path.open("a") as handle:
        operation = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        try:
            fcntl.flock(handle, operation if blocking else operation | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise WriterBusy() from exc
        yield


class State:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        # Hold a shared claim on the STATE DIRECTORY for this connection, including CLI health
        # probes. The directory is the locked inode (not a separate lock file): unlinking a
        # lock file while its descriptor is open leaves a .fuse_hidden entry on FUSE mounts,
        # which breaks temp-dir cleanup in tests and leaves litter behind.
        self._restore_claim = os.open(directory, os.O_RDONLY)
        fcntl.flock(self._restore_claim, fcntl.LOCK_SH)
        self.path = directory / "audiobind.db"
        # autocommit + a lock: several threads share this connection, and SQLite cannot nest
        # transactions on one of them ("cannot start a transaction within a transaction")
        self._lock = threading.RLock()
        self._writer = threading.local()
        # F02: the DB holds the tracker session, client passwords and API tokens in plain JSON.
        # Create it owner-only before SQLite does (it would honour the umask: 0644 by default)
        if not self.path.exists():
            os.close(os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600))
        self.connection = sqlite3.connect(
            self.path, check_same_thread=False, timeout=30, isolation_level=None
        )
        self.connection.row_factory = sqlite3.Row
        # P7: the library page is bounded in SQL, and its search and title order must match Python's
        # str.lower() exactly (SQLite's lower() is ASCII only), so the page query calls these
        self.connection.create_function("ab_lower", 1, _sql_lower, deterministic=True)
        self.connection.create_function("ab_under", 2, _sql_output_under, deterministic=True)
        # WAL: a reader and a writer no longer block each other inside SQLite, so each hold of
        # the RLock is shorter. The mode is stored in the file, so an existing rollback-journal
        # database converts once, here, and stays WAL. The RLock stays: it is what keeps the
        # threads sharing this one connection from interleaving transactions
        self.connection.execute("PRAGMA journal_mode=WAL")
        _owner_only(self.path)
        self.connection.execute("PRAGMA synchronous=NORMAL")
        self.connection.execute("PRAGMA busy_timeout=30000")
        self.connection.executescript(SCHEMA)
        with self._lock, self._txn():
            self._migrate()
            self._migrate_locks()
        if self.get_meta("schema_generation") != SCHEMA_GENERATION:
            self.set_meta("schema_generation", SCHEMA_GENERATION)
        # after _migrate: asin_override may only just have been added. The cover cache and the
        # wishlist ask "is this ASIN in the library?" per ASIN; without these that is a full scan
        columns = {row[1] for row in self.connection.execute("PRAGMA table_info(units)")}
        for column in ("asin", "asin_override"):
            if column in columns:  # a very old or hand-made table may lack one: no index, no crash
                self.connection.execute(f"CREATE INDEX IF NOT EXISTS idx_units_{column} ON units({column})")
        # the 2-5 s status poll (/api/state) runs counts(), rev() and library_totals() on every
        # open tab; each was a full scan of the table, detail blobs included. These are covering
        # indexes for exactly those three queries (and status-filtered lists, newest-first lists)
        for name, columns_ddl, needs in (
            ("idx_units_updated_at", "updated_at", {"updated_at"}),
            ("idx_units_status_totals", "status, hours, out_mb", {"status", "hours", "out_mb"}),
        ):
            if needs <= columns:
                self.connection.execute(f"CREATE INDEX IF NOT EXISTS {name} ON units({columns_ddl})")
        self.connection.commit()

    @classmethod
    @contextmanager
    def read_only(cls, directory: Path):
        """Read an existing manifest without initialization or new WAL helper files."""
        state = cls.__new__(cls)
        state.path = directory / "audiobind.db"
        wal = state.path.with_suffix(".db-wal")
        shm = state.path.with_suffix(".db-shm")
        before = state.path.stat()
        offline = not wal.exists()
        if not offline and not shm.exists():
            raise sqlite3.OperationalError("the manifest has a WAL without its shared-memory file")
        options = "?mode=ro&immutable=1" if offline else "?mode=ro"
        state._lock = threading.RLock()
        state.connection = sqlite3.connect(
            state.path.absolute().as_uri() + options, uri=True, isolation_level=None,
        )
        state.connection.row_factory = sqlite3.Row
        try:
            yield state
            if offline:
                # Immutable access avoids sidecar creation after a clean shutdown. Discard
                # the report if a writer opened or replaced the manifest while it was read.
                after = state.path.stat()
                if wal.exists() or (
                    before.st_ino, before.st_dev, before.st_size, before.st_ctime_ns, before.st_mtime_ns
                ) != (after.st_ino, after.st_dev, after.st_size, after.st_ctime_ns, after.st_mtime_ns):
                    raise sqlite3.OperationalError("the manifest changed while it was being read")
        finally:
            state.close()

    def _migrate(self) -> None:
        """Add columns introduced after a database already exists."""
        existing = {row[1] for row in self.connection.execute("PRAGMA table_info(units)")}
        for name, ddl in (
            ("src_mb", "REAL DEFAULT 0"),
            ("out_mb", "REAL DEFAULT 0"),
            ("chapters", "INTEGER DEFAULT 0"),
            ("detail", "TEXT DEFAULT ''"),
            ("asin_override", "TEXT DEFAULT ''"),
            ("overrides", "TEXT DEFAULT ''"),
            ("alternates", "TEXT DEFAULT ''"),
            # every row that predates ingest came from the library, which is what the default says
            ("source", "TEXT DEFAULT 'library'"),
            # 0.21.0-dev11: checks in a row the hand-set ASIN had no catalog data (save() never writes it)
            ("pin_failures", "INTEGER DEFAULT 0"),
            # SELF-CORRECT-1: which output folder a publish went to; rows from before it say ''
            ("output_root", "TEXT NOT NULL DEFAULT ''"),
            # PROVENANCE: who set asin_override - '' the owner, "download" the app itself (it fetched
            # this ASIN for the wishlist). A marker only: the pin is still asin_override
            ("pin_source", "TEXT DEFAULT ''"),
            ("source_missed", "INTEGER NOT NULL DEFAULT 0"),
            ("gone_from", "TEXT NOT NULL DEFAULT ''"),
            ("gone_notice", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if name not in existing:
                self.connection.execute(f"ALTER TABLE units ADD COLUMN {name} {ddl}")
        # Older download pins could leave a bare review row if the process died before the audit
        # outcome was recorded. These rows have no audit evidence and can safely be tried again.
        if {"status", "pin_source", "asin_override", "confidence", "asin",
            "note", "output", "detail"} <= existing:
            self.connection.execute(
                "UPDATE units SET status='interrupted' WHERE status='review' AND pin_source=? "
                "AND asin_override != '' AND confidence IS NULL AND asin IS NULL AND note IS NULL "
                "AND output IS NULL AND detail=''",
                (PIN_SOURCE_DOWNLOAD,),
            )
        # 2026-12-25-ux-2: a dry-run pass plans books without writing them; "converted" counts only
        # books actually published. Runs from before this column recorded no planned count.
        if "planned" not in {row[1] for row in self.connection.execute("PRAGMA table_info(runs)")}:
            self.connection.execute("ALTER TABLE runs ADD COLUMN planned INTEGER NOT NULL DEFAULT 0")
        # 0.18: the watcher's bookkeeping on each wishlist row
        existing = {row[1] for row in self.connection.execute("PRAGMA table_info(wishlist)")}
        for name, ddl in (
            ("note", "TEXT NOT NULL DEFAULT ''"),
            ("checked_at", "REAL NOT NULL DEFAULT 0"),
            ("updated_at", "REAL NOT NULL DEFAULT 0"),
            ("misses", "INTEGER NOT NULL DEFAULT 0"),
            ("tracker_tid", "TEXT NOT NULL DEFAULT ''"),
            ("torrent_hash", "TEXT NOT NULL DEFAULT ''"),
            # 0.18.0-dev12: an optional title the watcher searches instead of the catalog title
            ("search_title", "TEXT"),
            # 0.21.0-dev1: the freeleech credit ledger (additive; a credit is never refunded)
            ("wedge_spent", "INTEGER NOT NULL DEFAULT 0"),
            ("wedge_at", "REAL"),
            # 0.26.7-dev29 RUNTIME-UNKNOWN: where ``hours`` came from. Every row that existed before
            # this column is "unknown": a stored number is not evidence of where it came from.
            ("hours_source", "TEXT NOT NULL DEFAULT 'unknown'"),
            # 0.26.7-dev31 AB-WISHLIST-HELD: the on-disk name of the finished download (the first path
            # part under the client's save folder), recorded when the row becomes "downloaded". It pairs
            # the row with its ingest unit even after that unit is re-pinned to another ASIN and title.
            # "" = not recorded (every row from before this column): pairing is by ASIN and title only.
            ("download_name", "TEXT NOT NULL DEFAULT ''"),
            # P3-replace: the library row (state key) this row is a fresh copy OF. "" = an ordinary
            # want. A row with a link is a durable replacement job: the original stays where it is
            # until the owner confirms, and the book the link names never counts as "already in the
            # library" for this row (that test would drop the job the moment it was queued).
            ("replaces", "TEXT NOT NULL DEFAULT ''"),
            # 2026-12-20-core-5: 1 = a tracker handoff ended without knowing whether its freeleech
            # credit was spent. Auto-retry never takes such a row; only an explicit Retry clears it.
            ("handoff_review", "INTEGER NOT NULL DEFAULT 0"),
            # 2026-12-27-core-10: the state key of the unit a ``downloaded`` row's note reports (held,
            # review or failed), written only with that note by wishlist_set_note. The Wishlist links a
            # failed unit's row to its book. "" = the note names no unit.
            ("note_unit", "TEXT NOT NULL DEFAULT ''"),
        ):
            if name not in existing:
                self.connection.execute(f"ALTER TABLE wishlist ADD COLUMN {name} {ddl}")
                if name == "tracker_tid":
                    # 0.19.0-dev7: this column used to be named after the old site. Copy what it
                    # holds; the old column is left in place (harmless, and a downgrade still works).
                    for old in sorted(c for c in existing if c.endswith("_tid") and c != name):
                        self.connection.execute(f"UPDATE wishlist SET tracker_tid = {old} WHERE tracker_tid = ''")
                if name == "handoff_review":
                    # rows an uncertain handoff parked before this column existed carry its note
                    self.connection.execute(
                        "UPDATE wishlist SET handoff_review = 1 WHERE status = ? AND "
                        "(note LIKE '%a freeleech credit may have been spent%' "
                        "OR note LIKE '%needs owner review before retrying%')",
                        (WISHLIST_ERROR,),
                    )
        # STATECFG-01: the freeleech credit ledger in its own table. A wishlist row is deleted when
        # its book lands, and a spend counted from that row went with it - reopening the daily cap.
        # Created once, then seeded with the spends the wishlist rows still carry (additive: the
        # wishlist columns stay, and are still written, but are no longer what is counted)
        if not self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'credit_spends'"
        ).fetchone():
            self.connection.execute(
                "CREATE TABLE credit_spends (id INTEGER PRIMARY KEY, tracker_tid TEXT NOT NULL DEFAULT '', "
                "spent_at REAL NOT NULL)"
            )
            self.connection.execute(
                "INSERT INTO credit_spends (tracker_tid, spent_at) "
                "SELECT tracker_tid, wedge_at FROM wishlist WHERE wedge_spent > 0 AND wedge_at IS NOT NULL"
            )
        self.connection.execute("CREATE INDEX IF NOT EXISTS idx_credit_spends_at ON credit_spends(spent_at)")
        # Snatches outlive wishlist rows too: a converted book may still need to seed.
        self.connection.execute("CREATE TABLE IF NOT EXISTS snatch_hashes (torrent_hash TEXT PRIMARY KEY)")
        for row in self.connection.execute("SELECT DISTINCT torrent_hash FROM wishlist"):
            self._record_snatch_hash_locked(row["torrent_hash"])

    def _migrate_locks(self) -> None:
        """Once per database: every correction typed before field locks existed was a human
        edit, so it starts out locked - exactly as if it had been saved today."""
        if self.connection.execute("SELECT 1 FROM meta WHERE key = 'field_locks_v1'").fetchone():
            return
        now = time.time()
        rows = self.connection.execute(
            "SELECT path, overrides, asin_override FROM units "
            "WHERE (overrides IS NOT NULL AND overrides != '') "
            "   OR (asin_override IS NOT NULL AND asin_override != '')"
        ).fetchall()
        for row in rows:
            fields = set()
            try:
                data = json.loads(row["overrides"] or "{}")
            except ValueError:
                data = {}
            if isinstance(data, dict):
                fields |= {f for f in LOCKABLE_FIELDS if f != "asin" and data.get(f)}
            if row["asin_override"]:
                fields.add("asin")
            self.connection.executemany(
                "INSERT OR IGNORE INTO field_locks (path, field, locked_at) VALUES (?,?,?)",
                [(row["path"], f, now) for f in sorted(fields)],
            )
        self.connection.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('field_locks_v1', 'true')")

    # ---------------------------------------------------------------- units
    @property
    def layout_intent(self) -> Path:
        return self.path.parent / "abs-layout-active.json.open"

    def layout_writer(self, *, blocking: bool = False):
        return file_claim(self.path.parent / "media-layout.lock", blocking=blocking)

    @contextmanager
    def unit_writer(self, key: str):
        """Pair a shared layout claim with an exclusive book claim."""
        if getattr(self._writer, "unit", None) == key:
            yield
            return
        digest = hashlib.sha256(key.encode()).hexdigest()
        with (
            file_claim(self.path.parent / "media-layout.lock", shared=True),
            file_claim(self.path.parent / f"media-unit-{digest}.lock"),
        ):
            if self.layout_intent.exists():
                raise WriterBusy("an interrupted library layout move needs recovery")
            previous = getattr(self._writer, "unit", None)
            self._writer.unit = key
            try:
                yield
            finally:
                self._writer.unit = previous

    def output_writer(self, folder: Path):
        digest = hashlib.sha256(str(folder.resolve()).encode()).hexdigest()
        return file_claim(self.path.parent / f"media-output-{digest}.lock")

    def publication_lock(self, *, blocking: bool = True):
        """Serialize publication journal settlement across processes sharing this manifest."""
        return file_claim(self.path.parent / "publication.lock", blocking=blocking)

    @contextmanager
    def _durable_publication(self):
        with self._lock:
            self.connection.execute("PRAGMA synchronous=FULL")
            try:
                with self._txn():
                    yield
            finally:
                self.connection.execute("PRAGMA synchronous=NORMAL")

    def begin_publication(self, unit: str, plan: dict) -> int:
        with self._durable_publication():
            cursor = self.connection.execute(
                "INSERT INTO publications (unit, plan) VALUES (?, ?)", (unit, json.dumps(plan))
            )
            return cursor.lastrowid

    def seal_publication(self, attempt: int, plan: dict, outcome: UnitState) -> None:
        with self._durable_publication():
            self.connection.execute(
                "UPDATE publications SET plan = ?, outcome = ? WHERE attempt = ?",
                (json.dumps(plan), json.dumps(asdict(outcome)), attempt),
            )

    def pending_publications(self) -> list[tuple[int, dict, UnitState | None]]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT attempt, plan, outcome FROM publications ORDER BY attempt"
            ).fetchall()
        return [(row["attempt"], json.loads(row["plan"]),
                 UnitState(**json.loads(row["outcome"])) if row["outcome"] else None) for row in rows]

    def unsettled_publication_keys(self) -> set[str]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT unit FROM publications UNION SELECT unit FROM quarantined_publications"
            ).fetchall()
        return {row["unit"] for row in rows}

    def quarantine_publication(self, attempt: int, reason: str) -> str:
        with self._durable_publication():
            intent = self.connection.execute(
                "SELECT * FROM publications WHERE attempt = ?", (attempt,)
            ).fetchone()
            unit = intent["unit"]
            row = self.get(unit)
            note = row.note if row else ""
            self.connection.execute(
                "INSERT INTO quarantined_publications VALUES (?, ?, ?, ?, ?, ?)",
                (attempt, unit, intent["plan"], intent["outcome"], reason, note),
            )
            if row is None:
                self._save_locked(UnitState(path=unit, status="review"))
            self.connection.execute("UPDATE units SET note = ? WHERE path = ?", (reason, unit))
            self.connection.execute("DELETE FROM publications WHERE attempt = ?", (attempt,))
            self._bump_manifest_rev_locked()
            return unit

    def publication_quarantine(self, unit: str) -> str:
        with self._lock:
            row = self.connection.execute(
                "SELECT reason FROM quarantined_publications WHERE unit = ?", (unit,)
            ).fetchone()
        return row["reason"] if row else ""

    def quarantined_publication_folders(self) -> list[Path]:
        with self._lock:
            rows = self.connection.execute("SELECT plan FROM quarantined_publications").fetchall()
        return [Path(json.loads(row["plan"])["stage"]).parent for row in rows]

    def quarantined_publication_holders(self) -> list[tuple[str, Path]]:
        """(book key, output folder) for every quarantined publication."""
        with self._lock:
            rows = self.connection.execute("SELECT unit, plan FROM quarantined_publications").fetchall()
        return [(row["unit"], Path(json.loads(row["plan"])["stage"]).parent) for row in rows]

    def dismiss_publication_quarantine(self, unit: str) -> bool:
        with self._durable_publication():
            row = self.connection.execute(
                "SELECT reason, previous_note FROM quarantined_publications WHERE unit = ?", (unit,)
            ).fetchone()
            if row is None:
                return False
            self.connection.execute(
                "UPDATE units SET note = ? WHERE path = ? AND note = ?",
                (row["previous_note"], unit, row["reason"]),
            )
            self.connection.execute("DELETE FROM quarantined_publications WHERE unit = ?", (unit,))
            self._bump_manifest_rev_locked()
            return True

    def finish_publication(self, attempt: int, outcome: UnitState | None) -> None:
        """Commit the row and retire the intent in the same durable SQLite transaction."""
        with self._durable_publication():
            if outcome is not None:
                self._save_locked(outcome)
            self.connection.execute("DELETE FROM publications WHERE attempt = ?", (attempt,))

    def get(self, path: str) -> UnitState | None:
        with self._lock:
            row = self.connection.execute("SELECT * FROM units WHERE path = ?", (path,)).fetchone()
        return _unit_from_row(row) if row else None

    def save(self, state: UnitState) -> None:
        with self._lock:
            self._save_locked(state)

    def _save_locked(self, state: UnitState) -> None:
        """Insert or update a row. An empty ``detail`` never replaces a stored one: a caller that
        builds a fresh UnitState without the blob must not wipe the match evidence, cover URL and
        reopen flag. Clearing the blob on purpose is clear_detail()."""
        state = self._honour_locks_locked(state)
        # SELF-CORRECT-1: the output folder goes with the output. An explicit root wins; otherwise a
        # new output was written under today's folder, and an unchanged one keeps the folder it was
        # recorded with (even '', a row from before the column: stamping today's folder on it
        # would claim a publish this install never made)
        explicit = bool(state.output and state.output_root)
        root = (state.output_root or str(CONFIG.output_root)) if state.output else ""
        self.connection.execute(
            """INSERT INTO units (path, status, confidence, asin, title, author, hours, files,
                                  output, note, updated_at, src_mb, out_mb, chapters, detail,
                                  alternates, source, output_root)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(path) DO UPDATE SET
                 status=excluded.status, confidence=excluded.confidence, asin=excluded.asin,
                 title=excluded.title, author=excluded.author, hours=excluded.hours,
                 files=excluded.files, output=excluded.output, note=excluded.note,
                 updated_at=excluded.updated_at, src_mb=excluded.src_mb, out_mb=excluded.out_mb,
                 chapters=excluded.chapters,
                 detail=CASE WHEN excluded.detail IS NULL OR excluded.detail = ''
                             THEN units.detail ELSE excluded.detail END,
                 alternates=excluded.alternates, source=excluded.source,
                 source_missed=0,
                 gone_from=CASE WHEN excluded.status='gone' THEN units.gone_from ELSE '' END,
                 gone_notice=CASE WHEN excluded.status='gone' THEN units.gone_notice ELSE 0 END,
                 output_root=CASE WHEN ? = 0 AND excluded.output IS units.output
                                  THEN units.output_root ELSE excluded.output_root END""",
            (
                state.path,
                state.status,
                state.confidence,
                state.asin,
                state.title,
                state.author,
                state.hours,
                state.files,
                state.output,
                state.note,
                time.time(),
                state.src_mb,
                state.out_mb,
                state.chapters,
                state.detail,
                state.alternates,
                key_source(state.path),
                root,
                int(explicit),
            ),
        )

    def clear_detail(self, path: str) -> bool:
        """Drop a row's detail blob on purpose. save() will not do it: an empty ``detail`` there
        means "not supplied" and keeps what is stored. Returns True when a row had one."""
        with self._lock:
            cursor = self.connection.execute(
                "UPDATE units SET detail = '' WHERE path = ? AND detail IS NOT NULL AND detail != ''",
                (path,),
            )
            if cursor.rowcount:
                self._bump_manifest_rev_locked()
            self.connection.commit()
            return cursor.rowcount > 0

    def set_output_root(self, path: str, root: str) -> bool:
        """ADOPT-LEGACY: record the folder a legacy row's output was found in. Touches only
        ``output_root`` and only while it is still empty - not updated_at, status, detail or the
        claim locks. Returns True when a row changed."""
        with self._lock:
            cursor = self.connection.execute(
                "UPDATE units SET output_root = ? WHERE path = ? AND output_root = ''", (root, path)
            )
            if cursor.rowcount:
                self._bump_manifest_rev_locked()
            self.connection.commit()
            return cursor.rowcount > 0

    def set_output(self, path: str, output: str, detail: str | None = None) -> bool:
        """Point a row at its moved output file (and optionally its rewritten detail JSON) without
        touching anything else - not updated_at, not the locks. Returns True when a row changed.
        The move lands under today's output folder, so that is the root recorded with it."""
        root = str(CONFIG.output_root) if output else ""
        with self._durable_publication():
            if detail is None:
                cursor = self.connection.execute(
                    "UPDATE units SET output = ?, output_root = ? WHERE path = ?", (output, root, path)
                )
            else:
                cursor = self.connection.execute(
                    "UPDATE units SET output = ?, output_root = ?, detail = ? WHERE path = ?",
                    (output, root, detail, path),
                )
            if cursor.rowcount:
                self._bump_manifest_rev_locked()
            return cursor.rowcount > 0

    #: every UnitState column except the three text blobs (detail, alternates; overrides is not a field)
    _LIGHT_COLUMNS = (
        "path, status, confidence, asin, title, author, hours, files, output, note, "
        "updated_at, src_mb, out_mb, chapters, source, output_root"
    )

    def all(self, status: str | None = None, blobs: bool = True) -> list[UnitState]:
        """Every row, newest first. ``blobs=False`` leaves ``detail`` and ``alternates`` empty:
        a caller that never reads them (the /api/units listing) skips the bulk of the bytes."""
        columns = "*" if blobs else self._LIGHT_COLUMNS
        query = f"SELECT {columns} FROM units" + (" WHERE status = ?" if status else "") + " ORDER BY updated_at DESC"
        with self._lock:
            rows = self.connection.execute(query, (status,) if status else ()).fetchall()
        return [_unit_from_row(r) for r in rows]

    # ---- the library page, bounded in SQL (P7) ------------------------------------------------------
    # The page used to read every row, sort them all in Python, search them all, and only then keep the
    # first MAX_ROWS. This runs the same selection in SQLite - the same rows, the same order - and
    # returns one page of it plus how many rows matched.

    #: the series a book is listed under, as overrides.series_of reads it: the operator's series wins over the
    #: catalogue's recorded one; "" when neither names a series. json_valid guards the blobs that are empty.
    SERIES_SQL = (
        "COALESCE("
        "NULLIF(trim(CASE WHEN json_valid(overrides) THEN json_extract(overrides, '$.series') END), ''), "
        "NULLIF(trim(CASE WHEN json_valid(detail) THEN json_extract(detail, '$.match.series') END), ''), "
        "'')")

    @staticmethod
    def _library_scope(status, statuses, exclude, terms, series=None, source=None) -> tuple[str, list]:
        """WHERE for a library selection: one ``status``, or any of ``statuses``; never the ``exclude``
        paths (books waiting for a manual conversion); every one of ``terms`` (already lower-cased,
        no whitespace) found in "title author path" - what web.search_matches tests; and, when given, the
        one ``series`` and the one ``source`` ("library" or "ingest"). More than MAX_SEARCH_TERMS
        ``terms`` is a ValueError, raised before any SQL is built."""
        if len(terms) > MAX_SEARCH_TERMS:
            raise ValueError(f"a library search may have at most {MAX_SEARCH_TERMS} words, not {len(terms)}")
        clauses: list[str] = []
        params: list = []
        if series:
            clauses.append(State.SERIES_SQL + " = ?")
            params.append(series)
        if source:
            # an ingest row is one whose source column says so or whose key carries the prefix (key_source)
            ingest = (f"(COALESCE(source, '') = '{SOURCE_INGEST}' "
                      f"OR substr(path, 1, {len(INGEST_KEY_PREFIX)}) = ?)")
            clauses.append(ingest if source == SOURCE_INGEST else "NOT " + ingest)
            params.append(INGEST_KEY_PREFIX)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if statuses is not None:
            clauses.append("status IN (SELECT value FROM json_each(?))")
            params.append(json.dumps(list(statuses)))
        if exclude:
            clauses.append("path NOT IN (SELECT value FROM json_each(?))")
            params.append(json.dumps(sorted(exclude)))
        for term in terms:
            clauses.append(
                "instr(ab_lower(COALESCE(title, '') || ' ' || COALESCE(author, '') || ' ' || path), ?) > 0")
            params.append(term)
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", params

    @staticmethod
    def _library_order(sort: tuple[str, str], status_order, tier_order) -> tuple[str, list]:
        """ORDER BY for web.sort_units(column, direction) over rows that arrive newest first: the column,
        then the title (A-Z, whatever the direction), then newest first, then the path - so two books
        that tie on everything else always come in the same order."""
        column, direction = sort
        if column not in LIBRARY_SORTS:
            column = "scan"
        way = "DESC" if str(direction).lower() == "desc" else "ASC"
        title = "ab_lower(COALESCE(NULLIF(title, ''), path))"

        def rank(expr: str, names) -> tuple[str, list]:
            when = "".join(f" WHEN ? THEN {i}" for i in range(len(names)))
            return f"CASE {expr}{when} ELSE {len(names)} END", list(names)

        params: list = []
        if column in ("why", "status"):
            key, params = rank("lower(COALESCE(status, ''))", status_order)
        elif column == "tier":
            key, params = rank("upper(COALESCE(confidence, ''))", tier_order)
        elif column == "runtime":
            key = "COALESCE(hours, 0)"
        elif column == "scan":
            key = "COALESCE(updated_at, 0)"
        else:
            key = title
        return f" ORDER BY {key} {way}, {title} ASC, updated_at DESC, path ASC", params

    def failed_checks(self, path=None):
        """The same eligibility and revision for the confirmation and the server check."""
        sql = """
            SELECT path, title, updated_at FROM units
            WHERE status NOT IN ('converted','ready','gone','dismissed')
            AND NOT (status='held' AND COALESCE(asin_override,'') <> '')
            AND NOT EXISTS (SELECT 1 FROM dismissed WHERE state_key=units.path)
            AND (status IN ('failed','interrupted') OR upper(confidence)='NONE'
                 OR (status='review' AND COALESCE(asin,'')='')
                 OR lower(note) LIKE '%scan failed%' OR lower(note) LIKE '%scan error%'
                 OR lower(note) LIKE '%scan failure%' OR lower(note) LIKE '%match failed%')
        """
        with self._lock:
            rows = self.connection.execute(sql + (" AND path=?" if path is not None else ""),
                                           (path,) if path is not None else ())
            return [{"path": key, "title": title or key, "revision": self.reopen_rev(updated)}
                    for key, title, updated in rows]

    def library_order(self, *, status, statuses, exclude, terms, series, source, sort,
                      status_order, tier_order):
        """Only the navigation keys, without loading off-page details or artwork."""
        where, params = self._library_scope(status, statuses, exclude, terms, series, source)
        order, args = self._library_order(sort, status_order, tier_order)
        with self._lock:
            return list(self.connection.execute(
                "SELECT path,status,title,author,confidence,hours,updated_at FROM units" + where + order,
                params + args))

    def library_page(self, *, status: str | None = None, statuses=None, exclude=(), terms=(),
                     sort: tuple[str, str] = ("scan", "desc"), status_order=(), tier_order=(),
                     limit: int | None = None, offset: int = 0, series: str | None = None,
                     source: str | None = None) -> tuple[int, list[UnitState]]:
        """(how many rows match, ``limit`` of them starting at ``offset``, in ``sort`` order) - see
        _library_scope and _library_order. Only the page's rows are built into UnitStates."""
        where, params = self._library_scope(status, statuses, exclude, terms, series, source)
        order, order_params = self._library_order(sort, status_order, tier_order)
        # web-15: both inside SQLite's 64-bit integer range - a larger literal is a REAL, a datatype mismatch
        most = 2 ** 63 - 1
        take, skip = (0, 0) if limit is None else (min(int(limit), most), min(max(0, int(offset)), most))
        page = "" if limit is None else f" LIMIT {take} OFFSET {skip}"
        with self._lock:
            total = self.connection.execute("SELECT COUNT(*) FROM units" + where, params).fetchone()[0]
            rows = self.connection.execute(
                "SELECT * FROM units" + where + order + page, params + order_params).fetchall()
        return int(total), [_unit_from_row(r) for r in rows]

    def library_series(self, *, status: str | None = None, statuses=None, exclude=(), terms=(),
                       source: str | None = None) -> list[str]:
        """Every series the books of this selection are listed under, A-Z - the whole selection, not one
        page of it (the Series filter must offer a series that is on page 3). The selection's own series
        filter is left out on purpose: the control that picks one must still show the others."""
        where, params = self._library_scope(status, statuses, exclude, terms, None, source)
        with self._lock:
            rows = self.connection.execute(
                f"SELECT DISTINCT {self.SERIES_SQL} AS name FROM units" + where, params).fetchall()
        return sorted((str(r["name"]) for r in rows if r["name"]), key=str.lower)

    def library_row(self, path: str, *, status: str | None = None, statuses=None, exclude=(), terms=(),
                    series: str | None = None, source: str | None = None) -> UnitState | None:
        """``path``'s row if it is inside this selection (a deep link to a book past the page), else None."""
        where, params = self._library_scope(status, statuses, exclude, terms, series, source)
        where = (where + " AND" if where else " WHERE") + " path = ?"
        with self._lock:
            row = self.connection.execute("SELECT * FROM units" + where, params + [path]).fetchone()
        return _unit_from_row(row) if row else None

    def output_folder_count(self, folder: PurePosixPath) -> int:
        """How many rows keep their output in ``folder`` or inside it (the row asking counts itself) -
        what delete counts to say "another book uses it". Folders are compared as text, as
        output_folder_key makes them."""
        name = folder.name
        extra, params = ("", [str(folder)])
        if name:  # the folder's own name must appear in any path under it: skips most Python calls
            extra, params = (" AND instr(output, ?) > 0", [name, str(folder)])
        with self._lock:
            row = self.connection.execute(
                "SELECT COUNT(*) FROM units WHERE output IS NOT NULL AND output != ''" + extra
                + " AND ab_under(output, ?)", params).fetchone()
        return int(row[0])

    def queue_reconcile_keys(self) -> list[str]:
        with self._lock:
            rows = self.connection.execute("SELECT path FROM units WHERE status != 'converted'").fetchall()
        return [row["path"] for row in rows]

    def observe_source(self, row: UnitState, missing: bool | None, startup: bool = False) -> str:
        """Record one source observation. None means the source could not be assessed."""
        status, gone_from = row.status, row.gone_from
        missed = notice = 0
        if status == "converted":
            return ""
        if status == "gone":
            if missing is not False or not gone_from:
                return ""
            status, gone_from = gone_from, ""
        elif missing:
            if startup or row.source_missed:
                status, gone_from, notice = "gone", status, 1
            else:
                missed = 1
        if status == row.status and missed == row.source_missed:
            return ""
        with self._lock:
            changed = self.connection.execute(
                "UPDATE units SET status=?, source_missed=?, gone_from=?, gone_notice=?,"
                " updated_at=CASE WHEN status != ? THEN ? ELSE updated_at END"
                " WHERE path=? AND status=? AND updated_at IS ? AND output IS ? AND output_root IS ?",
                (status, missed, gone_from, notice, status, time.time(),
                 row.path, row.status, row.updated_at, row.output, row.output_root),
            ).rowcount
        return status if changed and status != row.status else ""

    def gone_notices(self, *, clear: bool = False) -> int:
        with self._lock:
            if clear:
                return self.connection.execute(
                    "UPDATE units SET gone_notice=0 WHERE status='gone' AND gone_notice=1"
                ).rowcount
            return self.connection.execute(
                "SELECT COUNT(*) FROM units WHERE status='gone' AND gone_notice=1"
            ).fetchone()[0]

    def statuses_of(self, paths) -> dict[str, str]:
        """{path: status} for just these rows (primary-key lookups, not a table scan)."""
        paths = list(dict.fromkeys(paths))
        found: dict[str, str] = {}
        with self._lock:
            for i in range(0, len(paths), 500):
                chunk = paths[i : i + 500]
                marks = ",".join("?" * len(chunk))
                for row in self.connection.execute(f"SELECT path, status FROM units WHERE path IN ({marks})", chunk):
                    found[row[0]] = row[1]
        return found

    def hydrate_unit_blobs(self, units: list[UnitState]) -> None:
        """Load table details and alternate editions for the selected rows in place."""
        by_path = {unit.path: unit for unit in units}
        paths = list(by_path)
        with self._lock:
            for i in range(0, len(paths), 500):
                chunk = paths[i : i + 500]
                marks = ",".join("?" * len(chunk))
                rows = self.connection.execute(
                    f"SELECT path, detail, alternates FROM units WHERE path IN ({marks})", chunk
                )
                for path, detail, alternates in rows:
                    unit = by_path[path]
                    unit.detail = detail
                    unit.alternates = alternates

    def path_statuses(self) -> list[tuple[str, str]]:
        """(path, status) for every row - for callers that only tally or match by status and
        must not drag every row's ``detail`` blob out of SQLite (``all()`` does)."""
        with self._lock:
            rows = self.connection.execute("SELECT path, status FROM units").fetchall()
        return [(r[0], r[1]) for r in rows]

    def outputs(self) -> list[tuple[str, str]]:
        """(path, output) for every row that records a published file; no ``detail`` blob."""
        with self._lock:
            rows = self.connection.execute(
                "SELECT path, output FROM units WHERE output IS NOT NULL AND output != ''"
            ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def layout_snapshot(self) -> tuple[str, list[UnitState], list[tuple[str, str]]]:
        """Read the revision, candidates and output ownership from the same SQLite snapshot."""
        with self._lock:
            self.connection.execute("BEGIN")
            try:
                return self.rev(), self.all("converted"), self.outputs()
            finally:
                self.connection.rollback()

    def library_totals(self) -> tuple[int, int, float, float]:
        """(rows, converted rows, hours of converted books, output MB of converted books), summed
        in SQLite: the status page asks every 2-5 s per open tab, and all() would read every
        row's ``detail`` blob (and build a UnitState each) to add up three numbers."""
        with self._lock:
            row = self.connection.execute(
                "SELECT COUNT(*),"
                " COALESCE(SUM(status = 'converted'), 0),"
                " COALESCE(SUM(CASE WHEN status = 'converted' THEN COALESCE(hours, 0) END), 0),"
                " COALESCE(SUM(CASE WHEN status = 'converted' THEN COALESCE(out_mb, 0) END), 0)"
                " FROM units"
            ).fetchone()
        return int(row[0]), int(row[1]), float(row[2]), float(row[3])

    def counts(self) -> dict[str, int]:
        with self._lock:
            rows = self.connection.execute("SELECT status, COUNT(*) n FROM units GROUP BY status").fetchall()
        return {r["status"]: r["n"] for r in rows}

    def rev(self) -> str:
        """A cheap 'did anything change' signature: newest row timestamp + row count + manifest_rev.

        Unlike counts(), this moves even when a re-check ends in the same status, so
        the web page can notice a manual Retry / ASIN re-check that changed nothing
        but the detail blob. manifest_rev covers the writes that deliberately leave
        updated_at alone (publication quarantine, moved outputs, recorded output roots):
        updated_at orders the library and keys the re-check banner, so those bump a counter."""
        with self._lock:
            row = self.connection.execute("SELECT MAX(updated_at), COUNT(*) FROM units").fetchone()
            manifest = self.connection.execute(
                "SELECT value FROM meta WHERE key = 'manifest_rev'"
            ).fetchone()
        return f"{row[0] or 0.0:.6f}|{row[1]}|m{manifest['value'] if manifest else 0}"

    def _bump_manifest_rev_locked(self) -> None:
        """Advance rev() in the caller's lock hold / transaction, together with the write it reports."""
        self.connection.execute(
            "INSERT INTO meta (key, value) VALUES ('manifest_rev', '1') "
            "ON CONFLICT(key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)"
        )

    @staticmethod
    def reopen_rev(updated_at: float) -> str:
        """The revision a page shows for a book's re-check notice (the row's updated_at)."""
        return f"{float(updated_at or 0.0):.6f}"

    def clear_reopen(self, path: str, rev: str) -> bool:
        """The owner has seen this book's re-check banner - stop re-opening it. True when cleared.

        Only for the revision that was displayed: a re-check that landed since (a new updated_at)
        is a new notice nobody has seen, and is left alone. Read and write happen under one lock
        hold, so a record() cannot land in between and be overwritten with the stale detail read here.
        """
        with self._lock:
            row = self.connection.execute(
                "SELECT detail, updated_at FROM units WHERE path=?", (path,)
            ).fetchone()
            if not row or not row["detail"] or self.reopen_rev(row["updated_at"]) != rev:
                return False
            try:
                d = json.loads(row["detail"])
            except ValueError:
                return False
            if not isinstance(d, dict) or not d.get("reopen"):
                return False
            d["reopen"] = False
            self.connection.execute("UPDATE units SET detail=? WHERE path=?", (json.dumps(d), path))
        return True

    def has_asin(self, asin: str) -> bool:
        """True when some book in the library is matched or pinned to this ASIN."""
        if not asin:
            return False
        with self._lock:
            row = self.connection.execute(
                "SELECT 1 FROM units WHERE asin = ? OR asin_override = ? LIMIT 1", (asin, asin)
            ).fetchone()
        return row is not None

    def detail_for_asin(self, asin: str) -> str:
        """The newest detail blob recorded for an ASIN (the cover proxy reads the image URL).

        Matched or pinned, like has_asin(): a book pinned with an ASIN override that was never
        matched keeps ``asin`` empty, and its blob must still be found."""
        if not asin:
            return ""
        with self._lock:
            row = self.connection.execute(
                "SELECT detail FROM units WHERE (asin = ? OR asin_override = ?) AND detail != '' "
                "ORDER BY updated_at DESC LIMIT 1",
                (asin, asin),
            ).fetchone()
        return (row["detail"] if row else "") or ""

    # ---------------------------------------------------------------- runs
    def start_run(self) -> int:
        with self._lock:
            cursor = self.connection.execute("INSERT INTO runs (started_at) VALUES (?)", (time.time(),))
            return int(cursor.lastrowid)

    def finish_run(self, run_id: int, seen: int, converted: int, held: int, failed: int,
                   planned: int = 0) -> None:
        """``converted`` = books published this pass; ``planned`` = books a dry run would have
        written (recorded "ready", nothing on disk)."""
        with self._lock:
            self.connection.execute(
                "UPDATE runs SET finished_at=?, seen=?, converted=?, held=?, failed=?, planned=? WHERE id=?",
                (time.time(), seen, converted, held, failed, planned, run_id),
            )

    def last_run(self, *, finished_only: bool = False) -> dict | None:
        where = "WHERE finished_at IS NOT NULL" if finished_only else ""
        with self._lock:  # a background prefetch may be reading at the same time
            row = self.connection.execute(f"SELECT * FROM runs {where} ORDER BY id DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    # ---------------------------------------------------------------- meta
    def set_meta(self, key: str, value) -> None:
        with self._lock:
            self.connection.execute(
                "INSERT INTO meta (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)),
            )

    def set_meta_many(self, items: dict) -> None:
        """Several meta values in ONE transaction: all of them are stored or none is. Inside
        meta_transaction() they join that transaction."""
        with self._lock:
            if self.connection.in_transaction:
                # 2026-12-26-web-3: meta_transaction() is open (autocommit + the lock held: it is this
                # thread's), so these rows commit with the reads they were computed from
                self._put_meta(items)
                return
            with self._txn():
                self._put_meta(items)

    def _put_meta(self, items: dict) -> None:
        for key, value in items.items():
            self.connection.execute(
                "INSERT INTO meta (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)),
            )

    @contextmanager
    def meta_transaction(self):
        """2026-12-26-web-3: a read-then-write of meta rows from ONE snapshot. The lock and a BEGIN
        IMMEDIATE transaction are held throughout, so no other thread or process can store a row between
        the reads (get_meta_many) and the write (set_meta_many) made inside it."""
        with self._lock, self._txn():
            yield

    def get_meta(self, key: str, default=None):
        return self.get_meta_many((key,)).get(key, default)

    def get_meta_prefixed(self, prefix: str) -> dict:
        """{key: decoded value} for every meta key starting with ``prefix`` (compared literally - no
        LIKE wildcards), in ONE query."""
        prefix = str(prefix)
        with self._lock:
            keys = [row["key"] for row in self.connection.execute(
                "SELECT key FROM meta WHERE substr(key, 1, ?) = ?", (len(prefix), prefix))]
        return self.get_meta_many(keys)

    def _track_torrent_locked(self, asin: str, keep: str = "") -> None:
        """2026-12-27-core-1: called in the caller's transaction just before a write that can take this
        row's torrent off the wishlist's books (the row is deleted, leaves downloading / downloaded, or
        gets another hash). A torrent still in WISHLIST_CLAIMING with a hash is remembered under
        TRACKED_TORRENT_PREFIX, so ingest goes on deferring its files until the client confirms it is
        complete. ``keep``: the hash the row will carry next - the same torrent is not orphaned."""
        row = self.connection.execute(
            "SELECT status, torrent_hash FROM wishlist WHERE asin = ?", (asin,)).fetchone()
        if row is None or row["status"] not in WISHLIST_CLAIMING:
            return
        digest = str(row["torrent_hash"] or "").strip().lower()
        if digest and digest != str(keep or "").strip().lower():
            self._put_meta({TRACKED_TORRENT_PREFIX + digest: asin})

    def get_meta_many(self, keys) -> dict:
        """{key: decoded value} for the keys that exist, in ONE query and one lock hold - the
        settings refresh that runs on every page and poll would otherwise be one per setting."""
        keys = list(dict.fromkeys(keys))  # SQLite's variable limit is far above the ~50 settings; chunk anyway
        found: dict = {}
        with self._lock:
            for i in range(0, len(keys), 500):
                chunk = keys[i : i + 500]
                marks = ",".join("?" * len(chunk))
                for row in self.connection.execute(
                    f"SELECT key, value FROM meta WHERE key IN ({marks})", chunk
                ):
                    found[row["key"]] = row["value"]
        decoded = {}
        for key, value in found.items():
            try:
                decoded[key] = json.loads(value)
            except json.JSONDecodeError:
                logging.getLogger("audiobind").warning("state: setting %s is not valid JSON - ignored", key)
        return decoded

    def set_asin_override(self, path: str, asin: str, source: str = "") -> None:
        """The operator's ASIN pin. Setting one (even the same one again) starts its dead-pin
        count over: the operator has asked for it to be tried afresh.

        ``source`` says who is pinning: "" the operator, PIN_SOURCE_DOWNLOAD the app itself (the
        book it fetched for the wishlist). A new automatic pin stays retryable until the audit
        records its outcome. An operator's pin always overwrites the marker."""
        with self._lock:
            self.connection.execute(
                "INSERT INTO units "
                "(path, status, asin_override, updated_at, source, pin_failures, pin_source) "
                "VALUES (?,?,?,?,?,0,?) "
                "ON CONFLICT(path) DO UPDATE SET asin_override = excluded.asin_override, pin_failures = 0, "
                "pin_source = excluded.pin_source, updated_at = excluded.updated_at",
                (path, "interrupted" if source == PIN_SOURCE_DOWNLOAD else "review",
                 asin, time.time(), key_source(path), source),
            )

    @staticmethod
    def _only_paths(paths) -> tuple[str, list]:
        """" AND path IN (...)" for a caller that wants these books and no others (one JSON parameter,
        so a page of any size is one query); nothing for ``paths=None`` (every book)."""
        if paths is None:
            return "", []
        return " AND path IN (SELECT value FROM json_each(?))", [json.dumps(list(paths))]

    def all_pin_sources(self, paths=None) -> dict[str, str]:
        """{path: pin_source} for every pinned book whose pin was set by the app (one query); only
        ``paths`` when given."""
        extra, params = self._only_paths(paths)
        with self._lock:
            rows = self.connection.execute(
                "SELECT path, pin_source FROM units "
                "WHERE asin_override IS NOT NULL AND asin_override != '' AND pin_source != ''" + extra,
                params,
            ).fetchall()
        return {r["path"]: r["pin_source"] for r in rows}

    def get_pin_source(self, path: str) -> str:
        """"" for an operator's pin (or none), PIN_SOURCE_DOWNLOAD for one the app set from a download."""
        with self._lock:
            row = self.connection.execute(
                "SELECT pin_source, asin_override FROM units WHERE path = ?", (path,)
            ).fetchone()
        return (row["pin_source"] or "") if row and row["asin_override"] else ""

    def get_pin_failures(self, path: str) -> int:
        """Checks in a row on which this book's hand-set ASIN had no catalog data."""
        with self._lock:
            row = self.connection.execute("SELECT pin_failures FROM units WHERE path = ?", (path,)).fetchone()
        return int(row["pin_failures"] or 0) if row else 0

    def record_pin_failure(self, path: str) -> int:
        """One more check with no catalog data for the pin; returns the new count."""
        with self._lock:
            self.connection.execute(
                "UPDATE units SET pin_failures = COALESCE(pin_failures, 0) + 1 WHERE path = ?", (path,)
            )
        return self.get_pin_failures(path)

    def reset_pin_failures(self, path: str) -> None:
        with self._lock:
            self.connection.execute("UPDATE units SET pin_failures = 0 WHERE path = ?", (path,))

    def get_asin_override(self, path: str) -> str:
        with self._lock:
            row = self.connection.execute(
                "SELECT asin_override FROM units WHERE path = ?", (path,)
            ).fetchone()
        return row["asin_override"] if row and row["asin_override"] else ""

    # ------------------------------------------------- metadata overrides
    def set_overrides(self, path: str, data: dict) -> None:
        """Operator-entered metadata corrections (title/author/series/...)."""
        with self._lock:
            self.connection.execute(
                "INSERT INTO units (path, status, overrides, updated_at, source) VALUES (?,?,?,?,?) "
                # updated_at moves so rev() (the web poll) sees the edit in every open tab
                "ON CONFLICT(path) DO UPDATE SET overrides = excluded.overrides, updated_at = excluded.updated_at",
                (path, "review", json.dumps(data), time.time(), key_source(path)),
            )

    def save_overrides(self, path: str, data: dict, custom) -> set[str] | None:
        """The editor's Save: store the corrections, lock the ``custom`` fields and unlock each
        field that carried a correction before and does not now, all in one transaction, so an
        overlapping save or unlock cannot erase this one's new correction (2026-12-19-web-5).

        Only an existing row is written: a book deleted since the page loaded stays deleted
        (None) instead of being re-created by an upsert. Returns the fields now locked."""
        custom = set(custom)
        with self._lock, self._txn():
            row = self.connection.execute("SELECT overrides FROM units WHERE path = ?", (path,)).fetchone()
            if row is None:
                return None
            # the corrections stored before this save; the ASIN pin is not one of them
            before = {f for f, v in loads_dict(row["overrides"]).items()
                      if v and f in LOCKABLE_FIELDS and f != "asin"}
            self.connection.execute(
                "UPDATE units SET overrides = ?, updated_at = ? WHERE path = ?",
                (json.dumps(data), time.time(), path),
            )
            wanted = [f for f in custom if f in LOCKABLE_FIELDS]
            if wanted:
                self._lock_fields_locked(path, wanted)
            for gone in sorted(before - custom):
                self._unlock_field_locked(path, gone)
            return self._locked_fields_locked(path)

    def get_overrides(self, path: str) -> dict:
        with self._lock:
            row = self.connection.execute("SELECT overrides FROM units WHERE path = ?", (path,)).fetchone()
        return loads_dict(row["overrides"]) if row else {}

    # ------------------------------------------------- alternate editions
    def set_alternates(self, path: str, data: list[dict]) -> None:
        """Other Audible candidates seen while matching this unit (top few editions)."""
        with self._lock:
            self.connection.execute(
                "INSERT INTO units (path, status, alternates, updated_at, source) VALUES (?,?,?,?,?) "
                "ON CONFLICT(path) DO UPDATE SET alternates = excluded.alternates, updated_at = excluded.updated_at",
                (path, "review", json.dumps(data or []), time.time(), key_source(path)),
            )

    def get_alternates(self, path: str) -> list[dict]:
        with self._lock:
            row = self.connection.execute("SELECT alternates FROM units WHERE path = ?", (path,)).fetchone()
        if not row or not row["alternates"]:
            return []
        try:
            data = json.loads(row["alternates"])
        except ValueError:
            return []
        return data if isinstance(data, list) else []

    # ------------------------------------------------- series shelf
    def series_rows(self) -> list[dict]:
        """Every unit with the columns the series shelf reads, overrides included, in one query."""
        with self._lock:
            rows = self.connection.execute(
                "SELECT path, status, asin, asin_override, title, author, output, detail, overrides "
                "FROM units ORDER BY path"
            ).fetchall()
        return [{k: (r[k] or "") for k in r.keys()} for r in rows]

    def series_cache_all(self) -> dict[str, dict]:
        """{key: {"fetched_at", "ok", "payload"}} - the last Audible series list per series."""
        with self._lock:
            rows = self.connection.execute("SELECT key, fetched_at, ok, payload FROM series_cache").fetchall()
        out: dict[str, dict] = {}
        for r in rows:
            try:
                payload = json.loads(r["payload"] or "{}")
            except ValueError:
                payload = {}
            out[r["key"]] = {
                "fetched_at": float(r["fetched_at"] or 0),
                "ok": bool(r["ok"]),
                "payload": payload if isinstance(payload, dict) else {},
            }
        return out

    def series_cache_put(self, key: str, ok: bool, payload: dict, asins: list[tuple[str, str]]) -> None:
        """Store one series list, and replace the ASINs it allows the cover proxy to fetch."""
        with self._lock, self._txn():
            self.connection.execute(
                "INSERT INTO series_cache (key, fetched_at, ok, payload) VALUES (?,?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET fetched_at=excluded.fetched_at, ok=excluded.ok, "
                "payload=excluded.payload",
                (key, time.time(), 1 if ok else 0, json.dumps(payload or {})),
            )
            if ok:
                # a failed refresh keeps the previous allowlist: the covers already shown stay valid
                self.connection.execute("DELETE FROM series_asins WHERE series_key = ?", (key,))
                self.connection.executemany(
                    "INSERT INTO series_asins (asin, series_key, image) VALUES (?,?,?) "
                    "ON CONFLICT(asin) DO UPDATE SET series_key=excluded.series_key, image=excluded.image",
                    [(asin, key, image or "") for asin, image in asins if asin],
                )
            self._bump_series_rev_locked()

    def series_pref_get(self, key: str) -> str:
        with self._lock:
            row = self.connection.execute(
                "SELECT preference FROM series_prefs WHERE key = ?", (key,),
            ).fetchone()
        return row["preference"] if row else "unabridged"

    def series_prefs_all(self) -> dict[str, str]:
        """{key: preference} for every saved series, in one query (2026-12-28-web-10: the shelf used
        to take the lock once per series). A key that is absent has the default, "unabridged"."""
        with self._lock:
            rows = self.connection.execute("SELECT key, preference FROM series_prefs").fetchall()
        return {r["key"]: r["preference"] for r in rows}

    def series_pref_set(self, key: str, value: str) -> None:
        if value not in ("unabridged", "abridged", "any"):
            raise ValueError("Choose Unabridged, Abridged or Any.")
        with self._lock, self._txn():
            self.connection.execute(
                "INSERT INTO series_prefs (key, preference, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET preference=excluded.preference, "
                "updated_at=excluded.updated_at",
                (key, value, time.time()),
            )
            self._bump_series_rev_locked()

    def series_image(self, asin: str) -> str | None:
        """The catalog image URL for an ASIN in a fetched series list; None when it is in none."""
        if not asin:
            return None
        with self._lock:
            row = self.connection.execute("SELECT image FROM series_asins WHERE asin = ?", (asin,)).fetchone()
        return (row["image"] or "") if row else None

    def set_owned_mark(self, asin: str, on: bool = True) -> None:
        """"I have this": the book is yours without a rip, so the shelf stops counting it missing."""
        with self._lock:
            if on:
                self.connection.execute(
                    "INSERT INTO owned_marks (asin, marked_at) VALUES (?,?) "
                    "ON CONFLICT(asin) DO UPDATE SET marked_at=excluded.marked_at",
                    (asin, time.time()),
                )
            else:
                self.connection.execute("DELETE FROM owned_marks WHERE asin = ?", (asin,))
            self._bump_series_rev_locked()

    def owned_marks(self) -> set[str]:
        with self._lock:
            rows = self.connection.execute("SELECT asin FROM owned_marks").fetchall()
        return {r["asin"] for r in rows}

    def _bump_series_rev_locked(self) -> None:
        self.connection.execute(
            "INSERT INTO meta (key, value) VALUES ('series_rev', '1') "
            "ON CONFLICT(key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT)"
        )

    def series_rev(self) -> int:
        """Moves on listing, preference and ownership changes (part of /api/state rev)."""
        with self._lock:
            row = self.connection.execute("SELECT value FROM meta WHERE key = 'series_rev'").fetchone()
        try:
            return int(json.loads(row["value"])) if row else 0
        except (ValueError, TypeError):
            return 0

    # ------------------------------------------------- field locks
    @contextmanager
    def _txn(self):
        """All-or-nothing for a multi-statement write; the caller holds self._lock, so no
        other statement can interleave (and no transaction is ever nested).
        2026-12-30-matching-12: COMMIT is inside the handler. A failed COMMIT (a deferred constraint,
        SQLITE_BUSY) can leave the transaction open; released with the lock, the next write would join
        it and the next BEGIN IMMEDIATE would fail. Roll back only while one is still open, so a body
        error after SQLite ended the transaction itself is raised as it is."""
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.connection.execute("COMMIT")
        except BaseException:
            if self.connection.in_transaction:
                self.connection.execute("ROLLBACK")
            raise

    def locked_fields(self, path: str) -> set[str]:
        with self._lock:
            return self._locked_fields_locked(path)

    def _locked_fields_locked(self, path: str) -> set[str]:
        rows = self.connection.execute("SELECT field FROM field_locks WHERE path = ?", (path,)).fetchall()
        return {r["field"] for r in rows}

    def all_locks(self, paths=None) -> dict[str, set[str]]:
        """{path: {field, ...}} for every book with at least one locked field (one query); only
        ``paths`` when given."""
        extra, params = self._only_paths(paths)
        with self._lock:
            rows = self.connection.execute(
                "SELECT path, field FROM field_locks WHERE 1 = 1" + extra, params).fetchall()
        out: dict[str, set[str]] = {}
        for r in rows:
            out.setdefault(r["path"], set()).add(r["field"])
        return out

    def all_overrides(self, paths=None) -> dict[str, dict]:
        """{path: overrides dict} for every book with a hand-made metadata correction (one query); only
        ``paths`` when given.

        Each value is what get_overrides() would return for that path; books without any are absent."""
        extra, params = self._only_paths(paths)
        with self._lock:
            rows = self.connection.execute(
                "SELECT path, overrides FROM units WHERE overrides IS NOT NULL AND overrides != ''" + extra,
                params,
            ).fetchall()
        found = {r["path"]: loads_dict(r["overrides"]) for r in rows}
        return {path: data for path, data in found.items() if data}

    def all_asin_overrides(self, paths=None) -> dict[str, str]:
        """{path: asin} for every book whose ASIN was set by hand (one query); only ``paths`` when given."""
        extra, params = self._only_paths(paths)
        with self._lock:
            rows = self.connection.execute(
                "SELECT path, asin_override FROM units "
                "WHERE asin_override IS NOT NULL AND asin_override != ''" + extra,
                params,
            ).fetchall()
        return {r["path"]: r["asin_override"] for r in rows}

    def lock_fields(self, path: str, fields) -> None:
        """A human edited these fields: lock them, and show the locked title/author at once."""
        wanted = [f for f in fields if f in LOCKABLE_FIELDS]
        if not wanted:
            return
        with self._lock, self._txn():
            self._lock_fields_locked(path, wanted)

    def _lock_fields_locked(self, path: str, wanted) -> None:
        """lock_fields() inside a transaction the caller already holds."""
        now = time.time()
        self.connection.executemany(
            "INSERT OR IGNORE INTO field_locks (path, field, locked_at) VALUES (?,?,?)",
            [(path, f, now) for f in wanted],
        )
        row = self.connection.execute("SELECT * FROM units WHERE path = ?", (path,)).fetchone()
        if row is not None:
            current = _unit_from_row(row)
            fixed = self._honour_locks_locked(current)
            if (fixed.title, fixed.author) != (current.title, current.author):
                self.connection.execute(
                    "UPDATE units SET title = ?, author = ? WHERE path = ?",
                    (fixed.title, fixed.author, path),
                )
                self._bump_manifest_rev_locked()

    def unlock_field(self, path: str, field: str) -> bool:
        """One click unlocks: the field goes back to following Audible's catalog.

        The stored correction for that field is dropped (otherwise it would still win at
        conversion time), and the table's title/author fall back to the last catalog match.
        Unlocking the ASIN clears the hand-set ASIN, so the next re-check matches on its own.
        Returns False when the field was not locked.
        """
        if field not in LOCKABLE_FIELDS:
            return False
        with self._lock, self._txn():
            return self._unlock_field_locked(path, field)

    def _unlock_field_locked(self, path: str, field: str) -> bool:
        """unlock_field() inside a transaction the caller already holds."""
        cursor = self.connection.execute(
            "DELETE FROM field_locks WHERE path = ? AND field = ?", (path, field)
        )
        if cursor.rowcount == 0:
            return False
        # updated_at moves so rev() (the web poll) sees the unlock in every open tab: the
        # Unlock action returns without a re-audit, so nothing else would move it
        if field == "asin":
            self.connection.execute(
                "UPDATE units SET asin_override = '', pin_failures = 0, pin_source = '', updated_at = ? "
                "WHERE path = ?",
                (time.time(), path),
            )
            return True
        row = self.connection.execute(
            "SELECT overrides, detail FROM units WHERE path = ?", (path,)
        ).fetchone()
        if row is None:
            return True
        try:
            data = json.loads(row["overrides"] or "{}")
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        data.pop(field, None)
        self.connection.execute(
            "UPDATE units SET overrides = ?, updated_at = ? WHERE path = ?",
            (json.dumps(data) if data else "", time.time(), path),
        )
        if field in ("title", "authors"):
            try:
                match = (json.loads(row["detail"] or "{}") or {}).get("match") or {}
            except (ValueError, AttributeError):
                match = {}
            if field == "title" and match.get("title"):
                self.connection.execute(
                    "UPDATE units SET title = ? WHERE path = ?", (str(match["title"]), path)
                )
            if field == "authors" and match.get("authors"):
                self.connection.execute(
                    "UPDATE units SET author = ? WHERE path = ?", (str(match["authors"][0]), path)
                )
        return True

    def _honour_locks_locked(self, state: UnitState) -> UnitState:
        """A locked title/author is never overwritten: whatever a rescan, re-check or re-rip
        recorded, the human value is what lands in the row. (The ASIN lock needs no guard here -
        save() never writes asin_override - and the other fields live in the overrides column,
        which save() never writes either.)"""
        locked = self._locked_fields_locked(state.path) & {"title", "authors"}
        if not locked:
            return state
        row = self.connection.execute("SELECT overrides FROM units WHERE path = ?", (state.path,)).fetchone()
        try:
            data = json.loads((row["overrides"] if row else "") or "{}")
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            return state
        title, author = state.title, state.author
        if "title" in locked and data.get("title"):
            title = str(data["title"])
        if "authors" in locked and isinstance(data.get("authors"), list) and data["authors"]:
            author = str(data["authors"][0])
        if (title, author) == (state.title, state.author):
            return state
        return replace(state, title=title, author=author)

    def delete(self, path: str, *, dismiss_ingest: bool = False) -> bool:
        """Remove a unit row and optionally dismiss its ingest key in one transaction."""
        with self._lock, self._txn():
            self.connection.execute("DELETE FROM field_locks WHERE path = ?", (path,))
            cursor = self.connection.execute("DELETE FROM units WHERE path = ?", (path,))
            if dismiss_ingest:
                self.dismiss(path)
            return cursor.rowcount > 0

    # ------------------------------------------------- split folders (AB-MULTIBOOK-SPLIT)
    # A flat folder whose files make up several books: each group (a name and its file base
    # names) becomes a unit of its own on the next scan. Keyed on the folder and its source.
    def save_split(self, folder: str, source: str, groups: list[dict], origin: str = "auto") -> None:
        clean_groups = [
            {"name": str(g["name"]), "files": [str(f) for f in g["files"]]}
            for g in groups if g.get("name") and g.get("files")
        ]
        with self._lock:
            self.connection.execute(
                "INSERT INTO splits (folder, source, groups, origin, created_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(folder, source) DO UPDATE SET groups=excluded.groups, "
                "origin=excluded.origin, created_at=excluded.created_at",
                (folder, source, json.dumps(clean_groups), origin, time.time()),
            )

    def get_split(self, folder: str, source: str = SOURCE_LIBRARY) -> dict | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT * FROM splits WHERE folder = ? AND source = ?", (folder, source)).fetchone()
        return _split_from_row(row) if row else None

    def all_splits(self) -> list[dict]:
        with self._lock:
            rows = self.connection.execute("SELECT * FROM splits ORDER BY folder, source").fetchall()
        return [_split_from_row(row) for row in rows]

    def clear_split(self, folder: str, source: str = SOURCE_LIBRARY) -> bool:
        with self._lock:
            cursor = self.connection.execute(
                "DELETE FROM splits WHERE folder = ? AND source = ?", (folder, source))
        return cursor.rowcount > 0

    # ------------------------------------------------- dismissed ingest books
    # An ingest book removed from Audiobind while its torrent keeps seeding: the folder is still
    # in INGEST_DIR, so the scan skips its key instead of converting it again. A dismissal is
    # forgotten once the folder itself is gone (the daemon prunes it).
    def dismiss(self, key: str) -> None:
        with self._lock:
            self.connection.execute(
                "INSERT INTO dismissed (state_key, dismissed_at) VALUES (?,?) "
                "ON CONFLICT(state_key) DO UPDATE SET dismissed_at=excluded.dismissed_at",
                (key, time.time()),
            )

    def is_dismissed(self, key: str) -> bool:
        with self._lock:
            row = self.connection.execute("SELECT 1 FROM dismissed WHERE state_key = ?", (key,)).fetchone()
        return row is not None

    def dismissed_keys(self) -> set[str]:
        with self._lock:
            rows = self.connection.execute("SELECT state_key FROM dismissed").fetchall()
        return {r["state_key"] for r in rows}

    def undismiss(self, key: str) -> bool:
        """Forget one dismissal. Returns True if there was one."""
        with self._lock:
            cursor = self.connection.execute("DELETE FROM dismissed WHERE state_key = ?", (key,))
            return cursor.rowcount > 0

    # ------------------------------------------------- the wishlist
    # Books you clicked "Add to wishlist" on - every row is one click; nothing adds a row on
    # its own. The Phase 3 watcher (watcher.py) moves rows along WISHLIST_TRANSITIONS.
    _WISHLIST_INSERT = (
        "INSERT OR IGNORE INTO wishlist (asin, title, authors, added_at, status, origin, series, "
        "sequence, hours, hours_source, replaces) VALUES (?,?,?,?,?,?,?,?,?,?,?)"
    )

    @staticmethod
    def _wishlist_params(item: dict, now: float) -> tuple:
        authors = [str(a) for a in (item.get("authors") or []) if str(a or "").strip()]
        try:
            hours = float(item.get("hours") or 0)
        except (TypeError, ValueError):
            hours = 0.0
        source = str(item.get("hours_source") or HOURS_UNKNOWN)
        if hours <= 0 or source not in HOURS_SOURCES:
            source = HOURS_UNKNOWN  # no number, or a source nobody defined: nothing to vouch for
        return (
            str(item["asin"]),
            str(item.get("title") or ""),
            json.dumps(authors),
            now,
            WISHLIST_WANTED,
            str(item.get("origin") or ""),
            str(item.get("series") or ""),
            str(item.get("sequence") or ""),
            hours,
            source,
            str(item.get("replaces") or ""),
        )

    @staticmethod
    def _wishlist_row(row) -> dict:
        try:
            authors = json.loads(row["authors"] or "[]")
        except ValueError:
            authors = []
        return {
            "asin": row["asin"],
            "title": row["title"] or "",
            "authors": authors if isinstance(authors, list) else [],
            "added_at": float(row["added_at"] or 0),
            "status": row["status"] or WISHLIST_WANTED,
            "origin": row["origin"] or "",
            "series": row["series"] or "",
            "sequence": row["sequence"] or "",
            "hours": float(row["hours"] or 0),
            "hours_source": row["hours_source"] if row["hours_source"] in HOURS_SOURCES else HOURS_UNKNOWN,
            "note": row["note"] or "",
            "checked_at": float(row["checked_at"] or 0),
            "updated_at": float(row["updated_at"] or 0),
            "misses": int(row["misses"] or 0),
            "tracker_tid": row["tracker_tid"] or "",
            "torrent_hash": row["torrent_hash"] or "",
            "search_title": row["search_title"] or "",
            "download_name": row["download_name"] or "",
            "replaces": row["replaces"] or "",
            "note_unit": row["note_unit"] or "",
        }

    def wishlist_add(self, item: dict) -> bool:
        """Add one book; True when it is new. Adding an ASIN that is already on the list
        changes nothing - not its added_at, not its status (idempotent)."""
        with self._lock:
            cursor = self.connection.execute(self._WISHLIST_INSERT, self._wishlist_params(item, time.time()))
        return cursor.rowcount > 0

    def wishlist_add_many(self, items: list[dict]) -> int:
        """Add several books all-or-nothing; returns how many were new."""
        now = time.time()
        added = 0
        with self._lock, self._txn():
            for item in items:
                cursor = self.connection.execute(self._WISHLIST_INSERT, self._wishlist_params(item, now))
                added += cursor.rowcount
        return added

    def wishlist_set_authors(self, asin: str, authors: list[str]) -> bool:
        """Give a row that has no author its catalogue authors (SEARCH-STRATEGY). Only ever fills an
        empty list - an author already on the row is never replaced - and touches nothing else: not the
        status, note, misses or updated_at. True when the row changed."""
        names = [str(a).strip() for a in (authors or []) if str(a or "").strip()]
        if not names:
            return False
        with self._lock:
            cursor = self.connection.execute(
                "UPDATE wishlist SET authors = ? WHERE asin = ? AND (authors IS NULL OR authors IN ('', '[]'))",
                (json.dumps(names), asin),
            )
        return cursor.rowcount > 0

    def wishlist_set_hours(self, asin: str, hours: float, source: str) -> bool:
        """Set a row's runtime and say where it came from: ``HOURS_USER`` for an edit by the owner,
        ``HOURS_CATALOG`` for a value the catalogue confirmed. Touches nothing else. A number that is
        not positive, or a source that is not one of HOURS_SOURCES, changes nothing. True when the row
        changed."""
        try:
            value = round(float(hours), 2)
        except (TypeError, ValueError):
            return False
        if value <= 0 or source not in HOURS_SOURCES:
            return False
        with self._lock:
            cursor = self.connection.execute(
                "UPDATE wishlist SET hours = ?, hours_source = ? WHERE asin = ?", (value, source, asin))
        return cursor.rowcount > 0

    def wishlist_confirm_hours(self, asin: str, hours: float) -> bool:
        """The catalogue confirmed ``hours``, the runtime read from this row before the lookup: its
        source becomes ``HOURS_CATALOG``. The number itself is not touched. Only a row that still holds
        exactly ``hours`` with source ``HOURS_UNKNOWN`` changes - an edit made while the catalogue was
        asked is not vouched for by an answer about the old number. True when the row changed."""
        try:
            value = float(hours)
        except (TypeError, ValueError):
            return False
        if value <= 0:
            return False
        with self._lock:
            cursor = self.connection.execute(
                "UPDATE wishlist SET hours_source = ? WHERE asin = ? AND hours = ? AND hours_source = ?",
                (HOURS_CATALOG, asin, value, HOURS_UNKNOWN))
        return cursor.rowcount > 0

    def wishlist_unconfirmed_hours(self) -> list[str]:
        """ASINs of the rows that carry a runtime of unknown origin, oldest first."""
        with self._lock:
            rows = self.connection.execute(
                "SELECT asin FROM wishlist WHERE hours > 0 AND hours_source = ? ORDER BY added_at, asin",
                (HOURS_UNKNOWN,)).fetchall()
        return [r["asin"] for r in rows]

    def wishlist_without_authors(self) -> list[str]:
        """ASINs of the rows that carry no author, oldest first."""
        with self._lock:
            rows = self.connection.execute(
                "SELECT asin FROM wishlist WHERE authors IS NULL OR authors IN ('', '[]') "
                "ORDER BY added_at, asin").fetchall()
        return [r["asin"] for r in rows]

    def wishlist_remove(self, asin: str) -> bool:
        with self._lock, self._txn():
            self._track_torrent_locked(asin)  # an unfinished download outlives its row
            cursor = self.connection.execute("DELETE FROM wishlist WHERE asin = ?", (asin,))
        return cursor.rowcount > 0

    def wishlist_get(self, asin: str) -> dict | None:
        with self._lock:
            row = self.connection.execute("SELECT * FROM wishlist WHERE asin = ?", (asin,)).fetchone()
        return self._wishlist_row(row) if row else None

    def wishlist_all(self) -> list[dict]:
        """Every row, newest first."""
        with self._lock:
            rows = self.connection.execute("SELECT * FROM wishlist ORDER BY added_at DESC, asin").fetchall()
        return [self._wishlist_row(r) for r in rows]

    def wishlist_replacing(self, paths) -> dict[str, dict]:
        """{library path: the wishlist job that replaces it} for these books only. Where two jobs name
        one path the older one wins, as a pass over wishlist_all() (newest first) always left it."""
        with self._lock:
            rows = self.connection.execute(
                "SELECT * FROM wishlist WHERE replaces != '' "
                "AND replaces IN (SELECT value FROM json_each(?)) ORDER BY added_at DESC, asin",
                (json.dumps(list(paths)),)).fetchall()
        return {job["replaces"]: job for job in (self._wishlist_row(r) for r in rows)}

    def wishlist_asins(self) -> set[str]:
        with self._lock:
            rows = self.connection.execute("SELECT asin FROM wishlist").fetchall()
        return {r["asin"] for r in rows}

    def wishlist_count(self) -> int:
        with self._lock:
            return int(self.connection.execute("SELECT COUNT(*) FROM wishlist").fetchone()[0])

    def wishlist_status_counts(self) -> dict[str, int]:
        with self._lock:
            rows = self.connection.execute("SELECT status, COUNT(*) n FROM wishlist GROUP BY status").fetchall()
        return {r["status"]: int(r["n"]) for r in rows}

    def wishlist_due(self, limit: int) -> list[dict]:
        """The "wanted" rows the watcher searches next: never-checked rows first, oldest added
        first; then the least recently checked. Ordering by the last check is what keeps a
        handful of books the tracker does not have from starving every row behind them."""
        with self._lock:
            rows = self.connection.execute(
                "SELECT * FROM wishlist WHERE status = ? "
                "AND asin NOT IN (SELECT asin FROM tracker_handoffs) "
                "ORDER BY checked_at ASC, added_at ASC, asin LIMIT ?",
                (WISHLIST_WANTED, max(0, int(limit))),
            ).fetchall()
        return [self._wishlist_row(r) for r in rows]

    def wishlist_parked_before(self, cutoff: float, limit: int) -> list[dict]:
        """The parked ("not_found" or "error") rows last checked before ``cutoff`` (epoch seconds),
        oldest check first: the rows the watcher's auto-retry puts back to "wanted". A row with a
        tracker handoff still open is never listed - its outcome is not settled - and neither is one an
        uncertain handoff parked for owner review (``handoff_review``): only an explicit Retry moves it."""
        marks = ",".join("?" for _ in WISHLIST_RETRYABLE)
        with self._lock:
            rows = self.connection.execute(
                f"SELECT * FROM wishlist WHERE status IN ({marks}) AND checked_at < ? "
                "AND handoff_review = 0 AND asin NOT IN (SELECT asin FROM tracker_handoffs) "
                "ORDER BY checked_at ASC, added_at ASC, asin LIMIT ?",
                (*sorted(WISHLIST_RETRYABLE), float(cutoff), max(0, int(limit))),
            ).fetchall()
        return [self._wishlist_row(r) for r in rows]

    def begin_tracker_handoff(self, asin: str, intent: dict) -> bool:
        with self._lock, self._txn():
            cursor = self.connection.execute(
                "INSERT OR IGNORE INTO tracker_handoffs (asin, added_at, payload) "
                "SELECT asin, added_at, ? FROM wishlist WHERE asin = ? AND status = ?",
                (json.dumps(intent), asin, WISHLIST_WANTED),
            )
            return cursor.rowcount == 1

    def tracker_handoffs(self) -> dict[str, dict]:
        with self._lock:
            rows = self.connection.execute("SELECT asin, payload FROM tracker_handoffs").fetchall()
        return {row["asin"]: json.loads(row["payload"]) for row in rows}

    def prepare_tracker_add(self, asin: str, intent: dict) -> None:
        with self._lock, self._txn():
            self.connection.execute(
                "UPDATE tracker_handoffs SET payload = ? WHERE asin = ?", (json.dumps(intent), asin)
            )

    def settle_tracker_handoff(self, asin: str, status: str | None, note: str = "", digest: str = "",
                               *, uncertain: bool = False) -> None:
        """Close one handoff. ``uncertain`` (2026-12-20-core-5): nobody knows whether the tracker took
        the credit the handoff asked for. That credit is counted as spent now - the ledger is the wedge
        budget, and an uncounted spend lets the watcher exceed it - and the row is held for owner
        review: auto-retry never takes it, only an explicit Retry or re-queue does."""
        with self._lock, self._txn():
            row = self.connection.execute("SELECT * FROM tracker_handoffs WHERE asin = ?", (asin,)).fetchone()
            if not row:
                return
            intent = json.loads(row["payload"])
            spent_at = intent.get("spent_at", 0)
            if uncertain and not spent_at and intent.get("use_credit"):
                spent_at = time.time()
            if spent_at:
                self.connection.execute(
                    "INSERT INTO credit_spends (tracker_tid, spent_at) VALUES (?, ?)",
                    (intent["tid"], spent_at),
                )
            # 2026-12-22-core-7: a failed handoff whose credit is on the ledger is held for review as
            # well - the credit is gone either way, and an unattended retry would spend another one.
            review = bool(uncertain) or (status == WISHLIST_ERROR and bool(spent_at))
            if status == WISHLIST_DOWNLOADING:
                # The client accepted it even if the wishlist row was removed during the handoff.
                self._record_snatch_hash_locked(digest)
            if status:
                now = time.time()
                moved = self.connection.execute(
                    "UPDATE wishlist SET status = ?, note = ?, tracker_tid = ?, torrent_hash = ?, "
                    "updated_at = ?, checked_at = ?, wedge_spent = ?, wedge_at = ?, handoff_review = ? "
                    "WHERE asin = ? AND added_at = ? AND status = ?",
                    (status, note, intent["tid"], digest, now, now, bool(spent_at), spent_at,
                     int(review), asin, row["added_at"], WISHLIST_WANTED),
                )
                if status == WISHLIST_DOWNLOADING and moved.rowcount == 0 and str(digest or "").strip():
                    # 2026-12-27-core-1: no row took the torrent - it is watched on its own until complete
                    self._put_meta({TRACKED_TORRENT_PREFIX + str(digest).strip().lower(): asin})
            self.connection.execute("DELETE FROM tracker_handoffs WHERE asin = ?", (asin,))

    def wishlist_set_status(
        self,
        asin: str,
        new: str,
        *,
        expect: str | None = None,
        note: str | None = None,
        tracker_tid: str | None = None,
        torrent_hash: str | None = None,
        checked: bool = False,
        download_name: str | None = None,
        review: bool = False,
    ) -> bool:
        """Move one row to ``new`` - only along WISHLIST_TRANSITIONS, and when ``expect`` is
        given only if the row is still in that state (a row removed or changed by a click
        while the watcher worked on it is left alone). ``download_name`` (AB-WISHLIST-HELD) is
        stored with the move, in the same transaction. ``review`` (2026-12-22-core-15) holds the
        row for owner review: auto-retry never takes it, only an explicit Retry clears it. True when
        the row moved."""
        if new not in WISHLIST_STATUSES:
            return False
        now = time.time()
        with self._lock, self._txn():
            row = self.connection.execute("SELECT status FROM wishlist WHERE asin = ?", (asin,)).fetchone()
            if row is None:
                return False
            current = row["status"] or WISHLIST_WANTED
            if expect is not None and current != expect:
                return False
            if not wishlist_transition_ok(current, new):
                return False
            if new not in WISHLIST_CLAIMING or torrent_hash is not None:
                # leaving downloading / downloaded, or taking another hash: the old torrent is watched
                keep = (torrent_hash or "") if new in WISHLIST_CLAIMING else ""
                self._track_torrent_locked(asin, keep=keep)
            sets = ["status = ?", "updated_at = ?"]
            params: list = [new, now]
            if new == WISHLIST_WANTED:
                sets.append("misses = 0")
                sets.append("handoff_review = 0")
            elif review:
                sets.append("handoff_review = 1")
            for column, value in (("note", note), ("tracker_tid", tracker_tid),
                                  ("torrent_hash", torrent_hash), ("download_name", download_name)):
                if value is not None:
                    sets.append(f"{column} = ?")
                    params.append(str(value))
            if checked:
                sets.append("checked_at = ?")
                params.append(now)
            self.connection.execute(f"UPDATE wishlist SET {', '.join(sets)} WHERE asin = ?", (*params, asin))
            if torrent_hash is not None:
                self._record_snatch_hash_locked(torrent_hash)
        return True

    def wedges_spent_since(self, when: float) -> int:
        """Freeleech credits the watcher has spent since ``when`` (epoch seconds), from the ledger
        (STATECFG-01: credit_spends, which outlives the wishlist rows)."""
        with self._lock:
            row = self.connection.execute(
                "SELECT COUNT(*) FROM credit_spends WHERE spent_at >= ?", (float(when),)
            ).fetchone()
        return int(row[0] or 0)

    def wedge_spend_times_since(self, when: float) -> list[float]:
        """2026-12-25-ux-11: when each credit counted by wedges_spent_since(``when``) was spent, oldest
        first - the rolling window frees one credit as each of these turns 24 hours old."""
        with self._lock:
            rows = self.connection.execute(
                "SELECT spent_at FROM credit_spends WHERE spent_at >= ? ORDER BY spent_at", (float(when),)
            ).fetchall()
        return [float(r[0]) for r in rows]

    def mark_wedge_spent(self, tid: str, at: float) -> None:
        """Record one credit spent on tracker torrent ``tid``: a ledger row, counted whatever happens
        to the wishlist row, plus the row's own marker (call after the row carries that tracker_tid)."""
        with self._lock, self._txn():
            self.connection.execute(
                "INSERT INTO credit_spends (tracker_tid, spent_at) VALUES (?, ?)", (str(tid), float(at))
            )
            self.connection.execute(
                "UPDATE wishlist SET wedge_spent = 1, wedge_at = ? WHERE tracker_tid = ?",
                (float(at), str(tid)),
            )

    def wishlist_set_note(self, asin: str, note: str, *, expect: str, unit: str = "",
                          reject_reason: str = "") -> bool:
        """AB-WISHLIST-HELD: replace a row's note and nothing else - not its status, its timestamps or
        its counters - and only while the row is still in ``expect``. ``unit`` (2026-12-27-core-10) is
        the state key of the unit the note reports, "" for none; it is stored with the note. A note and
        unit equal to the stored ones write nothing. True when either changed."""
        with self._lock, self._txn():
            cursor = self.connection.execute(
                "UPDATE wishlist SET note = ?, note_unit = ? WHERE asin = ? AND status = ? "
                "AND (note IS NOT ? OR note_unit IS NOT ?)",
                (str(note), str(unit), asin, expect, str(note), str(unit)))
            # Record a new hold only once. Polling an unchanged unit must respect Unblock.
            if cursor.rowcount and reject_reason:
                row = self.wishlist_get(asin)
                self.block_release(asin, row["tracker_tid"], row["torrent_hash"], row["download_name"],
                                   reject_reason, "held_edition")
        return cursor.rowcount > 0

    def _record_snatch_hash_locked(self, digest: str | None) -> None:
        """Remember a hash in the caller's transaction, once per torrent."""
        digest = str(digest or "").strip().lower()
        if digest:
            self.connection.execute(
                "INSERT OR IGNORE INTO snatch_hashes (torrent_hash) VALUES (?)", (digest,)
            )

    def wishlist_snatch_hashes(self) -> list[str]:
        """Info hashes of torrents the watcher added or adopted, including resolved wishlist rows."""
        with self._lock:
            rows = self.connection.execute("SELECT torrent_hash FROM snatch_hashes").fetchall()
        return [r[0] for r in rows]

    def block_release(self, asin, tracker_tid="", torrent_hash="", release_name="", reason="",
                      source="manual") -> bool:
        tid = str(tracker_tid or "").strip()
        digest = str(torrent_hash or "").strip().lower()
        if not asin or not (tid or digest):
            return False
        key = "tid:" + tid if tid else "hash:" + digest
        with self._lock:
            return self.connection.execute(
                "INSERT OR IGNORE INTO blocked_releases "
                "(asin, release_key, tracker_tid, torrent_hash, release_name, reason, source, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (asin, key, tid, digest, release_name, reason, source, time.time()),
            ).rowcount == 1

    def blocked_releases(self, asin) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.connection.execute(
                "SELECT * FROM blocked_releases WHERE asin = ? ORDER BY created_at", (asin,))]

    def all_blocked_releases(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.connection.execute(
                "SELECT * FROM blocked_releases ORDER BY created_at")]

    def unblock_release(self, asin, release_key) -> bool:
        with self._lock:
            return self.connection.execute(
                "DELETE FROM blocked_releases WHERE asin = ? AND release_key = ?", (asin, release_key)
            ).rowcount == 1

    def release_blocked(self, asin, tracker_tid="", torrent_hash="") -> bool:
        tid = str(tracker_tid or "").strip()
        digest = str(torrent_hash or "").strip().lower()
        return any((tid and tid == r["tracker_tid"]) or (digest and digest == r["torrent_hash"])
                   for r in self.blocked_releases(asin))

    def wishlist_candidates_put(self, asin, items):
        seen = time.time()
        with self._lock, self._txn():
            self.connection.execute("DELETE FROM wishlist_candidates WHERE asin = ?", (asin,))
            self.connection.executemany(
                "INSERT OR IGNORE INTO wishlist_candidates VALUES (?, ?, ?, ?)",
                [(asin, str(item["tid"]), json.dumps(dict(item, rank=i)), seen)
                 for i, item in enumerate(items[:12])],
            )

    def wishlist_candidates(self, asin) -> list[dict]:
        with self._lock:
            items = [json.loads(r[0]) for r in self.connection.execute(
                "SELECT payload FROM wishlist_candidates WHERE asin = ?", (asin,))]
        return sorted(items, key=lambda item: item.pop("rank"))

    def wishlist_record_check(self, asin: str, note: str, miss: bool) -> int | None:
        """A search that changed nothing about a "wanted" row: store when it was checked and
        what was decided. ``miss`` counts a search that found nothing (any other outcome
        resets the count). Returns the consecutive-miss count, or None when the row is gone or
        no longer "wanted"."""
        now = time.time()
        with self._lock, self._txn():
            row = self.connection.execute("SELECT status, misses FROM wishlist WHERE asin = ?", (asin,)).fetchone()
            if row is None or (row["status"] or WISHLIST_WANTED) != WISHLIST_WANTED:
                return None
            misses = int(row["misses"] or 0) + 1 if miss else 0
            self.connection.execute(
                "UPDATE wishlist SET note = ?, checked_at = ?, updated_at = ?, misses = ? WHERE asin = ?",
                (str(note), now, now, misses, asin),
            )
        return misses

    def wishlist_set_search_title(self, asin: str, title: str) -> dict | None:
        """Set (or, when ``title`` is blank, clear) the title the watcher searches for. The new
        title is always saved; the display title is never touched.

        Only a row where a search would actually run - "wanted", "not_found" or "error"
        (WISHLIST_SEARCHABLE) - goes back to "wanted" with the note, misses and checked_at
        cleared, so the next cycle searches it at once. A "downloading", "downloaded" or
        "in_library" row keeps its status, note, misses and checked_at: the book is already past
        searching, and putting it back to "wanted" would make the watcher grab a second torrent
        (orphaning the first) or re-download a book the user owns. ``wishlist_requeue`` is the
        explicit way to search for such a row again. Returns the row, or None when it is gone."""
        title = " ".join(str(title or "").split())
        now = time.time()
        with self._lock, self._txn():
            row = self.connection.execute("SELECT status FROM wishlist WHERE asin = ?", (asin,)).fetchone()
            if row is None:
                return None
            if (row["status"] or WISHLIST_WANTED) in WISHLIST_SEARCHABLE:
                self.connection.execute(
                    "UPDATE wishlist SET search_title = ?, status = ?, note = '', misses = 0, checked_at = 0, "
                    "updated_at = ? WHERE asin = ?",
                    (title or None, WISHLIST_WANTED, now, asin),
                )
            else:
                self.connection.execute(
                    "UPDATE wishlist SET search_title = ?, updated_at = ? WHERE asin = ?",
                    (title or None, now, asin),
                )
        return self.wishlist_get(asin)

    def wishlist_requeue(self, asin: str) -> bool:
        """Re-queue: a "downloading", "downloaded" or "in_library" row goes back to "wanted" (and to
        the front of the watcher's queue), so the watcher searches for it again. This is a
        deliberate override of WISHLIST_TRANSITIONS, for the one explicit click that asks for it.
        The torrent already in qBittorrent is NOT removed or stopped, and the row's tracker_tid /
        torrent_hash stay until a new grab replaces them. True when it moved."""
        now = time.time()
        with self._lock, self._txn():
            row = self.connection.execute("SELECT status FROM wishlist WHERE asin = ?", (asin,)).fetchone()
            if row is None or row["status"] not in WISHLIST_REQUEUEABLE:
                return False
            self._track_torrent_locked(asin)  # the torrent it leaves behind is still watched
            self.connection.execute(
                "UPDATE wishlist SET status = ?, misses = 0, checked_at = 0, handoff_review = 0, "
                "updated_at = ?, note = ? WHERE asin = ?",
                (WISHLIST_WANTED, now, f"re-queued ({time.strftime('%Y-%m-%d %H:%M', time.localtime(now))})", asin),
            )
        return True

    def wishlist_retry(self, asin: str) -> bool:
        """Retry: a "not_found" or "error" row goes back to "wanted" (and to the front of the
        watcher's queue). True when it moved."""
        now = time.time()
        with self._lock, self._txn():
            row = self.connection.execute("SELECT status FROM wishlist WHERE asin = ?", (asin,)).fetchone()
            if row is None or row["status"] not in WISHLIST_RETRYABLE:
                return False
            self.connection.execute(
                "UPDATE wishlist SET status = ?, misses = 0, checked_at = 0, handoff_review = 0, "
                "updated_at = ?, note = ? WHERE asin = ?",
                (WISHLIST_WANTED, now, f"retry requested ({time.strftime('%Y-%m-%d %H:%M', time.localtime(now))})",
                 asin),
            )
        return True

    def wishlist_redownload(self, asin: str, replaces: str = "") -> tuple[str, dict | None]:
        """P1-7: put one row back in the watcher's queue and confirm it, in ONE transaction.

        Returns ``(outcome, row)``; ``row`` is the stored row read back inside the same transaction
        (None unless the outcome is a confirmed pending row or a conflict):

        * ``"requeued"``  - a downloading / downloaded / in_library row moved to wanted
        * ``"retried"``   - a not_found / error row moved to wanted
        * ``"pending"``   - the row was already wanted; nothing changed
        * ``"removed"``   - there is no such row (removed by another click); nothing was created
        * ``"conflict"``  - the row is in a state this cannot move, or did not end up wanted

        Only ``requeued``, ``retried`` and ``pending`` mean the book is waiting for the watcher.

        P3-replace: ``replaces`` is the library row this job is a fresh copy of. It is written in the
        same transaction as the queue transition, so there is never a moment where the job exists
        without its link (the watcher would drop it as "already in the library") or the link exists
        without the job."""
        now = time.time()
        with self._lock, self._txn():
            row = self.connection.execute("SELECT status FROM wishlist WHERE asin = ?", (asin,)).fetchone()
            if row is None:
                return "removed", None
            current = row["status"] or WISHLIST_WANTED
            if replaces:
                self.connection.execute("UPDATE wishlist SET replaces = ? WHERE asin = ?", (replaces, asin))
            if current == WISHLIST_WANTED:
                outcome = "pending"
            elif current in WISHLIST_REQUEUEABLE or current in WISHLIST_RETRYABLE:
                requeue = current in WISHLIST_REQUEUEABLE
                stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(now))
                note = f"re-queued ({stamp})" if requeue else f"retry requested ({stamp})"
                self._track_torrent_locked(asin)  # the torrent it leaves behind is still watched
                moved = self.connection.execute(
                    "UPDATE wishlist SET status = ?, misses = 0, checked_at = 0, handoff_review = 0, "
                    "updated_at = ?, note = ? WHERE asin = ? AND status = ?",
                    (WISHLIST_WANTED, now, note, asin, current),
                )
                if moved.rowcount != 1:
                    return "conflict", None
                outcome = "requeued" if requeue else "retried"
            else:
                return "conflict", self._wishlist_row(
                    self.connection.execute("SELECT * FROM wishlist WHERE asin = ?", (asin,)).fetchone())
            fresh = self.connection.execute("SELECT * FROM wishlist WHERE asin = ?", (asin,)).fetchone()
            if fresh is None:
                return "removed", None
            stored = self._wishlist_row(fresh)
            if (stored.get("status") or WISHLIST_WANTED) != WISHLIST_WANTED:
                return "conflict", stored
            return outcome, stored

    # ------------------------------------------------- books a Discover page showed
    def catalog_seen_put(self, products: list[dict]) -> None:
        """Remember catalog results (search, recommendations) by ASIN. This is what lets the
        cover proxy fetch their art - only for ASINs a page really showed - and what a "Get
        this" click takes its metadata from. Old rows age out unless they are wishlisted."""
        now = time.time()
        rows = [
            (str(p["asin"]), str(p.get("image") or ""), json.dumps(p), now)
            for p in products
            if p.get("asin")
        ]
        with self._lock, self._txn():
            self.connection.executemany(
                "INSERT INTO catalog_seen (asin, image, payload, seen_at) VALUES (?,?,?,?) "
                "ON CONFLICT(asin) DO UPDATE SET image=excluded.image, payload=excluded.payload, "
                "seen_at=excluded.seen_at",
                rows,
            )
            self.connection.execute(
                "DELETE FROM catalog_seen WHERE seen_at < ? AND asin NOT IN (SELECT asin FROM wishlist)",
                (now - CATALOG_SEEN_TTL_SECONDS,),
            )

    def catalog_seen(self, asin: str) -> dict | None:
        found = self.catalog_seen_record(asin)
        return found[0] if found else None

    def catalog_seen_record(self, asin: str) -> tuple[dict, float] | None:
        """(stored result, when it was seen) for an ASIN, or None. A row past its TTL reads as absent -
        the same rule ``catalog_seen_put``'s prune applies (a wishlisted row is kept) - so an old result
        never outlives its expiry just because no newer search happened to run the prune."""
        if not asin:
            return None
        with self._lock:
            row = self.connection.execute(
                "SELECT payload, seen_at FROM catalog_seen WHERE asin = ? "
                "AND (seen_at >= ? OR asin IN (SELECT asin FROM wishlist))",
                (asin, time.time() - CATALOG_SEEN_TTL_SECONDS),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["payload"] or "{}")
        except ValueError:
            return None
        return (data, float(row["seen_at"] or 0)) if isinstance(data, dict) else None

    def library_asins(self) -> set[str]:
        """Every ASIN a library book is matched or pinned to (two queries, one lock hold)."""
        found: set[str] = set()
        with self._lock:
            for sql in (
                "SELECT asin AS a FROM units WHERE asin != ''",
                "SELECT asin_override AS a FROM units WHERE asin_override != ''",
            ):
                found.update(r["a"] for r in self.connection.execute(sql).fetchall() if r["a"])
        return found

    def cover_keep_asins(self) -> set[str]:
        """Every ASIN whose cached cover must survive a prune: the library's (matched or pinned),
        and anything a Discover page, a series listing or the wishlist still refers to."""
        keep: set[str] = set()
        with self._lock:
            for sql in (
                "SELECT asin AS a FROM units WHERE asin != ''",
                "SELECT asin_override AS a FROM units WHERE asin_override != ''",
                "SELECT asin AS a FROM catalog_seen",
                "SELECT asin AS a FROM series_asins",
                "SELECT asin AS a FROM wishlist",
            ):
                keep.update(r["a"] for r in self.connection.execute(sql).fetchall() if r["a"])
        return keep

    def catalog_seen_image(self, asin: str) -> str | None:
        """The catalog image URL for an ASIN a Discover page showed; None when it showed none."""
        if not asin:
            return None
        with self._lock:
            row = self.connection.execute("SELECT image FROM catalog_seen WHERE asin = ?", (asin,)).fetchone()
        return (row["image"] or "") if row else None

    # ------------------------------------------------- stored Discover results (For you)
    def discover_cache_put(self, key: str, payload: dict) -> float:
        """Store one computed result with the time it was fetched; returns that time."""
        now = time.time()
        with self._lock:
            self.connection.execute(
                "INSERT INTO discover_cache (key, fetched_at, payload) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET fetched_at=excluded.fetched_at, payload=excluded.payload",
                (key, now, json.dumps(payload or {})),
            )
        return now

    def discover_cache_get(self, key: str) -> dict | None:
        """{"fetched_at", "payload"} or None when nothing was stored yet."""
        with self._lock:
            row = self.connection.execute(
                "SELECT fetched_at, payload FROM discover_cache WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(row["payload"] or "{}")
        except ValueError:
            payload = {}
        return {"fetched_at": float(row["fetched_at"] or 0), "payload": payload if isinstance(payload, dict) else {}}

    # ------------------------------------------------- the account
    def get_credentials(self) -> Credentials | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT username, password_hash, salt, algo, iterations, created_at, updated_at, version "
                "FROM credentials WHERE id = 1"
            ).fetchone()
        if row is None:
            return None
        return Credentials(**{k: row[k] for k in row.keys()})

    def has_credentials(self) -> bool:
        with self._lock:
            return self.connection.execute("SELECT 1 FROM credentials WHERE id = 1").fetchone() is not None

    def credentials_version(self) -> int:
        """0 while there is no account."""
        with self._lock:
            row = self.connection.execute("SELECT version FROM credentials WHERE id = 1").fetchone()
        return int(row["version"]) if row else 0

    def create_credentials(self, username: str, hashed) -> int:
        """First setup: create THE account. Returns its version (1), or 0 when an account
        already exists - the single INSERT is what makes a racing second setup lose."""
        now = time.time()
        with self._lock:
            try:
                self.connection.execute(
                    "INSERT INTO credentials (id, username, password_hash, salt, algo, iterations, "
                    "created_at, updated_at, version) VALUES (1,?,?,?,?,?,?,?,1)",
                    (username, hashed.digest, hashed.salt, hashed.algo, int(hashed.iterations), now, now),
                )
            except sqlite3.IntegrityError:
                return 0
        return 1

    def set_credentials(self, username: str, hashed) -> int:
        """Create or replace the account (Settings with the legacy token, reset-password).
        Returns the new version, always above any version a session could hold."""
        now = time.time()
        with self._lock, self._txn():
            self.connection.execute(
                "INSERT INTO credentials (id, username, password_hash, salt, algo, iterations, "
                "created_at, updated_at, version) VALUES (1,?,?,?,?,?,?,?,1) "
                "ON CONFLICT(id) DO UPDATE SET username=excluded.username, "
                "password_hash=excluded.password_hash, salt=excluded.salt, algo=excluded.algo, "
                "iterations=excluded.iterations, updated_at=excluded.updated_at, "
                "version=credentials.version + 1",
                (username, hashed.digest, hashed.salt, hashed.algo, int(hashed.iterations), now, now),
            )
            return int(self.connection.execute("SELECT version FROM credentials WHERE id = 1").fetchone()[0])

    def set_password(self, hashed, expected_version: int) -> int:
        """A new password for the existing account, but only while it is still at
        ``expected_version`` - the version the caller verified the old password against.
        Returns the new version (0: no account, or it changed since it was verified)."""
        with self._lock, self._txn():
            cursor = self.connection.execute(
                "UPDATE credentials SET password_hash=?, salt=?, algo=?, iterations=?, updated_at=?, "
                "version = version + 1 WHERE id = 1 AND version = ?",
                (hashed.digest, hashed.salt, hashed.algo, int(hashed.iterations), time.time(),
                 int(expected_version)),
            )
            if cursor.rowcount == 0:
                return 0
            return int(self.connection.execute("SELECT version FROM credentials WHERE id = 1").fetchone()[0])

    def set_username(self, username: str, expected_version: int) -> int:
        """Rename the existing account, but only while it is still at ``expected_version``.
        Returns the new version (0: no account, or it changed since it was verified)."""
        with self._lock, self._txn():
            cursor = self.connection.execute(
                "UPDATE credentials SET username=?, updated_at=?, version = version + 1 "
                "WHERE id = 1 AND version = ?",
                (username, time.time(), int(expected_version)),
            )
            if cursor.rowcount == 0:
                return 0
            return int(self.connection.execute("SELECT version FROM credentials WHERE id = 1").fetchone()[0])

    # ------------------------------------------------- API credentials (P6)
    # Only a salted hash of the secret is stored. Authorisation is read from this table on every
    # request (nothing is cached around it), so deleting a row ends that credential at once.
    _API_KEY_COLUMNS = ("id, key_id, label, scope, secret_hash, salt, algo, iterations, created_at, "
                        "last_used_at")

    def create_api_key(self, key_id: str, label: str, scope: str, hashed, limit: int = 0) -> ApiKey | None:
        """Store a new credential. None when ``limit`` (if set) credentials already exist."""
        now = time.time()
        with self._lock, self._txn():
            if limit and self.connection.execute("SELECT COUNT(*) FROM api_keys").fetchone()[0] >= limit:
                return None
            self.connection.execute(
                "INSERT INTO api_keys (key_id, label, scope, secret_hash, salt, algo, iterations, "
                "created_at) VALUES (?,?,?,?,?,?,?,?)",
                (key_id, label, scope, hashed.digest, hashed.salt, hashed.algo, int(hashed.iterations), now),
            )
            row = self.connection.execute(
                f"SELECT {self._API_KEY_COLUMNS} FROM api_keys WHERE key_id = ?", (key_id,)
            ).fetchone()
        return ApiKey(**{k: row[k] for k in row.keys()})

    def get_api_key(self, key_id: str) -> ApiKey | None:
        with self._lock:
            row = self.connection.execute(
                f"SELECT {self._API_KEY_COLUMNS} FROM api_keys WHERE key_id = ?", (key_id,)
            ).fetchone()
        return ApiKey(**{k: row[k] for k in row.keys()}) if row else None

    def list_api_keys(self) -> list[ApiKey]:
        with self._lock:
            rows = self.connection.execute(
                f"SELECT {self._API_KEY_COLUMNS} FROM api_keys ORDER BY created_at, id"
            ).fetchall()
        return [ApiKey(**{k: r[k] for k in r.keys()}) for r in rows]

    def revoke_api_key(self, key_id: str) -> bool:
        """Delete one credential. False when there was none by that id."""
        with self._lock, self._txn():
            return self.connection.execute("DELETE FROM api_keys WHERE key_id = ?", (key_id,)).rowcount > 0

    def touch_api_key(self, key_id: str, now: float, min_gap: float = 60.0) -> None:
        """Record a use. At most one write per ``min_gap`` seconds per credential, so a script
        that polls every few seconds does not turn into a database write per request."""
        with self._lock:
            self.connection.execute(
                "UPDATE api_keys SET last_used_at = ? WHERE key_id = ? AND (last_used_at IS NULL OR "
                "last_used_at <= ?)",
                (now, key_id, now - min_gap),
            )

    # ------------------------------------------------- sign-in sessions
    # Only a SHA-256 of the session id is stored, never the id (the cookie value) itself.
    def load_sessions(self, now: float) -> list[tuple[str, float, int]]:
        """Prune expired rows, then return (sid_hash, expires_at, version), oldest first."""
        with self._lock:
            self.connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            rows = self.connection.execute(
                "SELECT sid_hash, expires_at, version FROM sessions ORDER BY created_at, expires_at"
            ).fetchall()
        return [(r["sid_hash"], float(r["expires_at"]), int(r["version"])) for r in rows]

    def put_session(self, sid_hash: str, expires_at: float, version: int, now: float) -> None:
        with self._lock:
            self.connection.execute(
                "INSERT OR REPLACE INTO sessions (sid_hash, expires_at, version, created_at) VALUES (?,?,?,?)",
                (sid_hash, float(expires_at), int(version), float(now)),
            )

    def delete_sessions(self, sid_hashes) -> None:
        with self._lock, self._txn():
            for h in sid_hashes:
                self.connection.execute("DELETE FROM sessions WHERE sid_hash = ?", (h,))

    def keep_only_session(self, sid_hash: str, version: int) -> None:
        """A credential change: every row goes except ``sid_hash``, which moves to ``version``
        (an empty hash keeps nothing)."""
        with self._lock, self._txn():
            self.connection.execute("DELETE FROM sessions WHERE sid_hash != ?", (sid_hash,))
            self.connection.execute(
                "UPDATE sessions SET version = ? WHERE sid_hash = ?", (int(version), sid_hash)
            )

    def clear_sessions(self) -> None:
        with self._lock:
            self.connection.execute("DELETE FROM sessions")

    def heartbeat(self) -> None:
        self.set_meta("heartbeat", time.time())

    def heartbeat_age(self) -> float:
        beat = self.get_meta("heartbeat")
        return float("inf") if not beat else time.time() - beat

    def close(self) -> None:
        self.connection.close()
        claim = getattr(self, "_restore_claim", None)
        if claim is not None:
            os.close(claim)
            self._restore_claim = None

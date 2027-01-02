"""Private, verified copies of the state database."""
import fcntl
import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import tempfile
import threading
import time
from contextlib import closing, contextmanager, suppress
from pathlib import Path

from .config import CONFIG, effective_val
from .state import SCHEMA_GENERATION, WriterBusy

PENDING_NAME = "audiobind.db.restore-pending"
PENDING_META = PENDING_NAME + ".json"
RESTORE_EXPIRY_DAYS = 7
_NAME = re.compile(r"audiobind-[0-9]{8}-[0-9]{6}\.db")
BACKUP_DIR_NAME = "backups"
_lock = threading.RLock()


def backup_dir() -> Path:
    return CONFIG.state_dir / BACKUP_DIR_NAME


def list_snapshots() -> list[dict]:
    files = []
    try:
        for path in backup_dir().iterdir():
            if not _NAME.fullmatch(path.name):
                continue
            with suppress(OSError):
                if path.is_file() and not path.is_symlink():
                    info = path.stat()
                    files.append(dict(name=path.name, size=info.st_size, mtime=info.st_mtime))
    except OSError:
        pass
    return sorted(files, key=lambda item: (item["mtime"], item["name"]), reverse=True)


def _error(exc):
    return " ".join(str(exc).splitlines()) or type(exc).__name__


def verify_snapshot(path) -> tuple[bool, str]:
    try:
        path = Path(path)
        if path.stat().st_size == 0:
            return False, "The snapshot is empty."
        uri = path.absolute().as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            for check in ("integrity_check", "quick_check"):
                if db.execute(f"PRAGMA {check}").fetchall() != [("ok",)]:
                    return False, "The snapshot failed verification."
        return True, "ok"
    except Exception as exc:
        return False, _error(exc)


def snapshot(reason="scheduled", *, state_dir=None) -> dict:
    with _lock:
        temp = None
        try:
            root = state_dir or CONFIG.state_dir
            directory = root / BACKUP_DIR_NAME
            pattern = ("audiobind.db.pre-restore-%Y%m%d-%H%M%S" if reason == "pre-restore"
                       else "audiobind-%Y%m%d-%H%M%S.db")
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            directory.chmod(0o700)
            # Two button presses in one second must not overwrite an earlier copy.
            at = time.time()
            for attempt in range(2):
                name = time.strftime(pattern, time.gmtime(at))
                final = directory / name
                if not final.exists():
                    break
                if attempt:
                    raise FileExistsError("A snapshot already exists for this second.")
                time.sleep(int(at) + 1 - at)
                at = time.time()
            candidate = directory / (".tmp-" + name)
            candidate.touch(mode=0o600, exist_ok=False)
            temp = candidate
            uri = (root / "audiobind.db").absolute().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as source, closing(sqlite3.connect(temp)) as dest:
                source.backup(dest)
            temp.chmod(0o600)
            ok, message = verify_snapshot(temp)
            if not ok:
                raise ValueError(message)
            size = temp.stat().st_size
            os.replace(temp, final)
            return dict(ok=True, file=name, size=size, at=at)
        except Exception as exc:
            if temp is not None:
                with suppress(OSError):
                    temp.unlink(missing_ok=True)
            return dict(ok=False, error=_error(exc))


def prune(keep: int) -> int:
    removed = 0
    with _lock:
        for item in reversed(list_snapshots()[max(1, keep):]):
            (backup_dir() / item["name"]).unlink()
            removed += 1
    return removed


def due(state, now=None) -> bool:
    last = state.get_meta("backup_last")
    return not last or (time.time() if now is None else now) - last["at"] >= 86400


def run_now(state, reason="manual") -> dict:
    with _lock:
        result = snapshot(reason)
        try:
            if result["ok"]:
                last = {key: result[key] for key in ("at", "file", "size")}
                state.set_meta_many({"backup_last": last, "backup_last_error": None})
                prune(effective_val("backup_keep"))
                return result
        except Exception as exc:
            result = dict(ok=False, error="Snapshot saved. Cleanup or status update failed. " + _error(exc))
        state.set_meta("backup_last_error", dict(at=time.time(), error=result["error"]))
        return result


def maybe_run(state, now=None) -> dict | None:
    with _lock:
        if effective_val("backup_enabled") != "on" or not due(state, now):
            return None
        return run_now(state, "scheduled")


def check_restorable(path) -> str:
    path = Path(path)
    if path.name != PENDING_NAME and not _NAME.fullmatch(path.name):
        return "Invalid snapshot name."
    try:
        if path.is_symlink() or not path.is_file():
            return "Expected a regular snapshot file."
        for suffix in ("-wal", "-shm"):
            with suppress(FileNotFoundError):
                if Path(str(path) + suffix).stat().st_size:
                    return "Snapshot has SQLite sidecars."
        ok, reason = verify_snapshot(path)
        if not ok:
            return reason
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if not {("units",), ("meta",)}.issubset(tables):
                return "Missing Audiobind tables."
            row = db.execute("SELECT value FROM meta WHERE key='schema_generation'").fetchone()
            generation = json.loads(row[0]) if row else 0
            if type(generation) is not int or generation < 0:
                return "Invalid schema generation."
            if generation > SCHEMA_GENERATION:
                return "Snapshot was made by a newer version of Audiobind."
        return ""
    except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
        return _error(exc)


def _pending(root):
    try:
        info = json.loads((root / PENDING_META).read_text())
        if (not isinstance(info, dict) or not _NAME.fullmatch(info["source_name"])
                or not all(math.isfinite(info[k]) for k in ("staged_at", "expires_at"))
                or not re.fullmatch("[0-9a-f]{64}", info["sha256"])
                or (root / PENDING_NAME).stat().st_size != info["size"]):
            return None
        return info
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return None


def pending_restore() -> dict | None:
    with _lock:
        return _pending(CONFIG.state_dir)


def _digest(source, dest=None):
    digest = hashlib.sha256()
    while chunk := source.read(1024 * 1024):
        digest.update(chunk)
        if dest is not None:
            dest.write(chunk)
    return digest.hexdigest()


def stage_restore(state, name) -> dict:
    root = CONFIG.state_dir
    with _lock:
        if (not isinstance(name, str) or not _NAME.fullmatch(name) or backup_dir().is_symlink()
                or name not in {item["name"] for item in list_snapshots()}):
            return dict(ok=False, error="Unknown snapshot. Refresh Settings and choose a listed copy.")
        path = backup_dir() / name
        reason = check_restorable(path)
        if reason:
            return dict(ok=False, error=reason + " Choose another snapshot.")
        try:
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                copy = Path(tmp) / PENDING_NAME
                with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as source, \
                        copy.open("xb") as dest:
                    os.fchmod(dest.fileno(), 0o600)
                    digest = _digest(source, dest)
                    dest.flush()
                    os.fsync(dest.fileno())
                now = time.time()
                info = dict(source_name=name, staged_at=now, expires_at=now + RESTORE_EXPIRY_DAYS * 86400,
                            size=copy.stat().st_size, sha256=digest)
                meta = Path(tmp) / PENDING_META
                with meta.open("x") as handle:
                    os.fchmod(handle.fileno(), 0o600)
                    json.dump(info, handle)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(copy, root / PENDING_NAME)
                os.replace(meta, root / PENDING_META)
            return dict(ok=True, pending=info)
        except OSError as exc:
            return dict(ok=False, error=_error(exc) + ". Check state storage and refresh Settings.")


def _discard(root):
    for name in (PENDING_NAME, PENDING_META):
        (root / name).unlink(missing_ok=True)


def cancel_pending() -> bool:
    with _lock:
        try:
            _discard(CONFIG.state_dir)
            return True
        except OSError:
            return False


@contextmanager
def _state_dir_claim(state_dir: Path):
    """Exclusive claim on the state directory: the same inode a live State holds shared."""
    handle = os.open(state_dir, os.O_RDONLY)
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise WriterBusy() from exc
        yield
    finally:
        os.close(handle)


def apply_pending_restore(state_dir: Path) -> dict | None:
    if not state_dir.exists():
        return None
    try:
        with _lock, _state_dir_claim(state_dir):
            return _apply(state_dir)
    except WriterBusy:
        # Another process (typically the daemon) still owns a connection.
        return None


def _apply(root):
    live = root / "audiobind.db"
    old = root / "audiobind.db.pre-restore-tmp"
    pending = root / PENDING_NAME
    # Recover a crash between renames before State can create an empty database.
    if old.exists() and not live.exists():
        os.replace(old, live)
    if not pending.exists() and not (root / PENDING_META).exists():
        return None
    info = _pending(root)
    try:
        if info and not pending.is_symlink():
            with pending.open("rb") as source:
                if _digest(source) != info["sha256"]:
                    info = None
        else:
            info = None
    except OSError:
        info = None
    if not info:
        _discard(root)
        return dict(ok=False, skipped="the staged restore was incomplete")
    if info["expires_at"] <= time.time():
        _discard(root)
        return dict(ok=False, skipped="expired")
    reason = check_restorable(pending)
    if reason:
        _discard(root)
        return dict(ok=False, error=reason + " Choose another snapshot.")
    try:
        saved = snapshot("pre-restore", state_dir=root)
        if not saved["ok"]:
            raise OSError(saved["error"])
        # Rollback needs the committed WAL rows in the original main file, too.
        with closing(sqlite3.connect(live)) as db:
            if db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                raise OSError("Live database is busy")
        for suffix in ("-wal", "-shm"):
            Path(str(live) + suffix).unlink(missing_ok=True)
        os.replace(live, old)
        try:
            os.replace(pending, live)
        except OSError:
            os.replace(old, live)
            raise
    except (OSError, sqlite3.Error) as exc:
        if not live.exists() and old.exists():
            raise  # Never initialize a blank database if rollback itself failed.
        return dict(ok=False, error=_error(exc) + ". Check storage, then restart or cancel the restore.")
    for path in (old, root / PENDING_META):
        with suppress(OSError):
            path.unlink(missing_ok=True)
    return dict(ok=True, file=info["source_name"], pre_restore=saved["file"], at=time.time())


def record_result(state, result):
    if result is not None:
        state.set_meta("restore_last", result)
        logger = logging.getLogger("audiobind")
        logger.log(logging.INFO if result["ok"] else logging.ERROR, "Database restore: %s", result)

"""Private, verified copies of the state database."""
import os
import re
import sqlite3
import threading
import time
from contextlib import closing, suppress
from pathlib import Path

from .config import CONFIG, effective_val

BACKUP_DIR_NAME = "backups"
_lock = threading.RLock()


def backup_dir() -> Path:
    return CONFIG.state_dir / BACKUP_DIR_NAME


def list_snapshots() -> list[dict]:
    files = []
    try:
        for path in backup_dir().iterdir():
            if not re.fullmatch(r"audiobind-[0-9]{8}-[0-9]{6}\.db", path.name):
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


def snapshot(reason="scheduled") -> dict:
    with _lock:
        temp = None
        try:
            directory = backup_dir()
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            directory.chmod(0o700)
            # Two button presses in one second must not overwrite an earlier copy.
            at = time.time()
            for attempt in range(2):
                name = time.strftime("audiobind-%Y%m%d-%H%M%S.db", time.gmtime(at))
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
            uri = (CONFIG.state_dir / "audiobind.db").absolute().as_uri() + "?mode=ro"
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

"""Recoverable deletes. Only complete, verified entries are available for restore."""
import errno
import json
import logging
import os
import re
import secrets
import shutil
import stat
import tempfile
import threading
import time
from pathlib import Path

from .config import CONFIG, effective_val

TRASH_DIR_NAME = "trash"
log = logging.getLogger("audiobind")
_lock = threading.RLock()
_warned = set()


def trash_root() -> Path:
    default = Path(CONFIG.state_dir) / TRASH_DIR_NAME
    root = Path(os.getenv("TRASH_DIR") or default).resolve()
    roots = (Path(CONFIG.library_root).resolve(), Path(CONFIG.output_root).resolve())
    for base in roots:
        if root.is_relative_to(base):
            if root not in _warned:
                log.warning("Ignoring unsafe Trash location %s. Using %s", root, default)
                _warned.add(root)
            if any(default.resolve().is_relative_to(path) for path in roots):
                raise ValueError("Choose a Trash directory outside the source and output roots")
            return default.resolve()
    return root


def _sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(folder, data):
    tmp = folder / "manifest.tmp"
    with tmp.open("x") as stream:
        json.dump(data, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, folder / "manifest.json")
    _sync(folder)


def _folder(key):
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", key):
        raise ValueError("Invalid Trash ID")
    folder = trash_root() / key
    if folder.is_symlink():
        raise ValueError("Invalid Trash folder")
    return folder


def _read(folder):
    path = folder / "manifest.json"
    if path.is_symlink():
        raise ValueError("Invalid manifest link")
    data = json.loads(path.read_text())
    if data["id"] != folder.name or data["state"] not in ("ready", "staging", "interrupted"):
        raise ValueError("Invalid manifest")
    for key in ("created_at", "expires_at"):
        if not isinstance(data[key], (float, int)):
            raise ValueError("Invalid Trash timestamp")
        time.gmtime(data[key])
    for target in data["targets"]:
        for item in target["files"]:
            int(item["size"])
    return data


def list_entries() -> list[dict]:
    entries = []
    try:
        for folder in trash_root().iterdir():
            try:
                entries.append(_read(_folder(folder.name)))
            except Exception as exc:
                log.warning("Skipping unreadable Trash entry %s: %s", folder, exc)
        entries.sort(key=lambda item: item["created_at"], reverse=True)
    except FileNotFoundError:
        pass
    except Exception:
        log.exception("Cannot list Trash")
    return entries


def _files(path):
    """Inventory links themselves. Never follow a cover link or silently skip an unreadable tree."""
    result = []

    def visit(node):
        info = node.lstat()
        if stat.S_ISDIR(info.st_mode):
            for child in sorted(node.iterdir()):
                visit(child)
        elif stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
            result.append(dict(name=str(node.relative_to(path)) if node != path else path.name,
                               size=info.st_size))
        else:
            raise ValueError("Unexpected special file")

    visit(path)
    return result


def _copy(src, dst):
    if src.is_symlink():
        dst.symlink_to(os.readlink(src))
    elif src.is_dir():
        dst.mkdir()
        for child in src.iterdir():
            _copy(child, dst / child.name)
        shutil.copystat(src, dst)
        _sync(dst)
    else:
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as reader, dst.open("xb") as writer:
            shutil.copyfileobj(reader, writer)
            writer.flush()
            os.fsync(writer.fileno())
        shutil.copystat(src, dst)


def _remove(path):
    if path.is_symlink() or not path.is_dir():
        path.unlink()
    else:
        shutil.rmtree(path)


def _transfer(src, dst, *, restoring=False):
    if os.path.lexists(dst):
        raise ValueError(f"Move {dst} first, it is occupied")
    try:
        if restoring and (src.is_symlink() or not src.is_dir()):
            # The link fails atomically if a loose file arrived since the occupancy check.
            os.link(src, dst, follow_symlinks=False)
            return "copy"  # keep the payload until all destinations verify
        os.rename(src, dst)
        return "rename"
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    # Copy privately. Never clean up a destination another writer created.
    with tempfile.TemporaryDirectory(dir=dst.parent, prefix=".audiobind-copy-") as tmp:
        pending = Path(tmp) / dst.name
        _copy(src, pending)
        if os.path.lexists(dst):
            raise ValueError(f"Move {dst} first, it is occupied")
        if pending.is_symlink() or not pending.is_dir():
            os.link(pending, dst, follow_symlinks=False)
        else:
            os.replace(pending, dst)
    return "copy"


def _undo(payload, staged):
    """Rebuild missing children too if a cross-device unlink stopped part way."""
    if not os.path.lexists(staged):
        if _transfer(payload, staged) == "copy":
            _remove(payload)
    elif not staged.is_symlink() and staged.is_dir() and not payload.is_symlink():
        for child in payload.iterdir():
            _undo(child, staged / child.name)


def _destination(target):
    original = Path(target["original"])
    base = {"source": CONFIG.library_root, "output": CONFIG.output_root}[target["kind"]]
    root = Path(base).resolve()
    if (not original.is_absolute() or ".." in original.parts or not original.parent.is_relative_to(root)
            or original.parent.resolve() != original.parent):
        raise ValueError("Check the configured roots. Destination is outside its original root")
    return original


def _payload(folder, target, index):
    directory = folder / f"payload/{index}"
    if target["payload"] != f"payload/{index}" or directory.resolve() != directory:
        raise ValueError("Unsafe payload directory")
    return directory / _destination(target).name


def stage(state, unit, targets, *, days=None) -> dict:
    """Targets are (kind, original, hidden path, verified removal callback) tuples."""
    with _lock:
        moved = []
        try:
            created = int(time.time())
            if days is None:
                days = effective_val("trash_retention_days")
            key = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(created)) + "-" + secrets.token_hex(5)
            folder = _folder(key)
            folder.mkdir(parents=True, mode=0o700)
            _sync(folder.parent)
            items = []
            for index, (kind, original, hidden, _) in enumerate(targets):
                files = _files(hidden)
                if hidden.is_symlink() or not hidden.is_dir():
                    files[0]["name"] = original.name
                item = dict(kind=kind, original=str(original), staged=str(hidden),
                            payload=f"payload/{index}", files=files, mode="rename")
                _payload(folder, item, index).parent.mkdir(parents=True)
                items.append(item)
            data = dict(id=key, title=unit.title or unit.path, asin=unit.asin, rel_path=unit.path,
                        created_at=created, expires_at=created + days * 86400,
                        state="staging", targets=items)
            _sync(folder / "payload")
            _write(folder, data)
            for index, (_, _, hidden, remove) in enumerate(targets):
                item = items[index]
                dest = _payload(folder, item, index)
                item["mode"] = _transfer(hidden, dest)
                moved.append((dest, hidden))
                if _files(dest) != item["files"]:
                    raise ValueError("Trash verification failed")
                _sync(dest.parent)
                if item["mode"] == "copy":
                    remove()
                _sync(hidden.parent)
            data["state"] = "ready"
            _write(folder, data)
            return dict(ok=True, id=key)
        except Exception:
            log.exception("Could not stage Trash entry")
            for dest, hidden in reversed(moved):
                try:
                    _undo(dest, hidden)
                except Exception:
                    log.exception("Check stranded Trash payload %s", dest)
            return dict(ok=False, error="Check Trash space and permissions, then retry deletion.")


def restore(entry_id) -> dict:
    with _lock:
        moved = []
        try:
            folder = _folder(entry_id)
            data = _read(folder)
            if data["state"] != "ready" or data["expires_at"] <= time.time():
                raise ValueError("Entry expired or interrupted. Check your backups")
            plan = []
            for index, item in enumerate(data["targets"]):
                dest = _destination(item)
                src = _payload(folder, item, index)
                if os.path.lexists(dest):
                    raise ValueError(f"Move {dest} first, it is occupied")
                if _files(src) != item["files"]:
                    raise ValueError("Check the damaged Trash payload")
                plan.append((src, dest, item))
            for src, dest, item in plan:
                dest.parent.mkdir(parents=True, exist_ok=True)
                mode = _transfer(src, dest, restoring=True)
                moved.append((src, dest, mode))
                if _files(dest) != item["files"]:
                    raise ValueError("Restore verification failed")
                _sync(dest.parent)
        except Exception as exc:
            for src, dest, mode in reversed(moved):
                try:
                    if mode == "copy":
                        _remove(dest)
                    else:
                        _undo(dest, src)
                except Exception:
                    log.exception("Check incomplete restore at %s", dest)
            log.warning("Trash restore failed: %s", exc)
            detail = str(exc) if isinstance(exc, ValueError) else "Restore failed"
            return dict(ok=False, error=f"{detail}. Check paths and permissions before retrying.")
        result = purge(entry_id)
        if not result["ok"]:
            log.warning("Restored %s but could not clean up Trash", entry_id)
        return dict(ok=True)


def purge(entry_id) -> dict:
    with _lock:
        try:
            folder = _folder(entry_id)
            _read(folder)
            shutil.rmtree(folder)
            return dict(ok=True)
        except Exception as exc:
            log.warning("Trash purge failed: %s", exc)
            return dict(ok=False, error="Check Trash permissions and retry.")


def purge_expired(now=None) -> int:
    now = time.time() if now is None else now
    count = 0
    with _lock:
        for entry in list_entries():
            if entry["state"] != "staging" and entry["expires_at"] <= now:
                result = purge(entry["id"])
                if result["ok"]:
                    count += 1
                else:
                    log.warning("Trash purge failed: %s", result["error"])
    return count


def recover_interrupted() -> int:
    """Return completed moves to the delete journal before its startup recovery."""
    count = 0
    with _lock:
        for entry in list_entries():
            if entry["state"] != "staging":
                continue
            try:
                folder = _folder(entry["id"])
                for index, item in enumerate(entry["targets"]):
                    payload = _payload(folder, item, index)
                    if not os.path.lexists(payload) or _files(payload) != item["files"]:
                        continue
                    original = _destination(item)
                    staged = Path(item["staged"])
                    if (staged.parent != original.parent or
                            not staged.name.startswith(f".{original.name}.audiobind-delete-")):
                        raise ValueError("Invalid staging path")
                    if not os.path.lexists(original):
                        _undo(payload, staged)
                entry["state"] = "interrupted"
                (folder / "manifest.tmp").unlink(missing_ok=True)
                _write(folder, entry)
                log.warning("Interrupted Trash entry %s", folder)
                count += 1
            except Exception:
                log.exception("Check interrupted Trash entry %s", entry["id"])
    return count

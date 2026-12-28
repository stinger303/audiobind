"""The Settings page's numbered tiles: what each one says and which colour its dot is. No HTML here.

Every tile reads settings that already exist; this module owns no configuration of its own:

* Library / Output folder - OUTPUT_ROOT (``CONFIG.output_root``; HOST_OUTPUT only changes the path shown)
* Incoming         - INGEST_DIR (``ingest.configured_dir()`` / ``ingest.status()``); kept with its Check,
                     but no Settings tab renders it (the Library tab's set is Output, Publishing, Scanning)
* Publishing rules - ``output_format`` and ``audio_bitrate`` (the Settings page's own keys); the folder
                     naming is the fixed Audiobookshelf layout (``library.m4b_path``), not a setting
* Scanning         - ``scan_interval``, ``nice`` and the library dry run (a state, ``CONTROL.dry_run``)

* Watcher tiles    - Tracker, Session, Download client, Watching: read from ``watcher.WATCHER.status()``
                     (passed in, so this module never imports the watcher) and the existing tracker settings

``library_tab_tiles`` is Settings > Library; ``watcher_tab_tiles`` is Settings > Watcher; ``tiles`` is the
pass-1 set, kept for its callers and tests.

A tile's ``status`` is ``green`` (set and its check passed), ``amber`` (set, but a check failed) or ``red``
(not set). Its ``subtitle`` says what that means for the person, never the variable's name.

The render-time status only looks (``os.access`` / ``is_dir``). The one write is ``check_library``: it runs
when the person presses Check, and from the first-run page at most once a minute (``_output_probe_ok``). It
creates one uniquely named probe file in the output folder with O_EXCL (it can never replace a file) and
removes it again. Nothing else is created, renamed, moved or deleted anywhere.
"""

from __future__ import annotations

import errno
import os
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from . import ingest as ingest_mod
from .config import CONFIG, setting_choices, setting_effective

GREEN, AMBER, RED = "green", "amber", "red"

#: the folder layout new conversions are filed in (library.m4b_path); shown, never configurable
NAMING = "Author/Series/1 - Title"

#: the probe file's name prefix; a random suffix makes every probe a file nobody else owns
PROBE_PREFIX = ".audiobind-overview-probe-"

#: how long the first-run page reuses its answer to "can finished books be saved here". The empty Library page
#: is reloaded often (a scan is running, the person is fixing a mount); each render must not write a file.
OUTPUT_PROBE_SECONDS = 60.0
_probe_memo: dict[str, tuple[float, bool]] = {}
_probe_lock = threading.Lock()


def _shown_output() -> str:
    """The output folder the way the person knows it: the host path when the template passed it."""
    return CONFIG.host_output or str(CONFIG.output_root)


def _output_unset() -> bool:
    raw = str(CONFIG.output_root or "").strip()
    return raw in ("", ".")


def _inside(a: Path, b: Path) -> bool:
    """True when ``a`` is ``b`` or sits inside it (both resolved)."""
    return a == b or b in a.parents


def _output_overlap() -> bool | None:
    """Whether the output and library folders overlap; ``None`` when either root cannot be resolved (an
    ``OSError``, or the ``RuntimeError`` Python 3.10-3.12 raise for a symlink loop), so the two were never
    compared."""
    try:
        out = Path(CONFIG.output_root).resolve()
        lib = Path(CONFIG.library_root).resolve()
    except (OSError, RuntimeError):
        return None
    return _inside(out, lib) or _inside(lib, out)


def _output_overlaps_library() -> bool:
    """True unless the output folder has been shown to lie outside the library folder (2026-12-26-web-11).
    An unresolved root counts as overlapping, so nothing that asks this before writing writes a probe into a
    folder that may be the read-only library."""
    return _output_overlap() is not False


def library_tile(books: int) -> dict:
    """Tile 1. ``books`` is the number of converted books (the page already counts them)."""
    shown = _shown_output()
    count = f"{books} book{'' if books == 1 else 's'}"
    if _output_unset():
        return {"status": RED, "subtitle": "not set, so finished books have nowhere to go"}
    root = Path(CONFIG.output_root)
    if not root.is_dir():
        return {"status": RED,
                "subtitle": f"Output folder · {shown} · not found, so finished books have nowhere to go"}
    overlap = _output_overlap()
    if overlap is None:
        return {"status": AMBER, "subtitle": f"Output folder · {shown} · could not be compared with the "
                                             "library folder, so it is not tested until it can be"}
    if overlap:
        return {"status": AMBER, "subtitle": f"Output folder · {shown} · overlaps the library folder, "
                                             "so nothing is converted until they are apart"}
    if not os.access(root, os.W_OK | os.X_OK):
        return {"status": AMBER, "subtitle": f"Output folder · {shown} · not writable, "
                                             "so every conversion will fail"}
    return {"status": GREEN, "subtitle": f"Output folder · {shown} · {count}"}


def incoming_tile() -> dict:
    """Tile 2, from ingest.status() (looks and counts only)."""
    st = ingest_mod.status()
    folder = st["dir"]
    if not st["configured"]:
        return {"status": RED, "subtitle": "not set, so nothing appears to audit"}
    lead = f"Watch folder · {folder}"
    if not st["mounted"]:
        return {"status": AMBER, "subtitle": f"{lead} · not found, so nothing appears to audit"}
    if not st["readable"]:
        return {"status": AMBER, "subtitle": f"{lead} · cannot be read, so nothing appears to audit"}
    if st["overlap"]:
        return {"status": AMBER, "subtitle": f"{lead} · overlaps the library or output folder, so it is off"}
    if not st["running"]:
        return {"status": AMBER, "subtitle": f"{lead} · off until the container restarts"}
    return {"status": GREEN, "subtitle": lead}


def _floor_kbps(raw: str) -> int | None:
    try:
        value = int(str(raw).strip().lower().rstrip("k"))
    except ValueError:
        return None
    return value if value > 0 else None


def publishing_tile() -> dict:
    """Tile 3: naming (fixed) + output format + quality floor. Both settings always have a value (an env
    default), so this tile is never red; amber means a value the encoder cannot use as given."""
    fmt = str(setting_effective("output_format") or "").strip().upper()
    raw_floor = str(setting_effective("audio_bitrate") or "").strip().lower()
    kbps = _floor_kbps(raw_floor)
    if kbps is None:
        return {"status": AMBER, "subtitle": f"Naming · {NAMING} · floor {raw_floor or 'blank'} is not "
                                             "a bitrate, so 128k is used instead"}
    if fmt not in setting_choices("output_format"):
        return {"status": AMBER, "subtitle": f"Naming · {NAMING} · {kbps}k floor · format "
                                             f"{fmt or 'blank'} is unknown, so books may not convert"}
    return {"status": GREEN, "subtitle": f"Naming · {NAMING} · {kbps}k floor · {fmt}"}


def scanning_tile(dry_run: bool) -> dict:
    """Settings > Library tile 3: scan interval, CPU priority and the library dry run (a state, not a
    setting). Amber while the dry run is on, because then nothing is written."""
    minutes = setting_effective("scan_interval")
    lead = f"Every {minutes} min · CPU priority {setting_effective('nice')}"
    if dry_run:
        return {"status": AMBER,
                "subtitle": f"{lead} · dry run on, so books are planned but nothing is written"}
    return {"status": GREEN, "subtitle": f"{lead} · new books are picked up within {minutes} min"}


def numbered(rows: list[tuple[str, str, dict]]) -> list[dict]:
    """``(key, name, tile)`` rows to tile dicts numbered from 1. Each call starts again at 1, so every
    Settings tab numbers its own tiles."""
    return [{"key": key, "number": n, "name": name, **tile} for n, (key, name, tile) in enumerate(rows, 1)]


def tiles(books: int) -> list[dict]:
    """The tiles in order, each ``{"key", "number", "name", "status", "subtitle"}``.

    Two tiles of the brief are not here because their settings do not exist: Safety limits (no delete guard,
    batch cap or missing guard setting) and Alerts (NOTIFY_URL is read into CONFIG but nothing sends to it, so
    a tile would promise alerts that never arrive). Tracker settings are deliberately not a tile."""
    return numbered([("library", "Library", library_tile(books)),
                     ("incoming", "Incoming", incoming_tile()),
                     ("publishing", "Publishing rules", publishing_tile())])


def audiobookshelf_tile() -> dict:
    """Settings > Library tile 4: where Audiobookshelf is, so a fresh publish can be announced.

    Green once both the address and a token are stored; amber when it is half set (alerts nothing);
    a plain sentence when it is not used at all, since it is optional.
    """
    url = str(setting_effective("abs_url") or "").strip()
    token = bool(str(setting_effective("abs_token") or "").strip())
    if not url and not token:
        return {"status": GREEN, "subtitle": "not used - Audiobookshelf finds new books on its own"}
    if not token:
        return {"status": RED, "subtitle": "no API token, so Audiobookshelf is never told about a publish"}
    if not url:
        return {"status": RED, "subtitle": "no address, so Audiobookshelf is never told about a publish"}
    host = url.split("://", 1)[-1]
    return {"status": GREEN, "subtitle": f"{host} · told to scan after each publish"}


def library_tab_tiles(books: int, dry_run: bool) -> list[dict]:
    """Settings > Library: 1 Output folder, 2 Publishing rules, 3 Scanning, 4 Audiobookshelf."""
    return numbered([("output", "Output folder", library_tile(books)),
                     ("publishing", "Publishing rules", publishing_tile()),
                     ("scanning", "Scanning", scanning_tile(dry_run)),
                     ("audiobookshelf", "Audiobookshelf", audiobookshelf_tile())])


def _set(key: str) -> bool:
    return bool(str(setting_effective(key) or "").strip())


#: Tracker tile: the settings it needs besides the address, in the words the subtitle uses
TRACKER_PARTS = (("tracker_search_path", "search path"), ("tracker_search_body", "search request"),
                 ("tracker_download_path", "download path"))


def tracker_tile(s: dict) -> dict:
    """Settings > Watcher tile 1. ``s`` is ``watcher.WATCHER.status()``. Amber only while the tracker has
    asked Audiobind to back off (a fact the status already holds; nothing is looked up to draw this)."""
    host = s.get("tracker_host") or ""
    if not host:
        return {"status": RED, "subtitle": "not set, so the watcher has nowhere to search"}
    gaps = [word for key, word in TRACKER_PARTS if not _set(key)]
    if gaps:
        return {"status": RED, "subtitle": f"{host} · {' and '.join(gaps)} not set, so nothing is searched"}
    if s.get("backoff_seconds"):
        wait = int(s["backoff_seconds"])
        return {"status": AMBER,
                "subtitle": f"{host} · the tracker asked for a pause, so nothing is searched for {wait}s"}
    # the host only: the paths are shown in their own fields and nowhere else
    return {"status": GREEN, "subtitle": f"{host} · search and download set, so wanted books are looked for"}


def session_tile(s: dict) -> dict:
    """Settings > Watcher tile 2: the session cookie. Green only after a real tracker request succeeded with
    it (``session_state``); saved but never used is amber, because nobody knows yet whether it works."""
    parts = (("tracker_cookie_name", "cookie name"), ("tracker_session", "cookie value"))
    missing = [word for key, word in parts if not _set(key)]
    if missing:
        return {"status": RED, "subtitle": f"{' and '.join(missing)} not set, so the tracker will not answer "
                                           "a search"}
    state = s.get("session_state") or "unknown"
    if state == "rejected":
        return {"status": AMBER, "subtitle": "rejected by the tracker, so every search fails until you paste "
                                             "a fresh one"}
    if state == "signed_in":
        return {"status": GREEN, "subtitle": "signed in · the last tracker request was accepted"}
    return {"status": AMBER, "subtitle": "saved, not used yet, so it is unknown whether the tracker accepts "
                                         "it · press Test"}


def client_tile(s: dict) -> dict:
    """Settings > Watcher tile 3: the download client, by the same rule the watcher uses to stay off
    (``watcher.disabled_reason``): an address always, and a login where the client has no anonymous one."""
    kind = s.get("download_client") or "qbittorrent"
    label = "qBittorrent" if kind == "qbittorrent" else (s.get("client_label") or kind)
    url = s.get("qbit_url") if kind == "qbittorrent" else s.get("client_url")
    if not str(url or "").strip():
        return {"status": RED, "subtitle": "not set, so nothing is downloaded"}
    host = urlsplit(url).netloc or url
    if kind == "qbittorrent" and not s.get("qbit_credentials"):
        return {"status": RED, "subtitle": f"{label} · {host} · no login, so nothing is downloaded"}
    if kind == "deluge" and not _set("deluge_pass"):
        return {"status": RED, "subtitle": f"{label} · {host} · no password, so nothing is downloaded"}
    word = "category" if kind == "qbittorrent" else "label"
    name = s.get("qbit_category") or "audiobooks"
    return {"status": GREEN, "subtitle": f"{label} · {host} · {word} {name}"}


def watch_hold(s: dict) -> str | None:
    """Why a set-up, enabled watcher will still not download a wanted book: ``"paused"``, ``"guard"`` (the IP
    guard saw a wrong address, or tried and could not check), ``"preview"`` (found, never downloaded), or
    ``None`` when nothing holds it. The Watching tile and the Watcher header both read this, so the header
    never says Ready while the tile, or the guard warning, says it is stopped."""
    if s.get("paused"):
        return "paused"
    guard = s.get("egress_guard")
    if guard == "blocked" or (guard == "unknown" and s.get("egress_checked_at")):
        return "guard"
    if s.get("watcher_dry_run"):
        return "preview"
    return None


def watching_tile(s: dict) -> dict:
    """Settings > Watcher tile 4: the cadence and limits, and whether a cycle will actually run."""
    books, minutes = int(s.get("max_per_cycle") or 0), int(s.get("interval_min") or 0)
    lead = f"Every {minutes} min · up to {books} book{'' if books == 1 else 's'} a cycle"
    if not s.get("configured"):
        return {"status": RED, "subtitle": f"{lead} · off until the tracker and session are set, so nothing "
                                           "is searched"}
    if not s.get("enabled"):
        return {"status": RED, "subtitle": f"{lead} · off until the download client is set, so nothing is "
                                           "searched"}
    hold = watch_hold(s)
    if hold == "paused":
        return {"status": AMBER, "subtitle": f"{lead} · paused, so nothing is searched until you resume it"}
    if hold == "guard":
        return {"status": AMBER, "subtitle": f"{lead} · stopped by the IP guard, so nothing is searched"}
    if hold == "preview":
        return {"status": AMBER, "subtitle": f"{lead} · preview on, so books are found but never downloaded"}
    return {"status": GREEN, "subtitle": lead}


def watcher_tab_tiles(s: dict) -> list[dict]:
    """Settings > Watcher: 1 Tracker, 2 Session, 3 Download client, 4 Watching."""
    return numbered([("tracker", "Tracker", tracker_tile(s)),
                     ("session", "Session", session_tile(s)),
                     ("client", "Download client", client_tile(s)),
                     ("watching", "Watching", watching_tile(s))])


def setup_gap(books: int) -> dict | None:
    """The first Settings > Library tile that is not green, leaving out Scanning (a dry run is a choice, not
    a gap); ``None`` when there is nothing to fix. The Library page shows this as its one Settings line."""
    for tile in library_tab_tiles(books, dry_run=False)[:2]:
        if tile["status"] != GREEN:
            return tile
    return None


# ---------------------------------------------------------------------------- first run: the two folders
def reset_output_probe() -> None:
    """Forget the remembered answer (tests; nothing in the app needs it)."""
    with _probe_lock:
        _probe_memo.clear()


def _output_probe_ok() -> bool:
    """Whether finished books can be saved in the output folder, for the first-run page.

    Nothing is written when the folder is unset, overlaps the library, or does not exist: ``check_library``
    would refuse or fail on those without writing, and the page already says which it is. Otherwise the
    probe runs once per resolved output path and the answer is kept for ``OUTPUT_PROBE_SECONDS``, so a reload
    inside the minute reuses it. The Settings Check button calls ``check_library`` itself, every time."""
    if _output_unset() or _output_overlaps_library():
        return False
    root = Path(CONFIG.output_root)
    if not root.is_dir():
        return False
    key = _probe_key(root)
    with _probe_lock:
        now = time.monotonic()
        kept = _probe_memo.get(key)
        if kept is not None and now - kept[0] < OUTPUT_PROBE_SECONDS:
            return kept[1]
        ok = bool(check_library()["ok"])
        _probe_memo[key] = (time.monotonic(), ok)
        return ok


def _probe_key(root: Path) -> str:
    try:
        return str(root.resolve())
    except OSError:
        return str(root)


def run_library_check() -> dict:
    """The Settings > Library output tile's Check button: ``check_library``, always, then the answer is also
    what the first-run page believes for the next minute (same memo key and shape as ``_output_probe_ok``).
    Otherwise a person who fixed a permission and saw green could reload the Library page and be shown the
    old red row. A check that wrote nothing (unset, overlapping or missing folder) leaves the memo alone: the
    page answers those without reading it."""
    result = check_library()
    if not _output_unset() and not _output_overlaps_library():
        root = Path(CONFIG.output_root)
        if root.is_dir():
            with _probe_lock:
                _probe_memo[_probe_key(root)] = (time.monotonic(), bool(result["ok"]))
    return result


def first_run_folders() -> dict:
    """The two folders a new install needs, as the first-run checklist and the guide's first step read them.

    ``{"library": {...}, "output": {...}}``, each ``{"ok", "why", "path"}``. ``why`` is ``"ok"`` or the one
    thing that is wrong (library: ``missing`` / ``unreadable``; output: ``unset`` / ``uncompared`` (a root
    could not be resolved, so nothing was written) / ``overlap`` / ``missing`` / ``unwritable``), so the
    page can say it in words. ``path`` is the folder the way the
    person knows it.

    The library folder is only looked at. The output folder is tested the way the Settings > Library tile's
    Check button tests it - ``check_library``, which writes one uniquely named file and removes it, and which
    refuses to write anything when the output folder overlaps the library - so there is one implementation
    of "can finished books be saved here". Unlike the button, this runs on page loads, so it skips the write
    for a folder that is not there and reuses its answer for a minute (``_output_probe_ok``)."""
    lib_path = CONFIG.host_library or str(CONFIG.library_root)
    lib_raw = str(CONFIG.library_root or "").strip()
    lib_root = Path(CONFIG.library_root)
    if lib_raw in ("", ".") or not lib_root.is_dir():
        library = {"ok": False, "why": "missing"}
    elif not os.access(lib_root, os.R_OK | os.X_OK):
        library = {"ok": False, "why": "unreadable"}
    else:
        library = {"ok": True, "why": "ok"}
    library["path"] = lib_path

    if _output_probe_ok():
        why = "ok"
    elif _output_unset():
        why = "unset"
    elif _output_overlap() is None:
        why = "uncompared"
    elif _output_overlaps_library():
        why = "overlap"
    elif not Path(CONFIG.output_root).is_dir():
        why = "missing"
    else:
        why = "unwritable"
    return {"library": library, "output": {"ok": why == "ok", "why": why, "path": _shown_output()}}


# ---------------------------------------------------------------------------- the Check buttons
def _write_failure(folder: str, exc: OSError) -> str:
    """One sentence: what was tested, what went wrong, the fix."""
    lead = f"Could not write to {folder}"
    code = exc.errno
    if code in (errno.EACCES, errno.EPERM):
        return (f"{lead} — the container user cannot create files there (PUID/PGID mismatch). Give the "
                "folder to the PUID/PGID the container runs as, or change PUID/PGID to its owner.")
    if code == errno.EROFS:
        return (f"{lead} — it is mounted read-only. Set the Output path's access mode to Read/Write "
                "in the container settings.")
    if code == errno.ENOSPC:
        return f"{lead} — the disk is full. Free some space, or point the Output path at another share."
    if code == errno.ENOENT:
        return (f"{lead} — the folder does not exist inside the container. Map the Output path to a "
                "folder on your server in the container settings.")
    return f"{lead} — {exc.strerror or type(exc).__name__}."


def _result(ok: bool, status: str, message: str) -> dict:
    return {"ok": ok, "status": status, "message": message}


def check_library() -> dict:
    """Write one probe file into the output folder and delete it. ``{"ok", "status", "message"}``.

    Refuses (and writes nothing) when the output folder is unset or overlaps the library folder - the library
    is read-only by design and this check must never be the thing that writes into it."""
    folder = str(CONFIG.output_root)
    if _output_unset():
        return _result(False, RED, "No output folder is set, so there was nothing to test. "
                                   "Map the Output path in the container settings.")
    overlap = _output_overlap()
    if overlap is None:
        return _result(False, AMBER, f"Did not test {folder} — it could not be compared with the library "
                                     f"folder {CONFIG.library_root}, which Audiobind never writes to. Check "
                                     "that both folders are mapped in the container settings, then press "
                                     "Check again.")
    if overlap:
        return _result(False, AMBER, f"Did not test {folder} — it overlaps the library folder "
                                     f"{CONFIG.library_root}, which Audiobind never writes to. Point the "
                                     "Output path at a separate folder.")
    root = Path(folder)
    if not root.is_dir():
        missing = FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT))
        return _result(False, RED, _write_failure(folder, missing))
    probe = root / f"{PROBE_PREFIX}{uuid.uuid4().hex}"
    try:
        fd = os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except OSError as exc:
        return _result(False, AMBER, _write_failure(folder, exc))
    try:
        os.write(fd, b"audiobind write test\n")
    except OSError as exc:
        message = _write_failure(folder, exc)
    else:
        message = ""
    finally:
        os.close(fd)
    try:
        probe.unlink()
    except OSError as exc:
        why = exc.strerror or type(exc).__name__
        return _result(False, AMBER, f"Wrote a test file to {folder} but could not delete it ({why}). "
                                     f"Remove {probe.name} by hand; the container user can create files "
                                     "there but not delete them, so replacing a book would fail too.")
    if message:
        return _result(False, AMBER, message)
    return _result(True, GREEN, f"Wrote and deleted a test file in {folder}: finished books can be "
                                "saved there.")


def check_incoming() -> dict:
    """List the watch folder, read-only. ``{"ok", "status", "message"}``."""
    st = ingest_mod.status()
    folder = st["dir"]
    mount = ingest_mod.MOUNT_PATH
    if not st["configured"]:
        fix = st["half"] or (f"Map your downloader's finished folder to {mount} "
                             f"({ingest_mod.UNRAID_INGEST_PATH}), then set Watch folder dir to {mount}.")
        return _result(False, RED, f"No watch folder is set, so there was nothing to test. {fix}")
    if not st["mounted"]:
        return _result(False, AMBER, f"Could not find {folder} — no folder is mounted there inside the "
                                     f"container. Map it: {ingest_mod.UNRAID_INGEST_PATH}.")
    if not st["readable"]:
        return _result(False, AMBER, f"Could not list {folder} — the container user cannot read it "
                                     "(PUID/PGID mismatch). Give the PUID/PGID the container runs as read "
                                     "access to it.")
    if st["overlap"]:
        return _result(False, AMBER, f"Listed {folder}, but it overlaps the library or output folder, so "
                                     "the watch folder stays off (books would be converted twice). Use a "
                                     "separate folder.")
    count = st["folders"] or 0
    lead = f"Listed {folder}: {count} folder{'' if count == 1 else 's'} inside, nothing was changed."
    if not st["running"]:
        return _result(True, AMBER, f"{lead} Restart the container to start watching it.")
    return _result(True, GREEN, lead)


CHECKS = {"library": run_library_check, "incoming": check_incoming}

"""INGEST_DIR: finished torrent downloads, watched read-only, converted like library books.

Each direct child folder of the ingest root is a candidate book unit that goes through the very
same audit -> match -> convert -> publish path as a library unit. Only two things differ: the
unit's ``source`` is "ingest", and its state key is ``ingest:<path under INGEST_DIR>``.

The ingest root belongs to the torrent client - the files are still seeding. Nothing in
Audiobind writes, moves or deletes anything under it: discovery only lists and reads, the
encoder only reads its sources, and Delete on an ingest row removes only Audiobind's own
converted copy in OUTPUT_ROOT and forgets the row (the key is dismissed so the next scan does
not convert the still-seeding torrent again).
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

from .config import CONFIG, effective_val
from .probe import probe_tags
from .state import INGEST_KEY_PREFIX, SOURCE_INGEST, SOURCE_LIBRARY, key_source
from .units import (
    BOOK_BUCKET_PREFIX,
    BookUnit,
    clean_torrent_name,
    discover_ingest_units,
    find_ingest_unit_under,
    find_unit,
    split_unit_key,
    split_units,
)
from .util import clean

log = logging.getLogger("audiobind")

#: why the daemon switched ingest off at start ("" = it did not). Set once by check_at_start;
#: a folder missing when the daemon starts stays off until a restart, as the warning says
_DISABLED_AT_START = ""

#: where the Unraid template mounts the watch folder inside the container ("Watch folder")
MOUNT_PATH = "/watch"
#: the path older installs were given; still recognised so nobody has to re-map a folder that works
MOUNT_PATH_OLD = "/ingest"
#: ingest needs BOTH halves: the mount (Watch folder) and the setting that names it (Watch folder dir)
UNRAID_INGEST_DIR = "Docker \u2192 Audiobind \u2192 Edit \u2192 Show more settings \u2192 Watch folder dir"
UNRAID_INGEST_PATH = "Docker \u2192 Audiobind \u2192 Edit \u2192 Show more settings \u2192 Watch folder"


def half_configured() -> str:
    """"" unless ingest is off because only one of its two halves is set, then a plain sentence for the
    person: the folder is mounted but INGEST_DIR is empty, or INGEST_DIR names a folder that is not there
    (the mount is missing). Looks at the folders only - nothing is read inside them."""
    configured = configured_dir()
    if not configured:
        mounted = next((p for p in (MOUNT_PATH, MOUNT_PATH_OLD) if Path(p).is_dir()), "")
        if mounted:
            return (f"{mounted} is mounted but Watch folder dir is empty, so the watch folder is off. The watch "
                    f"folder is set by INGEST_DIR: set Watch folder dir to {mounted}: {UNRAID_INGEST_DIR} "
                    f"(docker run: -e INGEST_DIR={mounted}).")
        return ""
    if not Path(configured).is_dir():
        return (f"Watch folder dir is {configured} but there is no such folder, so the watch folder cannot run. Mount "
                f"the folder there: {UNRAID_INGEST_PATH}.")
    return ""


def configured_dir() -> str:
    """The INGEST_DIR setting through the effective-config getter; "" when the feature is off."""
    return str(effective_val("ingest_dir") or "").strip()


def ingest_root() -> Path | None:
    """The ingest root to scan, or None when the feature is off (unset, or disabled at start)."""
    configured = configured_dir()
    if not configured or _DISABLED_AT_START:
        return None
    return Path(configured)


def overlap_problem(configured: str) -> str:
    """"" or the sentence naming what the ingest folder overlaps: OUTPUT_ROOT or LIBRARY_ROOT (the folder, a
    parent of it, or a folder inside it). Published books would be ingested again, or library books would be
    converted twice under two names. Paths are resolved; nothing is read inside them."""
    resolved = Path(configured).resolve()
    for name, other in (("OUTPUT_ROOT", CONFIG.output_root), ("LIBRARY_ROOT", CONFIG.library_root)):
        other_resolved = Path(other).resolve()
        if (
            resolved == other_resolved
            or other_resolved in resolved.parents
            or resolved in other_resolved.parents
        ):
            return f"INGEST_DIR {configured} overlaps {name} {other}"
    return ""


def status() -> dict:
    """What the setup guide shows about the ingest folder, from what is on disk right now (it does not wait for
    a restart; ``running`` says whether the daemon has it on this run). Looks and counts only - nothing is
    written, and no file inside is opened.

    ``{"configured", "dir", "mounted", "readable", "overlap", "folders", "running", "half", "ok"}``:
    ``folders`` is the number of visible folders directly inside it (None when it cannot be counted), ``half``
    is half_configured()'s sentence ("" when both halves are there or neither is), ``ok`` = set, mounted,
    readable and clear of the library and output folders."""
    configured = configured_dir()
    root = Path(configured) if configured else None
    mounted = bool(root and root.is_dir())
    readable = mounted and os.access(root, os.R_OK | os.X_OK)
    overlap = overlap_problem(configured) if mounted else ""
    folders = None
    if readable:
        try:
            with os.scandir(root) as entries:
                folders = sum(1 for e in entries if not e.name.startswith(".") and e.is_dir())
        except OSError:
            readable = False
    return {
        "configured": bool(configured), "dir": configured, "mounted": mounted, "readable": readable,
        "overlap": overlap, "folders": folders, "running": ingest_root() is not None, "half": half_configured(),
        "ok": bool(configured) and mounted and readable and not overlap,
    }


def check_at_start() -> bool:
    """Daemon start: an INGEST_DIR that is set must exist. Warn and keep running without it if not.

    Also refuses a folder that overlaps OUTPUT_ROOT or LIBRARY_ROOT: published books would be
    ingested again, or library books would be converted twice under two names. Returns True
    when ingest is on for this run.
    """
    global _DISABLED_AT_START
    _DISABLED_AT_START = ""
    configured = configured_dir()
    if not configured:
        half = half_configured()
        if half:
            log.warning("watch folder: %s", half)
        return False
    root = Path(configured)
    problem = ""
    if not root.is_dir():
        problem = f"INGEST_DIR {configured} does not exist or is not a directory"
    else:
        problem = overlap_problem(configured)
    if problem:
        _DISABLED_AT_START = problem
        log.warning("%s - the watch folder is DISABLED for this run (fix it and restart to enable)", problem)
        return False
    log.info("watch folder: watching %s (read-only)", root)
    return True


def discover() -> list[BookUnit]:
    """This scan's ingest units; [] when the feature is off or the folder cannot be read."""
    root = ingest_root()
    if root is None:
        return []
    if not root.is_dir():
        # unmounted mid-run: existing rows are kept, nothing is touched, the next scan retries
        log.warning("watch folder: %s is not reachable - skipping it this scan", root)
        return []
    try:
        return discover_ingest_units(root, CONFIG.ignore_globs)
    except OSError as exc:
        log.warning("watch folder: could not read %s (%s) - skipping it this scan", root, exc)
        return []


def rel_of(key: str) -> str:
    """``ingest:Author - Title`` -> ``Author - Title`` (a library key is returned unchanged)."""
    return key[len(INGEST_KEY_PREFIX):] if key_source(key) == SOURCE_INGEST else key


def is_ingest(key: str) -> bool:
    return key_source(key) == SOURCE_INGEST


def find_ingest_unit(key: str) -> BookUnit | None:
    """The ingest unit on disk for this state key, or None (gone from the folder, or ingest off)."""
    root = ingest_root()
    if root is None or not is_ingest(key):
        return None
    rel = rel_of(key)
    return find_ingest_unit_under(root, CONFIG.ignore_globs, rel)  # 2026-12-19-web-13: not the whole folder


def find_any_unit(key: str, state=None) -> BookUnit | None:
    """The unit on disk behind a state key, from whichever root its source names.

    AB-MULTIBOOK-SPLIT: a ``book:`` key is one book of a split folder; it is found through the
    folder's stored split, which ``state`` supplies (None: such a key is not found).
    """
    ingested = is_ingest(key)
    rel = rel_of(key)
    folder, separator, bucket = split_unit_key(rel)
    if separator and bucket.startswith(BOOK_BUCKET_PREFIX):
        split = state.get_split(folder, SOURCE_INGEST if ingested else SOURCE_LIBRARY) if state else None
        root = ingest_root()
        if ingested:
            base = find_ingest_unit_under(root, CONFIG.ignore_globs, folder) if root else None
        else:
            base = find_unit(CONFIG.library_root, CONFIG.ignore_globs, folder)
        if split is None or base is None or base.key or base.multi_part:
            return None
        return next((u for u in split_units(base, split["groups"]) if u.rel_path == rel), None)
    if ingested:
        return find_ingest_unit(key)
    return find_unit(CONFIG.library_root, CONFIG.ignore_globs, key)


#: tag keys holding the book's author, most specific first (album_artist is the book's
#: credited artist; artist is sometimes per track; composer is a last resort)
AUTHOR_TAGS = ("album_artist", "albumartist", "artist", "composer")


def embedded_names(unit: BookUnit) -> tuple[str, str]:
    """(author, title) from the embedded tags of the unit's first audio file; "" when absent.

    Read-only: one ffprobe of one file. A single file's ``title`` tag is the book; across
    several files ``title`` is usually the track ("Chapter 01"), so ``album`` comes first then.
    Multi-valued artist tags ("Lee Child; Jeff Harding") keep only the first name.
    """
    if not unit.files:
        return "", ""
    tags = probe_tags(unit.resolve_media(unit.files[0]))
    if not tags:
        return "", ""
    title_keys = ("album", "title") if unit.n_files > 1 else ("title", "album")
    title = next((tags[k] for k in title_keys if tags.get(k)), "")
    author = next((tags[k] for k in AUTHOR_TAGS if tags.get(k)), "")
    author = re.split(r"\s*[;/]\s*", author, maxsplit=1)[0]
    return clean(author), (clean(clean_torrent_name(title)) if title else "")


def source_dir(key: str) -> str:
    """The container path an ingest row's files live under (for the detail panel)."""
    rel = split_unit_key(rel_of(key))[0]
    configured = configured_dir()
    return str(Path(configured) / rel) if configured else rel

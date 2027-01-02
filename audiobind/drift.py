"""Read-only reconciliation of library paths and recorded publications."""

from __future__ import annotations

import logging
import os
import stat
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import CONFIG
from .ingest import configured_dir, rel_of
from .state import INGEST_KEY_PREFIX, SOURCE_INGEST, SOURCE_LIBRARY, State, UnitState
from .units import (
    BOOK_BUCKET_PREFIX,
    BUCKET_SEPARATOR,
    LITERAL_HASH_PREFIX,
    _skip,
    audio_files,
    bucket_present,
    library_path_key,
    split_slug,
    split_unit_key,
)

DEFAULT_LIMIT = 5000
ROUTE = "/api/library/drift"

log = logging.getLogger("audiobind")


def parse_limit(value: str) -> int:
    limit = int(value)
    if limit < 0:
        raise ValueError("limit must be a non-negative integer")
    return limit


@dataclass(frozen=True, order=True)
class PathEntry:
    path: str


@dataclass(frozen=True, order=True)
class OutputEntry:
    path: str
    output: str


@dataclass(frozen=True, order=True)
class ElsewhereEntry:
    path: str
    output: str
    #: the folder the file was found in - an output folder this install no longer writes to
    folder: str


def published_units(state: State) -> list[UnitState]:
    """Publication is recorded by output, including ready and rechecked rows.

    A dry-run ready row has no output. A converted row should always have one.
    """
    return sorted(
        (row for row in state.all(blobs=False) if row.output or row.status == "converted"),
        key=lambda row: row.path,
    )


def source_exists(root: Path, key: str, *, exists=Path.exists) -> bool:
    # Prefer literal paths, which may themselves contain '#'. Grouped keys append
    # one or more suffixes to the directory (or to the name used for the root).
    if BUCKET_SEPARATOR in key or key.startswith(LITERAL_HASH_PREFIX):
        return exists(root / split_unit_key(key)[0])
    root_key = library_path_key(root, root)
    while True:
        if exists(root / key) or (key == root_key and audio_files(str(root))):
            return True
        key, marker, _ = key.rpartition("#")
        if not marker:
            return False


def split_book_files(state: State, key: str, *, ingest: bool) -> list[str] | None:
    """AB-MULTIBOOK-SPLIT: the stored file names of the book a ``book:`` key names; None otherwise."""
    folder, _separator, bucket = split_unit_key(key)
    if not bucket.startswith(BOOK_BUCKET_PREFIX):
        return None
    split = state.get_split(folder, SOURCE_INGEST if ingest else SOURCE_LIBRARY)
    for group in (split or {}).get("groups", []):
        if split_slug(group.get("name", "")) == bucket[len(BOOK_BUCKET_PREFIX):]:
            return list(group.get("files", []))
    return None


def missing_sources(state: State) -> list[PathEntry]:
    """Rows whose source folder is gone. A converted row whose published file still exists is not
    one: the source was removed after a successful conversion, which is the normal end state."""
    finished = {
        row.path for row in published_units(state) if row.status == "converted" and resolve_output(row)
    }
    found = []
    for key, _ in state.path_statuses():
        if key in finished:
            continue
        ingest = key.startswith(INGEST_KEY_PREFIX)
        if ingest:
            ingest_root = configured_dir()
            if not ingest_root:
                continue
            root, relative = Path(ingest_root), rel_of(key)
        else:
            root, relative = Path(CONFIG.library_root), key
        if not source_exists(root, relative) or (
            # 2026-12-23-matching-15: the shared parent of a grouped unit outlives the book; only
            # its own part folders say whether its source is there. Unreadable is not missing.
            BUCKET_SEPARATOR in relative
            and bucket_present(root, CONFIG.ignore_globs, relative, loose=not ingest,
                               split_files=split_book_files(state, relative, ingest=ingest)) is False
        ):
            found.append(PathEntry(key))
    return sorted(found)


#: the container path outputs are published under; a stored output that starts with it is a path
#: relative to whichever folder was mounted there when the book was published
OUTPUT_MOUNT = "/output/"


def output_candidates(row: UnitState, *, include_fallbacks: bool = False) -> list[tuple[Path, Path]]:
    """(folder, file) pairs a stored output may be at, most specific first.

    The folder is the output root the file was joined to, or the file's own directory for an
    absolute path recorded outside the output mount.
    """
    output = row.output
    if not output:
        return []
    today = Path(CONFIG.output_root)
    roots = [Path(row.output_root), today] if row.output_root else [today]
    if include_fallbacks and not row.output_root:
        roots.extend(_fallback_roots(today))
    if output.startswith(OUTPUT_MOUNT):
        relative = output[len(OUTPUT_MOUNT):]
        # last, the stored path as it is: what the check read before roots were recorded
        pairs = [(root, root / relative) for root in roots] + [(Path(OUTPUT_MOUNT), Path(output))]
    elif Path(output).is_absolute():
        pairs = [(Path(output).parent, Path(output))]
    else:
        pairs = [(root, root / output) for root in roots]
    seen, unique = set(), []
    for folder, path in pairs:
        if path not in seen:
            seen.add(path)
            unique.append((folder, path))
    return unique


def _found(row: UnitState) -> list[tuple[Path, Path]]:
    return [(folder, path) for folder, path in output_candidates(row) if path.is_file()]


def resolve_output(row: UnitState) -> list[Path]:
    """Where a row's stored output exists on disk, resolved against the folder it was published
    to (``row.output_root``) before today's. A leading /output/ is stripped and joined to that
    root; an absolute path outside /output/ is used as it is. Empty when the file is nowhere."""
    return [path for _, path in _found(row)]


def missing_outputs(state: State) -> list[OutputEntry]:
    """Recorded publications whose file exists under no candidate folder."""
    return [OutputEntry(row.path, row.output) for row in published_units(state) if not resolve_output(row)]


def _under(path: Path, root: Path) -> bool:
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError):
        return path.is_relative_to(root)


def elsewhere_outputs(state: State) -> list[ElsewhereEntry]:
    """Recorded publications whose file exists, but not under today's output folder: published
    while an older output folder was configured. Not drift - the book is there - so it is reported
    apart from missing_outputs, with the folder it was found in."""
    today = Path(CONFIG.output_root)
    found = []
    for row in published_units(state):
        hits = _found(row)
        if hits and not any(_under(path, today) for _, path in hits):
            found.append(ElsewhereEntry(row.path, row.output, str(hits[0][0])))
    return found


def _same(a: Path, b: Path) -> bool:
    """The same directory: one stat of each (not resolve(), which lstats every parent on the way)."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return a == b


def _fallback_roots(today: Path) -> list[Path]:
    """ADOPT-ROOTS: the configured OUTPUT_FALLBACK_ROOTS, in order - the only folders besides today's
    a legacy output is looked for in. Nothing is browsed or guessed. Today's folder and the source
    library / ingest folders are never fallbacks: a source file at the same relative path is not a
    published output."""
    excluded = [today, Path(CONFIG.library_root)]
    if configured_dir():
        excluded.append(Path(configured_dir()))
    return [root for root in CONFIG.output_fallback_roots
            if not any(_same(root, other) for other in excluded)]


def _published_file(path: Path) -> bool:
    """One lstat: a regular file, the final name not a symlink. An unreadable path raises OSError
    for the caller to count; a path that is simply absent is False."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


@dataclass
class LegacyScan:
    #: (row path, folder) to record
    found: list[tuple[str, str]]
    #: candidate paths that could not be read (permission or other OSError) and were skipped
    unreadable: list[Path]


def _scan_legacy(state: State) -> LegacyScan:
    today = Path(CONFIG.output_root)
    fallbacks: list[Path] | None = None
    scan = LegacyScan([], [])

    def present(path: Path) -> bool | None:
        """True / False, or None when the path could not be read (counted)."""
        try:
            return _published_file(path)
        except OSError:
            scan.unreadable.append(path)
            return None

    for row in published_units(state):
        if row.output_root or not row.output.startswith(OUTPUT_MOUNT):
            continue
        relative = row.output[len(OUTPUT_MOUNT):]
        parts = Path(relative).parts
        if not parts or ".." in parts or Path(relative).is_absolute():
            continue
        live = present(today / relative)
        if live:  # a live publish wins over any legacy folder
            scan.found.append((row.path, str(today)))
            continue
        if fallbacks is None:
            fallbacks = _fallback_roots(today)
        seen = [(root, present(root / relative)) for root in fallbacks]
        if live is None or any(hit is None for _, hit in seen):
            continue  # a folder that could not be read may hold it too: the row is left alone
        hits = [root for root, hit in seen if hit]
        if len(hits) == 1:  # none: genuinely missing; several: never guess between them
            scan.found.append((row.path, str(hits[0])))
    return scan


def _log_unreadable(scan: LegacyScan) -> None:
    if scan.unreadable:
        log.warning("drift: legacy output adoption skipped %d unreadable path(s), e.g. %s",
                    len(scan.unreadable), scan.unreadable[0])


def legacy_roots(state: State, log_unreadable: bool = True) -> list[tuple[str, str]]:
    """(row path, folder) for each legacy row - output under /output/, no recorded root - whose file
    is observed at its stored relative path under today's output folder, or else under exactly one
    configured OUTPUT_FALLBACK_ROOTS entry. One lstat per folder per row, no directory is listed
    and no parent is walked. An unreadable candidate is skipped (one warning line). Read-only."""
    scan = _scan_legacy(state)
    if log_unreadable:
        _log_unreadable(scan)
    return scan.found


def adopt_legacy_outputs(state: State, log_unreadable: bool = True) -> list[tuple[str, str]]:
    """ADOPT-LEGACY: record where each legacy row's output was found (see legacy_roots), so it is
    resolved against that folder from now on. Writes only ``output_root``; moves no file. Returns
    the pairs recorded; a second run finds nothing to do."""
    found = legacy_roots(state, log_unreadable)
    recorded = [(path, root) for path, root in found if state.set_output_root(path, root)]
    if recorded:
        folders = sorted({root for _, root in recorded})
        log.info("drift: adopted %d row(s) published under %s", len(recorded), ", ".join(folders))
    return recorded


@dataclass(frozen=True)
class OrphanWalk:
    entries: list[PathEntry]
    truncated: bool


def orphans(state: State, limit: int = DEFAULT_LIMIT) -> OrphanWalk:
    """Check at most limit directories below the root in deterministic walk order."""
    root = Path(CONFIG.library_root)
    keys = {key for key, _ in state.path_statuses()}
    pending = [root]
    found = []
    visited = 0
    truncated = False
    while pending:
        folder = pending.pop()
        if folder != root:
            if visited == limit:
                return OrphanWalk(sorted(found), True)
            visited += 1
            key = library_path_key(folder, root)
            if key not in keys:
                found.append(PathEntry(key))
        try:
            with os.scandir(folder) as entries:
                children = [
                    Path(entry.path) for entry in entries
                    if not _skip(entry.name, CONFIG.ignore_globs) and entry.is_dir(follow_symlinks=False)
                ]
        except OSError:
            truncated = True
            continue
        pending.extend(sorted(children, reverse=True))
    return OrphanWalk(sorted(found), truncated)


def report(state: State, limit: int = DEFAULT_LIMIT) -> dict:
    walk = orphans(state, limit)
    return {
        "missing_sources": [asdict(entry) for entry in missing_sources(state)],
        "missing_outputs": [asdict(entry) for entry in missing_outputs(state)],
        "elsewhere_outputs": [asdict(entry) for entry in elsewhere_outputs(state)],
        "orphans": [asdict(entry) for entry in walk.entries],
        "truncated": walk.truncated,
    }

"""Read-only reconciliation of library paths and recorded publications."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import CONFIG
from .ingest import configured_dir, rel_of
from .state import INGEST_KEY_PREFIX, State, UnitState
from .units import _skip, audio_files, library_path_key

DEFAULT_LIMIT = 5000
ROUTE = "/api/library/drift"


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


def _source_exists(root: Path, key: str) -> bool:
    # Prefer literal paths, which may themselves contain '#'. Grouped keys append
    # one or more suffixes to the directory (or to the name used for the root).
    root_key = library_path_key(root, root)
    while True:
        if (root / key).exists() or (key == root_key and audio_files(str(root))):
            return True
        key, marker, _ = key.rpartition("#")
        if not marker:
            return False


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
        if key.startswith(INGEST_KEY_PREFIX):
            ingest_root = configured_dir()
            if not ingest_root:
                continue
            root, relative = Path(ingest_root), rel_of(key)
        else:
            root, relative = Path(CONFIG.library_root), key
        if not _source_exists(root, relative):
            found.append(PathEntry(key))
    return sorted(found)


#: the container path outputs are published under; a stored output that starts with it is a path
#: relative to whichever folder was mounted there when the book was published
OUTPUT_MOUNT = "/output/"


def _candidates(row: UnitState) -> list[tuple[Path, Path]]:
    """(folder, file) pairs a stored output may be at, most specific first.

    The folder is the output root the file was joined to, or the file's own directory for an
    absolute path recorded outside the output mount.
    """
    output = row.output
    if not output:
        return []
    today = Path(CONFIG.output_root)
    roots = [Path(row.output_root), today] if row.output_root else [today]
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
    return [(folder, path) for folder, path in _candidates(row) if path.is_file()]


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

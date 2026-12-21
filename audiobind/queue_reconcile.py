"""Reconcile saved queue rows using read-only checks of their sources and outputs."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import replace
from pathlib import Path

from . import drift, ingest
from .config import CONFIG
from .control import CONTROL
from .state import State, UnitState, WriterBusy, file_claim
from .units import BUCKET_SEPARATOR, LITERAL_HASH_PREFIX
from .util import loads_dict

log = logging.getLogger("audiobind")
_COLLISION_FILE = re.compile(
    r"^Output collision: (.+?) (?:already exists,|changed (?:while preparing|during publication)"
    r"|appeared during publication)"
)


def _exists(path: Path) -> bool:
    """Only a definite lookup miss counts. An inaccessible path breaks the missing streak."""
    try:
        path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def _readable(root: Path | None) -> bool:
    if root is None:
        return False
    try:
        with os.scandir(root):
            return True
    except OSError:
        return False


def _source_exists(root: Path, row: UnitState, relative: str) -> bool:
    key = Path(relative)
    if not relative or key.is_absolute() or ".." in key.parts:
        raise ValueError("invalid source key")
    if BUCKET_SEPARATOR in relative or (
        "#" in relative and not relative.startswith(LITERAL_HASH_PREFIX) and not _exists(root / key)
    ):
        # A bucket can disappear while its shared parent survives. Recent audits recorded
        # its own part folders. Legacy buckets without that inventory keep the parent fallback.
        source = loads_dict(row.detail).get("source")
        ownership = source.get("ownership") if isinstance(source, dict) else None
        ownership = ownership if isinstance(ownership, dict) else {}
        targets = ownership.get("targets") or []
        if isinstance(targets, list) and targets and all(
            isinstance(name, str) and not Path(name).is_absolute()
            and ".." not in Path(name).parts for name in targets
        ):
            return any(_exists(root / name) for name in targets)
    return drift.source_exists(root, relative, exists=_exists)


def _output_may_exist(row: UnitState) -> bool:
    """Keep recorded publications and unresolved output collisions in the queue."""
    detail = loads_dict(row.detail)
    output = detail.get("output")
    recorded = output.get("path") if isinstance(output, dict) else None
    collision_path = detail.get("collision_path")
    paths = {path for path in (row.output, recorded, collision_path) if isinstance(path, str) and path}
    if paths and not _readable(Path(row.output_root or CONFIG.output_root)):
        return True  # a disconnected former output root cannot establish absence
    for path in paths:
        candidates = drift.output_candidates(replace(row, output=path), include_fallbacks=True)
        for _, candidate in candidates:
            if any(_exists(candidate.with_suffix(ext)) for ext in (candidate.suffix, ".m4b", ".mp3")):
                return True

    note = row.note or ""
    if not note.startswith("Output collision:"):
        return False
    hit = _COLLISION_FILE.match(note)
    if not hit:
        return True
    filename = hit[1]
    if isinstance(collision_path, str) and collision_path:
        target = replace(row, output=str(Path(collision_path).with_name(filename)))
        return any(_exists(path) for _, path in drift.output_candidates(target, include_fallbacks=True))

    # Old collision records named the file but did not save its destination. Look for
    # that name under the configured output roots, including any legacy fallbacks.
    def unreadable(exc: OSError) -> None:
        raise exc

    for root in (CONFIG.output_root, *drift._fallback_roots(CONFIG.output_root)):
        for _, dirs, files in os.walk(root, onerror=unreadable):
            if filename in files or filename in dirs:
                return True
    return False


def _observation(row: UnitState, root: Path | None, unsettled: set[str]) -> bool | None:
    if root is None:
        return None
    try:
        if _source_exists(root, row, ingest.rel_of(row.path)):
            return False
        if row.status != "gone" and (row.path in unsettled or _output_may_exist(row)):
            return None
    except (OSError, ValueError):
        return None
    return True


def reconcile(state: State, *, startup: bool = False, clear_notice: bool = False) -> dict[str, int]:
    """One queue scan. An explicit clear acknowledges notices from earlier scans."""
    counts = {"gone": 0, "restored": 0, "cleared": 0}
    with file_claim(state.path.parent / "queue-reconcile.lock", blocking=True):
        if clear_notice:
            counts["cleared"] = state.gone_notices(clear=True)
        library_root, ingest_root = CONFIG.library_root, ingest.ingest_root()
        if not _readable(library_root):
            library_root = None
        if not _readable(ingest_root):
            ingest_root = None
        unsettled = state.unsettled_publication_keys()
        for key in state.queue_reconcile_keys():
            root = ingest_root if ingest.is_ingest(key) else library_root
            if CONTROL.current_unit == key or not CONTROL.begin_audit(key):
                row = state.get(key)
                if row:
                    state.observe_source(row, None)
                continue
            try:
                with state.unit_writer(key):
                    row = state.get(key)
                    if row is None or row.status == "converted":
                        continue
                    missing = _observation(row, root, unsettled)
                    status = state.observe_source(row, missing, startup=startup)
                    if status:
                        counts["gone" if status == "gone" else "restored"] += 1
            except WriterBusy:
                row = state.get(key)
                if row:
                    state.observe_source(row, None)
            finally:
                CONTROL.end_audit(key)
    if counts["gone"] or counts["restored"]:
        log.info("queue reconciliation: %d source(s) gone, %d restored", counts["gone"], counts["restored"])
    return counts

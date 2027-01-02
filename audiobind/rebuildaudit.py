"""Check that every published book can rebuild itself without Audiobookshelf's database.

Read-only: one ``probe_tags`` per book, no audio decoding, no writes, no network.
"""

from __future__ import annotations

import json
from pathlib import Path

from .coveraudit import dimensions
from .covers import published_cover
from .drift import output_candidates, published_units, resolve_output
from .probe import probe_tags
from .state import State

ROUTE = "/api/library/rebuild"
PROBLEMS = (
    "metadata_missing",
    "metadata_unreadable",
    "metadata_incomplete",
    "cover_missing",
    "cover_unreadable",
    "m4b_missing",
    "m4b_untagged",
)
#: metadata.json is small; anything bigger is not ours
MAX_METADATA_BYTES = 8 * 1024 * 1024


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _metadata_problem(folder: Path | None) -> str | None:
    if folder is None:
        return "metadata_missing"
    path = folder / "metadata.json"
    try:
        if not path.is_file():
            return "metadata_missing"
        if path.stat().st_size > MAX_METADATA_BYTES:
            return "metadata_unreadable"
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # ValueError covers bad JSON and bad UTF-8
        return "metadata_unreadable"
    if not isinstance(data, dict):
        return "metadata_unreadable"
    authors, chapters, duration = data.get("authors"), data.get("chapters"), data.get("duration")
    complete = (
        _text(data.get("title"))
        and isinstance(authors, list)
        and any(_text(author) for author in authors)
        and _text(data.get("asin"))
        and isinstance(chapters, list)
        and len(chapters) > 0
        and isinstance(duration, (int, float))
        and not isinstance(duration, bool)
        and duration > 0
    )
    return None if complete else "metadata_incomplete"


def _cover_problem(state: State, unit, folder: Path | None) -> str | None:
    try:
        cover = published_cover(state, unit.path)
    except (OSError, RuntimeError):
        return "cover_unreadable"
    if cover is None and folder is not None and (folder / "cover.jpg").is_file():
        cover = folder / "cover.jpg"  # the output was resolved under another root than today's
    if cover is None:
        return "cover_missing"
    return None if dimensions(cover) else "cover_unreadable"


def _m4b_problem(m4b: Path | None) -> str | None:
    if m4b is None:
        return "m4b_missing"
    tags = probe_tags(m4b)
    if not tags:  # ffprobe could not read it at all
        return "m4b_missing"
    if not (_text(tags.get("title")) and _text(tags.get("artist"))):
        return "m4b_untagged"
    return None


def _recorded_folder(unit) -> Path | None:
    """The book folder a missing m4b was recorded in, if that folder is still there."""
    for _, path in output_candidates(unit):
        if path.parent.is_dir():
            return path.parent
    return None


def report(state: State) -> dict:
    counts = dict.fromkeys(PROBLEMS, 0)
    counts["ok"] = 0
    offenders = []
    published = 0
    for unit in published_units(state):
        published += 1
        found = resolve_output(unit)
        m4b = found[0] if found else None
        folder = m4b.parent if m4b else _recorded_folder(unit)
        problems = [
            problem
            for problem in (
                _metadata_problem(folder),
                _cover_problem(state, unit, folder),
                _m4b_problem(m4b),
            )
            if problem
        ]
        if not problems:
            counts["ok"] += 1
            continue
        for problem in problems:
            counts[problem] += 1
        entry = {"path": unit.path}
        if unit.asin:
            entry["asin"] = unit.asin
        if folder is not None:
            entry["folder"] = str(folder)
        entry["problems"] = problems
        offenders.append(entry)
    offenders.sort(key=lambda entry: entry["path"])
    return {"published": published, "counts": counts, "offenders": offenders}

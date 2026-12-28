"""Operator metadata corrections, stored per unit and applied at conversion time.

The catalog is usually right; when it is not, the operator types the correction into the detail
panel and it is kept in the ``overrides`` column of the units table - the same mechanism as the
existing ASIN override, which it sits beside.

Overrides win over both the Audnex book payload and the Audible product, because they are the
only field a human looked at. They are applied to the ``book`` dict before anything is written,
so the tags, ``metadata.json`` and the author/title filing layout all agree.
"""

from __future__ import annotations

from copy import deepcopy

#: the fields the panel can edit; "authors" is a list, the rest are plain strings
FIELDS = ("title", "authors", "narrator", "series", "series_index")
#: one field cannot be allowed to become a 4 KB filename
MAX_LENGTH = 300
#: several authors or narrators in one input, separated by a semicolon
SEPARATOR = ";"


def split_names(raw) -> list[str]:
    if isinstance(raw, (list, tuple)):
        values = [str(item) for item in raw]
    else:
        values = str(raw or "").split(SEPARATOR)
    return [name.strip()[:MAX_LENGTH] for name in values if name and name.strip()]


def normalise(raw) -> dict:
    """Keep only known, non-empty fields; trim whitespace and absurd lengths.

    An empty value means "no override" rather than "blank it out", so clearing a box in the UI
    hands the field back to the catalog.
    """
    if not isinstance(raw, dict):
        return {}
    clean: dict = {}
    for field in FIELDS:
        if field not in raw:
            continue
        value = raw[field]
        if field == "authors":
            names = split_names(value)
            if names:
                clean["authors"] = names
            continue
        text = str(value if value is not None else "").strip()[:MAX_LENGTH]
        if text:
            clean[field] = text
    return clean


def parse_submission(raw) -> tuple[dict | None, str]:
    """Validate the editor's ``fields`` object before a save replaces the stored corrections.

    Returns ``(clean, "")`` or ``(None, reason)``. A save stores exactly what it is given and
    unlocks every field missing from it, so a body that is not an object, names no known field,
    or carries a value that is not text would otherwise read as "clear everything" and erase
    the book's corrections and locks (2026-12-26-web-4). An explicit empty string still clears
    that one field; ``null`` is accepted as the same thing.
    """
    if not isinstance(raw, dict):
        return None, "'fields' must be an object of metadata fields; nothing was changed."
    if not any(field in raw for field in FIELDS):
        return None, ("'fields' names none of " + ", ".join(FIELDS) + "; nothing was changed.")
    for field in FIELDS:
        if field not in raw:
            continue
        value = raw[field]
        if value is None or isinstance(value, str):
            continue
        if field == "authors" and isinstance(value, (list, tuple)) and all(
                isinstance(item, str) for item in value):
            continue
        return None, f"'{field}' must be text; nothing was changed."
    return normalise(raw), ""


def custom_fields(data: dict) -> set[str]:
    """Which fields carry an override, for the "custom" marker in the UI."""
    return {field for field in FIELDS if (data or {}).get(field)}


def apply(book: dict, data: dict) -> dict:
    """Return a copy of an Audnex ``book`` payload with the overrides written in.

    Shaped exactly like the catalog payload, so every existing reader (write_ffmetadata,
    write_abs_metadata, the filing layout) picks the override up without knowing it exists.
    """
    data = normalise(data or {})
    merged = deepcopy(book or {})
    if not data:
        return merged

    if data.get("title"):
        merged["title"] = data["title"]
    if data.get("authors"):
        merged["authors"] = [{"name": name} for name in data["authors"]]
    if data.get("narrator"):
        merged["narrators"] = [{"name": name} for name in split_names(data["narrator"])]

    if data.get("series") or data.get("series_index"):
        series = dict(merged.get("seriesPrimary") or {})
        if data.get("series"):
            series["name"] = data["series"]
        if data.get("series_index"):
            series["position"] = data["series_index"]
        # a series index with no series anywhere is meaningless - drop it rather than write junk
        if series.get("name"):
            merged["seriesPrimary"] = series
    return merged


#: Q-B12 detail.match["series_source"]: where the series a book is shown and filed under came from
SERIES_AUDNEX = "audnex"  # Audnex seriesPrimary - what the tag writer uses
SERIES_CATALOG = "catalog"  # the Audible search value: Audnex gave none (or was never asked)
SERIES_OVERRIDE = "override"  # the operator's series or series index


def series_of(match: dict, data: dict) -> tuple[str, str, str]:
    """(series, sequence, source) for a recorded ``detail.match`` with the overrides on top.

    The one place the panel, the Match column and the series shelf get a book's series from. It
    puts the recorded catalogue value through ``apply`` - the step convert_unit puts Audnex
    ``seriesPrimary`` through before the tags are written - so none of them can say something the
    file does not. A row recorded before Q-B12 has no ``series_source``: its value is Audible's.
    """
    match = match if isinstance(match, dict) else {}
    data = normalise(data or {})
    name = str(match.get("series") or "").strip()
    position = str(match.get("sequence") or "").strip()
    source = str(match.get("series_source") or SERIES_CATALOG)
    merged = apply({"seriesPrimary": {"name": name, "position": position}} if name else {}, data)
    primary = merged.get("seriesPrimary") or {}
    if not primary.get("name"):
        return "", "", ""
    if data.get("series") or data.get("series_index"):
        source = SERIES_OVERRIDE
    return str(primary["name"]).strip(), str(primary.get("position") or "").strip(), source


def describe(data: dict) -> dict:
    """Flatten overrides for display: every field as the string the operator typed."""
    data = normalise(data or {})
    return {
        "title": data.get("title", ""),
        "authors": SEPARATOR.join(data.get("authors", [])) if data.get("authors") else "",
        "narrator": data.get("narrator", ""),
        "series": data.get("series", ""),
        "series_index": data.get("series_index", ""),
    }

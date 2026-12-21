"""replay: the owner's past decisions as a release check (see docs/match-testing.md).

Every unit in a state DB that carries an ``asin_override`` is an edition somebody already decided.
Each one is rebuilt exactly as ``import`` rebuilds a corpus row (``bench.corpus_row_from_db``),
matched **without** its pin through the bench's own row path (``bench.evaluate_row``: ``match_unit``,
the ingest retry, the COLLECTION tier, ``choose_action`` at the configured tolerance) against the
frozen catalog, and sorted by what the matcher would do on its own:

  same        it would convert/remux unseen, onto the owner's ASIN
  wrong_auto  it would convert/remux unseen onto a *different* ASIN  (the dangerous case; exit 1)
  ambiguous   it would not convert unseen (hold or review), whichever edition it leans to
  unknown     it cannot be judged offline: the frozen cache lacks a lookup, or the row cannot be
              rebuilt, or the matcher raised. Listed, never a failure.

Nothing here writes: the DB is opened ``mode=ro`` with ``query_only`` on, the catalog is the frozen
cache, and ``bench.sealed`` makes any network call raise.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path

from . import bench

SAME, WRONG_AUTO, AMBIGUOUS, UNKNOWN = "same", "wrong_auto", "ambiguous", "unknown"
#: the order they print in: the dangerous one first
STATUSES = (WRONG_AUTO, AMBIGUOUS, UNKNOWN, SAME)


@dataclass
class Replayed:
    key: str
    status: str
    #: the ASIN in the DB's asin_override: what was decided
    owner_asin: str
    #: what the matcher picks on its own ("" for no pick)
    pick: str = ""
    tier: str = ""
    decision: str = ""
    #: why the row is not judged (unknown) or why the matcher holds it (ambiguous), in words
    reason: str = ""
    #: "" the operator set the pin; "download" the app set it itself (it is not a decision the owner made)
    pin_source: str = ""
    title: str = ""
    flags: str = ""


def open_readonly(db_path: str) -> sqlite3.Connection:
    """The state DB, read-only. ``as_uri`` percent-escapes the path, so a ``?`` or ``#`` in it is safe."""
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    db = sqlite3.connect(uri, uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only = ON")
    return db


def decided_rows(db_path: str) -> list[tuple[dict, str]]:
    """(corpus row, pin_source) for every unit with a non-empty asin_override, in path order."""
    db = open_readonly(db_path)
    try:
        out = []
        for r in db.execute("SELECT * FROM units WHERE path IS NOT NULL AND path != '' "
                            "AND TRIM(COALESCE(asin_override, '')) != '' ORDER BY path"):
            row = bench.corpus_row_from_db(r)
            row["pin"] = row["pin"].strip()
            # a DB older than PROVENANCE has no pin_source column: every pin there is the operator's
            source = r["pin_source"] if "pin_source" in r.keys() else ""
            out.append((row, source or ""))
        return out
    finally:
        db.close()


def classify(out: bench.Outcome, owner_asin: str) -> tuple[str, str]:
    """(status, reason) for one evaluated row."""
    if out.skipped:
        return UNKNOWN, f"row cannot be rebuilt: {out.skipped}"
    if out.error:
        return UNKNOWN, out.error
    if out.decision in ("convert", "remux"):
        if out.pick == owner_asin:
            return SAME, ""
        return WRONG_AUTO, f"would {out.decision} {out.pick} unseen"
    if not out.pick:
        why = "no pick"
    elif out.pick == owner_asin:
        why = "leans to the owner's edition"
    else:
        why = f"leans to {out.pick}"
    parts = [f"would not convert unseen ({out.decision or 'review'}): {why}"]
    if out.reasons:
        parts.append("limited by " + ", ".join(out.reasons))
    if out.runtime == "disagree":
        parts.append(f"runtime {out.rt_delta}%")
    return AMBIGUOUS, "; ".join(parts)


def replay(db_path: str, catalog_data: dict | None = None) -> list[Replayed]:
    """Run every decided unit through the current matcher against the frozen catalog."""
    decided = decided_rows(db_path)
    frozen = bench.FrozenCatalog(bench.load_catalog() if catalog_data is None else catalog_data)
    results = []
    with bench.sealed(frozen):
        for row, pin_source in decided:
            owner = row["pin"]
            label = bench.Label("asin", (owner,), "pin")
            try:
                out = bench.evaluate_row(row, label, frozen)
            except Exception as exc:  # one odd row must not hide the rest; it is listed as unknown
                results.append(Replayed(row["key"], UNKNOWN, owner, reason=f"{type(exc).__name__}: {exc}",
                                        pin_source=pin_source))
                continue
            status, reason = classify(out, owner)
            if status == UNKNOWN:  # what the matcher said with an answer missing is an artefact, not a result
                results.append(Replayed(row["key"], status, owner, reason=reason, pin_source=pin_source,
                                        flags=";".join(sorted(set(out.flags)))))
                continue
            product = out.match.product if out.match else None
            results.append(Replayed(
                row["key"], status, owner, out.pick, out.tier, out.decision, reason, pin_source,
                (product.title if product else "") or "", ";".join(sorted(set(out.flags)))))
    return results


def counts(results: list[Replayed]) -> dict[str, int]:
    return {s: sum(r.status == s for r in results) for s in STATUSES}


def exit_code(results: list[Replayed]) -> int:
    """1 iff the matcher would automatically pick an edition the owner did not."""
    return 1 if any(r.status == WRONG_AUTO for r in results) else 0


def render_json(results: list[Replayed], show_all: bool = False) -> str:
    shown = [r for r in results if show_all or r.status != SAME]
    shown.sort(key=lambda r: (STATUSES.index(r.status), r.key))
    return json.dumps([asdict(r) for r in shown], indent=2, ensure_ascii=False)


def render_text(results: list[Replayed], show_all: bool = False) -> str:
    n = counts(results)
    lines = [f"replay: {len(results)} decided unit(s): " + ", ".join(f"{n[s]} {s}" for s in STATUSES)]
    tolerance, where = bench.runtime_tolerance()
    lines.append(f"  runtime tolerance {tolerance:.0%} ({where}); frozen catalog, no network")
    for status in STATUSES:
        rows = sorted((r for r in results if r.status == status), key=lambda r: r.key)
        if not rows or (status == SAME and not show_all):
            continue
        lines.append("")
        lines.append(f"{status.upper()} ({len(rows)})")
        for r in rows:
            pick = f"{r.pick} {r.tier}/{r.decision}" if r.pick else (r.tier or "no pick")
            tag = f"  [pin set by the app: {r.pin_source}]" if r.pin_source else ""
            lines.append(f"  {r.key}{tag}")
            lines.append(f"      owner {r.owner_asin}  matcher {pick}" + (f"  {r.title}" if r.title else ""))
            if r.reason:
                lines.append(f"      {r.reason}")
    lines.append("")
    lines.append("REPLAY: " + (f"FAIL, {n[WRONG_AUTO]} wrong_auto" if n[WRONG_AUTO] else "ok, no wrong_auto"))
    return "\n".join(lines)

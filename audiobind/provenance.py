"""PROVENANCE: the app must not doubt a book it chose itself.

The watcher picks an ASIN for a wishlist book, hands that torrent to qBittorrent and records the ASIN
and the torrent's hash on the wishlist row. When the files land in /ingest the unit used to be matched
from its folder name alone, and the app then graded down the very book it had fetched.

This module is the one missing link: **which ASIN did we download into this ingest path?** The answer
is written onto the unit as an ordinary ASIN pin (``units.asin_override``, marked
``pin_source = "download"``) before it is matched, and the existing pin machinery does the rest.

The claim map
-------------
Built from the wishlist rows in ``downloading`` / ``downloaded`` that carry a torrent hash, and ONE
read-only qBittorrent request (``QbitClient.places``) for all of those hashes together - never one per
unit, and none at all when no wishlist row has a download to claim. For each finished torrent the
``content_path`` is made relative to the torrent's own ``save_path`` (qBittorrent and Audiobind each
spell the downloads folder in their own container paths; what they share is what lies under it), and
that relative path is the claim: ``Author - Title`` or ``Single File.m4b``, never the root itself.

A claim applies to an ingest unit when it names the unit's own folder or an ancestor of it. It does
not apply when the claimed path holds more than one unit (one ASIN cannot be several books), and a
path claimed by two or more wishlist rows is a conflict: nothing is pinned, the unit is held with a
note naming each candidate. A claim on one part folder inside a grouped unit is checked against the
files the unit owns: it never pins the whole book alone, but two different ASINs across the unit's
files are the same conflict.

Incomplete torrents are remembered by hash and relative path until the client confirms completion.
2026-12-27-core-1: that holds after the wishlist row goes - removed because another copy reached the
library, re-queued, or moved on. State records such a torrent (``TRACKED_TORRENT_PREFIX``) and every
recorded incomplete path is read, so the torrent is still asked about in the same one request and its
files stay deferred until qBittorrent reports it complete. A finished torrent without a row pins nothing.
qBittorrent being down, unconfigured or answering badly gives an empty claim map and one log line;
known incomplete paths stay deferred. A unit with no claim or known incomplete path behaves as before.

2026-12-29-core-3: the scan reads the client before it lists the folder, so a torrent handed to the
client after that read is in no map. ``Claims.refresh()`` reads state again after discovery and before
each ingest unit; only a hash the last read did not cover sends a second request, and a path that
completed only then is relisted before it is checked.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from . import ingest, watcher
from .state import TRACKED_TORRENT_PREFIX, WISHLIST_DOWNLOADED, WISHLIST_DOWNLOADING

log = logging.getLogger("audiobind")

#: wishlist states whose row has a torrent in qBittorrent that may already have written files
CLAIMING_STATES = (WISHLIST_DOWNLOADING, WISHLIST_DOWNLOADED)
INCOMPLETE_PREFIX = "ingest_incomplete:"


@dataclass
class Claim:
    """What the wishlist says was downloaded into one unit's path."""

    #: wishlist ASINs, in a stable order; exactly one is a pin, two or more is a conflict
    asins: list[str] = field(default_factory=list)
    titles: dict[str, str] = field(default_factory=dict)

    @property
    def conflict(self) -> bool:
        return len(self.asins) > 1

    @property
    def asin(self) -> str:
        return self.asins[0] if len(self.asins) == 1 else ""


def _relative(place: dict) -> str:
    """A torrent's content path made relative to its save path, "/"-joined; "" when it cannot be
    (a different spelling, the save path itself, a ``..``) - such a torrent claims nothing."""
    content = PurePosixPath(str(place.get("content_path") or "").replace("\\", "/"))
    base = PurePosixPath(str(place.get("save_path") or "").replace("\\", "/"))
    try:
        parts = content.relative_to(base).parts
    except ValueError:
        return ""
    if not parts or any(part in ("", ".", "..") for part in parts):
        return ""
    return "/".join(parts)


def unit_rel(unit, root: str) -> str:
    """The unit's own path under the ingest root, "/"-joined; "" when it is not inside it."""
    try:
        relative = os.path.relpath(unit.path, root)
    except ValueError:
        return ""
    parts = PurePosixPath(relative.replace(os.sep, "/")).parts
    if not parts or parts[0] == "..":
        return ""
    return "/".join(parts)


class Claims:
    """The claim map for one scan (or one manual re-check). Loaded once, before discovery in a scan
    or on demand for a manual re-check - a failure is remembered and logged once.

    ``units``: this scan's ingest units, used to tell a claim over one book from a claim over several;
    left out, the ingest folder is listed (read-only) the first time a claim needs it."""

    def __init__(self, state, units=None):
        self.state = state
        self.units = units
        self._loaded = False
        #: claimed relative path -> [{"asin", "title"}]
        self.by_path: dict[str, list[dict]] = {}
        #: active wishlist torrent's meta key -> last known incomplete relative path
        self.incomplete: dict[str, str] = {}
        #: 2026-12-29-core-3: every torrent hash the last client read covered, and the paths of those
        #: it reported complete - a torrent handed to the client after that read is in neither
        self.watched: set[str] = set()
        self.done: dict[str, str] = {}
        #: paths that completed only in a refresh(): their files may have been listed before then
        self.late: set[str] = set()

    # ------------------------------------------------------------------ building
    def load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        try:
            self.by_path = self._read()
        except Exception as exc:  # noqa: BLE001 - whatever it is, ingest goes on without claims
            log.warning("provenance: could not read where wishlist downloads were saved (%s) - "
                        "unclaimed, non-deferred units are matched by name this scan", exc)
            self.by_path = {}

    def _watching(self) -> tuple[list[dict], set[str], dict[str, str], dict[str, str]]:
        """(claiming rows, their hashes, recorded incomplete paths, tracked torrents) from state."""
        rows = [r for r in self.state.wishlist_all()
                if r["status"] in CLAIMING_STATES and (r.get("torrent_hash") or "").strip()]
        hashes = {r["torrent_hash"].strip().lower() for r in rows}
        # 2026-12-27-core-1: a torrent is watched until the client says it is complete, whether or not
        # a wishlist row still names it - one that left its row, and every recorded incomplete path
        recorded = {k: v for k, v in self.state.get_meta_prefixed(INCOMPLETE_PREFIX).items() if v}
        tracked = {k[len(TRACKED_TORRENT_PREFIX):]: k
                   for k, v in self.state.get_meta_prefixed(TRACKED_TORRENT_PREFIX).items() if v}
        return rows, hashes, recorded, tracked

    def refresh(self) -> bool:
        """2026-12-29-core-3: re-read the client when a torrent was handed to it after load().

        A scan loads before it lists the ingest folder; a torrent added in between was in no map, so
        its first playable track read as a finished book. Only state is read unless a hash appeared
        that the last client read did not cover - then the client is asked again, the new torrent's
        path is deferred while incomplete, and a path that completed only now is kept in ``late``
        (its files may have been listed before it finished; the caller relists them). True when the
        client was read again."""
        if not self._loaded:
            self.load()
            return False
        try:
            _rows, hashes, recorded, tracked = self._watching()
        except Exception as exc:  # noqa: BLE001 - the snapshot already taken still applies
            log.warning("provenance: could not re-read wishlist downloads (%s)", exc)
            return False
        if not (hashes | {k[len(INCOMPLETE_PREFIX):] for k in recorded} | set(tracked)) - self.watched:
            return False
        before = dict(self.done)
        try:
            self.by_path = self._read()
        except Exception as exc:  # noqa: BLE001 - the claims already read stand for this scan
            log.warning("provenance: could not ask about a download sent during this scan (%s)", exc)
            return False
        self.late.update(rel for digest, rel in self.done.items() if before.get(digest) != rel)
        return True

    def _read(self) -> dict[str, list[dict]]:
        rows, hashes, recorded, tracked = self._watching()
        orphans = sorted(({k[len(INCOMPLETE_PREFIX):] for k in recorded} | set(tracked)) - hashes)
        if not rows and not orphans:
            return {}  # nothing was downloaded for the wishlist: no reason to ask qBittorrent anything
        keys = {digest: INCOMPLETE_PREFIX + digest for digest in hashes | set(orphans)}
        self.incomplete = recorded
        # 2026-12-29-core-3: refresh() asks again only for a hash not covered here - once, even when
        # the client is unset or down (known incomplete paths stay deferred either way)
        self.watched = set(keys)
        if watcher.client_kind() != "qbittorrent" or not watcher.qbit_url().strip():
            log.info("provenance: no qBittorrent address set - wishlist downloads are matched by name only")
            return {}
        client = watcher.make_client()
        try:
            places = client.places([r["torrent_hash"] for r in rows] + orphans)
        finally:
            try:
                client.logout()
            except Exception:  # noqa: BLE001 - best effort, as everywhere else
                pass
        by_path: dict[str, list[dict]] = {}
        updates = {}
        watched = [(r["torrent_hash"].strip().lower(), r) for r in rows] + [(o, None) for o in orphans]
        for digest, row in watched:
            place = places.get(digest)
            if not place:
                continue  # keep any earlier incomplete observation until completion is confirmed
            rel = _relative(place)
            key = keys[digest]
            if float(place.get("progress") or 0) != watcher.DONE_PROGRESS:
                if rel and self.incomplete.get(key) != rel:
                    self.incomplete[key] = updates[key] = rel
                continue
            if rel:
                self.done[digest] = rel
            if self.incomplete.pop(key, None):
                updates[key] = None
            if digest in tracked:
                updates[tracked[digest]] = None  # complete: no longer watched on its own
            if rel and row is not None:  # a torrent without a row is complete, but names no ASIN
                by_path.setdefault(rel, []).append({"asin": row["asin"], "title": row["title"]})
        if updates:
            self.state.set_meta_many(updates)
        return by_path

    # ------------------------------------------------------------------ asking
    def _ingest_units(self):
        if self.units is None:
            self.units = ingest.discover()
        return self.units

    def deferred(self, unit) -> bool:
        """An incomplete torrent overlaps this unit, including a group of part folders."""
        self.load()
        return self._overlaps(unit, self.incomplete.values())

    def completed(self, unit) -> bool:
        """A torrent was confirmed complete in this unit's path."""
        self.load()
        return self._overlaps(unit, self.by_path)

    def completed_late(self, unit) -> bool:
        """A torrent in this unit's path completed only in a refresh(), after the folder was listed."""
        return self._overlaps(unit, self.late)

    @staticmethod
    def _overlaps(unit, paths) -> bool:
        root = ingest.configured_dir()
        if not root or not paths:
            return False
        rel = unit_rel(unit, root)
        if rel:
            return any(rel == p or rel.startswith(p + "/") or p.startswith(rel + "/") for p in paths)
        if os.path.abspath(unit.path) == os.path.abspath(root):
            # Sibling part folders can be grouped at the ingest root itself. Compare the
            # group's actual files so an incomplete torrent inside it is still deferred.
            relatives = [os.path.relpath(f, root).replace(os.sep, "/") for f in unit.files]
            return any(r == p or r.startswith(p + "/") for r in relatives for p in paths)
        return False

    def for_unit(self, unit) -> Claim | None:
        """The claim on this unit, or None (unclaimed - nothing changes for it).

        A claim on the unit's own path or an ancestor of it pins. 2026-12-23-matching-14: a claim
        inside the unit - one part folder of a grouped book, including a group at the ingest root -
        is matched against the files the unit actually owns. It covers only some of them, so on its
        own it never pins, but it is weighed: two different ASINs across a unit's files are a
        conflict, and the unit is held."""
        root = ingest.configured_dir()
        if not root:
            return None
        rel = unit_rel(unit, root)
        owned = _owned(unit, root)
        if not rel and not owned:
            return None
        self.load()
        claim, pins = Claim(), set()
        for path, entries in self.by_path.items():
            if rel and (rel == path or rel.startswith(path + "/")):
                holders = [u for u in self._ingest_units() if (r := unit_rel(u, root))
                           and (r == path or r.startswith(path + "/"))]
                pinning = True
            elif _under(owned, path):
                holders = [u for u in self._ingest_units() if _under(_owned(u, root), path)]
                pinning = False
            else:
                continue
            if len(holders) > 1:
                continue  # this download holds several books: it cannot name one of them
            for entry in entries:
                if pinning:
                    pins.add(entry["asin"])
                if entry["asin"] not in claim.asins:
                    claim.asins.append(entry["asin"])
                    claim.titles[entry["asin"]] = entry["title"]
        if claim.conflict or pins:
            return claim
        return None  # nothing, or one ASIN over only part of the unit's files: matched as before


def _owned(unit, root: str) -> list[str]:
    """The unit's own files under the ingest root, "/"-joined relative paths."""
    owned = []
    for path in unit.files:
        try:
            relative = os.path.relpath(path, root).replace(os.sep, "/")
        except ValueError:
            continue
        if relative != "." and relative != ".." and not relative.startswith("../"):
            owned.append(relative)
    return owned


def _under(files: list[str], path: str) -> bool:
    return any(f == path or f.startswith(path + "/") for f in files)


# ---------------------------------------------------------------------------- the notes
def _hours(value: float) -> str:
    return f"{float(value):.1f}h"


def _label(title: str, asin: str) -> str:
    return f'Downloaded as "{title}" ({asin})'


def conflict_note(claim: Claim) -> str:
    """Two or more wishlist rows claim this path: nothing is pinned, a person picks."""
    named = ", ".join(f'"{claim.titles.get(a) or a}" ({a})' for a in claim.asins)
    return (f"{len(claim.asins)} wishlist downloads landed in this folder: {named}. "
            "Set the right ASIN on the book to continue.")


#: 2027-01-01-ux-3: conflict_note, read back so the screen can explain the hold as a question of which
#: book the folder holds (it used to fall through to "Runtime differs" and "Press Convert")
_CONFLICT_NOTE = re.compile(
    r"^(?P<n>\d+) wishlist downloads landed in this folder: (?P<named>.*?)\. "
    r"Set the right ASIN on the book to continue\.",
    re.S,
)
_CONFLICT_NAMED = re.compile(r'"(?P<title>.*?)" \((?P<asin>[^()\s]+)\)(?:, (?=")|$)', re.S)


def is_conflict_note(note: str) -> bool:
    return bool(_CONFLICT_NOTE.match((note or "").strip()))


def conflict_claims(note: str) -> list[tuple[str, str]]:
    """The (asin, title) pairs a conflict_note names, in its order; [] for any other note. A title
    conflict_note had to stand in with the ASIN comes back as ""."""
    found = _CONFLICT_NOTE.match((note or "").strip())
    if not found:
        return []
    pairs = [(m.group("asin"), m.group("title")) for m in _CONFLICT_NAMED.finditer(found.group("named"))]
    return [(asin, "" if title == asin else title) for asin, title in pairs]


def gone_note(asin: str) -> str:
    return f"the catalogue entry we downloaded ({asin}) is gone"


_UNREACHABLE_MARK = "could not be reached to look up the edition we downloaded"


def unreachable_catalogue_note(asin: str) -> str:
    return (f"the catalogue {_UNREACHABLE_MARK} ({asin}) - it will be retried on the next scan")


def is_unreachable_note(note: str) -> bool:
    """True for the note above; the advice text reads it the way it reads B2's refusal note."""
    return _UNREACHABLE_MARK in (note or "")


def contradiction_note(title: str, asin: str, local_hours: float, edition_hours: float) -> str:
    """The files' length disagrees with the edition we downloaded."""
    if edition_hours <= 0:
        return (f"{_label(title, asin)} - this file is {_hours(local_hours)} and the catalogue lists no "
                "runtime for that edition. Is this the right file?")
    return (f"{_label(title, asin)} - this file is {_hours(local_hours)} and that edition is "
            f"{_hours(edition_hours)}. Is this the right file?")


def held_runtime_reason(note: str, asin: str) -> str:
    """Recognise the two persisted download-pin runtime stops, including pre-upgrade notes."""
    prefix = f'({asin}) - '
    if not note.startswith('Downloaded as "') or prefix not in note:
        return ""
    message = note.rsplit(prefix, 1)[1]
    match = re.match(r"this file is ([0-9.]+h) and that edition is ([0-9.]+h)", message)
    if match:
        return f"Runtime mismatch: files {match[1]}, pinned edition {match[2]}"
    match = re.match(r"that edition is ([0-9.]+h) and this file is ([0-9.]+h)", message)
    if match and "cut-down reading" in message:
        return f"Runtime mismatch: files {match[2]}, pinned edition {match[1]}"
    return ""


def resolved_note(resolved: dict) -> str:
    """AB-EDITION-RESOLVE: the download pin was moved to the one edition of the same work that fits the
    files. Both editions' lengths and the file's, to the hundredth: the deciding numbers, not a summary."""
    tolerance = round(float(resolved.get("tolerance") or 0) * 100)
    return (f"{_label(resolved.get('from_title', ''), resolved.get('from_asin', ''))} - that edition is "
            f"{float(resolved.get('from_hours') or 0):.2f}h and this file is "
            f"{float(resolved.get('file_hours') or 0):.2f}h. \"{resolved.get('title', '')}\" "
            f"({resolved.get('asin', '')}) is {float(resolved.get('hours') or 0):.2f}h, the only edition of "
            f"this book by {resolved.get('author', '')} within {tolerance}% of the file - "
            "pinned to it instead.")


def abridged_hold_note(blocked: dict) -> str:
    """AB-EDITION-GUARD: the only edition that fits the files is a cut-down reading and the download pin
    is not - the pin was kept. Both editions with their lengths, the file's length and both ASINs,
    then the action.

    AB-EDITION-GUARD-B: ``signal`` says what is known. "length": the edition is materially shorter than
    the pin, and the note says "cut-down reading" with both numbers - never "abridged", which nothing
    said. "label" (or a detail stored before pass B, which has no signal): the catalogue or the title
    calls that edition abridged.

    2026-12-25-ux-3: the action is :func:`cut_down_recovery` - the same steps the Wishlist row shows
    (it carries this note) and docs/using.md give."""
    label = _label(blocked.get('from_title', ''), blocked.get('from_asin', ''))
    asin, title = blocked.get('asin', ''), blocked.get('title', '')
    hours = float(blocked.get('hours') or 0)
    from_hours = float(blocked.get('from_hours') or 0)
    file_hours = float(blocked.get('file_hours') or 0)
    if blocked.get("signal") == "length":
        return (f"{label} - that edition is {from_hours:.2f}h and this file is {file_hours:.2f}h. "
                f"The only edition this file fits is \"{title}\" ({asin}) at {hours:.2f}h against the "
                f"{from_hours:.2f}h this book is listed at - a cut-down reading, not another edition of "
                f"the same book, so it was not re-pinned to {asin}. " + cut_down_recovery())
    return (f"{label} - that edition is {from_hours:.2f}h and this file is {file_hours:.2f}h. The only "
            f"edition that fits is \"{title}\" ({asin}) at {hours:.2f}h, which the catalogue labels "
            f"abridged, so this download looks like a cut-down reading and was not re-pinned to {asin}. "
            + cut_down_recovery())


def cut_down_recovery(client: str = "") -> str:
    """2026-12-25-ux-3: how to replace a held cut-down download with the full reading. A held download's
    Wishlist row is ``downloaded``, so it offers Re-queue (Retry is only for not found / error rows).
    Removing the book in Audiobind deletes nothing from the watch folder and leaves the torrent seeding,
    so the copy has to go in the download client first, or Re-queue fetches a second one beside it.
    ``client``: the download client's name; "" = the one the watcher is set to use."""
    client = client or watcher.client_label()
    return (f"To fetch the full reading, first remove this torrent and its files in {client}: removing "
            f"the book in Audiobind keeps the files in the watch folder and the torrent seeding in "
            f"{client}. Then press Re-queue on its Wishlist row - without that first step, Re-queue can "
            "send a second copy beside this one.")


def narrator_conflict_note(file_narrator: str, asin: str, catalog_narrators) -> str:
    """AB-NARRATOR-MATCH: the files name a narrator and the HIGH pick is read by someone else - the
    owner decides which recording this is. Both names, the way each side spells them."""
    theirs = " and ".join(n for n in (catalog_narrators or []) if n)
    return (f"this file is read by {file_narrator}, and {asin} is read by {theirs}. "
            "Is this the right recording?")


def unreadable_note(title: str, asin: str, unreadable: int) -> str:
    if unreadable:
        what = f"{unreadable} of its files could not be read"
    else:
        what = "its length could not be measured"
    return f"{_label(title, asin)} - {what}, so it cannot be checked against that edition."


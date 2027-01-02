"""A book is not a directory: discover book *units* on disk and guess what they are.

A unit is either one directory holding audio, a loose audio file, or several sibling
part/disc folders that together make up a single title (``Book/Part 1``, ``Book/Disc 2``).
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .state import INGEST_KEY_PREFIX, SOURCE_INGEST, SOURCE_LIBRARY
from .util import (
    NOISE_RE,
    PART_RE,
    SEQ_RE,
    SERIES_DIR_RE,
    STOPWORDS,
    clean,
    collection_name,
    natkey,
    norm,
    norm_letters,
)

log = logging.getLogger("audiobind")

AUDIO_EXT = {".mp3", ".m4b", ".m4a", ".mp4", ".aac", ".flac", ".ogg", ".opus", ".wav", ".wma"}


#: state keys starting with this belong to ingest rows, never to library folders
RESERVED_KEY_PREFIX = "ingest:"

# relpath() never produces either spelling. Keep literal hash paths and synthetic
# buckets apart from one another and from the ambiguous historical hash keys.
LITERAL_HASH_PREFIX = "././"
BUCKET_SEPARATOR = "//#"
#: AB-MULTIBOOK-SPLIT: the bucket of a book split out of a flat folder holding several books
BOOK_BUCKET_PREFIX = "book:"
#: a folder with more audio files than this is never split (and never tag-read for it)
SPLIT_MAX_FILES = 400


def split_unit_key(key: str) -> tuple[str, str, str]:
    """Source path, separator and bucket for a relative state key (including legacy keys)."""
    if BUCKET_SEPARATOR in key:
        return key.partition(BUCKET_SEPARATOR)
    if key.startswith(LITERAL_HASH_PREFIX):
        return key[len(LITERAL_HASH_PREFIX):], "", ""
    return key.partition("#")


#: never handed to ffmpeg: a line break starts a new concat-list directive, NUL truncates
UNSAFE_PATH_CHARS = {"\n": "a line break", "\r": "a carriage return", "\x00": "a NUL byte"}
#: the start of the note on a book held for an unsafe name (advice.py keys off it)
UNSAFE_NOTE = "unsafe file name"
#: 2026-12-24-support-2: the start of the note on a book held because a disc or part of it is
#: unreadable or missing (advice.py keys off it)
INCOMPLETE_NOTE = "incomplete book"


def unsafe_path_reason(unit: BookUnit) -> str:
    """'' when every path of this book is safe to give ffmpeg, else the hold note."""
    for text in (unit.path, unit.parent, unit.rel_path, *(p.name for p in unit.parts), *unit.files):
        for char, label in UNSAFE_PATH_CHARS.items():
            if char in (text or ""):
                shown = (text or "").replace("\n", "\\n").replace("\r", "\\r").replace("\x00", "\\0")
                return f"{UNSAFE_NOTE}: {os.path.basename(shown) or shown} contains {label}"
    return ""


@dataclass
class Part:
    name: str
    files: list[str]


@dataclass
class BookUnit:
    path: str
    name: str
    parent: str
    parts: list[Part]
    author_guess: str = ""
    title_guess: str = ""
    series_guess: str = ""
    #: 2026-12-30-matching-2: the book's position in ``series_guess`` when the layout numbers it
    #: ("Author/Realm/02 - The Kingdom", "Realm - 02 - The Kingdom"): canonical ("02" -> "2"), else ""
    series_position_guess: str = ""
    #: set when several part-buckets (or the parent's own audio) share one parent folder:
    #: the unit is then keyed ``<parent>//#<key>`` so it cannot collide with its siblings,
    #: and it owns only its part folders - never the shared parent
    key: str = ""

    @property
    def rel(self) -> str:
        return self.rel_path

    #: relative to the root this unit was discovered under: LIBRARY_ROOT for a library unit,
    #: INGEST_DIR for an ingest unit (see ``source``)
    rel_path: str = ""
    source: str = SOURCE_LIBRARY
    #: "(Read by Jeff Hays)" in the name: the narrator, never mistaken for the author
    narrator_guess: str = ""
    #: the swapped reading when both sides of "A - B" look equally like a name ("Past Tense - Lee
    #: Child"); the matcher asks the catalog which reading is a real book
    alt_author_guess: str = ""
    alt_title_guess: str = ""
    #: The pipeline supplies a source-root check for every media read.
    resolve_media: Callable[[str], str] = field(default=str, compare=False, repr=False)

    #: an ASIN found in brackets in an ingest name ("In Too Deep [B0CLGF5CFH]"); a candidate the
    #: matcher checks against the title, never a pin
    asin_hint: str = ""
    #: possible old spellings, which require owner review if an old row still exists
    legacy_keys: tuple[str, ...] = ()
    #: 2026-12-24-support-2: the hold note when one of this book's folders, or an entry in one,
    #: could not be read - its files are then not all here. Never converted while set.
    listing_error: str = ""
    #: 2026-12-24-support-2: the hold note when the part ordinals have a gap ("Disc 1", "Disc 3")
    part_gap: str = ""

    @property
    def state_key(self) -> str:
        """This unit's row in the state DB, namespaced by source."""
        if self.source == SOURCE_INGEST:
            return INGEST_KEY_PREFIX + self.rel_path
        return self.rel_path

    @property
    def files(self) -> list[str]:
        return [f for part in self.parts for f in part.files]

    @property
    def n_files(self) -> int:
        return len(self.files)

    @property
    def multi_part(self) -> bool:
        return len(self.parts) > 1


def audio_listing(directory: str) -> tuple[list[str], list[str] | None]:
    """(audio files, names of entries that could not be read) of one folder.

    2026-12-24-support-2: a failed stat costs only that entry, never the folder's other tracks,
    and is reported so the book it belongs to can be held. The names are None when the folder
    itself could not be listed.
    """
    found, failed = [], []
    try:
        with os.scandir(directory) as entries:
            for e in entries:
                try:
                    if e.is_file() and os.path.splitext(e.name)[1].lower() in AUDIO_EXT:
                        found.append(e.path)
                except OSError:
                    failed.append(e.name)
    except OSError:
        return [], None
    return sorted(found, key=lambda p: natkey(os.path.basename(p))), failed


def audio_files(directory: str) -> list[str]:
    return audio_listing(directory)[0]


def _unreadable_leaf(path: str, parent: str) -> dict:
    """A folder (or entry) that could not be read: no files, only a name that may be a book's part.

    group() never makes a unit of one; it marks the unit whose part set it would have joined.
    """
    name = os.path.basename(path)
    if os.path.splitext(name)[1].lower() in AUDIO_EXT:
        name = os.path.splitext(name)[0]
    return {"path": path, "name": name, "parent": parent, "files": [], "unreadable": True}


def _listed_leaves(dirpath: str, parent: str, ignore: list[str], loose: bool = False) -> list[dict]:
    """The leaves one folder contributes: itself when it holds audio, and an unreadable leaf for the
    folder or for each entry in it that could not be read. ``loose`` lists its audio as loose files."""
    files, failed = audio_listing(dirpath)
    if failed is None:
        return [] if loose else [_unreadable_leaf(dirpath, parent)]
    leaves = [_unreadable_leaf(os.path.join(dirpath, name), dirpath) for name in failed
              if not _skip(name, ignore)]
    if loose:
        return [{"path": path, "name": os.path.splitext(os.path.basename(path))[0], "parent": dirpath,
                 "files": [path], "loose": True} for path in files] + leaves
    if files:
        leaf = {"path": dirpath, "name": os.path.basename(dirpath), "parent": parent, "files": files}
        if failed:
            leaf["unread"] = [os.path.join(os.path.basename(dirpath), name) for name in failed]
        leaves.insert(0, leaf)
    elif failed:
        # every track it holds may be among the entries that failed: it may be a part of its own
        leaves.insert(0, _unreadable_leaf(dirpath, parent))
    return leaves


def _skip(name: str, ignore: list[str]) -> bool:
    """Hidden directories are always ignored; the list adds exact names to skip."""
    if name.startswith("."):
        return True
    return any(name == entry for entry in ignore if not entry.startswith("."))


def group_key(name: str) -> str:
    """Text of a folder name with part markers and digits removed.

    Handles CamelCase runs like ``StoneColdUnabridgedPart1`` where \\b-anchored regexes
    never fire: markers and digits are stripped as plain substrings. Returns "" when the
    name was nothing but a marker (``Disc1``), so the caller can key on the parent instead.
    Letters of every script are kept, so "Война Part 1" and "Мир Part 2" key apart.
    """
    return _group_key(name, norm_letters)


def _group_key(name: str, fold: Callable[[str], str]) -> str:
    stripped = PART_RE.sub(" ", name)
    stripped = NOISE_RE.sub(" ", stripped)
    stripped = re.sub(r"\d+", " ", stripped)
    return fold(stripped)


def discover(root: str | Path, ignore: list[str]) -> list[dict]:
    """Every directory that directly contains audio, plus loose audio files."""
    root = str(root)
    leaves, loose, unlisted = [], [], []

    def walk_error(exc: OSError) -> None:
        # 2026-12-24-support-2: a folder the walk could not enter is reported, never skipped silently
        # 2026-12-24-support-10: nor the root itself - an unlistable root is a failed scan, not an
        # empty library, so it raises with the path instead of returning no books
        if not exc.filename or os.path.abspath(exc.filename) == os.path.abspath(root):
            raise OSError(exc.errno, f"library root cannot be listed: {exc.strerror or exc}", root) from exc
        log.warning("scan: cannot list %s (%s) - nothing inside it was scanned", exc.filename,
                    exc.strerror or exc)
        unlisted.append(_unreadable_leaf(str(exc.filename), os.path.dirname(str(exc.filename))))

    for dirpath, dirnames, _ in os.walk(root, onerror=walk_error):
        dirnames[:] = sorted(d for d in dirnames if not _skip(d, ignore))
        if os.path.abspath(dirpath) == os.path.abspath(root):
            loose.extend(_listed_leaves(dirpath, root, ignore, loose=True))
        else:
            leaves.extend(_listed_leaves(dirpath, os.path.dirname(dirpath), ignore))
    return leaves + unlisted + loose


#: key suffix for a bucket whose folder names were nothing but part markers (``Disc 1``);
#: group_key() strips every "part" substring, so no real key can ever equal it
MARKER_KEY = "parts"


def _bucket_name(member_name: str) -> str:
    """'Foo Part 1' -> 'Foo': the shared book name of a part-bucket, for display and guessing."""
    marker = _part_marker(member_name)
    if marker is None:
        return member_name
    base = member_name[:marker.start()] + " " + member_name[marker.end():]
    stripped = re.sub(r"\s+", " ", base).strip(" -_.,")
    return stripped or member_name


#: a part marker with its number: "Disc 2", "CD1", "Part 03", "Pt. 4", "...UnabridgedPart1". Not
#: "Vol 2" (CORE-05b): a volume number names a book of its own, so "Saga Vol 1" and "Saga Vol 2"
#: never merge; it stays in the base, which keeps "Saga Vol 1 Part 1/2" apart from Vol 2's parts
_MARKER_RE = re.compile(r"(part|pt|disc|disk|cd)\s*\.?\s*(\d+)", re.I)


def _part_marker(name: str) -> re.Match | None:
    """The last real part marker in a folder (or loose file) name, or None.

    A marker starts a word ("Disc 1", "Book-CD2") or a CamelCase run ("StoneColdPart1"); inside a
    word it is not one ("Transcript 2", "Concept 3").
    """
    found = None
    for match in _MARKER_RE.finditer(name):
        before = name[match.start() - 1] if match.start() else ""
        if not before.isalpha() or (before.islower() and name[match.start()].isupper()):
            found = match
    return found


def _part_base(name: str, marker: re.Match, fold: Callable[[str], str] = norm_letters) -> str:
    """The name without its part marker, every other digit kept: "Foo 2 Part 1" -> "foo 2"."""
    return fold(NOISE_RE.sub(" ", name[: marker.start()] + " " + name[marker.end():]))


def _leaf_bytes(leaf: dict) -> int:
    total = 0
    for path in leaf["files"]:
        try:
            total += os.path.getsize(path)
        except OSError:
            continue
    return total


def _is_part_set(members: list[dict]) -> bool:
    """True when marked siblings can be the successive parts of one book (CORE-05b).

    Their ordinals must all differ. The 6× spread across all part sizes is a sanity bound,
    not an estimate of how even the parts are. If the spread cannot be measured, use the
    naming evidence alone.
    """
    if len(members) < 2:
        return True
    ordinals = {int(_part_marker(m["name"]).group(2)) for m in members}
    if len(ordinals) != len(members):
        return False
    sizes = [_leaf_bytes(member) for member in members]
    smallest = min(sizes)
    return smallest == 0 or max(sizes) <= 6 * smallest


def _bucket_keys(key: str, base: str) -> tuple[str, str]:
    """(old_key, bucket_key) of a bucket from its group_key() key and its part-base evidence."""
    old_key = MARKER_KEY if key.startswith("g:") else key
    return old_key, old_key if base == ("" if key.startswith("g:") else key) else f"{old_key}#{base}"


def _bucket_id(leaf: dict) -> tuple[str, str, str]:
    """(parent, key, evidence): the bucket group() puts a leaf in."""
    key = group_key(leaf["name"]) or ("g:" + norm(os.path.basename(leaf["parent"])))
    marker = _part_marker(leaf["name"])
    evidence = "base:" + _part_base(leaf["name"], marker) if marker else "alone:" + leaf["path"]
    return leaf["parent"], key, evidence


def _some(names: list[str], shown: int = 3) -> str:
    """'a, b, c and 2 more': a short list for a hold note."""
    names = sorted(dict.fromkeys(names), key=natkey)
    text = ", ".join(names[:shown])
    return f"{text} and {len(names) - shown} more" if len(names) > shown else text


def _part_gap(members: list[dict]) -> str:
    """The hold note when a part set's ordinals skip a number, or start above 1; else ''.

    Disc 1 and Disc 3 group (their ordinals differ), but the book they make has no Disc 2.
    """
    if len(members) < 2:
        return ""
    ordinals = sorted(int(_part_marker(m["name"]).group(2)) for m in members)
    missing, expected = [], min(ordinals[0], 1)
    for ordinal in ordinals:
        while expected < ordinal and len(missing) <= 3:
            missing.append(str(expected))
            expected += 1
        expected = ordinal + 1
    if not missing:
        return ""
    word = _part_marker(members[0]["name"]).group(1)
    found = ", ".join(str(n) for n in ordinals[:6]) + (", ..." if len(ordinals) > 6 else "")
    shown = ", ".join(missing[:3]) + (", ..." if len(missing) > 3 else "")
    return f"{INCOMPLETE_NOTE}: {word} {shown} missing - found {word} {found}"


def group(leaves: list[dict]) -> list[BookUnit]:
    """Bucket sibling part directories into single book units.

    CORE-05: siblings share a unit only on positive multi-part evidence - each carries a part
    marker (disc/part/cd + number; a volume number is a book's own), their names are identical once
    that marker is removed (any other digit is content: "Dune 1" and "Dune 2" are two books), their
    ordinals differ, and their measured sizes fit the sixfold spread bound (_is_part_set).
    Anything else is a unit of its own. Shared buckets use both pieces of grouping evidence
    so their identities do not depend on the other buckets present.

    2026-12-24-support-2: a leaf marked ``unreadable`` (a folder or entry discover() could not
    read) is never a unit; the unit it would have joined, and any unit with an entry it could not
    read, carries a ``listing_error``. A part set whose ordinals have a gap carries a ``part_gap``.
    """
    unreadable = [leaf for leaf in leaves if leaf.get("unreadable")]
    leaves = [leaf for leaf in leaves if not leaf.get("unreadable")]
    buckets: dict[tuple[str, str, str], list[dict]] = {}
    for leaf in leaves:
        buckets.setdefault(_bucket_id(leaf), []).append(leaf)
    unread: dict[tuple[str, str, str], list[str]] = {}
    for leaf in unreadable:
        unread.setdefault(_bucket_id(leaf), []).append(os.path.basename(leaf["path"]))
    for bucket_id in list(buckets):
        members = buckets[bucket_id]
        if bucket_id[2].startswith("base:") and not _is_part_set(members):
            del buckets[bucket_id]
            for member in members:
                alone = (bucket_id[0], bucket_id[1], "alone:" + member["path"])
                buckets[alone] = [member]
                # 2026-12-31-support-2: an unreadable leaf of the split set may be any one of these
                # books' missing part, so every unit made from the split carries it
                if bucket_id in unread:
                    unread.setdefault(alone, []).extend(unread[bucket_id])

    # a parent is shared when it holds more than one bucket, or holds audio of its own
    # (it is then a leaf itself, and would get the very same path as the bucket)
    per_parent: dict[str, int] = {}
    for parent, _key, _evidence in buckets:
        per_parent[parent] = per_parent.get(parent, 0) + 1
    leaf_paths = {leaf["path"] for leaf in leaves if not leaf.get("loose")}
    units: list[BookUnit] = []
    for (parent, key, evidence), members in buckets.items():
        base = evidence[len("base:"):] if evidence.startswith("base:") else ""
        old_key, bucket_key = _bucket_keys(key, base)
        legacy = {old_key, base}
        # keys from before grouping kept non-Latin letters: a re-keyed bucket still meets its old rows
        marker = _part_marker(members[0]["name"])
        prior_key = _group_key(members[0]["name"], norm) or "g:"
        prior_base = _part_base(members[0]["name"], marker, norm) if base else ""
        prior_old_key, prior_bucket_key = _bucket_keys(prior_key, prior_base)
        if prior_bucket_key != bucket_key:
            legacy |= {prior_bucket_key, prior_old_key, prior_base}
        # a part set plays in ordinal order: "Disc 1" before "CD 2", whatever the marker words
        # sort to (_is_part_set guarantees each member has a marker and the ordinals differ)
        if evidence.startswith("base:"):
            members.sort(key=lambda m: int(_part_marker(m["name"]).group(2)))
        else:
            members.sort(key=lambda m: natkey(os.path.basename(m["path"])))
        single = len(members) == 1
        shared = not single and (
            per_parent[parent] > 1 or parent in leaf_paths or any(m.get("loose") for m in members)
        )
        if single:
            path, name = members[0]["path"], os.path.basename(members[0]["path"])
        elif shared:
            path, name = parent, _bucket_name(members[0]["name"])
        else:
            path, name = parent, os.path.basename(parent)
        unit = BookUnit(
            path=path,
            name=name,
            parent=parent,
            parts=[Part(name=os.path.basename(m["path"]), files=m["files"]) for m in members],
            key=bucket_key if shared else "",
            legacy_keys=tuple(sorted(legacy - {""})) if shared else (),
        )
        missing = unread.get((parent, key, evidence), []) + [n for m in members for n in m.get("unread", [])]
        if missing:
            unit.listing_error = f"{INCOMPLETE_NOTE}: could not read {_some(missing)}"
        if evidence.startswith("base:"):
            unit.part_gap = _part_gap(members)
        units.append(unit)
    units.sort(key=lambda u: (u.path, u.key))
    return units


def owned_paths(unit: BookUnit) -> list[str]:
    """What a unit owns on disk - the only things Delete may remove.

    A single-folder unit owns its folder; a loose file owns itself. A multi-part unit owns
    its part folders (or part files), plus the parent only when nothing else lives there:
    no other sub-folders and no audio of its own, so the parent is just this book's wrapper.
    """
    if not unit.multi_part:
        return [unit.path]
    parts = [os.path.join(unit.parent, p.name) for p in unit.parts]
    if unit.key:
        return parts
    mine = {p.name for p in unit.parts}
    try:
        with os.scandir(unit.parent) as entries:
            others = [
                e.name
                for e in entries
                if (e.is_dir(follow_symlinks=False) and e.name not in mine)
                or (e.is_file() and os.path.splitext(e.name)[1].lower() in AUDIO_EXT)
            ]
    except OSError:
        return parts
    return parts if others else [unit.parent]


def files_under(paths: list[str]) -> set[str]:
    """Every file at or below these paths (symlinks are not followed)."""
    found: set[str] = set()
    for target in paths:
        if os.path.isfile(target) or os.path.islink(target):
            found.add(os.path.abspath(target))
            continue
        for dirpath, _dirs, files in os.walk(target):
            found.update(os.path.abspath(os.path.join(dirpath, f)) for f in files)
    return found


def foreign_audio(unit: BookUnit, paths: list[str]) -> list[str]:
    """Audio under ``paths`` that is not one of this unit's own files - another book's."""
    mine = {os.path.abspath(f) for f in unit.files}
    return sorted(
        f for f in files_under(paths) if os.path.splitext(f)[1].lower() in AUDIO_EXT and f not in mine
    )


def discover_units(root: str | Path, ignore: list[str]) -> list[BookUnit]:
    root = Path(root)
    return _name_units(group(discover(root, ignore)), root)


def _group_per_torrent(leaves: list[dict], root: str | Path) -> list[BookUnit]:
    """group() run separately inside each direct child of the ingest root.

    2026-12-24-support-5: each direct child is its own download, so ``Dune Part 1`` and ``Dune Part 2``
    side by side in the watch folder are two books, never one part set keyed on the root. Loose
    files are left out, as discover_ingest_units() makes each of them a book of its own.
    """
    torrents: dict[str, list[dict]] = {}
    for leaf in leaves:
        if not leaf.get("loose"):
            top = os.path.relpath(leaf["path"], root).split(os.sep)[0]
            torrents.setdefault(top, []).append(leaf)
    return [unit for members in torrents.values() for unit in group(members)]


def discover_ingest_units(root: str | Path, ignore: list[str]) -> list[BookUnit]:
    """Book units inside the torrent folders directly under the ingest root. Read-only.

    Every direct child folder holding audio (at any depth inside it) is a candidate book; the
    library's own grouping then runs unchanged inside it, so ``Torrent/CD1`` + ``Torrent/CD2``
    is one book, keyed on the torrent folder. A torrent of ONE audio file lands as a bare file
    in the ingest root (``Title (Unabridged).m4b``): each such direct child file is a book of
    its own, keyed on the file name, never grouped with its neighbours (each is a separate
    torrent). Hidden entries and the IGNORE names are skipped. Nothing here (or anywhere else)
    ever writes, moves or deletes under the ingest root.
    """
    root = Path(root)
    if not root.is_dir():
        return []
    leaves = discover(root, ignore)
    units = _group_per_torrent(leaves, root)
    for leaf in leaves:
        filename = os.path.basename(leaf["path"])
        if not leaf.get("loose") or _skip(filename, ignore):
            continue
        units.append(
            BookUnit(
                path=leaf["path"],
                name=leaf["name"],  # the file name without its extension
                parent=str(root),
                parts=[Part(name=filename, files=list(leaf["files"]))],
            )
        )
    units.sort(key=lambda u: (u.path, u.key))
    units = _name_units(units, root, ingest=True)
    for unit in units:
        unit.source = SOURCE_INGEST
    return units


def is_single_file(unit: BookUnit) -> bool:
    """A unit that is one bare audio file (its path is the file itself, not a folder)."""
    return len(unit.files) == 1 and os.path.abspath(unit.path) == os.path.abspath(unit.files[0])


def library_path_key(path: str | Path, root: Path) -> str:
    """The scanner's base state key for a source path, before grouping suffixes."""
    relative = os.path.relpath(path, root)
    if relative == os.curdir:
        relative = os.path.basename(os.path.abspath(path))
    if "#" in relative:
        return LITERAL_HASH_PREFIX + relative
    return "./" + relative if relative.startswith(RESERVED_KEY_PREFIX) else relative


def _lone_part_stem(unit: BookUnit) -> str:
    """The part folders' book name when a lone part set's wrapper does not name that book; else ''.

    2026-12-24-support-4: ``Frank Herbert/{Dune Part 1, Dune Part 2}`` is keyed and owned by
    ``Frank Herbert``, but the book is "Dune". "Disc 1" has no name of its own, and a wrapper that
    already names the book ("The Stand (Unabridged)/The Stand Part 1") keeps guessing from itself.
    """
    if unit.key or not unit.multi_part:
        return ""
    first = unit.parts[0].name
    stem = _bucket_name(first)
    wanted = norm_letters(clean(stem))
    if stem == first or not wanted:
        return ""
    wrapper = norm_letters(clean(os.path.basename(os.path.abspath(unit.path))))
    return "" if f" {wanted} " in f" {wrapper} " else stem


def _name_units(units: list[BookUnit], root: Path, ingest: bool = False) -> list[BookUnit]:
    """Give each grouped unit its rel_path (unique under ``root``) and its name guesses.

    ``ingest`` units guess from a bare file's name without its extension, and every name
    segment goes through clean_torrent_name first; library units are named exactly as they
    always were.
    """
    for unit in units:
        rel_dir = os.path.relpath(unit.path, root)
        unit.rel_path = library_path_key(unit.path, root)
        guess_path = ""
        legacy = os.path.basename(os.path.abspath(unit.path)) if rel_dir == os.curdir else rel_dir
        if legacy.startswith(RESERVED_KEY_PREFIX):
            legacy = "./" + legacy
        if unit.key:
            # A redundant slash cannot occur in a literal relpath. Use the real parent
            # even when the group lives directly under the root.
            unit.rel_path = f"{rel_dir}{BUCKET_SEPARATOR}{unit.key}"
            if unit.rel_path.startswith(RESERVED_KEY_PREFIX):
                unit.rel_path = "./" + unit.rel_path
            unit.legacy_keys = tuple(f"{legacy}#{key}" for key in (unit.legacy_keys or (unit.key,)))
            # Guess from the bucket's own name, with the parent folder as context.
            guess_path = unit.name if rel_dir == os.curdir else os.path.join(rel_dir, unit.name)
        elif unit.rel_path.startswith(LITERAL_HASH_PREFIX):
            unit.legacy_keys = (legacy,)
            guess_path = rel_dir
        stem = _lone_part_stem(unit)
        if stem:
            # 2026-12-24-support-4: a lone "Dune Part 1/2" set guesses as its shared twin does
            guess_path = stem if rel_dir == os.curdir else os.path.join(rel_dir, stem)
        if ingest and is_single_file(unit):
            guess_path = unit.name
        _guess(unit, guess_path, ingest=ingest)
    return units


def _walked_dir(root: str, parts: tuple[str, ...], ignore: list[str]) -> str | None:
    """``root/parts`` as discover()'s os.walk would reach it, or None when the walk never enters it.

    Each step is matched by name in its parent's listing, as the walk lists it: a hidden or ignored
    name, a symlink (never descended) or an unreadable parent stops it there.
    """
    path = root
    for name in parts:
        try:
            with os.scandir(path) as entries:
                entry = next((e for e in entries if e.name == name), None)
            if entry is None or _skip(name, ignore) or not entry.is_dir() or entry.is_symlink():
                return None
        except OSError:
            return None
        path = os.path.join(path, name)
    return path


def _scoped_leaves(root: str, ignore: list[str], rel: str) -> tuple[list[dict], set[str]]:
    """(leaves, parents): the discover() leaves that decide the unit keyed ``rel``.

    2026-12-19-web-13: group() buckets a leaf only with its siblings, so a unit depends on nothing
    but the leaves under its own parent and whether that parent holds audio itself. The unit keyed
    ``rel`` names a source path P: a single leaf at P has P's folder as its parent, a grouped unit
    has P as its parent. Listing those two folders instead of walking the whole root gives the very
    same units for every parent in ``parents``; units of any other parent are incomplete and must be
    dropped by the caller.
    """
    source = split_unit_key(rel)[0]
    if source.startswith(LITERAL_HASH_PREFIX):  # "././a#b" spells a literal path, see library_path_key
        source = source[len(LITERAL_HASH_PREFIX):]
    parts = Path(source).parts
    if any(part in ("/", "..") for part in parts):
        return [], set()
    leaves: dict[str, dict] = {}
    parents = set()
    for scope in dict.fromkeys((parts[:-1], parts)):  # shallowest first: walk order within a bucket
        parent = _walked_dir(root, scope, ignore)
        if parent is None or parent in parents:
            continue
        parents.add(parent)
        try:
            with os.scandir(parent) as entries:
                names = []
                for entry in entries:
                    try:
                        if entry.is_dir():
                            names.append(entry.name)
                    except OSError:
                        continue
        except OSError:
            continue
        for name in sorted(n for n in names if not _skip(n, ignore)):
            path = os.path.join(parent, name)
            if os.path.islink(path):
                continue
            # 2026-12-24-support-2: unreadable folders and entries are listed as discover() lists them
            for leaf in _listed_leaves(path, parent, ignore):
                leaves.setdefault(leaf["path"], leaf)
        if scope:
            # whether the parent is a leaf itself decides whether its bucket is shared
            for leaf in _listed_leaves(parent, os.path.dirname(parent), ignore):
                leaves.setdefault(leaf["path"], leaf)
        else:
            for leaf in _listed_leaves(parent, root, ignore, loose=True):
                leaves[leaf["path"]] = leaf
    return list(leaves.values()), parents


def find_unit(root: str | Path, ignore: list[str], rel: str) -> BookUnit | None:
    """The unit on disk whose rel_path is ``rel``, or None.

    The same answer as searching discover_units(), from the one or two folders that can hold it
    (_scoped_leaves): a manual action on one book must not walk the whole library.
    """
    root = Path(root)
    leaves, parents = _scoped_leaves(str(root), ignore, rel)
    units = [u for u in group(leaves) if u.parent in parents]
    return next((u for u in _name_units(units, root) if u.rel_path == rel), None)


def find_ingest_unit_under(root: str | Path, ignore: list[str], rel: str) -> BookUnit | None:
    """discover_ingest_units()'s unit whose rel_path is ``rel``, or None, read as find_unit() reads."""
    root = Path(root)
    if not root.is_dir():
        return None
    leaves, parents = _scoped_leaves(str(root), ignore, rel)
    units = [u for u in _group_per_torrent(leaves, root) if u.parent in parents]
    for leaf in leaves:
        filename = os.path.basename(leaf["path"])
        if leaf.get("loose") and not _skip(filename, ignore):
            units.append(BookUnit(path=leaf["path"], name=leaf["name"], parent=str(root),
                                  parts=[Part(name=filename, files=list(leaf["files"]))]))
    unit = next((u for u in _name_units(units, root, ingest=True) if u.rel_path == rel), None)
    if unit is not None:
        unit.source = SOURCE_INGEST
    return unit


def _leaf_bucket_keys(leaf: dict) -> set[str]:
    """The bucket keys group() gives a shared part set holding this leaf: today's, and the spelling
    from before grouping kept non-Latin letters. Empty for a leaf with no part marker, which is
    always a unit of its own and so never in a shared bucket."""
    marker = _part_marker(leaf["name"])
    if marker is None:
        return set()
    _parent, key, evidence = _bucket_id(leaf)
    prior_key = _group_key(leaf["name"], norm) or "g:"
    return {_bucket_keys(key, evidence[len("base:"):])[1],
            _bucket_keys(prior_key, _part_base(leaf["name"], marker, norm))[1]}


def bucket_present(root: str | Path, ignore: list[str], rel: str, *, loose: bool = True,
                   split_files: list[str] | None = None) -> bool | None:
    """Whether a part folder (or loose part file) of the grouped unit keyed ``rel`` is still on disk.

    2026-12-23-matching-15: the shared parent of ``<parent>//#<bucket>`` outlives the books in it,
    so its existence says nothing about this book's parts. True when a leaf directly under that
    parent belongs to the bucket by name, whether or not it is still shared (a part set left alone
    in its parent is re-keyed, but its source is there); False when the parent was listed and none
    does; None when it cannot be told - the walk never reaches the parent, or the parent or a
    matching entry could not be read. ``loose`` counts audio files directly in a root parent
    (library units; ingest never groups them). Read-only: one listing of the parent, plus one of
    each sub-folder in it.
    """
    source, separator, bucket = split_unit_key(rel)
    if not separator:
        return None
    if source.startswith(LITERAL_HASH_PREFIX):
        source = source[len(LITERAL_HASH_PREFIX):]
    parts = Path(source).parts
    if any(part in ("/", "..") for part in parts):
        return None
    parent = _walked_dir(str(root), parts, ignore)
    if parent is None:
        return None
    if bucket.startswith(BOOK_BUCKET_PREFIX):
        # AB-MULTIBOOK-SPLIT: a book split out of a flat folder: its files are the stored group's,
        # directly in the folder. Without the stored names nothing can be told.
        if not split_files:
            return None
        files, failed = audio_listing(parent)
        if failed is None:
            return None
        names = {os.path.basename(path) for path in files}
        if names & set(split_files):
            return True
        return None if failed else False
    leaves = []
    try:
        with os.scandir(parent) as entries:
            listed = sorted(entries, key=lambda entry: entry.name)
    except OSError:
        return None
    for entry in listed:
        if _skip(entry.name, ignore):
            continue
        try:
            if not entry.is_dir() or entry.is_symlink():
                continue
        except OSError:
            leaves.append(_unreadable_leaf(entry.path, parent))
            continue
        leaves.extend(_listed_leaves(entry.path, parent, ignore))
    if loose and not parts:
        leaves.extend(_listed_leaves(parent, parent, ignore, loose=True))
    unknown = False
    for leaf in leaves:
        if leaf["parent"] != parent or bucket not in _leaf_bucket_keys(leaf):
            continue
        if not leaf.get("unreadable"):
            return True
        unknown = True
    return None if unknown else False


# ------------------------------------------------------------------ name parsing
#: torrent tags: "[v5]", "[CA]", "{ASIN:B00...}" - never part of a title, dropped whole
_TORRENT_TAG_RE = re.compile(r"\[[^\[\]]*\]|\{[^{}]*\}")
#: not part of any Audible title, bracketed or bare
_EDITION_RE = re.compile(r"\(\s*(?:un)?abridged\s*\)|\b(?:un)?abridged\b", re.I)
#: "Book 1: Dune" - SEQ_RE's separators do not include a colon; a letter must still follow
_BOOK_COLON_RE = re.compile(r"^\s*book\s*\d{1,3}(?:\.\d)?\s*:\s*(?=[A-Za-z])", re.I)


def clean_torrent_name(name: str) -> str:
    """``01 Convergence [CA]`` -> ``Convergence``: a torrent folder/file name, ready to parse.

    INGEST ONLY - library folders were named by hand and are never put through this. Drops
    bracketed/braced tags with their contents, Unabridged/Abridged, and a leading sequence
    number using the library's own safe rule (SEQ_RE: 1-3 digits, then a title starting with
    a letter - so ``1984`` and ``2001 A Space Odyssey`` survive). Returns the name tidied but
    otherwise unchanged when stripping would leave nothing.
    """
    text = _TORRENT_TAG_RE.sub(" ", name or "")
    text = _EDITION_RE.sub(" ", text)
    text = re.sub(r"\(\s*\)", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" -_.,;")
    text = SEQ_RE.sub("", _BOOK_COLON_RE.sub("", text))
    text = re.sub(r"\s+", " ", text).strip(" -_.,;")
    return text or re.sub(r"\s+", " ", name or "").strip()


def author_like(text: str | None) -> float:
    """0..1 confidence that a string is a person's name, not a title."""
    if not text:
        return 0.0
    text = text.strip()
    if re.search(r"\d", text) or text.isupper():
        return 0.1
    tokens = [t for t in re.split(r"[\s,]+", text) if t]
    if not 1 <= len(tokens) <= 5:
        return 0.05
    if any(t.lower().strip(".") in STOPWORDS for t in tokens):
        return 0.1
    if re.search(r"\b[A-Za-z]\.[A-Za-z]\.?[A-Za-z]?\.?\b", text):
        return 0.15  # "L.A", "U.S.A" - abbreviations, not people
    score = {1: 0.35, 2: 0.85, 3: 0.8, 4: 0.6, 5: 0.4}.get(len(tokens), 0.1)
    if "," in text and len(tokens) >= 3:
        score = max(score, 0.9)  # "Author One, Author Two"
    capitals = sum(1 for t in tokens if t[:1].isupper())
    if capitals < len(tokens) * 0.6:
        score *= 0.5
    if re.search(r"\b(jr|sr|iii|phd|md)\b", text, re.I):
        score = max(score, 0.8)
    return round(score, 2)


_AUTHOR_SUFFIX_RE = re.compile(r"(?:\s*,\s*|\s+)(?:m\.?d|ph\.?d|jr|sr|ii|iii)\.?$", re.I)
_DOTTED_INITIALS_RE = re.compile(r"^(?:[A-Z]\.[ \t]*)+(?=\s+\S)")


def _author_name(text: str | None) -> str:
    name = clean(text)
    raw = (text or "").rstrip()
    return name + "." if raw.endswith(".") and _AUTHOR_SUFFIX_RE.search(raw) else name


def _author_score(text: str | None, *, folder: bool = False) -> float:
    """Score author candidates without changing the spelling used in the guess."""
    if not text:
        return 0.0
    names = _AUTHOR_SUFFIX_RE.sub("", text).split(",")
    scores = []
    for name in names:
        name = _AUTHOR_SUFFIX_RE.sub("", name.strip())
        initials = _DOTTED_INITIALS_RE.match(name)
        if initials:
            name = name[initials.end():].lstrip()
        words = name.split()
        score = author_like(name)
        if initials and score == 0.35:
            score = 0.85
        if len(names) > 1 and score < 0.6:
            return 0.0
        if folder and (len(words) > 3 or (len(words) == 1 and not name.isalpha())):
            return 0.0
        scores.append(score)
    return min(scores)


#: "(Read by Jeff Hays)" / "(Narrated by ...)": a narrator, not an author
_NARRATOR_RE = re.compile(r"\((?:read|narrated)\s+by\s+([^)]+)\)", re.I)
#: "Dungeon Crawler Carl - 04 - The Gate of the Feral Gods": series, sequence, title
_SERIES_DASH_SEQ_RE = re.compile(
    r"^(?P<series>.+?)\s+-\s+(?P<seq>\d{1,3}(?:\.\d)?)\s*-\s*(?P<title>.+)$")
#: the number SEQ_RE strips from the front of a stem ("02 - ", "Book 3 ", "15.5 ")
_SEQ_NUMBER_RE = re.compile(r"\d{1,3}(?:\.\d)?")
#: an author_like gap below this between the two sides of "A - B" leaves the orientation open
ORIENTATION_AMBIGUITY = 0.15
#: a volume label without a title, in a folder name or at the start of a file stem
_VOLUME_WORD = r"(?:book|vol(?:ume|\.)?|part|pt\.?|disc|cd)"
_VOLUME_MARKER_RE = re.compile(rf"{_VOLUME_WORD}(?:\s*\d+)?", re.I)
_VOLUME_PREFIX_RE = re.compile(rf"^{_VOLUME_WORD}(?:\s*\d+\b|(?=\s*[-–—:_]))\s*[-–—:._,]*\s*", re.I)
#: a bracketed ASIN (B0 + 8) or ISBN-10 in a raw ingest name
_ASIN_HINT_RE = re.compile(r"[\[{(](B0[0-9A-Z]{8}|\d{9}[\dX])[\]})]")


#: AB-NARRATOR-MATCH: "read by" / "narrated by" inside a free-text tag, and what may follow it
_TAG_NARRATOR_PHRASE_RE = re.compile(r"\b(?:read|narrated)\s+by\b[\s:\-–—]*", re.I)
#: where the name after the phrase ends: a line break, a bracket, a bar, or a full stop after a word of
#: two letters or more ("Read by Jeff Hays. (P) 2010" - but "J. Hays" keeps its initial)
_TAG_NARRATOR_END_RE = re.compile(r"[\r\n()\[\]{}|]|(?<=\w\w)\.(?:\s|$)")


def narrator_from_tags(tags: dict) -> str:
    """AB-NARRATOR-MATCH: the narrator a file's embedded tags name explicitly, or "".

    In this order: the ``narrator`` tag (a leading "read by" dropped); then ``composer`` or ``comment``
    only when the value says "read by" / "narrated by" - the name after the phrase. A bare composer or
    artist is never a narrator: m4b files routinely carry the author or a composer there, and a wrong
    narrator would block a right match."""
    tags = tags or {}
    value = str(tags.get("narrator") or "").strip()
    if value:
        return clean(re.sub(r"^\s*(?:read|narrated)\s+by\b[\s:\-–—]*", "", value, flags=re.I)).strip(" .,;:")
    for key in ("composer", "comment"):
        text = str(tags.get(key) or "")
        found = _TAG_NARRATOR_PHRASE_RE.search(text)
        if not found:
            continue
        name = _TAG_NARRATOR_END_RE.split(text[found.end():], maxsplit=1)[0]
        name = clean(name).strip(" .,;:-–—'\"")
        if name:
            return name
    return ""


@dataclass
class _Split:
    author: str | None
    title: str | None
    narrator: str = ""
    #: both sides of the separator, when the split was "A - B": (left, right)
    sides: tuple[str, str] | None = None


def _short_title_on_right(left: str, right: str) -> bool:
    return len(left.split()) >= 2 and right.isalpha() and len(right) <= 12


def _split(name: str) -> _Split:
    text = _author_name(name)
    text = re.sub(r"^\s*\d{1,3}\s*(?:[-–—]\s*|\.(?!\d)\s*)", "", text)
    if not text:
        return _Split(None, None)
    text = SEQ_RE.sub("", text)
    narrator = ""
    read_by = _NARRATOR_RE.search(text)
    if read_by:
        # before the " by " rule, which would make "Jeff Hays)" the author; the rest still parses
        narrator = read_by.group(1).strip()
        text = re.sub(r"\s+", " ", text[: read_by.start()] + " " + text[read_by.end():]).strip(" -;,")
        if not text:
            return _Split(None, None, narrator)
    match = re.search(r"^(?P<title>.+?)\s+by\s+(?P<author>[^-]+?)(?:\s*\(.*\))?$", text, re.I)
    if match and 1 <= len(match.group("author").split()) <= 5:
        return _Split(match.group("author").strip(), match.group("title").strip(), narrator)
    for sep in (" - ", " \u2013 ", " \u2014 ", " -", "- ", "; ", " ; "):
        if sep in text:
            left, right = text.split(sep, 1)
            left, right = left.strip(" -;"), right.strip(" -;")
            if not left or not right:
                continue
            if (not _short_title_on_right(left, right)
                    and _author_score(right) - _author_score(left) >= ORIENTATION_AMBIGUITY):
                return _Split(right, left, narrator, (left, right))
            return _Split(left, right, narrator, (left, right))
    return _Split(None, text, narrator)


_AUDIO_FORMATS = "m4b|m4a|mp3|aac|flac|ogg|wav|aiff|alac"
#: bracketed or dot-attached, a token is a format even when it is also a word ("opus")
_FORMAT_SUFFIX_RE = re.compile(
    rf"(?:\s*[(\[{{]\s*(?:{_AUDIO_FORMATS}|opus)\s*[)\]}}]|\.(?:{_AUDIO_FORMATS}|opus)"
    rf"|\s+(?:{_AUDIO_FORMATS}))\s*$",
    re.I,
)


def strip_format_token(title: str) -> str:
    """``title`` without a container/format token that ends it ("World War Z m4b").

    The rule: strip only the LAST word, only when it is one of m4b m4a mp3 aac flac ogg opus wav
    aiff alac (any case), only when something is left, and only when it stands apart from the
    title - in brackets or parentheses ("Exit Strategy (M4b)"), dot-attached ("Day 1.M4B"), or
    after a space ("World War Z m4b"). So ``m4b`` alone stays ``m4b``, "MP3: The Story of a
    Format" and "Somemp3" keep theirs, and a token in the middle of a title stays. ``opus`` is the
    one token that is also a plain word ("Magnum Opus"): bare it stays, and it goes only when
    bracketed or dot-attached. The separators the removal leaves are trimmed as ``_guess`` trims.
    """
    found = _FORMAT_SUFFIX_RE.search(title or "")
    if not found:
        return title
    rest = clean(title[: found.start()]).strip(" -_,")
    return rest or title


def split_author_title(name: str) -> tuple[str | None, str | None]:
    """Best (author, title) guess from one path segment, correcting 'Title - Author'."""
    split = _split(name)
    return split.author, split.title


def _volume_author(grandparent: str) -> str:
    # Volume layouts can also name a handle such as "Extra26" in the author position.
    name = _author_name(grandparent)
    scored = re.sub(r"^([^\W\d_]+)\d+$", r"\1", name)
    return name if _author_score(scored) >= 0.3 else ""


def _guess(unit: BookUnit, guess_path: str = "", ingest: bool = False) -> None:
    raw_segments = [p for p in Path(guess_path or unit.rel_path).parts if p]
    segments = list(raw_segments)
    if ingest:
        # torrent names carry tags and sequence prefixes; library names never go through this
        segments = [clean_torrent_name(p) for p in segments]
        # clean_torrent_name drops bracketed tags, a real ASIN with them: read it from the raw name
        for raw in reversed(raw_segments):
            hint = _ASIN_HINT_RE.search(raw)
            if hint:
                unit.asin_hint = hint.group(1)
                break
    elif segments:
        # a loose library file is named with its extension: "Island of Glass.m4b"
        base, ext = os.path.splitext(segments[-1])
        if base and ext.lower() in AUDIO_EXT:
            segments[-1] = base
    stem = segments[-1] if segments else unit.name
    parent = segments[-2] if len(segments) > 1 else ""
    grandparent = segments[-3] if len(segments) > 2 else ""

    # "Dungeon Crawler Carl - 04 - The Gate of the Feral Gods": the left side is a series, not an author
    series_stem = ""
    dash_seq = _SERIES_DASH_SEQ_RE.match(clean(stem))
    if dash_seq:
        series_stem = dash_seq.group("series").strip()
        inner = _split(dash_seq.group("title"))
        title_part = inner.title if inner.author is None else clean(dash_seq.group("title"))
        stem_split = _Split(None, title_part, inner.narrator)
    else:
        stem_split = _split(stem)
    author_stem, title_stem = stem_split.author, stem_split.title
    author_parent, title_parent = split_author_title(parent) if parent else (None, None)
    author_grandparent, _ = split_author_title(grandparent) if grandparent else (None, None)
    folder = not is_single_file(unit)
    series = series_stem
    split_left, split_right = stem_split.sides or ("", "")
    short_title = _short_title_on_right(split_left, split_right)

    def usable_author(candidate: str) -> bool:
        return norm(candidate) not in {norm(series_stem), norm(stem_split.narrator)}

    # Capitalization alone cannot disqualify the left side of "JIM STOVALL - Clocks".
    stem_author_score = _author_score(
        split_left.title() if short_title and split_left.isupper() else author_stem
    )
    if not folder and len((author_stem or "").split()) == 1:
        stem_author_score = 0.0
    author = ""
    for candidate, score in (
        (author_stem, stem_author_score),
        (author_parent, _author_score(author_parent)),
        (author_grandparent, _author_score(author_grandparent)),
    ):
        if candidate and score >= 0.3 and usable_author(candidate):
            author = candidate
            break
    if not author:
        parent_name, grandparent_name = _author_name(parent), _author_name(grandparent)
        parent_score = _author_score(parent_name, folder=True) if usable_author(parent_name) else 0.0
        grandparent_score = (
            _author_score(grandparent_name, folder=True) if usable_author(grandparent_name) else 0.0
        )
        numbered = SEQ_RE.match(clean(stem)) is not None
        # A sequence can distinguish a series from a two-word name when both score equally.
        if grandparent_score >= 0.6 and (numbered or grandparent_score > parent_score):
            author = grandparent_name
            series = series or parent_name
        elif parent_score >= 0.6:
            author = parent_name
        elif (parent_score >= 0.3 and parent_name.isalpha() and not grandparent and not numbered
                and not SERIES_DIR_RE.search(parent_name) and norm(parent_name) != norm(title_stem)
                and not _VOLUME_MARKER_RE.fullmatch(clean(stem))):
            author = parent_name

    title = title_stem or ""
    if author and title and norm(title) == norm(author) and title_parent:
        title = title_parent
    title = SEQ_RE.sub("", title)
    title = title.strip(" -_,")
    if not title:
        title = clean(title_parent or parent or stem)

    for candidate in (parent, grandparent):
        if series:
            break
        if candidate and SERIES_DIR_RE.search(candidate) and author_like(candidate) < 0.5:
            series = clean(candidate)

    # Give explicit volume layouts precedence over the generic author/title split.
    left, dash, right = stem.partition(" - ")
    fields = [field.strip() for field in stem.split(";")]
    marker_layout = False
    if (folder and len(fields) in (3, 4) and all(fields) and _VOLUME_MARKER_RE.fullmatch(fields[-2])
            and not _VOLUME_MARKER_RE.fullmatch(fields[-1])):
        marker_layout = True
        series, _, title = fields[-3:]
        author = fields[0] if len(fields) == 4 else ""
    elif folder and _VOLUME_MARKER_RE.fullmatch(left.strip()):
        marker_layout = True
        series = clean(parent)
        parent_author = author if norm(series) == norm(author) else ""
        author = _volume_author(grandparent) or parent_author
        if norm(series) == norm(author):
            series = ""
        title = _NARRATOR_RE.sub("", right) if dash else series

    title = clean(title)
    if folder and ((marker_layout and not title) or _VOLUME_MARKER_RE.fullmatch(title)):
        marker_layout = True
        for file in unit.files:
            title = clean(_VOLUME_PREFIX_RE.sub("", Path(file).stem.strip()))
            if title and not _VOLUME_MARKER_RE.fullmatch(title):
                break
        else:
            title = clean(parent)
            if norm(title) == norm(author) or _VOLUME_MARKER_RE.fullmatch(title):
                title = ""

    # 2026-12-30-matching-2: a numbered book in a series layout keeps the number SEQ_RE stripped from
    # its title - it is the book's position in that series, which the matcher compares
    position = ""
    if series and not marker_layout:
        numbered_stem = SEQ_RE.match(clean(stem))
        if dash_seq:
            position = dash_seq.group("seq")
        elif numbered_stem:
            found = _SEQ_NUMBER_RE.search(numbered_stem.group(0))
            position = found.group(0) if found else ""
    if position:
        value = float(position)
        position = str(int(value)) if value.is_integer() else f"{value:g}"

    unit.author_guess = _author_name(author)
    unit.title_guess = title
    unit.series_guess = series
    unit.series_position_guess = position
    unit.narrator_guess = clean(stem_split.narrator)

    # "Past Tense - Lee Child": both sides look about as much like a name, so the left-is-author
    # default is a coin toss; keep the swapped reading for the matcher to put to the catalog
    if (not marker_layout and not short_title and stem_split.sides and author == author_stem and title_stem
            and (folder or len(title_stem.split()) > 1) and unit.title_guess == clean(title_stem)):
        if (abs(_author_score(split_left) - _author_score(split_right)) < ORIENTATION_AMBIGUITY
                and not (folder and _VOLUME_MARKER_RE.fullmatch(clean(author_stem)))):
            unit.alt_author_guess = clean(title_stem)
            unit.alt_title_guess = clean(author_stem)

    # "World War Z m4b": the folder's container is not part of the book's title, on the library
    # and the ingest path alike (clean_torrent_name leaves a trailing token in place)
    unit.title_guess = strip_format_token(unit.title_guess)


#: a flat folder is several whole books when every file in it is at least this long
COLLECTION_FILE_HOURS = 8
#: disc / part subfolders are the normal shape of one long book, so their bar is much higher
COLLECTION_PART_HOURS = 16


def looks_like_collection(unit: BookUnit, file_hours: list[float]) -> bool:
    """Several whole books sitting in one folder, or a collection-shaped name.

    ``file_hours``: each file's own measured length (empty when any file went unmeasured). Each
    file is judged on its own length, never total / file count: a 15 h book with a 2 h bonus file
    is not two 8.5 h books.
    """
    shortest = min(file_hours) if file_hours else 0.0
    if len(unit.parts) > 1:
        if shortest > COLLECTION_PART_HOURS:
            return True
    elif 1 < unit.n_files <= 20 and shortest > COLLECTION_FILE_HOURS:
        return True
    return collection_name(unit.name if unit.key else os.path.basename(unit.path))


# ------------------------------------------------------------------ splitting a multi-book folder
# AB-MULTIBOOK-SPLIT (docs/multibook-split.md): one flat folder whose own files make up several
# books becomes one unit per book. Files never move; each unit owns a slice of the folder's files.

#: "CD1-05", "Disc 2 - 13": the disc and the track on it
_DISC_TRACK_RE = re.compile(r"\b(?:cd|disc|disk)\s*\.?\s*(\d+)(?:\s*[-_.]\s*(\d+))?\b", re.I)
#: "ch03", "Chapter 12", "Track 3", "Trk07"
_CHAPTER_RE = re.compile(r"\b(?:chapter|chap|ch|track|trk)\s*\.?\s*[-_]?\s*(\d+)\b", re.I)
_LEADING_NUMBER_RE = re.compile(r"^\s*(\d{1,4})(?:\s*[-_.)]\s*|\s+)")
_TRAILING_NUMBER_RE = re.compile(r"[\s\-_.]+(\d{1,4})\s*$")
_EDGE_SEPARATORS = " -_.,;:|/\\"


def _strip_track_markers(stem: str) -> tuple[str, tuple[int, ...]]:
    """``Mistborn 01 - Hero - ch03`` -> (``Mistborn 01 - Hero``, (3,)): the name without its
    track / chapter / disc markers, and the numbers they carried (the file's place in its book).

    A number in the middle of the name is the book's own ("Mistborn 01") and stays. A bare number
    is taken as the track only at the very start ("01 - Hero") or, failing that, the very end.
    """
    numbers: list[int] = []

    def take(match: re.Match) -> str:
        numbers.extend(int(g) for g in match.groups() if g)
        return " "

    text = _DISC_TRACK_RE.sub(take, stem)
    text = _CHAPTER_RE.sub(take, text)
    if not numbers:
        lead = _LEADING_NUMBER_RE.match(text)
        if lead:
            numbers.append(int(lead.group(1)))
            text = text[lead.end():]
        else:
            tail = _TRAILING_NUMBER_RE.search(text)
            if tail:
                numbers.append(int(tail.group(1)))
                text = text[:tail.start()]
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"(?:\s*[-_.,;:|]\s*){2,}", " - ", text)
    return text.strip(_EDGE_SEPARATORS), tuple(numbers)


def _track_order(path: str) -> tuple:
    """Track number when the file name carries one, else the natural name order."""
    base = os.path.basename(path)
    _name, numbers = _strip_track_markers(os.path.splitext(base)[0])
    return (0, numbers, natkey(base)) if numbers else (1, (), natkey(base))


def _group_title_ok(name: str) -> bool:
    return bool(name and norm(name) and clean(clean_torrent_name(name)))


def _partition(files: list[str], values: dict[str, str]) -> list[tuple[str, list[str]]] | None:
    """Group ``files`` by their value, in first-seen order. None unless every file has a value and
    every value is shared by 2+ files: a partial partition is not a partition."""
    buckets: dict[str, list[str]] = {}
    names: dict[str, str] = {}
    for path in files:
        value = values.get(path, "")
        key = norm(value)
        if not key:
            return None
        buckets.setdefault(key, []).append(path)
        names.setdefault(key, value)
    if any(len(members) < 2 for members in buckets.values()):
        return None
    return [(names[key], members) for key, members in buckets.items()]


def split_groups(folder_files: list[str], tag_reader: Callable[[str], dict | None],
                 unit: BookUnit | None = None) -> list[tuple[str, list[str]]] | None:
    """The books one flat folder's audio files make up: [(group name, files in track order)], or None.

    ``tag_reader(path)`` gives a file's tag dict ({} when it has none) or None when the file could
    not be read. Signals, in order: the album tag, a title tag shared by 2+ files, then runs of the
    file name once its track / chapter markers are removed. The first signal that puts EVERY file in
    a group decides; the signals are never mixed in one folder. Fail closed: None unless there are
    at least 2 groups, every file is in exactly one of them, no file was unreadable and every group
    name gives a title. ``unit`` is the folder's unit: one built from part-marked sibling folders
    (or from a shared bucket) is never split.
    """
    if unit is not None and (unit.multi_part or unit.key):
        return None
    files = list(folder_files)
    if len(files) < 2 or len(files) > SPLIT_MAX_FILES or len(set(files)) != len(files):
        return None
    tags: dict[str, dict] = {}
    for path in files:  # one read per file, cached by path
        read = tag_reader(path)
        if read is None:
            return None
        tags[path] = {str(k).lower(): str(v).strip() for k, v in read.items() if v}
    found = _partition(files, {f: clean(tags[f].get("album", "")) for f in files})
    if found is None:
        found = _partition(files, {f: clean(tags[f].get("title", "")) for f in files})
    if found is None:
        stems = {f: _strip_track_markers(os.path.splitext(os.path.basename(f))[0])[0] for f in files}
        found = _partition(files, stems)
        if found is not None:
            found = [(clean(name), members) for name, members in found]
    if found is None or len(found) < 2:
        return None
    if sum(len(members) for _name, members in found) != len(files):
        return None
    if not all(_group_title_ok(name) for name, _members in found):
        return None
    return [(name, sorted(members, key=_track_order)) for name, members in found]


def split_slug(name: str) -> str:
    """The stable key part of a split book: its normalized name."""
    return norm(name).replace(" ", "-")


def split_record(groups: list[tuple[str, list[str]]]) -> list[dict]:
    """The storable form of a split: each group's name and its files' base names."""
    return [dict(name=name, files=[os.path.basename(f) for f in members]) for name, members in groups]


def split_units(folder: BookUnit, record: list[dict]) -> list[BookUnit]:
    """One BookUnit per stored group of ``folder`` (a flat folder's unit), keyed
    ``<rel_dir>//#book:<slug>``. Files that are gone drop out; a group with none left is not a unit."""
    present = {os.path.basename(path): path for path in folder.files}
    units: list[BookUnit] = []
    seen: set[str] = set()
    for group_ in record:
        name = str(group_.get("name", "")).strip()
        slug = split_slug(name)
        files = [present[n] for n in group_.get("files", []) if n in present]
        if not files or not slug or slug in seen:
            continue
        seen.add(slug)
        unit = BookUnit(
            path=folder.path,
            name=name,
            parent=folder.path,
            parts=[Part(name=os.path.basename(folder.path), files=files)],
            key=BOOK_BUCKET_PREFIX + slug,
            rel_path=f"{folder.rel_path}{BUCKET_SEPARATOR}{BOOK_BUCKET_PREFIX}{slug}",
            source=folder.source,
            resolve_media=folder.resolve_media,
            listing_error=folder.listing_error,
        )
        # author and series come from the folders above, as for a part bucket; the title is the group's
        _guess(unit, os.path.join(folder.rel_path, name), ingest=folder.source == SOURCE_INGEST)
        unit.title_guess = name
        units.append(unit)
    return units


def apply_splits(units: list[BookUnit], splits: list[dict], root: str | Path,
                 source: str = SOURCE_LIBRARY) -> tuple[list[BookUnit], list[str]]:
    """Replace each stored-split folder's unit by its book units: (new list, folders to forget).

    ``splits``: dicts with ``folder``, ``source`` and ``groups`` (State.all_splits()). A split for
    another source is ignored. A split is forgotten (second value) only when its folder is gone
    from disk or none of its files remain; a folder that merely could not be read keeps its split
    and its unit. A folder no longer a plain flat folder (part-marked siblings appeared) keeps its
    unit and the split waits.
    """
    by_folder = {u.rel_path: u for u in units if u.source == source and not u.key and not u.multi_part}
    out = list(units)
    forget: list[str] = []
    for split in splits:
        if split.get("source") != source:
            continue
        folder = split["folder"]
        if not os.path.isdir(os.path.join(str(root), folder)):
            forget.append(folder)
            continue
        base = by_folder.get(folder)
        if base is None:
            continue
        books = split_units(base, split["groups"])
        if not books:
            if not base.listing_error:
                forget.append(folder)
            continue
        out = [u for u in out if u is not base] + books
    out.sort(key=lambda u: (u.path, u.key))
    return out, forget

"""The private tracker's acquisition client: the two endpoints the wishlist watcher may automate.

The client does not know which site it talks to. The owner configures the site's URL, the path
of its JSON search endpoint, the path of its torrent download endpoint, the session cookie's name
and its category / freeleech parameters (see ``config.py``, ``TRACKER_*``). This module talks to
exactly those two endpoints:

* search   - the configured search path, POST or GET, answering JSON
* download - the configured download path, ``GET <path>?<param>=<id>`` (plus the configured
  freeleech parameter when a freeleech credit is to be spent)

Nothing else on the site is ever requested, no HTML is ever parsed, and redirects are never
followed (a redirect would be a request to an endpoint nobody authorized). A banned account is
the catastrophic outcome, so every choice here leans conservative.
"""

from __future__ import annotations

import functools
import html
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import NamedTuple

from . import __version__, markers, tracker_route
from .clients.torrentfile import is_complete_torrent
from .config import effective_val
from .matching import adaptation_label, runtime_ok, series_positions
from .state import HOURS_CATALOG, HOURS_USER
from .util import clean, norm, sim

#: Search answers name the same concept differently from site to site, so every field is read
#: through this table: the first spelling that is present (and not empty) wins. Anything that
#: matches none of them is simply absent - never an error. One table, so a new spelling is a
#: one-line change.
FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "id": ("id", "tid", "torrent_id"),
    "name": ("name", "title"),
    "authors": ("author_info", "authors", "author"),
    "narrators": ("narrator_info", "narrators", "narrator"),
    "series": ("series_info", "series"),
    "size": ("size", "size_bytes"),
    "added": ("added", "added_at", "created"),
    "numfiles": ("numfiles", "files", "file_count"),
    "filetype": ("filetype", "format"),
    "category": ("catname", "category", "cat"),
    "tags": ("tags",),
    #: a play length, when the answer carries one (read by ``_hours``; most answers do not)
    "runtime": ("runtime", "duration", "playtime", "length"),
    "snatched": ("my_snatched", "snatched"),
    "free": ("free", "freeleech"),
    "free_tier": ("fl_vip", "freeleech_vip", "fl_premium"),
    "personal_free": ("personal_freeleech", "personal_fl"),
    "restricted": ("vip", "vip_only", "premium_only"),
    #: the answer's own wrapper around the result list
    "rows": ("data", "results", "torrents"),
}

#: an "error" a search answer starts with when the query simply matched nothing
NO_RESULT_ERRORS = ("nothing returned", "no results", "no torrents")
#: an error body that names the search itself ("Your search is only <word>. This is not supported.") is a
#: refused query; a bare "Search returned an error" or "database is down" is not, and keeps its backoff
QUERY_REFUSAL_MARKERS = ("your search", "this is not supported")
_TAG_RE = re.compile(r"<[^>]*>")


def _first(entry: dict, concept: str):
    """The value of the first alias of ``concept`` that is present and not empty, else None."""
    for key in FIELD_ALIASES[concept]:
        value = entry.get(key)
        if value is not None and value != "":
            return value
    return None


def _any_flag(entry: dict, concept: str) -> bool:
    return any(flag(entry.get(key)) for key in FIELD_ALIASES[concept])


@dataclass(frozen=True)
class Endpoints:
    """The two URLs this client may ever request, built from configuration."""

    search_url: str = ""
    download_url: str = ""
    search_method: str = "POST"
    download_param: str = "tid"
    freeleech_param: str = ""
    search_category: str = ""
    #: the JSON document template with {{title}} / {{author}} / {{category}} placeholders
    search_body: str = ""
    #: "json" (a JSON body) or "form" (application/x-www-form-urlencoded); POST only
    search_encoding: str = "json"

    @classmethod
    def build(cls, base_url: str, search_path: str, download_path: str, *, search_method: str = "POST",
              download_param: str = "tid", freeleech_param: str = "", search_category: str = "",
              search_body: str = "", search_encoding: str = "json") -> Endpoints:
        base = str(base_url or "").strip().rstrip("/")
        return cls(
            search_url=base + str(search_path or "").strip() if base and search_path else "",
            download_url=base + str(download_path or "").strip() if base and download_path else "",
            search_method=(str(search_method or "").strip().upper() or "POST"),
            download_param=str(download_param or "").strip() or "tid",
            freeleech_param=str(freeleech_param or "").strip(),
            search_category=str(search_category or "").strip(),
            search_body=str(search_body or "").strip(),
            search_encoding=(str(search_encoding or "").strip().lower() or "json"),
        )


_FALSE_WORDS = {"", "0", "false", "no", "off", "null", "none"}


def flag(value) -> bool:
    """A yes/no field read defensively: JSON true/false, 1/0, "1"/"0", "true"/"false"."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() not in _FALSE_WORDS
    return False


def has_datetime(value) -> bool:
    """A personal freeleech is a datetime when you hold one, else null.
    An empty string, a zero date or a 0/false also mean "none"."""
    if value is None or isinstance(value, bool):
        return bool(value)
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value).strip()
    if text.lower() in _FALSE_WORDS:
        return False
    return not text.startswith("0000-00-00")


def freeleech_decision(entry: dict, can_spend: bool = True) -> tuple[bool, str]:
    """(spend a freeleech credit?, why) for one search result.

    The torrent already costs nothing when it is freeleech for everyone, freeleech for the
    account's tier, or you hold a personal freeleech on it: download WITHOUT the freeleech
    parameter - a credit spent on those is not refunded. Anything else is downloaded WITH it.
    ``can_spend`` False (no freeleech parameter configured) never spends. Exactly one answer per
    torrent; there is no retry with the other one.
    """
    if _any_flag(entry, "free"):
        return False, "already freeleech (free) - no freeleech credit spent"
    if _any_flag(entry, "free_tier"):
        return False, "already freeleech for this account - no freeleech credit spent"
    if any(has_datetime(entry.get(key)) for key in FIELD_ALIASES["personal_free"]):
        return False, "personal freeleech already held - no freeleech credit spent"
    if not can_spend:
        return False, "not freeleech - no freeleech parameter is configured, downloaded without one"
    return True, "not freeleech - downloaded with a freeleech credit"


def download_url(endpoints: Endpoints, tid, use_freeleech: bool) -> str:
    """The download URL for one torrent id; the freeleech parameter only when ``use_freeleech``
    and one is configured."""
    tid = str(tid).strip()
    if not tid.isdigit():
        raise ValueError("a torrent id is a number")
    url = f"{endpoints.download_url}?{endpoints.download_param}={tid}"
    if use_freeleech and endpoints.freeleech_param:
        url += "&" + endpoints.freeleech_param
    return url


# ---------------------------------------------------------------------------- search request
_PLACEHOLDER_RE = re.compile(r"\{\{(title|author|category)\}\}")
_ONLY_PLACEHOLDERS_RE = re.compile(r"^\s*(?:\{\{(?:title|author|category)\}\}\s*)+$")
_OMIT = object()


def _fill(node, values: dict):
    """One template node with its placeholders substituted. Substituting into parsed JSON strings
    (never into the raw text) means a title with quotes or backslashes can never break the document.
    A string that is nothing but placeholders and comes out empty is _OMIT: its object member / list
    item is left out. A string that mixes literal text with placeholders is trimmed and its runs of
    whitespace collapsed, so "{{title}} {{author}}" with no author is just the title."""
    if isinstance(node, str):
        if not _PLACEHOLDER_RE.search(node):
            return node
        text = _PLACEHOLDER_RE.sub(lambda m: values[m.group(1)], node)
        if _ONLY_PLACEHOLDERS_RE.match(node):
            return text.strip() or _OMIT
        return " ".join(text.split())
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            filled = _fill(value, values)
            if filled is not _OMIT:
                out[key] = filled
        return out
    if isinstance(node, list):
        return [item for item in (_fill(item, values) for item in node) if item is not _OMIT]
    return node


def build_search_document(template: str, title: str, author: str = "", category: str = "") -> dict:
    """TRACKER_SEARCH_BODY with {{title}}, {{author}} and {{category}} filled in (the category
    from TRACKER_SEARCH_CATEGORY). Rule for empty values: an object member or list item whose value is
    only placeholders, all empty, is omitted - so an unset category (or a row without an author) drops
    its key instead of sending an empty value. An unparseable template raises TrackerError."""
    try:
        parsed = json.loads(template)
    except (TypeError, ValueError):
        raise TrackerError("TRACKER_SEARCH_BODY is not valid JSON") from None
    if not isinstance(parsed, dict):
        raise TrackerError("TRACKER_SEARCH_BODY must be a JSON object")
    values = {"title": " ".join(str(title or "").split()), "author": " ".join(str(author or "").split()),
              "category": str(category or "").strip()}
    return _fill(parsed, values)


def document_params(document: dict) -> list[tuple[str, str]]:
    """The same document as key=value pairs (GET query, or a form-encoded POST): a list repeats its key, a nested object becomes
    ``key[sub]``, true / false are written as such, null is left out."""
    out: list[tuple[str, str]] = []

    def add(key: str, value) -> None:
        if value is None:
            return
        if isinstance(value, dict):
            for sub, item in value.items():
                add(f"{key}[{sub}]", item)
        elif isinstance(value, list):
            for item in value:
                add(key, item)
        elif isinstance(value, bool):
            out.append((key, "true" if value else "false"))
        else:
            out.append((key, str(value)))

    for key, value in document.items():
        add(str(key), value)
    return out


# ---------------------------------------------------------------------------- search results
#: a body bigger than this is not a search answer or a .torrent; it is not read further
MAX_BODY = 8 * 1024 * 1024

#: file types an audiobook torrent carries. A result must show one of them (or a category
#: name that says audiobook) before it can be picked - defence in depth, so a category filter
#: that matches the wrong section can never get an e-book downloaded with a freeleech credit
#: the formats preferred over mp3 when two candidates otherwise rank the same
M4_TYPES = {"m4b", "m4a"}
AUDIO_TYPES = {"m4b", "mp3", "m4a", "aac", "flac", "ogg", "opus", "wma", "wav", "aax", "mp4"}


@dataclass
class Torrent:
    """One search result, read defensively."""

    tid: str
    name: str = ""
    authors: list[str] = field(default_factory=list)
    narrators: list[str] = field(default_factory=list)
    #: [(series name, sequence)]
    series: list[tuple[str, str]] = field(default_factory=list)
    size: str = ""
    added: str = ""
    numfiles: int = 0
    filetype: str = ""
    category: str = ""
    tags: str = ""
    snatched: bool = False
    #: the play length in hours, 0.0 when the answer carries none or says it in a form ``_hours``
    #: will not guess at. Unknown is never agreement: only ``corroboration`` reads it.
    hours: float = 0.0
    #: the raw entry - freeleech_decision() reads the freeleech fields from it
    raw: dict = field(default_factory=dict, repr=False)
    seeders: int = 0

    @property
    def is_audio(self) -> bool:
        types = set(re.split(r"[\s,;/|]+", self.filetype.lower())) - {""}
        if types & AUDIO_TYPES:
            return True
        return "audiobook" in self.category.lower().replace(" ", "")

    @property
    def is_m4(self) -> bool:
        """An m4b / m4a source (chapters and one file per book) - preferred over mp3 as the last tie-break."""
        return bool(set(re.split(r"[\s,;/|]+", self.filetype.lower())) & M4_TYPES)


def _json_field(value):
    """Author / narrator / series fields may arrive as JSON *strings*; anything odd is empty."""
    if isinstance(value, (dict, list)):
        return value
    if not isinstance(value, str) or not value.strip():
        return {}
    try:
        return json.loads(value)
    except ValueError:
        return {}


def _text(value) -> str:
    return html.unescape(" ".join(str(value).split())) if value is not None else ""


def _names(value) -> list[str]:
    data = _json_field(value)
    items = data.values() if isinstance(data, dict) else data if isinstance(data, list) else []
    out = []
    for item in items:
        if isinstance(item, (list, tuple)):
            item = item[0] if item else ""
        name = _text(item) if isinstance(item, (str, int, float)) else ""
        if name:
            out.append(name)
    return out


def _series(value) -> list[tuple[str, str]]:
    """The series field: {"<id>": ["Series name", "3"]} (tolerates a bare name or a dict)."""
    data = _json_field(value)
    items = data.values() if isinstance(data, dict) else data if isinstance(data, list) else []
    out = []
    for item in items:
        if isinstance(item, (list, tuple)):
            name = _text(item[0]) if item else ""
            seq = _text(item[1]) if len(item) > 1 else ""
        elif isinstance(item, dict):
            name, seq = _text(item.get("name") or item.get("title") or ""), _text(item.get("sequence") or "")
        elif isinstance(item, str):
            name, seq = _text(item), ""
        else:
            continue
        if name:
            out.append((name, seq))
    return out


_CLOCK_RE = re.compile(r"^\s*(\d+):([0-5]?\d)(?::([0-5]?\d))?\s*$")
_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([a-z]+)", re.I)
_UNIT_HOURS = {**dict.fromkeys(("h", "hr", "hrs", "hour", "hours"), 1.0),
               **dict.fromkeys(("m", "min", "mins", "minute", "minutes"), 1 / 60),
               **dict.fromkeys(("s", "sec", "secs", "second", "seconds"), 1 / 3600)}


def _hours(value) -> float:
    """A play length in hours from a clock ("12:06:00", "12:06") or a string that names its units
    ("12h 6m", "12.5 hours", "90 minutes"); 0.0 for anything else. A bare number is NOT read: it
    could be seconds, minutes or hours, and a guess here would be read as corroboration."""
    if not isinstance(value, str):
        return 0.0
    clock = _CLOCK_RE.match(value)
    if clock:
        h, m, s = int(clock.group(1)), int(clock.group(2)), int(clock.group(3) or 0)
        return (h * 3600 + m * 60 + s) / 3600
    parts = _UNIT_RE.findall(value)
    leftover = _UNIT_RE.sub("", value).replace("and", "").replace(",", "").strip()
    if not parts or leftover or any(unit.lower() not in _UNIT_HOURS for _, unit in parts):
        return 0.0
    return sum(float(num) * _UNIT_HOURS[unit.lower()] for num, unit in parts)


def _int(value) -> int:
    if isinstance(value, (list, tuple)):  # a file list instead of a count
        return len(value)
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _rows_key(payload: dict):
    """The key under which the answer carries its result list (None = this is not a result answer)."""
    for key in FIELD_ALIASES["rows"]:
        if key in payload:
            return key
    return None


def parse_search(payload) -> list[Torrent]:
    """The entries of one search answer ({"data": [...]}). An entry without a numeric id is
    dropped; every other field falls back to empty when it is missing or malformed."""
    key = _rows_key(payload) if isinstance(payload, dict) else None
    rows = payload.get(key) if key else None
    if not isinstance(rows, list):
        return []
    out = []
    for entry in rows:
        if not isinstance(entry, dict):
            continue
        tid = str(_first(entry, "id") or "").strip()
        if not tid.isdigit():
            continue
        out.append(
            Torrent(
                tid=tid,
                name=_text(_first(entry, "name") or ""),
                authors=_names(_first(entry, "authors")),
                narrators=_names(_first(entry, "narrators")),
                series=_series(_first(entry, "series")),
                size=_text(_first(entry, "size") or ""),
                added=_text(_first(entry, "added") or ""),
                numfiles=_int(_first(entry, "numfiles")),
                filetype=_text(_first(entry, "filetype") or ""),
                category=_text(_first(entry, "category") or ""),
                tags=_text(_first(entry, "tags") or ""),
                snatched=_any_flag(entry, "snatched"),
                hours=_hours(_first(entry, "runtime")),
                raw=entry,
            )
        )
    return out


# ---------------------------------------------------------------------------- picking one
#: a result's title must be at least this similar to the wishlist title (util.sim, after
#: normalisation). Strictly above sim's 0.85 substring floor, so "Dune" never takes
#: "Dune Messiah"
TITLE_MATCH = 0.90
#: an author on the torrent must match a wishlist author this well
AUTHOR_MATCH = 0.90
#: the lowest title score that corroboration (``corroboration``) can carry over the line. Compared
#: at the two decimals every note prints, so a result shown as "0.78" is a 0.78 ("Missing" against
#: "The Missing" is 7/9 = 0.778). Never a lower bar by itself: it needs an author and a runtime.
CORROBORATED_TITLE_MATCH = 0.78

_BRACKETS_RE = re.compile(r"\s*[\(\[\{][^\)\]\}]*[\)\]\}]")


#: a tracker post may carry two names for the same book - "Private Rogue aka Missing Persons". Both
#: halves are that book's name, so a wishlist row matching either one scores as that name.
_ALIAS_RE = re.compile(r"\s+(?:aka|a\.?k\.?a\.?|also\s+known\s+as)\s+", re.I)
#: ... or a bracketed old title: "Private Rogue (formerly Missing Persons)"
_FORMERLY_RE = re.compile(r"[\(\[]\s*formerly\s+([^\)\]]+?)\s*[\)\]]", re.I)


def alias_segments(name: str) -> list[str]:
    """The names one torrent post gives its book: each side of ``aka`` / ``a.k.a.`` / ``also known as``,
    and the old title in a bracketed ``(formerly ...)``. ``[]`` when the name carries no such separator,
    so a plain name has no segments at all."""
    formerly = [m.strip() for m in _FORMERLY_RE.findall(name)]
    halves = [h.strip() for h in _ALIAS_RE.split(_FORMERLY_RE.sub(" ", name))]
    if len(halves) < 2 and not formerly:
        return []
    return [seg for seg in dict.fromkeys(halves + formerly) if seg]


def _title_variants(title: str, aliases: bool = True) -> list[str]:
    """The title as given, without bracketed tags, and without a subtitle after a colon.

    ``aliases``: an explicit alias ("X aka Y") contributes both names, because the poster is telling
    us the book has two titles and a row may carry either. ``title_match`` turns this off for a torrent's
    name and scores each ``alias_segments`` entry itself, so it can tell which score came from one.
    """
    parts = [title]
    if aliases:
        parts += [half.strip() for half in _ALIAS_RE.split(title) if half.strip()]
    out = []
    for text in parts:
        out += [text, clean(text), _BRACKETS_RE.sub("", text).strip()]
    for text in list(out):
        if ":" in text:
            out.append(text.split(":", 1)[0].strip())
    return [t for t in dict.fromkeys(out) if norm(t)]


class TitleMatch(NamedTuple):
    """``score`` is the best the name earns, ``plain`` what it earns with no alias segment in play, and
    ``segment`` the alias segment that produced ``score`` - ``""`` unless a segment beat ``plain``."""

    score: float
    plain: float
    segment: str


def title_match(wanted: str, found: str) -> TitleMatch:
    """How well a result's name matches a wishlist title, and whether an alias segment made it so. Each
    side is compared in full against the other side's variants (bracketed tags / subtitle dropped) -
    never both sides shortened at once, so "Star Wars: Thrawn" can never match "Star Wars: Heir to the
    Empire". A name that carries an alternate title (``alias_segments``) is also scored per segment, and
    the best of them is the score: the same gates apply to it, no threshold is lowered. Whether an
    alias-only score may stand is ``select_candidate``'s call - it needs corroboration."""
    plain = sim(wanted, found)
    for variant in _title_variants(found, aliases=False):
        plain = max(plain, sim(wanted, variant))
    for variant in _title_variants(wanted):
        plain = max(plain, sim(variant, found))
    best, segment = plain, ""
    for seg in alias_segments(found):
        for variant in _title_variants(seg, aliases=False):
            if sim(wanted, variant) > best:
                best, segment = sim(wanted, variant), seg
    return TitleMatch(best, plain, segment)


def title_score(wanted: str, found: str) -> float:
    """``title_match(...).score``: how well a result's name matches a wishlist title."""
    return title_match(wanted, found).score


def author_ok(wanted: list[str], found: list[str]) -> bool:
    if not wanted:
        return True  # nothing to check against
    return any(sim(w, f) >= AUTHOR_MATCH for w in wanted for f in found)


def _sequence_positions(sequence: str) -> set[str]:
    """The row's catalog sequence as canonical positions ("02", "Book 2" -> {"2"}; a range -> none)."""
    sequence = (sequence or "").strip()
    if sequence[:1].isdigit():
        sequence = f"Book {sequence}"
    return series_positions(sequence)[0] if sequence else set()


def wrong_product(row: dict, name: str, narrators: list[str] | None = None, tags: str = "") -> str:
    """Why a result whose title cleared TITLE_MATCH is still another product than the row wants,
    else "". title_score drops bracketed groups, so "[Summary]", "(Book 1)" or "(Box Set)" never
    weigh on it: they are read here from the result's ORIGINAL name, with the vocabulary matching
    uses (markers.edition_markers, matching.adaptation_label, matching.series_positions).
    ``tags`` is the torrent's tag line: a poster often leaves the name plain and says "Abridged" or
    "Summary" there, so its edition markers count as the result's own.

    - an edition marker (box set, abridged, summary/synopsis/study guide) or an adaptation marker
      (full cast, GraphicAudio, ...) on one side and not the other: another edition;
    - a series position that contradicts the row's (its sequence, or one its title states): another
      volume. Same rule as matching.position_conflict - one side explicit, no position in common.
    """
    titles = [str(row.get("title") or ""), str(row.get("search_title") or "")]
    wanted, found = markers.edition_markers(*titles), markers.edition_markers(name, tags)
    for marker in (markers.SCOPE, markers.ABRIDGED, markers.DERIVATIVE):
        if marker in found and marker not in wanted:
            return f"it is {markers.LABELS[marker]} and the wishlist title is not"
        if marker in wanted and marker not in found:
            return f"the wishlist title is {markers.LABELS[marker]} and it is not"
    # A dramatization often hides in the narrator line: "The Rose and the Thorn" comes twice, one
    # narrated by GraphicAudio and one by Tim Gerard Reynolds, with identical names.
    has, asks = adaptation_label(name, *(narrators or ())), adaptation_label(*titles)
    if has and not asks:
        return f"it is {has} and the wishlist title is not"
    if asks and not has:
        return f"the wishlist title is {asks} and it is not"
    q_strong, q_weak = series_positions(*titles)
    q_strong |= _sequence_positions(str(row.get("sequence") or ""))
    c_strong, c_weak = series_positions(name)
    q, c = q_strong | q_weak, c_strong | c_weak
    if (q_strong or c_strong) and q and c and not q & c:
        def books(nums: set[str]) -> str:
            return " / ".join(f"Book {n}" for n in sorted(nums, key=float))
        return f"it is {books(c)} and the wishlist wants {books(q)}"
    return ""


_ONE_POSITION_RE = re.compile(r"(?:(?:book|vol(?:ume)?|part|no)\.?\s*|#\s*)?\d{1,3}(?:\.\d+)?", re.I)


def _one_position(sequence: str) -> set[str]:
    """A structured sequence that names exactly one position ("2", "02", "Book 2", "#2.5"), canonical,
    else none: a range, a list ("1, 2") or words are not read, so they can never conflict."""
    sequence = (sequence or "").strip()
    return _sequence_positions(sequence) if _ONE_POSITION_RE.fullmatch(sequence) else set()


def series_conflict(row: dict, torrent: Torrent) -> str:
    """Why the torrent's structured ``series`` field says it is another volume of the row's series,
    else "". Only an entry for the SAME series counts (a book can be #3 of one series and #1 of
    another), both sides must name exactly one position, and none of the torrent's entries for that
    series may agree. Anything unread - no series, no sequence, a range - is no conflict."""
    name = str(row.get("series") or "")
    wanted = _one_position(str(row.get("sequence") or ""))
    if not name or not wanted:
        return ""
    found: set[str] = set()
    for series, seq in torrent.series:
        if sim(name, series) >= TITLE_MATCH:
            found |= _one_position(seq)
    if not found or found & wanted:
        return ""
    books = " / ".join(f"Book {n}" for n in sorted(found, key=float))
    return f"its series field lists {books} of {name!r} and the wishlist wants Book {next(iter(wanted))}"


def series_exact(row: dict, torrent: Torrent) -> bool:
    name, seq = str(row.get("series") or ""), norm(str(row.get("sequence") or ""))
    if not name or not seq:
        return False
    return any(sim(name, s) >= TITLE_MATCH and norm(n) == seq for s, n in torrent.series)


#: what a candidate accepted without a runtime is recorded as, and why (RUNTIME-UNKNOWN)
MEDIUM = "medium"
RUNTIME_UNKNOWN_NOTE = "runtime unknown - check the edition"


def row_hours(row: dict) -> float:
    """The row's runtime in hours when it is EVIDENCE, else 0.0. A number is evidence only when the
    row says where it came from: ``hours_source`` is "catalog" or "user". "unknown" (or no source at
    all) is a number nobody can vouch for - it may not pass a gate and it may not fail one."""
    if str(row.get("hours_source") or "") not in (HOURS_CATALOG, HOURS_USER):
        return 0.0
    try:
        return max(0.0, float(row.get("hours") or 0))
    except (TypeError, ValueError):
        return 0.0


def _author_evidence(authors: list[str], torrent: Torrent, exact_author: bool) -> tuple[float, str]:
    """``(best author score, "")`` when the row names an author and the torrent credits one at
    AUTHOR_MATCH (``exact_author``: exactly), else ``(0.0, what is missing)``."""
    if not authors:
        return 0.0, "the row names no author"
    best = max((sim(w, f) for w in authors for f in torrent.authors), default=0.0)
    if best < (0.999 if exact_author else AUTHOR_MATCH):
        return 0.0, "the author is not an exact match" if exact_author else "the author does not match"
    return best, ""


def runtime_evidence(row: dict, torrent: Torrent) -> tuple[str, str, float]:
    """``(verdict, note, the row's hours)`` for the runtime. "agree": both sides are known and within
    ``max_runtime_delta`` (``matching.runtime_ok``). "conflict": both are known and they differ - the
    note names both numbers. "unknown": either side is not known (the torrent lists none, or the row's
    hours are not evidence, see ``row_hours``) - no evidence either way, and the note says which side."""
    wanted = row_hours(row)
    if wanted <= 0:
        return "unknown", "the row's runtime is unknown", 0.0
    if torrent.hours <= 0:
        return "unknown", "the torrent lists no runtime", wanted
    tolerance = effective_val("max_runtime_delta")
    if not runtime_ok(torrent.hours, wanted, tolerance):
        return "conflict", (f"its runtime {torrent.hours:.1f}h is not within {tolerance:.0%} of the row's "
                            f"{wanted:.1f}h"), wanted
    return "agree", "", wanted


def corroboration(row: dict, authors: list[str], torrent: Torrent, score: float,
                  exact_author: bool = False, via: str = "") -> str:
    """The evidence that lets a title scoring CORROBORATED_TITLE_MATCH..TITLE_MATCH stand, else "".
    All three must hold: the row names an author and the torrent credits one at AUTHOR_MATCH; the
    torrent's runtime and the row's ``hours`` are both known (``row_hours``); and they agree within the
    runtime tolerance. A runtime that is unknown cannot corroborate: this lifts a title that is short of
    the bar, so it needs evidence. The caller still runs every other gate - audio, wrong_product,
    membership - on a candidate this lets through.

    ``exact_author`` and ``via`` are the alias rule's (``alias_proof``): the author must match
    exactly, and the note names the alias segment the title score came from.
    """
    if round(score, 2) < CORROBORATED_TITLE_MATCH:
        return ""
    best, _why = _author_evidence(authors, torrent, exact_author)
    if best <= 0:
        return ""
    verdict, _note, wanted = runtime_evidence(row, torrent)
    if verdict != "agree":
        return ""
    who = "exact" if best >= 0.999 else f"{best:.2f}"
    label = f"title {score:.2f} via alias {via!r}" if via else f"title {score:.2f}"
    return f"{label} + author {who} + runtime {torrent.hours:.1f}h vs {wanted:.1f}h"


def alias_proof(row: dict, authors: list[str], torrent: Torrent, match: TitleMatch) -> tuple[str, str]:
    """``(evidence, "")`` when a title that only scores on an alternate-title segment may stand, else
    ``("", why not)``. A segment is the poster's word that the book has another name, never proof it is
    THIS book: it needs the author EXACTLY, and then the runtime decides what is known:

    * both runtimes known and within ``max_runtime_delta``: accepted, with the runtime as evidence;
    * both known and they disagree: refused, and the note names both numbers. Never over a known
      disagreement;
    * either unknown (the tracker's search lists none for most torrents; a row's hours with no
      ``hours_source`` are not evidence): no evidence either way, so it is decided on the exact author
      plus the title alone - accepted only when the segment itself scores TITLE_MATCH, and then recorded
      ``medium`` with ``RUNTIME_UNKNOWN_NOTE``. The note names the alias segment and carries the segment's
      own score; it is never presented as a plain title match.
    """
    best, why = _author_evidence(authors, torrent, exact_author=True)
    if best <= 0:
        return "", why
    verdict, note, _wanted = runtime_evidence(row, torrent)
    if verdict == "conflict":
        return "", note
    if verdict == "agree":
        return corroboration(row, authors, torrent, match.score, exact_author=True, via=match.segment), ""
    if round(match.score, 2) < TITLE_MATCH:
        return "", f"{note}, and the alias title scores {match.score:.2f}, short of {TITLE_MATCH:.2f}"
    return (f"{MEDIUM}: title {match.score:.2f} via alias {match.segment!r} (the whole name scores "
            f"{match.plain:.2f}) + author exact; {RUNTIME_UNKNOWN_NOTE}"), ""


def _tier(proof: str) -> int:
    """The first part of a candidate's rank: a title that stands alone (2) outranks one corroborated by
    a runtime (1), which outranks one accepted without a runtime (0, ``medium``)."""
    if not proof:
        return 2
    return 0 if proof.startswith(MEDIUM) else 1


def release_hash(torrent: Torrent) -> str:
    for name in ("info_hash", "infohash", "infoHash", "infoHashV1", "torrent_hash", "hash"):
        value = torrent.raw.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
    return ""


def select_candidate(row: dict, torrents: list[Torrent], vip: bool = False, can_spend: bool = True,
                     adopt_snatched: bool = False, blocked: set[str] | frozenset[str] = frozenset(),
                     candidates: list[dict] | None = None) -> tuple[Torrent | None, str]:
    """(the torrent to fetch, why) or (None, why not) for one wishlist row.

    A candidate must be an audio torrent you have not snatched, whose title scores at least
    TITLE_MATCH and - when the row names authors - credits one of them, and that is not another
    product (``wrong_product``: a summary, box set, abridgment or adaptation the row does not name,
    or another series volume by its name or its series field, ``series_conflict`` - rejected
    outright, with the reason). A runtime the tracker states is
    weighed on EVERY candidate, however well its title scores: outside ``max_runtime_delta`` of the
    row's is another edition (an abridged reading is typically half the length) and is rejected.
    Among those: files present first, then the exact series/sequence, then a name that says
    "Unabridged" over one that stays quiet (silence is never held against a release), then the
    closer title, then one that is already freeleech (no credit needed), then an m4b/m4a source over
    mp3 (only between candidates the rules above leave tied), then the tracker's relevance order.
    Nothing below the threshold is ever forced. A torrent restricted to a membership tier is skipped
    unless ``vip`` says the account has it; with ``vip`` it is an ordinary candidate.

    ``adopt_snatched``: when no un-snatched candidate is left, return the best *already snatched*
    one instead of "only match(es) already snatched". It has passed every gate above - title,
    author, audio, not another product, not an unavailable membership tier - and comes back with
    ``torrent.snatched`` True, which is the caller's cue that nothing is to be downloaded: the
    account already has it. A torrent that failed any of those gates is never adopted. Off by
    default, so a caller that does not know about adoption can never be handed a snatched torrent.
    """
    if not torrents:
        return None, "no results"
    title = str(row.get("search_title") or row.get("title") or "")
    authors = [str(a) for a in (row.get("authors") or []) if str(a or "").strip()]
    ranked = []
    best_miss = (0.0, "")
    alias_miss: tuple[float, str] = (0.0, "")
    skipped_snatched = 0
    skipped_vip = 0
    adoptable = []
    rejected: list[str] = []
    skipped_blocks = 0
    misses = []
    for index, torrent in enumerate(torrents):
        tid, digest = str(torrent.tid), release_hash(torrent)
        if (tid in blocked or "tid:" + tid in blocked
                or (digest and (digest in blocked or "hash:" + digest in blocked))):
            skipped_blocks += 1
            misses.append((torrent, "blocked", "Previously rejected"))
            continue
        match = title_match(title, torrent.name)
        score = match.score
        misses.append((torrent, "skipped", f"title {score:.2f}"))
        # a title short of TITLE_MATCH stands only on corroboration (author + runtime), and then
        # still goes through every gate below: wrong_product, snatched, membership
        proof = ""
        if score < TITLE_MATCH and torrent.is_audio:
            proof = corroboration(row, authors, torrent, score)
        title_ok = score >= TITLE_MATCH or bool(proof)
        if match.segment and torrent.is_audio:
            # the score came from an alternate title the post names ("X aka Y"). The name itself, with no
            # segment in play, is judged as it always was; only if that does not stand may the segment lift
            # it, and then only with the author exactly and the runtime agreeing - else a recorded near miss
            plain = match.plain
            plain_proof = corroboration(row, authors, torrent, plain) if plain < TITLE_MATCH else ""
            if plain >= TITLE_MATCH or plain_proof:
                score, proof, title_ok = plain, plain_proof, True
            elif title_ok:
                proof, missing = alias_proof(row, authors, torrent, match)
                title_ok = bool(proof)
                if not title_ok:
                    if author_ok(authors, torrent.authors) and score > alias_miss[0]:
                        alias_miss = (score, (
                            f"closest was {torrent.name!r} ({score:.2f}, matches only its alias "
                            f"{match.segment!r}; an alias needs the exact author and a runtime that is "
                            f"within tolerance or unknown, and {missing})"))
                    continue
                if proof.startswith(MEDIUM):
                    score = plain  # ranked on the name's own score: the alias's 1.00 is not borrowed
        if not title_ok or not author_ok(authors, torrent.authors) or not torrent.is_audio:
            if best_miss[0] < score < TITLE_MATCH:
                best_miss = (score, torrent.name)
            continue
        wrong = (wrong_product(row, torrent.name, torrent.narrators, torrent.tags)
                 or series_conflict(row, torrent))
        if wrong:
            # a confident title score on another product is a wrong book, never a near miss
            misses[-1] = (torrent, "rejected", wrong)
            rejected.append(f"#{torrent.tid} {torrent.name!r} rejected: {wrong}")
            continue
        # a runtime the tracker states and the row disagrees with is another edition - an abridged
        # reading is typically half the length. This used to be consulted only when the TITLE was
        # short of the bar, so a well-titled abridged rip was accepted at the strongest rank.
        verdict, note, _wanted = runtime_evidence(row, torrent)
        if verdict == "conflict":
            misses[-1] = (torrent, "rejected", note)
            rejected.append(f"#{torrent.tid} {torrent.name!r} rejected: {note}")
            continue
        unabridged = markers.says_unabridged(torrent.name)
        if torrent.snatched:
            skipped_snatched += 1
            if vip or not _any_flag(torrent.raw, "restricted"):
                key = (_tier(proof), torrent.numfiles > 0, series_exact(row, torrent), unabridged,
                       score, -index)
                adoptable.append((key, torrent, proof or f"title {score:.2f}"))
            continue
        if not vip and _any_flag(torrent.raw, "restricted"):
            skipped_vip += 1
            continue
        free = not freeleech_decision(torrent.raw, can_spend)[0]
        key = (_tier(proof), torrent.numfiles > 0, series_exact(row, torrent), unabridged, score, free,
               torrent.is_m4, -index)
        ranked.append((key, torrent, proof or f"title {score:.2f}"))
    if candidates is not None:
        seen = set()

        def remember(torrent, verdict, why):
            tid = str(torrent.tid)
            if not tid or tid in seen or len(seen) >= 12:
                return
            seen.add(tid)
            candidates.append(dict(tid=tid, name=torrent.name, hours=torrent.hours, size=torrent.size,
                                   snatched=torrent.snatched, torrent_hash=release_hash(torrent),
                                   verdict=verdict, why=why))

        for group in (ranked, adoptable if adopt_snatched else []):
            for _, candidate, evidence in sorted(group, key=lambda r: r[0], reverse=True):
                remember(candidate, "accepted", evidence)
        for candidate, tag, reason in misses:
            remember(candidate, tag, reason)
    if not ranked and adopt_snatched and adoptable:
        key, torrent, evidence = max(adoptable, key=lambda r: r[0])
        bits = [evidence, f"{torrent.numfiles} file(s)"]
        if key[2]:
            bits.append("series match")
        return torrent, f"#{torrent.tid} {torrent.name!r} ({', '.join(bits)}) - already snatched"
    if not ranked:
        if skipped_blocks:
            return None, f"{skipped_blocks} rejected release(s) skipped"
        if skipped_vip:
            return None, f"only match(es) need a membership tier this account does not have ({skipped_vip}) - skipped"
        if skipped_snatched:
            return None, f"only match(es) already snatched ({skipped_snatched}) - skipped"
        if rejected:
            more = f" (+{len(rejected) - 1} more)" if len(rejected) > 1 else ""
            return None, f"{rejected[0]}{more}"
        if alias_miss[1] and alias_miss[0] >= best_miss[0]:
            return None, alias_miss[1]
        if best_miss[1]:
            return None, f"closest was {best_miss[1]!r} ({best_miss[0]:.2f}, needs {TITLE_MATCH:.2f})"
        return None, "no result with a matching title, author and audio files"
    ranked.sort(key=lambda r: r[0], reverse=True)
    key, torrent, evidence = ranked[0]
    bits = [evidence, f"{torrent.numfiles} file(s)"]
    if key[2]:
        bits.append("series match")
    return torrent, f"#{torrent.tid} {torrent.name!r} ({', '.join(bits)})"


# ---------------------------------------------------------------------------- the query ladder
#: how many title words the third rung keeps
LADDER_WORDS = 3
#: the most queries one row may send in one cycle
LADDER_MAX = 3


#: words that do not make a query: the tracker refuses a text that is only one of them
QUERY_STOPWORDS = frozenset("a an and as at by for in of on or the to".split())
#: a leading or trailing edition marker, as lower-case words (longest first is applied below)
EDITION_MARKERS = (
    ("dramatized", "adaptation"), ("dramatised", "adaptation"), ("unabridged", "edition"),
    ("special", "edition"), ("anniversary", "edition"), ("collector's", "edition"),
    ("audio", "book"), ("unabridged",), ("abridged",), ("audiobook",),
)
_BRACKETED_RE = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
_N_OF_M_RE = re.compile(r"\b\d+\s+of\s+\d+\b", re.IGNORECASE)
_EDGE_PUNCT = " :;,-–—"


def meaningful_tokens(text: str) -> int:
    """How many words of ``text`` count toward a query: any token with a letter or digit in it that is not
    a stopword (QUERY_STOPWORDS). ``"The"`` and ``"Of A"`` are 0; ``"Dune"`` and ``"1984"`` are 1."""
    words = (t.strip(_EDGE_PUNCT + ".'\"").casefold() for t in text.split() if any(c.isalnum() for c in t))
    return sum(1 for w in words if w not in QUERY_STOPWORDS)


def query_title(title: str) -> str:
    """The title as it may be sent to the tracker. THE sanitising rule, in one place (no setting):

    - bracketed and parenthesised tags go: ``[Dramatized Adaptation]``, ``(Unabridged)``, ``(1 of 3)``,
      ``(M4B)`` - and a bare ``1 of 3``;
    - a leading or trailing edition marker goes (EDITION_MARKERS: ``Unabridged``, ``Dramatized
      Adaptation``, ``Special Edition``...), never the whole title;
    - a digits-only token goes (``Red Rising 2`` -> ``Red Rising``) - unless that would leave no word at
      all, so a title that IS a number (``1984``) is kept as it is;
    - the separators the removal leaves at either end (``: - ,``) go.

    A title with nothing to remove comes back exactly as it went in. This never adds, reorders or
    lengthens anything; what is left may be empty (a title that was only tags), and
    ``query_ladder`` then sends no request for it. Whether what is left is enough to search for
    (``meaningful_tokens``) is the caller's decision: a text that is only stopwords is never sent.
    """
    text = " ".join(str(title or "").split())
    out, previous = text, None
    while previous != out:  # nested tags peel from the inside
        previous, out = out, _BRACKETED_RE.sub(" ", out)
    tokens = _N_OF_M_RE.sub(" ", out).split()
    for edge in (0, -1):  # the start, then the end
        for marker in EDITION_MARKERS:
            n = len(marker)
            span = tokens[:n] if edge == 0 else tokens[-n:]
            if len(tokens) > n and tuple(t.strip(_EDGE_PUNCT).casefold() for t in span) == marker:
                tokens = tokens[n:] if edge == 0 else tokens[:-n]
                break
    words = [t for t in tokens if not t.isdigit()]
    if meaningful_tokens(" ".join(words)):
        tokens = words
    result = " ".join(tokens)
    return text if result == text else result.strip(_EDGE_PUNCT)


def query_ladder(row: dict) -> list[tuple[str, str]]:
    """The queries to try for one wishlist row, in order, as (title, author) pairs - at most
    LADDER_MAX, never the same text twice:

    1. the search title (or title) followed by the first author as the search TEXT, with the author
       in the author field as well. The tracker does not AND its fields, so an author sent only in
       the author field buries the right book behind other books of that author, and a one-word
       title never surfaces it; the author inside the text makes it a conjunction the tracker
       ranks. A row with no author sends the bare title, as it always did;
    2. the title alone, no author at all - for an author the tracker spells differently
       (initials, a pen name). Dropped when it is rung 1 (a row with no author);
    3. the first author and the first LADDER_WORDS words of the title - for a title the tracker
       words differently. Dropped when it repeats an earlier rung, and when those words ARE the whole
       title (a short title): that would only be rung 2 again with the author field set.

    The caller stops at the first rung ``select_candidate`` accepts. Every rung is an ordinary
    ``TrackerClient.search``: the rate limiter and the backoff apply to each of them.
    """
    raw = " ".join(str(row.get("search_title") or row.get("title") or "").split())
    authors = [str(a).strip() for a in (row.get("authors") or []) if str(a or "").strip()]
    author = " ".join(authors[0].split()) if authors else ""
    title = query_title(raw)
    # a title the sanitiser thinned to under two meaningful words: the author-less rung would be a one-word
    # search over the whole catalogue, so only rungs that carry the author are kept (a plain title is never
    # thinned, so a plain one-word title keeps its author-less rung)
    keep_author = bool(author) and title != raw and meaningful_tokens(title) < 2
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    first_words = " ".join(title.split()[:LADDER_WORDS])
    # (text sent, author field, the title words that must carry meaning: the author never makes a query)
    rungs = [(f"{title} {author}" if author else title, author, title), (title, "", title)]
    if first_words != title or not author:  # with an author, a short title's rung 3 is rung 2 again
        rungs.append((first_words, author, first_words))
    for text, who, words in rungs:
        key = (text.casefold(), who.casefold())
        if not words or meaningful_tokens(words) == 0:  # empty, or nothing but stopwords: never sent
            continue
        if keep_author and not who:
            continue
        if key not in seen:
            seen.add(key)
            out.append((text, who))
    return out[:LADDER_MAX]


def _describe_query(title: str, author: str) -> str:
    return f"'{title}' / '{author}'" if author else f"'{title}'"


_CLOSEST_RE = re.compile(r"closest was .*\((\d\.\d\d),")


def ladder_miss(ladder: list[tuple[str, str]], whys: list[str]) -> str:
    """One line for a row every rung missed. A single query keeps its own reason unchanged; several
    name each query, then give the most informative reason: a real hit that could not be taken (a
    membership tier, an already-snatched match, a wrong product) over the closest near miss (the
    highest score), over "no results"."""
    if len(ladder) <= 1 or not whys:
        return whys[0] if whys else "no results"

    def weight(why: str) -> tuple[int, float]:
        if why.startswith("only match(es)") or "rejected release(s) skipped" in why:
            return 0, 0.0
        if why.startswith("#"):
            return 1, 0.0
        found = _CLOSEST_RE.search(why)
        if found:
            return 2, -float(found.group(1))
        return 3, 0.0

    best = min(whys, key=weight)
    queries = "; ".join(f"{n}. {_describe_query(*q)}" for n, q in enumerate(ladder, 1))
    return f"{len(ladder)} queries ({queries}): {best}"


# ---------------------------------------------------------------------------- politeness
#: at least this many seconds between two tracker requests
MIN_SPACING = 3.0
#: backoff after any non-200: 60 s, doubling, capped at 30 minutes
BACKOFF_START = 60.0
BACKOFF_CAP = 1800.0
#: a Retry-After longer than the cap is honoured up to this
RETRY_AFTER_MAX = 6 * 3600.0


class RateLimiter:
    """At least ``spacing`` seconds from the end of one request to the start of the next."""

    def __init__(self, spacing: float = MIN_SPACING, clock=time.monotonic, sleep=time.sleep):
        self.spacing = float(spacing)
        self.clock = clock
        self.sleep = sleep
        self._last: float | None = None

    def wait(self) -> None:
        if self._last is None:
            return
        gap = self._last + self.spacing - self.clock()
        if gap > 0:
            self.sleep(gap)

    def done(self) -> None:
        self._last = self.clock()


class Backoff:
    """Exponential backoff shared by both endpoints: one failure blocks every request."""

    def __init__(self, start: float = BACKOFF_START, cap: float = BACKOFF_CAP, clock=time.time):
        self.start = float(start)
        self.cap = float(cap)
        self.clock = clock
        self.failures = 0
        self.until = 0.0

    def remaining(self) -> float:
        return max(0.0, self.until - self.clock())

    def fail(self, retry_after: float = 0.0) -> float:
        self.failures += 1
        delay = min(self.cap, self.start * (2 ** (self.failures - 1)))
        if retry_after > delay:
            delay = min(RETRY_AFTER_MAX, retry_after)
        self.until = self.clock() + delay
        return delay

    def fail_fixed(self, delay: float) -> float:
        """A refusal that waiting longer cannot cure (a dead session): a fixed delay, and the escalation
        count is left alone, so the next ordinary failure starts from where it was."""
        self.until = self.clock() + float(delay)
        return float(delay)

    def ok(self) -> None:
        self.failures = 0
        self.until = 0.0

    def restore(self, until: float, failures: int = 1) -> None:
        """Carry a backoff across a restart (a crash loop must not reset the wait)."""
        if until > self.clock():
            self.until = float(until)
            self.failures = max(self.failures, int(failures or 1))


# ---------------------------------------------------------------------------- the client
class TrackerError(Exception):
    """A tracker request failed. ``status`` is the HTTP status (0 = no answer)."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class TrackerAuthError(TrackerError):
    """The tracker rejected the session cookie. Same base as TrackerError, so existing handlers keep
    working; a distinct type so a caller can tell "your cookie is dead" from "wait a moment"."""


#: a rejected session is retried after this fixed delay, never the doubling schedule: a fixed cookie
#: should work again within minutes
AUTH_BACKOFF = 180.0
#: how much of an error body is read to recognise a sign-in refusal
AUTH_BODY_BYTES = 512
_AUTH_MARKERS = (("not signed in", "you are not signed in"), ("not logged in", "you are not logged in"),
                 ("login", "a sign-in is required"), ("session", "the session was refused"))


def auth_rejection(status: int, headers: dict, body: bytes) -> str:
    """"" when this is not a rejected session; else the short reason to put in the message. A 401 is
    one whatever it says; a 403 only when the body or a header names the sign-in. Nothing from the
    body is ever quoted - the reasons are fixed phrases."""
    try:
        text = bytes(body or b"")[:AUTH_BODY_BYTES].decode("utf-8", "replace")
        text += " " + " ".join(f"{k} {v}" for k, v in (headers or {}).items()
                               if str(k).lower() in ("location", "www-authenticate"))
    except Exception:  # noqa: BLE001 - unreadable means "says nothing recognisable"
        text = ""
    text = text.lower()
    for needle, reason in _AUTH_MARKERS:
        if needle in text:
            return reason
    return "not authorized" if status == 401 else ""


class TrackerBackoff(TrackerError):
    """Refused locally: the tracker is in backoff, so no request was sent."""


class TrackerQueryRefused(TrackerError):
    """The tracker answered normally (HTTP 200, a JSON body) but refused this one query text - it names
    the search ("Your search is only <word>. This is not supported."). The session and the tracker are
    fine, so no backoff is started: the caller treats it as that row's miss and goes on. Anything else
    that is wrong with an answer stays a plain TrackerError with its backoff."""


class TrackerRouteChanged(TrackerError):
    """The settings changed after the route was checked."""


class TrackerDownloadPreview(TrackerError):
    """Download preview is enabled; no request was sent."""


class TrackerDownloadHalted(TrackerError):
    """The watcher was paused or stopped before the download left; no request was sent."""


route_check = ContextVar("tracker_route_check", default=None)


def authorized_url(url: str, endpoints: Endpoints) -> bool:
    """True only for the two endpoints configured for automation: the search URL (exactly, or with
    a query string when the search method is GET) and the download URL with its id parameter."""
    if not endpoints.search_url or not endpoints.download_url:
        return False
    if url == endpoints.search_url:
        return True
    if endpoints.search_method == "GET" and url.startswith(endpoints.search_url + "?"):
        return True
    return url.startswith(f"{endpoints.download_url}?{endpoints.download_param}=")


_OPENERS: dict = {}
_OPENERS_LOCK = threading.Lock()


def _opener(proxy: str = ""):
    """The opener for ``proxy`` ("" = direct), built once and shared by search and download.
    An explicit ProxyHandler is always installed: the configured proxy for http and https (an
    https target goes through an HTTP CONNECT tunnel), or an empty map (no proxy at all) when
    there is none, so the environment's proxy variables are never consulted. ``addheaders`` is
    emptied so urllib's own ``User-agent: Python-urllib/x`` is never sent; the only User-Agent
    on the wire is the one TrackerClient sets (``audiobind/<version>`` or TRACKER_USER_AGENT)."""
    with _OPENERS_LOCK:
        if proxy not in _OPENERS:
            _OPENERS[proxy] = tracker_route.build_opener(proxy)
        return _OPENERS[proxy]


def urllib_transport(method: str, url: str, data: bytes | None, headers: dict, timeout: float,
                     proxy: str = "", endpoints: Endpoints | None = None):
    """(status, headers, body) - the one place a tracker request leaves the process.

    With ``proxy`` set this is fail-closed: one attempt through the proxy, and any failure is a
    TrackerError. There is no retry and never a direct fallback."""
    if endpoints is None or not authorized_url(url, endpoints):
        raise TrackerError("refusing a URL outside the two configured endpoints")
    opener = _opener(proxy)
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read(MAX_BODY + 1)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(4096)
        except OSError:
            body = b""
        finally:
            exc.close()
        return exc.code, dict(exc.headers or {}), body
    except Exception as exc:  # noqa: BLE001
        if proxy:
            raise TrackerError(f"the request through the proxy failed ({type(exc).__name__}); not sent directly") from exc
        raise


def _retry_after(headers: dict) -> float:
    for key, value in (headers or {}).items():
        if str(key).lower() == "retry-after":
            try:
                return max(0.0, float(str(value).strip()))
            except ValueError:
                return 0.0
    return 0.0


def looks_like_torrent(body: bytes) -> bool:
    """A .torrent is one complete bencoded dictionary with an info dictionary in it.

    2026-12-27-core-5: the whole structure is parsed, not sniffed - a truncated body used to pass on
    ``d`` + ``4:info`` and reach the client with no info hash."""
    return bool(body) and len(body) <= MAX_BODY and is_complete_torrent(body)


def resolve_user_agent(setting: str = "") -> str:
    """The User-Agent to send for a TRACKER_USER_AGENT setting: empty = ``audiobind/<version>``,
    the literal ``none`` (any case) = "" (send none at all), anything else verbatim."""
    value = str(setting or "").strip()
    if not value:
        return f"audiobind/{__version__}"
    if value.lower() == "none":
        return ""
    return value


class TrackerClient:
    """Search and download - one request at a time, MIN_SPACING apart, with shared backoff.

    ``transport(method, url, data, headers, timeout) -> (status, headers, body)`` is the
    network; tests hand in a fake. Every non-200 (and every answer that is not what the
    endpoint is expected to give) starts or extends the backoff.
    """

    TIMEOUT = 30.0

    def __init__(self, session: str, endpoints: Endpoints, cookie_name: str, transport=None,
                 limiter: RateLimiter | None = None, backoff: Backoff | None = None,
                 proxy: str = "", user_agent: str = ""):
        self._session = str(session or "").strip()
        self._cookie_name = str(cookie_name or "").strip()
        self.endpoints = endpoints
        self._user_agent = resolve_user_agent(user_agent)
        # the default transport carries the proxy; a test's fake transport is used as given
        self.transport = transport or functools.partial(
            urllib_transport, proxy=str(proxy or "").strip(), endpoints=endpoints)
        self.limiter = limiter or RateLimiter()
        self.backoff = backoff or Backoff()
        self._lock = threading.Lock()
        self.requests = 0
        self._outcome: dict | None = None

    def __repr__(self) -> str:  # never the cookie
        return f"TrackerClient(requests={self.requests}, backoff={self.backoff.remaining():.0f}s)"

    def _note(self, ok: bool = False, rejected: bool = False) -> None:
        """Remember what the last real request showed about the session (AB-AUTH-3): ``ok`` it worked,
        ``rejected`` the tracker refused the cookie; neither (5xx, timeout, odd answer) is no evidence."""
        self._outcome = {"at": time.time(), "ok": bool(ok), "rejected": bool(rejected)}

    def take_outcome(self) -> dict | None:
        """The outcome noted since the last call (None: no request was made), cleared on read."""
        outcome, self._outcome = self._outcome, None
        return outcome

    @property
    def can_spend(self) -> bool:
        """True when a freeleech parameter is configured (else a credit is never spent)."""
        return bool(self.endpoints.freeleech_param)

    def _headers(self, extra: dict | None = None) -> dict:
        headers = {"Cookie": f"{self._cookie_name}={self._session}"}
        if self._user_agent:  # empty only when the owner set TRACKER_USER_AGENT=none
            headers["User-Agent"] = self._user_agent
        return {**headers, **(extra or {})}

    def _request(self, method: str, url: str, data: bytes | None = None, extra: dict | None = None,
                 preview: Callable[[], bool] | None = None,
                 halt: Callable[[], bool] | None = None) -> bytes:
        if not self._session or not self._cookie_name:
            raise TrackerError("the tracker session is not set (TRACKER_COOKIE_NAME / TRACKER_SESSION)")
        if not authorized_url(url, self.endpoints):
            raise TrackerError("refusing a URL outside the two configured endpoints")
        with self._lock:
            remaining = self.backoff.remaining()
            if remaining > 0:
                raise TrackerBackoff(f"tracker backoff - next request allowed in {int(remaining) + 1}s")
            self.limiter.wait()
            check = route_check.get()
            if check is not None:
                try:
                    check()
                except TrackerRouteChanged:
                    self.limiter.done()
                    raise
            # 2026-12-27-core-4: a pause or shutdown saved during the search or the spacing wait above
            # must stop the download here, before it can charge the account
            if halt is not None and halt():
                raise TrackerDownloadHalted("the watcher was paused or stopped before the download")
            if preview is not None and preview():
                raise TrackerDownloadPreview("tracker download preview is enabled")
            self.requests += 1
            try:
                status, headers, body = self.transport(method, url, data, self._headers(extra), self.TIMEOUT)
            except Exception as exc:  # noqa: BLE001 - timeouts, DNS, TLS: all "no answer"
                self.limiter.done()
                self._note()
                delay = self.backoff.fail()
                raise TrackerError(f"the tracker could not be reached ({type(exc).__name__}); backing off {delay:.0f}s") from exc
            self.limiter.done()
            if status in (401, 403):
                reason = auth_rejection(status, headers, body)
                if reason:
                    self._note(rejected=True)
                    self.backoff.fail_fixed(AUTH_BACKOFF)
                    raise TrackerAuthError(
                        f"the tracker rejected the session cookie (HTTP {status}: {reason}) - the session "
                        "has expired or was replaced by a sign-in elsewhere; paste a fresh cookie value in "
                        "Settings > Watcher", int(status))
            if status != 200:
                self._note()
                delay = self.backoff.fail(_retry_after(headers))
                hint = ""
                if status == 400 and not self._user_agent:
                    hint = ". Some trackers refuse requests with no User-Agent - set TRACKER_USER_AGENT"
                raise TrackerError(f"the tracker answered HTTP {status}{hint}; backing off {delay:.0f}s", int(status or 0))
            if body is None or len(body) > MAX_BODY:
                self._note()
                delay = self.backoff.fail()
                raise TrackerError(f"the tracker's answer was too large; backing off {delay:.0f}s", 200)
            return body

    def _bad_answer(self, why: str) -> TrackerError:
        self._note()
        delay = self.backoff.fail()
        return TrackerError(f"{why}; backing off {delay:.0f}s", 200)

    def search_document(self, title: str, author: str = "") -> dict:
        """The search request's document: the configured template, filled in for this row."""
        return build_search_document(self.endpoints.search_body, title, author, self.endpoints.search_category)

    def search(self, title: str, author: str = "") -> list[Torrent]:
        """The search endpoint: the configured document in, JSON out."""
        if not self.endpoints.search_body:
            raise TrackerError("the search request is not configured (TRACKER_SEARCH_BODY)")
        document = self.search_document(title, author)
        if self.endpoints.search_method == "GET":
            query = urllib.parse.urlencode(document_params(document))
            body = self._request("GET", f"{self.endpoints.search_url}?{query}", None,
                                 {"Accept": "application/json"})
        elif self.endpoints.search_encoding == "form":
            body = self._request(
                "POST", self.endpoints.search_url,
                urllib.parse.urlencode(document_params(document)).encode(),
                {"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            )
        else:
            body = self._request(
                "POST", self.endpoints.search_url, json.dumps(document).encode(),
                {"Content-Type": "application/json", "Accept": "application/json"},
            )
        try:
            payload = json.loads(body.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            self._note()  # A non-JSON answer leaves the stored verdict unknown.
            self.backoff.fail()
            raise TrackerAuthError(
                "the tracker answered with a sign-in page (HTTP 200, not JSON)"
                " - the session was not accepted",
                200,
            ) from None
        if not isinstance(payload, dict):
            raise self._bad_answer("the tracker's search answered an unexpected JSON shape")
        key = _rows_key(payload)
        # 2026-12-22-core-14: '"data": null' (or any non-list) is no result list at all. It must not
        # clear the backoff, note the session as good, or reach the watcher as an ordinary miss.
        if key is None or not isinstance(payload[key], list):
            error = str(payload.get("error") or "")
            if error.lower().startswith(NO_RESULT_ERRORS):
                self.backoff.ok()
                self._note(ok=True)
                return []  # the tracker's way of saying "no results"
            plain = " ".join(_TAG_RE.sub(" ", error).split())
            if any(marker in plain.lower() for marker in QUERY_REFUSAL_MARKERS):
                self.backoff.ok()  # the tracker answered and the session is good: only this text was refused
                self._note(ok=True)
                raise TrackerQueryRefused(f"the tracker refused the query: {plain[:160]}", 200)
            raise self._bad_answer(f"the tracker's search refused: {error[:120] or 'no data'}")
        self.backoff.ok()
        self._note(ok=True)
        return parse_search(payload)

    def download(self, tid, use_freeleech: bool, preview: Callable[[], bool] | None = None,
                 halt: Callable[[], bool] | None = None) -> bytes:
        """The .torrent bytes. ``use_freeleech`` comes from freeleech_decision().

        Check the optional halt (pause/shutdown) and live preview switches after waiting for the rate
        limiter, immediately before the request is sent.
        """
        url = download_url(self.endpoints, tid, use_freeleech)
        body = self._request("GET", url, extra={"Accept": "application/x-bittorrent"}, preview=preview,
                             halt=halt)
        if not looks_like_torrent(body):
            raise self._bad_answer("the tracker's download did not return a .torrent")
        self.backoff.ok()
        self._note(ok=True)
        return body

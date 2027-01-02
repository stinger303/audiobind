"""Discovery: the wishlist, catalog search, recommendations from what you own.

Phase 2 of the acquisition plan (docs/backlog.md). The wishlist is the hand-off point to
Phase 3: a row lands there only when you click "Add to wishlist" - nothing in this module
adds one on its own, downloads anything or talks to a tracker.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import Counter
from pathlib import Path

from . import catalog, matching
from . import series as series_mod
from .config import CONFIG
from .covers import valid_asin
from .overrides import split_names
from .state import HOURS_CATALOG, HOURS_USER, WISHLIST_WANTED
from .util import loads_dict as _loads
from .util import norm, sim

log = logging.getLogger("audiobind")

#: where a wishlist row came from (shown in the list; free text from API callers is refused)
ORIGINS = ("search", "for_you", "series", "api", "redownload")
MAX_TITLE = 300
#: the most of a book's description kept with a result (the book window shows it)
MAX_SUMMARY = 4000
MAX_NAME = 200
MAX_AUTHORS = 10


# ------------------------------------------------------------------ the wishlist
def _text(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _names(value) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    names = [_text(v, MAX_NAME) for v in value if isinstance(v, (str, int, float))]
    return [n for n in names if n][:MAX_AUTHORS]


def series_entry(state, asin: str) -> dict | None:
    """A book from a stored series listing, with its series name and author (cache only)."""
    found = _series_record(state, asin)
    return found[0] if found else None


def _series_record(state, asin: str) -> tuple[dict, float] | None:
    """(series_entry, when that listing was fetched) or None."""
    try:
        shelf = series_mod.aggregate(state, refresh=False)
    except Exception:  # noqa: BLE001 - a series problem must not break an add
        log.exception("series shelf could not be read for a wishlist add")
        return None
    views = {view["key"]: view for view in shelf["series"]}
    entries = (
        (view["key"], entry) for view in views.values()
        for section in ("missing", "marked", "extras") for entry in view[section] if entry["asin"] == asin
    )
    known = next(entries, None)
    fetched_at = None
    if known is None:
        alt = next(((key, entry) for key, entry, _ in series_mod.cached_alternatives(state, asin)), None)
        if alt is not None:
            record = state.series_cache_all().get(alt[0]) or {}
            fetched_at = (record.get("payload") or {}).get("fetched_at")
        known = alt
    if known is None:
        return None
    key, entry = known
    view = views.get(key, {})
    if fetched_at is None:
        fetched_at = view.get("fetched_at")
    try:
        when = float(fetched_at or 0)
    except (TypeError, ValueError):
        when = 0.0
    return {
        "asin": asin,
        "title": str(entry.get("title") or ""),
        "authors": [view["author"]] if view.get("author") else [],
        "series": str(view.get("name") or ""),
        "sequence": str(entry.get("sequence") or entry.get("n") or ""),
        "hours": entry.get("hours") or 0,
    }, when


def known_product(state, asin: str) -> dict | None:
    """What the server already knows about an ASIN: the freshest of an unexpired catalog result a
    Discover page showed and a series listing entry. Known metadata always wins over what a client posts."""
    seen = state.catalog_seen_record(asin)
    listed = _series_record(state, asin)
    if seen and seen[0].get("title") and not (listed and listed[0].get("title") and listed[1] > seen[1]):
        return {"asin": asin, **{k: seen[0].get(k) for k in ("title", "authors", "series", "sequence", "hours")}}
    return listed[0] if listed else None


def catalog_authors(asin: str) -> list[str]:
    """The authors the catalogue (Audnex, the lookup the app already makes per ASIN) credits for this
    book, or [] when it cannot say. An outage, an unknown ASIN and a record with no author are all [] -
    an author is never invented. A record the app already fetched is read without a request."""
    try:
        record = catalog.cached_book(asin) or catalog.book(asin)
    except Exception:  # noqa: BLE001 - a catalogue problem must never fail an add or a cycle
        log.warning("wishlist: the catalogue could not be asked about %s", asin)
        return []
    if not isinstance(record, dict):
        return []
    return _names([a.get("name") for a in (record.get("authors") or []) if isinstance(a, dict)])


def repair_authors(state, limit: int = 0, skip=(), asked: list | None = None) -> list[tuple[str, list[str]]]:
    """Give every wishlist row stored without an author the catalogue's (the same rule an add follows).
    One catalogue lookup per row that has none - a row that already has an author is never looked up -
    and a row the catalogue cannot answer is left exactly as it was. ``skip``: ASINs not to ask about
    (the caller's memory of a lookup that already came back empty); ``limit`` > 0 caps the lookups;
    ``asked`` (a list) receives the ASINs actually looked up. Returns [(asin, authors written)]."""
    done: list[tuple[str, list[str]]] = []
    tried = asked if asked is not None else []
    for asin in state.wishlist_without_authors():
        if asin in skip:
            continue
        if limit and len(tried) >= limit:
            break
        tried.append(asin)
        names = catalog_authors(asin)
        if names and state.wishlist_set_authors(asin, names):
            done.append((asin, names))
            log.info("wishlist: %s had no author - the catalogue gives %s", asin, ", ".join(names))
    return done


def catalog_hours(asin: str) -> float:
    """The runtime in hours the catalogue (Audnex) gives for this book, or 0.0 when it cannot say. An
    outage, an unknown ASIN and a record with no runtime are all 0.0 - a runtime is never invented."""
    try:
        record = catalog.cached_book(asin) or catalog.book(asin)
    except Exception:  # noqa: BLE001 - a catalogue problem must never fail a cycle
        log.warning("wishlist: the catalogue could not be asked about %s", asin)
        return 0.0
    if not isinstance(record, dict):
        return 0.0
    try:
        return round(float(record.get("runtimeLengthMin") or 0) / 60, 2)
    except (TypeError, ValueError):
        return 0.0


#: a stored runtime the catalogue gives within this share of is confirmed by it
HOURS_CONFIRM_TOLERANCE = 0.01


def confirm_hours(state, limit: int = 0, skip=(), asked: list | None = None) -> list[str]:
    """Mark ``catalog`` every wishlist row whose runtime is of unknown origin and which the catalogue
    gives the same runtime for (within HOURS_CONFIRM_TOLERANCE). A row the catalogue gives another
    runtime, or none, is left exactly as it was: still "unknown", so no gate reads it as evidence. One
    lookup per row; ``skip``, ``limit`` and ``asked`` work as in ``repair_authors``. Returns the ASINs
    confirmed."""
    done: list[str] = []
    tried = asked if asked is not None else []
    for asin in state.wishlist_unconfirmed_hours():
        if asin in skip:
            continue
        if limit and len(tried) >= limit:
            break
        tried.append(asin)
        row = state.wishlist_get(asin)
        stored, given = float((row or {}).get("hours") or 0), catalog_hours(asin)
        if stored > 0 and given > 0 and abs(stored - given) / given <= HOURS_CONFIRM_TOLERANCE \
                and state.wishlist_confirm_hours(asin, stored):
            done.append(asin)
            log.info("wishlist: %s runtime %.2fh confirmed by the catalogue", asin, stored)
    return done


def wishlist_item(state, payload: dict) -> tuple[dict | None, str]:
    """(row to store, '') or (None, why it was refused) for one POSTed add."""
    asin = str(payload.get("asin") or "").strip().upper()
    if not valid_asin(asin):
        return None, "that is not an ASIN - it is 8-14 letters and digits, like B005EHN61O"
    origin = str(payload.get("origin") or "api").strip().lower()
    if origin not in ORIGINS:
        origin = "api"
    known = known_product(state, asin)
    if known and known.get("title"):
        item = dict(known)
        item["hours_source"] = HOURS_CATALOG  # a catalogue result or series listing, never a client's word
    else:
        title = _text(payload.get("title"), MAX_TITLE)
        if not title:
            return None, "Audiobind has not seen that ASIN in a search or a series - send a title with it"
        item = {
            "asin": asin,
            "title": title,
            "authors": _names(payload.get("authors")),
            "series": _text(payload.get("series"), MAX_TITLE),
            "sequence": _text(payload.get("sequence"), 20),
            "hours": payload.get("hours") or 0,
            "hours_source": HOURS_USER,  # a number the caller typed, not one the catalogue gave
        }
    item["asin"] = asin
    item["title"] = _text(item.get("title"), MAX_TITLE)
    item["authors"] = _names(item.get("authors")) or catalog_authors(asin)
    try:
        item["hours"] = max(0.0, round(float(item.get("hours") or 0), 2))
    except (TypeError, ValueError):
        item["hours"] = 0.0
    item["origin"] = origin
    return item, ""


def add(state, payload: dict) -> tuple[dict | None, bool, str]:
    """(stored row, newly added, error). Re-adding an ASIN is not an error: added=False."""
    item, error = wishlist_item(state, payload)
    if item is None:
        return None, False, error
    added = state.wishlist_add(item)
    if added:
        log.info("wishlist: added %s (%s) from %s", item["asin"], item["title"], item["origin"])
    return state.wishlist_get(item["asin"]), added, ""


def want_missing(state, slug: str) -> tuple[dict | None, int, str]:
    """"Want all missing" on the Series page: every missing entry of one series onto the
    wishlist in one click. (result, http status, error).

    The missing list is the server's own, from the stored Audible listing (cache only, never
    the network) - so a stale page can't add a book you got since it was drawn. Rows already
    on the wishlist are left alone; a series whose size is unknown has nothing to add.
    """
    slug = str(slug or "").strip().lower()
    try:
        shelf = series_mod.aggregate(state, refresh=False)
    except Exception:  # noqa: BLE001
        log.exception("series shelf could not be read for want-all")
        return None, 500, "the series shelf could not be read"
    view = next((v for v in shelf["series"] if v.get("slug") == slug), None)
    if view is None:
        return None, 404, "no series by that name on your shelf"
    if not view.get("known"):
        return None, 409, "the size of this series is unknown, so nothing counts as missing"
    wanted = state.wishlist_asins()
    items: list[dict] = []
    already: list[str] = []
    for entry in view["missing"]:
        item = {
            "asin": entry["asin"],
            "title": _text(entry.get("title"), MAX_TITLE),
            "authors": [view["author"]] if view.get("author") else [],
            "series": _text(view.get("name"), MAX_TITLE),
            "sequence": str(entry.get("n") or entry.get("sequence") or ""),
            "hours": entry.get("hours") or 0,
            "hours_source": HOURS_CATALOG,  # the stored Audible listing of the series
            "origin": "series",
        }
        if not valid_asin(item["asin"]) or not item["title"]:
            continue
        if item["asin"] in wanted:
            already.append(item["asin"])
        else:
            if not item["authors"]:
                item["authors"] = catalog_authors(item["asin"])
            items.append(item)
    state.wishlist_add_many(items)  # one transaction: all of them or none
    added = [i["asin"] for i in items]
    if added:
        log.info("wishlist: added %d missing from %s", len(added), view["name"])
    return {"series": view["slug"], "name": view["name"], "added": added, "already": already}, 200, ""


def public_row(row: dict) -> dict:
    """A wishlist row as the API shows it."""
    return {k: row.get(k) for k in ("asin", "title", "authors", "added_at", "status", "origin",
                                    "series", "sequence", "hours", "hours_source", "note", "checked_at",
                                    "updated_at", "tracker_tid", "torrent_hash", "search_title")}


# ------------------------------------------------------------------ already in your library
class LibraryIndex:
    """The already-in-library guard for catalog results.

    A catalog book is yours when a book in the library is matched or pinned to its ASIN, when
    you marked its ASIN "I have this" on the Series page, or when a library book has the same
    title and first author after normalisation (another edition of the same work). The same
    three rules the series shelf uses to count a book as owned.
    """

    def __init__(self, rows: list[dict], marks: set[str]):
        self.asins: dict[str, dict] = {}
        self.works: dict[tuple[str, str], dict] = {}
        for row in rows:
            for asin in (row.get("asin"), row.get("asin_override")):
                if asin:
                    self.asins.setdefault(str(asin), row)
            title = norm(row.get("title"))
            author = norm(series_mod.unit_author(row))
            if title and author:
                self.works.setdefault((title, author), row)
        self.marks = set(marks)

    @classmethod
    def from_state(cls, state) -> LibraryIndex:
        return cls(state.series_rows(), state.owned_marks())

    def owner(self, product: dict) -> dict | None:
        """The library row that makes this catalog book yours ({} for an "I have this" mark)."""
        asin = str(product.get("asin") or "")
        if asin and asin in self.asins:
            return self.asins[asin]
        if asin and asin in self.marks:
            return {}
        authors = product.get("authors") or []
        key = (norm(product.get("title")), norm(authors[0] if authors else ""))
        if key[0] and key[1] and key in self.works:
            return self.works[key]
        return None

    def owns(self, product: dict) -> bool:
        return self.owner(product) is not None


# ------------------------------------------------------------------ catalog results
def product_dict(product) -> dict:
    """A catalog Product as the Discover pages, the API and the catalog_seen table store it."""
    return {
        "asin": product.asin,
        "title": product.title,
        "subtitle": product.subtitle,
        "authors": list(product.authors),
        "narrators": list(product.narrators),
        "series": product.series,
        "sequence": product.sequence,
        "hours": product.hours,
        "year": product.year,
        "release_date": product.release_date,
        "language": product.language,
        "image": product.image,
        "genres": list(product.genres),
        # the book's description and publisher: what the Discover book window shows (a JSON-safe string
        # each; the summary is capped so a stored result stays small)
        "summary": str(product.summary or "")[:MAX_SUMMARY],
        "publisher": str(product.publisher or ""),
    }


def mark(state, products: list[dict], index: LibraryIndex | None = None, wanted: set[str] | None = None) -> list[dict]:
    """Each result with ``in_library`` / ``wishlisted`` / ``knockoff`` flags for the page."""
    index = index or LibraryIndex.from_state(state)
    wanted = state.wishlist_asins() if wanted is None else wanted
    out = []
    for product in products:
        row = dict(product)
        owner = index.owner(product)
        row["in_library"] = owner is not None
        row["library_status"] = (owner or {}).get("status") or ""
        row["wishlisted"] = product.get("asin") in wanted
        row["knockoff"] = matching.is_knockoff(product, products)
        out.append(row)
    return out


# ------------------------------------------------------------------ series order (DIS-COVER-SERIES)
#: "Frontiers Saga, Part 2: Rogue Castes" / "Frontiers Saga - Part 4: Leviathan" - the separator varies
SERIES_PART = re.compile(r"Part\s+(\d+)", re.IGNORECASE)
_SEQUENCE = re.compile(r"\s*(\d+(?:\.\d+)?)")


def series_part(name: str) -> int:
    """The part number a series string carries; a series string with no part is part 1."""
    found = SERIES_PART.search(str(name or ""))
    return int(found.group(1)) if found else 1


def series_base(name: str) -> str:
    """The series string up to its part, casefolded: "Frontiers Saga, Part 2: Rogue Castes" and
    "Frontiers Saga - Part 4: Leviathan" are both "frontiers saga". A string with no part is its own base."""
    text = str(name or "")
    found = SERIES_PART.search(text)
    head = text[:found.start()] if found else text
    return head.strip(" \t,;:-–—").casefold()


def sequence_number(value) -> float | None:
    """A catalog sequence ("1", "2.5", "3-4") as a number to sort by, or None when it carries none."""
    found = _SEQUENCE.match(str(value or ""))
    return float(found.group(1)) if found else None


def _reading_key(member: tuple[int, dict]) -> tuple:
    """Sequence ascending; a row with none last, then by title; the catalog's order breaks a tie."""
    i, row = member
    seq = sequence_number(row.get("sequence"))
    return (seq is None, seq or 0.0, str(row.get("title") or "").casefold(), i)


def series_buckets(rows: list[dict]) -> tuple[list[tuple[str, list[dict]]], list[dict]]:
    """(buckets, the rest). A bucket is one distinct ``series`` string that EITHER has at least 2 results,
    at least one of which carries a sequence, OR is a part-sibling: its base name (``series_base``) is
    shared with another series string in the same results, so a saga's one-book Part 4 still reads after
    Part 3 instead of falling into the rest. Buckets come in (part, series name) order and their rows by
    sequence ascending, rows without one last by title. The rest keeps the catalog's own relevance order.
    Pure and stable: nothing is dropped and the same rows always come back in the same order."""
    groups: dict[str, list[tuple[int, dict]]] = {}
    for i, row in enumerate(rows):
        name = str(row.get("series") or "")
        if name:
            groups.setdefault(name, []).append((i, row))
    siblings: dict[str, int] = {}
    for name in groups:
        base = series_base(name)
        if base:  # an empty base ("Part 2" alone) names nothing to be a sibling of
            siblings[base] = siblings.get(base, 0) + 1
    bucketed: set[int] = set()
    buckets: list[tuple[str, list[dict]]] = []
    for name, members in groups.items():
        sequenced = len(members) >= 2 and any(
            sequence_number(r.get("sequence")) is not None for _, r in members
        )
        if not sequenced and siblings.get(series_base(name), 0) < 2:
            continue
        bucketed.update(i for i, _ in members)
        buckets.append((name, [r for _, r in sorted(members, key=_reading_key)]))
    buckets.sort(key=lambda b: (series_part(b[0]), b[0].casefold(), b[0]))
    rest = [r for i, r in enumerate(rows) if i not in bucketed]
    return buckets, rest


def series_order(rows: list[dict]) -> list[dict]:
    """The rows with every series bucket first, in reading order, then the rest in relevance order."""
    buckets, rest = series_buckets(rows)
    return [r for _, members in buckets for r in members] + rest


def series_missing(members: list[dict]) -> list[dict]:
    """The marked rows of a series bucket that are neither in the library nor already wanted: the K
    of "Add all K missing to wishlist"."""
    return [r for r in members if not r.get("in_library") and not r.get("wishlisted")
            and not catalog.upcoming_release(r.get("release_date"))]


#: one "Add all missing" click takes at most this many ASINs
MAX_SERIES_ADD = 60


def add_series(state, asins) -> tuple[dict | None, int, str]:
    """"Add all missing to wishlist" on a Discover search: (result, http status, error).

    The server never trusts the page: an ASIN counts only when this server's own ``catalog_seen``
    record has it (a search really showed it), and its metadata comes from that record. ASINs already
    on the wishlist or already owned (LibraryIndex) are skipped; the rest are stored in one transaction.
    Nothing is downloaded - the watcher and its budgets still gate every download."""
    if not isinstance(asins, list):
        return None, 400, 'send "asins" as a list of ASINs'
    if len(asins) > MAX_SERIES_ADD:
        return None, 400, f"That is {len(asins)} books - one click adds at most {MAX_SERIES_ADD}."
    out: dict[str, list[str]] = {"added": [], "already": [], "owned": [], "unknown": []}
    seen_asins: set[str] = set()
    wanted = state.wishlist_asins()
    index: LibraryIndex | None = None
    items: list[dict] = []
    for raw in asins:
        asin = str(raw or "").strip().upper()
        if asin in seen_asins:
            continue
        seen_asins.add(asin)
        record = state.catalog_seen(asin) if valid_asin(asin) else None
        if not record or not _text(record.get("title"), MAX_TITLE):
            out["unknown"].append(asin)
            continue
        if catalog.upcoming_release(record.get("release_date")):
            out.setdefault("upcoming", []).append(asin)
            continue
        if asin in wanted:
            out["already"].append(asin)
            continue
        index = index or LibraryIndex.from_state(state)
        if index.owns({**record, "asin": asin}):
            out["owned"].append(asin)
            continue
        try:
            hours = max(0.0, round(float(record.get("hours") or 0), 2))
        except (TypeError, ValueError):
            hours = 0.0
        items.append({
            "asin": asin,
            "title": _text(record.get("title"), MAX_TITLE),
            "authors": _names(record.get("authors")) or catalog_authors(asin),
            "series": _text(record.get("series"), MAX_TITLE),
            "sequence": _text(record.get("sequence"), 20),
            "hours": hours,
            "hours_source": HOURS_CATALOG,  # the catalog's own search result, never the page's word
            "origin": "series",
        })
    if items:
        state.wishlist_add_many(items)  # one transaction: all of them or none
        log.info("wishlist: added %d from a series on Discover", len(items))
    out["added"] = [i["asin"] for i in items]
    return out, 200, ""


#: one search page shows at most this many results. 50 is the catalog's own page size, measured against
#: api.audible.com on 2026-12-09: num_results=50 returns 50 products, num_results=60 is refused with HTTP
#: 400. At 25, "frontiers saga" by "ryk brown" cut off rows the page needed (a part left with one book).
#: Still one catalog.query call; catalog.QUERY_MAX_RESULTS clamps to the same 50.
SEARCH_LIMIT = 50
MAX_QUERY = 200


#: a person browse (no title, an author and/or a narrator) walks at most this many catalog pages of
#: SEARCH_LIMIT rows, oldest first (docs/discover-by-person.md)
PERSON_PAGES = 5
UNREACHABLE = "The Audible catalog could not be reached - try again in a minute."


def search(state, title: str = "", author: str = "", narrator: str = "", limit: int = SEARCH_LIMIT) -> dict:
    """One catalog search for the Search page / API: {"ok", "error", "results", ...}.

    With a title: one throttled catalog request (catalog.query), relevance order, series ordered.
    With no title but an author and/or a narrator: a person browse (``_person_browse``), up to
    PERSON_PAGES pages oldest first, credited rows only, plus ``total`` (the catalog's own count).
    Single region: the store of the effective ``region`` setting (catalog.audible_base). Results are
    remembered in catalog_seen so their covers can be shown and a "Add to wishlist" click stores the
    catalog's own metadata.
    """
    title = _text(title, MAX_QUERY)
    author = _text(author, MAX_QUERY)
    narrator = _text(narrator, MAX_QUERY)
    out = {"ok": True, "error": "", "title": title, "author": author, "narrator": narrator, "results": []}
    if not title and not author and not narrator:
        return out
    if not title:
        return _person_browse(state, out, limit)
    products = catalog.query(title=title, author=author, narrator=narrator, limit=limit)
    if products is None:
        out["ok"] = False
        out["error"] = UNREACHABLE
        return out
    rows = series_order([product_dict(p) for p in products if p.asin])
    state.catalog_seen_put(rows)
    out["results"] = mark(state, rows)
    return out


def _person_browse(state, out: dict, limit: int) -> dict:
    """Every book by ``out["author"]`` and/or read by ``out["narrator"]``: catalog pages 0.. sorted by
    release date (oldest first), stopping at a short page, at total_results or after PERSON_PAGES. Kept:
    rows that credit each named person at NAME_MATCH, in one of the library's languages (unless that
    leaves none), once per ASIN, in catalog order (no series_order: the page buckets series itself)."""
    people = [(field, out[field]) for field in ("author", "narrator") if out[field]]
    terms = dict(people)
    size = max(1, min(int(limit), catalog.QUERY_MAX_RESULTS))  # what one page can really hold
    found: list[dict] = []
    total = 0
    for page in range(PERSON_PAGES):
        answer = catalog.query_page(limit=size, page=page, sort="ReleaseDate", **terms)
        if answer is None:
            out["ok"] = False
            out["error"] = UNREACHABLE
            return out
        products, total = answer
        found.extend(product_dict(p) for p in products if p.asin)
        # a short page is the last; so is the one that reaches total_results (0 = the catalog sent none)
        if len(products) < size or (total and (page + 1) * size >= total):
            break
    credited = [r for r in found
                if all(_credited({"kind": field, "seed": name}, r) for field, name in people)]
    languages = {norm(lang) for lang in owned_signals(state, read_genres=False)["languages"]}
    native = [r for r in credited if not r.get("language") or norm(r["language"]) in languages]
    seen: set[str] = set()
    rows = []
    for row in native or credited:
        if row["asin"] not in seen:
            seen.add(row["asin"])
            rows.append(row)
    state.catalog_seen_put(rows)
    out["results"] = mark(state, rows)
    out["total"] = total
    return out


def query_text(value) -> str:
    """A search box's text as ``search`` reads it: whitespace collapsed, at most MAX_QUERY long."""
    return _text(value, MAX_QUERY)


# ------------------------------------------------------------------ browse by category
#: The Discover category chips, in the order they are drawn. ``keyword`` is what goes to the catalogue as
#: a keywords query (one request, like a search); ``matches`` are the lowercased genre names - spelled the
#: way Audible's category ladders spell them (checked against the live catalogue, 2026-12-14) - of which a
#: book needs one to be listed. The ladders' broad parents are left out where two categories share one:
#: "Science Fiction & Fantasy" is the root of Fantasy books too (28 of 30 fantasy hits carry it), and
#: "Mystery, Thriller & Suspense" roots both Mystery and Thriller, so they match nothing on their own.
#: Labels are plain text; the page escapes them.
GENRES = (
    {"key": "sci-fi", "label": "Sci-Fi", "keyword": "science fiction",
     "matches": ("science fiction", "sci-fi", "space opera", "hard science fiction", "first contact",
                 "space exploration", "cyberpunk", "time travel", "alien invasion")},
    {"key": "fantasy", "label": "Fantasy", "keyword": "fantasy",
     "matches": ("fantasy", "dragons & mythical creatures", "sword & sorcery", "high fantasy")},
    {"key": "mystery", "label": "Mystery", "keyword": "mystery",
     "matches": ("mystery", "cozy", "amateur sleuths", "women sleuths", "private investigators",
                 "police procedurals", "hard-boiled")},
    {"key": "thriller", "label": "Thriller", "keyword": "thriller",
     "matches": ("thriller & suspense", "thriller", "suspense", "domestic thrillers", "crime thrillers",
                 "legal thrillers", "technothrillers", "espionage", "psychological thrillers")},
    {"key": "romance", "label": "Romance", "keyword": "romance",
     "matches": ("romance", "romantic suspense", "romantic comedy", "contemporary romance")},
    {"key": "horror", "label": "Horror", "keyword": "horror",
     "matches": ("horror", "occult", "ghosts")},
    {"key": "non-fiction", "label": "Non-fiction", "keyword": "non-fiction",
     "matches": ("politics & social sciences", "history", "biographies & memoirs", "true crime",
                 "relationships, parenting & personal development", "religion & spirituality",
                 "science & engineering", "business & careers", "health & wellness", "self development",
                 "education & learning", "money & finance", "computers & technology",
                 "psychology & mental health", "travel & tourism", "sports & outdoors",
                 "arts & entertainment")},
    {"key": "kids-teens", "label": "Kids & Teens", "keyword": "children",
     "matches": ("children's audiobooks", "teen & young adult", "teen")},
)


def genre_key(raw) -> str:
    """The key of the category a user-supplied slug names (case-insensitive, whitespace trimmed); ""
    for anything unknown - a hostile or mistyped slug is never an error, only no selection."""
    if not isinstance(raw, str):
        return ""
    slug = raw.strip().casefold()
    return next((g["key"] for g in GENRES if g["key"] == slug), "")


def genre_entry(key) -> dict | None:
    """The GENRES entry for ``key`` (as ``genre_key`` reads it), or None."""
    key = genre_key(key)
    return next((g for g in GENRES if g["key"] == key), None)


def _genre_name(name) -> str:
    return " ".join(str(name or "").split()).casefold()


def genre_search(state, key: str) -> dict:
    """One catalogue query for a category, as the same result dict ``search`` returns (``title`` is the
    category's label, ``author`` empty) plus ``genre`` (its key) and ``keyword`` (what was asked).

    Keeps the products whose own genres name one of the category's ``matches``, drops what the library or
    the wishlist already has and a repeated ASIN, and marks knockoffs as a search does. A failed call is
    ``ok: False`` with its error - and so is an answer that carries no genre data at all, which would
    otherwise read as "nothing in this category"."""
    entry = genre_entry(key)
    if entry is None:
        return {"ok": False, "error": "That category is not known.", "title": "", "author": "",
                "results": [], "genre": "", "keyword": ""}
    out = {"ok": True, "error": "", "title": entry["label"], "author": "", "results": [],
           "genre": entry["key"], "keyword": entry["keyword"]}
    products = catalog.query(keywords=entry["keyword"], limit=QUERY_SIZE)
    if products is None:
        out["ok"] = False
        out["error"] = "The Audible catalog could not be reached - try again in a minute."
        return out
    products = [p for p in products if p.asin]
    if products and not any(p.genres for p in products):
        out["ok"] = False
        out["error"] = "The Audible catalog sent no category data - try again in a minute."
        return out
    accepted = {_genre_name(m) for m in entry["matches"]}
    seen: set[str] = set()
    rows = []
    for product in products:
        if product.asin in seen or not accepted.intersection(_genre_name(g) for g in product.genres):
            continue
        seen.add(product.asin)
        rows.append(product_dict(product))
    marked = [r for r in mark(state, rows) if not r["in_library"] and not r["wishlisted"]]
    shown = {r["asin"] for r in marked}
    if shown:
        state.catalog_seen_put([r for r in rows if r["asin"] in shown])
    out["results"] = marked
    return out


# ------------------------------------------------------------------ searches as jobs (P7)
# A Discover page used to run its catalog request before it sent a byte. Now the page is a shell and the
# browser asks for the search: it runs here, on a small fixed set of worker threads, and the browser polls.
# An identical search that is already running (or finished a moment ago) is the same job, so a double
# click, a second tab or a refresh never sends a second catalog request.

#: searches that run at the same time (the catalog is throttled anyway); more wait their turn
SEARCH_WORKERS = 2
#: running + waiting searches; a search past this is refused at once ("busy") instead of queueing forever
SEARCH_PENDING_MAX = 8
#: a finished job still answers an identical request this long (so every poller of one search sees it done)
JOB_JOIN_SECONDS = 5.0
#: a finished job is kept this long for its id to be polled, then dropped
JOB_KEEP_SECONDS = 120.0
#: a search not finished after this long is reported as timed out (the worker is left to finish or fail)
JOB_TIMEOUT_SECONDS = 45.0
JOBS_KEPT = 64
#: the error of a search refused because the pool is full (the synchronous API answers it as a 503)
SEARCH_BUSY = "Audiobind is busy with other searches - try again in a moment."


class SearchJob:
    __slots__ = ("id", "key", "title", "author", "narrator", "genre", "state", "result", "started",
                 "finished", "ended")

    def __init__(self, job_id: str, key: tuple[str, str, str, str], title: str, author: str, now: float,
                 genre: str = "", narrator: str = ""):
        self.id = job_id
        self.key = key
        self.title = title
        self.author = author
        self.narrator = narrator
        self.genre = genre  # a category key (GENRES) when this job browses one, else ""
        self.state = "running"  # running (queued or being searched) | done | error
        self.result: dict | None = None
        self.started = now
        self.finished = 0.0
        self.ended = threading.Event()  # set once the job is done or an error (SearchJobs.wait reads it)


class SearchJobs:
    """A bounded pool of search workers that coalesces identical searches."""

    def __init__(self, workers: int = SEARCH_WORKERS, pending_max: int = SEARCH_PENDING_MAX,
                 clock=time.monotonic):
        self._workers = workers
        self._pending_max = pending_max
        self._clock = clock
        self._lock = threading.Lock()
        self._jobs: dict[str, SearchJob] = {}
        self._pool = None
        self._seq = 0
        #: how many searches actually went to the catalog (tests and the report read this)
        self.started = 0

    def _executor(self):
        if self._pool is None:
            from concurrent.futures import ThreadPoolExecutor
            self._pool = ThreadPoolExecutor(max_workers=self._workers, thread_name_prefix="ab-search")
        return self._pool

    def _prune(self, now: float) -> None:
        old = [j.id for j in self._jobs.values()
               if j.state != "running" and now - j.finished > JOB_KEEP_SECONDS]
        for job_id in old:
            del self._jobs[job_id]
        while len(self._jobs) > JOBS_KEPT:
            done = [j for j in self._jobs.values() if j.state != "running"]
            if not done:
                break
            del self._jobs[min(done, key=lambda j: j.finished).id]

    def start(self, state, title: str, author: str, fresh: bool = False, genre: str = "",
              narrator: str = "") -> SearchJob:
        """The job for this search: the one already running, one finished a moment ago (unless ``fresh``,
        a Retry), or a new one handed to a worker. ``genre`` (a category slug) runs that category instead
        of a title/author search: its key carries the category, so two categories never share a job and a
        repeated tap on one joins the running job. A slug that names no category is a finished error job -
        the API refuses it before it gets here, and nothing here raises on it. ``narrator`` is part of the
        key, so two searches that differ only in it are two jobs; a category clears it."""
        title, author, narrator = query_text(title), query_text(author), query_text(narrator)
        entry = None
        if genre:
            entry = genre_entry(genre)
            title, author, narrator = (entry["label"] if entry else ""), "", ""
        key = (title.casefold(), author.casefold(), narrator.casefold(), entry["key"] if entry else "")
        now = self._clock()
        with self._lock:
            self._prune(now)
            for job in self._jobs.values():
                if job.key != key:
                    continue
                if job.state == "running" and now - job.started <= JOB_TIMEOUT_SECONDS:
                    return job
                if job.state == "done" and not fresh and now - job.finished <= JOB_JOIN_SECONDS:
                    return job
            self._seq += 1
            job = SearchJob(f"{self._seq:x}-{int(now * 1000):x}", key, title, author, now,
                            entry["key"] if entry else "", narrator)
            self._jobs[job.id] = job
            if genre and entry is None:
                self._finish(job, {"ok": False, "title": "", "author": "", "narrator": "", "results": [],
                                   "genre": "", "keyword": "", "error": "That category is not known."})
                return job
            if sum(1 for j in self._jobs.values() if j.state == "running") > self._pending_max:
                busy = {"ok": False, "title": title, "author": author, "narrator": narrator, "results": [],
                        "error": SEARCH_BUSY}
                if entry:
                    busy.update(genre=entry["key"], keyword=entry["keyword"])
                self._finish(job, busy)
                return job
            self.started += 1
        self._executor().submit(self._run, job, state)
        return job

    def _finish(self, job: SearchJob, result: dict) -> None:
        job.result = result
        job.finished = self._clock()
        job.state = "done" if result.get("ok") else "error"
        job.ended.set()

    def _run(self, job: SearchJob, state) -> None:
        try:
            result = genre_search(state, job.genre) if job.genre else search(
                state, job.title, job.author, narrator=job.narrator)
        except Exception:  # a worker must always end the job, or the page polls until its own timeout
            log.exception("discover search failed")
            result = {"ok": False, "title": job.title, "author": job.author, "narrator": job.narrator,
                      "results": [], "error": "The search failed inside Audiobind - try again."}
            if job.genre:
                result["genre"] = job.genre
        with self._lock:
            self._finish(job, result)

    def get(self, job_id: str) -> SearchJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def wait(self, job: SearchJob, timeout: float | None = None) -> dict | None:
        """Block until ``job`` has finished and return its result, or None when it is still running after
        ``timeout`` seconds (default: what is left of JOB_TIMEOUT_SECONDS since it started). F11: the
        synchronous /api/discover/search waits here, so it shares the pool's bounds instead of calling out
        on its own request thread."""
        if timeout is None:
            timeout = JOB_TIMEOUT_SECONDS - (self._clock() - job.started)
        job.ended.wait(max(0.0, timeout))
        with self._lock:
            return job.result if job.state != "running" else None

    def snapshot(self, job: SearchJob) -> dict:
        """What the job endpoint says about ``job``: its id, state (running | done | error | timeout), query
        and, once finished, the search result."""
        with self._lock:
            state = job.state
            if state == "running" and self._clock() - job.started > JOB_TIMEOUT_SECONDS:
                state = "timeout"
            return {"id": job.id, "state": state, "title": job.title, "author": job.author,
                    "narrator": job.narrator, "genre": job.genre,
                    "result": job.result if state in ("done", "error") else None}


JOBS = SearchJobs()


# ------------------------------------------------------------------ For you (recommendations)
# Computed from what the library already knows - nothing is sent anywhere but the catalog
# queries below. A refresh asks the catalog at most MAX_CALLS times; the page only ever
# reads the stored result, so a page load never queries the catalog.

RECS_KEY = "for_you"
#: a stored result older than this is refreshed when the For you page is opened
RECS_TTL_SECONDS = 7 * 24 * 3600
TOP_AUTHORS = 5
TOP_NARRATORS = 3
TOP_GENRES = 2
#: the politeness cap: one catalog query per seed, never more than this per refresh
MAX_CALLS = TOP_AUTHORS + TOP_NARRATORS + TOP_GENRES
#: how many results each query asks for, and how many suggestions each seed may keep
QUERY_SIZE = 30
PER_SEED = 6
#: a contributor in a result must match the seed this well to count as "by" / "read by" them.
#: Strictly above util.sim's 0.85 substring floor: "Lee Child" sits inside "Lee Childs Fan
#: Club", which is a different person; spelling and punctuation variants still pass.
NAME_MATCH = 0.9
#: metadata.json is small; anything bigger is not ours
MAX_METADATA_BYTES = 256 * 1024

SECTION_TITLES = {
    "author": "More by authors you own",
    "narrator": "Same narrator",
    "genre": "Same genre",
}


def _row_narrators(row: dict) -> list[str]:
    overrides = _loads(row.get("overrides"))
    if overrides.get("narrator"):
        return split_names(overrides["narrator"])
    match = _loads(row.get("detail")).get("match") or {}
    return [str(n) for n in (match.get("narrators") or []) if str(n or "").strip()]


def _row_genres(row: dict) -> list[str]:
    """Genres from the metadata.json Audiobind wrote beside a published book (the state DB
    does not keep genres). Read only inside OUTPUT_ROOT; anything odd counts as none."""
    output = str(row.get("output") or "")
    if not output:
        return []
    try:
        root = Path(CONFIG.output_root).resolve()
        meta = (Path(output).parent / "metadata.json").resolve()
        if root not in meta.parents or not meta.is_file() or meta.stat().st_size > MAX_METADATA_BYTES:
            return []
        data = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    genres = data.get("genres") if isinstance(data, dict) else None
    return [str(g).strip() for g in (genres or []) if isinstance(g, str) and g.strip()]


def _tally(counter: Counter, spellings: dict, names: list[str]) -> None:
    """Count each normalised name once per book, remembering the most used spelling."""
    for key in {norm(n) for n in names if norm(n)}:
        counter[key] += 1
    for name in names:
        spellings.setdefault(norm(name), Counter())[name] += 1


def _top(counter: Counter, spellings: dict, n: int) -> list[tuple[str, int]]:
    ranked = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
    return [(spellings[key].most_common(1)[0][0], count) for key, count in ranked]


def owned_signals(state, read_genres: bool = True) -> dict:
    """What the library says you like: top authors, narrators and genres by owned count,
    plus the languages your matched books are in (suggestions stay in those)."""
    authors, narrators, genres = Counter(), Counter(), Counter()
    spell_a: dict = {}
    spell_n: dict = {}
    spell_g: dict = {}
    languages: Counter = Counter()
    for row in state.series_rows():
        if not row.get("title"):
            continue
        author = series_mod.unit_author(row)
        if author:
            _tally(authors, spell_a, [author])
        _tally(narrators, spell_n, _row_narrators(row))
        if read_genres:
            _tally(genres, spell_g, _row_genres(row))
        language = norm((_loads(row.get("detail")).get("match") or {}).get("language"))
        if language:
            languages[language] += 1
    return {
        "authors": _top(authors, spell_a, TOP_AUTHORS),
        "narrators": _top(narrators, spell_n, TOP_NARRATORS),
        "genres": _top(genres, spell_g, TOP_GENRES),
        "languages": sorted(languages) or ["english"],
    }


def _all(counter: Counter, spellings: dict) -> list[list]:
    """Every tallied name as [most used spelling, count], by count then name (casefolded)."""
    named = [[spellings[key].most_common(1)[0][0], count] for key, count in counter.items()]
    return sorted(named, key=lambda nc: (-nc[1], nc[0].casefold()))


def _a_person(name) -> bool:
    """False for an empty narrator name and a non-person credit ("Full Cast", "various", ...)."""
    text = " ".join(str(name or "").split())
    return bool(text) and text.casefold() not in matching._NO_PERSON and norm(text) not in matching._NO_PERSON


def library_people(state) -> dict:
    """The Discover dropdown: every author and narrator of the library's titled books, as
    {"authors": [[name, count], ...], "narrators": [...]} (plain lists: JSON-safe). One count per book
    per person, the most used spelling kept, sorted by count then name, no cap. Never raises on a
    malformed row - that row just adds nobody."""
    authors, narrators = Counter(), Counter()
    spell_a: dict = {}
    spell_n: dict = {}
    for row in state.series_rows():
        try:
            if not row.get("title"):
                continue
            author = series_mod.unit_author(row)
            names_a = [author] if isinstance(author, str) and author.strip() else []
            names_n = [n for n in _row_narrators(row) if isinstance(n, str) and _a_person(n)]
        except Exception:  # noqa: BLE001 - one odd row must not take the Discover page down
            log.debug("library_people: row skipped", exc_info=True)
            continue
        _tally(authors, spell_a, [" ".join(n.split()) for n in names_a])
        _tally(narrators, spell_n, [" ".join(n.split()) for n in names_n])
    return {"authors": _all(authors, spell_a), "narrators": _all(narrators, spell_n)}


def _plan(signals: dict) -> list[dict]:
    """The catalog queries one refresh makes - one per seed, capped at MAX_CALLS."""
    plan = []
    for kind, key in (("author", "authors"), ("narrator", "narrators"), ("genre", "genres")):
        for name, owned in signals[key]:
            plan.append({"kind": kind, "seed": name, "owned": owned})
    return plan[:MAX_CALLS]


def _run_query(step: dict) -> list | None:
    if step["kind"] == "author":
        return catalog.query(author=step["seed"], limit=QUERY_SIZE)
    if step["kind"] == "narrator":
        return catalog.query(narrator=step["seed"], limit=QUERY_SIZE)
    return catalog.query(keywords=step["seed"], limit=QUERY_SIZE)


def _credited(step: dict, product: dict) -> bool:
    """An author query must return books by that author, a narrator query books read by them
    (the catalog's name filters are fuzzy). Genre keywords are taken as the catalog ranks them."""
    if step["kind"] == "author":
        return any(sim(a, step["seed"]) >= NAME_MATCH for a in product.get("authors") or [])
    if step["kind"] == "narrator":
        return any(sim(n, step["seed"]) >= NAME_MATCH for n in product.get("narrators") or [])
    return True


def _work_key(product: dict) -> tuple[str, str]:
    authors = product.get("authors") or []
    return norm(product.get("title")), norm(authors[0] if authors else "")


def compute_recommendations(state) -> dict:
    """Run the capped catalog queries and build the For you sections. Never adds anything to
    the wishlist: the result is only stored and shown."""
    signals = owned_signals(state)
    index = LibraryIndex.from_state(state)
    wanted = state.wishlist_asins()
    languages = set(signals["languages"])
    seen_asins: set[str] = set()
    seen_works: set[tuple[str, str]] = set()
    sections = {kind: [] for kind in SECTION_TITLES}
    calls = 0
    failed = 0
    remembered: list[dict] = []
    for step in _plan(signals):
        calls += 1
        products = _run_query(step)
        group = {"seed": step["seed"], "owned": step["owned"], "ok": products is not None, "items": []}
        if products is None:
            failed += 1
            sections[step["kind"]].append(group)
            continue
        rows = [product_dict(p) for p in products if p.asin]
        for row in rows:
            if len(group["items"]) >= PER_SEED:
                break
            if row["asin"] in seen_asins or row["asin"] in wanted:
                continue
            if row.get("language") and norm(row["language"]) not in languages:
                continue
            if not _credited(step, row) or matching.is_knockoff(row, rows) or index.owns(row):
                continue
            work = _work_key(row)
            if work[0] and work in seen_works:
                continue  # another edition of a book already suggested
            seen_asins.add(row["asin"])
            if work[0]:
                seen_works.add(work)
            group["items"].append(row)
        remembered.extend(group["items"])
        sections[step["kind"]].append(group)
    if remembered:
        state.catalog_seen_put(remembered)
    return {
        "calls": calls,
        "failed": failed,
        "signals": {k: [list(pair) for pair in signals[k]] for k in ("authors", "narrators", "genres")},
        "sections": [{"kind": kind, "title": SECTION_TITLES[kind], "groups": sections[kind]} for kind in SECTION_TITLES],
    }


def refresh_recommendations(state) -> dict:
    """Compute and store. A refresh that reached the catalog for nothing keeps the last good
    result (marked with the failure) rather than replacing it with an empty page."""
    result = compute_recommendations(state)
    if result["calls"] and result["failed"] == result["calls"]:
        previous = state.discover_cache_get(RECS_KEY)
        if previous and previous["payload"].get("sections"):
            kept = dict(previous["payload"])
            kept["last_error"] = "unreachable"
            state.discover_cache_put(RECS_KEY, kept)
            return kept
    state.discover_cache_put(RECS_KEY, result)
    return result


#: tests replace this; the background refresher calls it with (state)
REFRESH = refresh_recommendations


def recs_stale(record: dict | None, now: float | None = None) -> bool:
    if not record:
        return True
    now = time.time() if now is None else now
    return now - float(record.get("fetched_at") or 0) > RECS_TTL_SECONDS


class RecsRefresher:
    """At most one recommendations refresh in flight; a second request while it runs is dropped."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running = False
        self._thread: threading.Thread | None = None

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._running

    def schedule(self, state) -> bool:
        with self._lock:
            if self._running:
                return False
            self._running = True
            thread = threading.Thread(target=self._run, args=(state,), name="for-you", daemon=True)
            self._thread = thread
            thread.start()
        return True

    def join(self, timeout: float | None = None) -> None:
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _run(self, state) -> None:
        try:
            REFRESH(state)
        except Exception as exc:  # noqa: BLE001 - a background thread has nobody to raise to
            log.warning("For you refresh stopped: %s", exc)
        finally:
            with self._lock:
                self._running = False


RECS_REFRESHER = RecsRefresher()


def request_refresh(state, force: bool = False) -> bool:
    """Queue a background refresh: always when ``force`` (the Refresh button), otherwise only
    when nothing is stored yet or the stored result is older than RECS_TTL_SECONDS. A fresh
    result means no catalog call at all."""
    if not force and not recs_stale(state.discover_cache_get(RECS_KEY)):
        return False
    return RECS_REFRESHER.schedule(state)


def recommendations(state) -> dict:
    """The stored For you result as the page / API shows it - cache only, never the network.

    Every item is checked again against the library and the wishlist as they are now, so a
    book you got or wished for since the last refresh is no longer suggested.
    """
    record = state.discover_cache_get(RECS_KEY)
    payload = (record or {}).get("payload") or {}
    index = LibraryIndex.from_state(state)
    wanted = state.wishlist_asins()
    sections = []
    for section in payload.get("sections") or []:
        groups = []
        for group in section.get("groups") or []:
            items = [dict(i, in_library=False, wishlisted=False, knockoff=False)
                     for i in group.get("items") or []
                     if i.get("asin") not in wanted and not index.owns(i)]
            groups.append({**group, "items": items})
        sections.append({**section, "groups": groups})
    return {
        "fetched_at": (record or {}).get("fetched_at"),
        "stale": recs_stale(record),
        "refreshing": RECS_REFRESHER.busy,
        "calls": payload.get("calls", 0),
        "failed": payload.get("failed", 0),
        "last_error": payload.get("last_error", ""),
        "signals": payload.get("signals") or {"authors": [], "narrators": [], "genres": []},
        "sections": sections,
    }


__all__ = [
    "MAX_CALLS",
    "ORIGINS",
    "RECS_REFRESHER",
    "WISHLIST_WANTED",
    "LibraryIndex",
    "add",
    "compute_recommendations",
    "known_product",
    "mark",
    "owned_signals",
    "product_dict",
    "public_row",
    "recommendations",
    "refresh_recommendations",
    "request_refresh",
    "search",
    "series_entry",
    "want_missing",
    "wishlist_item",
]

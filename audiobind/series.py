"""Series shelf: which series your library holds, how long they are on Audible, what's missing.

Three sources, read in this order of trust, say which series a book belongs to:

* the operator's metadata overrides (series / series index) - a human typed them;
* the series and sequence persisted with the catalog match (0.15.0-dev2 onward);
* the published output path, ``<author>/<series>/<NN> - <title>/<title>.m4b``;
* the source folder, ``Lee Child - Jack Reacher/14 - 61 Hours`` - the weakest guess.

Books are grouped by (series, author). Every series you hold at least one book of gets its
full listing from the Audible catalog, once a day at most, in a background thread - a page
view only ever reads the last stored listing. The shelf then gates on the catalog's size, not
on how many you own: a series with two or more numbered entries gets a card even when you
hold a single book (the case you most want to hear about), and a series the catalog lists
with exactly one entry is a one-off and gets none. Until the listing is fetched the card
shows "fetching series size" and the shelf never guesses a total; when the listing can't be
fetched, or the catalog has no such series, only a series you hold two or more books of stays.
Series with two or more of your books sort before the single-book ones.

Gap rules: only whole-number sequences count. Novellas with no number and "between the
numbers" entries like 23.6 are listed apart and never counted as missing. A sequence is
owned when one of your books is matched or pinned to that entry's ASIN, carries that
number, or has that exact title; "I have this" marks an ASIN as owned without a rip.

Which entry names a number (``prefer_entry``), what is a part and not a book (``is_part_title``),
that "owned" counts distinct numbers rather than rows, and when the local recording index marks
a slot uncertain (``_index_check``) are documented where they are implemented (AB-SERIES-SLOT).
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import Counter, deque
from functools import cmp_to_key
from pathlib import Path

from . import catalog, catalog_index, markers, matching
from . import overrides as overrides_mod
from .config import CONFIG
from .state import INGEST_KEY_PREFIX, SOURCE_INGEST, key_source
from .units import split_author_title, split_unit_key
from .util import SERIES_DIR_RE, clean, norm, sim
from .util import loads_dict as _loads

log = logging.getLogger("audiobind")

#: a good listing is re-fetched after a day; a failed or empty one is retried sooner
TTL_OK_SECONDS = 24 * 3600
TTL_FAIL_SECONDS = 2 * 3600
#: owning this many books keeps a series on the shelf without a usable catalog listing, and
#: sorts it ahead of the single-book series
MIN_OWNED = 2

_INT_RE = re.compile(r"^\s*0*(\d{1,4})(?:\.0+)?\s*$")
_BETWEEN_RE = re.compile(r"^\d+\.\d+$")
_LEAF_SEQ_RE =re.compile(r"^\s*(?:book\s*|#\s*)?(\d{1,3})(?:\s*[-–—.)]\s*|\s+)(?=\S)", re.I)


# ------------------------------------------------------------------ small helpers
def seq_number(sequence) -> int | None:
    """'19' / '019' / '19.0' -> 19; '', '23.6', '1-3' -> None (not a whole number)."""
    match = _INT_RE.match(str(sequence if sequence is not None else ""))
    return int(match.group(1)) if match else None


#: a trailing edition tag on a series title: (abridged), [Unabridged], - abridged
_EDITION_TAG_RE = re.compile(r"\s*(?:\((?:un)?abridged\)|\[(?:un)?abridged\]|-\s*(?:un)?abridged)\s*$", re.I)


def series_key(name: str) -> str:
    """'A Lincoln Lawyer Novel' and 'Lincoln Lawyer' are the same series."""
    # Match the tag before norm removes the punctuation that distinguishes it.
    tag = _EDITION_TAG_RE.search(name or "")
    key = norm(name[:tag.start()] if tag else name)
    key = re.sub(r"^(a|an|the) ", "", key)
    key = re.sub(r" (series|novels?|saga|books?)$", "", key)
    return key.strip()


def group_key(name: str, author: str) -> str:
    return f"{series_key(name)}|{norm(author)}"


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", norm(text)).strip("-")


# ------------------------------------------------------------------ which series is a book in
def _from_output(output: str) -> tuple[str, str]:
    """``<author>/<series>/<NN> - <title>/<title>.m4b`` -> (series, NN). Anything else -> ('', '')."""
    if not output:
        return "", ""
    path = Path(output)
    try:
        parts = path.relative_to(CONFIG.output_root).parts
    except ValueError:
        parts = path.parts[-4:]
    if len(parts) != 4 or not parts[3].lower().endswith((".m4b", ".mp3")):
        return "", ""
    match = re.match(r"^(.+?) - ", parts[2])
    if not match:
        return "", ""
    number = seq_number(match.group(1))
    return parts[1], str(number) if number is not None else match.group(1)


def _from_folder(rel_path: str, author: str, title: str) -> tuple[str, str]:
    """``Lee Child - Jack Reacher/14 - 61 Hours`` -> ('Jack Reacher', '14'). Conservative."""
    # an ingest row's key carries an "ingest:" prefix that is not part of any folder name
    if key_source(rel_path) == SOURCE_INGEST:
        rel_path = rel_path[len(INGEST_KEY_PREFIX):]
    segments = [s for s in Path(split_unit_key(rel_path)[0]).parts if s]
    if len(segments) < 2:
        return "", ""
    leaf, ancestors = segments[-1], segments[:-1]
    series = ""
    for segment in reversed(ancestors):
        seg_author, seg_rest = split_author_title(segment)
        if seg_author and seg_rest and author and sim(seg_author, author) >= 0.85:
            if norm(seg_rest) not in (norm(title), norm(author)):
                series = clean(seg_rest)
                break
        if SERIES_DIR_RE.search(segment) and (not author or sim(segment, author) < 0.5):
            series = clean(re.sub(r"(?i)\bseries\b", " ", segment))
            break
    if not series:
        return "", ""
    leaf_match = _LEAF_SEQ_RE.match(leaf)
    return series, leaf_match.group(1) if leaf_match else ""


def unit_series(row: dict) -> tuple[str, str]:
    """(series name, sequence) for one state row; ('', '') when nothing says it is in one."""
    overrides = overrides_mod.normalise(_loads(row.get("overrides")))
    if overrides.get("series") and overrides.get("series_index"):
        # the detail blob is only parsed when nothing above it answers
        return overrides["series"], overrides["series_index"]
    # Q-B12: the value the panel shows and the file is tagged with, overrides on top
    name, sequence, _source = overrides_mod.series_of(_loads(row.get("detail")).get("match"), overrides)
    if name:
        return name, sequence
    series, sequence = _from_output(row.get("output") or "")
    if series:
        return series, sequence
    return _from_folder(row.get("path") or "", unit_author(row), row.get("title") or "")


def unit_author(row: dict) -> str:
    overrides = _loads(row.get("overrides"))
    if overrides.get("authors"):
        return str(overrides["authors"][0])
    if row.get("author"):
        return str(row["author"])
    match = _loads(row.get("detail")).get("match") or {}
    authors = match.get("authors") or []
    return str(authors[0]) if authors else ""


# ------------------------------------------------------------------ grouping
def group_rows(rows: list[dict]) -> dict[str, dict]:
    """{group key: {"name", "author", "books": [...]}} for every series that has any book."""
    groups: dict[str, dict] = {}
    for row in rows:
        name, sequence = unit_series(row)
        if not name or not series_key(name):
            continue
        author = unit_author(row)
        key = group_key(name, author)
        group = groups.setdefault(key, {"key": key, "names": Counter(), "authors": Counter(), "books": []})
        group["names"][name] += 1
        if author:
            group["authors"][author] += 1
        asins = [a for a in (row.get("asin"), row.get("asin_override")) if a]
        group["books"].append(
            {
                "path": row.get("path") or "",
                "title": row.get("title") or "",
                "sequence": sequence,
                "asins": asins,
                "asin": asins[0] if asins else "",
                "has_output": bool(row.get("output")),
                "status": row.get("status") or "",
            }
        )
    for group in groups.values():
        group["name"] = group["names"].most_common(1)[0][0]
        group["author"] = group["authors"].most_common(1)[0][0] if group["authors"] else ""
    return groups


# ------------------------------------------------------------------ the Audible listing
#: a title that names a part of a book or a separate production, not the book itself. Deliberately
#: no "abridged": Audible's own abridged labels are unreliable (the complete World War Z carries one)
_PART_TITLE_RE = re.compile(
    markers.INSTALLMENT_PATTERN  # "(1 of 3)", "Part 2 of 4" - shared with matching (2026-12-30-matching-4)
    + r"|\bdramati[sz]ed\s+adaptation\b|\bfull[\s-]+cast\b|\bgraphic\s*audio\b"
    r"|\baudio\s+drama\b|\bradio\s+drama\b",
    re.I,
)


def is_part_title(title: str) -> bool:
    """True when the title carries a part split or marks a separate production: ``N of M``,
    Dramatized Adaptation, Full Cast, Graphic Audio, Audio Drama, Radio Drama (case-insensitive)."""
    return bool(_PART_TITLE_RE.search(str(title or "")))


def prefer_entry(candidate: dict, incumbent: dict, owned_asins: set[str]) -> bool:
    """Whether ``candidate`` should take a numbered slot from ``incumbent`` (same number).

    Order, first difference wins: (1) the entry you own over one you do not; (2) the greater
    ``runtime_min``, so a whole book beats a shorter edition of it, and a missing runtime (0)
    loses to any runtime; (3) ``format_type == "unabridged"`` over any other value; (4) otherwise
    the incumbent stays, i.e. the earlier arrival. ``format_type`` is a tie-break only, never a filter.
    """
    def rank(item: dict) -> tuple:
        return (
            item["asin"] in owned_asins,
            int(item.get("runtime_min") or 0),
            item.get("format_type") == "unabridged",
        )

    return rank(candidate) > rank(incumbent)


def pick_series(products: list[dict], name: str, owned_asins: set[str]) -> dict | None:
    """From raw catalog products, the entries of the one series called ``name``.

    The series ASIN is chosen by vote among products whose series title matches; a product
    you own counts extra. Entries come from that listing and from listings verified to be the same
    series (``_equivalent_listings``); an unrelated series that only shares the name contributes
    nothing. One entry per whole
    number, chosen by ``prefer_entry``. An entry whose title says it is a part of a book or a
    separate production (``is_part_title``) is listed in the extras, never in a numbered slot.
    """
    want = series_key(name)
    votes: Counter[str] = Counter()
    titles: dict[str, str] = {}
    for product in products:
        for entry in product.get("series") or []:
            sasin = str(entry.get("asin") or "")
            if not sasin or series_key(str(entry.get("title") or "")) != want:
                continue
            votes[sasin] += 5 if product.get("asin") in owned_asins else 1
            titles.setdefault(sasin, str(entry.get("title") or ""))
    if not votes:
        return None
    series_asin = votes.most_common(1)[0][0]
    allowed = _equivalent_listings(products, series_asin, titles)

    numbered: dict[int, dict[str, dict]] = {}
    extras: dict[str, dict] = {}
    for product in products:
        language = str(product.get("language") or "")
        if language and not language.lower().startswith("english"):
            continue
        for entry in product.get("series") or []:
            if str(entry.get("asin") or "") not in allowed:
                continue
            minutes = float(product.get("runtime_length_min") or 0)
            item = {
                "asin": str(product.get("asin") or ""),
                "title": str(product.get("title") or ""),
                "sequence": str(entry.get("sequence") or "").strip(),
                "hours": round(minutes / 60, 1),
                "runtime_min": int(round(minutes)),
                "format_type": str(product.get("format_type") or ""),
                "image": catalog.product_image(product),
                "release_date": str(product.get("release_date") or ""),
            }
            if not item["asin"]:
                continue
            if is_part_title(item["title"]):
                # a part of a book or a separate production is never a numbered slot
                item["part"] = True
                extras.setdefault(norm(item["title"]) or item["asin"], item)
                continue
            number = seq_number(item["sequence"])
            if number is None:
                extras.setdefault(norm(item["title"]) or item["asin"], item)
                continue
            numbered.setdefault(number, {}).setdefault(item["asin"], item)
    if not numbered and not extras:
        return None
    alts = {str(n): _rank_slot(numbered[n].values(), owned_asins) for n in sorted(numbered)}
    entries = [slot[0] for slot in alts.values()] + sorted(extras.values(), key=lambda e: e["title"])
    return {"series_asin": series_asin, "title": titles.get(series_asin, name), "entries": entries,
            "alts": alts}


def _edition_variant(title: str, other: str) -> bool:
    """True when exactly one of two series titles carries a trailing edition tag and the rest is
    the same title: 'The Camel Club (abridged)' is an edition listing of 'The Camel Club'."""
    tagged = [bool(_EDITION_TAG_RE.search(t or "")) for t in (title, other)]
    if tagged[0] == tagged[1]:
        return False
    base = [norm(_EDITION_TAG_RE.sub("", t or "")) for t in (title, other)]
    return bool(base[0]) and base[0] == base[1]


def _equivalent_listings(products: list[dict], series_asin: str, titles: dict[str, str]) -> set[str]:
    """The series ASINs whose entries belong in the listing for ``series_asin``.

    A same-key listing joins only on independent evidence that it is the same series: a product
    filed in both listings, or a title that is the joined listing's title plus an edition tag.
    Identical names alone are not evidence; two authors can share a series name. Joins chain."""
    allowed = {series_asin}
    linked: dict[str, set[str]] = {}
    for product in products:
        listed = {str(e.get("asin") or "") for e in product.get("series") or []} & set(titles)
        for sasin in listed:
            linked.setdefault(sasin, set()).update(listed - {sasin})
    grew = True
    while grew:
        grew = False
        for sasin, title in titles.items():
            if sasin in allowed:
                continue
            if linked.get(sasin, set()) & allowed or any(_edition_variant(title, titles[a]) for a in allowed):
                allowed.add(sasin)
                grew = True
    return allowed


def _rank_slot(entries, owned_asins: set[str]) -> list[dict]:
    """Keep the full reading first when runtimes establish an abridged alternative."""
    longest = max(entries, key=_entry_minutes)
    owned = set() if any(_shorter_edition(entry, longest) for entry in entries) else owned_asins

    def compare(left: dict, right: dict) -> int:
        return prefer_entry(right, left, owned) - prefer_entry(left, right, owned)

    return sorted(entries, key=cmp_to_key(compare))


def _shorter_edition(entry: dict, full: dict) -> bool:
    return matching.is_short_edition(_entry_minutes(entry) / 60, _entry_minutes(full) / 60)


def cached_alternatives(state, asin: str):
    """Yield (series key, alternative, winner) for an ASIN in stored numbered slots."""
    for key, record in state.series_cache_all().items():
        if not record["ok"]:
            continue
        for slot in (record["payload"].get("alts") or {}).values():
            for entry in slot[1:]:
                if entry["asin"] == asin:
                    yield key, entry, slot[0]


def full_reading_for_wish(state, asin: str) -> dict | None:
    """The full reading to offer when a plain ASIN add conflicts with a saved preference."""
    for key, entry, winner in cached_alternatives(state, asin):
        if state.series_pref_get(key) == "unabridged" and _shorter_edition(entry, winner):
            return winner
    return None


def fetch_series(name: str, author: str, owned_asins: set[str]) -> dict | None:
    """The full Audible listing for one series, or None when the catalog could not be reached.

    Walks up to SERIES_MAX_PAGES pages (whether the API counts pages from 0 or 1, the
    de-duplication by product ASIN keeps the walk correct). An empty dict means the catalog
    answered but has no such series. A page that fails after the first one gives
    ``{"incomplete": True}``: the walk was cut short, so no listing is built from the pages that did
    arrive (a partial listing would read as a complete one and hide the missing books).
    """
    products: list[dict] = []
    seen: set[str] = set()
    idle_pages = 0
    for page in range(catalog.SERIES_MAX_PAGES):
        batch = catalog.series_products(name, author, page)
        if batch is None:
            if page == 0:
                return None
            return {"incomplete": True}
        fresh = [p for p in batch if p.get("asin") and p["asin"] not in seen]
        seen.update(p["asin"] for p in fresh)
        products.extend(fresh)
        idle_pages = 0 if fresh else idle_pages + 1
        if len(batch) < catalog.SERIES_PAGE_SIZE or idle_pages >= 2:
            break
    picked = pick_series(products, name, owned_asins)
    if picked is None and author:
        # the author filter can hide a series filed under a co-author's name
        batch = catalog.series_products(name, "", 0)
        if batch:
            picked = pick_series(batch, name, owned_asins)
    return picked or {}


#: tests replace this; the refresher calls it with (name, author, owned_asins)
FETCH = fetch_series


def is_stale(record: dict | None, now: float | None = None) -> bool:
    if not record:
        return True
    now = time.time() if now is None else now
    good = record.get("ok") and not (record.get("payload") or {}).get("last_error")
    return now - float(record.get("fetched_at") or 0) > (TTL_OK_SECONDS if good else TTL_FAIL_SECONDS)


def _listing_images(payload: dict) -> list[tuple[str, str]]:
    """Allow cover proxying and ownership marks for listings and their alternatives."""
    entries = list(payload.get("entries") or [])
    for slot in (payload.get("alts") or {}).values():
        entries.extend(slot[1:])  # the winner is already in entries
    return [(e["asin"], e.get("image", "")) for e in entries if e.get("asin")]


def refresh_one(state, job: dict) -> None:
    """Fetch one series and store the outcome. A failure never discards a good old listing."""
    try:
        result = FETCH(job["name"], job["author"], set(job.get("owned_asins") or ()))
    except Exception as exc:  # noqa: BLE001 - one series must not stop the others
        log.debug("series lookup for %s failed: %s", job["name"], exc)
        result = None
    previous = job.get("previous") or {}
    if result and result.get("entries") and not result.get("incomplete"):
        payload = {**result, "fetched_at": time.time()}
        state.series_cache_put(job["key"], True, payload, _listing_images(payload))
        return
    if result is None:
        reason = "unreachable"
    elif result.get("incomplete"):
        reason = "incomplete"  # shown as unreachable (source_of), kept on the short failure TTL
    else:
        reason = "not_found"
    if previous.get("ok"):
        old = dict(previous.get("payload") or {})
        old["last_error"] = reason
        state.series_cache_put(job["key"], True, old, _listing_images(old))
    else:
        state.series_cache_put(job["key"], False, {"reason": reason}, [])


class Refresher:
    """The one background worker for slow, outward lookups: at most one thread, ever.

    Series refreshes are the main work: while one is queued or running, a second request is dropped.
    The same thread also takes small one-off tasks (``warm``: a cover download a page asked for). They
    run after whatever is already queued, and neither side ever makes a web request wait."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._work: deque = deque()  # ("series", state, job) or ("task", callable, None)
        self._series_left = 0        # series jobs queued or running: what ``busy`` reports
        self._running = False        # a worker thread is alive and draining ``_work``
        self._thread: threading.Thread | None = None

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._series_left > 0

    def schedule(self, state, jobs: list[dict]) -> bool:
        if not jobs:
            return False
        with self._lock:
            if self._series_left > 0:
                return False
            self._series_left = len(jobs)
            self._work.extend(("series", state, job) for job in jobs)
            self._start_locked()
        return True

    def warm(self, task) -> None:
        """Queue one small background task (a cover download) on the worker; it returns at once."""
        with self._lock:
            self._work.append(("task", task, None))
            self._start_locked()

    def _start_locked(self) -> None:
        if self._running:
            return
        self._running = True
        thread = threading.Thread(target=self._run, name="series", daemon=True)
        self._thread = thread
        thread.start()

    def join(self, timeout: float | None = None) -> None:
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._work:
                    self._running = False
                    return
                kind, first, second = self._work.popleft()
            try:
                if kind == "series":
                    refresh_one(first, second)
                else:
                    first()
            except Exception as exc:  # noqa: BLE001 - a background thread has nobody to raise to
                log.debug("background %s stopped: %s", kind, exc)
            finally:
                if kind == "series":
                    with self._lock:
                        self._series_left = max(0, self._series_left - 1)


REFRESHER = Refresher()


# ------------------------------------------------------------------ the gap computation
#: where a series total comes from - the page says which, and never invents a number
SOURCE_CATALOG = "catalog"          # a stored Audible listing: the total is known
SOURCE_PENDING = "pending"          # never asked yet: the background refresher will
SOURCE_NOT_FOUND = "not_found"      # the catalog answered and has no such series
SOURCE_UNREACHABLE = "unreachable"  # the catalog could not be reached; retried later


def source_of(record: dict | None) -> str:
    if not record:
        return SOURCE_PENDING
    if record.get("ok") and (record.get("payload") or {}).get("entries"):
        return SOURCE_CATALOG
    reason = str((record.get("payload") or {}).get("reason") or "")
    return SOURCE_NOT_FOUND if reason == SOURCE_NOT_FOUND else SOURCE_UNREACHABLE


# ------------------------------------------------------------------ the recording index's veto
#: the chosen entry may differ from the index's runtime by this much (percent of the index's) before
#: the slot is called uncertain
INDEX_TOLERANCE_PCT = 5.0
#: an index answer is remembered this long (and until the index file changes): the shelf is rebuilt on
#: every page view and for the rail badge, and a series has dozens of slots
INDEX_MEMO_SECONDS = 600.0
INDEX_MEMO_MAX = 4000
_index_memo: dict[tuple, tuple[float, dict | None]] = {}

VERDICT_UNCERTAIN = "uncertain"
VERDICT_CONFIRMED = "confirmed"


def _index_stamp() -> tuple | None:
    try:
        info = catalog_index.db_path().stat()
    except OSError:
        return None
    return (info.st_mtime_ns, info.st_size)


def _entry_minutes(entry: dict) -> int:
    """The listing entry's runtime in minutes; entries stored before 0.26.8-dev2 only have hours."""
    minutes = entry.get("runtime_min")
    if minutes:
        return int(minutes)
    return int(round(float(entry.get("hours") or 0) * 60))


def _index_check(name: str, number: int, asin: str, minutes: int) -> dict | None:
    """What the local recording index says about one slot; None says nothing.

    The index only ever vetoes. ``uncertain`` when the index has this series position with a runtime
    and the entry's runtime is more than INDEX_TOLERANCE_PCT away from every recording of that work
    (a work with an abridged and a full recording is not contradicted by either); ``confirmed`` when
    the entry's ASIN is one of the work's recorded ASINs. A series or position the index lacks, or
    a position with no runtime, yields None: no guess, no gap. Reads the index through
    ``catalog_index.lookup`` only - local SQLite, never the network.
    """
    recordings = catalog_index.lookup(series=name, position=number, limit=20)
    if not recordings:
        return None
    runtimes = [r["runtime_min"] for r in recordings if r.get("runtime_min")]
    if not runtimes:
        return None  # the position is known but has no length to hold the entry against
    if minutes:
        nearest = min(abs(minutes - m) / m * 100 for m in runtimes)
        if nearest > INDEX_TOLERANCE_PCT:
            full = [r["runtime_min"] for r in recordings if r.get("runtime_min") and not r.get("abridged")]
            lead = full[0] if full else runtimes[0]
            return {"verdict": VERDICT_UNCERTAIN, "index_min": int(lead)}
    works = {r["work_id"] for r in recordings}
    if asin and works & {r["work_id"] for r in catalog_index.lookup(asin=asin, limit=20)}:
        return {"verdict": VERDICT_CONFIRMED}
    return None


def index_verdict(name: str, number: int, entry: dict) -> dict | None:
    """``_index_check`` for one listing entry: an off, absent, broken or silent index gives None."""
    try:
        if not catalog_index.enabled():
            return None
        asin = str(entry.get("asin") or "")
        minutes = _entry_minutes(entry)
        key = (_index_stamp(), series_key(name), number, asin, minutes)
        now = time.monotonic()
        hit = _index_memo.get(key)
        if hit and now - hit[0] < INDEX_MEMO_SECONDS:
            return hit[1]
        verdict = _index_check(name, number, asin, minutes)
        if len(_index_memo) >= INDEX_MEMO_MAX:
            _index_memo.clear()
        _index_memo[key] = (now, verdict)
        return verdict
    except Exception as exc:  # noqa: BLE001 - the index is evidence; it must never break the shelf
        log.debug("series index check for %s #%s failed: %s", name, number, exc)
        return None


def compute(
    group: dict, record: dict | None, marks: set[str], preference: str = "unabridged",
) -> dict:
    """One series card: owned, total (only when known), missing, the cover strip, the extras."""
    books = group["books"]
    view = {
        "key": group["key"],
        "preference": preference,
        "name": group["name"],
        "author": group["author"],
        "owned": len(books),  # known listing: replaced below by the distinct numbered entries you hold
        "books": len(books),  # library rows in the series; what the shelf gate and the sort read
        "paths": [b["path"] for b in books],
        "known": False,
        "total": None,
        "have": None,
        "missing": [],
        "coming": [],
        "marked": [],
        "uncertain": [],
        "confirmed": [],
        "tiles": [],
        "extras": [],
        "unnumbered": 0,
        "between": [],
        "other": 0,
        "next_gap": None,
        "avg_hours": 0.0,
        "fetched_at": None,
        "source": source_of(record),
        "last_error": "",
        "catalog_numbered": 0,
        "catalog_entries": 0,
    }
    payload = (record or {}).get("payload") or {}
    entries = payload.get("entries") or []
    if not (record and record.get("ok") and entries):
        return view

    if payload.get("title"):
        view["name"] = payload["title"]
    view["fetched_at"] = payload.get("fetched_at")
    view["last_error"] = str(payload.get("last_error") or "")
    alts = payload.get("alts") or {}
    numbered = {}
    for entry in entries:
        number = seq_number(entry.get("sequence"))
        if number is not None and not entry.get("part"):
            numbered.setdefault(number, entry)
    if preference == "abridged":
        for n, winner in numbered.items():
            slot = alts.get(str(n)) or []
            numbered[n] = next((e for e in slot[1:] if _shorter_edition(e, winner)), winner)
    view["catalog_numbered"] = len(numbered)
    view["catalog_entries"] = len(entries)
    by_asin = {e["asin"]: n for n, e in numbered.items()}
    for n in numbered:
        by_asin.update((e["asin"], n) for e in alts.get(str(n), ()))
    by_title = {norm(e.get("title")): n for n, e in numbered.items() if norm(e.get("title"))}

    owned_by_number: dict[int, dict] = {}
    owned_asins: set[str] = set()
    for book in books:
        owned_asins.update(book["asins"])
        number = next((by_asin[a] for a in book["asins"] if a in by_asin), None)
        if number is None:
            number = seq_number(book["sequence"])
        if number is None:
            number = by_title.get(norm(book["title"]))
        if number is not None:
            owned_by_number.setdefault(number, book)

    marked = {n for n, e in numbered.items() if e["asin"] in marks and n not in owned_by_number}
    # the index may veto a slot you do not hold: an uncertain slot is not "missing", so it is never wanted
    open_slots = numbered.keys() - owned_by_number.keys() - marked
    coming = {n for n in open_slots if catalog.upcoming_release(numbered[n].get("release_date"))}
    released = open_slots - coming
    verdicts = {}
    for n in sorted(released):
        verdict = index_verdict(view["name"], n, numbered[n])
        if verdict:
            verdicts[n] = verdict
    uncertain = {n for n, v in verdicts.items() if v["verdict"] == VERDICT_UNCERTAIN}
    missing = sorted(released - uncertain)
    every = sorted(set(numbered) | set(owned_by_number))

    view["known"] = True
    view["total"] = len(every)
    view["have"] = len(every) - len(missing) - len(uncertain) - len(coming)
    view["owned"] = view["have"]  # entries you hold, the number "missing" is computed against - never rows
    view["missing"] = [{"n": n, **numbered[n]} for n in missing]
    view["coming"] = [{"n": n, **numbered[n]} for n in sorted(coming)]
    view["marked"] = [{"n": n, **numbered[n]} for n in sorted(marked)]
    view["uncertain"] = [
        {"n": n, **numbered[n], "index_hours": round(verdicts[n]["index_min"] / 60, 1)}
        for n in sorted(uncertain)
    ]
    view["confirmed"] = [n for n, v in sorted(verdicts.items()) if v["verdict"] == VERDICT_CONFIRMED]
    hours = [m["hours"] for m in view["missing"] if m.get("hours")]
    view["avg_hours"] = round(sum(hours) / len(hours), 1) if hours else 0.0
    if missing:
        view["next_gap"] = {"n": missing[0], "title": numbered[missing[0]].get("title", "")}
    for n in every:
        if n in owned_by_number:
            book = owned_by_number[n]
            title = numbered[n]["title"] if n in numbered else book["title"]
            tile = {"n": n, "kind": "owned", "title": title, "path": book["path"],
                    "asin": book["asin"], "has_output": book["has_output"]}
            slot = (alts.get(str(n)) or []) if preference == "unabridged" else []
            for entry in slot[1:]:
                if book["asin"] == entry["asin"] and _shorter_edition(entry, slot[0]):
                    tile.update(short_copy=True, copy_hours=entry["hours"], full_hours=slot[0]["hours"])
                    break
            view["tiles"].append(tile)
        elif n in marked or n in coming:
            kind = "marked" if n in marked else "coming"
            view["tiles"].append(
                {"n": n, "kind": kind, "title": numbered[n]["title"], "path": "",
                 "asin": numbered[n]["asin"], "has_output": False}
            )
        elif n in uncertain:
            view["tiles"].append(
                {"n": n, "kind": "uncertain", "title": numbered[n]["title"], "path": "",
                 "asin": numbered[n]["asin"], "has_output": False}
            )
        else:
            view["tiles"].append(
                {"n": n, "kind": "gap", "title": numbered[n]["title"], "path": "",
                 "asin": numbered[n]["asin"], "has_output": False}
            )
    for entry in entries:
        sequence = str(entry.get("sequence") or "").strip()
        if entry.get("part"):
            kind = "part"  # a part of a book or a separate production: listed, never counted
        elif seq_number(sequence) is not None:
            continue
        elif not sequence:
            kind = "unnumbered"
            view["unnumbered"] += 1
        elif _BETWEEN_RE.match(sequence):
            kind = "between"
            view["between"].append(sequence)
        else:
            kind = "other"  # "1-3", "1, 2": box sets and collections
            view["other"] += 1
        view["extras"].append({**entry, "kind": kind, "owned": entry["asin"] in owned_asins})
    return view


def on_shelf(view: dict) -> bool:
    """Whether a series earns a card: the catalog's size decides, never a guess."""
    if view["source"] == SOURCE_PENDING:
        return True  # not fetched yet: show it as "fetching series size"
    if view["known"]:
        if view["catalog_entries"] == 1:
            return False  # a genuine one-off is not a series worth a card
        return view["catalog_numbered"] >= 2 or view["books"] >= MIN_OWNED
    return view["books"] >= MIN_OWNED  # not found / unreachable: only a real multi-book series


def _order(view: dict) -> tuple:
    """Multi-book series first; in each group: gaps (most missing first), complete, unknown."""
    lead = 0 if view["books"] >= MIN_OWNED else 1
    if not view["known"]:
        return (lead, 2, 0, norm(view["name"]))
    if view["missing"]:
        return (lead, 0, -len(view["missing"]), norm(view["name"]))
    return (lead, 1, 0, norm(view["name"]))


def aggregate(state, refresh: bool = True) -> dict:
    """The whole shelf, from the DB and the stored listings only - never the network.

    With ``refresh`` the stale listings are queued for the background refresher.
    """
    groups = group_rows(state.series_rows())
    cache = state.series_cache_all()
    marks = state.owned_marks()
    prefs = state.series_prefs_all()  # 2026-12-28-web-10: one query, not one locked query per series
    shelf = list(groups.values())
    views = []
    for group in shelf:
        key = group["key"]
        view = compute(group, cache.get(key), marks, prefs.get(key, "unabridged"))
        if on_shelf(view):
            views.append(view)
    views.sort(key=_order)

    used: set[str] = set()
    for view in views:
        slug = _slugify(series_key(view["name"])) or "series"
        if slug in used:
            slug = f"{slug}-{_slugify(view['author']) or 'more'}"
        while slug in used:
            slug += "-x"
        used.add(slug)
        view["slug"] = slug

    by_path = {}
    for view in views:
        for path in view["paths"]:
            by_path.setdefault(path, view)

    if refresh:
        now = time.time()
        jobs = []
        for group in shelf:
            record = cache.get(group["key"])
            if is_stale(record, now):
                owned = {a for b in group["books"] for a in b["asins"]}
                jobs.append(
                    {"key": group["key"], "name": group["name"], "author": group["author"],
                     "owned_asins": sorted(owned), "previous": record}
                )
        REFRESHER.schedule(state, jobs)

    return {
        "series": views,
        "by_path": by_path,
        "missing_total": sum(len(v["missing"]) for v in views if v["known"]),
    }


def missing_total(state) -> int:
    """The rail badge: missing books across every series whose size is known (cache only)."""
    return aggregate(state, refresh=False)["missing_total"]


def public(view: dict) -> dict:
    """A series card as the /api/series JSON shows it."""
    keep = ("slug", "name", "author", "preference", "owned", "known", "total", "have", "missing", "marked",
            "uncertain", "confirmed", "extras", "unnumbered", "between", "other", "next_gap", "avg_hours",
            "fetched_at",
            "source", "last_error")
    out = {k: view.get(k) for k in keep}
    out["tiles"] = [dict(tile) for tile in view["tiles"]]
    for group in ("missing", "coming"):
        out[group] = [{k: m.get(k) for k in ("n", "asin", "title", "hours", "release_date")}
                      for m in view.get(group, [])]
    out["marked"] = [{k: m.get(k) for k in ("n", "asin", "title")} for m in view["marked"]]
    out["uncertain"] = [{k: m.get(k) for k in ("n", "asin", "title", "hours", "index_hours")}
                        for m in view["uncertain"]]
    out["extras"] = [{k: e.get(k) for k in ("sequence", "asin", "title", "hours", "kind", "owned")}
                     for e in view["extras"]]
    return out

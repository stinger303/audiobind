"""Audible catalog search and Audnex metadata - both free, no key required."""

from __future__ import annotations

import http.client
import json
import logging
import math
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date

from .config import effective_val
from .http_redirect import CrossOriginRedirect, SameOriginRedirects

USER_AGENT = "audiobind/0.1 (+https://github.com/stinger303/audiobind)"
#: the US store's catalogue; every other store is AUDIBLE_STORES[region] (``audible_base``)
AUDIBLE = "https://api.audible.com/1.0/catalog/products"
#: one catalogue per Audible store, keyed like the ``region`` setting (and Audnex's ``?region=``).
#: us/uk/ca/au/de answered a live title search on 2026-12-24, each with its own store's results
AUDIBLE_STORES = {
    region: f"https://api.audible.{tld}/1.0/catalog/products"
    for region, tld in (("us", "com"), ("uk", "co.uk"), ("ca", "ca"), ("au", "com.au"), ("de", "de"),
                        ("fr", "fr"), ("it", "it"), ("es", "es"), ("in", "in"), ("jp", "co.jp"))
}
AUDNEX = "https://api.audnex.us"
log = logging.getLogger("audiobind")
ASIN_SHAPE = re.compile(r"[A-Z0-9]{10}", re.ASCII | re.IGNORECASE)

_lock = threading.Lock()
_last_call = 0.0
_json_opener = urllib.request.build_opener(SameOriginRedirects)

#: Successful responses are memoised by URL so a prefetched lookup is free when the main loop
#: asks for it a moment later. Failures are never cached - they must be retried.
_cache: dict[str, tuple[float, dict]] = {}
_cache_lock = threading.Lock()
CACHE_TTL_SECONDS = 900
CACHE_MAX_ENTRIES = 256


class CatalogUnavailable(RuntimeError):
    """The catalogue could not be reached or gave no usable answer (transport failure, 5xx, a body that is
    not a JSON object). Distinct from a well-formed "no such ASIN", which is an empty answer."""


class InvalidProduct(RuntimeError):
    """A catalogue response contains malformed product data."""

    def __init__(self, message: str, field: str = "") -> None:
        super().__init__(message)
        self.field = field


def _require(condition: bool, field: str) -> None:
    if not condition:
        raise InvalidProduct(f"Invalid catalogue product field: {field}", field)


def _valid_asin(value) -> bool:
    return isinstance(value, str) and ASIN_SHAPE.fullmatch(value) is not None


def _strings(obj: dict, fields: tuple[str, ...]) -> None:
    for key in fields:
        value = obj.get(key)
        _require(value is None or isinstance(value, str), key)


def _objects(value, field: str, text_key: str) -> None:
    if value is not None:
        _require(isinstance(value, list), field)
        for item in value:
            _require(isinstance(item, dict) and isinstance(item.get(text_key), str), field)


def _validate_product(product, runtime_key: str) -> None:
    _require(isinstance(product, dict), "product")
    _require(_valid_asin(product.get("asin")), "asin")
    title = product.get("title")
    _require(isinstance(title, str) and bool(title.strip()), "title")
    runtime = product.get(runtime_key)
    # A product with no runtime is a usable candidate (the duration is simply unknown); only a value
    # that is present and unusable - text, nan, infinite or negative - poisons the response.
    if runtime is not None and runtime != "":
        try:
            minutes = float(runtime)
        except (TypeError, ValueError, OverflowError):
            minutes = math.nan
        _require(math.isfinite(minutes) and minutes > 0, runtime_key)
    _strings(product, ("subtitle", "language", "release_date", "releaseDate", "publisher_name",
                       "publisherName", "merchandising_summary", "description", "image"))
    for key in ("authors", "narrators", "genres"):
        _objects(product.get(key), key, "name")
    _objects(product.get("series"), "series", "title")
    for entry in product.get("series") or []:
        _require(entry.get("asin") is None or _valid_asin(entry["asin"]), "series.asin")
    for key in ("seriesPrimary", "seriesSecondary"):
        entry = product.get(key)
        if entry is not None:
            _require(isinstance(entry, dict), key)
            _strings(entry, ("name",))
    _validate_images(product)


def _validate_images(product: dict) -> None:
    images = product.get("product_images")
    _require(images is None or (
        isinstance(images, dict) and all(isinstance(value, str) for value in images.values())
    ), "product_images")


#: (asin, field) pairs already logged as dropped: every query of one book may return the same bad
#: product, and it is reported once. Bounded; cleared with the response cache
_dropped: set[tuple[str, str]] = set()
#: its own lock: cache_get validates while it holds _cache_lock
_dropped_lock = threading.Lock()


def _log_dropped(asin, field: str) -> None:
    key = (repr(asin), field)
    with _dropped_lock:
        if key in _dropped:
            return
        if len(_dropped) >= CACHE_MAX_ENTRIES:
            _dropped.clear()
        _dropped.add(key)
    log.warning("Dropped catalogue product %r: invalid field %s", asin, field)


def audible_base() -> str:
    """The catalogue of the effective region's store - the same store Audnex is asked about.
    A region with no known store (an env value outside AUDIBLE_STORES) keeps the US catalogue."""
    region = str(effective_val("region") or "").strip().lower()
    return AUDIBLE_STORES.get(region, AUDIBLE)


def _audible_store(url: str) -> str | None:
    """The catalogue base *url* belongs to, or None when it is not an Audible catalogue URL."""
    base = url.split("?", 1)[0]
    for store in AUDIBLE_STORES.values():
        if base == store or base.startswith(store + "/"):
            return store
    return None


def _validate_payload(url: str, payload: dict) -> None:
    store = _audible_store(url)
    if "products" in payload or (store is not None and url.split("?", 1)[0] == store):
        products = payload.get("products")
        _require(isinstance(products, list), "products")
        # MATCH-HOLES: one product the catalogue got wrong is dropped, never the whole search - the
        # other candidates are still scored. Dropped before caching; logged once (_log_dropped)
        kept = []
        for product in products:
            try:
                _validate_product(product, "runtime_length_min")
            except InvalidProduct as exc:
                asin = product.get("asin") if isinstance(product, dict) else None
                _log_dropped(asin, exc.field or str(exc))
                continue
            kept.append(product)
        if len(kept) != len(products):
            payload["products"] = kept
    book_prefix = f"{AUDNEX}/books/"
    if url.startswith(book_prefix):
        asin = urllib.parse.unquote(url[len(book_prefix):].split("?", 1)[0])
        if "/" not in asin:
            _validate_product(payload, "runtimeLengthMin")
            _require(payload["asin"].upper() == asin.upper(), "asin does not match the requested book")
    if "product" in payload and store is not None and url.startswith(store + "/"):
        product = payload["product"]
        _require(isinstance(product, dict), "product")
        _validate_images(product)


def cache_clear() -> None:
    with _cache_lock:
        _cache.clear()
    with _dropped_lock:
        _dropped.clear()


def cache_get(url: str):
    with _cache_lock:
        entry = _cache.get(url)
        if entry is None:
            return None
        stored_at, payload = entry
        if time.time() - stored_at > CACHE_TTL_SECONDS:
            _cache.pop(url, None)
            return None
        try:
            _validate_payload(url, payload)
        except InvalidProduct as exc:
            _cache.pop(url, None)
            log.warning("Dropped cached catalogue response: %s", exc)
            raise
        return payload


def cache_put(url: str, payload: dict) -> None:
    try:
        _validate_payload(url, payload)
    except InvalidProduct as exc:
        log.warning("Dropped catalogue response: %s", exc)
        raise
    with _cache_lock:
        if len(_cache) >= CACHE_MAX_ENTRIES:
            oldest = sorted(_cache.items(), key=lambda item: item[1][0])[: len(_cache) // 4 or 1]
            for key, _value in oldest:
                _cache.pop(key, None)
        _cache[url] = (time.time(), payload)


def upcoming_release(value: object) -> date | None:
    """Only a full calendar date after today counts as unreleased."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return None
    try:
        release = date.fromisoformat(value)
    except ValueError:
        return None
    return release if value > date.today().isoformat() else None


@dataclass
class Product:
    asin: str = ""
    title: str = ""
    subtitle: str = ""
    authors: list[str] = field(default_factory=list)
    narrators: list[str] = field(default_factory=list)
    series: str = ""
    sequence: str = ""
    #: every series name the catalogue lists for the product, in the order given (``series`` is the
    #: first of them). That order is not stable between requests, so a series check reads all of them
    series_names: list[str] = field(default_factory=list)
    hours: float = 0.0
    language: str = ""
    year: str = ""
    publisher: str = ""
    summary: str = ""
    #: catalog cover art, kept with the match so the UI never has to search again
    image: str = ""
    #: AB-EDITION-GUARD: Audible's own edition label ("unabridged", "abridged", ...), as given; "" when
    #: the answer carries none. A plain str so asdict and the stored detail stay JSON-safe. Labels lie
    #: (the complete World War Z is labelled abridged), so nothing ranks or rejects on it alone
    format_type: str = ""
    #: the catalogue's own genre names ("Science Fiction", "Space Opera", ...): names only, deduped, in
    #: the order given. Read from a ``genres`` list and from the ``category_ladders`` the search returns
    genres: list[str] = field(default_factory=list)
    release_date: str = ""

    @staticmethod
    def from_audible(raw: dict) -> Product:
        series = raw.get("series") or []
        summary = re_strip(raw.get("merchandising_summary") or "")
        return Product(
            asin=raw.get("asin", ""),
            title=raw.get("title", ""),
            subtitle=raw.get("subtitle") or "",
            authors=[a.get("name", "") for a in (raw.get("authors") or []) if a.get("name")],
            narrators=[n.get("name", "") for n in (raw.get("narrators") or []) if n.get("name")],
            series=series[0].get("title", "") if series else "",
            sequence=str(series[0].get("sequence", "") or "") if series else "",
            series_names=[s.get("title", "") for s in series if isinstance(s, dict) and s.get("title")],
            hours=round(float(raw.get("runtime_length_min") or 0) / 60, 2),
            language=raw.get("language", ""),
            year=(raw.get("release_date") or "")[:4],
            release_date=str(raw.get("release_date") or ""),
            publisher=raw.get("publisher_name", ""),
            summary=summary,
            image=product_image(raw),
            format_type=str(raw.get("format_type") or ""),
            genres=genre_names(raw),
        )


def genre_names(raw: dict) -> list[str]:
    """The genre names a catalogue product carries, deduped (case-insensitively) in the order given.

    Audnex-style records give ``genres: [{"name": ...}]``; the Audible search gives no ``genres`` but,
    when ``category_ladders`` is requested, ``[{"ladder": [{"name": ...}, ...]}, ...]`` (root to leaf).
    Both are read; anything malformed is skipped - never an exception, at worst an empty list."""
    entries: list = []
    genres = raw.get("genres") if isinstance(raw, dict) else None
    if isinstance(genres, list):
        entries.extend(genres)
    ladders = raw.get("category_ladders") if isinstance(raw, dict) else None
    for ladder in ladders if isinstance(ladders, list) else []:
        steps = ladder.get("ladder") if isinstance(ladder, dict) else None
        if isinstance(steps, list):
            entries.extend(steps)
    names: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str):
            continue
        name = " ".join(name.split())
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            names.append(name)
    return names


def product_image(raw: dict) -> str:
    """The best product_images URL an Audible search returned (we ask for 500 and 1000)."""
    images = raw.get("product_images") or {}
    for size in ("1000", "500"):
        url = images.get(str(size))
        if url:
            return str(url)
    for value in images.values():  # whatever size the API did send
        if value:
            return str(value)
    return ""


def re_strip(html: str) -> str:
    import re

    return re.sub(r"<[^>]+>", " ", html or "").strip()


#: the most bytes any catalog or image response may carry (same ceiling as the tracker client);
#: a bigger answer is a failure, never read into memory
MAX_BODY = 8 * 1024 * 1024


def _content_length(response) -> int | None:
    """The response's declared Content-Length, or None when it has none (chunked) or it is junk."""
    headers = getattr(response, "headers", None)
    value = headers.get("Content-Length") if headers is not None else None
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _get_json(url: str, tries: int = 3, timeout: int = 25, strict: bool = False) -> dict | None:
    """GET with a global ~0.6 s politeness gap and exponential backoff.

    A successful response is memoised, so a prefetched lookup costs the main loop nothing.
    Only a JSON object counts as an answer: a list, string or ``null`` body is a failed lookup
    (None, not cached, not retried), so no caller ever calls ``.get`` on something else.

    ``strict``: a failure that is not the catalogue saying "no such thing" (anything but a 400/404)
    raises CatalogUnavailable instead of returning None, so a caller can tell an outage from an absence.
    """
    global _last_call
    cached = cache_get(url)
    if cached is not None:
        return cached
    for attempt in range(tries):
        with _lock:
            wait = 0.6 - (time.time() - _last_call)
            if wait > 0:
                time.sleep(wait)
            _last_call = time.time()
        try:
            request = urllib.request.Request(
                url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
            )
            with _json_opener.open(request, timeout=timeout) as response:
                raw = response.read(MAX_BODY + 1)
                expected = _content_length(response)
            if len(raw) > MAX_BODY:
                if strict:
                    raise CatalogUnavailable("catalogue answer too large")
                return None  # oversized: refuse, do not retry
            if expected is not None and len(raw) < expected:
                # a bounded read() returns short instead of raising when a Content-Length body
                # is cut off; a prefix that happens to parse must not be cached as the answer
                raise http.client.IncompleteRead(raw, expected - len(raw))
            payload = json.loads(raw.decode("utf-8", "replace"))
            if not isinstance(payload, dict):
                if strict:
                    raise CatalogUnavailable("catalogue answer is not a JSON object")
                return None  # well-formed but not an object: a failed lookup, do not retry
            cache_put(url, payload)
            return payload
        except CrossOriginRedirect as exc:
            exc.close()
            if strict:
                raise CatalogUnavailable("catalogue redirected off its own host") from exc
            return None
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 404):
                return None
            if attempt < tries - 1:  # no backoff after the last try: nothing follows it
                time.sleep(1.2 * (attempt + 1))
        # IncompleteRead (a chunked body cut off mid-read) is an HTTPException, not an OSError
        except (urllib.error.URLError, TimeoutError, ValueError, OSError, http.client.IncompleteRead):
            if attempt < tries - 1:
                time.sleep(1.2 * (attempt + 1))
    if strict:
        raise CatalogUnavailable("catalogue could not be reached")
    return None


def search(
    title: str | None = None, author: str | None = None, limit: int = 10, keywords: str | None = None
) -> list[Product]:
    """The matcher's catalog search; a failure is an empty list. ``keywords`` is the catalog's
    loose free-text filter (the matcher's last resort when every strict ``title=`` query is empty)."""
    params = {
        "num_results": limit,
        "products_sort_by": "Relevance",
        "response_groups": "product_desc,media,series,contributors,product_extended_attrs",
        "image_sizes": "500,1000",
    }
    if title:
        params["title"] = title
    if author:
        params["author"] = author
    if keywords:
        params["keywords"] = keywords
    try:
        data = _get_json(audible_base() + "?" + urllib.parse.urlencode(params)) or {}
    except InvalidProduct as exc:  # a malformed response is no candidates, never a failed match
        log.warning("Dropped catalogue search response: %s", exc)
        return []
    return [Product.from_audible(p) for p in (data.get("products") or [])]


#: the most results one discovery query asks for (the catalog's page size caps it at 50 anyway)
QUERY_MAX_RESULTS = 50


def query(
    title: str = "",
    author: str = "",
    narrator: str = "",
    keywords: str = "",
    limit: int = 20,
) -> list[Product] | None:
    """One catalog search for the Discover pages; None when the request failed.

    Unlike ``search`` (which the matcher uses and which folds a failure into an empty list),
    a page needs to tell "nothing found" from "the catalog could not be reached". Goes
    through ``_get_json``, so the politeness gap, the backoff and the URL memo all apply.
    """
    page = query_page(title=title, author=author, narrator=narrator, keywords=keywords, limit=limit)
    return None if page is None else page[0]


def query_page(
    title: str = "",
    author: str = "",
    narrator: str = "",
    keywords: str = "",
    limit: int = 20,
    page: int = 0,
    sort: str = "Relevance",
) -> tuple[list[Product], int] | None:
    """One page of a Discover catalog search: (products, the catalog's total_results), None when the
    request failed. ``page`` is 0-indexed (measured 2026-12-28: page=0 is the first rows) and is sent
    only above 0, so page 0 asks exactly what ``query`` always asked; ``sort`` is the catalog's
    ``products_sort_by`` ("ReleaseDate" lists oldest first). No search terms: ([], 0), no request."""
    params: dict = {
        "num_results": max(1, min(int(limit), QUERY_MAX_RESULTS)),
        "products_sort_by": str(sort or "Relevance"),
        # category_ladders is where the catalogue keeps genres (it sends no ``genres`` key at all)
        "response_groups": "product_desc,media,series,contributors,product_attrs,product_extended_attrs,"
                           "category_ladders",
        "image_sizes": "500,1000",
    }
    for name, value in (("title", title), ("author", author), ("narrator", narrator), ("keywords", keywords)):
        if str(value or "").strip():
            params[name] = str(value).strip()
    if len(params) == 4:  # nothing to search for
        return [], 0
    if int(page) > 0:
        params["page"] = int(page)
    try:
        data = _get_json(audible_base() + "?" + urllib.parse.urlencode(params))
    except InvalidProduct:
        return None
    if not isinstance(data, dict):
        return None
    try:
        total = max(0, int(data.get("total_results") or 0))
    except (TypeError, ValueError):
        total = 0
    return [Product.from_audible(p) for p in (data.get("products") or []) if isinstance(p, dict)], total


#: the catalog's largest page; a series listing walks at most SERIES_MAX_PAGES of them
SERIES_PAGE_SIZE = 50
SERIES_MAX_PAGES = 4


def series_products(keywords: str, author: str = "", page: int = 0) -> list[dict] | None:
    """One page of raw catalog products for a series keyword search.

    The raw dicts are returned (not Products) because the series shelf needs every entry of
    each product's ``series`` array - series ASIN and sequence - not just the first one.
    Goes through ``_get_json``, so the politeness gap and the URL memo apply. None means the
    request failed (as opposed to an empty page).
    """
    params = {
        "keywords": keywords,
        "num_results": SERIES_PAGE_SIZE,
        "page": int(page),
        "products_sort_by": "Relevance",
        "response_groups": "product_desc,media,series,contributors,product_attrs,product_extended_attrs",
        "image_sizes": "500,1000",
    }
    if author:
        params["author"] = author
    try:
        data = _get_json(audible_base() + "?" + urllib.parse.urlencode(params))
    except InvalidProduct:
        return None
    if not isinstance(data, dict):
        return None
    return [p for p in (data.get("products") or []) if isinstance(p, dict)]


def _q(value: str) -> str:
    """One URL path segment or query value: '/', '?', '#' and '..' can't escape it."""
    return urllib.parse.quote(str(value or ""), safe="")


def _book_url(asin: str) -> str:
    return f"{AUDNEX}/books/{_q(asin)}?region={_q(effective_val('region'))}"


def book(asin: str) -> dict:
    return _get_json(_book_url(asin)) or {}


def book_strict(asin: str) -> dict:
    """``book`` for a caller that must not mistake an outage for a delisting: {} only when the catalogue
    answered "no such ASIN" (404/400 or an empty record); CatalogUnavailable when it could not answer."""
    return _get_json(_book_url(asin), strict=True) or {}


def cached_book(asin: str) -> dict | None:
    """The Audnex record ``book`` already fetched for this ASIN, or None: never a request."""
    try:
        return cache_get(_book_url(asin)) if asin else None
    except InvalidProduct:
        return None


def chapters(asin: str) -> list[dict]:
    eff_region = effective_val("region")
    data = _get_json(f"{AUDNEX}/books/{_q(asin)}/chapters?region={_q(eff_region)}") or {}
    return data.get("chapters") or []


def chapter_ms(chapter: dict) -> int:
    """Audnex returns camelCase (lengthMs); older payloads used length_ms."""
    return chapter.get("lengthMs") or chapter.get("length_ms") or 0


#: cover art only ever comes from Amazon's / Audible's image hosts, over https
IMAGE_HOST_SUFFIXES = ("media-amazon.com", "images-amazon.com", "ssl-images-amazon.com", "audible.com")


def allowed_image_url(url: str) -> bool:
    """https on an Amazon/Audible host - never file://, ftp:// or an arbitrary host."""
    try:
        parts = urllib.parse.urlsplit(str(url or "").strip())
    except ValueError:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme != "https" or not host:
        return False
    return any(host == s or host.endswith("." + s) for s in IMAGE_HOST_SUFFIXES)


class _AllowlistRedirects(SameOriginRedirects):
    """A redirect must land on an allowed image URL too."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed_image_url(newurl):
            raise urllib.error.HTTPError(newurl, code, "redirect to a disallowed host", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_image_opener = urllib.request.build_opener(_AllowlistRedirects)


def download(url: str, destination: str) -> bool:
    if not url or not allowed_image_url(url):
        return False
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with _image_opener.open(request, timeout=30) as response:
            data = response.read(MAX_BODY + 1)
        if len(data) < 2000 or len(data) > MAX_BODY:
            return False
        with open(destination, "wb") as handle:
            handle.write(data)
        return True
    # IncompleteRead (a chunked body cut off mid-read) is an HTTPException, not an OSError:
    # an optional cover must never fail the conversion that asked for it
    except (urllib.error.URLError, OSError, TimeoutError, http.client.IncompleteRead):
        return False


def product_images(asin: str) -> dict:
    """The Audible catalog's image URLs for one ASIN, memoised like every other lookup.

    The ASIN-derived Amazon URL pattern only resolves for some ASINs - for the rest it
    returns a 43-byte 1x1 tracking image with HTTP 200, which is not a cover. Asking the
    catalog for ``product_images`` is the reliable source, and ``_get_json``'s memoisation
    makes the repeat lookups free.
    """
    try:
        data = _get_json(f"{audible_base()}/{_q(asin)}?response_groups=media&image_sizes=500,1000") or {}
    except InvalidProduct:
        return {}
    product = data.get("product") or {}
    return product.get("product_images") or {}


def cover_url(product: dict, asin: str) -> str:
    """Prefer the Audnex image, fall back to the Audible product image."""
    if product.get("image"):
        return product["image"]
    images = product.get("product_images") or {}
    for size in ("1000", "500"):
        if images.get(size):
            return images[size]
    return f"https://m.media-amazon.com/images/P/{_q(asin)}.01._SCLZZZZZZZ_.jpg"

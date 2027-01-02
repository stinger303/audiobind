"""Cover art for the status page: fetch once, then serve from disk forever.

The page must render with the network unplugged, so nothing here is allowed to block a request
for long or to raise: every failure is a 404 and the page falls back to a neutral placeholder.

Two sources, in order:

* the published ``cover.jpg`` that the converter already wrote next to a finished m4b;
* the catalog image URL stored with the unit's match data (or, for rows matched before 0.10.0,
  the deterministic Amazon URL derived from the ASIN).

A fetch that fails leaves a ``.miss`` marker so a broken cover is not re-requested on every
two-second poll; the marker expires after six hours.

A page request never waits on the network for a cover (``resolve``): a cover that is not on disk is a
404 - the page's placeholder shows - and the download is queued once on the series worker, so the next
page load finds it (``request_warm``).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from . import catalog, series
from .config import CONFIG, effective_val
from .state import State

CACHE_DIR_NAME = "cover-cache"
#: how long a failed fetch is remembered before it is tried again
MISS_TTL_SECONDS = 6 * 3600
#: most cached covers kept; past this the oldest unprotected ones go (library covers never do)
MAX_CACHED_COVERS = 2000
ASIN_RE = re.compile(r"^[A-Z0-9]{8,14}$")
#: ASIN -> when a background download of its cover was last queued. An ASIN is queued once per process, and
#: asked for again only after MISS_TTL_SECONDS (the same time a failed fetch is remembered for)
WARMED: dict[str, float] = {}
WARMED_MAX = 5000
_WARM_LOCK = threading.Lock()


def cache_dir() -> Path:
    return Path(CONFIG.state_dir) / CACHE_DIR_NAME


def valid_asin(asin: str) -> bool:
    """Guard the cache filename: only a real ASIN shape ever reaches the filesystem."""
    return bool(ASIN_RE.match((asin or "").strip().upper()))


def cached_path(asin: str) -> Path:
    return cache_dir() / f"{asin.strip().upper()}.jpg"


def _miss_path(asin: str) -> Path:
    return cache_dir() / f"{asin.strip().upper()}.miss"


def _miss_is_fresh(asin: str) -> bool:
    marker = _miss_path(asin)
    try:
        return (time.time() - marker.stat().st_mtime) < MISS_TTL_SECONDS
    except OSError:
        return False


def _record_miss(asin: str) -> None:
    try:
        cache_dir().mkdir(parents=True, exist_ok=True)
        _miss_path(asin).write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        pass


#: a download prunes the cache only after this many new covers ...
PRUNE_EVERY_WRITES = 25
#: ... or once this long has passed since the last prune
PRUNE_EVERY_SECONDS = 600.0

_prune_lock = threading.Lock()
_writes_since_prune = 0
_last_prune = 0.0


def maybe_prune(state: State) -> bool:
    """Count one new cover and prune when PRUNE_EVERY_WRITES or PRUNE_EVERY_SECONDS is reached.

    A prune lists the cache and reads every kept ASIN; doing that on every download made a
    Discover page of fresh covers O(covers x books) under the State lock.
    """
    global _writes_since_prune, _last_prune
    with _prune_lock:
        _writes_since_prune += 1
        now = time.monotonic()
        due = _writes_since_prune >= PRUNE_EVERY_WRITES or not _last_prune or now - _last_prune >= PRUNE_EVERY_SECONDS
        if not due:
            return False
        _writes_since_prune = 0
        _last_prune = now
    prune(state)
    return True


def prune(state: State) -> int:
    """Shrink the cover cache; returns how many files were removed.

    Evicts a cover (and its .miss marker) whose ASIN is no longer in the library, a catalog-seen
    result, a series listing or the wishlist, then enforces MAX_CACHED_COVERS by dropping the
    oldest unprotected covers. A library book's cover is never removed.
    """
    try:
        files = [f for f in cache_dir().iterdir() if f.suffix in (".jpg", ".miss")]
    except OSError:
        return 0
    keep = state.cover_keep_asins()
    # built once: asking has_asin() per kept ASIN held the State lock once per cover
    library = state.library_asins()
    removed = 0

    def drop(f: Path) -> None:
        nonlocal removed
        try:
            f.unlink()
            removed += 1
        except OSError:
            pass

    survivors = []
    for f in files:
        if f.stem.upper() in keep:
            if f.suffix == ".jpg":
                survivors.append(f)
        else:
            drop(f)
    excess = len(survivors) - MAX_CACHED_COVERS
    if excess > 0:
        def age(f: Path) -> float:
            try:
                return f.stat().st_mtime
            except OSError:
                return 0.0

        for f in sorted((f for f in survivors if f.stem.upper() not in library), key=age)[:excess]:
            drop(f)
    return removed


def stored_image_url(state: State, asin: str) -> str:
    """The best known image URL for an ASIN.

    Order: the URL stored with the unit's match data, then the Audible catalog's
    ``product_images`` for the ASIN (the ASIN-derived Amazon URL pattern only resolves
    for some ASINs - the rest return a 43-byte tracking pixel that is not a cover).
    """
    asin = asin.strip().upper()
    try:
        data = json.loads(state.detail_for_asin(asin) or "{}")
        url = ((data.get("match") or {}).get("image") or "").strip()
    except (ValueError, AttributeError):
        url = ""
    if url:
        return url
    # a book from a fetched series listing (not in the library) carries its catalog image
    listed = (state.series_image(asin) or "").strip()
    if listed:
        return listed
    # ... and so does a search result or recommendation a Discover page showed
    shown = (state.catalog_seen_image(asin) or "").strip()
    if shown:
        return shown
    images = catalog.product_images(asin)
    for size in ("500", "1000"):
        if images.get(size):
            return images[size]
    return catalog.cover_url({}, asin)


def published_cover(state: State, rel_path: str) -> Path | None:
    """``cover.jpg`` beside a converted book, resolved through the DB - never from user input."""
    unit = state.get(rel_path)
    if unit is None or not unit.output:
        return None
    candidate = Path(unit.output).parent / "cover.jpg"
    try:
        output_root = Path(CONFIG.output_root).resolve()
        resolved = candidate.resolve()
    except OSError:
        return None
    if output_root not in resolved.parents:  # stay inside the output tree
        return None
    return resolved if resolved.is_file() else None


def may_fetch(state: State, asin: str) -> bool:
    """Only books in the library, in a series listing the shelf fetched, or in catalog results a Discover
    page showed get covers fetched: /cover?asin=<anything> must not trigger outbound requests or leave a
    .miss file per made-up value."""
    return (
        state.has_asin(asin)
        or state.series_image(asin) is not None
        or state.catalog_seen_image(asin) is not None
    )


def fetch_by_asin(state: State, asin: str, *, retry: bool = False) -> Path | None:
    """Return a cached cover for this ASIN, downloading it once if we have never tried."""
    if not valid_asin(asin):
        return None
    asin = asin.strip().upper()
    path = cached_path(asin)
    if path.is_file():
        return path  # served from disk forever after
    if not may_fetch(state, asin):
        return None
    if not retry and _miss_is_fresh(asin):
        return None
    try:
        cache_dir().mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    temp = path.with_suffix(".part")
    if catalog.download(stored_image_url(state, asin), str(temp)):
        try:
            temp.replace(path)
            if retry:
                _miss_path(asin).unlink(missing_ok=True)
            maybe_prune(state)
            return path
        except OSError:
            pass
    try:
        temp.unlink()
    except OSError:
        pass
    _record_miss(asin)
    return None


def retry_cover(state: State, asin: str) -> tuple[Path | None, str]:
    """Share the normal serial download queue, bypassing only this book's negative cache."""
    if not isinstance(asin, str) or not valid_asin(asin) or not state.has_asin(asin.strip().upper()):
        return None, "Unknown ASIN. Check the edition in Match."
    done = threading.Event()
    result = None

    def refresh():
        nonlocal result
        try:
            result = fetch_by_asin(state, asin, retry=True)
        finally:
            done.set()

    series.REFRESHER.warm(refresh)
    if not done.wait(45):
        return None, "The cover is still queued. Check again in a minute."
    if result is None:
        return None, "Could not fetch this cover. Check the edition in Match or try again later."
    return result, ""


def request_warm(state: State, asin: str) -> bool:
    """Ask the background worker to download this ASIN's cover; True when a download was queued now.

    Never blocks and never touches the network itself. Refused (False) for a made-up or unknown ASIN, one
    already queued, and one whose last failed fetch is still remembered."""
    if not valid_asin(asin):
        return False
    asin = asin.strip().upper()
    if cached_path(asin).is_file() or _miss_is_fresh(asin) or not may_fetch(state, asin):
        return False
    now = time.time()
    with _WARM_LOCK:
        asked = WARMED.get(asin)
        if asked is not None and now - asked < MISS_TTL_SECONDS:
            return False
        if len(WARMED) >= WARMED_MAX:
            WARMED.clear()
        WARMED[asin] = now
    series.REFRESHER.warm(lambda: fetch_by_asin(state, asin))
    return True


def on_disk(state: State, asin: str) -> Path | None:
    """The cached cover for an ASIN if it is already on disk; otherwise ask for it in the background and
    answer None - the caller shows its placeholder."""
    if not valid_asin(asin):
        return None
    path = cached_path(asin)
    if path.is_file():
        return path
    request_warm(state, asin)
    return None


def resolve(state: State, asin: str = "", rel_path: str = "") -> Path | None:
    """What /cover should send, or None for 'no cover - show the placeholder'. Disk only: nothing here
    waits on the network (a missing cover is queued by ``request_warm`` and serves on the next load)."""
    if rel_path:
        local = published_cover(state, rel_path)
        if local is not None:
            return local
        unit = state.get(rel_path)
        if unit is not None and unit.asin:
            return on_disk(state, unit.asin)
        return None
    return on_disk(state, asin)


# AB-COVER-THUMBS: a /cover URL may carry w=<pixels>; the page's 30-190 px tiles then get a downscaled
# JPEG instead of the full ~500 KB artwork. The width is a whitelist and the original is the fallback.

#: the only widths a thumbnail is made for; any other w= value serves the original file
THUMB_WIDTHS = (96, 192, 400)
#: most thumbnails kept on disk; past this the oldest (by mtime) go
MAX_THUMBS = 4000
#: how long a failed downscale is remembered before it is tried again
THUMB_TTL_SECONDS = 3600
THUMB_DIR_NAME = "cover-thumbs"
#: audiobind-F13: most ffmpeg downscales running at once; a request past it is sent the original
THUMB_SCALE_SLOTS = 2
_SCALE_SLOTS = threading.BoundedSemaphore(THUMB_SCALE_SLOTS)
#: audiobind-F13: the cache folder is listed for pruning once per this many new thumbnails, not each one
THUMB_PRUNE_EVERY = 100
_THUMBS_SINCE_PRUNE = THUMB_PRUNE_EVERY  # so the first thumbnail after a start trims an over-full folder


class ThumbBusy(Exception):
    """Every scaling slot is taken: send the original now, but let the browser ask for the thumbnail again."""
#: bounded failure memo: thumb key -> monotonic time it may be tried again
_THUMB_FAILED: dict[str, float] = {}
_THUMB_FAILED_MAX = 5000
_THUMB_LOCK = threading.Lock()


def parse_width(value) -> int | None:
    """``96``, ``192`` or ``400`` (int or digits-only str) -> that width; anything else -> None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        width = value
    elif isinstance(value, str) and value.isascii() and value.isdigit():
        width = int(value)
    else:
        return None
    return width if width in THUMB_WIDTHS else None


def thumb_dir() -> Path:
    return Path(CONFIG.state_dir) / THUMB_DIR_NAME


def thumb_path(source: Path, width: int) -> Path:
    """Where the ``width`` thumbnail of ``source`` lives. The name changes whenever the source is replaced
    (path, mtime or size), so a reconverted cover gets a new file and a new ETag. Raises OSError."""
    st = source.stat()
    key = hashlib.sha256(f"{source.resolve()}|{st.st_mtime_ns}|{st.st_size}|{width}".encode(
        "utf-8", "surrogateescape")).hexdigest()
    return thumb_dir() / f"{key[:24]}-{width}.jpg"


def _scale(src: Path, dst: Path, width: int) -> bool:
    """Downscale one picture to a ``width`` px wide JPEG with ffmpeg; True when ``dst`` holds it."""
    try:
        niceness = int(effective_val("nice"))
    except (TypeError, ValueError):
        niceness = 0
    prefix = ["nice", "-n", str(niceness)] if niceness else []  # the same CPU priority a conversion runs at
    cmd = prefix + ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vf", f"scale={width}:-2:flags=lanczos",
           "-frames:v", "1", "-q:v", "4", "-f", "mjpeg", str(dst)]
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=20)
        return done.returncode == 0 and dst.stat().st_size > 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _failed_recently(key: str) -> bool:
    with _THUMB_LOCK:
        until = _THUMB_FAILED.get(key)
        if until is None:
            return False
        if time.monotonic() < until:
            return True
        _THUMB_FAILED.pop(key, None)
        return False


def _remember_failure(key: str) -> None:
    with _THUMB_LOCK:
        if len(_THUMB_FAILED) >= _THUMB_FAILED_MAX:
            _THUMB_FAILED.clear()
        _THUMB_FAILED[key] = time.monotonic() + THUMB_TTL_SECONDS


def thumb_for(source: Path, width: int) -> Path | None:
    """The ``width`` thumbnail of ``source``, made once on first request; None means 'send the original'.

    Synchronous (the server is threaded). Written to a temp file and renamed, so a reader never sees a
    half-written picture; two requests racing for the same key both scale and the last rename wins. A
    failure is remembered for THUMB_TTL_SECONDS so a bad picture is not re-run on every page load.

    At most THUMB_SCALE_SLOTS downscales run at once (audiobind-F13); a request that finds them all taken
    does not wait and raises ThumbBusy, so the caller sends the original without letting it be cached."""
    width = parse_width(width)
    if width is None:
        return None
    try:
        dst = thumb_path(source, width)
    except OSError:
        return None
    if dst.is_file():
        return dst
    key = dst.name
    if _failed_recently(key):
        return None
    if not _SCALE_SLOTS.acquire(blocking=False):
        raise ThumbBusy(key)
    temp = dst.with_name(f"{dst.name}.{os.getpid()}.{threading.get_ident()}.part")
    ok = False
    try:
        thumb_dir().mkdir(parents=True, exist_ok=True)
        if _scale(source, temp, width):
            os.replace(temp, dst)
            ok = True
    except OSError:
        ok = False
    finally:
        _SCALE_SLOTS.release()
    if not ok:
        try:
            temp.unlink()
        except OSError:
            pass
        _remember_failure(key)
        return None
    if _prune_due():
        _prune_thumbs()
    return dst


def _prune_due() -> bool:
    """True once per THUMB_PRUNE_EVERY new thumbnails (and for the first after a start)."""
    global _THUMBS_SINCE_PRUNE
    with _THUMB_LOCK:
        _THUMBS_SINCE_PRUNE += 1
        if _THUMBS_SINCE_PRUNE < THUMB_PRUNE_EVERY:
            return False
        _THUMBS_SINCE_PRUNE = 0
        return True


def _prune_thumbs() -> None:
    """Past MAX_THUMBS thumbnails, drop the oldest by mtime down to about 90 % of it. Never raises."""
    try:
        files = [f for f in thumb_dir().iterdir() if f.suffix == ".jpg"]
        if len(files) <= MAX_THUMBS:
            return

        def age(f: Path) -> float:
            try:
                return f.stat().st_mtime
            except OSError:
                return 0.0

        keep = MAX_THUMBS - MAX_THUMBS // 10  # ~90 %, and never below the whole limit for a tiny one
        for f in sorted(files, key=age)[: len(files) - keep]:
            try:
                f.unlink()
            except OSError:
                pass
    except Exception:  # noqa: BLE001 - housekeeping must never fail a cover request
        pass

"""Phase 3: the wishlist watcher - wanted books from a private tracker, through qBittorrent, into ingest.

Off unless the tracker settings are complete (TRACKER_URL, TRACKER_SEARCH_PATH,
TRACKER_SEARCH_BODY, TRACKER_DOWNLOAD_PATH, TRACKER_COOKIE_NAME, TRACKER_SESSION): otherwise no thread starts and
nothing touches the network.

One cycle, every WATCH_INTERVAL_MIN (or on "Run a cycle now"):

1. Wishlist rows already in the library are marked ``in_library`` (no network).
2. Unless WATCH_MAX_INCOMPLETE (0 = off) torrents in the qBittorrent category are still
   downloading - then the cycle holds: nothing is searched or added, one line is logged. Steps 1
   and the ``downloaded`` flip never wait for it.
   Up to WATCH_MAX_PER_CYCLE ``wanted`` rows - never-checked first, oldest added first, then
   the least recently checked - are each searched on the tracker (tracker.TrackerClient: one request at a
   time, >= 3 s apart, backoff on any failure).
3. No result good enough (tracker.select_candidate): the row stays ``wanted`` with a "not found
   on the tracker (checked <date>)" note and is searched again in a later cycle; after MISS_LIMIT
   misses in a row it becomes ``not_found`` until you press Retry. Nothing is ever forced.
   The one exception to "nothing to download" is an *adopted* match: when the only good match is a
   torrent this account already snatched (select_candidate(adopt_snatched=True)), nothing is added.
   Its .torrent is read for the info hash and the download client is asked about it: complete ->
   ``downloaded``, below DONE_PROGRESS -> ``downloading``. Unknown to the client (WATCHER-RE-SNATCH):
   the book in the library -> ``in_library``, nothing added; otherwise it is downloaded again down
   step 4's ordinary path - a past snatch is never a reason to refuse.
4. A match: the freeleech decision (tracker.freeleech_decision) is written into the row's note. In dry
   run that is all - nothing is downloaded. Otherwise qBittorrent is logged into FIRST (a
   qBittorrent that is down must never cost a freeleech credit), the .torrent is downloaded and
   handed to qBittorrent, and the row becomes ``downloading``. The ingest conveyor does the
   rest; the row becomes ``in_library`` when the book shows up converted.

Failure rules - a freeleech credit is never refunded, so nothing after a download request is retried
on its own: a failed download or a qBittorrent refusal turns the row into ``error`` (with the
reason) and only a Retry click puts it back. Any tracker failure ends the cycle at once.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from pathlib import Path
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import MappingProxyType
from uuid import uuid4

from . import egress, ingest, ipupdate, matching, qbit, tracker
from .clients.base import ClientError, DownloadClient
from . import config as _config
from .config import (
    DOWNLOAD_CLIENTS,
    WATCHER_REQUIRED,
    effective_val,
    effective_values,
    set_effective,
    watch_interval_min,
    watch_max_incomplete,
    watch_max_per_cycle,
    watch_max_unsatisfied,
    wedge_per_cycle,
    wedge_per_day,
    wedge_reserve,
)
from .control import CONTROL
from .state import (
    INGEST_KEY_PREFIX,
    WISHLIST_DOWNLOADED,
    WISHLIST_DOWNLOADING,
    WISHLIST_ERROR,
    WISHLIST_IN_LIBRARY,
    WISHLIST_NOT_FOUND,
    WISHLIST_WANTED,
)

log = logging.getLogger("audiobind")

#: consecutive "not found" searches before a row stops being searched (Retry resets it)
MISS_LIMIT = 3
#: a parked row (not_found / error) is put back to "wanted" once it was last checked this long ago, so a
#: new search strategy, a fixed author or a fresh torrent can reach it without a click. Not a setting.
AUTO_RETRY_S = 24 * 3600.0
#: at most this many parked rows are re-queued per cycle, oldest check first, so a first run after an
#: upgrade cannot flood the tracker or the download client with a whole backlog at once
AUTO_RETRY_MAX = 5
#: a row without an author the catalogue could not answer is asked about again after this long
AUTHOR_RETRY_S = 6 * 3600.0
#: at most this many catalogue lookups per cycle for rows without an author
AUTHOR_REPAIR_MAX = 25
#: the first timed cycle after a start with no cycle on record waits this long
FIRST_CYCLE_DELAY = 120.0
#: a torrent at or above this progress counts as finished
DONE_PROGRESS = 1.0
#: WATCHER-RE-SNATCH: what _adopt answers when the account snatched the only match before but the
#: download client no longer has it and the book is not in the library - _one then downloads it again
#: down its ordinary path. Never a summary key: _one turns it into "sent" (or the path's own outcome).
RE_ADD = "re_add"
#: 2026-12-27-core-4: the summary key for a download (or adoption read) held back because the watcher
#: was paused or stopped while it waited; nothing was sent, and the cycle ends there.
HALTED = "halted"
DOWNLOADED_NOTE = "downloaded - waiting for the converted book"
#: 2026-12-20-core-14: the note on a ``downloading`` row whose torrent the download client no longer has
MISSING_NOTE = ("torrent {digest} is no longer in {client} (checked {first} and {now}) - removed from the "
                "client? Retry searches again")
#: 2026-12-22-core-15: a handoff the client took without any info hash (none in its answer, none
#: readable from the .torrent) can never be followed, so it must not sit as ``downloading`` forever.
#: Held for owner review - the torrent is most likely in the client, so auto-retry would fetch it (and
#: maybe spend a credit) again. The book still resolves to "in library" when it lands.
UNTRACKABLE_NOTE = ("{what} but no info hash is known for it, so its progress cannot be followed - check "
                    "{client}; the row turns \"in library\" when the book arrives, or press Retry to search "
                    "again (it may download the torrent again)")
#: unit statuses that mean the book is in the library: converted here, or found already
#: published ("ready" with an output file - a dry-run "ready" has none)
PUBLISHED = ("converted", "ready")

META_PAUSED = "watcher_paused"
META_LAST_CYCLE = "watcher_last_cycle"
META_LAST_ERROR = "watcher_last_error"
META_BACKOFF = "watcher_backoff"
META_EGRESS = "watcher_egress"
#: the last real tracker request's outcome (AB-AUTH-3): {"at", "ok", "rejected"}. Not the egress record.
META_SESSION = "watcher_session"
#: the last download-client connection test's outcome (2026-12-17-ux-9): {"at", "ok"}. Forgotten when a
#: client connection setting changes, so it always speaks for the client that is saved now.
META_CLIENT_TEST = "watcher_client_test"
#: the allowed-IP updater's record: last change (when, old, new) and the drift already reported
META_IPUPDATE = "watcher_ipupdate"


def _stamp(at: float | None = None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(time.time() if at is None else at))


def _setting(name: str) -> str:
    """A watcher setting through the effective-config getter (env default unless overridden)."""
    return str(effective_val(name) or "")


def missing_settings() -> list[str]:
    """The tracker variables that are still empty (the watcher needs all of them)."""
    return [var for var, attr in WATCHER_REQUIRED if not _setting(attr)]


def configured() -> bool:
    """Every tracker setting the watcher needs is set: the owner wants the watcher."""
    return not missing_settings()


def tracker_host() -> str:
    """The configured tracker's host (and port) - never the full URL."""
    from urllib.parse import urlsplit

    return urlsplit(_setting("tracker_url")).netloc


def disabled_reason() -> str:
    """Why the watcher will not run ("" = it can)."""
    missing = missing_settings()
    if missing:
        return f"not set: {', '.join(missing)}"
    kind = client_kind()
    if kind == "qbittorrent":
        # an empty address is "not filled in yet", never an error; a malformed one still fails loudly
        if not qbit_url().strip():
            return "Add the qBittorrent address so the watcher can send downloads there"
        if not _setting("qbit_user") or not _setting("qbit_pass"):
            return "QBIT_USER / QBIT_PASS are not set - the watcher has nowhere to send a torrent"
        return ""
    # the other clients: the address always, and the password where the protocol has no anonymous login
    needed = [f"{kind.upper()}_URL"] if not _setting(f"{kind}_url") else []
    if kind == "deluge" and not _setting("deluge_pass"):
        needed.append("DELUGE_PASS")
    if needed:
        return f"{' / '.join(needed)} {'is' if len(needed) == 1 else 'are'} not set - the watcher has nowhere to send a torrent"
    return ""


def qbit_category() -> str:
    return _setting("qbit_category") or "audiobooks"


def qbit_url() -> str:
    return _setting("qbit_url")


# the network, behind two factories tests replace
def make_tracker(route: TrackerRoute | None = None) -> tracker.TrackerClient:
    settings = (route or capture_route()).settings
    endpoints = tracker.Endpoints.build(
        settings["tracker_url"],
        settings["tracker_search_path"],
        settings["tracker_download_path"],
        search_method=settings["tracker_search_method"],
        download_param=settings["tracker_download_param"],
        freeleech_param=settings["tracker_freeleech_param"],
        search_category=settings["tracker_search_category"],
        search_body=settings["tracker_search_body"],
        search_encoding=settings["tracker_search_encoding"],
    )
    return tracker.TrackerClient(settings["tracker_session"], endpoints, settings["tracker_cookie_name"],
                                 proxy=settings["tracker_proxy"], user_agent=settings["tracker_user_agent"])


def make_ip_transport(route: TrackerRoute):
    """The MAM IP transport, bound to the route used for the probe."""
    settings = route.settings
    return ipupdate.urllib_transport(settings["tracker_proxy"],
                                     tracker.resolve_user_agent(settings["tracker_user_agent"]))


def _settings(*names: str) -> list[str]:
    """2026-12-26-web-2: several watcher settings read from ONE published snapshot, so a Save landing
    between two reads never pairs a new client address with the password bound to the old one."""
    values = effective_values(names)
    return [str(values[name] or "") for name in names]


def make_qbit(url: str | None = None) -> qbit.QbitClient:
    """The qBittorrent client for the saved settings; ``url`` tries the same login at another address
    (the setup guide's one retry on this container's own loopback) without saving anything. The password
    is the one bound to the saved address ("" while it is withheld, 2026-12-26-web-2)."""
    saved, user, password = _settings("qbit_url", "qbit_user", "qbit_pass")
    return qbit.QbitClient(saved if url is None else url, user, password)


def client_kind() -> str:
    """DOWNLOAD_CLIENT through the effective getter: qbittorrent unless another client is chosen."""
    kind = _setting("download_client").strip().lower()
    return kind if kind in DOWNLOAD_CLIENTS else "qbittorrent"


def client_label() -> str:
    """The selected client's name for messages: "qBittorrent" unless another client is chosen."""
    return DOWNLOAD_CLIENTS[client_kind()]


def client_url() -> str:
    """The selected client's address (never a password)."""
    kind = client_kind()
    return qbit_url() if kind == "qbittorrent" else _setting(f"{kind}_url")


class _Unusable(DownloadClient):
    """A non-qBittorrent client whose settings could not even build a client (no URL, a bad URL):
    every call raises that same ClientError, so the watcher sees "not available" and never a raw
    exception from a constructor. logout() is a no-op, as the contract requires."""

    def __init__(self, name: str, error: ClientError):
        self.name, self._error, self.url, self.logged_in = name, error, "", False

    def _fail(self, *_a, **_k):
        raise ClientError(str(self._error), kind=self._error.kind)

    login = add_torrent = progress = incomplete = snatch_state = version = _fail

    def logout(self) -> None:
        self.logged_in = False


def make_client() -> DownloadClient:
    """The download client the watcher hands torrents to. qBittorrent (the default) is make_qbit(),
    exactly as before; another client is built from its own settings, read per use."""
    kind = client_kind()
    if kind == "qbittorrent":
        return make_qbit()
    from .clients.deluge import DelugeClient
    from .clients.rtorrent import RTorrentClient
    from .clients.transmission import TransmissionClient

    try:
        if kind == "deluge":
            return DelugeClient(*_settings("deluge_url", "deluge_pass"))
        if kind == "transmission":
            return TransmissionClient(*_settings("transmission_url", "transmission_user",
                                                 "transmission_pass"))
        return RTorrentClient(*_settings("rtorrent_url", "rtorrent_user", "rtorrent_pass"))
    except ClientError as exc:
        return _Unusable(DOWNLOAD_CLIENTS[kind], exc)


#: every setting make_tracker() reads: a change to any of them means a new client
TRACKER_CLIENT_SETTINGS = (
    "tracker_url", "tracker_search_path", "tracker_download_path", "tracker_search_method",
    "tracker_download_param", "tracker_freeleech_param", "tracker_search_category", "tracker_search_body",
    "tracker_search_encoding", "tracker_session", "tracker_cookie_name", "tracker_proxy", "tracker_user_agent",
)


ROUTE_SETTINGS = (*TRACKER_CLIENT_SETTINGS, "tracker_home_ip", "tracker_expected_egress_ip")


def _route_settings():
    return {name: str(value or "") for name, value in effective_values(ROUTE_SETTINGS).items()}


@dataclass(frozen=True)
class TrackerRoute:
    settings: Mapping[str, str] = field(repr=False)
    id: str

    def check(self):
        if self.settings != _route_settings():
            raise tracker.TrackerRouteChanged("tracker routing settings changed during the check; try again")

    @contextmanager
    def checked(self):
        self.check()
        token = tracker.route_check.set(self.check)
        try:
            yield
        finally:
            tracker.route_check.reset(token)


def capture_route() -> TrackerRoute:
    return TrackerRoute(MappingProxyType(_route_settings()), uuid4().hex)


def _client_settings_digest(route: TrackerRoute) -> str:
    """Identify the client settings without retaining a second cleartext session."""
    import hashlib

    joined = repr(tuple(route.settings[name] for name in TRACKER_CLIENT_SETTINGS))
    return hashlib.sha256(joined.encode("utf-8", "replace")).hexdigest()


# ---------------------------------------------------------------------------- connection tests
#: the title the tracker test searches for until the person types another: a common book, so "found
#: nothing" points at the search settings and not at an unlucky title
DEFAULT_TEST_QUERY = "Dune"
MAX_TEST_QUERY = 200

#: how the folder check decides two container paths are one folder (shown under the qBittorrent test)
CHAIN_RULE = (
    "How this is checked: Audiobind and qBittorrent each call the watch folder by their own container path "
    "(Audiobind's watch folder, qBittorrent's category save path). They are the same folder when both Docker pages "
    "map one host folder to those paths. Audiobind cannot read your host folders from inside its container, so it "
    "compares what both can see: a finished torrent that qBittorrent reports under its save path must show up, "
    "by name, inside Audiobind's watch folder. No finished torrent yet means nothing can be compared.")
#: the folder check looks at no more than this many finished torrents of the category
CHAIN_SAMPLE = 20


def _first_component(content_path: str, save_path: str) -> str:
    """The name qBittorrent gave the download inside its save folder: the first path part under
    ``save_path`` (the folder of a multi-file torrent, the file of a single-file one). "" when there is
    no usable name - it is only ever joined to the ingest folder, so it must be one plain name."""
    from pathlib import PurePosixPath

    content = PurePosixPath(content_path.replace("\\", "/"))
    try:
        parts = content.relative_to(PurePosixPath(save_path.replace("\\", "/"))).parts
    except ValueError:
        parts = (content.name,) if content.name else ()
    name = parts[0] if parts else ""
    return "" if name in ("", ".", "..") or "/" in name else name


def _book_present(state, name: str) -> bool:
    """True when Audiobind still holds a book for a completed download's on-disk name.

    The owner can delete a book while its torrent keeps seeding; the ingest folder is then dismissed
    and no unit row exists, so the torrent is complete with nothing behind it. Adopting that torrent
    would report a download that produced no book.
    """
    wanted = (name or "").strip().rstrip("/")
    if not wanted:
        return True  # the client did not say where it saved: nothing to contradict, keep the old path
    base = wanted.rsplit("/", 1)[-1].strip().lower()
    for row in state.series_rows():
        path = str(row.get("path") or "").strip().lower()
        if path.startswith(INGEST_KEY_PREFIX):
            path = path[len(INGEST_KEY_PREFIX):]
        if path.rstrip("/").rsplit("/", 1)[-1] == base:
            return True
    return False


def _progress_and_names(client, hashes) -> tuple[dict[str, float], dict[str, str]]:
    """AB-WISHLIST-HELD: ``({hash: progress}, {hash: download name})`` in the ONE read-only request the
    progress check already makes. A client that reports where it saved (qBittorrent's ``places``)
    also gives each download's on-disk name (``_first_component``); any other client gives progress
    only, and no names - those rows keep pairing by ASIN and title, as before. Raises ClientError."""
    places = getattr(client, "places", None)
    if not callable(places):
        return client.progress(hashes), {}
    progress: dict[str, float] = {}
    names: dict[str, str] = {}
    for digest, place in places(hashes).items():
        progress[digest] = float(place.get("progress") or 0)
        name = _first_component(str(place.get("content_path") or ""), str(place.get("save_path") or ""))
        if name:
            names[digest] = name
    return progress, names


def folder_chain(category: str, check: dict, ingest_dir: str, exists=None) -> dict:
    """Does what qBittorrent reports match what Audiobind watches? ``{"level", "lines"}``: level is ``ok``
    (proved: a finished torrent of the category is in the ingest folder), ``problem`` (the category is
    missing or has no save path, or finished torrents are not in the ingest folder) or ``unknown`` (cannot
    tell; the lines say exactly what is missing). Nothing is guessed: ``ok`` needs the proof.
    ``check`` is ``QbitClient.check()``'s answer; ``exists`` (default Path.exists) is the one filesystem read."""
    from pathlib import Path

    exists = exists or (lambda path: Path(path).exists())
    categories = check.get("categories")
    if categories is None:
        why = check.get("categories_error") or "no answer"
        return {"level": "unknown", "lines": [
            f"Could not read qBittorrent's categories ({why}).",
            f"So it is not known whether category '{category}' exists or where it saves."]}
    lines = ["qBittorrent's categories: " + (", ".join(sorted(categories, key=str.lower)) or "none yet") + "."]
    if category not in categories:
        lines.append(f"Category '{category}' isn't in qBittorrent. Create it there (Categories → Add category) "
                     "with its save path set to the folder Audiobind's watch folder points at.")
        return {"level": "problem", "lines": lines}
    save_path = categories[category]
    if not save_path:
        lines.append(f"Category '{category}' exists but has no save path of its own, so qBittorrent puts its books in "
                     "its default download folder. Give the category a save path: the folder that your qBittorrent "
                     "Docker page maps to the same host folder as Audiobind's watch folder.")
        return {"level": "problem", "lines": lines}
    lines.append(f"Category '{category}' exists; qBittorrent saves it to {save_path}.")
    if not ingest_dir:
        lines.append("Audiobind's watch folder is off (Watch folder dir is empty), so there is no folder to compare that "
                     "with. "
                     "Docker → Audiobind → Edit → Show more settings → Watch folder dir.")
        return {"level": "unknown", "lines": lines}
    if not exists(ingest_dir):
        lines.append(f"Audiobind's watch folder {ingest_dir} is not there from Audiobind's side (the Watch folder "
                     "mount is missing), so nothing can be compared.")
        return {"level": "unknown", "lines": lines}
    torrents = check.get("torrents")
    if torrents is None:
        lines.append(f"Could not read the torrents in '{category}' ({check.get('torrents_error') or 'no answer'}), "
                     "so the folders could not be compared.")
        return {"level": "unknown", "lines": lines}
    done = [t for t in torrents if t.get("progress", 0) >= DONE_PROGRESS][:CHAIN_SAMPLE]
    if not done:
        lines.append(f"Nothing has finished in '{category}' yet, so there is nothing to compare: qBittorrent's "
                     f"{save_path} and Audiobind's {ingest_dir} are not yet shown to be the same folder.")
        if save_path.rstrip("/") == ingest_dir.rstrip("/"):
            lines.append("The two paths are spelled the same. That is right only if your qBittorrent container really "
                         "has the same host folder at that path.")
        return {"level": "unknown", "lines": lines}
    seen = [(t, _first_component(t.get("content_path", ""), t.get("save_path") or save_path)) for t in done]
    for _torrent, name in seen:
        found = str(Path(ingest_dir) / name) if name else ""
        if found and exists(found):
            lines.append(f"Verified: qBittorrent reports '{name}' under {save_path}, and Audiobind finds it at {found}. "
                         f"So {save_path} (qBittorrent) and {ingest_dir} (Audiobind) are the same folder.")
            return {"level": "ok", "lines": lines}
    example = next((name for _t, name in seen if name), "")
    lines.append(f"qBittorrent has {len(seen)} finished torrent(s) in '{category}'"
                 + (f" (for example '{example}' under {save_path})" if example else "")
                 + f", but none of them is in Audiobind's watch folder {ingest_dir}. Either the two are not the same "
                 "folder, or the books were moved or deleted after they finished. Check that the category's save path "
                 "is the folder your qBittorrent Docker page maps to the same host folder as Audiobind's watch folder.")
    return {"level": "problem", "lines": lines}


def probe_qbit_report(url: str | None = None) -> dict:
    """Settings > Watcher "Test qBittorrent" / Download client "Test connection": log in to the selected
    client with the saved values and ask the version. For qBittorrent it also reads - in the same session,
    GET requests only, nothing added - its categories and the torrents of the configured category, and says
    whether the category's save path is the folder Audiobind watches. ``{"ok", "message", "chain", "details",
    "rule", "kind"}``; ``chain`` is "" for the other clients, ``kind`` is the ClientError kind of a failure
    (unavailable | auth | refused | error; "" on success). ``url`` (qBittorrent only) tests that address instead
    of the saved one. Nothing is stored; the session is logged out again."""
    label = client_label()
    report = {"ok": False, "message": "", "chain": "", "details": [], "rule": "", "kind": ""}
    qbit_only = url is not None and client_kind() == "qbittorrent"
    if client_kind() == "qbittorrent" and not (url if qbit_only else qbit_url()).strip():
        report["message"] = "Add the qBittorrent address above and test again"
        return report
    kind = client_kind()
    if _config.secret_withheld("qbit_pass" if kind == "qbittorrent" else f"{kind}_pass"):
        # 2026-12-26-web-2: the saved password was given for another address - nothing is sent anywhere
        report["message"] = (f"The saved {label} password was entered for a different address. Type the "
                             "password again for this address and save, then test again")
        report["kind"] = "auth"
        return report
    try:
        client = make_qbit(url) if qbit_only else make_client()
        if client_kind() != "qbittorrent":
            report.update(ok=True, message=f"Connected - {label} {client.version()}")
            return report
        category = qbit_category()
        check = client.check(category)
    except ClientError as exc:
        report["message"], report["kind"] = str(exc), exc.kind
        return report
    except Exception as exc:  # noqa: BLE001 - whatever it is, the answer is "not connected"
        report["message"], report["kind"] = f"{label} could not be reached ({type(exc).__name__})", "unavailable"
        return report
    from . import ingest

    chain = folder_chain(category, check, ingest.configured_dir())
    report.update(ok=True, message=f"Connected - {label} {check['version']}", chain=chain["level"],
                  details=chain["lines"], rule=CHAIN_RULE)
    return report


def probe_qbit() -> tuple[bool, str]:
    """``probe_qbit_report()`` as (ok, message). The name stays: the route and the default client are qBittorrent."""
    report = probe_qbit_report()
    return report["ok"], report["message"]


def _short(text: str, limit: int = 120) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def clean_test_query(raw) -> str:
    """The title typed into the tracker test: one line, at most MAX_TEST_QUERY characters; empty = the default."""
    return " ".join(str(raw or "").split())[:MAX_TEST_QUERY] or DEFAULT_TEST_QUERY


def record_session_outcome(state, client) -> None:
    """Store what the last real request through ``client`` showed about the session: ``ok`` or ``rejected``
    and when, nothing else. Nothing is stored when it made no request (a backoff or a blocked route sends
    nothing, so shows nothing). The record never names the cookie the request used (AB-SESSION-PROOF-2)."""
    outcome = client.take_outcome()
    if outcome is not None:
        state.set_meta(META_SESSION, outcome)


#: the Connection row's sentences, by session_state() (AB-AUTH-3)
SESSION_TEXT = {
    "signed_in": "signed in",
    "rejected": "session rejected - paste a fresh cookie in Settings > Watcher",
    "unknown": "not checked yet - no tracker request has succeeded since startup",
}


def tracker_effective_values() -> dict[str, str]:
    """The effective value of every tracker client setting right now, as text (an unset one is ``""``).
    Take it before and after a write and hand both to ``tracker_values_changed``."""
    return {name: str(value or "") for name, value in effective_values(TRACKER_CLIENT_SETTINGS).items()}


def tracker_values_changed(before: dict, after: dict) -> bool:
    """True when at least one tracker client setting has a different *effective* value in ``after`` than in
    ``before`` (both from ``tracker_effective_values``). The raw request is not compared: a blank secret
    field means "keep it", and saving the value already in use is not a change (AB-SESSION-PROOF)."""
    return any(str(before.get(name) or "") != str(after.get(name) or "") for name in TRACKER_CLIENT_SETTINGS)


def tracker_settings_changed(state, forget_verdict: bool = True) -> None:
    """The owner saved or reset a tracker setting: forget the backoff (``reset_backoff``) - a save is the
    moment the pause is worth reconsidering, whatever it changed - and, when ``forget_verdict``, the stored
    session verdict, which described the old cookie. The outcome becomes unknown - never signed in, as
    the tracker has not answered yet - until the next real request records one (AB-AUTH-7). The caller
    passes False when no effective value changed."""
    WATCHER.reset_backoff(state)
    if forget_verdict:
        state.set_meta(META_SESSION, None)


def session_state(state) -> str:
    """``signed_in`` | ``rejected`` | ``unknown``, from the stored outcome alone - no request. A rejection is
    always ``rejected``; an accepted request is ``signed_in``; anything else is ``unknown``. Any other key in
    the record (an older database may still carry ``session_fp``) is ignored."""
    rec = state.get_meta(META_SESSION) or {}
    if not isinstance(rec, dict):
        return "unknown"
    if rec.get("rejected"):
        return "rejected"
    return "signed_in" if rec.get("ok") else "unknown"


def session_checked_at(state) -> float | None:
    """When the stored session outcome was recorded (None: there is none)."""
    rec = state.get_meta(META_SESSION) or {}
    try:
        return float(rec["at"]) if isinstance(rec, dict) and rec.get("at") is not None else None
    except (TypeError, ValueError):
        return None


#: the settings a download-client connection test speaks for: which client, its address and its sign-in
CLIENT_CONNECTION_SETTINGS = (
    "download_client", "qbit_url", "qbit_user", "qbit_pass", "deluge_url", "deluge_pass", "transmission_url",
    "transmission_user", "transmission_pass", "rtorrent_url", "rtorrent_user", "rtorrent_pass",
)


def record_client_outcome(state, ok: bool, tested=None) -> bool:
    """Store whether the download-client connection test signed in, and when - nothing else
    (2026-12-17-ux-9). 2026-12-26-web-7: ``tested`` (``client_effective_values()`` as the test read them)
    stores it only while the saved connection settings still read the same, checked in the write's own
    transaction: a result for an address or login changed meanwhile is not a verdict on the new one.
    True when stored."""
    with state.meta_transaction():
        if tested is not None and _config.stored_texts(state, CLIENT_CONNECTION_SETTINGS) != {
                name: str(tested.get(name) or "") for name in CLIENT_CONNECTION_SETTINGS}:
            return False
        state.set_meta(META_CLIENT_TEST, {"at": time.time(), "ok": bool(ok)})
    return True


def client_test_state(state) -> tuple[str, float | None]:
    """(``passed`` | ``failed`` | ``unknown``, when), from the stored client test outcome alone - no
    request."""
    rec = state.get_meta(META_CLIENT_TEST) or {}
    if not isinstance(rec, dict) or "ok" not in rec:
        return "unknown", None
    try:
        at = float(rec["at"]) if rec.get("at") is not None else None
    except (TypeError, ValueError):
        at = None
    return ("passed" if rec["ok"] is True else "failed"), at


def client_effective_values() -> dict[str, str]:
    """The effective value of every client connection setting right now, as text (unset = ``""``)."""
    return {name: str(value or "") for name, value in effective_values(CLIENT_CONNECTION_SETTINGS).items()}


def client_settings_changed(state, before: dict) -> None:
    """A save or reset touched a client connection setting: forget the stored test outcome when an effective
    value changed (``before`` is ``client_effective_values()`` from ahead of the write). It described the old
    client, address or sign-in; the next test records a new one."""
    after = client_effective_values()
    if any(str(before.get(name) or "") != str(after.get(name) or "") for name in CLIENT_CONNECTION_SETTINGS):
        state.set_meta(META_CLIENT_TEST, None)


def probe_tracker(state, query: str = "") -> tuple[bool, str]:
    """Settings > Watcher "Test tracker": ONE search for ``query`` (a common title by default), through the
    same client (so the same pacing and backoff) and behind the same egress guard as a cycle. It proves a
    search works, not only that the site answered. (ok, message). The message is built from the results
    only, never from a setting, so the session cannot be in it."""
    missing = missing_settings()
    if missing:
        return False, f"not set yet: {', '.join(missing)}"
    route = capture_route()
    verdict, reason, _observed = WATCHER._egress_guard(state, route)
    if verdict in ("blocked", "unknown", "changed"):
        return False, reason
    title = clean_test_query(query)
    client = WATCHER.client(route)
    try:
        with route.checked():
            found = client.search(title)
    except tracker.TrackerError as exc:
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001
        return False, f"the tracker could not be reached ({type(exc).__name__})"
    finally:
        record_session_outcome(state, client)
    if not found:
        return False, f"The site answered but found nothing for '{_short(title, 80)}'. Check the search body and category."
    n, first = len(found), found[0]
    who = ", ".join(a for a in first.authors[:2] if a)
    return True, (f"Found {n} {'result' if n == 1 else 'results'}; first: {_short(first.name) or '(no title)'}"
                  + (f" — {_short(who)}" if who else ""))


def check_ip() -> dict:
    """Settings > Watcher "Check IP": which address would the tracker see right now, and what would the egress
    guard decide? Asks only the address lookup (through TRACKER_PROXY when set - the very call the guard makes);
    the tracker is never contacted, whether the guard is off or armed. Nothing is stored.
    ``{"ok", "ip", "guard", "message"}``: ``ok`` = the lookup worked; ``guard`` = off | ok | blocked | unknown."""
    proxy = _setting("tracker_proxy")
    home, expected = _setting("tracker_home_ip"), _setting("tracker_expected_egress_ip")
    try:
        ip = egress.probe(proxy)
    except Exception as exc:  # noqa: BLE001 - whatever went wrong, the answer is "could not check"
        why = str(exc) or type(exc).__name__
        return {"ok": False, "ip": "", "guard": "unknown", "message": (
            f"Could not check — no request was made to the site. The address lookup failed ({why}). "
            + ("Check that TRACKER_PROXY is right and the proxy is running." if proxy else
               "Check this container's internet connection."))}
    via = "through TRACKER_PROXY" if proxy else "directly from this container, with no proxy"
    verdict, reason = egress.judge(home, ip, expected)
    if verdict == "off":
        decision = ("The guard is off, so nothing is checked or blocked. To lock the watcher to this address, enter it "
                    "under \"Only reach the tracker from one IP\" and save: from then on the watcher stops, instead of "
                    "contacting the site, whenever the address is anything else.")
    elif verdict == "ok":
        decision = f"The guard is armed and would let the watcher run: {reason}."
    else:
        decision = f"The guard is armed and would stop the watcher: {reason}."
    return {"ok": True, "ip": ip, "guard": verdict,
            "message": f"The tracker would see {ip} ({via}). {decision} No request was made to the site."}


# ---------------------------------------------------------------------------- allowed-IP updater
def ip_updater_mode() -> str:
    """IP_UPDATER through the effective getter (a page value wins over the env): ``off`` (default),
    ``notify`` or ``auto``."""
    return ipupdate.mode(_setting("ip_updater"))


def _ipupdate_record(state) -> dict:
    rec = state.get_meta(META_IPUPDATE) or {}
    return dict(rec) if isinstance(rec, dict) else {}


def _mam_session(route: TrackerRoute | None = None) -> str:
    """The session is sent only for a configured MyAnonamouse tracker."""
    settings = (route or capture_route()).settings
    return settings["tracker_session"] if ipupdate.is_mam(settings["tracker_url"]) else ""


def _recovery_blocked(route: TrackerRoute, probed: str) -> str:
    """The drift exception relaxes the pin for recovery only. It still requires a verified non-home IP."""
    try:
        route.check()
    except tracker.TrackerRouteChanged as exc:
        return str(exc)
    home = route.settings["tracker_home_ip"]
    if not home:
        return "TRACKER_HOME_IP is not set, so the updater cannot rule out your home connection"
    if not probed:
        return "the egress probe did not verify an address"
    if egress.judge(home, probed)[0] != "ok":
        return "the address check saw your home connection"
    return ""


def _recovery_transport(route: TrackerRoute, probed: str, report: dict):
    """Recheck containment before every read, write and verification request."""
    transport = make_ip_transport(route)

    def send(*args):
        blocked = _recovery_blocked(route, probed)
        if blocked:
            raise ipupdate.UpdateError(ipupdate.REFUSED, blocked)
        report["updater_attempted"] = True
        return transport(*args)

    return send


def _judge_drift(rec: dict, probed: str, probe_error: str, now: float, route: TrackerRoute,
                 transport) -> tuple[str, str, str, str]:
    """Decide from the probe first, then consult MAM only for a contained drift."""
    expected = route.settings["tracker_expected_egress_ip"]
    home = route.settings["tracker_home_ip"]
    last = rec.get("last_updated_at")
    outcome, why = ipupdate.decide(probed, expected, home, last, now, probe_error=probe_error)
    session = _mam_session(route)
    if outcome != ipupdate.UPDATE or not session:
        return outcome, why, probed, "egress probe"
    blocked = _recovery_blocked(route, probed)
    if blocked:
        return ipupdate.REFUSE, blocked, probed, "egress probe"
    log.info("allowed-IP updater: route %s approved for recovery via %s, egress %s, home %s, pinned %s",
             route.id, "proxy" if route.settings["tracker_proxy"] else "direct", probed, home, expected)
    try:
        seen, err = ipupdate.read_ip(session, transport), ""
    except ipupdate.UpdateError as exc:
        seen, err = "", f"MAM's jsonIp.php - {exc}"
    outcome, why = ipupdate.decide(seen, expected, home, last, now, probe_error=err)
    return outcome, why, seen, "MAM"


#: one MAM write at a time (the cycle's auto write and the Settings button)
_WRITE_LOCK = threading.Lock()


def _write_and_pin(state, probed: str, observed: str, now: float, via: str, route: TrackerRoute,
                   transport) -> tuple[bool, str]:
    """Set MAM's dynamic seedbox IP to ``observed``, verify it, then re-pin the allowlist to it.
    Only called after the egress guard and ``decide()`` said ``update``. Records the attempt, the
    result and (on success) the timestamp the hourly limit uses. (ok, message)."""
    blocked = _recovery_blocked(route, probed) or _recovery_blocked(route, observed)
    if blocked:
        return False, blocked
    old = route.settings["tracker_expected_egress_ip"]
    with _WRITE_LOCK:
        rec = _ipupdate_record(state)
        last = rec.get("last_updated_at")
        if last and now - float(last) < ipupdate.MIN_INTERVAL:
            return False, "the allowed IP was changed under an hour ago - at most one change an hour"
        rec["last_attempt_at"] = now
        try:
            new = ipupdate.write(_mam_session(route), observed, transport)
            if route.settings != _route_settings():
                raise ipupdate.UpdateError(
                    ipupdate.REFUSED, "MAM verified the update but the saved route changed")
        except ipupdate.UpdateError as exc:
            rec["last_result"] = {"at": now, "ok": False, "kind": exc.kind, "ip": observed, "message": str(exc), "via": via}
            rec["notified_ip"] = observed
            state.set_meta(META_IPUPDATE, rec)
            log.warning("allowed-IP updater: MAM's dynamic seedbox IP was not set to %s (%s: %s)", observed, exc.kind, exc)
            return False, f"MAM did not take {observed} ({exc.kind}): {exc}"
        state.set_meta("setting_expected_egress", new)
        set_effective(state)
        rec.update({"last_updated_at": now, "old": old, "new": new, "notified_ip": "",
                    "last_result": {"at": now, "ok": True, "kind": "", "ip": new, "message": "", "via": via}})
        state.set_meta(META_IPUPDATE, rec)
    log.info("allowed-IP updater: allowed IP %s -> %s (set on MAM by dynamicSeedbox.php, verified by jsonIp.php; %s)",
             old, new, via)
    return True, f"MAM's seedbox IP is now {new} (was {old}), verified with MAM. The next cycle checks against it."


def use_current_ip(state) -> tuple[bool, str]:
    """Settings > Watcher "Use the current IP". One fresh probe, then ``_judge_drift`` (MAM's
    ``jsonIp.php`` when a MAM session is configured). With a MAM session it sets the seedbox IP on
    MAM, verifies it and re-pins (``_write_and_pin``). Without one, the owner has changed the allowed
    IP on the tracker's website and this only makes the observed IP Audiobind's allowlist pin too;
    nothing is sent to the tracker. Never a home IP, an unverified IP, or twice within an hour.
    (ok, message)."""
    if ip_updater_mode() == "off":
        return False, "the allowed-IP updater is off (IP_UPDATER=off)"
    route = capture_route()
    observed, why = "", ""
    try:
        observed = egress.probe(route.settings["tracker_proxy"])
    except Exception as exc:  # noqa: BLE001 - whatever went wrong, the address is unknown
        why = str(exc) or type(exc).__name__
    try:
        route.check()
    except tracker.TrackerRouteChanged as exc:
        return False, str(exc)
    old = route.settings["tracker_expected_egress_ip"]
    rec = _ipupdate_record(state)
    now = time.time()
    probed = observed
    transport = _recovery_transport(route, probed, {}) if _mam_session(route) else None
    outcome, reason, observed, source = _judge_drift(rec, observed, why, now, route, transport)
    if outcome != ipupdate.UPDATE:
        return False, reason
    if source == "MAM":  # a MAM session: set it on MAM, verify, then re-pin
        return _write_and_pin(state, probed, observed, now, "Use the current IP on Settings > Watcher",
                              route, transport)
    state.set_meta("setting_expected_egress", observed)
    set_effective(state)
    rec.update({"last_updated_at": now, "old": old, "new": observed, "notified_ip": ""})
    state.set_meta(META_IPUPDATE, rec)
    log.info("allowed-IP updater: allowed IP %s -> %s (%s; confirmed by hand on Settings > Watcher)", old, observed, reason)
    return True, f"Allowed IP is now {observed} (was {old}). The next cycle checks against it."


# ---------------------------------------------------------------------------- library match
#: AB-WISHLIST-HELD: the first line of a downloaded row's note when its book's unit waits on the owner.
#: Note text only - the row stays ``downloaded`` (WISHLIST_TRANSITIONS is not touched).
HELD_NOTE = "held - needs your decision"
REVIEW_NOTE = "in review - needs your decision"
#: 2026-12-27-core-10: the first line when the download's own unit failed to convert. A failed unit is
#: decided (prefetch.DECIDED): no ordinary scan retries it, so "waiting for the converted book" would
#: wait for ever. The Wishlist links the row to the book (``note_unit``), whose window runs it again.
FAILED_NOTE = "conversion failed - open the book to try again"
#: the unit states a downloaded row's note reports, in the order they win, and each one's first line
DECISION_NOTES = {"held": HELD_NOTE, "review": REVIEW_NOTE, "failed": FAILED_NOTE}


def _in_library(unit) -> bool:
    """A unit that counts as in the library: converted, or ready with an output (as the index reads)."""
    return unit.status == "converted" or (unit.status == "ready" and bool(unit.output))


def _download_units(state, name: str, paths: list[str]) -> list:
    """AB-WISHLIST-HELD: the units the download ``name`` became - the ingest unit whose key is exactly
    ``ingest:<name>``, or for a multi-book download every unit under ``ingest:<name>/``. The key never
    changes when the unit's ASIN is re-pinned, so this survives a re-pin. Reads state only."""
    exact = INGEST_KEY_PREFIX + name
    keys = [p for p in paths if p == exact or p.startswith(exact + "/")]
    return [unit for key in keys if (unit := state.get(key)) is not None]


def _fresh_download_units(units: list, row: dict) -> list:
    """2026-12-27-core-2: the units a replacement row's download name may pair with. The name a fresh
    copy downloads under can be the one the old copy came in under, so ``ingest:<name>`` can still be
    the old, converted row until the new files are audited. The book it replaces never counts: when its
    key is one the download covers, the new files land on the old row and nothing here can tell them
    apart, so the name pairs nothing (steps 3-5 still run). Every other unit counts only when it was
    saved after this row's torrent was grabbed (``checked_at``, stamped by the move to downloading and
    kept by the move to downloaded) - a unit saved before that is an old copy. No grab time, no
    evidence: nothing counts. An ordinary row is never passed here."""
    replaced = row.get("replaces") or ""
    if any(u.path == replaced for u in units):
        return []
    grabbed = float(row.get("checked_at") or 0)
    if grabbed <= 0:
        return []
    return [u for u in units if float(u.updated_at or 0) > grabbed]


def _download_verdict(units: list) -> tuple[str, object]:
    """What a downloaded row's units say: ``("in_library", None)`` when every one is in the library,
    ``("held", unit)`` / ``("review", unit)`` for the first unit waiting on the owner (held before
    review), then ``("failed", unit)`` for the first one whose conversion failed (2026-12-27-core-10:
    only the download's own units say this - a failed unit found by ASIN or title may be an old copy),
    ``("", None)`` otherwise."""
    if not units:
        return "", None
    if all(_in_library(u) for u in units):
        return WISHLIST_IN_LIBRARY, None
    for word in DECISION_NOTES:
        for unit in units:
            if unit.status == word:
                return word, unit
    return "", None


def _decision_note(word: str, unit) -> str:
    """The row's note for a unit that waits on the owner: the state line, then the unit's own note."""
    head = DECISION_NOTES[word]
    own = " ".join((unit.note or "").split())
    return f"{head}\n{own}" if own else head


def _library_units(rows: list[dict]) -> list[dict]:
    """The units resolve_library pairs rows against: converted books, and ready ones with an output."""
    return [
        u for u in rows
        if u.get("status") == "converted" or (u.get("status") == "ready" and u.get("output"))
    ]


def _library_index(state, row: dict | None = None):
    """resolve_library's index, built for one row's check (WATCHER-RE-SNATCH). A replacement row
    (P3-replace) is checked against the library without the book it replaces."""
    from .discover import LibraryIndex  # discover pulls in the catalog; only needed here

    units = _library_units(state.series_rows())
    return LibraryIndex(_without_replaced(units, row) if row else units, set())


def _without_replaced(units: list[dict], row: dict) -> list[dict]:
    """P3-replace: the units a row is paired against. A replacement row (``replaces`` names the library
    row it is a fresh copy of) never counts the book it replaces as already in the library - that test
    would drop the job the moment it was queued, and the owner would be left with the old copy and no
    request for a new one. Every other row sees the units unchanged."""
    replaced = row.get("replaces") or ""
    return [u for u in units if u.get("path") != replaced] if replaced else units


def _owns(index, row: dict) -> bool:
    """resolve_library's test for a row that is not ``downloaded``: (1) its ASIN is in the library, or
    (4) its title and first author are."""
    by_asin = {"asin": row["asin"], "title": "", "authors": []}
    product = {"asin": row["asin"], "title": row["title"], "authors": row["authors"]}
    return bool(index.owner(by_asin) or index.owner(product))


def resolve_library(state) -> list[str]:
    """Every wishlist row whose book is now in the library is taken off the wishlist (a want-list
    holds nothing you already have): a converted (or already-published) book with the same ASIN,
    or the same title and first author after normalisation. Rows that do not match are never
    touched (wanted / not_found / error still need attention). No network, idempotent; returns
    the ASINs it removed.

    AB-WISHLIST-HELD: a ``downloaded`` row is paired in this order - (1) a library unit with its ASIN;
    (2) the ingest unit its download became, ``ingest:<download_name>`` (a key that survives a re-pin
    to another ASIN; only when the name was recorded; for a replacement row never the book it replaces,
    and only units saved after its torrent was grabbed - ``_fresh_download_units``); (3) a ``held`` / ``review`` unit with its ASIN;
    (4) a library unit with its title and first author; (5) a ``held`` / ``review`` unit with them.
    A unit in the library takes the row off; a ``held`` or ``review`` unit puts its state and its own
    note on the row (the status stays ``downloaded``), and so does a ``failed`` unit the download
    became (step 2 only, 2026-12-27-core-10); the note's unit is recorded (``note_unit``). Anything
    else leaves the row exactly as it is, except that a note naming a unit goes back to
    DOWNLOADED_NOTE once that unit no longer says it.
    Rows in any other status are paired by (1) and (4) only, as before. The name is read from the row
    only - it is recorded when the download finishes, never fetched here."""
    from .discover import LibraryIndex  # discover pulls in the catalog; only needed here

    moved = []
    pending = []
    for row in state.wishlist_all():
        if row["status"] == WISHLIST_IN_LIBRARY:  # left over from before 0.18.0-dev10
            if state.wishlist_remove(row["asin"]):
                moved.append(row["asin"])
                log.info("wishlist: %s is in the library - removed from the wishlist", row["title"])
        else:
            pending.append(row)
    if not pending:
        return moved
    rows = state.series_rows()
    units = _library_units(rows)
    downloaded = [r for r in pending if r["status"] == WISHLIST_DOWNLOADED]
    # units waiting on the owner: only a downloaded row reads them, and only for its note
    waiting = [u for u in rows if u.get("status") in ("held", "review")] if downloaded else []
    if not units and not downloaded:
        return moved
    index = LibraryIndex(units, set())
    held = LibraryIndex(waiting, set())
    named = any(r.get("download_name") for r in downloaded)
    paths = [p for p, _status in state.path_statuses()] if named else []
    for row in pending:
        product = {"asin": row["asin"], "title": row["title"], "authors": row["authors"]}
        by_asin = {"asin": row["asin"], "title": "", "authors": []}
        own_download = False
        verdict, unit = "", None
        # P3-replace: a replacement row is paired against everything except the book it replaces
        idx, hold = index, held
        if row.get("replaces"):
            idx = LibraryIndex(_without_replaced(units, row), set())
            hold = LibraryIndex(_without_replaced(waiting, row), set())
        if row["status"] != WISHLIST_DOWNLOADED:  # not downloaded: (1) the ASIN, then the title test
            verdict = WISHLIST_IN_LIBRARY if _owns(idx, row) else ""
        elif idx.owner(by_asin):  # 1. the ASIN, in the library
            verdict = WISHLIST_IN_LIBRARY
        else:
            if row.get("download_name"):  # 2. the unit the download became (survives a re-pin)
                found = _download_units(state, row["download_name"], paths)
                if row.get("replaces"):  # 2026-12-27-core-2: never the old copy under the same name
                    found = _fresh_download_units(found, row)
                verdict, unit = _download_verdict(found)
                own_download = bool(verdict)
            if not verdict and (pick := hold.owner(by_asin)):  # 3. the ASIN, waiting on the owner
                verdict, unit = pick["status"], state.get(pick["path"])
            if not verdict and idx.owner(product):  # 4. title and first author, in the library
                verdict = WISHLIST_IN_LIBRARY
            if not verdict and (pick := hold.owner(product)):  # 5. title and first author, waiting
                verdict, unit = pick["status"], state.get(pick["path"])
        if verdict in DECISION_NOTES and unit is not None:
            note = _decision_note(verdict, unit)
            # Only the two download-pin runtime stops identify a wrong release. Never infer
            # this from a library title match, missing runtime, or an unrelated review hold.
            tid, digest = row["tracker_tid"], row["torrent_hash"]
            if (own_download and verdict == "held" and (tid or digest)
                    and note.split("\n", 1)[-1].startswith('Downloaded as "')
                    and f'({row["asin"]})' in note
                    and ("a cut-down reading" in note or " and that edition is " in note)):
                note += "\nAdded this release to the book's rejected list."
                # An unchanged hold must not undo a subsequent manual Unblock.
                if row["note"] != note or row["note_unit"] != unit.path:
                    state.block_release(row["asin"], tid, digest, row["download_name"],
                                        "Runtime mismatch: " + unit.note.split(". ", 1)[0], "held_edition")
            if state.wishlist_set_note(row["asin"], note, expect=WISHLIST_DOWNLOADED, unit=unit.path):
                log.info("wishlist: %s - its unit %s is %s, waiting on you", row["title"], unit.path, verdict)
            continue
        if verdict != WISHLIST_IN_LIBRARY:
            # 2026-12-27-core-10: a note this pass wrote for a unit that has moved on (a failed book the
            # owner retried is converting again) no longer holds; the row is waiting once more
            if row["status"] == WISHLIST_DOWNLOADED and row.get("note_unit"):
                if state.wishlist_set_note(row["asin"], DOWNLOADED_NOTE, expect=WISHLIST_DOWNLOADED):
                    log.info("wishlist: %s - its unit %s is no longer waiting on you", row["title"],
                             row["note_unit"])
            continue
        if state.wishlist_remove(row["asin"]):
            moved.append(row["asin"])
            log.info("wishlist: %s is in the library - removed from the wishlist", row["title"])
    return moved


# ---------------------------------------------------------------------------- the watcher
class _QbitDown(Exception):
    """qBittorrent cannot take a torrent: end the cycle before anything is downloaded."""


class Budget:
    """What the account can afford this cycle: read from ONE qBittorrent request plus the ledger, never
    the tracker. Fails closed - when qBittorrent cannot be read, no freeleech credit is spent."""

    def __init__(self, unsatisfied: int = 0, spent_day: int = 0, unknown: bool = False,
                 spends: list[float] | None = None) -> None:
        self.unsatisfied = unsatisfied
        self.spent_day = spent_day
        self.spent_cycle = 0
        self.unknown = unknown
        self.spends = list(spends or [])  # when each credit in the rolling window was spent

    @property
    def at_limit(self) -> bool:
        limit = watch_max_unsatisfied()
        return limit > 0 and not self.unknown and self.unsatisfied >= limit

    def may_spend(self) -> tuple[bool, str]:
        """(allowed, why not). The reserve is enforced against the ledger only: the site's own wedge
        count is not read."""
        if self.unknown:
            return False, f"{client_label()} is unreachable, so the freeleech credit budget cannot be checked"
        reserve, per_day, per_cycle = wedge_reserve(), wedge_per_day(), wedge_per_cycle()
        # 2026-12-25-ux-11: the day is a rolling 24 hours, not a midnight reset - say so, and say when
        # the window next frees a credit (or that the reserve leaves none to spend at all)
        if reserve > 0 and per_day > 0 and self.spent_day >= per_day - reserve:
            keeping = "keeping %d freeleech %s in reserve" % (reserve, _credits(reserve))
            if reserve >= per_day:
                return False, (f"{keeping}, the whole cap of {per_day} per rolling 24 hours, so no credit is "
                               "ever spent - lower the reserve or raise the daily cap in Settings > Watcher")
            return False, (f"{keeping}: {self.spent_day} of the {per_day} allowed in any rolling 24 hours "
                           f"spent{self._next_credit(per_day - reserve)}")
        if per_cycle > 0 and self.spent_cycle >= per_cycle:
            return False, "%d freeleech %s already spent this cycle" % (
                self.spent_cycle, _credits(self.spent_cycle))
        if per_day > 0 and self.spent_day >= per_day:
            spent = f"{self.spent_day} freeleech {_credits(self.spent_day)}"
            return False, (f"{spent} spent in the last 24 hours, the cap for any rolling 24 hours"
                           f"{self._next_credit(per_day)}")
        return True, ""

    def _next_credit(self, cap: int) -> str:
        """"; the next can be spent after <stamp>" from the ledger, or "" when the times are not known."""
        at = next_credit_at(self.spends, cap)
        return f"; the next can be spent after {_stamp(at)}" if at else ""


def _credits(n: int) -> str:
    return "credit" if n == 1 else "credits"


CREDIT_WINDOW_S = 86400  # the per-day cap and the reserve count credits spent in any rolling 24 hours


def credit_cap() -> int | None:
    """Credits the ledger lets the watcher spend in any rolling 24 hours, after the reserve: None when
    there is no daily cap (which also switches the reserve off), 0 when the reserve takes all of it."""
    per_day, reserve = wedge_per_day(), wedge_reserve()
    if per_day <= 0:
        return None
    return max(0, per_day - reserve)


def next_credit_at(spends, cap: int | None, now: float | None = None) -> float | None:
    """2026-12-25-ux-11: when the rolling window next lets a credit be spent - the moment enough of the
    oldest spends in it turn 24 hours old. None when one can be spent now, when there is no daily cap,
    when the reserve takes the whole cap (nothing ever frees), or when the spend times are not known."""
    if cap is None or cap <= 0:
        return None
    now = time.time() if now is None else float(now)
    live = sorted(float(t) for t in spends if float(t) >= now - CREDIT_WINDOW_S)
    over = len(live) - cap
    if over < 0:
        return None
    return live[over] + CREDIT_WINDOW_S


class Watcher:
    def __init__(self) -> None:
        self._cycle_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._worker: threading.Thread | None = None
        self._client_lock = threading.Lock()
        self._client: tracker.TrackerClient | None = None
        # the client client() built itself, and a digest of the settings it was built from: a saved
        # change to any of them builds a fresh client on next use (a client handed in from outside,
        # as tests do, is never replaced)
        self._built: tracker.TrackerClient | None = None
        self._built_from = ""
        self._paused: bool | None = None
        self.busy = False
        self.next_at = 0.0
        #: ASIN -> when the catalogue last failed to give a row without an author one (SEARCH-STRATEGY):
        #: the repair does not ask again for AUTHOR_RETRY_S, so a book the catalogue cannot answer does
        #: not cost a lookup every cycle
        self._author_asked: dict[str, float] = {}
        #: the same for the runtime confirmation (``_confirm_hours``)
        self._hours_asked: dict[str, float] = {}
        #: 2026-12-20-core-14: (ASIN, hash) -> when a successful client read first did not list a
        #: ``downloading`` row's torrent. The second such read in a row moves it to "error"; one read
        #: that lists it again (or a row that moved on) forgets it.
        self._missing_seen: dict[tuple[str, str], float] = {}
        #: set by the daemon only: a settings save that completes the configuration may start the
        #: timed loop (the web page never restarts the daemon, and tests never start a thread this way)
        self.autostart = False

    # ------------------------------------------------------------------ lifecycle
    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, state) -> bool:
        """Start the timed loop - only when the tracker settings are complete and qBittorrent credentials exist.
        Returns False (and starts nothing) otherwise."""
        if not configured():
            log.info("wishlist watcher: off (%s)", disabled_reason())
            return False
        reason = disabled_reason()
        if reason:
            log.warning("wishlist watcher: DISABLED - %s", reason)
            return False
        if self.alive:
            return True
        self._paused = bool(state.get_meta(META_PAUSED, False))  # a pause survives restarts
        saved = state.get_meta(META_BACKOFF) or {}
        if isinstance(saved, dict) and saved.get("until"):
            self.client().backoff.restore(float(saved.get("until") or 0), int(saved.get("failures") or 1))
        last = (state.get_meta(META_LAST_CYCLE) or {}).get("at") or 0
        now = time.time()
        self.next_at = max(now + FIRST_CYCLE_DELAY, float(last) + watch_interval_min() * 60) if last \
            else now + FIRST_CYCLE_DELAY
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, args=(state,), name="wishlist-watcher", daemon=True)
        self._thread.start()
        log.info(
            "wishlist watcher: on - every %d min, at most %d book(s) per cycle, %s %s%s",
            watch_interval_min(), watch_max_per_cycle(), client_label(), client_url(),
            " (paused)" if self._paused else "",
        )
        return True

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        for thread in (self._thread, self._worker):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout)
        self._thread = None

    def client(self, route: TrackerRoute | None = None) -> tracker.TrackerClient:
        """One client for every cycle: one rate limiter and one backoff, whoever triggers.

        The client holds the tracker settings it was built with, so a value saved on the Settings
        page (a new session, URL, cookie name...) builds a fresh one on next use. The rate limiter and
        the backoff carry over: changing a setting never buys an extra request or ends a backoff.
        """
        route = route or capture_route()
        digest = _client_settings_digest(route)
        with self._client_lock:
            if self._client is None:
                self._client = self._built = make_tracker(route)
                self._built_from = digest
            elif self._client is self._built and digest != self._built_from:
                fresh = make_tracker(route)
                fresh.limiter, fresh.backoff = self._client.limiter, self._client.backoff
                self._client = self._built = fresh
                self._built_from = digest
                log.info("wishlist watcher: tracker settings changed - using them from this request on")
            return self._client

    def reset_backoff(self, state) -> None:
        """Forget the tracker backoff, in memory and in the saved copy a restart would restore: the
        owner just changed something that may have fixed the cause (a fresh cookie), and the next
        cycle should find out instead of waiting out a delay that no longer applies."""
        if self._client is not None:
            self._client.backoff.ok()
        state.set_meta(META_BACKOFF, {"until": 0.0, "failures": 0})

    def settings_changed(self, state) -> bool:
        """Called after the Settings page saves. In the daemon, a save that completes the watcher's
        configuration starts the timed loop (no restart needed). Returns True when it started it."""
        if not self.autostart or self.alive or disabled_reason():
            return False
        return self.start(state)

    def _loop(self, state) -> None:
        try:
            with self._cycle_lock:
                self._reconcile_handoffs(state)
        except Exception:
            log.exception("wishlist watcher: startup handoff reconciliation failed")
        while not self._stop.is_set():
            remaining = self.next_at - time.time()
            if remaining > 0:
                self._stop.wait(min(30.0, remaining))
                continue
            if self.paused(state):
                self.next_at = time.time() + watch_interval_min() * 60
                continue
            try:
                self.run_cycle(state, trigger="timer")
            except Exception:  # noqa: BLE001 - the loop must never die
                log.exception("wishlist watcher: cycle failed")
                self.next_at = time.time() + watch_interval_min() * 60

    # ------------------------------------------------------------------ pause
    def paused(self, state=None) -> bool:
        """The persisted switch (read fresh when a state is given; cached for the cycle loop)."""
        if state is not None:
            self._paused = bool(state.get_meta(META_PAUSED, False))
        return bool(self._paused)

    def _halted(self, state) -> bool:
        """2026-12-27-core-4: shutdown, or a pause saved since the cycle started (read fresh). Asked
        immediately before each tracker download leaves, after the search and the spacing wait."""
        return self._stop.is_set() or self.paused(state)

    def set_paused(self, state, value: bool) -> None:
        self._paused = bool(value)
        state.set_meta(META_PAUSED, bool(value))
        log.info("wishlist watcher: %s", "paused" if value else "resumed")

    # ------------------------------------------------------------------ one cycle
    def request_cycle(self, state) -> tuple[bool, str]:
        """"Run a cycle now": one cycle in a worker thread. (started, why not)."""
        reason = disabled_reason()
        if reason:
            return False, f"the watcher is disabled: {reason}"
        if self.paused(state):
            return False, "the watcher is paused - resume it first"
        if not self._cycle_lock.acquire(blocking=False):
            return False, "a cycle is already running"
        # Reserve the cycle before returning to the HTTP caller. A status poll must not see
        # an idle watcher while the accepted worker is still waiting to run.
        self.busy = True
        try:
            self._worker = threading.Thread(target=self._run_quietly, args=(state,),
                                            name="watcher-cycle", daemon=True)
            self._worker.start()
        except RuntimeError:
            self._worker = None
            self.busy = False
            self._cycle_lock.release()
            log.exception("wishlist watcher: could not start manual cycle")
            return False, "the watcher could not start a cycle"
        return True, ""

    def _run_quietly(self, state) -> None:
        started = time.time()
        try:
            try:
                summary = self._cycle(state, trigger="manual")
                # Settings can change between accepting a manual cycle and running it.
                error = str(summary["skipped"]) if "at" not in summary else ""
            except Exception:  # noqa: BLE001 - a worker thread has nobody to raise to
                log.exception("wishlist watcher: manual cycle failed")
                error = "Watcher cycle failed unexpectedly. See the logs for details."
            if error:
                state.set_meta(META_LAST_CYCLE, {"at": started, "trigger": "manual", "error": error})
                state.set_meta(META_LAST_ERROR, {"at": time.time(), "message": error})
                self.next_at = time.time() + watch_interval_min() * 60
        finally:
            self.busy = False
            self._cycle_lock.release()

    def run_cycle(self, state, trigger: str = "timer") -> dict:
        """One cycle, start to end, on the calling thread. Returns its summary."""
        if not self._cycle_lock.acquire(blocking=False):
            return {"skipped": "a cycle is already running"}
        self.busy = True
        try:
            return self._cycle(state, trigger)
        finally:
            self.busy = False
            self._cycle_lock.release()

    @staticmethod
    def _handoff_client_key() -> str:
        return hashlib.sha256(f"{client_kind()}\n{client_url()}".encode()).hexdigest()

    def _reconcile_handoffs(self, state) -> None:
        for asin, intent in state.tracker_handoffs().items():
            digest = intent.get("hash", "")
            reason = "the tracker download may have completed and spent a freeleech credit"
            if digest and intent["client"] == self._handoff_client_key():
                client = make_client()
                try:
                    client.login()
                    if digest in client.progress([digest]):
                        state.settle_tracker_handoff(
                            asin, WISHLIST_DOWNLOADING,
                            "Recovered handoff: torrent found in download client.", digest,
                        )
                        continue
                    reason = "the torrent was not found in the download client"
                except ClientError as exc:
                    reason = f"the download client could not confirm the torrent ({exc})"
                finally:
                    client.logout()
            elif digest:
                reason = "the download client settings changed since the handoff"
            note = f"Tracker torrent #{intent['tid']} needs owner review before retrying: {reason}."
            if intent.get("use_credit"):
                note += " Its freeleech credit is counted as spent."
            note += " The book is not retried on its own."
            # 2026-12-20-core-5: the interrupted handoff may have spent its credit - count it and hold
            # the row for an explicit Retry instead of letting auto-retry spend another one
            state.settle_tracker_handoff(asin, WISHLIST_ERROR, note, uncertain=True)

    def _cycle(self, state, trigger: str) -> dict:
        reason = disabled_reason()
        if reason:
            return {"skipped": reason}
        self._reconcile_handoffs(state)
        if self.paused(state):
            return {"skipped": "paused"}
        route = capture_route()
        started = time.time()
        summary = {"at": started, "trigger": trigger, "watcher_dry_run": CONTROL.watcher_dry_run, "searched": 0, "sent": 0,
                   "would_send": 0, "adopted": 0, "would_adopt": 0, "not_found": 0, "refused": 0,
                   "skipped_budget": 0,
                   "auto_retried": 0, "would_auto_retry": 0, "errors": 0, "resolved": 0, "error": ""}
        try:
            summary["resolved"] = len(resolve_library(state))
        except Exception:  # noqa: BLE001 - a library-match problem must not stop the search
            log.exception("wishlist watcher: library match failed")
        # Local bookkeeping first: this talks to qBittorrent only, never the tracker, so the egress guard
        # (which protects tracker requests) has no say. A VPN that is down is exactly when someone
        # is looking at the page and wants finished torrents to read "downloaded".
        try:
            summary["downloaded"] = self._mark_downloaded(state, summary["watcher_dry_run"], summary)
        except Exception:  # noqa: BLE001 - a progress check must never end the cycle
            log.exception("wishlist watcher: download progress check failed")
        verdict, reason, observed = self._egress_guard(state, route)
        summary["egress_guard"] = verdict
        if observed:
            summary["egress_ip"] = observed
        mode = ip_updater_mode()
        summary.update(updater_attempted=False, updater_result="updater is off")
        if mode != "off":
            summary["updater_result"] = "no verified drift"
            if verdict == "changed":
                summary["updater_result"] = reason
            elif verdict != "off":
                try:
                    summary["updater_result"] = self._ip_notice(
                        state, verdict, observed, route, summary, mode)
                except Exception:  # noqa: BLE001 - the updater must never break a cycle
                    summary["updater_result"] = "drift check failed"
                    log.exception("allowed-IP updater: drift check failed")
        if verdict in ("blocked", "unknown", "changed"):
            return self._refuse(state, summary, reason)
        summary["normal_tracker_blocked"] = False
        client = self.client(route)
        holder: dict = {}
        budget = self._budget(state, holder)
        try:
            wait = client.backoff.remaining()
            if wait > 0:
                summary["error"] = f"tracker backoff - next request allowed in {int(wait) + 1}s; nothing searched"
            else:
                self._repair_authors(state)
                self._confirm_hours(state)
                moved = self._auto_retry(state, summary["watcher_dry_run"])
                summary["would_auto_retry" if summary["watcher_dry_run"] else "auto_retried"] = moved
                rows = [] if self._holding(summary) or self._unsatisfied_hold(summary, budget) \
                    else state.wishlist_due(watch_max_per_cycle())
                for row in rows:
                    if self._stop.is_set() or self.paused():
                        break
                    try:
                        with route.checked():
                            outcome = self._one(
                                state, client, row, summary["watcher_dry_run"], holder, budget)
                    except tracker.TrackerRouteChanged as exc:
                        summary["egress_guard"] = "changed"
                        summary["normal_tracker_blocked"] = True
                        summary["error"] = str(exc)
                        break
                    except tracker.TrackerError as exc:
                        summary["error"] = str(exc)
                        break
                    except _QbitDown as exc:
                        summary["error"] = str(exc)
                        break
                    finally:
                        summary["searched"] += 1 if holder.pop("searched", False) else 0
                        summary["errors"] += 1 if holder.pop("row_error", False) else 0
                    summary[outcome] = summary.get(outcome, 0) + 1
                    if outcome == HALTED:
                        break
        finally:
            qb = holder.get("qbit")
            if qb is not None:
                qb.logout()
            state.set_meta(META_BACKOFF, {"until": client.backoff.until, "failures": client.backoff.failures})
            record_session_outcome(state, client)
        summary["seconds"] = round(time.time() - started, 1)
        state.set_meta(META_LAST_CYCLE, summary)
        if summary["error"]:
            state.set_meta(META_LAST_ERROR, {"at": time.time(), "message": summary["error"]})
            log.warning("wishlist watcher: %s", summary["error"])
        self.next_at = time.time() + watch_interval_min() * 60
        skipped = summary["skipped_budget"]
        log.info(
            "wishlist watcher: %s cycle%s - %d searched, %d sent to %s, %d adopted (already in it), "
            "%d auto-retried (parked over %gh), %d would be sent (dry run), %d not found, %d refused%s, "
            "%d error(s), %d now in the library",
            trigger, " [dry run]" if summary["watcher_dry_run"] else "", summary["searched"], summary["sent"],
            client_label(), summary["adopted"],
            summary["auto_retried"], AUTO_RETRY_S / 3600,
            summary["would_send"], summary["not_found"], summary["refused"],
            ", %d skipped for the wedge budget" % skipped if skipped else "", summary["errors"], summary["resolved"],
        )
        return summary

    def _auto_retry(self, state, dry_run: bool) -> int:
        """Put parked rows whose last check is older than AUTO_RETRY_S back to "wanted" (misses 0, so the
        ladder starts afresh): at most AUTO_RETRY_MAX per cycle, the longest-parked first; the rest wait
        for the next cycle. A dry run counts them and changes nothing. A row that changed since it was
        read (a click, a library match) is left as it is. Returns how many rows moved (would move)."""
        moved = 0
        hours = f"{AUTO_RETRY_S / 3600:g}"
        note = f"auto-retry (checked again after {hours}h)"
        for row in state.wishlist_parked_before(time.time() - AUTO_RETRY_S, AUTO_RETRY_MAX):
            if dry_run:
                moved += 1
                log.info("wishlist watcher: [dry run] %s (%s) is %s - would auto-retry (parked over %sh)",
                         row["asin"], row["title"], row["status"], hours)
            elif state.wishlist_set_status(row["asin"], WISHLIST_WANTED, expect=row["status"], note=note):
                moved += 1
                log.info("wishlist watcher: %s (%s) was %s - auto-retry, searched again after %sh",
                         row["asin"], row["title"], row["status"], hours)
        return moved

    def _repair_authors(self, state) -> int:
        """Rows stored without an author get the catalogue's before they are searched (a query with no
        author is the weak one). Catalogue only - never the tracker; a book the catalogue cannot answer is
        left as it is and not asked about again for AUTHOR_RETRY_S. Returns how many rows were filled."""
        from . import discover

        now = time.time()
        skip = {a for a, at in self._author_asked.items() if now - at < AUTHOR_RETRY_S}
        asked: list[str] = []
        try:
            filled = discover.repair_authors(state, limit=AUTHOR_REPAIR_MAX, skip=skip, asked=asked)
        except Exception:  # noqa: BLE001 - a repair problem must never stop the search
            log.exception("wishlist watcher: author repair failed")
            return 0
        for asin in asked:
            self._author_asked[asin] = now  # a row that was filled has an author and is never asked again
        return len(filled)

    def _confirm_hours(self, state) -> int:
        """A row whose runtime is of unknown origin is checked against the catalogue before it is searched:
        a runtime the catalogue gives too is marked ``catalog`` and becomes evidence; any other stays
        ``unknown``, which no gate reads. Catalogue only; a row is not asked about again for
        AUTHOR_RETRY_S. Returns how many rows were confirmed."""
        from . import discover

        now = time.time()
        skip = {a for a, at in self._hours_asked.items() if now - at < AUTHOR_RETRY_S}
        asked: list[str] = []
        try:
            done = discover.confirm_hours(state, limit=AUTHOR_REPAIR_MAX, skip=skip, asked=asked)
        except Exception:  # noqa: BLE001 - a confirmation problem must never stop the search
            log.exception("wishlist watcher: runtime confirmation failed")
            return 0
        for asin in asked:
            self._hours_asked[asin] = now
        return len(done)

    def _holding(self, summary: dict) -> bool:
        """True when WATCH_MAX_INCOMPLETE torrents of the category are still below DONE_PROGRESS: the
        cycle then searches and adds nothing (one log line). A dry run adds nothing anyway, 0 turns
        the check off, and a qBittorrent failure is logged once and the cycle goes on as before."""
        limit = watch_max_incomplete()
        if limit <= 0 or summary.get("watcher_dry_run"):
            return False
        client = make_client()
        try:
            count = client.incomplete(qbit_category(), DONE_PROGRESS)
        except ClientError as exc:
            log.warning("wishlist watcher: could not count incomplete torrents in %s (%s) - no limit applied this cycle",
                        client_label(), exc)
            return False
        finally:
            client.logout()
        if count < limit:
            return False
        summary["held"] = count
        log.info("wishlist watcher: %d torrent(s) in category %r still incomplete, limit %d - holding this cycle, nothing added",
                 count, qbit_category(), limit)
        return True

    def _budget(self, state, holder: dict) -> Budget:
        """The account budget for this cycle: one qBittorrent read plus the ledger. A qBittorrent that
        cannot be read marks the budget unknown (no credit is spent; rows that need none go on)."""
        spends = state.wedge_spend_times_since(time.time() - CREDIT_WINDOW_S)
        spent_day = len(spends)  # the same rows wedges_spent_since counts, read once
        hashes = set(state.wishlist_snatch_hashes())
        client = make_client()
        try:
            # 2026-12-27-core-9: every category, not qbit_category(). A recorded hash still counts after
            # the category setting changes or when it was adopted from another category; only the
            # incomplete-download limit (_holding) is about the configured category.
            snatches = client.snatch_state(None)
        except Exception as exc:  # noqa: BLE001 - whatever went wrong, the budget cannot be trusted
            log.warning("wishlist watcher: could not read snatch state from %s (%s) - no freeleech "
                        "credit will be spent this cycle", client_label(), exc)
            return Budget(spent_day=spent_day, unknown=True, spends=spends)
        finally:
            try:
                client.logout()
            except Exception:  # noqa: BLE001 - best effort
                pass
        unsatisfied = sum(
            1 for h in hashes
            if h in snatches and (snatches[h][0] < 1.0 or snatches[h][1] < 1.0)
        )
        return Budget(unsatisfied=unsatisfied, spent_day=spent_day, spends=spends)

    def _unsatisfied_hold(self, summary: dict, budget: Budget) -> bool:
        """True when WATCH_MAX_UNSATISFIED snatches are still unsatisfied (progress or ratio below 1):
        nothing is searched or added this cycle. Independent of _holding()."""
        if not budget.at_limit or summary.get("watcher_dry_run"):
            return False
        summary["held_unsatisfied"] = budget.unsatisfied
        log.info("wishlist watcher: %d snatch(es) still unsatisfied, limit %d - holding this cycle, nothing added",
                 budget.unsatisfied, watch_max_unsatisfied())
        return True

    @staticmethod
    def _ask_for_scan(asin: str, title: str) -> None:
        """A download just finished: ask for the next pass instead of waiting out the scan interval.
        CONTROL.request_scan is the existing coalescing request (it only sets a flag - the daemon thread
        starts the pass, and a request during a pass leaves exactly one more pending). Fire-and-forget: a
        failure here is logged and never ends the cycle."""
        try:
            CONTROL.request_scan()
            log.info("wishlist watcher: %s (%s) finished - scan requested", asin, title)
        except Exception:  # noqa: BLE001 - a scan request must never end the watcher cycle
            log.exception("wishlist watcher: could not request a scan for %s", asin)

    def _mark_downloaded(self, state, dry_run: bool = False, summary: dict | None = None) -> int:
        """After the search phase: ``downloading`` rows whose torrent is finished become
        ``downloaded``. Read-only against qBittorrent; one request for the whole batch. A
        qBittorrent failure is logged once and every row is left as it is.

        Each row that moves asks for a scan once. Only the transition does: a torrent that is already
        complete on a later cycle is no longer ``downloading``, so it is not read again. A watcher dry
        run moves rows exactly as before and asks for nothing.

        2026-12-22-core-15: a ``downloading`` row with no hash at all can never be followed; once the
        client has answered (a login when no row has a hash) it becomes a review-held "error" with
        UNTRACKABLE_NOTE instead of reading "downloading" forever. A client failure moves nothing."""
        downloading = [r for r in state.wishlist_all() if r["status"] == WISHLIST_DOWNLOADING]
        rows = [r for r in downloading if (r.get("torrent_hash") or "").strip()]
        hashless = [r for r in downloading if not (r.get("torrent_hash") or "").strip()]
        if not rows:
            self._missing_seen.clear()
        if not downloading:
            return 0
        client = make_client()
        try:
            if rows:
                progress, names = _progress_and_names(client, [r["torrent_hash"] for r in rows])
            else:
                client.login()
                progress, names = {}, {}
        except ClientError as exc:
            log.warning("wishlist watcher: could not read download progress from %s (%s) - rows left as they are",
                        client_label(), exc)
            return 0
        finally:
            client.logout()
        moved = 0
        untrackable = self._mark_untrackable(state, hashless)
        if summary is not None and hashless:
            summary["untrackable"] = untrackable
        missing = self._mark_missing(state, rows, progress)
        if summary is not None:
            summary["missing"] = missing
        for row in rows:
            digest = row["torrent_hash"].strip().lower()
            done = progress.get(digest)
            # AB-WISHLIST-HELD: the download's on-disk name goes onto the row with the move, so
            # resolve_library can find its ingest unit after a re-pin (None = not recorded, left as is)
            if done is not None and done >= DONE_PROGRESS and state.wishlist_set_status(
                row["asin"], WISHLIST_DOWNLOADED, expect=WISHLIST_DOWNLOADING, note=DOWNLOADED_NOTE,
                download_name=names.get(digest),
            ):
                moved += 1
                log.info("wishlist watcher: %s (%s) finished downloading", row["asin"], row["title"])
                if not dry_run:
                    self._ask_for_scan(row["asin"], row["title"])
        return moved

    @staticmethod
    def _mark_untrackable(state, rows: list[dict]) -> int:
        """2026-12-22-core-15: ``downloading`` rows with no torrent hash -> "error", held for review."""
        moved = 0
        for row in rows:
            what = f"tracker torrent #{row.get('tracker_tid') or '?'} was handed to {client_label()}"
            note = UNTRACKABLE_NOTE.format(what=what, client=client_label())
            if state.wishlist_set_status(row["asin"], WISHLIST_ERROR, expect=WISHLIST_DOWNLOADING, note=note,
                                         checked=True, review=True):
                moved += 1
                log.warning("wishlist watcher: %s (%s) - %s", row["asin"], row["title"], note)
        return moved

    def _mark_missing(self, state, rows: list[dict], progress: dict[str, float]) -> int:
        """2026-12-20-core-14: ``downloading`` rows whose torrent a SUCCESSFUL client read did not list.
        One such read only remembers it (a client still loading its torrents after a restart answers
        with a short list); the next successful read that still does not list it moves the row to
        "error" with MISSING_NOTE - an ordinary error row, so Retry (or the auto-retry) searches again.
        A failed read never gets here. Returns how many rows moved."""
        now = time.time()
        live = {(r["asin"], r["torrent_hash"].strip().lower()) for r in rows}
        for key in [k for k in self._missing_seen if k not in live]:
            del self._missing_seen[key]  # the row moved on, or now carries another hash
        moved = 0
        for asin, digest in sorted(live):
            if digest in progress:
                self._missing_seen.pop((asin, digest), None)
                continue
            first = self._missing_seen.get((asin, digest))
            if first is None:
                self._missing_seen[(asin, digest)] = now
                log.info("wishlist watcher: %s - torrent %s not listed by %s; checked again next cycle",
                         asin, digest, client_label())
                continue
            note = MISSING_NOTE.format(digest=digest, client=client_label(), first=_stamp(first),
                                       now=_stamp(now))
            if state.wishlist_set_status(asin, WISHLIST_ERROR, expect=WISHLIST_DOWNLOADING, note=note,
                                         checked=True):
                moved += 1
                log.warning("wishlist watcher: %s - %s", asin, note)
            self._missing_seen.pop((asin, digest), None)
        return moved

    def _egress_guard(self, state, route: TrackerRoute | None = None) -> tuple[str, str, str]:
        """(verdict, reason, observed ip), before any tracker request. Not armed = no probe at all."""
        route = route or capture_route()
        home = route.settings["tracker_home_ip"]
        expected = route.settings["tracker_expected_egress_ip"]
        proxy = route.settings["tracker_proxy"]
        try:
            route.check()
        except tracker.TrackerRouteChanged as exc:
            return "changed", str(exc), ""
        if not home and not expected:
            state.set_meta(META_EGRESS, {})
            log.info("tracker route %s: %s, IP guard off", route.id, "proxy" if proxy else "direct")
            return "off", egress.judge("", "")[1], ""
        observed, why = "", ""
        try:
            observed = egress.probe(proxy)
        except Exception as exc:  # noqa: BLE001 - whatever went wrong, the tracker stays untouched
            why = str(exc) or type(exc).__name__
        try:
            route.check()
        except tracker.TrackerRouteChanged as exc:
            return "changed", str(exc), observed
        verdict, reason = egress.judge(home, observed, expected)
        if verdict == "unknown":
            reason = f"the egress IP could not be verified ({why})"
        elif verdict == "blocked":
            reason += ". Update the allowed address in Settings, or check your VPN or tracker proxy"
        else:
            log.info("tracker egress: %s (route %s approved via %s, home %s, pinned %s)",
                     observed, route.id, "proxy" if proxy else "direct", home or "unset", expected or "unset")
        state.set_meta(META_EGRESS, {"ip": observed, "at": time.time(), "reason": reason if verdict == "unknown" else ""})
        return verdict, reason, observed

    def _ip_notice(self, state, verdict: str, observed: str, route: TrackerRoute,
                   report: dict, mode: str) -> str:
        """Report a drift or try recovery without changing the normal tracker verdict."""
        probed = observed
        rec = _ipupdate_record(state)
        now = time.time()
        transport = _recovery_transport(route, probed, report) if _mam_session(route) else None
        outcome, why, observed, source = _judge_drift(
            rec, observed, "the egress probe failed" if verdict == "unknown" else "", now, route, transport)
        if outcome == ipupdate.UPDATE:
            auto = mode == "auto"
            attempted = float(rec.get("last_attempt_at") or 0)
            if auto and source == "MAM" and now - attempted >= ipupdate.MIN_INTERVAL:
                _, result = _write_and_pin(state, probed, observed, now, "IP_UPDATER=auto", route, transport)
                return result

            suffix = ""
            if auto and source != "MAM":
                suffix = " (IP_UPDATER=auto: no MyAnonamouse session is configured, so nothing was changed automatically)"
            elif auto:
                suffix = " (IP_UPDATER=auto: the last attempt failed under an hour ago, so it is not retried yet)"
            if rec.get("notified_ip") != observed:
                log.warning(
                    "allowed-IP updater: %s. Set the tracker account's allowed IP to %s "
                    "on the tracker's website, "
                    "then press Use the current IP on Settings > Watcher%s", why, observed, suffix)
                rec["notified_ip"] = observed
                state.set_meta(META_IPUPDATE, rec)
            return why + suffix
        if outcome == ipupdate.NOOP and rec.get("notified_ip"):
            rec["notified_ip"] = ""  # back in step: a later drift is reported again
            state.set_meta(META_IPUPDATE, rec)
        return why

    def _refuse(self, state, summary: dict, reason: str) -> dict:
        """Keep the refusal and any recovery attempt visible as separate outcomes."""
        summary["error"] = reason
        summary["normal_tracker_blocked"] = True
        summary["seconds"] = round(time.time() - summary["at"], 1)
        state.set_meta(META_LAST_CYCLE, summary)
        state.set_meta(META_LAST_ERROR, {"at": time.time(), "message": reason})
        log.error("wishlist watcher: egress guard (%s) blocked tracker searches and downloads. "
                  "%s. Recovery %s - %s",
                  summary["egress_guard"], reason,
                  "attempted" if summary["updater_attempted"] else "skipped", summary["updater_result"])
        self.next_at = time.time() + watch_interval_min() * 60
        return summary

    def _qbit(self, holder: dict) -> DownloadClient:
        """The download client (qBittorrent by default), logged in once per cycle - before the first
        tracker download."""
        if "qbit" not in holder:
            holder["handoff_client"] = self._handoff_client_key()
            client = make_client()
            try:
                client.login()
            except ClientError as exc:
                raise _QbitDown(f"{client_label()} is not available ({exc}) - nothing downloaded") from None
            holder["qbit"] = client
        return holder["qbit"]

    @staticmethod
    def _not_found(state, row: dict, why: str, when: str, outcome: str = "not_found") -> str:
        """The row stays ``wanted`` with a "not found" note; after MISS_LIMIT in a row it is parked.
        ``outcome`` is the summary key it is counted under ("refused": the tracker refused a query)."""
        asin, title = row["asin"], row["title"]
        note = f"not found on the tracker (checked {when}): {why}"
        misses = state.wishlist_record_check(asin, note, miss=True)
        if misses is not None and misses >= MISS_LIMIT:
            state.wishlist_set_status(
                asin, WISHLIST_NOT_FOUND, expect=WISHLIST_WANTED, checked=True,
                note=f"not found on the tracker in {misses} searches (last checked {when}): {why}"
                     " - press Retry to search again",
            )
        log.info("wishlist watcher: %s (%s) not found on the tracker - %s", asin, title, why)
        return outcome

    def _adopt(self, state, client: tracker.TrackerClient, row: dict, pick: tracker.Torrent, why: str,
               when: str, dry_run: bool, holder: dict) -> str:
        """The only match is a torrent this account already snatched: the book is (or was) in the
        download client, so the row follows that torrent instead of reporting "not found". Nothing is
        added to the client here and no freeleech credit is considered: the .torrent is read through
        the tracker's ordinary download endpoint only to learn its info hash, which is then looked up
        in the client.

        WATCHER-RE-SNATCH: a hash the client does not know is not a dead end. A past snatch is no
        reason to refuse - the client may have been reset, pruned or replaced. When the book is in the
        library (resolve_library's own test) the row is resolved as in the library and nothing is
        added; otherwise this returns RE_ADD and _one downloads it again down its ordinary path (same
        freeleech decision, budget gate and handoff). A .torrent with no readable hash stays a miss."""
        asin = row["asin"]
        label = client_label()
        try:
            if dry_run or CONTROL.watcher_dry_run:
                raise tracker.TrackerDownloadPreview("tracker download preview is enabled")
            current = state.wishlist_get(asin)
            if not current or current["status"] != WISHLIST_WANTED:
                return "skipped"  # removed or changed by a click while this cycle ran
            qb = self._qbit(holder)
            digest = qbit.info_hash(client.download(pick.tid, False, lambda: CONTROL.watcher_dry_run,
                                                    lambda: self._halted(state)))
        except tracker.TrackerDownloadHalted:
            log.info("wishlist watcher: %s (%s) - paused or stopping; the adoption download was not sent",
                     asin, row["title"])
            return HALTED
        except tracker.TrackerDownloadPreview:
            state.wishlist_record_check(
                asin, f"dry run ({when}): would adopt the torrent already in {label}, or download "
                      f"#{pick.tid} again if {label} no longer has it - {why}", miss=False)
            log.info("wishlist watcher [dry run]: %s (%s) - would adopt an already-snatched torrent, or "
                     "re-download it if %s no longer has it: %s", asin, row["title"], label, why)
            return "would_adopt"
        except tracker.TrackerRouteChanged:
            raise
        except tracker.TrackerError as exc:
            state.wishlist_record_check(
                asin, f"already snatched, but its .torrent could not be read ({when}): {exc}", miss=False)
            raise
        if state.release_blocked(asin, pick.tid, digest):
            return self._not_found(state, row, "1 rejected release(s) skipped", when)
        name = ""
        try:
            if digest:
                found, names = _progress_and_names(qb, [digest])
                done, name = found.get(digest), names.get(digest, "")
            else:
                done = None
        except ClientError as exc:
            log.warning("wishlist watcher: %s (%s) already snatched, but %s could not be asked about it (%s)"
                        " - row left as it is", asin, row["title"], label, exc)
            state.wishlist_record_check(
                asin, f"already snatched ({when}): {label} could not be asked about it: {exc}", miss=False)
            return "skipped"
        if done is None and not digest:
            gone = f"only match(es) already snatched but not in {label} (#{pick.tid}) - skipped"
            return self._not_found(state, row, gone, when)
        if done is None:
            # 1. you have the book: never download it again - unless the row is a replacement for it
            if _owns(_library_index(state, current), current):
                note = (f"already in the library ({when}) - you snatched #{pick.tid} before and it is no "
                        f"longer in {label}; nothing downloaded")
                moved = state.wishlist_set_status(asin, WISHLIST_IN_LIBRARY, expect=WISHLIST_WANTED,
                                                  checked=True, note=note)
                log.info("wishlist watcher: %s (%s) - snatched before, not in %s, but the book is in the "
                         "library; nothing downloaded", asin, row["title"], label)
                return "resolved" if moved else "skipped"
            log.info("wishlist watcher: %s (%s) - snatched #%s before and %s no longer has it; downloading "
                     "it again", asin, row["title"], pick.tid, label)
            return RE_ADD  # 2. the ordinary download path, in _one
        asked = matching.adaptation_label(str(row.get("title") or ""), str(row.get("search_title") or ""))
        found = matching.adaptation_label(name, str(row.get("download_name") or ""))
        if found and not asked:
            # The tracker's name hid it, but the download's own folder says it: this torrent IS a
            # dramatization under a plain title, so it can never be the reading the row wants.
            note = (f"the only match (#{pick.tid} {pick.name!r}) downloads as {name!r} - {found}, and the "
                    f"wishlist title does not ask for one - no plain reading is on offer for this search. "
                    "Change the search title, or keep the dramatization on purpose")
            state.wishlist_record_check(asin, note, miss=False)
            state.wishlist_set_status(asin, WISHLIST_NOT_FOUND, expect=WISHLIST_WANTED, checked=True, note=note)
            log.info("wishlist watcher: %s (%s) - the only match downloads as %r, %s; not adopted",
                     asin, row["title"], name, found)
            return "not_found"
        if done >= DONE_PROGRESS and not _book_present(state, name):
            # Complete in the client but no book yet. Two very different cases, and telling them
            # apart is the whole point (live 2026-12-07: every finished download read as an error
            # for up to the scan interval, because this guard ran before ingest had seen it):
            #   - the files are on disk in the ingest folder and nobody removed them -> waiting for
            #     the next pass; say so and leave the row as a download
            #   - the folder was dismissed / is not there -> the book was deleted while the torrent
            #     kept seeding; adopting it would claim an arrival that never happened
            root = ingest.ingest_root()
            folder = Path(root) / name if (root and name) else None
            waiting = bool(folder and folder.exists() and not state.is_dismissed(f"ingest:{name}"))
            if waiting:
                note = (f"already downloaded in {label} ({when}) - the files are in the watch folder, "
                        f"so the next scan converts them")
                moved = state.wishlist_set_status(asin, WISHLIST_DOWNLOADING, expect=WISHLIST_WANTED,
                                                  note=note, tracker_tid=pick.tid, torrent_hash=digest,
                                                  checked=True)
                if moved and state.wishlist_set_status(
                        asin, WISHLIST_DOWNLOADED, expect=WISHLIST_DOWNLOADING,
                        note=note, download_name=name or None):
                    self._ask_for_scan(asin, row["title"])
                log.info("wishlist watcher: %s (%s) is complete in %s and its files are in %s - "
                         "waiting for the next scan", asin, row["title"], label, root)
                return "adopted" if moved else "skipped"
            note = (f"the only match (#{pick.tid} {pick.name!r}) is already complete in {label} ({when}) "
                    f"but Audiobind has no book for it - delete that torrent in {label}, then press Retry")
            state.wishlist_record_check(asin, note, miss=False)
            state.wishlist_set_status(asin, WISHLIST_NOT_FOUND, expect=WISHLIST_WANTED, checked=True,
                                      note=note)
            log.info("wishlist watcher: %s (%s) - its torrent is complete in %s but the book is not in "
                     "Audiobind; not adopted", asin, row["title"], label)
            return "not_found"
        if done < DONE_PROGRESS:
            note = f"already in {label} at {int(done * 100)}% ({when}) - adopted its existing torrent: {why}"
            moved = state.wishlist_set_status(asin, WISHLIST_DOWNLOADING, expect=WISHLIST_WANTED, note=note,
                                              tracker_tid=pick.tid, torrent_hash=digest, checked=True)
        else:
            note = f"already downloaded in {label} ({when}) - adopted its existing torrent: {why}"
            # wanted -> downloading -> downloaded: both steps are existing transitions. A crash between
            # them leaves a ``downloading`` row with its hash, which _mark_downloaded finishes next cycle.
            moved = state.wishlist_set_status(asin, WISHLIST_DOWNLOADING, expect=WISHLIST_WANTED, note=note,
                                              tracker_tid=pick.tid, torrent_hash=digest, checked=True)
            if moved and state.wishlist_set_status(
                    asin, WISHLIST_DOWNLOADED, expect=WISHLIST_DOWNLOADING, note=note,
                    download_name=name or None):
                self._ask_for_scan(asin, row["title"])
        if not moved:
            return "skipped"
        state_word = "downloaded" if done >= DONE_PROGRESS else f"in {label} at {int(done * 100)}%"
        log.info("wishlist watcher: %s (%s) already %s - adopted its existing hash",
                 asin, row["title"], state_word)
        return "adopted"

    def _one(self, state, client: tracker.TrackerClient, row: dict, dry_run: bool, holder: dict,
             budget: Budget | None = None) -> str:
        """Search one row and act on it. Returns the summary key of what happened."""
        asin, title = row["asin"], row["title"]
        holder["searched"] = True
        ladder, whys = tracker.query_ladder(row), []
        pick, why, refusals = None, "", []
        if not ladder:
            # every rung sanitised to nothing usable (only tags, only stopwords): nothing is invented to
            # satisfy the tracker, no request is made, and the row is an ordinary miss
            holder["searched"] = False
            return self._not_found(
                state, row, "no usable query - the title is only tags or stopwords once they are removed "
                f"({title!r})", _stamp())
        for query_title, query_author in ladder:
            try:
                torrents = client.search(query_title, query_author)
            except tracker.TrackerRouteChanged:
                holder["searched"] = False
                raise
            except tracker.TrackerQueryRefused as exc:
                # the tracker refused this one text, not the session: that rung is a miss and the next
                # rung, then the next row, go on. Auth, backoff, route and network errors still propagate.
                refusals.append(str(exc))
                continue
            blocked = set()
            for release in state.blocked_releases(asin):
                for prefix, field in (("tid:", "tracker_tid"), ("hash:", "torrent_hash")):
                    if token := release[field]:
                        blocked.update((token, prefix + token))
            candidates = []
            pick, why = tracker.select_candidate(
                row, torrents, vip=bool(_setting("tracker_vip")), can_spend=client.can_spend,
                adopt_snatched=True, blocked=blocked, candidates=candidates)
            if torrents:
                state.wishlist_candidates_put(asin, candidates)
            if pick is not None:
                break  # the first rung that yields an acceptable candidate ends the ladder
            whys.append(why)
        else:
            why = tracker.ladder_miss(ladder, whys + refusals)
            if refusals and refusals[0] not in why:
                why = f"{why}; {refusals[0]}"  # a refusal is always named, whatever else the ladder said
        when = _stamp()
        if pick is None:
            return self._not_found(state, row, why, when, "refused" if refusals else "not_found")
        if pick.snatched:
            outcome = self._adopt(state, client, row, pick, why, when, dry_run, holder)
            if outcome != RE_ADD:
                return outcome
            why = (f"you snatched #{pick.tid} before and it is no longer in {client_label()}, so it was "
                   f"downloaded again - {why}")

        use_credit, credit_why = tracker.freeleech_decision(pick.raw, client.can_spend)
        decision = f"{why}; {credit_why}"
        # only a torrent that would cost a credit consults the budget; one that is already free never does
        allowed, refusal = (budget or Budget()).may_spend() if use_credit else (True, "")

        def would_send() -> str:
            if not allowed:
                state.wishlist_record_check(asin, f"dry run ({when}): would NOT spend a credit - {refusal}", miss=False)
                log.info("wishlist watcher [dry run]: %s (%s) - would not spend a credit: %s", asin, title, refusal)
                return "skipped_budget"
            state.wishlist_record_check(asin, f"dry run ({when}): would download {decision}", miss=False)
            log.info("wishlist watcher [dry run]: %s (%s) - would download %s%s", asin, title, decision,
                     " (would spend 1 wedge)" if use_credit else "")
            return "would_send"

        if dry_run or CONTROL.watcher_dry_run:
            return would_send()
        if not allowed:
            state.wishlist_record_check(asin, f"not downloaded ({when}): {refusal}", miss=False)
            log.info("wishlist watcher: %s (%s) - no credit spent: %s", asin, title, refusal)
            return "skipped_budget"

        current = state.wishlist_get(asin)
        if not current or current["status"] != WISHLIST_WANTED:
            return "skipped"  # removed or changed by a click while this cycle ran
        qb = self._qbit(holder)  # before the download: a dead qBittorrent costs no freeleech credit
        filename, category = f"tracker-{pick.tid}.torrent", qbit_category()
        intent = {"tid": pick.tid, "use_credit": use_credit, "client": holder["handoff_client"]}
        if not state.begin_tracker_handoff(asin, intent):
            return "skipped"
        log.info("wishlist watcher: %s (%s) - downloading %s", asin, title, decision)
        sent_before = getattr(client, "requests", None)
        try:
            torrent = client.download(pick.tid, use_credit, lambda: CONTROL.watcher_dry_run,
                                      lambda: self._halted(state))
        except tracker.TrackerDownloadHalted:
            state.settle_tracker_handoff(asin, None)  # never sent: no credit, the row stays wanted
            log.info("wishlist watcher: %s (%s) - paused or stopping; the download was not sent", asin, title)
            return HALTED
        except tracker.TrackerDownloadPreview:
            state.settle_tracker_handoff(asin, None)
            return would_send()
        except tracker.TrackerRouteChanged:
            state.settle_tracker_handoff(asin, None)
            raise
        except tracker.TrackerError as exc:
            # 2026-12-20-core-5: once the request has left the process (a timeout, an error answer, a
            # body that is not a torrent) nobody knows whether the tracker took the credit. Count it
            # and hold the row for the owner; auto-retry would otherwise spend a second one.
            sent = sent_before is None or getattr(client, "requests", sent_before + 1) != sent_before
            uncertain = use_credit and sent
            if uncertain:
                why = ("Review before retrying: a freeleech credit may have been spent, so it is counted "
                       "against the wedge budget and this book is not retried on its own.")
            elif use_credit:
                why = "The request was never sent, so no freeleech credit was spent."
            else:
                why = "No freeleech credit was requested."
            state.settle_tracker_handoff(
                asin, WISHLIST_ERROR,
                f"Download of tracker torrent #{pick.tid} failed ({when}): {exc}. {why}",
                uncertain=uncertain,
            )
            if uncertain and budget is not None:
                budget.spent_cycle += 1
            holder["row_error"] = True
            raise
        intent.update(hash=qbit.info_hash(torrent), filename=filename, category=category,
                      spent_at=time.time() if use_credit else 0)
        state.prepare_tracker_add(asin, intent)
        if use_credit and budget is not None:
            budget.spent_cycle += 1
            budget.spent_day += 1  # the day cap and reserve must see this cycle's spends too
            budget.spends.append(intent["spent_at"])
        if state.release_blocked(asin, pick.tid, intent["hash"]):
            state.settle_tracker_handoff(asin, None)
            return self._not_found(state, row, "1 rejected release(s) skipped", when)
        try:
            digest = qb.add_torrent(torrent, filename, category)
        except ClientError as exc:
            digest = intent["hash"]
            if not digest:
                # 2026-12-27-core-5: no hash to ask the client about, so whether it took the torrent is
                # unknown - never "not present", which would make the row eligible for automatic retry
                present = None
            else:
                try:
                    present = digest in qb.progress([digest])
                except ClientError:
                    present = None  # 2026-12-20-core-5: unknown - it may be in the client after all
            if not present:
                state.settle_tracker_handoff(
                    asin, WISHLIST_ERROR,
                    f"Fetched tracker torrent #{pick.tid} ({credit_why}) but "
                    f"{client_label()} did not take it ({when}): {exc}. "
                    "Review the download client before retrying."
                    + (" The book is not retried on its own." if present is None or use_credit else ""),
                    uncertain=present is None,
                )
                holder["row_error"] = True
                raise _QbitDown(f"{client_label()} did not take a torrent ({exc})") from None
        if not (digest or intent["hash"]):
            # 2026-12-22-core-15: taken, but untrackable. uncertain=True only holds the row for review
            # here: a credit asked for is already on the ledger (spent_at), so nothing is counted twice.
            note = UNTRACKABLE_NOTE.format(
                what=f"sent tracker torrent #{pick.tid} to {client_label()} {when} ({decision})",
                client=client_label())
            state.settle_tracker_handoff(asin, WISHLIST_ERROR, note, uncertain=True)
            holder["row_error"] = True
            log.warning("wishlist watcher: %s (%s) - %s", asin, title, note)
            return "sent"
        state.settle_tracker_handoff(
            asin, WISHLIST_DOWNLOADING, f"sent to {client_label()} {when}: {decision}",
            digest or intent["hash"],
        )
        log.info("wishlist watcher: %s (%s) sent to %s (hash %s)", asin, title, client_label(), digest or "unknown")
        return "sent"

    # ------------------------------------------------------------------ status
    @staticmethod
    def wedge_status(state) -> dict:
        """The wedge line's facts: ledger only, no network."""
        per_day = wedge_per_day()
        now = time.time()
        spends = state.wedge_spend_times_since(now - CREDIT_WINDOW_S)
        spent = len(spends)
        cap = credit_cap()
        return {
            "can_spend": bool(_setting("tracker_freeleech_param")),
            "spent_day": spent,
            "per_day": per_day,
            "left": max(0, per_day - spent) if per_day else None,
            # 2026-12-25-ux-11: what can be spent now once the reserve is kept, and when the rolling
            # window next frees a credit (None: one can be spent now, no cap, or the reserve takes it all)
            "spendable": None if cap is None else max(0, cap - spent),
            "next_at": next_credit_at(spends, cap, now),
            "reserve_blocks": cap == 0,
            "reserve": wedge_reserve(),
            "per_cycle": wedge_per_cycle(),
            "max_unsatisfied": watch_max_unsatisfied(),
        }

    def status(self, state) -> dict:
        """What the Settings page and GET /api/watcher show. Never a secret."""
        reason = disabled_reason()
        paused = self.paused(state)
        # Read busy before the stored summary. If a cycle ends between these reads,
        # the caller polls once more instead of mistaking an older summary for its result.
        busy = self.busy
        last = state.get_meta(META_LAST_CYCLE) or {}
        error = state.get_meta(META_LAST_ERROR) or {}
        backoff = self._client.backoff.remaining() if self._client is not None else 0.0
        if not backoff:
            saved = state.get_meta(META_BACKOFF) or {}
            until = float(saved.get("until") or 0) if isinstance(saved, dict) else 0.0
            backoff = max(0.0, until - time.time())
        home = _setting("tracker_home_ip")
        expected = _setting("tracker_expected_egress_ip")
        armed = bool(home or expected)
        rec = state.get_meta(META_EGRESS) or {}
        rec = rec if isinstance(rec, dict) else {}
        seen = str(rec.get("ip") or "")
        if not armed:
            guard, guard_reason = "off", egress.judge("", "")[1]
        elif seen:
            guard, guard_reason = egress.judge(home, seen, expected)
        else:
            guard, guard_reason = "unknown", str(rec.get("reason") or "not checked yet")
        extra = {}
        if ip_updater_mode() != "off":  # off: the answer is exactly what it was before the updater
            upd = _ipupdate_record(state)
            outcome, why = ipupdate.decide(seen, expected, home, upd.get("last_updated_at"), time.time(),
                                           probe_error="" if seen else str(rec.get("reason") or "not checked yet"))
            extra["ip_updater"] = {
                "mode": ip_updater_mode(),
                "can_write": bool(_mam_session()),  # a MAM session: the button and auto write to MAM
                "last_result": dict(upd.get("last_result") or {}),
                "decision": outcome,
                "reason": why,
                "last_updated_at": upd.get("last_updated_at"),
                "last_old": str(upd.get("old") or ""),
                "last_new": str(upd.get("new") or ""),
            }
        return {
            **extra,
            "session_state": session_state(state),
            "egress_ip": seen if armed else "",
            "egress_checked_at": rec.get("at") if armed else None,
            "egress_guard": guard,
            "egress_reason": guard_reason,
            "egress_home_ip": home,
            "egress_expected": expected,
            "configured": configured(),
            "missing": missing_settings(),
            "tracker_host": tracker_host(),
            "enabled": not reason,
            "reason": reason,
            "running": self.alive,
            "paused": paused,
            "watcher_dry_run": CONTROL.watcher_dry_run,
            "busy": busy,
            "interval_min": watch_interval_min(),
            "max_per_cycle": watch_max_per_cycle(),
            "qbit_url": qbit_url(),
            "qbit_category": qbit_category(),
            "max_incomplete": watch_max_incomplete(),
            "wedges": self.wedge_status(state),
            "qbit_credentials": bool(_setting("qbit_user") and _setting("qbit_pass")),
            "download_client": client_kind(),
            "client_label": client_label(),
            "client_url": client_url(),
            "last_cycle": last if isinstance(last, dict) else {},
            "next_cycle_at": self.next_at if self.alive and not paused else None,
            "last_error": error if isinstance(error, dict) else {},
            "backoff_seconds": round(backoff),
            "counts": state.wishlist_status_counts(),
        }


WATCHER = Watcher()

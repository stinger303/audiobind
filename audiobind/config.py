"""Runtime configuration, entirely from environment variables."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .util import strip_url_login


TRUTHY = {"1", "true", "yes", "on"}
DEFAULT_ALLOWED_HOSTS = "localhost,127.0.0.1"


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


#: Deprecated names of settings that were renamed in 0.19.0-dev7. An old variable that is set
#: while its new name is empty is still honoured (one startup log line each, never the value);
#: the new name always wins when both are set.
DEPRECATED_ENV = {
    "MAM_ID": "TRACKER_SESSION",
    "MAM_VIP": "TRACKER_VIP",
    "MAM_PROXY": "TRACKER_PROXY",
    "MAM_USER_AGENT": "TRACKER_USER_AGENT",
    "MAM_HOME_WAN_IP": "TRACKER_HOME_IP",
    "MAM_EXPECTED_EGRESS_IP": "TRACKER_EXPECTED_EGRESS_IP",
}
_NEW_TO_OLD = {new: old for old, new in DEPRECATED_ENV.items()}


def _resolve(new: str, honoured: list, ignored: list) -> tuple[str, str]:
    """(value, the variable it came from) for ``new``: the new name when it is set, else its
    deprecated alias. The alias use is recorded in ``honoured`` / ``ignored`` (names only)."""
    value = _env(new, "")
    old = _NEW_TO_OLD.get(new, "")
    old_value = _env(old, "") if old else ""
    if value:
        if old_value:
            ignored.append((old, new))
        return value, new
    if old_value:
        honoured.append((old, new))
        return old_value, old
    return "", new


def _proxy_value(raw: str, name: str = "TRACKER_PROXY") -> str:
    """TRACKER_PROXY, checked at load: ``http://host:port`` or ``https://host:port`` (or empty =
    direct). Anything else stops the start with a message naming the variable - a typo must
    never quietly turn into a direct connection."""
    from urllib.parse import urlsplit

    raw = raw.strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
        parts.port  # noqa: B018 - raises ValueError on a bad port
        ok = (parts.scheme in ("http", "https") and bool(parts.hostname)
              and parts.path in ("", "/") and not parts.query and not parts.fragment)
    except ValueError:
        ok = False
    if not ok:
        raise RuntimeError(
            f"{name} is not valid: use http://host:port or https://host:port "
            "(SOCKS is not supported); leave it empty for no proxy"
        )
    return raw.rstrip("/")


def _ip_value(name: str, raw: str) -> str:
    """An IP address variable, checked at load ("" = unset)."""
    import ipaddress

    raw = raw.strip()
    if not raw:
        return ""
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        raise RuntimeError(f"{name} is not valid: {raw!r} is not an IPv4 or IPv6 address") from None


def default_bool(raw: str, default: bool, name: str) -> bool:
    """A true/false variable, checked at load ("" = ``default``). Anything that is neither a TRUTHY
    nor a _FALSY word stops the start with a message naming ``name``: a typo such as ``DRY_RUN=treu``
    must never quietly turn a safety switch off."""
    text = raw.strip().lower()
    if text == "":
        return default
    if text in TRUTHY:
        return True
    if text in _FALSY:
        return False
    raise RuntimeError(f"{name} is not valid: {raw.strip()!r} - use true or false "
                       "(also accepted: 1/0, yes/no, on/off)")


def _env_bool(name: str, default: bool) -> bool:
    return default_bool(_env(name, ""), default, name)


AUTO_CONVERT_MODES = ("high", "medium", "off")


def _auto_convert(raw: str) -> str:
    """AUTO_CONVERT, checked at load ("" = high). A typo such as ``off`` mistyped ``of`` stops the
    start: it must never quietly fall back to converting HIGH matches unseen."""
    text = raw.strip().lower() or "high"
    if text not in AUTO_CONVERT_MODES:
        raise RuntimeError(f"AUTO_CONVERT is not valid: {raw.strip()!r} - use one of "
                           f"{', '.join(AUTO_CONVERT_MODES)}")
    return text


def _tracker_url(raw: str) -> str:
    """TRACKER_URL, checked at load: ``http(s)://host[:port]`` with no path, query or login
    ("" = unset). A typo stops the start with a message naming the variable."""
    from urllib.parse import urlsplit

    raw = raw.strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
        parts.port  # noqa: B018 - raises ValueError on a bad port
        ok = (parts.scheme in ("http", "https") and bool(parts.hostname) and parts.username is None
              and parts.path in ("", "/") and not parts.query and not parts.fragment)
    except ValueError:
        ok = False
    if not ok:
        raise RuntimeError("TRACKER_URL is not valid: use https://host (or http://host:port), "
                           "with no path, query or login - the paths are separate settings")
    return raw.rstrip("/")


_PATH_RE = re.compile(r"^/[A-Za-z0-9._~!$&'()*+,;=:@%/\-]*$")
_NAME_RE = re.compile(r"^[A-Za-z0-9_.\-\[\]]+$")
_COOKIE_VALUE_RE = re.compile(r"^[\x21-\x7e]+$")


def _tracker_path(name: str, raw: str) -> str:
    """A URL path setting: starts with ``/``, no query, no fragment, no spaces ("" = unset)."""
    raw = raw.strip()
    if raw and (not _PATH_RE.match(raw) or raw.startswith("//")):
        raise RuntimeError(f"{name} is not valid: use a path that starts with / (no query string), e.g. /search")
    return raw


def _abt_url(raw: str) -> str:
    try:
        return _tracker_url(raw)
    except RuntimeError as exc:
        raise RuntimeError(str(exc).replace("TRACKER_URL", "ABT_URL")) from None


def _abt_key(raw: str) -> str:
    value = raw.strip()
    if len(value) > 4096 or not all(c.isprintable() and not c.isspace() for c in value):
        raise RuntimeError("ABT_APIKEY is not valid: use a single value without spaces")
    return value


def _abt_path(raw: str) -> str:
    path = raw.strip() or "/download.php"
    sample = path.replace("{id}", "1").replace("{apikey}", "key")
    if sample.startswith("//") or not _PATH_RE.fullmatch(sample.replace("?", "&")):
        raise RuntimeError("ABT_DOWNLOAD_PATH must start with / and use only {id} and {apikey} placeholders")
    return path


def _tracker_name(name: str, raw: str, allow_value: bool = False) -> str:
    """A parameter / cookie name setting ("" = unset); ``allow_value`` also accepts ``name=value``."""
    raw = raw.strip()
    head, sep, tail = raw.partition("=") if allow_value else (raw, "", "")
    if raw and (not _NAME_RE.match(head) or (sep and not re.match(r"^[A-Za-z0-9_.\-]*$", tail))):
        raise RuntimeError(f"{name} is not valid: use letters, digits and _ . - [ ] only")
    return raw


def _tracker_method(raw: str) -> str:
    raw = raw.strip().upper() or "POST"
    if raw not in ("POST", "GET"):
        raise RuntimeError("TRACKER_SEARCH_METHOD is not valid: use POST or GET")
    return raw


def _tracker_encoding(raw: str) -> str:
    raw = raw.strip().lower() or "json"
    if raw not in ("json", "form"):
        raise RuntimeError("TRACKER_SEARCH_ENCODING is not valid: use json or form")
    return raw


def _tracker_session(raw: str) -> str:
    """The session cookie's value: printable characters without ``;`` (a header cannot carry
    more). The value is never echoed in the error."""
    raw = raw.strip()
    if raw and (not _COOKIE_VALUE_RE.match(raw) or ";" in raw):
        raise RuntimeError("TRACKER_SESSION is not valid: it must be a single cookie value "
                           "(no spaces, semicolons or control characters)")
    return raw


def _tracker_body(raw: str) -> str:
    """TRACKER_SEARCH_BODY, checked at load: a JSON object (placeholders live inside its strings)."""
    raw = str(raw or "").strip()
    if not raw:
        return ""
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise RuntimeError("TRACKER_SEARCH_BODY is not valid: it must be a JSON object, "
                           'e.g. {"q": "{{title}} {{author}}"}') from None
    if not isinstance(parsed, dict):
        raise RuntimeError("TRACKER_SEARCH_BODY is not valid: it must be a JSON object")
    return raw


#: DOWNLOAD_CLIENT's values -> the program's name as people know it
DOWNLOAD_CLIENTS = {"qbittorrent": "qBittorrent", "deluge": "Deluge", "transmission": "Transmission",
                    "rtorrent": "rTorrent"}


def _download_client(raw: str) -> str:
    """DOWNLOAD_CLIENT, checked at load ("" = qbittorrent). A typo stops the start: it must never
    quietly send torrents to a different client than the one meant."""
    raw = raw.strip().lower() or "qbittorrent"
    if raw not in DOWNLOAD_CLIENTS:
        raise RuntimeError(f"DOWNLOAD_CLIENT is not valid: use one of {', '.join(DOWNLOAD_CLIENTS)}")
    return raw


IP_UPDATER_MODES = ("off", "notify", "auto")


def _ip_updater(raw: str) -> str:
    """IP_UPDATER, checked at load ("" = off). A typo stops the start, as DOWNLOAD_CLIENT does."""
    raw = raw.strip().lower() or "off"
    if raw not in IP_UPDATER_MODES:
        raise RuntimeError(f"IP_UPDATER is not valid: use one of {', '.join(IP_UPDATER_MODES)}")
    return raw


HARDCOVER_EVIDENCE_MODES = ("off", "on")
_FALSY = {"", "0", "false", "no", "off"}


def _hardcover_evidence(raw: str) -> str:
    """HARDCOVER_EVIDENCE, checked at load ("" = off). A typo stops the start, as IP_UPDATER does."""
    raw = raw.strip().lower()
    if raw in TRUTHY:
        return "on"
    if raw in _FALSY:
        return "off"
    raise RuntimeError("HARDCOVER_EVIDENCE is not valid: use on or off")


def _hardcover_token(raw: str) -> str:
    """HARDCOVER_TOKEN: one line, no spaces inside, a "Bearer " prefix dropped ("" = unset = off).
    Never echoes the value."""
    text = raw.strip()
    if text.lower() == "bearer":
        return ""
    if text.lower().startswith("bearer "):
        text = text[7:].strip()
    if len(text) > 4000 or any(ord(ch) <= 32 or ord(ch) == 127 for ch in text):
        raise RuntimeError("HARDCOVER_TOKEN is not valid: paste the token from hardcover.app/account/api")
    return text


INDEX_ENABLED_MODES = ("off", "on")
#: INDEX_MAX_AGE_DAYS: how often the community index may be refreshed (days)
INDEX_MAX_AGE_BOUNDS = (1, 30)


def _index_enabled(raw: str) -> str:
    """INDEX_ENABLED, checked at load ("" = off). A typo stops the start, as HARDCOVER_EVIDENCE does."""
    raw = raw.strip().lower()
    if raw in TRUTHY:
        return "on"
    if raw in _FALSY:
        return "off"
    raise RuntimeError("INDEX_ENABLED is not valid: use on or off")


def _index_url(raw: str) -> str:
    """INDEX_URL: blank = the default releases API; else one https address with no login in it.
    Never echoes the value. Plain http is refused (audiobind-F08): the checksum is fetched from the same
    place as the asset, so over http anyone on the path could replace both."""
    text = raw.strip()
    if not text:
        return ""
    if len(text) > 500 or any(ord(ch) <= 32 or ord(ch) == 127 for ch in text):
        raise RuntimeError("INDEX_URL is not valid: use one https:// address on one line")
    if not text.lower().startswith("https://"):
        raise RuntimeError("INDEX_URL is not valid: start with https://")
    return text


def _index_max_age_days(raw: str) -> int:
    """INDEX_MAX_AGE_DAYS: a whole number of days, 1-30 ("" = 1)."""
    text = raw.strip()
    if not text:
        return INDEX_MAX_AGE_BOUNDS[0]
    lo, hi = INDEX_MAX_AGE_BOUNDS
    try:
        value = int(text)
    except ValueError:
        value = lo - 1
    if not lo <= value <= hi:
        raise RuntimeError(f"INDEX_MAX_AGE_DAYS is not valid: use a whole number from {lo} to {hi}")
    return value


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _env_list(name: str, default: str) -> list[str]:
    """A comma-separated variable as a list of non-empty, lower-cased items."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        raw = default
    return [item.strip().lower() for item in raw.split(",") if item.strip()]


#: MAX_RUNTIME_DELTA accepted from the environment: above 0, at most 1.0 (100%), and finite
RUNTIME_DELTA_ENV_RANGE = (0.0, 1.0)
RUNTIME_DELTA_DEFAULT = 0.15


def _runtime_delta(raw: str, rejected: list) -> float:
    """MAX_RUNTIME_DELTA: a finite fraction above 0 and at most 1.0 ("" = the default).

    ``inf`` passed every runtime check, so the one guard against a wrong edition was off, and
    ``nan``/``inf`` crashed the Settings page rendering the percentage. Anything outside the range
    falls back to the default with one line in ``rejected`` - never a crash, never a wider guard."""
    text = raw.strip()
    if not text:
        return RUNTIME_DELTA_DEFAULT
    lo, hi = RUNTIME_DELTA_ENV_RANGE
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if math.isfinite(value) and lo < value <= hi:
        return value
    rejected.append(f"MAX_RUNTIME_DELTA {text!r} is not used: use a number above {lo:g} and at most "
                    f"{hi:g} (0.15 = 15%); using {RUNTIME_DELTA_DEFAULT:g}")
    return RUNTIME_DELTA_DEFAULT


def _qbit_url(raw: str) -> str:
    """QBIT_URL: http(s)://host[:port][/path], no login in it ("" = not set)."""
    from urllib.parse import urlsplit

    raw = raw.strip().rstrip("/")
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
        parts.port  # noqa: B018 - raises ValueError on a bad port
        ok = parts.scheme in ("http", "https") and bool(parts.hostname) and parts.username is None \
            and not parts.query and not parts.fragment
    except ValueError:
        ok = False
    if not ok:
        raise ValueError("qBittorrent URL: use http://host:port (or https://), with no login in it")
    return raw


def _client_url(label: str, schemes: tuple[str, ...], example: str):
    """A download client's address: one of ``schemes``, a host, no login, query or fragment ("" = unset)."""
    from urllib.parse import urlsplit

    def check(raw: str) -> str:
        raw = raw.strip().rstrip("/")
        if not raw:
            return ""
        try:
            parts = urlsplit(raw)
            port = parts.port
            ok = parts.scheme in schemes and bool(parts.hostname) and parts.username is None \
                and not parts.query and not parts.fragment and (parts.scheme != "scgi" or bool(port))
        except ValueError:
            ok = False
        if not ok:
            raise ValueError(f"{label}: use {example}, with no login in it")
        return raw

    return check


#: the download clients' URL validators, shared by Settings (WATCHER_TEXT_CHECKS) and the
#: environment at load (SEC-05)
_deluge_url = _client_url("Deluge URL", ("http", "https"), "http://deluge:8112")
_transmission_url = _client_url(
    "Transmission URL", ("http", "https"), "http://transmission:9091/transmission/rpc")
_rtorrent_url = _client_url(
    "rTorrent URL", ("scgi", "http", "https"), "scgi://rtorrent:5000 or http://rutorrent/RPC2")
#: 2026-12-24-support-7: the Audiobookshelf address's shape - a host, no login, query or fragment (the
#: API token is its own field). One check for ABS_URL, a saved value and the Test button (_abs_url).
_abs_url_shape = _client_url("Audiobookshelf URL", ("http", "https"), "http://192.168.1.10:13378")


def _env_url(name: str, check, rejected: list) -> str:
    """SEC-05: a client URL variable through the same validator as Settings. An invalid one is
    not used ("" instead) and leaves one line for the startup log: the variable and why, never
    the value (SEC-05b: redacting a malformed value is a guess that can keep part of a login)."""
    raw = _env(name, "")
    try:
        return check(raw)
    except ValueError as exc:
        rejected.append(f"{name} is not used: {exc}")
        return ""


def _fallback_roots(raw: str, rejected: list) -> tuple[Path, ...]:
    """ADOPT-ROOTS: OUTPUT_FALLBACK_ROOTS, comma-separated folders books were published to before
    (blank entries ignored, "" = none = adoption off). An entry that is not an existing directory
    this process can read is dropped with one line in ``rejected`` naming it and why - never a
    crash, and never a guess at another folder."""
    roots: list[Path] = []
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        path = Path(item)
        if not path.is_absolute():
            reason = "it is not an absolute path"
        elif not path.is_dir():
            reason = "it is not an existing directory"
        elif not os.access(path, os.R_OK | os.X_OK):
            reason = "this process cannot read it"
        else:
            if path not in roots:
                roots.append(path)
            continue
        rejected.append(f"OUTPUT_FALLBACK_ROOTS entry {item} is not used: {reason}")
    return tuple(roots)


@dataclass
class Config:
    library_root: Path = Path("/library")
    output_root: Path = Path("/output")
    #: ADOPT-ROOTS: output folders this install no longer writes to, in the order they are tried when
    #: a legacy row's file is looked for (OUTPUT_FALLBACK_ROOTS). Empty = legacy adoption is off
    output_fallback_roots: tuple[Path, ...] = ()
    backup_enabled: str = "on"
    backup_keep: int = 7
    state_dir: Path = Path("/config")
    #: rotating log file; "" = no file log (LOG_FILE unset = <state_dir>/audiobind.log)
    log_file: str = "/config/audiobind.log"
    work_dir: Path = Path("/work") if Path("/work").is_dir() else Path("/config/work")

    audio_bitrate: str = "128k"
    audio_channels: int = 2
    sample_rate: int = 44100

    #: which confidence tiers convert without asking ("high", "medium" or "off")
    auto_convert: str = "high"
    #: what each book is published as: "M4B", "MP3" or "M4B + MP3"
    output_format: str = "M4B"
    #: reject a match when the file runtime differs from the catalog by more than this. 15% not 25%:
    #: a US/UK edition pair commonly differs by 16-21%, and at 25% the only guard against writing
    #: the wrong edition passes silently (see docs/match-testing.md, brief-0220-case-hard-way.md)
    max_runtime_delta: float = 0.15

    scan_interval_min: int = 30
    trash_retention_days: int = 7
    dry_run: bool = False
    #: acquisition watcher only: search and decide, never download (independent of dry_run)
    watch_dry_run: bool = False

    web_enabled: bool = True
    web_port: int = 8080
    notify_url: str = ""
    region: str = "us"
    nice: int = 10
    #: host-side paths shown in the UI when the container paths are meaningless to the user
    host_library: str = ""
    host_output: str = ""
    #: read-only folder of finished torrent downloads (still seeding). Each direct child folder
    #: is a candidate book. Empty = the ingest feature is off. A plain string, never a Path:
    #: Path("") is ".", which would quietly turn "off" into "the current directory"
    ingest_dir: str = ""

    #: Host names (or IPs) the web UI answers to; any other Host header gets a 403. This is
    #: the DNS-rebinding defence: a hostile page can point its own domain at this server,
    #: but the browser still sends that domain as Host. A port in an entry is ignored.
    #: While ALLOWED_HOSTS is unset the guard (web.py) also accepts a literal private/local IP
    #: (a literal IP cannot be rebound); the default below is kept as-is so that is not implicit.
    allowed_hosts: list[str] = field(default_factory=lambda: ["localhost", "127.0.0.1"])
    #: True when ALLOWED_HOSTS was set explicitly (unset: this machine plus private LAN IPs; set: exactly the list)
    allowed_hosts_set: bool = False
    #: honour X-Forwarded-Host (only behind a reverse proxy you control)
    trusted_proxy: bool = False
    #: the peer addresses (IPs or CIDRs) whose X-Forwarded-* headers are believed. TRUSTED_PROXY
    #: alone is not enough: with this empty no peer is trusted
    trusted_proxy_ips: list[str] = field(default_factory=list)
    #: concurrent web connections served at once; more get a 503 and are closed
    max_connections: int = 64
    #: number of manual book actions allowed at once (MANUAL_WORKERS: the startup default; a value saved
    #: on the Settings page, "Books converting at once", wins)
    manual_workers: int = 2
    #: QUEUE-DEPTH: manual actions that may wait for a free slot; more are refused. No env variable: the
    #: Settings page's "Waiting list size" is the one place it is changed
    manual_queue_max: int = 100
    #: deprecated shared secret for the web UI and API: only signs in while no account exists
    #: in the state DB (and skips first-run /setup); the account takes precedence once created
    auth_token: str = ""

    #: Phase 3 wishlist watcher (acquisition from a private tracker). Every tracker setting is
    #: optional and empty by default; the watcher is off until the URL, both paths, the cookie's
    #: name and the session are set. The session cookie and the qBittorrent password are secrets -
    #: they are kept out of repr() so a log line or traceback can never print them.
    abt_enabled: bool = False
    abt_url: str = "https://usefultrash.net"
    abt_apikey: str = field(default="", repr=False)
    abt_download_path: str = "/download.php"
    tracker_url: str = ""
    tracker_search_path: str = ""
    tracker_search_method: str = "POST"
    #: the search request's JSON document with {{title}} / {{author}} / {{category}} placeholders.
    #: No default: the watcher is off until it is set. ``tracker_search_category`` is the value
    #: {{category}} stands for (empty = every member that is only {{category}} is left out).
    tracker_search_body: str = ""
    #: how a POST sends that document: ``json`` (a JSON body) or ``form`` (urlencoded key=value pairs)
    tracker_search_encoding: str = "json"
    tracker_search_category: str = ""
    tracker_download_path: str = ""
    tracker_download_param: str = "tid"
    #: the query parameter that spends a freeleech credit; empty = the client never sends one
    tracker_freeleech_param: str = ""
    tracker_cookie_name: str = ""
    tracker_session: str = field(default="", repr=False)
    watch_interval_min: int = 60
    watch_max_per_cycle: int = 5
    #: no torrent is added in a cycle while this many in ``qbit_category`` are still downloading (0 = off)
    watch_max_incomplete: int = 10
    #: account-protection budgets (0 = no limit; reserve 0 = none). Set by the operator, never inferred
    wedge_reserve: int = 1
    wedge_per_cycle: int = 1
    wedge_per_day: int = 3
    watch_max_unsatisfied: int = 0
    #: no default: only the address the owner opens qBittorrent's WebUI with can work
    qbit_url: str = ""
    #: the qBittorrent category torrents are added to (its save path is the ingest folder)
    qbit_category: str = "audiobooks"
    qbit_user: str = ""
    qbit_pass: str = field(default="", repr=False)
    #: Audiobookshelf's own address and an API token, so a fresh publish can be announced to it
    abs_url: str = ""
    abs_token: str = field(default="", repr=False)
    #: which download client the watcher hands torrents to (DOWNLOAD_CLIENT). The default keeps every
    #: existing install on qBittorrent; the category above (QBIT_CATEGORY) is used by every client -
    #: as Deluge's label, Transmission's label or rTorrent's custom1. The other clients' settings are
    #: empty by default and read only when their client is the one selected.
    download_client: str = "qbittorrent"
    deluge_url: str = ""
    deluge_pass: str = field(default="", repr=False)
    transmission_url: str = ""
    transmission_user: str = ""
    transmission_pass: str = field(default="", repr=False)
    rtorrent_url: str = ""
    rtorrent_user: str = ""
    rtorrent_pass: str = field(default="", repr=False)
    #: how tracker requests leave the container. ``tracker_user_agent`` "" = ``audiobind/<version>``,
    #: "none" = no User-Agent at all; ``tracker_proxy`` "" = direct (it may hold credentials, so never in repr());
    #: ``tracker_home_ip`` set = the egress guard is armed and refuses to run from that IP.
    tracker_user_agent: str = ""
    tracker_proxy: str = field(default="", repr=False)
    tracker_home_ip: str = ""
    #: optional allowlist: set = the tracker must see exactly this address, or the watcher refuses
    #: to contact it. "" = this check is off. Also editable in Settings > Watcher.
    tracker_expected_egress_ip: str = ""
    #: whether the account holds the tracker's top membership tier (not detectable from the
    #: API): False = torrents restricted to it are skipped. Also editable in Settings > Watcher.
    tracker_vip: bool = False
    #: the allowed-IP updater (IP_UPDATER): "off" (default, exactly the behaviour before it existed),
    #: "notify" (log and show egress drift) or "auto" (no write endpoint is known, so it acts as notify)
    ip_updater: str = "off"
    #: Hardcover as an evidence-only second opinion (detail panel line, never the grade):
    #: both the token and HARDCOVER_EVIDENCE=on are needed; either missing = no request at all
    hardcover_token: str = field(default="", repr=False)
    hardcover_evidence: str = "off"
    #: AB-INDEX-RETRIEVAL: the community recording index as evidence only (a Match-tab line, never the
    #: grade). Off by default: nothing is downloaded and no file is created while it is off.
    index_enabled: str = "off"
    #: blank = the default (the index's own releases API); else the whole address to fetch from
    index_url: str = ""
    index_max_age_days: int = 1
    #: deprecated variables that were honoured / ignored at load, as (old, new) names only -
    #: the daemon logs one line each at startup
    deprecated_used: list = field(default_factory=list, repr=False)
    deprecated_ignored: list = field(default_factory=list, repr=False)
    #: SEC-05: startup log lines for client URL variables that failed validation (redacted)
    env_rejected: list = field(default_factory=list, repr=False)

    ignore_globs: list[str] = field(
        default_factory=lambda: ["@eaDir", "#recycle", "System Volume Information"]
    )

    @classmethod
    def from_env(cls) -> Config:
        honoured: list = []
        ignored: list = []
        rejected: list = []
        session, _ = _resolve("TRACKER_SESSION", honoured, ignored)
        agent, _ = _resolve("TRACKER_USER_AGENT", honoured, ignored)
        proxy, proxy_name = _resolve("TRACKER_PROXY", honoured, ignored)
        home, home_name = _resolve("TRACKER_HOME_IP", honoured, ignored)
        expected, expected_name = _resolve("TRACKER_EXPECTED_EGRESS_IP", honoured, ignored)
        vip_raw, vip_name = _resolve("TRACKER_VIP", honoured, ignored)
        return cls(
            library_root=Path(_env("LIBRARY_ROOT", "/library")),
            output_root=Path(_env("OUTPUT_ROOT", "/output")),
            output_fallback_roots=_fallback_roots(_env("OUTPUT_FALLBACK_ROOTS", ""), rejected),
            backup_enabled="off" if _env("BACKUP_ENABLED", "on").strip().lower() == "off" else "on",
            backup_keep=max(1, min(30, _env_int("BACKUP_KEEP", 7))),
            state_dir=Path(_env("STATE_DIR", "/config")),
            # unset = the default file under STATE_DIR; set but empty = file log off
            log_file=_env("LOG_FILE", str(Path(_env("STATE_DIR", "/config")) / "audiobind.log")),
            audio_bitrate=_env("AUDIO_BITRATE", "128k"),
            audio_channels=_env_int("AUDIO_CHANNELS", 2),
            sample_rate=_env_int("SAMPLE_RATE", 44100),
            auto_convert=_auto_convert(_env("AUTO_CONVERT", "")),
            output_format=_env("OUTPUT_FORMAT", "M4B").strip().upper() or "M4B",
            max_runtime_delta=_runtime_delta(_env("MAX_RUNTIME_DELTA", ""), rejected),
            scan_interval_min=max(1, _env_int("SCAN_INTERVAL_MIN", 30)),
            trash_retention_days=max(0, min(90, _env_int("TRASH_RETENTION_DAYS", 7))),
            dry_run=_env_bool("DRY_RUN", False),
            watch_dry_run=_env_bool("WATCH_DRY_RUN", False),
            web_enabled=_env_bool("WEB_ENABLED", True),
            web_port=_env_int("WEB_PORT", 8080),
            notify_url=_env("NOTIFY_URL", ""),
            region=_env("REGION", "us"),
            nice=_env_int("NICE", 10),
            host_library=_env("HOST_LIBRARY", ""),
            host_output=_env("HOST_OUTPUT", ""),
            ingest_dir=_env("INGEST_DIR", ""),
            allowed_hosts=_env_list("ALLOWED_HOSTS", DEFAULT_ALLOWED_HOSTS),
            allowed_hosts_set=bool(_env("ALLOWED_HOSTS", "")),
            trusted_proxy=_env_bool("TRUSTED_PROXY", False),
            trusted_proxy_ips=_env_list("TRUSTED_PROXY_IPS", ""),
            auth_token=_env("AUTH_TOKEN", ""),
            manual_workers=max(1, _env_int("MANUAL_WORKERS", 2)),
            max_connections=max(1, _env_int("MAX_CONNECTIONS", 64)),
            abt_enabled=_env_bool("ABT_ENABLED", False),
            abt_url=_abt_url(_env("ABT_URL", "https://usefultrash.net")),
            abt_apikey=_abt_key(_env("ABT_APIKEY", "")),
            abt_download_path=_abt_path(_env("ABT_DOWNLOAD_PATH", "")),
            tracker_url=_tracker_url(_env("TRACKER_URL", "")),
            tracker_search_path=_tracker_path("TRACKER_SEARCH_PATH", _env("TRACKER_SEARCH_PATH", "")),
            tracker_search_method=_tracker_method(_env("TRACKER_SEARCH_METHOD", "")),
            tracker_search_body=_tracker_body(_env("TRACKER_SEARCH_BODY", "")),
            tracker_search_encoding=_tracker_encoding(_env("TRACKER_SEARCH_ENCODING", "")),
            tracker_search_category=_env("TRACKER_SEARCH_CATEGORY", ""),
            tracker_download_path=_tracker_path("TRACKER_DOWNLOAD_PATH", _env("TRACKER_DOWNLOAD_PATH", "")),
            tracker_download_param=_tracker_name(
                "TRACKER_DOWNLOAD_PARAM", _env("TRACKER_DOWNLOAD_PARAM", "")) or "tid",
            tracker_freeleech_param=_tracker_name(
                "TRACKER_FREELEECH_PARAM", _env("TRACKER_FREELEECH_PARAM", ""), allow_value=True),
            tracker_cookie_name=_tracker_name("TRACKER_COOKIE_NAME", _env("TRACKER_COOKIE_NAME", "")),
            tracker_session=_tracker_session(session),
            watch_interval_min=_env_int("WATCH_INTERVAL_MIN", 60),
            watch_max_per_cycle=_env_int("WATCH_MAX_PER_CYCLE", 5),
            watch_max_incomplete=max(0, _env_int("WATCH_MAX_INCOMPLETE", 10)),
            wedge_reserve=_env_int("WEDGE_RESERVE", 1),
            wedge_per_cycle=_env_int("WEDGE_MAX_PER_CYCLE", 1),
            wedge_per_day=_env_int("WEDGE_MAX_PER_DAY", 3),
            watch_max_unsatisfied=_env_int("WATCH_MAX_UNSATISFIED", 0),
            qbit_url=_env_url("QBIT_URL", _qbit_url, rejected),
            qbit_category=_env("QBIT_CATEGORY", "audiobooks") or "audiobooks",
            qbit_user=_env("QBIT_USER", ""),
            qbit_pass=os.environ.get("QBIT_PASS", ""),  # a password keeps its spaces
            abs_url=_env_url("ABS_URL", _abs_url_shape, rejected),
            abs_token=os.environ.get("ABS_TOKEN", ""),
            download_client=_download_client(_env("DOWNLOAD_CLIENT", "")),
            deluge_url=_env_url("DELUGE_URL", _deluge_url, rejected),
            deluge_pass=os.environ.get("DELUGE_PASS", ""),
            transmission_url=_env_url("TRANSMISSION_URL", _transmission_url, rejected),
            transmission_user=_env("TRANSMISSION_USER", ""),
            transmission_pass=os.environ.get("TRANSMISSION_PASS", ""),
            rtorrent_url=_env_url("RTORRENT_URL", _rtorrent_url, rejected),
            rtorrent_user=_env("RTORRENT_USER", ""),
            rtorrent_pass=os.environ.get("RTORRENT_PASS", ""),
            tracker_user_agent=agent,
            tracker_proxy=_proxy_value(proxy, proxy_name),
            tracker_home_ip=_ip_value(home_name, home),
            tracker_expected_egress_ip=_ip_value(expected_name, expected),
            tracker_vip=default_bool(vip_raw, False, vip_name),
            ip_updater=_ip_updater(_env("IP_UPDATER", "")),
            hardcover_token=_hardcover_token(os.environ.get("HARDCOVER_TOKEN", "")),
            hardcover_evidence=_hardcover_evidence(_env("HARDCOVER_EVIDENCE", "")),
            index_enabled=_index_enabled(_env("INDEX_ENABLED", "")),
            index_url=_index_url(_env("INDEX_URL", "")),
            index_max_age_days=_index_max_age_days(_env("INDEX_MAX_AGE_DAYS", "")),
            deprecated_used=honoured,
            deprecated_ignored=ignored,
            env_rejected=rejected,
        )

    def ensure_dirs(self) -> None:
        for path in (self.state_dir, self.work_dir, self.output_root):
            try:
                path.mkdir(parents=True, exist_ok=True)
            except PermissionError as exc:
                raise RuntimeError(
                    f"cannot write to {path} - check that PUID/PGID own this path ({exc})"
                ) from exc

    def preflight(self) -> None:
        """Fail early and loudly instead of halfway through a conversion."""
        if not self.library_root.exists():
            raise RuntimeError(f"library root {self.library_root} does not exist")
        # 2026-12-24-support-10: a file, or a folder this user cannot list, would scan as an empty library
        if not self.library_root.is_dir():
            raise RuntimeError(f"library root {self.library_root} is not a directory")
        try:
            with os.scandir(self.library_root):
                pass
        except OSError as exc:
            raise RuntimeError(f"library root {self.library_root} cannot be read - check the mount "
                               f"and that PUID/PGID may list it ({exc})") from exc
        library, output = self.library_root.resolve(), self.output_root.resolve()
        if library == output:
            raise RuntimeError("LIBRARY_ROOT and OUTPUT_ROOT must be different directories")
        # nested either way, a scan rediscovers published books as sources (or publishing writes
        # into the source tree), so neither root may sit inside the other
        if output.is_relative_to(library) or library.is_relative_to(output):
            raise RuntimeError(f"LIBRARY_ROOT ({library}) and OUTPUT_ROOT ({output}) must not be "
                               "nested inside one another")
        self.ensure_dirs()
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.output_root,
                                             prefix=".audiobind-write-test-") as probe:
                probe.write("ok")
        except OSError as exc:
            raise RuntimeError(f"output root {self.output_root} is not writable: {exc}") from exc

    @property
    def auto_tiers(self) -> set[str]:
        mapping = {"high": {"HIGH"}, "medium": {"HIGH", "MEDIUM"}, "off": set()}
        return mapping.get(self.auto_convert, {"HIGH"})


CONFIG = Config.from_env()

#: Settings whose DB overrides take precedence over environment defaults.
#: Keys match the ``setting_*`` meta rows in State; values are typed like the
#: corresponding Config attribute (str, int, float).  Updated at the start of
#: each scan and whenever the settings page saves.
_EFFECTIVE: dict[str, object] = {}

#: the settings "Reset to defaults" on the Settings page clears - every key that existed before the
#: watcher's connection settings became editable. The connection keys below are deliberately not in
#: it: resetting the conversion settings must never wipe a tracker session or a qBittorrent password
#: typed into the page. Each of those has its own "Reset to container value".
GENERAL_SETTING_KEYS = ("trash_retention_days",
                        "auto_convert", "audio_bitrate", "runtime_delta", "scan_interval", "nice", "region",
                        "expected_egress", "vip", "watch_interval", "watch_per_cycle", "output_format",
                        "wedge_reserve", "wedge_per_cycle", "wedge_per_day", "watch_max_unsatisfied",
                        "manual_workers", "manual_queue_max", "backup_enabled", "backup_keep")

#: 0.21.0-dev5: the watcher's connection settings, editable on the Settings page (Watcher section).
#: TRACKER_PROXY and TRACKER_HOME_IP stay container-only.
WATCHER_SETTING_KEYS = ("tracker_url", "tracker_session", "tracker_cookie_name", "tracker_search_path",
                        "tracker_search_body", "tracker_search_method", "tracker_search_encoding",
                        "tracker_search_category", "tracker_download_path", "tracker_download_param",
                        "tracker_freeleech_param", "tracker_user_agent",
                        "qbit_url", "qbit_user", "qbit_pass", "qbit_category", "watch_max_incomplete")

#: the download-client choice and the non-qBittorrent clients' connection settings (Settings > Watcher >
#: Download client). Like the watcher's connection keys they are never wiped by "Reset to defaults".
#: The qBittorrent ones stay in WATCHER_SETTING_KEYS, where they have always been.
CLIENT_SETTING_KEYS = ("download_client", "deluge_url", "deluge_pass", "transmission_url", "transmission_user",
                       "transmission_pass", "rtorrent_url", "rtorrent_user", "rtorrent_pass")

#: the allowed-IP updater's mode (Settings > Watcher). A page value wins over IP_UPDATER; like the
#: watcher's keys it is never wiped by "Reset to defaults".
IPUPDATE_SETTING_KEYS = ("ip_updater",)

#: Hardcover evidence (Settings > Library). A page value wins over the env; never wiped by "Reset to
#: defaults" (the token is a secret typed into the page, like the tracker session).
HARDCOVER_SETTING_KEYS = ("hardcover_evidence", "hardcover_token")

#: Audiobookshelf (Settings > Library): its address and an API token, so a fresh publish is announced.
#: Never wiped by "Reset to defaults" - the token is a secret typed into the page.
ABS_SETTING_KEYS = ("abs_url", "abs_token")

#: AB-INDEX-RETRIEVAL: Enhanced matching (Settings > Library). Never wiped by "Reset to defaults": turning
#: a 570 MB download back on is not something resetting the conversion settings should do or undo.
INDEX_SETTING_KEYS = ("index_enabled", "index_url", "index_max_age_days")

ABT_SETTING_KEYS = ("abt_enabled", "abt_url", "abt_apikey", "abt_download_path")

SETTING_KEYS = (GENERAL_SETTING_KEYS + WATCHER_SETTING_KEYS + CLIENT_SETTING_KEYS + IPUPDATE_SETTING_KEYS
                + ABT_SETTING_KEYS
                + HARDCOVER_SETTING_KEYS + ABS_SETTING_KEYS + INDEX_SETTING_KEYS)

#: settings whose value is never sent to a browser: not in a page, an attribute, a JSON answer or a log
SECRET_SETTING_KEYS = frozenset({"tracker_session", "abs_token", "qbit_pass", "deluge_pass", "transmission_pass", "rtorrent_pass",
                                 "hardcover_token", "abt_apikey"})

SETTING_MAP: dict[str, str] = {
    "auto_convert": "auto_convert",
    "audio_bitrate": "audio_bitrate",
    "runtime_delta": "max_runtime_delta",
    "backup_enabled": "backup_enabled",
    "backup_keep": "backup_keep",
    "scan_interval": "scan_interval_min",
    "trash_retention_days": "trash_retention_days",
    "nice": "nice",
    "region": "region",
    "expected_egress": "tracker_expected_egress_ip",
    "vip": "tracker_vip",
    "watch_interval": "watch_interval_min",
    "watch_per_cycle": "watch_max_per_cycle",
    "wedge_reserve": "wedge_reserve",
    "wedge_per_cycle": "wedge_per_cycle",
    "wedge_per_day": "wedge_per_day",
    "watch_max_unsatisfied": "watch_max_unsatisfied",
    "output_format": "output_format",
    "manual_workers": "manual_workers",
    "manual_queue_max": "manual_queue_max",
    # the watcher's connection settings: the key is the Config attribute's own name
    **{key: key for key in ABT_SETTING_KEYS},
    **{key: key for key in WATCHER_SETTING_KEYS},
    **{key: key for key in CLIENT_SETTING_KEYS},
    "ip_updater": "ip_updater",
    "hardcover_evidence": "hardcover_evidence",
    "hardcover_token": "hardcover_token",
    **{key: key for key in ABS_SETTING_KEYS},
    **{key: key for key in INDEX_SETTING_KEYS},
}

SETTING_TYPES: dict[str, type] = {
    "auto_convert": str,
    "output_format": str,
    "audio_bitrate": str,
    "runtime_delta": int,  # percentage (5-50), divided by 100 at use
    "backup_enabled": str,
    "backup_keep": int,
    "scan_interval": int,
    "trash_retention_days": int,
    "nice": int,
    "region": str,
    "expected_egress": str,  # free text, validated by valid_ip_or_empty (not a choice, not a number)
    "vip": str,  # "YES" / "NO"; effective_val turns it into a bool
    "watch_interval": int,  # minutes, clamped to WATCH_INTERVAL_BOUNDS at use
    "watch_per_cycle": int,  # books, clamped to WATCH_MAX_PER_CYCLE_BOUNDS at use
    "wedge_reserve": int,  # wedges kept unspent, clamped to WEDGE_BOUNDS at use
    "wedge_per_cycle": int,  # 0 = no limit
    "wedge_per_day": int,  # 0 = no limit
    "watch_max_unsatisfied": int,  # 0 = no limit
    "manual_workers": int,  # books converting at once, clamped to SETTING_BOUNDS
    "manual_queue_max": int,  # manual actions that may wait for a slot; 0 = no waiting list
    # the watcher's connection settings: text (validated on save), except the one number
    **{key: str for key in WATCHER_SETTING_KEYS if key != "watch_max_incomplete"},
    "watch_max_incomplete": int,  # torrents still downloading at which a cycle adds none; 0 = off
    **{key: str for key in ABT_SETTING_KEYS},
    **{key: str for key in CLIENT_SETTING_KEYS},
    "ip_updater": str,  # one of IP_UPDATER_MODES
    "hardcover_evidence": str,  # one of HARDCOVER_EVIDENCE_MODES
    "hardcover_token": str,
    "abs_url": str,
    "abs_token": str,  # secret
    "index_enabled": str,  # one of INDEX_ENABLED_MODES
    "index_url": str,  # blank = the default releases API
    "index_max_age_days": int,  # days between refreshes, INDEX_MAX_AGE_BOUNDS
}

#: the values the settings page offers; an environment value outside these is added to the
#: choices (and accepted on save) so the page can always show and keep what is really running
SETTING_CHOICES: dict[str, tuple[str, ...]] = {
    "auto_convert": ("HIGH", "MEDIUM", "OFF"),
    "output_format": ("M4B", "MP3", "M4B + MP3"),
    "audio_bitrate": ("64k", "128k", "192k", "256k"),
    "region": ("us", "uk", "ca", "au", "de"),
    "vip": ("NO", "YES"),
    "tracker_search_method": ("POST", "GET"),
    "tracker_search_encoding": ("json", "form"),
    "download_client": tuple(DOWNLOAD_CLIENTS),
    "ip_updater": IP_UPDATER_MODES,
    "hardcover_evidence": HARDCOVER_EVIDENCE_MODES,
    "abt_enabled": ("off", "on"),
    "backup_enabled": ("off", "on"),
    "index_enabled": INDEX_ENABLED_MODES,
}

#: (min, max) for the numeric settings, widened to include the environment value
SETTING_BOUNDS: dict[str, tuple[int, int]] = {
    "runtime_delta": (5, 50),
    "backup_keep": (1, 30),
    "scan_interval": (1, 1440),
    "trash_retention_days": (0, 90),
    "nice": (0, 19),
    "watch_interval": (10, 1440),  # == WATCH_INTERVAL_BOUNDS
    "watch_per_cycle": (1, 20),  # == WATCH_MAX_PER_CYCLE_BOUNDS
    "wedge_reserve": (0, 50),
    "wedge_per_cycle": (0, 10),
    "wedge_per_day": (0, 50),
    "watch_max_unsatisfied": (0, 500),
    "watch_max_incomplete": (0, 500),
    # QUEUE-DEPTH: encoding is CPU-heavy, so the page never offers more than 6 at once
    "manual_workers": (1, 6),
    "manual_queue_max": (0, 500),
    "index_max_age_days": INDEX_MAX_AGE_BOUNDS,
}

#: settings whose bounds are politeness limits: never widened to fit an env value
FIXED_BOUNDS = frozenset({"watch_interval", "watch_per_cycle", "wedge_reserve", "wedge_per_cycle", "wedge_per_day",
                          "watch_max_unsatisfied", "manual_workers", "manual_queue_max",
                          "index_max_age_days"})


def setting_env_defaults() -> dict[str, object]:
    """What each setting is when nothing is saved in the UI - read live from CONFIG.

    Shaped like the settings page fields: the tier upper-case to match the select's
    options, the runtime tolerance as a whole percentage.
    """
    return {
        "auto_convert": str(CONFIG.auto_convert or "high").upper(),
        "output_format": str(CONFIG.output_format or "M4B").upper(),
        "audio_bitrate": str(CONFIG.audio_bitrate).lower(),
        "runtime_delta": int(round(CONFIG.max_runtime_delta * 100)),
        "backup_enabled": CONFIG.backup_enabled,
        "backup_keep": CONFIG.backup_keep,
        "scan_interval": int(CONFIG.scan_interval_min),
        "trash_retention_days": int(CONFIG.trash_retention_days),
        "nice": int(CONFIG.nice),
        "region": str(CONFIG.region).lower(),
        "expected_egress": str(CONFIG.tracker_expected_egress_ip or ""),
        "vip": "YES" if CONFIG.tracker_vip else "NO",
        "watch_interval": watch_interval_min_env(),
        "watch_per_cycle": watch_max_per_cycle_env(),
        "wedge_reserve": _budget_env("wedge_reserve"),
        "wedge_per_cycle": _budget_env("wedge_per_cycle"),
        "wedge_per_day": _budget_env("wedge_per_day"),
        "watch_max_unsatisfied": _budget_env("watch_max_unsatisfied"),
        "manual_workers": max(1, int(CONFIG.manual_workers)),
        "manual_queue_max": max(0, int(CONFIG.manual_queue_max)),
        # the watcher's connection settings, as the container set them (secrets included: this is
        # the server's own view - web.public_settings() strips them before anything is sent)
        **{key: str(getattr(CONFIG, key) or "") for key in WATCHER_SETTING_KEYS if key != "watch_max_incomplete"},
        "watch_max_incomplete": max(0, int(CONFIG.watch_max_incomplete or 0)),
    }


def _plain_text(label: str, raw: str, limit: int = 300, keep_spaces: bool = False) -> str:
    """A free-text setting: one line, printable, not too long. Never echoes the value."""
    text = raw if keep_spaces else raw.strip()
    if len(text) > limit or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError(f"{label}: use one line of plain text (at most {limit} characters)")
    return text


def _from_startup_check(label: str, check, raw: str) -> str:
    """Run one of the start-up validators (which raise RuntimeError naming the variable) and turn
    its message into a page message naming the field instead."""
    try:
        return check(raw)
    except RuntimeError as exc:
        message = str(exc)
        _, sep, why = message.partition(" is not valid: ")
        raise ValueError(f"{label}: {why if sep else message}") from None


#: a session cookie is one long value; anything shorter is a slip of the paste, not a cookie
SESSION_MIN_LENGTH = 24


def normalise_session_paste(raw: str) -> str:
    """Remove copy wrappers from a session value pasted in Settings."""
    value = raw.strip()
    parts = re.split(r"[:=]", value, maxsplit=1)
    # Only a *short* left side can be a cookie name: a session value is a few hundred characters, and
    # splitting on a colon or an equals sign inside one would silently truncate a valid paste.
    if len(parts) == 2 and len(parts[0]) <= 40 and _NAME_RE.fullmatch(parts[0]) and parts[1].strip("= "):
        value = parts[1].strip()
    value = re.sub(r"""^["']+|(?<!\\)["']+$""", "", value)
    return value.replace(r'\"', '"')


def _session_shape(value: str) -> str:
    """AB-AUTH-5: after the character checks, refuse a value too short to be a session cookie. Applies to
    what Settings stores and what the Test button sends (both go through WATCHER_TEXT_CHECKS), not to the
    container's value. Blank passes: it means "keep what is stored". Never echoes the value."""
    if value and len(value) < SESSION_MIN_LENGTH:
        raise ValueError(
            f"Session cookie value: that is {len(value)} characters - a session cookie is one long value "
            "(usually a few hundred). Paste the full session value, since nothing was saved.")
    if value.isdecimal():
        raise ValueError("Session cookie value: paste the full session value, which cannot be only digits. "
                         "Nothing was saved.")
    return value


#: key -> (label, validator) for the watcher's text settings. Each validator takes the typed text
#: and returns what is stored, or raises ValueError with a plain message (never the value itself).
def _abs_url(raw) -> str:
    """The Audiobookshelf address, or blank. http(s) only: this is fetched server-side.
    2026-12-24-support-7: then _abs_url_shape - no login, query or fragment. Never echoes the value."""
    text = _plain_text("Audiobookshelf URL", raw, 300)
    if not text:
        return ""
    if not text.lower().startswith(("http://", "https://")):
        raise ValueError("Audiobookshelf URL: start with http:// or https:// (for example "
                         "http://192.168.1.10:13378)")
    return _abs_url_shape(text)


WATCHER_TEXT_CHECKS = {
    "abt_url": ("Address", lambda raw: _from_startup_check("Address", _tracker_url, raw)),
    "abt_download_path": ("Download path", lambda raw: _from_startup_check("Download path", _abt_path, raw)),
    "abt_apikey": ("API key", lambda raw: _from_startup_check("API key", _abt_key, raw)),
    "tracker_url": ("Tracker URL", lambda raw: _from_startup_check("Tracker URL", _tracker_url, raw)),
    "tracker_session": ("Session cookie value", lambda raw: _session_shape(
        _from_startup_check("Session cookie value", _tracker_session, raw))),
    "tracker_cookie_name": ("Session cookie name", lambda raw: _from_startup_check(
        "Session cookie name", lambda v: _tracker_name("TRACKER_COOKIE_NAME", v), raw)),
    "tracker_search_path": ("Search path", lambda raw: _from_startup_check(
        "Search path", lambda v: _tracker_path("TRACKER_SEARCH_PATH", v), raw)),
    "tracker_search_body": ("Search request body", lambda raw: _from_startup_check("Search request body", _tracker_body, raw)),
    "tracker_search_category": ("Search category", lambda raw: _plain_text("Search category", raw, 200)),
    "tracker_download_path": ("Download path", lambda raw: _from_startup_check(
        "Download path", lambda v: _tracker_path("TRACKER_DOWNLOAD_PATH", v), raw)),
    "tracker_download_param": ("Download parameter", lambda raw: _from_startup_check(
        "Download parameter", lambda v: _tracker_name("TRACKER_DOWNLOAD_PARAM", v), raw) or "tid"),
    "tracker_freeleech_param": ("Freeleech parameter", lambda raw: _from_startup_check(
        "Freeleech parameter", lambda v: _tracker_name("TRACKER_FREELEECH_PARAM", v, allow_value=True), raw)),
    "tracker_user_agent": ("User-Agent", lambda raw: _plain_text("User-Agent", raw, 300)),
    "hardcover_token": ("Hardcover token", lambda raw: _from_startup_check("Hardcover token", _hardcover_token, raw)),
    "qbit_url": ("qBittorrent URL", _qbit_url),
    "qbit_user": ("qBittorrent user", lambda raw: _plain_text("qBittorrent user", raw, 200)),
    "qbit_pass": ("qBittorrent password", lambda raw: _plain_text("qBittorrent password", raw, 300, keep_spaces=True)),
    "qbit_category": ("qBittorrent category", lambda raw: _plain_text("qBittorrent category", raw, 200)),
    "index_url": ("Index address", lambda raw: _from_startup_check("Index address", _index_url, raw)),
    "abs_url": ("Audiobookshelf URL", _abs_url),
    "abs_token": ("Audiobookshelf API token",
                  lambda raw: _plain_text("Audiobookshelf API token", raw, 400, keep_spaces=False)),
    # the other download clients (download_client itself is a select, checked against its choices)
    "deluge_url": ("Deluge URL", _deluge_url),
    "deluge_pass": ("Deluge password", lambda raw: _plain_text("Deluge password", raw, 300, keep_spaces=True)),
    "transmission_url": ("Transmission URL", _transmission_url),
    "transmission_user": ("Transmission user", lambda raw: _plain_text("Transmission user", raw, 200)),
    "transmission_pass": ("Transmission password",
                          lambda raw: _plain_text("Transmission password", raw, 300, keep_spaces=True)),
    "rtorrent_url": ("rTorrent URL", _rtorrent_url),
    "rtorrent_user": ("rTorrent user", lambda raw: _plain_text("rTorrent user", raw, 200)),
    "rtorrent_pass": ("rTorrent password", lambda raw: _plain_text("rTorrent password", raw, 300, keep_spaces=True)),
}


def valid_ip_or_empty(text: str) -> str:
    """The canonical form of an IPv4/IPv6 address, or "" for blank. Raises ValueError otherwise."""
    import ipaddress

    text = (text or "").strip()
    return str(ipaddress.ip_address(text)) if text else ""


def setting_choices(key: str) -> list[str]:
    """The select options for a setting, including the environment value if it is unusual."""
    options = list(SETTING_CHOICES.get(key, ()))
    env = str(setting_env(key))
    if options and env and env.upper() not in {o.upper() for o in options}:
        options.append(env)
    return options


def setting_bounds(key: str) -> tuple[int, int]:
    """(min, max) for a numeric setting, widened so the environment value always fits."""
    lo, hi = SETTING_BOUNDS[key]
    if key in FIXED_BOUNDS:
        return lo, hi
    try:
        env = int(setting_env(key))  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return lo, hi
    return min(lo, env), max(hi, env)


#: SEC-05c: the settings that hold an address; a saved one never carries a login past set_effective
URL_SETTING_KEYS = frozenset(key for key in SETTING_KEYS if key.endswith("_url"))
#: (key, sha256 of the stored value) already reported as holding a login - one log line per value
_LOGIN_LOGGED: set[tuple[str, str]] = set()


def _without_login(key: str, value):
    """SEC-05c: a saved URL with ``user:pass@`` in it (a legacy or malformed value the Settings
    validator never saw) is used without the login, and that is logged once - never the value.
    2026-12-17-support-3: an ``@`` outside the authority (``http://nas/qbit@other``) is not a login and
    the value is kept as it is; one whose host cannot be read with certainty is not used at all ("")."""
    if key not in URL_SETTING_KEYS or not isinstance(value, str) or "@" not in value:
        return value
    try:
        clean = strip_url_login(value)
        why = ("held a login (user:pass@); it was removed and the address is used without it - "
               "save the field again to store it clean")
    except ValueError:
        clean = ""
        why = "has an @ but no clear host[:port]; it is not used - save the field again"
    if clean == value:
        return value
    _log_saved_once(key, value, why)
    return clean


def _saved_value(key: str, value):
    """A saved setting as it is used: _without_login, then (2026-12-24-support-7) a saved Audiobookshelf
    address that fails the Settings check - a query or fragment kept from before it existed - is not used
    at all (""), logged once without the value, rather than shown on the page and sent to."""
    value = _without_login(key, value)
    if key != "abs_url" or not isinstance(value, str) or not value:
        return value
    try:
        _abs_url_shape(value.strip())
    except ValueError:
        _log_saved_once(key, value, "is not a plain http(s)://host:port address (it has a ?, # or login); "
                                    "it is not used - save the field again")
        return ""
    return value


def _log_saved_once(key: str, value: str, why: str) -> None:
    seen = (key, hashlib.sha256(value.encode("utf-8", "replace")).hexdigest())
    if seen not in _LOGIN_LOGGED:
        _LOGIN_LOGGED.add(seen)
        logging.getLogger("audiobind").warning("saved setting %s %s", key, why)


#: 2026-12-20-core-2: the meta row that ties the tracker session to the tracker origin it was given for:
#: {"origin": "scheme://host:port", "fp": sha256 of the session}. Never a setting and never on a page.
SESSION_BINDING_META = "tracker_session_binding"
#: where set_effective publishes that row, in the same map as the overrides (one snapshot for both);
#: not a setting key, so is_custom / setting_effective never see it
_BINDING_SLOT = "~tracker_session_binding"


def tracker_origin(url) -> str:
    """``scheme://host:port`` of a tracker URL, lower-cased with the default port filled in; "" when the
    value has no readable http(s) host. Two URLs with the same origin get the same cookie from a browser."""
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(str(url or "").strip())
        scheme, host, port = parts.scheme.lower(), (parts.hostname or "").lower(), parts.port
    except ValueError:
        return ""
    if scheme not in ("http", "https") or not host:
        return ""
    if ":" in host:
        host = f"[{host}]"
    return f"{scheme}://{host}:{port or (443 if scheme == 'https' else 80)}"


#: 2026-12-24-support-3: the same rule for the Audiobookshelf API token, tied to the ABS address it was
#: saved with: {"origin": "scheme://host:port/path", "fp": sha256 of the token}
ABS_TOKEN_BINDING_META = "abs_token_binding"
_ABS_BINDING_SLOT = "~abs_token_binding"


def abs_address(url) -> str:
    """``scheme://host:port/path`` of an Audiobookshelf address (scheme and host lower-cased, default port
    filled in, no trailing slash); "" when it has no readable http(s) host. The path counts: two ABS
    servers behind one reverse proxy differ only by it, and the Test button compares it too."""
    from urllib.parse import urlsplit

    origin = tracker_origin(url)
    if not origin:
        return ""
    try:
        path = urlsplit(str(url or "").strip()).path.rstrip("/")
    except ValueError:
        return ""
    return origin + path


def client_address(url) -> str:
    """2026-12-26-web-2: a download client's address as a password binding compares it: ``abs_address``
    for http(s), and ``scgi://host:port`` for rTorrent's SCGI port (which has no default port, so one
    without a port is ""); "" when it has no readable host."""
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(str(url or "").strip())
        scheme, host, port = parts.scheme.lower(), (parts.hostname or "").lower(), parts.port
    except ValueError:
        return ""
    if scheme != "scgi":
        return abs_address(url)
    if not host or not port:
        return ""
    if ":" in host:
        host = f"[{host}]"
    return f"scgi://{host}:{port}"


#: 2026-12-26-web-2: each download client's password, tied to the client address it was saved with:
#: {"origin": <client_address>, "fp": sha256 of the password}. A write credential could save a new
#: address alone (a blank password box keeps the stored one) and press Test, which logged in there.
CLIENT_PASS_BINDINGS = {
    "qbit_pass": "qbit_url",
    "deluge_pass": "deluge_url",
    "transmission_pass": "transmission_url",
    "rtorrent_pass": "rtorrent_url",
}

#: secret -> (the address it is bound to, the meta row, its slot in the effective map, how an address
#: is compared). A secret is only ever sent to the address it was saved with.
_SECRET_BINDINGS = {
    "abt_apikey": ("abt_url", "abt_apikey_binding", "~abt_apikey_binding", tracker_origin),
    "tracker_session": ("tracker_url", SESSION_BINDING_META, _BINDING_SLOT, tracker_origin),
    "abs_token": ("abs_url", ABS_TOKEN_BINDING_META, _ABS_BINDING_SLOT, abs_address),
    **{secret: (url_key, f"{secret}_binding", f"~{secret}_binding", client_address)
       for secret, url_key in CLIENT_PASS_BINDINGS.items()},
}


#: 2026-12-28-web-1: the origin of a container secret restored while the container sets no address for
#: it. No address function returns it, so the secret is withheld until it is typed again.
_NO_ADDRESS = "-"


def secret_withheld(key: str) -> bool:
    """2026-12-26-web-2: a bound secret is held (saved or from the container) but withheld, because its
    address setting now points somewhere other than where it was given for."""
    overrides = _EFFECTIVE
    raw = _raw_value(key, overrides)
    return bool(str(raw or "").strip()) and not str(_bound_secret(key, raw, overrides) or "").strip()


def _session_fingerprint(session: str) -> str:
    return hashlib.sha256(str(session).encode("utf-8", "replace")).hexdigest()


def _raw_value(key: str, overrides: dict):
    """A setting's value in ``overrides`` (a saved override, else the container's) before the session rule."""
    return overrides[key] if key in overrides else setting_env(key)


def _bound_secret(key: str, secret, overrides: dict):
    """2026-12-20-core-2 / 2026-12-24-support-3: a bound secret as it may be sent. A secret bound to one
    address is withheld ("") while its address setting points somewhere else: a preset or a Save that
    moves the tracker (or Audiobookshelf) never carries the old host's cookie (or token) to the new one.
    A freshly typed secret binds it again."""
    url_key, _meta, slot, address = _SECRET_BINDINGS[key]
    binding = overrides.get(slot)
    if not str(secret or "").strip() or not isinstance(binding, dict) or not binding.get("origin"):
        return secret
    if binding.get("fp") != _session_fingerprint(secret):
        # 2026-12-26-web-3: not the value that was bound, so nothing says where it was given for (two saves
        # racing, or a container value changed since it was bound): withheld until one is typed or reset
        return ""
    if address(_raw_value(url_key, overrides)) == binding["origin"]:
        return secret
    return ""


def _bound_session(session, overrides: dict):
    """The tracker session as it may be sent (see _bound_secret)."""
    return _bound_secret("tracker_session", session, overrides)


def _binding_write(key: str, written: dict, before: dict, after: dict, follow=()) -> dict:
    url_key, meta, slot, address = _SECRET_BINDINGS[key]
    if not any(name in written for name in (url_key, key)):
        return {}
    secret = str(_raw_value(key, after) or "")
    if not secret.strip():
        # nothing to bind: drop a binding left from an earlier one, else write nothing at all
        return {meta: None} if slot in before else {}
    new_origin = address(_raw_value(url_key, after))
    if key in written and written[key] is None:
        # 2026-12-28-web-1: a reset restores the container's secret, which was given for the container's
        # address - never for the one saved now (a write credential could save its own, then reset). With
        # no container address it is bound to none, so it is withheld wherever an address is set.
        origin = address(setting_env(url_key)) or _NO_ADDRESS
    elif key in written:
        origin = new_origin
    elif key in follow and str(_bound_secret(key, _raw_value(key, before), before) or "").strip():
        # the server itself moved the address (the setup guide's loopback retry) and the secret was
        # deliverable at the old one: it goes along. A withheld secret never follows.
        origin = new_origin
    else:
        binding = before.get(slot)
        if isinstance(binding, dict) and binding.get("origin"):
            # the binding stands; a secret it does not match stays withheld (2026-12-26-web-3), never
            # re-bound by a write that did not carry it
            return {}
        # never bound: tie it to where it has been going (or, set before any URL, to the first one)
        origin = address(_raw_value(url_key, before)) or new_origin
    if not origin:
        return {meta: None}
    return {meta: {"origin": origin, "fp": _session_fingerprint(secret)}}


def session_binding_write(written: dict, follow=(), before=None) -> dict:
    """The meta rows to store in the SAME transaction as ``written`` ({setting key: value, or None for
    "back to the container value"}) so the tracker session stays tied to the origin it was given for,
    and the Audiobookshelf token to the ABS address (2026-12-24-support-3). Call it after set_effective,
    before the write. {} = nothing to change.

    - a secret in the write (typed or cleared) is bound to the address it is saved with; a secret reset
      to the container value is bound to the container's address (2026-12-28-web-1), so a saved address
      that differs withholds it;
    - a write that leaves the secret alone keeps its binding; a secret that was never bound (saved
      before this rule, or the container's) is bound to the address it has been sent to until now - so
      a write that moves the address elsewhere withholds it until a fresh one is typed;
    - the secrets named in ``follow`` move with an address the server chose itself, when they were
      deliverable before the write (2026-12-26-web-2: never for an address a request typed).

    The same rule binds each download-client password to that client's address (2026-12-26-web-2).
    ``before`` is the override map the rows are computed from (default: the published one); a save
    goes through save_settings(), which reads it inside the write's own transaction (2026-12-26-web-3)."""
    if not any(key in written or url_key in written
               for key, (url_key, *_rest) in _SECRET_BINDINGS.items()):
        return {}
    if before is None:
        before = _EFFECTIVE
    after = {key: value for key, value in before.items() if key not in written}
    after.update({key: _saved_value(key, value) for key, value in written.items() if value is not None})
    rows = {}
    for key in _SECRET_BINDINGS:
        rows.update(_binding_write(key, written, before, after, follow))
    return rows


def save_settings(state, written: dict, follow=(), expect=None):
    """2026-12-26-web-3: store ``written`` ({setting key: value, or None for the container value}) with the
    secret-binding rows it needs, computed from the database as it stands INSIDE the write's transaction.
    Computed from the published map instead, an address-only save could bind an old secret, then commit
    after another save had stored a new one, and the new secret would follow the address to another host.
    The caller publishes the result with set_effective.

    2026-12-26-web-7: ``expect`` ({Config name: text}, as ``stored_texts`` gives it) makes the write
    conditional on those names still reading so in the same transaction. Nothing is written when one
    differs and None is returned; otherwise the same names as they read after the write. Without
    ``expect`` the write is unconditional and None is returned."""
    with state.meta_transaction():
        before = _stored_effective(state)
        if expect is not None and _texts(expect, before) != dict(expect):
            return None
        state.set_meta_many({**{f"setting_{key}": value for key, value in written.items()},
                             **session_binding_write(written, follow, before=before)})
        return None if expect is None else _texts(expect, _stored_effective(state))


def _texts(names, overrides: dict) -> dict:
    """{Config name: its effective value as text (unset = "")} under ``overrides``."""
    return {name: str(_effective_value(name, overrides) or "") for name in names}


def stored_texts(state, names) -> dict:
    """2026-12-26-web-7: ``names`` (Config names) as text, read from the State DB as it stands now - not
    from the published map, which another request may not have refreshed yet. Call it inside
    ``state.meta_transaction()`` to compare and write from one snapshot."""
    return _texts(names, _stored_effective(state))


def set_effective(state) -> None:
    """Refresh all effective overrides from the State DB."""
    global _EFFECTIVE
    _EFFECTIVE = _stored_effective(state)


def _stored_effective(state) -> dict:
    """The effective override map (settings and secret bindings) as the State DB holds it now."""
    metas = [meta for _url, meta, _slot, _address in _SECRET_BINDINGS.values()]
    stored = state.get_meta_many([f"setting_{key}" for key in SETTING_KEYS]  # one query, not one per key
                                 + metas)
    effective = {
        key: _saved_value(key, stored[f"setting_{key}"])
        for key in SETTING_KEYS if stored.get(f"setting_{key}") is not None
    }
    for _url, meta, slot, _address in _SECRET_BINDINGS.values():
        if isinstance(stored.get(meta), dict):
            effective[slot] = stored[meta]
    return effective


def effective_values(names):
    """Read several settings from the same published override map."""
    overrides = _EFFECTIVE
    return {name: _effective_value(name, overrides) for name in names}


def effective_val(name: str):
    """Return the DB override for *name* (the Config attribute), else the env default."""
    return _effective_value(name, _EFFECTIVE)


def _effective_value(name: str, overrides: dict):
    setting_key = _config_to_setting(name)
    if setting_key and setting_key in overrides:
        raw = overrides[setting_key]
        if setting_key == "runtime_delta":
            return raw / 100.0  # percentage -> float tolerance
        if setting_key == "abt_enabled":
            return raw == "on"
        if setting_key == "vip":
            return str(raw).strip().upper() == "YES"
        if setting_key in _SECRET_BINDINGS:
            return _bound_secret(setting_key, raw, overrides)
        return raw
    if setting_key in _SECRET_BINDINGS:
        return _bound_secret(setting_key, getattr(CONFIG, name), overrides)
    return getattr(CONFIG, name)


def is_custom(name: str) -> bool:
    """True when *name* (the Config attribute) has an active DB override."""
    setting_key = _config_to_setting(name)
    return setting_key is not None and setting_key in _EFFECTIVE


def setting_effective(key: str):
    """Return the effective value for a setting key (e.g. ``runtime_delta``)."""
    return _setting_in(key, _EFFECTIVE)


def settings_effective(keys) -> dict:
    """2026-12-24-support-3: several setting keys read from ONE published override map, so a Save landing
    between two reads can never pair one server's address with another server's secret."""
    overrides = _EFFECTIVE
    return {key: _setting_in(key, overrides) for key in keys}


def _setting_in(key: str, overrides: dict):
    if key in _SECRET_BINDINGS:
        return _bound_secret(key, _raw_value(key, overrides), overrides)
    if key in overrides:
        return overrides[key]
    return setting_env(key)


def client_setting_env_defaults() -> dict[str, object]:
    """The download-client settings as the container set them (secrets included - the server's own
    view; web.public_settings() strips them). Kept apart from setting_env_defaults(), whose keys are
    the settings that existed before multi-client support."""
    return {key: str(getattr(CONFIG, key) or "") for key in CLIENT_SETTING_KEYS}


def setting_env(key: str):
    """Return the env default for a setting key (live from CONFIG, never a hardcoded copy)."""
    defaults = setting_env_defaults()
    if key in defaults:
        return defaults[key]
    if key == "abt_enabled":
        return "on" if CONFIG.abt_enabled else "off"
    if key in ABT_SETTING_KEYS:
        return getattr(CONFIG, key)
    if key == "ip_updater":
        return str(CONFIG.ip_updater or "off")
    if key == "hardcover_evidence":
        return str(CONFIG.hardcover_evidence or "off")
    if key == "hardcover_token":
        return str(CONFIG.hardcover_token or "")
    if key == "index_enabled":
        return str(CONFIG.index_enabled or "off")
    if key == "index_url":
        return str(CONFIG.index_url or "")
    if key == "index_max_age_days":
        return int(CONFIG.index_max_age_days or INDEX_MAX_AGE_BOUNDS[0])
    if key == "abs_url":
        return str(CONFIG.abs_url or "")
    if key == "abs_token":
        return str(CONFIG.abs_token or "")
    return client_setting_env_defaults().get(key)


def _config_to_setting(name: str) -> str | None:
    for sk, cn in SETTING_MAP.items():
        if cn == name:
            return sk
    return None


#: politeness bounds for the wishlist watcher. A value outside them is pulled back in: a private
#: tracker tolerates automation only on its listed endpoints and a banned account is unrecoverable,
#: so no setting can make the watcher search more often or more per cycle than this.
WATCH_INTERVAL_BOUNDS = (10, 1440)
WATCH_MAX_PER_CYCLE_BOUNDS = (1, 20)


def _clamp(value, bounds: tuple[int, int], default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    lo, hi = bounds
    return max(lo, min(hi, number))


def watch_interval_min_env() -> int:
    """The env default, as the clamp would use it (so the page never shows an unusable value)."""
    return _clamp(CONFIG.watch_interval_min, WATCH_INTERVAL_BOUNDS, 60)


def watch_max_per_cycle_env() -> int:
    return _clamp(CONFIG.watch_max_per_cycle, WATCH_MAX_PER_CYCLE_BOUNDS, 5)


def watch_interval_min() -> int:
    """Minutes between watcher cycles (WATCH_INTERVAL_MIN through the effective getter)."""
    return _clamp(effective_val("watch_interval_min"), WATCH_INTERVAL_BOUNDS, 60)


def watch_max_per_cycle() -> int:
    """Wishlist rows one watcher cycle may search at most (WATCH_MAX_PER_CYCLE)."""
    return _clamp(effective_val("watch_max_per_cycle"), WATCH_MAX_PER_CYCLE_BOUNDS, 5)


#: account-protection budgets: setting key -> (default, bounds). 0 = no limit (reserve: none)
BUDGET_DEFAULTS = {"wedge_reserve": 1, "wedge_per_cycle": 1, "wedge_per_day": 3, "watch_max_unsatisfied": 0}


def _budget_env(key: str) -> int:
    return _clamp(getattr(CONFIG, SETTING_MAP[key]), SETTING_BOUNDS[key], BUDGET_DEFAULTS[key])


def _budget(key: str) -> int:
    return _clamp(effective_val(SETTING_MAP[key]), SETTING_BOUNDS[key], BUDGET_DEFAULTS[key])


def wedge_reserve() -> int:
    """Freeleech credits to keep unspent (WEDGE_RESERVE; 0 = no reserve)."""
    return _budget("wedge_reserve")


def wedge_per_cycle() -> int:
    """Most credits one cycle may spend (WEDGE_MAX_PER_CYCLE; 0 = no limit)."""
    return _budget("wedge_per_cycle")


def wedge_per_day() -> int:
    """Most credits spent in any 24 hours (WEDGE_MAX_PER_DAY; 0 = no limit)."""
    return _budget("wedge_per_day")


def watch_max_unsatisfied() -> int:
    """Unsatisfied snatches at which a cycle adds nothing (WATCH_MAX_UNSATISFIED; 0 = no limit)."""
    return _budget("watch_max_unsatisfied")


def watch_max_incomplete() -> int:
    """Torrents of the qBittorrent category still downloading at which a cycle adds none (0 = off)."""
    try:
        return max(0, int(effective_val("watch_max_incomplete")))
    except (TypeError, ValueError):
        return 10


def effective_auto_tiers() -> set[str]:
    """Return the auto-convert tiers using the effective override or env default."""
    tier = str(effective_val("auto_convert") or "high").lower()
    mapping = {"high": {"HIGH"}, "medium": {"HIGH", "MEDIUM"}, "off": set()}
    return mapping.get(tier, {"HIGH"})


def deprecated_env_lines(config: Config | None = None) -> list[str]:
    """One startup log line per deprecated variable that was in use (names only, never a value)."""
    config = config or CONFIG
    lines = [f"{old} is deprecated, use {new}" for old, new in config.deprecated_used]
    lines += [f"{old} is deprecated and ignored: {new} is set" for old, new in config.deprecated_ignored]
    return lines


def rejected_env_lines(config: Config | None = None) -> list[str]:
    """SEC-05: one startup log line per client URL variable that was not used (login redacted), and
    per OUTPUT_FALLBACK_ROOTS entry that was dropped (ADOPT-ROOTS)."""
    return list((config or CONFIG).env_rejected)


#: the settings that must all be present before the watcher can run: (variable, Config attribute)
WATCHER_REQUIRED = (
    ("TRACKER_URL", "tracker_url"),
    ("TRACKER_SEARCH_PATH", "tracker_search_path"),
    ("TRACKER_SEARCH_BODY", "tracker_search_body"),
    ("TRACKER_DOWNLOAD_PATH", "tracker_download_path"),
    ("TRACKER_COOKIE_NAME", "tracker_cookie_name"),
    ("TRACKER_SESSION", "tracker_session"),
)

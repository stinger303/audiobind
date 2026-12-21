"""The egress guard: which public IP does the tracker see, and is it the home connection?

``probe`` asks a plain-text "what is my IP" service (through TRACKER_PROXY when one is set, so it
sees what the tracker sees); ``judge`` compares the answer with TRACKER_HOME_IP (never this IP)
and TRACKER_EXPECTED_EGRESS_IP (only this IP). The watcher runs both at the start of every cycle
and blocks searches and downloads unless the verdict is ``ok`` (or ``off``). A verified non-home
address may be used for allowed-IP recovery. The probe itself carries no cookie.
"""

from __future__ import annotations

import ipaddress
import urllib.request

from . import tracker_route

PROBE_URLS = ("https://ipinfo.io/ip", "https://api.ipify.org")
MAX_ANSWER = 256


class EgressError(Exception):
    """The egress IP could not be determined."""


def _fetch(url: str, proxy: str, timeout: float) -> str:
    """One GET, plain text. The single network call of the guard; tests replace it."""
    opener = tracker_route.build_opener(proxy)
    request = urllib.request.Request(url, headers={"Accept": "text/plain"})
    with opener.open(request, timeout=timeout) as response:
        return response.read(MAX_ANSWER).decode("ascii", "replace")


def canonical_ip(text: str) -> str:
    """The canonical spelling of an address, or "" when ``text`` is not one. An IPv4-mapped IPv6
    address (``::ffff:192.0.2.1``) is the IPv4 address it carries, so both spellings of one host
    compare equal here and in ``ipupdate``."""
    try:
        addr = ipaddress.ip_address(str(text or "").strip())
    except ValueError:
        return ""
    mapped = getattr(addr, "ipv4_mapped", None)
    return str(mapped or addr)


def _valid(text: str) -> str:
    addr = canonical_ip(text)
    if not addr:
        raise ValueError(f"{text[:64]!r} is not an IP address")
    return addr


def probe(proxy: str, timeout: float = 10.0) -> str:
    """The public egress IP: ipinfo.io first, api.ipify.org once if that fails.
    Raises EgressError when neither gives a valid IPv4/IPv6 address."""
    problems = []
    for url in PROBE_URLS:
        try:
            return _valid(_fetch(url, proxy, timeout))
        except Exception as exc:  # noqa: BLE001 - timeout, DNS, TLS, proxy, junk: all "no answer"
            problems.append(f"{url.split('/')[2]}: {type(exc).__name__}")
    raise EgressError("; ".join(problems))


def _same(a: str, b: str) -> bool:
    ca, cb = canonical_ip(a), canonical_ip(b)
    if not ca or not cb:
        return a == b
    return ca == cb


def judge(configured_home_ip: str, observed: str, expected_ip: str = "") -> tuple[str, str]:
    """(``off`` | ``ok`` | ``blocked`` | ``unknown``, reason).

    Order: the home IP (denylist) is checked first, then the expected IP (allowlist). With
    neither set the guard is ``off``; with one armed and no observed address it is ``unknown``
    (fail closed)."""
    home = (configured_home_ip or "").strip()
    expected = (expected_ip or "").strip()
    if not home and not expected:
        return "off", "neither TRACKER_HOME_IP nor TRACKER_EXPECTED_EGRESS_IP is set - the egress guard is not armed"
    seen = (observed or "").strip()
    if not seen:
        return "unknown", "the egress IP could not be verified"
    if home and _same(seen, home):
        return "blocked", f"the tracker would see {seen}, which is your home connection (TRACKER_HOME_IP)"
    if expected:
        if not _same(seen, expected):
            return "blocked", f"the tracker would see {seen}, but this installation only allows {expected}"
        return "ok", f"the tracker sees {seen}, the allowed address"
    return "ok", f"the tracker sees {seen}, not your home connection"

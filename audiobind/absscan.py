"""Tell Audiobookshelf that a book just landed, so it appears without waiting for a scan.

Audiobind and Audiobookshelf share one folder, and ABS rescans a folder when a file changes - but a
delete and a later publish are two separate events, and ABS may see the gap. Asking ABS to scan the
moment a book is published closes that: the new file is on disk before ABS looks.

Everything here is best-effort. ABS being down, slow or misconfigured must never fail a conversion,
so every failure is logged at debug level and swallowed.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request

from .http_redirect import SameOriginRedirects
from .util import redact_url

log = logging.getLogger(__name__)

#: ABS answers slowly when it is indexing; this is a courtesy call, not a step in the pipeline
TIMEOUT = 5.0
#: AUDIT-TOP5-4: every request carries the ABS token, and urllib's default redirect handler copies
#: Authorization onto whatever host a redirect names. A redirect off the configured origin is refused
#: (CrossOriginRedirect, an HTTPError) before any second request is made.
#: audiobind-F05: ``ProxyHandler({})`` - ABS is usually plain http:// on the LAN, so a proxy taken from
#: HTTP_PROXY/ALL_PROXY in the environment would see the token in clear. Env proxies are never used.
_opener = urllib.request.build_opener(SameOriginRedirects, urllib.request.ProxyHandler({}))
#: audiobind-F04: the most bytes an ABS answer may carry. A library list is a few KB; a wrong address
#: that streams a large file must not be read into memory. A bigger body is not an ABS answer.
MAX_BODY = 2 * 1024 * 1024


def _saved() -> tuple[str, str]:
    """(address, token) as Settings has them: a value saved in the UI, else the ABS_* env var.

    F01: CONFIG.abs_* is the env only, so reading it ignored everything saved in Settings.
    2026-12-24-support-3: both come from one published snapshot (a Save between two reads cannot pair
    one server's address with another's token), and the token is withheld ("") while the address is
    not the one it was saved with - a new address needs the token typed again.
    """
    from .config import settings_effective

    values = settings_effective(("abs_url", "abs_token"))
    return (str(values["abs_url"] or "").strip().rstrip("/"), str(values["abs_token"] or "").strip())


def configured() -> bool:
    """True when both the address and a token are set."""
    base, token = _saved()
    return bool(base and token)


def _call(url: str, token: str, method: str = "GET") -> dict | list | None:
    request = urllib.request.Request(url, method=method, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    })
    with _opener.open(request, timeout=TIMEOUT) as response:
        body = response.read(MAX_BODY + 1)
    if not body or len(body) > MAX_BODY:
        return None
    try:
        return json.loads(body)
    except ValueError:
        return None


def libraries(saved: tuple[str, str] | None = None) -> list[dict]:
    """The libraries ABS knows about (id and name), asked of ``saved`` (address, token), else _saved().

    Raises on a bad address, a refused token or an outage - ``request_scan`` turns that into words.
    """
    base, token = saved or _saved()
    if not base or not token:
        raise RuntimeError("Audiobookshelf is not set up: add its address and an API token in Settings.")
    found = _call(f"{base}/api/libraries", token) or {}
    items = found.get("libraries") if isinstance(found, dict) else found
    return [library for library in (items or []) if isinstance(library, dict) and library.get("id")]


#: Measured, not guessed: the container shares the VPN's network namespace, whose firewall drops
#: traffic to the LAN. The host's docker bridge is reachable, so a service published on the same NAS
#: is answered there. Anything else (a different machine) means opening outbound access in Gluetun.
VIA_HOST = ("This container shares the VPN's network namespace, which blocks the LAN. For "
            "Audiobookshelf on this same NAS use http://172.17.0.1:<its port>.")
#: audiobind-F06: what every unreachable address is told. A typo'd host, a stopped ABS or a wrong port
#: are the usual causes; VIA_HOST is added only when the VPN namespace is really there.
UNREACHABLE = "Check the address and port, and that Audiobookshelf is running."
#: where the kernel lists this network namespace's interfaces (a test points it elsewhere)
_NET = "/sys/class/net"
#: ARPHRD_NONE: the link type of a tun device (OpenVPN, wireguard-go) and of a kernel WireGuard interface
_TUNNEL_TYPE = "65534"


def _in_vpn_namespace() -> bool:
    """True when a VPN tunnel interface is visible here, i.e. the container shares the VPN's network.

    audiobind-F06: ``network_mode: "service:gluetun"`` puts gluetun's tun0/wg0 in this namespace; a
    container on its own network (no VPN, or TRACKER_PROXY through gluetun's proxy) has none. Unknown
    (no /sys, unreadable) is False - the VPN sentence is a diagnosis, so it needs evidence. The link
    type decides, never the name: the kernel's IPIP device ``tunl0`` (type 768) sits in every
    namespace once the ipip module is loaded, VPN or not.
    """
    try:
        names = os.listdir(_NET)
    except OSError:
        return False
    for name in names:
        try:
            with open(os.path.join(_NET, name, "type"), encoding="ascii") as handle:
                if handle.read().strip() == _TUNNEL_TYPE:
                    return True
        except (OSError, ValueError):
            continue
    return False


def unreachable_hint() -> str:
    """The next step after a connection failure: always the generic check, plus VIA_HOST in the VPN."""
    return UNREACHABLE + (" " + VIA_HOST if _in_vpn_namespace() else "")


def _same_address(a: str, b: str) -> bool:
    """The same ABS origin and path, whatever the case of the scheme/host or a trailing slash."""
    one, two = (urllib.parse.urlsplit(x.strip().rstrip("/")) for x in (a, b))
    return (one.scheme.lower(), one.netloc.lower(), one.path) == (two.scheme.lower(), two.netloc.lower(),
                                                                  two.path)


def _library_list(found: object) -> list | None:
    """The list from an ABS /api/libraries answer ({"libraries": [...]}, or a bare list), else None."""
    if isinstance(found, dict):
        found = found.get("libraries")
    return found if isinstance(found, list) else None


def check(url: str = "", token: str = "") -> tuple[bool, str]:
    """(works, message). Tests what was typed, or what is saved when a box is left blank."""
    from .config import _abs_url

    saved_url, saved_token = _saved()
    # 2026-12-24-support-7: a typed address passes the same check as Save (no login, query or fragment)
    # before anything is sent or echoed; the message never repeats the value
    try:
        base = _abs_url(url) if url.strip() else saved_url.strip().rstrip("/")
    except ValueError as exc:
        return False, str(exc)
    # F10: the saved token only ever goes to the saved address - a typo or "let me try this other
    # host" must not ship it to a machine it was never meant for
    if not token.strip() and saved_token and base and not _same_address(base, saved_url):
        return False, "Enter the token again to test a new address."
    secret = (token or saved_token).strip()
    if not base or not secret:
        return False, "Add the address and an API token first."
    if not base.lower().startswith(("http://", "https://")):
        return False, "The address must start with http:// or https:// ."
    try:
        found = _call(f"{base}/api/libraries", secret)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return False, "Audiobookshelf refused that token."
        return False, f"Audiobookshelf answered {exc.code}."
    except Exception:  # noqa: BLE001 - a failed test is a sentence, not a traceback
        return False, ("Could not reach " + redact_url(base) + ". " + unreachable_hint())
    # 2026-12-17-support-14: _call turns an empty or non-JSON body into None, so a proxy's HTML
    # login page (HTTP 200) used to read as "connected, no libraries". Only a library list counts.
    items = _library_list(found)
    if items is None:
        return False, ("That address answered, but not with an Audiobookshelf library list. Check it "
                       "points at Audiobookshelf itself, not a login page or proxy in front of it.")
    names = [str(item.get("name") or item.get("id") or "") for item in items if isinstance(item, dict)]
    if not names:
        return True, "Connected, but this Audiobookshelf has no libraries to scan."
    return True, "Connected. Libraries: " + ", ".join(name for name in names if name)[:200]


def request_scan() -> str:
    """Ask ABS to scan every library. Returns "" on success, or a short reason it did not happen."""
    # 2026-12-24-support-3: one snapshot for the whole scan - the library ids listed by one server are
    # never posted, with its token, to a server a Save switched to halfway through
    base, token = saved = _saved()
    if not (base and token):
        return "Audiobookshelf is not set up: add its address and an API token in Settings."
    try:
        found = libraries(saved)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return "Audiobookshelf refused the API token. Make one in ABS under Settings > Users."
        return f"Audiobookshelf answered {exc.code}."
    except Exception as exc:  # noqa: BLE001 - a courtesy call never breaks a conversion
        log.debug("Audiobookshelf scan: could not list libraries: %s", exc)
        return "Could not reach Audiobookshelf. " + unreachable_hint()
    if not found:
        return "Audiobookshelf has no libraries to scan."
    scanned = 0
    for library in found:
        try:
            _call(f"{base}/api/libraries/{library['id']}/scan", token, method="POST")
            scanned += 1
        except Exception as exc:  # noqa: BLE001
            log.debug("Audiobookshelf scan: library %s refused the scan: %s", library.get("id"), exc)
    if not scanned:
        return "Audiobookshelf accepted the token but refused every scan."
    return ""


def scan_quietly() -> None:
    """The pipeline's hook: never raises, never waits long, never speaks."""
    try:
        reason = request_scan()
        if reason:
            log.debug("Audiobookshelf scan skipped: %s", reason)
        else:
            log.info("Audiobookshelf: asked to scan after a publish")
    except Exception:  # noqa: BLE001 - the last line of defence
        log.debug("Audiobookshelf scan hook failed", exc_info=True)

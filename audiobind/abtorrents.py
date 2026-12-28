"""Optional second source. Only a manual search is authorised here."""
import json
import re
import threading
from urllib.parse import quote, urlencode

from . import config, tracker


def title_for_search(title: str) -> str:
    title = re.sub(r"^(?:The|An|A|In|Or|On)\s+", "", title.strip())
    return "%".join(title.split())


def build_search(apikey, title, author):
    return [("apikey", apikey), ("title", title_for_search(title)), ("author", author),
            ("parent", "1"), ("subtitle", ""), ("narrator", "")]


def download_url(base, path_template, tid, apikey):
    path = config._abt_path(path_template)
    return config._tracker_url(base) + path.replace("{id}", quote(str(tid), safe="")).replace(
        "{apikey}", quote(apikey, safe=""))


def _rows(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "results", "torrents", "rows", "items"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return None


def parse_search(payload) -> list[tracker.Torrent]:
    out = []
    for row in _rows(payload) or []:
        if not isinstance(row, dict):
            continue
        entry = {str(k).lower(): v for k, v in row.items()}
        for alias, key in (("torrentid", "id"), ("torrent_name", "name"), ("book_title", "title"),
                           ("file_type", "filetype"), ("category_name", "category"),
                           ("filesize", "size"), ("date_added", "added")):
            if alias in entry and not entry.get(key):
                entry[key] = entry[alias]
        # A malformed name must never turn a nested response object into UI text.
        name = tracker._first(entry, "name")
        entry["name"] = name if isinstance(name, str) else ""
        entry.pop("title", None)
        try:
            for key in ("authors", "narrators", "series"):
                value = tracker._first(entry, key)
                if isinstance(value, str) and not value.lstrip().startswith(("[", "{")):
                    entry[tracker.FIELD_ALIASES[key][0]] = [value]
            parsed = tracker.parse_search({"data": [entry]})
            if parsed:
                torrent = parsed[0]
                torrent.seeders = tracker._int(entry.get("seeders") or entry.get("seeds"))
                out.append(torrent)
        except (ValueError, TypeError, OverflowError, RecursionError):
            continue
    return out


class AbtClient(tracker.TrackerClient):
    def __init__(self, base, apikey, download_path="/download.php", **kwargs):
        endpoints = tracker.Endpoints.build(config._tracker_url(base), "/api/search.php",
                                            config._abt_path(download_path))
        super().__init__(apikey, endpoints, "apikey", **kwargs)

    def _headers(self, extra=None):
        headers = {"User-Agent": self._user_agent} if self._user_agent else {}
        return {**headers, **(extra or {})}

    def _request(self, method, url, *args, **kwargs):
        # No download contract yet. Even the inherited download method must fail closed.
        if method != "POST" or url != self.endpoints.search_url:
            raise tracker.TrackerError("Only a search is available.")
        return super()._request(method, url, *args, **kwargs)

    def search(self, title, author=""):
        data = urlencode(build_search(self._session, title, author)).encode()
        body = self._request("POST", self.endpoints.search_url, data,
                             {"Content-Type": "application/x-www-form-urlencoded"})
        try:
            payload = json.loads(body or b'""')
        except (ValueError, RecursionError):
            raise self._bad_answer("unreadable response") from None
        if isinstance(payload, dict) and payload.get("error"):
            raise self._bad_answer("search refused")
        if payload not in ("", None) and _rows(payload) is None:
            raise self._bad_answer("unknown response format")
        results = parse_search(payload)
        self.backoff.ok()
        return results

    def test_search(self, title, author):
        if not self._session or not self.endpoints.search_url:
            return {"ok": False, "message": "Set the address and API key first."}
        try:
            results = self.search(title, author)
        except tracker.TrackerBackoff:
            return {"ok": False, "message": "Please wait before testing again."}
        except tracker.TrackerError:
            return {"ok": False, "message": "Search failed. Check the address, API key and account access."}
        message = f"{len(results)} results"
        if results:
            name = results[0].name
            if self._session in name or quote(self._session, safe="") in name:
                name = "[hidden]"
            message += f", first: {name[:200] or 'untitled'}"
        return {"ok": True, "message": message}


# Manual tests share spacing and backoff across requests, independently of the watcher.
_test_lock = threading.Lock()
_limiter = tracker.RateLimiter()
_backoff = tracker.Backoff()


def test_saved(state):
    from . import watcher

    with _test_lock:
        config.set_effective(state)
        settings = config.settings_effective(config.ABT_SETTING_KEYS)
        if settings["abt_enabled"] != "on" or not settings["abt_apikey"] or not settings["abt_url"]:
            return {"ok": False, "message": "Enable the source and set its address and API key first."}
        route = watcher.capture_route()
        if route.settings["tracker_home_ip"] or route.settings["tracker_expected_egress_ip"]:
            verdict, _, _ = watcher.WATCHER._egress_guard(state, route)
            if verdict in ("blocked", "unknown", "changed"):
                return {"ok": False, "message": "Check the outgoing IP address. No search was sent."}
        try:
            with route.checked():
                client = AbtClient(settings["abt_url"], settings["abt_apikey"], settings["abt_download_path"],
                                   proxy=route.settings["tracker_proxy"],
                                   user_agent=route.settings["tracker_user_agent"],
                                   limiter=_limiter, backoff=_backoff)
                return client.test_search("Dune", "Frank Herbert")
        except (RuntimeError, tracker.TrackerRouteChanged):
            return {"ok": False, "message": "Check the connection settings and try again."}

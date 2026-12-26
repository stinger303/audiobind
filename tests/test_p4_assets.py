"""P4: the stylesheet and the page scripts are separate, content-hashed, immutable, precompressed assets.

The pages must say the same thing as before: only where the bytes come from changed."""

import gzip
import hashlib
import http.client
import re
import unittest
from unittest import mock

from audiobind import web
from audiobind.config import CONFIG

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase

ONE_YEAR_CACHE = "public, max-age=31536000, immutable"
#: every page route that renders a shell, with the script (if any) it must reference
PAGES = ("/", "/settings", "/series", "/discover", web.wizard_mod.PATH)
ASSET_REF = re.compile(r'(?:href|src)="(/assets/[^"]+)"')


def source_of(path: str) -> bytes:
    """The bytes an asset path must serve, rebuilt from the module's own source strings."""
    by_name = {
        "styles": web.STYLES,
        "login": web.LOGIN_STYLES,
        "setup": web.SETUP_STYLES,
        "nav": web.NAV_SCRIPT,
        "library": web.SCRIPT,
        "settings": "\n".join(
            (web.SETTINGS_SCRIPT, web.ACCOUNT_SCRIPT, web.WATCHER_SCRIPT, web.LIBRARY_SCRIPT)
        ),
        "series": web.SERIES_SCRIPT,
        "discover": web.DISCOVER_SCRIPT,
        "wizard": web.WIZARD_SCRIPT,
    }
    name = path.rsplit("/", 1)[1].split(".")[0]
    return by_name[name].encode("utf-8")


class AssetRegistryTests(unittest.TestCase):
    def test_hash_is_derived_from_the_bytes(self):
        self.assertTrue(web.ASSETS)
        for path, asset in web.ASSETS.items():
            digest = hashlib.sha256(asset.body).hexdigest()[: web.ASSET_HASH_LEN]
            self.assertEqual(path, f"/assets/{asset.name}.{digest}.{path.rsplit('.', 1)[1]}")
            self.assertEqual(asset.body, source_of(path), path)

    def test_a_changed_byte_changes_the_url(self):
        one = web.Asset("x", "body{color:red}", "text/css", "css")
        two = web.Asset("x", "body{color:blue}", "text/css", "css")
        self.assertNotEqual(one.path, two.path)
        self.assertEqual(one.path, web.Asset("x", "body{color:red}", "text/css", "css").path)

    def test_the_main_page_sources_are_registered_whole(self):
        self.assertEqual(web.ASSETS[web.STYLES_HREF].body, web.STYLES.encode())
        self.assertEqual(web.ASSETS[web.NAV_SRC].body, web.NAV_SCRIPT.encode())
        self.assertEqual(web.ASSETS[web.LIBRARY_PAGE_SRC].body, web.SCRIPT.encode())

    def test_gzip_is_made_once(self):
        asset = web.Asset("once", "a{b:c}" * 500, "text/css", "css")
        with mock.patch.object(web.gzip, "compress", wraps=gzip.compress) as compress:
            first = asset.gzipped()
            for _ in range(5):
                self.assertIs(asset.gzipped(), first)
        self.assertEqual(compress.call_count, 1)
        self.assertEqual(gzip.decompress(first), asset.body)


class AssetAuthNoLockTests(unittest.TestCase):
    """audiobind-F03: a static asset is public, so deciding that must not read the credentials row
    (a SELECT under the global State lock) on every stylesheet and script request."""

    def handler(self, state):
        h = web.Handler.__new__(web.Handler)  # no socket: _auth_status only needs state and headers
        h.state = state
        h.headers = {}
        return h

    def test_an_asset_is_allowed_without_reading_the_credentials(self):
        state = mock.Mock()
        state.get_credentials.side_effect = AssertionError("credentials read for a static asset")
        for path in web.ASSETS:
            self.assertEqual(self.handler(state)._auth_status(path), 0, path)
        state.get_credentials.assert_not_called()

    def test_a_non_asset_still_reads_the_credentials(self):
        state = mock.Mock()
        state.get_credentials.return_value = None
        with mock.patch.object(CONFIG, "auth_token", ""):
            self.assertEqual(self.handler(state)._auth_status("/"), web.Handler.SETUP_NEEDED)
        state.get_credentials.assert_called_once_with()


class AssetRouteTests(LiveServerCase):
    def get(self, path, accept="", cookie=None, method="GET"):
        conn = http.client.HTTPConnection("127.0.0.1", CONFIG.web_port, timeout=10)
        headers = {"Cookie": self.cookie if cookie is None else cookie}
        if accept:
            headers["Accept-Encoding"] = accept
        conn.request(method, path, headers=headers)
        response = conn.getresponse()
        body = response.read()
        conn.close()
        return response, body

    def test_headers_and_bytes_of_every_asset_both_variants(self):
        for path, asset in web.ASSETS.items():
            for accept in ("", "gzip, deflate, br"):
                response, body = self.get(path, accept)
                label = f"{path} [{accept or 'identity'}]"
                self.assertEqual(response.status, 200, label)
                self.assertEqual(response.getheader("Cache-Control"), ONE_YEAR_CACHE, label)
                self.assertEqual(response.getheader("Vary"), "Accept-Encoding", label)
                self.assertEqual(response.getheader("Content-Type"), asset.content_type, label)
                self.assertEqual(int(response.getheader("Content-Length")), len(body), label)
                if accept:
                    self.assertEqual(response.getheader("Content-Encoding"), "gzip", label)
                    self.assertEqual(gzip.decompress(body), source_of(path), label)
                else:
                    self.assertIsNone(response.getheader("Content-Encoding"), label)
                    self.assertEqual(body, source_of(path), label)

    def test_content_types(self):
        self.assertEqual(web.ASSETS[web.STYLES_HREF].content_type, "text/css; charset=utf-8")
        self.assertEqual(web.ASSETS[web.NAV_SRC].content_type, "application/javascript; charset=utf-8")

    def test_a_gzip_refusal_gets_the_plain_bytes(self):
        response, body = self.get(web.STYLES_HREF, "gzip;q=0")
        self.assertIsNone(response.getheader("Content-Encoding"))
        self.assertEqual(response.getheader("Vary"), "Accept-Encoding")
        self.assertEqual(body, web.STYLES.encode())

    def test_repeat_requests_do_not_recompute_compression(self):
        asset = web.ASSETS[web.LIBRARY_PAGE_SRC]
        asset._gzip = None  # as if this asset had not been asked for yet
        with mock.patch.object(web.gzip, "compress", wraps=gzip.compress) as compress:
            for _ in range(4):
                response, body = self.get(web.LIBRARY_PAGE_SRC, "gzip")
                self.assertEqual(gzip.decompress(body), web.SCRIPT.encode())
            ours = [c for c in compress.call_args_list if c.args and c.args[0] == asset.body]
        self.assertEqual(len(ours), 1, "the same asset hash was compressed again")

    def test_dynamic_html_is_still_compressed_per_request(self):
        with mock.patch.object(web.gzip, "compress", wraps=gzip.compress) as compress:
            for _ in range(2):
                response, body = self.get("/series", "gzip")
                self.assertEqual(response.getheader("Content-Encoding"), "gzip")
                self.assertIn(b"<html", gzip.decompress(body))
        self.assertEqual(compress.call_count, 2)

    def test_vary_is_on_the_plain_and_the_compressed_dynamic_page(self):
        for accept in ("", "gzip"):
            response, _ = self.get("/series", accept)
            self.assertEqual(response.getheader("Vary"), "Accept-Encoding", accept or "identity")
        # a body that is never compressed (too small, or not text) does not vary
        response, _ = self.get("/api/nothing-here", "gzip")
        self.assertIsNone(response.getheader("Vary"))

    def test_head_matches_get(self):
        got, body = self.get(web.STYLES_HREF, "gzip")
        head, empty = self.get(web.STYLES_HREF, "gzip", method="HEAD")
        self.assertEqual(empty, b"")
        self.assertEqual(head.getheader("Content-Length"), got.getheader("Content-Length"))
        self.assertEqual(head.getheader("Cache-Control"), ONE_YEAR_CACHE)

    def test_a_stale_or_unknown_hash_is_404_and_not_cached(self):
        stale = re.sub(r"\.[0-9a-f]{16}\.", ".0000000000000000.", web.STYLES_HREF)
        for path in (stale, "/assets/nope.js", "/assets/", web.STYLES_HREF + "/"):
            response, _ = self.get(path)
            self.assertEqual(response.status, 404, path)
            self.assertNotIn("immutable", response.getheader("Cache-Control") or "", path)

    def test_assets_are_public_but_pages_are_not(self):
        response, body = self.get(web.STYLES_HREF, cookie="")
        self.assertEqual(response.status, 200)
        self.assertEqual(body, web.STYLES.encode())
        response, _ = self.get("/series", cookie="")
        self.assertEqual(response.status, 303)
        self.assertEqual(response.getheader("Location"), "/login?next=%2Fseries")  # F10

    def test_the_login_page_and_its_stylesheet_work_signed_out(self):
        response, body = self.get("/login", cookie="")
        self.assertEqual(response.status, 200)
        refs = ASSET_REF.findall(body.decode())
        self.assertIn(web.STYLES_HREF, refs)
        self.assertIn(web.LOGIN_STYLES_HREF, refs)
        for ref in refs:
            self.assertEqual(self.get(ref, cookie="")[0].status, 200, ref)


class SetupAssetsTests(LiveServerCase):
    signed_in = False

    def test_setup_page_and_assets_before_any_account_exists(self):
        conn = http.client.HTTPConnection("127.0.0.1", CONFIG.web_port, timeout=10)
        conn.request("GET", "/setup")
        page = conn.getresponse()
        html = page.read().decode()
        self.assertEqual(page.status, 200)
        refs = ASSET_REF.findall(html)
        self.assertEqual(refs, [web.STYLES_HREF, web.SETUP_STYLES_HREF])
        for ref in refs:
            conn.request("GET", ref)
            response = conn.getresponse()
            response.read()
            self.assertEqual(response.status, 200, ref)
        conn.close()


class RenderedPageTests(LiveServerCase):
    def page(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", CONFIG.web_port, timeout=10)
        conn.request("GET", path, headers={"Cookie": self.cookie})
        response = conn.getresponse()
        html = response.read().decode()
        conn.close()
        self.assertEqual(response.status, 200, path)
        return html

    def test_every_page_references_the_hashed_assets_and_inlines_no_code(self):
        for path in PAGES:
            html = self.page(path)
            refs = ASSET_REF.findall(html)
            self.assertIn(web.STYLES_HREF, refs, path)
            self.assertIn(f'<link rel="stylesheet" href="{web.STYLES_HREF}">', html, path)
            self.assertIn(f'<script src="{web.NAV_SRC}" defer></script>', html, path)
            scripts = [r for r in refs if r.endswith(".js")]
            self.assertGreaterEqual(len(scripts), 2, f"{path}: the shared script and the page's own")
            for ref in refs:
                self.assertIn(ref, web.ASSETS, f"{path} names an unregistered asset {ref}")
            # no <style> block and none of the script payload
            self.assertNotRegex(html, r"(?i)<style[\s>]", path)
            self.assertNotIn(web.STYLES[:400], html, path)
            for payload in (web.NAV_SCRIPT, web.SCRIPT, web.SERIES_SCRIPT, web.DISCOVER_SCRIPT,
                            web.SETTINGS_SCRIPT, web.WIZARD_SCRIPT):
                self.assertNotIn(payload[:400], html, path)
            # P5: nothing executable is inline at all; the per-page data is a JSON block
            self.assertEqual(re.findall(r"<script>(.*?)</script>", html, re.S), [], path)

    def test_library_page_keeps_its_data_inline_and_orders_scripts(self):
        html = self.page("/?status=all&q=x")
        self.assertIn('<script type="application/json" id="ab-data">', html)
        self.assertIn('"AB_QUERY": ', html)
        self.assertIn('"AB_STATUS": ', html)
        nav, page = html.index(web.NAV_SRC), html.index(web.LIBRARY_PAGE_SRC)
        self.assertLess(nav, page, "the shared script must run before the page's own")
        self.assertEqual(html.count("defer>"), 2)

    def test_rendered_pages_and_login_use_the_same_stylesheet_url(self):
        self.assertIn(f'href="{web.STYLES_HREF}"', web.render_login())
        self.assertIn(f'href="{web.STYLES_HREF}"', web.render_setup())
        for html in (web.render_login(), web.render_setup()):
            self.assertNotRegex(html, r"(?i)<(style|script)[\s>]")


if __name__ == "__main__":
    unittest.main()

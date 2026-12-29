"""AUDIT-P5: a Content-Security-Policy that says script-src 'self', and pages that live under it.

The policy is only worth sending if nothing a page needs is blocked, so these tests are in three parts:
the pages themselves carry no executable inline code (no on*= attribute, no inline <script> that runs, no
style="" attribute), the header is exactly the tightened string on every kind of response, and the
delegated handler script - the thing that replaced the 119 inline handlers - reaches the same page code
the inline attributes did. The last part runs the real served assets in node (skipped without node).
"""

import http.client
import pathlib
import re
import tempfile
import unittest
from urllib.parse import urlsplit

from audiobind import auth as auth_mod
from audiobind import web
from audiobind.state import State, UnitState

try:
    from live import LiveServerCase
    from p5harness import NODE, Tags, page_scripts, run
except ImportError:
    from tests.live import LiveServerCase
    from tests.p5harness import NODE, Tags, page_scripts, run

POLICY = (
    "default-src 'self'; script-src 'self'; script-src-attr 'none'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'"
)

REVIEW = UnitState(path="Child/Persuader", status="review", confidence="MEDIUM", title="Persuader",
                   hours=13.1, asin="B000TEST01")
DONE = UnitState(path="Child/61 Hours", status="converted", confidence="HIGH", title="61 Hours", hours=13.18)


def rendered_pages() -> dict[str, str]:
    """Every kind of page the app renders, over a small library."""
    from audiobind import wizard as wizard_mod

    pages: dict[str, str] = {}
    with tempfile.TemporaryDirectory() as tmp:
        state = State(pathlib.Path(tmp))
        try:
            state.save(REVIEW)
            state.save(DONE)
            state.create_credentials("tester", auth_mod.hash_password("test-password-123", iterations=1000))
            pages["library"] = web.render(state, "all")
            pages["library-attention"] = web.render(state, "attention")
            pages["library-table"] = web.render(state, "all", view_mode="table")
            pages["library-converted"] = web.render(state, "converted")
            for tab, _label in web.SETTINGS_TABS:
                pages[f"settings-{tab}"] = web.render_settings(state, tab)
            pages["series"] = web.render_series(state)
            pages["discover"] = web.render_discover(state)
            for step in range(1, wizard_mod.LAST_STEP + 1):
                pages[f"wizard-{step}"] = web.render_wizard(state, str(step))
        finally:
            state.close()
    pages["login"] = web.render_login()
    pages["login-error"] = web.render_login("Wrong username or password", "tester", legacy=True)
    pages["setup"] = web.render_setup()
    pages["setup-error"] = web.render_setup("Passwords do not match", "tester")
    return pages


class TestPagesCarryNoInlineCode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages = rendered_pages()

    def test_every_page_kind_was_rendered(self):
        for name in ("library", "settings-library", "settings-account", "series", "discover", "login",
                     "setup"):
            self.assertIn(name, self.pages)
            self.assertGreater(len(self.pages[name]), 500, name)

    def test_no_event_handler_attribute(self):
        for name, page in self.pages.items():
            for node in Tags(page).nodes:
                bad = [a for a in node["attrs"] if a.startswith("on")]
                self.assertEqual(bad, [], f"{name}: <{node['tag']}> carries {bad}")

    def test_no_inline_style_attribute_or_element(self):
        for name, page in self.pages.items():
            for node in Tags(page).nodes:
                self.assertNotIn("style", node["attrs"], f"{name}: <{node['tag']}> carries a style attribute")
                self.assertNotEqual(node["tag"], "style", f"{name}: inline <style>")

    def test_the_only_inline_script_is_data(self):
        for name, page in self.pages.items():
            for node in Tags(page).nodes:
                if node["tag"] != "script" or node["attrs"].get("src"):
                    continue
                self.assertEqual(node["attrs"].get("type"), "application/json",
                                 f"{name}: an executable inline <script>: {node['text'][:80]!r}")

    def test_no_javascript_url(self):
        for name, page in self.pages.items():
            for node in Tags(page).nodes:
                for key in ("href", "src", "action", "formaction"):
                    self.assertFalse(node["attrs"].get(key, "").strip().lower().startswith("javascript:"),
                                     f"{name}: <{node['tag']} {key}=javascript:>")

    def test_library_data_block_is_json_and_cannot_close_itself(self):
        import json

        with tempfile.TemporaryDirectory() as tmp:
            state = State(pathlib.Path(tmp))
            try:
                page = web.render(state, "all", query="</script><b>x\"&'")
            finally:
                state.close()
        blocks = [n for n in Tags(page).nodes if n["tag"] == "script" and n["attrs"].get("id") == "ab-data"]
        self.assertEqual(len(blocks), 1)
        data = json.loads(blocks[0]["text"])
        self.assertEqual(data["AB_QUERY"], "</script><b>x\"&'")
        # P8: the filters the address carries; ux-10: AB_REV, the revision the page was built from;
        # 2026-12-26-web-6: AB_CTL, the encode strip it drew
        self.assertEqual(sorted(data), ["AB_CTL", "AB_PAGES", "AB_QUERY", "AB_REV", "AB_SERIES",
                                        "AB_SORT_COLUMN", "AB_SORT_DIR", "AB_SOURCE", "AB_STATUS"])
        self.assertNotIn("</script><b>", page)

    def test_assets_build_no_handler_or_style_attribute(self):
        for path, asset in web.ASSETS.items():
            if not path.endswith(".js"):
                continue
            text = asset.body.decode("utf-8")
            self.assertIsNone(re.search(r"""\bon[a-z]+\s*=\s*[\\"']""", text), path)
            self.assertIsNone(re.search(r"""\bstyle\s*=\s*[\\"']""", text), path)
            self.assertNotIn("setAttribute('style'", text, path)
            self.assertNotIn('setAttribute("style"', text, path)
            self.assertNotRegex(text, r"\beval\(|new Function\(", path)

    def test_stylesheets_load_nothing_from_elsewhere(self):
        for path, asset in web.ASSETS.items():
            if path.endswith(".css"):
                text = asset.body.decode("utf-8")
                self.assertNotRegex(text, r"@import|url\(\s*['\"]?(?:https?:|//)", path)


class TestPolicyHeader(LiveServerCase):
    def get(self, path, method="GET", cookie=True, body=None):
        host = urlsplit(self.base)
        conn = http.client.HTTPConnection(host.hostname, host.port, timeout=10)
        headers = {"Origin": self.base}
        if cookie:
            headers["Cookie"] = self.cookie
        if body is not None:
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        response.read()
        result = (response.status, response.getheaders())
        conn.close()
        self.settle()
        return result

    def csp(self, headers):
        values = [v for k, v in headers if k.lower() == "content-security-policy"]
        self.assertEqual(len(values), 1, headers)
        return values[0]

    def test_constant_is_the_tightened_string(self):
        self.assertEqual(web.SECURITY_HEADERS_CSP, POLICY)
        self.assertNotIn("unsafe-inline", POLICY)
        self.assertNotIn("unsafe-eval", POLICY)

    def test_every_response_path_carries_it(self):
        css = next(p for p in web.ASSETS if p.endswith(".css"))
        paths = [
            ("GET", "/", True, None), ("GET", "/series", True, None), ("GET", "/settings", True, None),
            ("GET", "/settings?tab=account", True, None), ("GET", "/discover", True, None),
            ("GET", css, True, None), ("GET", css, False, None),
            ("GET", "/assets/nope.0000000000000000.js", True, None),
            ("GET", "/no-such-page", True, None), ("HEAD", "/", True, None), ("GET", "/healthz", False, None),
            ("GET", "/login", False, None), ("GET", "/", False, None), ("GET", "/settings", False, None),
            ("GET", "/api/state", False, None), ("POST", "/api/control", False, b"{}"),
            ("POST", "/login", False, b"{}"), ("POST", "/api/control", True, b"not json"),
        ]
        seen = set()
        for method, path, cookie, body in paths:
            status, headers = self.get(path, method, cookie, body)
            seen.add(status)
            self.assertEqual(self.csp(headers), POLICY, f"{method} {path} cookie={cookie} -> {status}")
        # the paths above really did cover a page, a redirect-or-401, and an error
        self.assertIn(200, seen)
        self.assertTrue(seen & {301, 302, 303, 307, 401}, seen)
        self.assertTrue(seen & {400, 404}, seen)


class TestPolicyHeaderBeforeSetup(LiveServerCase):
    signed_in = False

    def test_setup_and_login_pages_carry_it(self):
        host = urlsplit(self.base)
        for path in ("/", "/setup", "/login", "/assets/nope.0000000000000000.css"):
            conn = http.client.HTTPConnection(host.hostname, host.port, timeout=10)
            conn.request("GET", path)
            response = conn.getresponse()
            response.read()
            self.assertEqual(response.getheader("Content-Security-Policy"), POLICY, path)
            conn.close()
            self.settle()


@unittest.skipUnless(NODE, "node is not installed")
class TestDelegation(unittest.TestCase):
    """The delegated handlers, run for real: the page's served scripts on a fake DOM of its served tags."""

    @classmethod
    def setUpClass(cls):
        cls.pages = rendered_pages()

    @staticmethod
    def find(tags, **want):
        """Index of the first node whose tag/attributes match: attr=None means 'absent'."""
        for i, node in enumerate(tags.nodes):
            if "tag" in want and node["tag"] != want["tag"]:
                continue
            ok = True
            for key, value in want.items():
                if key == "tag":
                    continue
                key = key.rstrip("_").replace("_", "-")
                if value is None:
                    ok = ok and key not in node["attrs"]
                elif key == "class":
                    ok = ok and value in node["attrs"].get("class", "").split()
                else:
                    ok = ok and node["attrs"].get(key) == value
            if ok:
                return i
        raise AssertionError(f"no node matching {want}")

    def test_every_handler_text_parses_and_names_a_function_its_page_defines(self):
        delegate = web.DELEGATE_SCRIPT
        for name, page in self.pages.items():
            tags = Tags(page)
            texts = sorted({v for n in tags.nodes for k, v in n["attrs"].items()
                            if re.fullmatch(r"data-on-(click|change|input|keydown|submit|error)", k)})
            if not texts:
                continue
            parsed = run(tags.nodes, [delegate], [{"parse": texts}])["results"][0]["parse"]
            source = "\n".join(page_scripts(tags))
            for text, call in zip(texts, parsed, strict=True):
                self.assertIsNotNone(call, f"{name}: the dispatcher cannot parse {text!r}")
                self.assertRegex(source, rf"(?m)^(?:async )?function {call['name']}\(",
                                 f"{name}: {text!r} names a function the page does not declare")

    def test_the_inventory_of_handlers_is_the_converted_set(self):
        """Every page's handler attributes are one of the six event kinds; nothing else is dispatched."""
        kinds = set()
        for page in self.pages.values():
            for node in Tags(page).nodes:
                kinds |= {k for k in node["attrs"] if k.startswith("data-on-")}
        events = ("click", "change", "input", "keydown", "submit", "error")
        self.assertEqual(kinds, {f"data-on-{k}" for k in events})

    def test_a_top_bar_button_still_reaches_its_endpoint(self):
        page = self.pages["library"]
        tags = Tags(page)
        scan = self.find(tags, tag="button", id="ab-scanbtn")
        self.assertEqual(tags.nodes[scan]["attrs"]["data-on-click"], "act('scan')")
        out = run(tags.nodes, page_scripts(tags), [{"type": "click", "index": scan}])
        self.assertEqual(out["failed"], [])
        step = out["results"][0]
        self.assertEqual([(f["url"], f["body"], f["method"]) for f in step["fetches"]],
                         [("/api/control", {"action": "scan"}, "POST")])
        # abClickedButton() found the button that carried the attribute: it is the one that says "working"
        self.assertEqual(step["text"], "working…")
        self.assertTrue(step["disabled"])

    def test_a_click_on_something_inside_the_button_is_the_buttons_click(self):
        page = self.pages["library"]
        tags = Tags(page)
        scan = self.find(tags, tag="button", id="ab-scanbtn")
        tags.nodes.append({"tag": "span", "attrs": {}, "parent": scan, "text": ""})
        out = run(tags.nodes, page_scripts(tags), [{"type": "click", "index": len(tags.nodes) - 1}])
        self.assertEqual([f["body"] for f in out["results"][0]["fetches"]], [{"action": "scan"}])

    def test_arguments_are_what_the_inline_handler_passed(self):
        page = self.pages["library"]
        tags = Tags(page)
        nav = self.find(tags, tag="button", aria_expanded="false")
        self.assertEqual(tags.nodes[nav]["attrs"]["data-on-click"], "abNav(true)")
        row = self.find(tags, tag="tr", class_="urow")
        self.assertEqual(tags.nodes[row]["attrs"]["data-on-click"], "abOpenBook(this, event)")
        steps = [{"spy": "abNav"}, {"spy": "abOpenBook"}, {"spy": "abRowKey"},
                 {"type": "click", "index": nav}, {"type": "click", "index": row},
                 {"type": "keydown", "index": row, "extra": {"key": "Enter"}}]
        out = run(tags.nodes, [web.DELEGATE_SCRIPT], steps)["results"]
        self.assertEqual(out[3]["calls"], [["call", "abNav", [True]]])
        self.assertEqual(out[4]["calls"], [["call", "abOpenBook", ["el:tr", "event:click"]]])
        self.assertEqual(out[5]["calls"], [["call", "abRowKey", ["event:keydown", "el:tr"]]])

    def test_a_kebab_click_does_not_reach_the_row_behind_it(self):
        """The wrapper's inline stopPropagation() is data-stop-click: the row's own handler stays quiet."""
        tags = Tags(self.pages["library"])
        wrap = self.find(tags, tag="div", class_="ab-kebabwrap")
        self.assertIn("data-stop-click", tags.nodes[wrap]["attrs"])
        kebab = next(i for i, n in enumerate(tags.nodes) if n["parent"] == wrap and n["tag"] == "button")
        steps = [{"spy": "abMenuToggle"}, {"spy": "abOpenBook"}, {"type": "click", "index": kebab}]
        out = run(tags.nodes, [web.DELEGATE_SCRIPT], steps)["results"][2]
        self.assertEqual([c[1] for c in out["calls"]], ["abMenuToggle"])

    def test_a_disabled_button_does_nothing_and_a_return_of_false_cancels(self):
        page = self.pages["library"]
        tags = Tags(page)
        button = self.find(tags, tag="button", id="ab-modal-keep")
        self.assertIn("disabled", tags.nodes[button]["attrs"])
        steps = [{"spy": "abLegacyKeep"}, {"type": "click", "index": button}]
        self.assertEqual(run(tags.nodes, [web.DELEGATE_SCRIPT], steps)["results"][1]["calls"], [])
        settings = Tags(self.pages["settings-account"])
        form = self.find(settings, tag="form", data_acct="password")
        steps = [{"spy": "abAccountSubmit", "returns": False}, {"type": "submit", "index": form}]
        out = run(settings.nodes, [web.DELEGATE_SCRIPT], steps)["results"][1]
        self.assertEqual(out["calls"], [["call", "abAccountSubmit", ["el:form"]]])
        self.assertTrue(out["prevented"])

    def test_a_click_handler_that_returns_false_does_not_cancel_the_click(self):
        """An inline onclick="fn()" ignored fn's return value; only a submit handler's false means cancel."""
        tags = Tags(self.pages["library"])
        scan = self.find(tags, tag="button", id="ab-scanbtn")
        steps = [{"spy": "act", "returns": False}, {"type": "click", "index": scan}]
        out = run(tags.nodes, [web.DELEGATE_SCRIPT], steps)["results"][1]
        self.assertEqual(out["calls"], [["call", "act", ["scan"]]])
        self.assertFalse(out["prevented"])

    def test_a_form_that_returned_false_inline_is_still_kept_from_submitting(self):
        tags = Tags(self.pages["settings-library"])
        form = self.find(tags, tag="form", id="ab-settings-form")
        self.assertIn("data-prevent-submit", tags.nodes[form]["attrs"])
        steps = [{"spy": "abSaveSettings"}, {"type": "submit", "index": form}]
        out = run(tags.nodes, [web.DELEGATE_SCRIPT], steps)["results"][1]
        self.assertEqual(out["calls"], [["call", "abSaveSettings", []]])
        self.assertTrue(out["prevented"])

    def test_a_cover_that_fails_is_handled_where_error_does_not_bubble(self):
        tags = Tags(self.pages["library"])
        img = self.find(tags, tag="img", data_on_error="abCoverFail(this)")
        steps = [{"spy": "abCoverFail"}, {"type": "error", "index": img}]
        out = run(tags.nodes, [web.DELEGATE_SCRIPT], steps)["results"][1]
        self.assertEqual(out["calls"], [["call", "abCoverFail", ["el:img"]]])

    def test_only_app_owned_names_are_callable_and_text_is_never_evaluated(self):
        tags = Tags(self.pages["library"])
        texts = ["alert(1)", "eval('1')", "abNav(false); alert(1)", "abNav(false)", "window.abNav(false)",
                 "abX(this.value)", "act('scan')", "abWatchTest('qbit', 'ab-dc-test-fb')", "abNav(1+1)"]
        out = run(tags.nodes, [web.DELEGATE_SCRIPT], [{"parse": texts}])["results"][0]["parse"]
        self.assertEqual([bool(p) for p in out], [False, False, False, True, False, True, True, True, False])
        self.assertEqual(out[7], {"name": "abWatchTest", "n": 2})


if __name__ == "__main__":
    unittest.main()

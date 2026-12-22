"""2026-12-17-ux-7: a connection failure on the Series and Discover pages must restore the button and say why.

AB_DOWN, the "could not reach the daemon" sentence, was declared in the Library page's script only. The
Series and Discover scripts toast it from their .catch handlers, so a failed Want / Retry / Re-queue threw a
ReferenceError inside the handler: the button stayed disabled on "adding..." and no toast appeared. The
sentence now lives in NAV_SCRIPT, which every page loads.

These tests load the assets the server actually serves for each page (nav + page script) into a node ``vm``
context whose ``fetch`` rejects like a dropped connection, call each wishlist action, and check what the
person is left looking at.
"""

import json
import re
import shutil
import subprocess
import unittest

from audiobind import web

HARNESS = r"""
const vm = require('vm');
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const unhandled = [];
process.on('unhandledRejection', (e) => { unhandled.push(String(e && e.message || e)); });
function stub() {
  const f = function () { return stub(); };
  return new Proxy(f, {
    get(_t, k) {
      if (k === Symbol.toPrimitive) return () => '';
      if (k === 'then') return undefined;
      if (k === 'length') return 0;
      if (k === 'matches') return false;
      if (k === 'forEach') return () => {};
      if (k === Symbol.iterator) return function* () {};
      return stub();
    },
    set() { return true; },
    apply() { return stub(); },
  });
}
const toast = {textContent: '', classList: {add() {}, remove() {}}};
const document = {
  body: stub(), documentElement: stub(), activeElement: null, hidden: false, readyState: 'complete',
  addEventListener() {}, getElementById: (id) => (id === 'ab-toast' ? toast : null),
  // the Series page reads its revision stamp when it loads
  querySelector: (sel) => (sel === '[data-series-rev]' ? {dataset: {seriesRev: '1'}} : null),
  querySelectorAll: () => [], createElement: () => stub(),
};
const sandbox = {
  document, console, setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {},
  fetch: () => Promise.reject(new TypeError('Failed to fetch')),
  confirm: () => true, location: {href: '/', reload() {}, search: '', hash: '', pathname: '/'},
  history: stub(), sessionStorage: {getItem: () => null, setItem() {}, removeItem() {}},
  localStorage: {getItem: () => null, setItem() {}},
  matchMedia: () => ({matches: false, addEventListener() {}}), URL, URLSearchParams, AbortController,
  addEventListener() {}, navigator: stub(), IntersectionObserver: function () { return stub(); },
  MutationObserver: function () { return stub(); }, requestAnimationFrame: () => 0,
  innerHeight: 800, scrollY: 0, scrollTo() {}, getComputedStyle: () => stub(),
};
sandbox.window = sandbox;
vm.createContext(sandbox);
const loadErrors = [];
for (const src of input.scripts) {
  try { vm.runInContext(src, sandbox); } catch (e) { loadErrors.push(String(e && e.message || e)); }
}
const results = {};
(async () => {
  for (const [name, args] of input.calls) {
    toast.textContent = '';
    const row = {dataset: {asin: 'B000TEST01', status: 'not_found', slug: 's'},
                 querySelector: () => null, remove() {}};
    const btn = {textContent: 'Want', disabled: false, dataset: {series: 's'}, closest: () => row,
                 getAttribute: () => null, setAttribute() {}, removeAttribute() {},
                 classList: {add() {}, remove() {}}, replaceWith() {}};
    const before = unhandled.length;
    let threw = '';
    try { sandbox.__btn = btn; sandbox.__args = args; vm.runInContext(name + '(__btn, ...__args)', sandbox); }
    catch (e) { threw = String(e && e.message || e); }
    for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r));
    results[name] = {toast: toast.textContent, disabled: btn.disabled, label: btn.textContent, threw,
                     unhandled: unhandled.slice(before)};
  }
  const down = (() => { try { return vm.runInContext('AB_DOWN', sandbox); } catch (e) { return null; } })();
  process.stdout.write(JSON.stringify({loadErrors, results, down}) + '\n');
})();
"""


def page_assets(page_src: str) -> list[str]:
    return [web.ASSETS[src].body.decode("utf-8") for src in (web.NAV_SRC, page_src)]


@unittest.skipUnless(shutil.which("node"), "node is required to run the page-script tests")
class ConnectionFailureRestoresTheButton(unittest.TestCase):
    def run_page(self, page_src: str, calls: list) -> dict:
        request = json.dumps({"scripts": page_assets(page_src), "calls": calls})
        proc = subprocess.run([shutil.which("node"), "-e", HARNESS], input=request,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr[-3000:])
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(out["loadErrors"], [], "the page's scripts must load")
        return out

    def assert_explained(self, out: dict, name: str):
        got = out["results"][name]
        self.assertEqual(got["unhandled"], [], f"{name}: its .catch handler threw")
        self.assertEqual(got["threw"], "", name)
        self.assertTrue(got["toast"].startswith("Could not reach the daemon."),
                        f"{name}: toast was {got['toast']!r}")
        self.assertFalse(got["disabled"], f"{name}: the button stayed disabled")

    def test_series_wishlist_actions(self):
        names = ["abSeriesWant", "abSeriesWantAll"]
        out = self.run_page(web.SERIES_PAGE_SRC, [[n, []] for n in names] + [["abSeriesMark", [True]]])
        for name in names + ["abSeriesMark"]:
            self.assert_explained(out, name)
        self.assertEqual(out["results"]["abSeriesWant"]["label"], "Want", "the label comes back too")

    def test_discover_wishlist_actions(self):
        calls = [["abWant", ["search"]], ["abRetry", []], ["abRequeue", []]]
        out = self.run_page(web.DISCOVER_PAGE_SRC, calls)
        for name in ("abWant", "abRetry", "abRequeue"):
            self.assert_explained(out, name)
        self.assertEqual(out["results"]["abWant"]["label"], "Want")


class DeclaredOnceForEveryPage(unittest.TestCase):
    """Every page loads NAV_SCRIPT, so AB_DOWN is declared there and nowhere else: a second top-level
    ``const`` in a page script would be a redeclaration SyntaxError that kills that whole page script."""

    DECL = re.compile(r"^\s*(?:const|let|var)\s+AB_DOWN\b", re.M)

    def test_declared_in_nav_only(self):
        self.assertEqual(len(self.DECL.findall(web.NAV_SCRIPT)), 1)
        for src, asset in web.ASSETS.items():
            if src == web.NAV_SRC or not src.endswith(".js"):
                continue
            body = asset.body.decode("utf-8")
            self.assertEqual(self.DECL.findall(body), [], f"{asset.name} redeclares AB_DOWN")

    def test_every_page_that_uses_it_loads_nav(self):
        pages = {"library": web.LIBRARY_PAGE_SRC, "series": web.SERIES_PAGE_SRC,
                 "discover": web.DISCOVER_PAGE_SRC, "settings": web.SETTINGS_PAGE_SRC}
        templates = {"library": web.PAGE, "series": web.SERIES_PAGE, "discover": web.DISCOVER_PAGE,
                     "settings": web.SETTINGS_PAGE}
        for page, src in pages.items():
            if "AB_DOWN" not in web.ASSETS[src].body.decode("utf-8"):
                continue
            self.assertIn('<script src="{nav_src}" defer></script>', templates[page], page)
            tpl = templates[page]
            self.assertLess(tpl.index("{nav_src}"), tpl.index("{page_src}"), f"{page}: nav loads first")


if __name__ == "__main__":
    unittest.main()

import json
import shutil
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from audiobind import rebuildaudit, web
from audiobind.state import State, UnitState
from tests.live import LiveServerCase
from tests.settingspage import full_settings
from tests.test_rebuildaudit import COVER, META, make_m4b

ROUTE = "/api/library/rebuild"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class TestRebuildRoute(LiveServerCase):
    def publish(self, name, complete=True):
        folder = self.out / name
        folder.mkdir()
        make_m4b(folder / "book.m4b")
        (folder / "cover.jpg").write_bytes(COVER)
        if complete:
            (folder / "metadata.json").write_text(json.dumps(META), encoding="utf-8")
        self.state.save(UnitState(name, "converted", asin="B000000001", output=str(folder / "book.m4b")))

    def test_signed_in_get_returns_the_report(self):
        self.publish("Good")
        self.publish("Bare", complete=False)
        status, body = self.request(ROUTE, headers={})
        self.assertEqual(status, 200)
        self.assertEqual(body, rebuildaudit.report(self.state))
        self.assertEqual(body["published"], 2)
        self.assertEqual(body["counts"]["ok"], 1)
        self.assertEqual([entry["path"] for entry in body["offenders"]], ["Bare"])
        self.assertEqual(body["offenders"][0]["problems"], ["metadata_missing"])

    def test_empty_library_reports_zero_for_every_key(self):
        status, body = self.request(ROUTE, headers={})
        self.assertEqual(status, 200)
        self.assertEqual(body["published"], 0)
        self.assertEqual(set(body["counts"]), {*rebuildaudit.PROBLEMS, "ok"})
        self.assertEqual(sum(body["counts"].values()), 0)

    def test_get_only_and_not_a_post_route(self):
        self.assertNotIn(ROUTE, web.POST_ONLY_ROUTES)
        self.assertNotIn(ROUTE, web.ROUTE_SCOPES)
        self.assertEqual(web.route_scope("GET", ROUTE), "read")

    def test_get_writes_nothing(self):
        self.publish("Good")
        before = sorted(str(p.relative_to(self.root)) for p in self.out.rglob("*"))
        self.request(ROUTE, headers={})
        self.assertEqual(sorted(str(p.relative_to(self.root)) for p in self.out.rglob("*")), before)


class TestRebuildRouteSignedOut(LiveServerCase):
    signed_in = False

    def test_signed_out_is_refused_like_another_library_get(self):
        opener = urllib.request.build_opener(_NoRedirect)

        def status_of(path):
            try:
                with opener.open(self.base + path, timeout=10) as response:
                    return response.status
            except urllib.error.HTTPError as exc:
                exc.close()
                return exc.code

        refused = status_of(web.INDEX_STATUS_ROUTE)
        self.assertNotEqual(refused, 200)
        self.assertEqual(status_of(ROUTE), refused)


class TestRebuildSection(unittest.TestCase):
    def test_settings_library_tab_has_the_section_and_button(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = State(Path(tmp) / "state")
            try:
                page = full_settings(state, "library")
            finally:
                state.close()
        self.assertIn("<h3>Rebuild audit</h3>", page)
        self.assertIn('id="ab-rebuild-check" data-on-click="abRebuildAudit()">Check library files</button>',
                      page)
        self.assertIn('id="ab-rebuild-fb"', page)
        self.assertIn('id="ab-rebuild-result"', page)
        # the section sits after Backups
        self.assertLess(page.index('id="ab-backups"'), page.index('id="ab-rebuild"'))

    def test_script_calls_the_route_and_prints_the_all_clear(self):
        self.assertIn("async function abRebuildAudit()", web.WATCHER_SCRIPT)
        self.assertIn("fetch('/api/library/rebuild'", web.WATCHER_SCRIPT)
        self.assertIn("Every published book is self-describing.", web.WATCHER_SCRIPT)

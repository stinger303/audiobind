"""Regressions from the Library, Settings and Series usability audit."""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from audiobind import web

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.state import State, UnitState


class AuditUsabilityTests(unittest.TestCase):

    def test_exception_rows_open_the_book_and_keep_only_the_kebab(self):
        # LIBRARY-REDESIGN: the per-row detail buttons were the page's largest source of noise. The
        # row itself opens the book window (whose Overview holds the reason and the match), and the
        # kebab is the only control in the reading path.
        with tempfile.TemporaryDirectory() as temp, closing(State(Path(temp))) as state:
            for status in ("failed", "held", "review"):
                state.save(UnitState(path="Books/" + status, status=status, confidence="MEDIUM"))
            page = render_with_details(state)
        rows = re.findall(r'<tr class="urow".*?</tr>', page, re.S)
        for status in ("failed", "held", "review"):
            row = next(row for row in rows if f'data-group="{status}"' in row)
            self.assertNotIn("ab-row-detail", row)
            self.assertIn('data-on-click="abOpenBook(this, event)"', row)
            self.assertIn('aria-haspopup="menu"', row)
        self.assertIn('class="ab-detail-match" tabindex="-1"', page)
        self.assertIn('class="ab-detail-reason" tabindex="-1"', page)

    def test_match_cell_is_displayed_at_tablet_widths(self):
        tablet = web.STYLES.split("/* Library rows through 820 px */", 1)[-1]
        tablet = tablet.split("/* Expanded detail", 1)[0]
        self.assertTrue(tablet.startswith("\n@media(max-width:820px)"))
        rule = re.search(r'td\.ab-match\{([^}]+)\}', tablet).group(1)
        self.assertIn("display:flex", rule)
        self.assertIn('content:"Match"', tablet)

    def test_library_filters_wrap_on_phones(self):
        with tempfile.TemporaryDirectory() as temp, closing(State(Path(temp))) as state:
            page = render_with_details(state)
        # LIBRARY-REDESIGN: the one filter bar wraps to three columns, then two on a phone
        self.assertIn('<form id="ab-searchform" class="ab-filterbar"', page)
        self.assertIn(".ab-filterbar{flex-basis:100%;grid-template-columns:repeat(3,minmax(0,1fr))}",
                      web.STYLES)
        phone = web.STYLES.split("@media(max-width:480px){")[1]
        self.assertIn(".ab-filterbar{grid-template-columns:1fr 1fr}", phone)

    def test_missing_ingest_warning_has_main_pane_disclosure(self):
        with tempfile.TemporaryDirectory() as temp, closing(State(Path(temp))) as state:
            with mock.patch.object(web.ingest_mod, "configured_dir", return_value=temp + "/missing"):
                library = render_with_details(state)
                settings = web.render_settings(state)
        for page in (library, settings):
            main = page.split('<main class="ab-main">', 1)[1]
            self.assertIn("/missing</b> is missing", main)
            self.assertIn("<details><summary>How to mount this folder</summary>", main)
            self.assertIn("Mount the folder there", main)

    def test_preview_controls_explain_their_scope(self):
        with tempfile.TemporaryDirectory() as temp, closing(State(Path(temp))) as state:
            library = render_with_details(state)
            status = web.watcher_mod.WATCHER.status(state)
            status.update(configured=True, enabled=True)
            with mock.patch.object(web.watcher_mod.WATCHER, "status", return_value=status):
                watcher = web.render_watcher_section(state)
        self.assertIn(">Preview library conversions ", library)
        self.assertIn("Tracker downloads keep running as configured.", library)
        self.assertIn(">Preview tracker downloads ", watcher)
        self.assertIn("Library conversions keep running as configured.", watcher)

    def test_connection_tests_name_the_save_and_explain_failed_tests(self):
        for markup, button_ids in (
            (web._hardcover_section(), ("ab-hc-test",)),
            (web._download_client_fields(), ("ab-dc-test",)),
            (web._watch_test_and_save(), ("ab-watch-test-tracker",)),
            (web._wizard_step2(None, "localhost"), ("ab-wiz-test",)),
            (web._wizard_step4(None), ("ab-wiz-test",)),
        ):
            for button_id in button_ids:
                self.assertRegex(markup, rf'id="{button_id}"[^>]*>Save and test(?: [^<]+)?</button>')
            self.assertIn("saved even if the test fails", markup)

    def test_reset_lists_groups_and_lives_in_library_settings(self):
        label = "Reset conversion, scanning, catalog and Watcher limits and guard"
        with tempfile.TemporaryDirectory() as temp, closing(State(Path(temp))) as state:
            page = web.render_settings(state)
        library = page.split('id="ab-tab-library"', 1)[1].split('id="ab-tab-watcher"', 1)[0]
        self.assertIn(label + "</button>", library)
        self.assertIn(label + "?", web.SETTINGS_SCRIPT)
        self.assertIn("values from the container environment", library)

    def test_watcher_actions_precede_connection_disclosure(self):
        with tempfile.TemporaryDirectory() as temp, closing(State(Path(temp))) as state:
            status = web.watcher_mod.WATCHER.status(state)
            status.update(configured=True, enabled=True)
            with mock.patch.object(web.watcher_mod.WATCHER, "status", return_value=status):
                watcher = web.render_watcher_section(state)
        actions_at = watcher.index('class="ab-acct-row ab-watch-actions"')
        diagnostics_at = watcher.index("<details")
        self.assertLess(actions_at, diagnostics_at)
        # pass 3: the connection fields sit in the numbered tiles below the actions, each folded in its tile
        tracker = watcher.split('id="ab-tile-tracker"', 1)[1].split('id="ab-tile-session"', 1)[0]
        self.assertLess(actions_at, watcher.index('id="ab-tile-tracker"'))
        self.assertLess(tracker.index("Search request body"), tracker.index("</details>"))

    @unittest.skipUnless(shutil.which("node"), "requires Node.js")
    def test_first_poll_reloads_if_series_refresh_already_finished(self):
        with tempfile.TemporaryDirectory() as temp, closing(State(Path(temp))) as state:
            page = web.render_series(state)
            counts = web.snapshot(state)["counts"]
            before = web.snapshot(state)["rev"]
            state.series_cache_put("B000000001", True, {}, [])
            after = web.snapshot(state)["rev"]
        main = re.search(r'<main class="ab-main"([^>]*)>', page).group(1)
        baseline = re.search(r'data-series-rev="([^"]+)"', main)
        self.assertIsNotNone(baseline)
        self.assertEqual(baseline.group(1), before)
        browser = """
let reloads = 0;
let busy = false;
const document = {
  addEventListener() {},
  querySelector(selector) {
    if (selector === '[data-series-rev]') return {dataset: {seriesRev: baseline}};
    return busy;
  },
};
const window = {addEventListener() {}};
const location = {reload() { reloads++; }};
// abSeriesWatch asks the shared place-keeper to reload (the scroll mechanics live in NAV_SCRIPT and
// are covered by test_page_assets); what this test pins is WHEN the series watcher reloads.
function abReloadKeepPlace() { reloads++; }
function abPollStart() {}
function fetch() { return Promise.resolve({json: () => payload}); }
"""
        fixtures = f"const baseline = {json.dumps(before)};\n"
        fixtures += f"let payload = {json.dumps({'rev': before, 'counts': counts})};\n"
        checks = f"""
const settle = () => new Promise(resolve => setImmediate(resolve));
(async () => {{
  payload.rev = {json.dumps(after)};
  abSeriesWatch();
  await settle();
  if (reloads !== 1) process.exit(2);
  reloads = 0;
  busy = true;
  abSeriesWatch();
  await settle();
  if (reloads !== 0) process.exit(2);
  busy = false;
  abSeriesWatch();
  await settle();
  if (reloads !== 1) process.exit(3);
}})();
"""
        result = subprocess.run(
            ["node"], input=fixtures + browser + web.SERIES_SCRIPT + checks,
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_series_results_keep_actions_on_screen_on_phones(self):
        phone = web.STYLES.split("/* Expanded detail on phones */", 1)[-1]
        self.assertRegex(phone, r"\.ab-series-row\{[^}]*flex-wrap:wrap")
        self.assertRegex(phone, r"\.ab-series-meta\{[^}]*flex:1 1 calc\(100% - 104px\)")

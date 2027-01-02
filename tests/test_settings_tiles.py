"""Pass 2: the Settings tabs hold numbered tiles. The four tabs, their ?tab= links and the one form stay; each
tab's inside becomes tiles (Library), one hidden-source line (Watcher, review build), one unnumbered card
(Account) or one unnumbered Optional group (Advanced). The Library page keeps at most one Settings line."""

import pathlib
import re
import tempfile
import unittest
from contextlib import closing
from unittest import mock

from audiobind import config, overview, web

try:
    from settingspage import full_settings
except ImportError:
    from tests.settingspage import full_settings
from audiobind.config import CONFIG
from audiobind.state import State

try:
    from pageassets import inline_assets
except ImportError:
    from tests.pageassets import inline_assets

try:
    from live import LiveServerCase
    from test_series import book
except ImportError:
    from tests.live import LiveServerCase
    from tests.test_series import book

TABS = [name for name, _label in web.SETTINGS_TABS]

#: what must never reach the page in the review build
TRACKER_WORDS = re.compile(r"tracker|myanonamouse|\bmam\b", re.I)

#: a configured watcher, so the restorable Watcher tab would show every tracker field
TRACKER = {
    "tracker_url": "https://www.myanonamouse.net", "tracker_search_path": "/search.json",
    "tracker_search_body": '{"q": "{{title}}"}', "tracker_download_path": "/download.php",
    "tracker_cookie_name": "mam_id", "tracker_session": "TILE-SESSION", "qbit_user": "u", "qbit_pass": "p",
}


def panels(page: str) -> dict[str, str]:
    """Every tab panel's inner HTML (the active one and the hidden ones), keyed by tab."""
    found = {}
    for match in re.finditer(r'<div class="ab-tabpanel" id="ab-tab-(\w+)" data-tab="\w+"( hidden)?>', page):
        rest = page[match.end():]
        end = re.search(r'<div class="ab-tabpanel" id=|<div class="ab-editbar[ "]|</section>\s*</main>', rest)
        found[match.group(1)] = re.sub(r"</div>\s*$", "", rest[: end.start()])
    return found


def markup(page: str) -> str:
    """What the page renders: everything but the inline <style> and <script> source."""
    return re.sub(r"<(script|style)>.*?</\1>", "", page, flags=re.S)


def badges(html: str) -> list[int]:
    return [int(n) for n in re.findall(r'<span class="ab-ov-n" aria-hidden="true">(\d+)</span>', html)]


class SettingsCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = pathlib.Path(self.tmp.name)
        self.lib, self.out = root / "library", root / "output"
        self.lib.mkdir()
        self.out.mkdir()
        saved = (CONFIG.library_root, CONFIG.output_root, CONFIG.host_output)
        CONFIG.library_root, CONFIG.output_root, CONFIG.host_output = self.lib, self.out, ""
        self.addCleanup(self._restore, saved)
        for key, value in TRACKER.items():
            patcher = mock.patch.object(CONFIG, key, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        config._EFFECTIVE.clear()
        self.addCleanup(config._EFFECTIVE.clear)
        self.state = State(root / "state")
        self.addCleanup(self.state.close)

    @staticmethod
    def _restore(saved):
        CONFIG.library_root, CONFIG.output_root, CONFIG.host_output = saved

    def page(self, tab="library"):
        return full_settings(self.state, tab)


class TestNumbering(SettingsCase):
    def test_numbering_restarts_at_one_for_every_tab(self):
        page = self.page()
        by_tab = {tab: badges(html) for tab, html in panels(page).items()}
        self.assertEqual(sorted(by_tab), sorted(TABS))
        self.assertEqual(by_tab["library"], [1, 2, 3, 4])
        for tab, numbers in by_tab.items():
            self.assertEqual(numbers, list(range(1, len(numbers) + 1)), tab)
        # Account and Advanced are not a sequence; the Watcher has its own four (pass 3)
        self.assertEqual(by_tab["account"], [])
        self.assertEqual(by_tab["advanced"], [])
        self.assertEqual(by_tab["watcher"], [1, 2, 3, 4])

    def test_every_tile_set_numbers_from_one(self):
        first = overview.numbered([("a", "A", {}), ("b", "B", {})])
        second = overview.numbered([("c", "C", {})])
        self.assertEqual([t["number"] for t in first], [1, 2])
        self.assertEqual([t["number"] for t in second], [1])
        one = web.render_tiles("x", [{**t, "status": "green", "subtitle": "s", "body": ""} for t in first])
        two = web.render_tiles("y", [{**t, "status": "red", "subtitle": "s", "body": ""} for t in second])
        self.assertEqual(badges(one), [1, 2])
        self.assertEqual(badges(two), [1])


class TestLibraryTab(SettingsCase):
    def library(self):
        return panels(self.page())["library"]

    def test_four_tiles_in_order_then_one_optional_group(self):
        lib = self.library()
        names = re.findall(
            r'<span class="ab-ov-name"><span class="ab-ov-dot" aria-hidden="true"></span>([^<]+?) <', lib)
        self.assertEqual(names, ["Output folder", "Publishing rules", "Scanning", "Audiobookshelf"])
        self.assertEqual(lib.count('<details class="ab-ov-opt"'), 1)
        self.assertLess(lib.index('data-tile="scanning"'), lib.index('<details class="ab-ov-opt"'))

    def tile(self, key):
        lib = self.library()
        start = lib.index(f'id="ab-tile-{key}"')
        return lib[start: lib.index("</details></li>", start)]

    def test_subtitles_state_the_consequence(self):
        self.assertIn(f"Output folder · {self.out} · 0 books", self.tile("output"))
        CONFIG.output_root = pathlib.Path("")
        self.assertIn("not set, so finished books have nowhere to go", self.tile("output"))
        self.assertIn("Naming · Author/Series/1 - Title", self.tile("publishing"))
        self.assertRegex(self.tile("scanning"), r"Every \d+ min · CPU priority \d+")
        dry = mock.patch.object(type(web.CONTROL), "dry_run", new_callable=mock.PropertyMock,
                                return_value=True)
        with dry:
            self.assertIn("dry run on, so books are planned but nothing is written", self.tile("scanning"))

    def test_each_tile_holds_its_fields_in_place(self):
        output, publishing, scanning = self.tile("output"), self.tile("publishing"), self.tile("scanning")
        # Output folder is container-set: a Check (the write-and-delete probe), no Save
        self.assertIn("abOvCheck(this, 'library')", output)
        self.assertNotIn("abSaveTile(", output)
        self.assertNotIn("data-setting=", output)
        for key in ("output_format", "audio_bitrate"):
            self.assertIn(f'data-setting="{key}"', publishing)
        self.assertIn('id="ab-profile"', publishing)
        self.assertIn("Match Audiobookshelf layout", publishing)  # the naming layout preview
        self.assertIn("abSaveTile('ab-tile-publishing-body')", publishing)
        for key in ("scan_interval", "nice"):
            self.assertIn(f'data-setting="{key}"', scanning)
        self.assertIn('id="ab-scan-dry"', scanning)
        self.assertIn("abSaveTile('ab-tile-scanning-body')", scanning)

    def test_optional_group_holds_match_threshold_and_edition_tolerance(self):
        lib = self.library()
        opt = lib[lib.index('<details class="ab-ov-opt"'):]
        self.assertNotIn('<details class="ab-ov-opt" open', lib)  # collapsed
        self.assertEqual(badges(opt), [])  # unnumbered
        for key in ("auto_convert", "runtime_delta", "hardcover_evidence"):
            self.assertIn(f'data-setting="{key}"', opt)
        self.assertIn("abSaveTile('ab-opt-library-body')", opt)

    def test_tile_buttons_never_submit_the_form_and_save_settings_stays_the_one_filled_button(self):
        form = self.page().split('<form id="ab-settings-form"')[1].split("</form>")[0]
        for button in re.findall(r"<button[^>]*>", form):
            if "abSaveTile(" in button or "abOvCheck(" in button or "abTileDry(" in button:
                self.assertIn('type="button"', button)
                self.assertNotIn("ab-save", button)
        self.assertEqual(form.count('class="ab-save"'), 1)

    def test_a_tile_save_posts_only_its_own_settings(self):
        script = web.SETTINGS_SCRIPT
        self.assertIn("function abSaveTile(boxId)", script)
        self.assertIn("return abSaveSettings(boxId + '-fb', false, abTileKeys(boxId));", script)
        self.assertIn("[...box.querySelectorAll('[data-setting]')].map(w => w.dataset.setting)", script)
        self.assertIn("if (only && !only.has(key)) return;", script)


class TestWatcherTab(SettingsCase):
    def test_hidden_source_line_and_no_tracker_field(self):
        with mock.patch.object(web, "ACQUISITION_HIDDEN", True):
            page = self.page("watcher")
        watcher = panels(page)["watcher"]
        self.assertEqual(watcher.strip(),
                         '<p class="ab-ov-hidden" id="ab-acq-hidden">'
                         "Acquisition source — hidden in this review build.</p>")
        for key in config.WATCHER_SETTING_KEYS + ("expected_egress", "ip_updater", "vip", "download_client"):
            self.assertNotIn(f'data-setting="{key}"', markup(page), key)
        self.assertNotIn('id="watcher"', markup(page))
        self.assertNotIn("Check IP", markup(page))

    def test_no_tracker_or_mam_string_is_rendered_on_any_tab(self):
        with mock.patch.object(web, "ACQUISITION_HIDDEN", True), \
                mock.patch.object(CONFIG, "tracker_proxy", "socks5://vpn:1080"), \
                mock.patch.object(CONFIG, "tracker_home_ip", "203.0.113.9"):
            for tab in TABS:
                with self.subTest(tab=tab):
                    shown = markup(self.page(tab))
                    self.assertEqual(TRACKER_WORDS.findall(shown), [])
                    self.assertNotIn("TRACKER_PROXY", shown)

    def test_the_tracker_block_is_kept_and_one_line_restores_it(self):
        self.assertFalse(web.ACQUISITION_HIDDEN)
        page = self.page("watcher")
        watcher = panels(page)["watcher"]
        self.assertIn('id="watcher"', watcher)
        self.assertIn('data-setting="tracker_url"', watcher)
        self.assertNotIn("hidden in this review build", page)
        self.assertIn("<code>TRACKER_PROXY</code>", panels(page)["advanced"])
        self.assertIn("function abTestSession()", inline_assets(page))  # the watcher's script is still on the page


class TestAccountAndAdvanced(SettingsCase):
    def test_account_is_one_unnumbered_card_with_its_forms_unchanged(self):
        with mock.patch.object(self.state, "get_credentials",
                               return_value=mock.Mock(username="owner")):
            account = panels(self.page("account"))["account"]
        self.assertEqual(account.count('<div class="ab-ov-card">'), 1)
        self.assertEqual(badges(account), [])
        for marker in ('data-acct="password"', 'data-acct="username"', 'action="/logout"',
                       'data-on-submit="abAccountSubmit(this)"'):
            self.assertIn(marker, account)

    def test_advanced_is_the_unnumbered_optional_group(self):
        advanced = panels(self.page("advanced"))["advanced"]
        self.assertEqual(advanced.count('<details class="ab-ov-opt"'), 1)
        self.assertEqual(badges(advanced), [])
        self.assertNotIn('class="ab-ov-tile', advanced)
        self.assertIn('data-setting="region"', advanced)
        self.assertIn("abSaveTile('ab-opt-advanced-body')", advanced)


class TestTabSwitching(SettingsCase):
    def test_tabs_and_links_are_unchanged(self):
        self.assertEqual(web.SETTINGS_TABS, (("library", "Library"), ("watcher", "Watcher"),
                                             ("account", "Account"), ("advanced", "Advanced"),
                                             ("trash", "Trash")))
        bar = self.page("account").split('aria-label="Settings sections">')[1].split("</nav>")[0]
        self.assertEqual(re.findall(r'href="([^"]+)"', bar), [f"/settings?tab={t}" for t in TABS])

    def test_every_tab_renders_the_same_tiles_whichever_tab_is_active(self):
        """A tab switch only shows another panel: every panel is in every page, identical, so nothing typed in
        one tab is replaced when another is shown."""
        def stable(html):
            return re.sub(r'data-initial="[^"]*"', "", html)

        pages = {tab: panels(self.page(tab)) for tab in TABS}
        for tab in TABS:
            self.assertEqual(sorted(pages[tab]), sorted(TABS))
            for other in TABS:
                self.assertEqual(stable(pages[tab][other]), stable(pages["library"][other]), (tab, other))
        self.assertEqual(badges(pages["advanced"]["library"]), [1, 2, 3, 4])

    def test_switching_is_in_place_and_reruns_nothing(self):
        script = web.SETTINGS_SCRIPT
        fn = script.split("function abShowTab(name, push) {", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("p.hidden = p !== panel", fn)
        self.assertIn("history.pushState", fn)
        self.assertNotIn("location.reload", fn)
        self.assertNotIn("location.href =", fn)
        self.assertNotIn("abOvCheck", fn)
        self.assertIn("if (name && abShowTab(name, true)) ev.preventDefault();", script)
        self.assertIn("window.addEventListener('popstate'", script)
        # a Check runs only when its button is pressed: nothing calls it on load or on a tab switch
        calls = re.findall(r"abOvCheck\(", markup(self.page()) + script)
        self.assertEqual(len(calls), 1 + 1)  # one onclick + the definition
        # the dry-run switch flips in place too
        dry = script.split("function abTileDry(btn) {", 1)[1].split("\n}\n", 1)[0]
        self.assertNotIn("location.reload", dry)

    def test_anchor_into_a_closed_tile_opens_it(self):
        self.assertIn("function abOpenHash(", web.SETTINGS_SCRIPT)
        self.assertIn('id="library"', panels(self.page())["library"])  # the old #library anchor


class TestLibraryPage(SettingsCase):
    def render(self, **kwargs):
        with closing(State(pathlib.Path(self.tmp.name) / "lib-state")) as state:
            return web.render(state, **kwargs)

    def test_the_tile_block_is_gone_from_the_library_page(self):
        page = markup(self.render())
        for marker in ('id="ab-ov"', '<li class="ab-ov-tile', 'class="ab-ov-tiles"',
                       '<details class="ab-ov-opt"', "abOvCheck(", "data-ov-key="):
            self.assertNotIn(marker, page)
        self.assertNotIn('id="ab-ov-line"', page)  # all set: not even the line

    def test_one_line_linking_to_settings_when_something_is_unset(self):
        CONFIG.output_root = pathlib.Path("")
        # with no books the first-run checklist is the pointer (test_first_run_once); this is a library
        # that holds a book
        with closing(State(pathlib.Path(self.tmp.name) / "lib-state")) as state:
            state.save(book("Author/Book", "Book", "Author", "", ""))
        page = markup(self.render())
        self.assertEqual(page.count('id="ab-ov-line"'), 1)
        line = re.search(r'<p class="ab-ov-line" id="ab-ov-line">(.*?)</p>', page).group(1)
        self.assertIn("not set, so finished books have nowhere to go", line)
        self.assertIn('<a href="/settings?tab=library#ab-tile-output">Open Settings</a>', line)
        self.assertNotIn('<li class="ab-ov-tile', page)
        self.assertNotIn('id="ab-ov-line"', markup(self.render(status="review")))


class TestMobile(unittest.TestCase):
    def media(self):
        styles = web.OVERVIEW_STYLES
        return styles[styles.index("@media(max-width:640px){"):]

    def test_badge_and_name_share_the_first_row_and_the_subtitle_wraps_beneath(self):
        css = web.OVERVIEW_STYLES
        summary = css.split(".ab-ov-tile summary{", 1)[1].split("}", 1)[0]
        self.assertIn("grid-template-columns:auto minmax(0,1fr) auto", summary)
        self.assertIn("align-items:start", summary)
        badge = css.split(".ab-ov-n{", 1)[1].split("}", 1)[0]
        self.assertIn("grid-row:1", badge)
        self.assertIn("align-self:start", badge)
        self.assertIn("grid-row:1", css.split(".ab-ov-name{", 1)[1].split("}", 1)[0])
        sub = css.split(".ab-ov-sub{", 1)[1].split("}", 1)[0]
        self.assertIn("grid-row:2", sub)
        self.assertIn("overflow-wrap:anywhere", sub)

    def test_controls_are_44px_and_nothing_overflows_at_400px(self):
        media = self.media()
        self.assertIn(".ab-ov-row .btn{min-height:44px}", media)
        self.assertIn(".ab-ov-body select,.ab-ov-body input:not([type=checkbox])", media)
        self.assertIn("min-height:44px}", media)
        opt = web.OVERVIEW_STYLES.split(".ab-ov-opt>summary{", 1)[1].split("}", 1)[0]
        self.assertIn("min-height:44px", opt)
        self.assertIn(".ab-ov-body .ab-in,.ab-ov-body textarea{max-width:100%;box-sizing:border-box}",
                      web.OVERVIEW_STYLES)
        self.assertIn("min-width:0", web.OVERVIEW_STYLES.split(".ab-ov-tile{", 1)[1].split("}", 1)[0])


class TestLiveTabs(LiveServerCase):
    def test_every_query_value_still_lands_on_its_tab(self):
        import urllib.request
        for query, tab in (("?tab=watcher", "watcher"), ("?tab=ADVANCED", "advanced"), ("?tab=x", "library"),
                           ("", "library")):
            with self.subTest(query=query):
                with urllib.request.urlopen(self.base + "/settings" + query, timeout=10) as response:
                    page = response.read().decode()
                self.assertIn(f'<div class="ab-tabpanel" id="ab-tab-{tab}" data-tab="{tab}">', page)


if __name__ == "__main__":
    unittest.main()

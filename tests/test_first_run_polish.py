"""0.20.0-dev1: first-run polish - template, channel default, one-book series, clickable rows."""

import os
import pathlib
import re
import tempfile
import unittest
from unittest import mock

from audiobind import config as config_mod, series, web, wizard
from audiobind.control import CONTROL
from audiobind.state import State

try:
    from pageassets import inline_assets
except ImportError:
    from tests.pageassets import inline_assets

try:
    from test_first_run_checklist import FreshInstall
    from test_series import FIVE, book, entry, store
except ImportError:
    from tests.test_first_run_checklist import FreshInstall
    from tests.test_series import FIVE, book, entry, store

ROOT = pathlib.Path(__file__).resolve().parent.parent
TEMPLATE = (ROOT / "templates" / "audiobind.xml").read_text()


def config_line(target):
    return re.search(rf'<Config [^>]*Target="{target}"[^>]*>', TEMPLATE).group(0)


class TestTemplate(unittest.TestCase):
    def test_access_token_is_advanced_masked_and_leads_with_the_upgrade_case(self):
        line = config_line("AUTH_TOKEN")
        self.assertIn('Display="advanced"', line)
        self.assertIn('Mask="true"', line)
        description = re.search(r'Description="([^"]*)"', line).group(1)
        self.assertTrue(description.startswith("Only for upgrading"))
        self.assertNotIn("Deprecated", description)

    def test_channels_default_to_stereo(self):
        line = config_line("AUDIO_CHANNELS")
        self.assertIn('Default="2"', line)
        self.assertIn("1 = mono, 2 = stereo. Stereo keeps the source layout; mono halves the file size.", line)
        self.assertRegex(TEMPLATE, r'Target="AUDIO_CHANNELS"[^>]*>2</Config>')

    def test_repository_tracks_latest_so_unraid_offers_updates(self):
        # Deliberately :latest, not a pinned x.y.z - see docs/PUBLISHING.md. A pinned tag never
        # changes digest and nothing rewrites the stored template in /boot, so Unraid offered no
        # update from :0.21.0 to 0.22.0. Do not "fix" this back to a pinned version.
        repo = re.search(r"<Repository>([^<]+)</Repository>", TEMPLATE).group(1)
        self.assertEqual(repo, "ghcr.io/stinger303/audiobind:latest")
        changes = re.search(r"<Changes>\s*(.*?)</Changes>", TEMPLATE, re.S).group(1)
        self.assertRegex(changes.splitlines()[0], r"^### \d+\.\d+\.\d+$")


class TestChannelsDefault(unittest.TestCase):
    def load(self, **env):
        clean = {k: v for k, v in os.environ.items() if k != "AUDIO_CHANNELS"}
        clean.update(env)
        with mock.patch.dict(os.environ, clean, clear=True):
            return config_mod.Config.from_env()

    def test_default_is_stereo(self):
        self.assertEqual(self.load().audio_channels, 2)
        self.assertEqual(config_mod.Config().audio_channels, 2)

    def test_env_one_still_wins(self):
        self.assertEqual(self.load(AUDIO_CHANNELS="1").audio_channels, 1)

    def test_compose_default_matches(self):
        self.assertIn("AUDIO_CHANNELS=2", (ROOT / "docker-compose.yml").read_text())


class OneBookCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        patcher = mock.patch.object(series.REFRESHER, "schedule", return_value=False)
        self.scheduled = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.dir.cleanup)
        self.addCleanup(self.state.close)

    def names(self):
        return [v["name"] for v in series.aggregate(self.state)["series"]]


class TestOneBookSeries(OneBookCase):
    def test_one_book_with_a_multi_entry_catalog_appears(self):
        self.state.save(book("Lee Child/Reacher/1", "Book 1", seq="1"))
        store(self.state, "Jack Reacher", "Lee Child", FIVE)
        view = series.aggregate(self.state)["series"][0]
        self.assertEqual((view["owned"], view["total"], view["have"]), (1, 5, 1))

    def test_one_book_with_a_one_entry_catalog_is_hidden(self):
        self.state.save(book("Jo Nesbo/Solo/1", "Solo", "Jo Nesbo", "Solo", "1"))
        store(self.state, "Solo", "Jo Nesbo", [entry("1", "B0SOLO0001", "Solo")])
        self.assertEqual(self.names(), [])

    def test_unfetched_listing_still_shows_the_card_without_a_total(self):
        self.state.save(book("Jo Nesbo/Harry Hole/4", "Redbreast", "Jo Nesbo", "Harry Hole", "4"))
        view = series.aggregate(self.state)["series"][0]
        self.assertEqual(view["source"], series.SOURCE_PENDING)
        self.assertFalse(view["known"])
        self.assertIsNone(view["total"])

    def test_one_book_not_found_or_unreachable_is_hidden(self):
        self.state.save(book("a/b/1", "Only", "Auth", "Guessed Name", "1"))
        key = series.group_key("Guessed Name", "Auth")
        self.state.series_cache_put(key, False, {"reason": "not_found"}, [])
        self.assertEqual(self.names(), [])
        self.state.series_cache_put(key, False, {"reason": "unreachable"}, [])
        self.assertEqual(self.names(), [])

    def test_two_books_without_a_listing_stay(self):
        self.state.save(book("a/b/1", "One", "Auth", "Guessed Name", "1"))
        self.state.save(book("a/b/2", "Two", "Auth", "Guessed Name", "2"))
        self.state.series_cache_put(series.group_key("Guessed Name", "Auth"), False, {"reason": "not_found"}, [])
        self.assertEqual(self.names(), ["Guessed Name"])

    def test_multi_book_series_sort_before_single_book_ones(self):
        self.state.save(book("a/1", "A1", "Zed", "Alpha Single", "1"))
        store(self.state, "Alpha Single", "Zed", [entry(str(n), f"B0A00000{n}", f"A{n}") for n in (1, 2, 3, 4)])
        for n in (1, 2):
            self.state.save(book(f"b/{n}", f"B{n}", "Yan", "Zulu Pair", str(n)))
        store(self.state, "Zulu Pair", "Yan", [entry(str(n), f"B0Z00000{n}", f"Z{n}") for n in (1, 2)])
        self.assertEqual(self.names(), ["Zulu Pair", "Alpha Single"])

    def test_every_held_series_is_queued_for_a_lookup(self):
        self.state.save(book("Jo Nesbo/Harry Hole/4", "Redbreast", "Jo Nesbo", "Harry Hole", "4"))
        series.aggregate(self.state)
        jobs = self.scheduled.call_args[0][1]
        self.assertEqual([j["name"] for j in jobs], ["Harry Hole"])


class TestRowMarkup(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.addCleanup(self.dir.cleanup)
        self.addCleanup(self.state.close)
        self.state.save(book("Author/Book", "Book", "Author", "", ""))

    def test_row_is_keyboard_reachable_and_opens_a_dialog(self):
        # LIBRARY-REDESIGN: the row opens the book window (a dialog); nothing expands, so there is no
        # aria-expanded and no caret
        page = web.render(self.state)
        row = page.split('<tr class="urow"')[1].split(">", 1)[0]
        for fragment in ('tabindex="0"', 'aria-haspopup="dialog"',
                         'onkeydown="abRowKey(event,this)"', 'onclick="abOpenBook(this, event)"'):
            self.assertIn(fragment, row)
        self.assertNotIn("aria-expanded", row)
        self.assertNotIn("ab-rowcaret", page)
        self.assertRegex(page, r'<div id="ab-bookwin" class="ab-bookwin" hidden>')

    def test_css_and_script_open_the_book_from_click_and_keys(self):
        page = inline_assets(web.render(self.state))
        self.assertIn(".ab-tbl tbody tr.urow{cursor:pointer}", page)
        opener = page.split("function abOpenBook(row, ev, tab)")[1].split("function abCloseBook")[0]
        self.assertNotIn("window.event", opener)  # non-standard; Firefox has no window.event
        self.assertIn("ev.target.closest('a,button,input,select,textarea')", opener)
        self.assertIn("abOpenBook(row, null)", page.split("function abRowKey")[1].split("\n}\n")[0])
        key = page.split("function abRowKey")[1].split("\n}\n")[0]
        self.assertIn("'Enter'", key)
        self.assertIn("' '", key)
        self.assertIn("ev.target !== row", key)  # a key on the kebab does not open the book
        self.assertIn('class="ab-kebabwrap" onclick="event.stopPropagation()"', page)


class TestWizardReachableOnAFreshInstall(FreshInstall):
    """Item 2: the guide is one click from a zero-book Library page, and the Watcher tab is unchanged."""

    def test_no_zero_book_state_renders_neither_the_checklist_nor_the_button(self):
        for lib in (False, True):
            for out in (False, True):
                for scanning in (False, True):
                    for paused in (False, True):
                        for finished in (False, True):
                            case = dict(lib=lib, out=out, scanning=scanning, paused=paused, finished=finished)
                            with self.subTest(**case):
                                self.unmount()
                                self.mount(lib, out)
                                if finished:
                                    self.state.finish_run(self.state.start_run(), 0, 0, 0, 0)
                                prog = {"scanning": scanning, "done": 0, "total": 0}
                                with mock.patch.object(CONTROL, "scan_progress", return_value=prog), \
                                        mock.patch.object(type(CONTROL), "scanning", scanning), \
                                        mock.patch.object(type(CONTROL), "paused", paused):
                                    page = web.render(self.state)
                                self.assertIn('id="ab-first"', page)
                                self.assertRegex(page, r'<a class="btn[^"]*" id="ab-wiz-open" '
                                                       r'href="/setup/downloading">Set up downloading</a>')

    def test_scan_now_is_never_live_while_a_scan_runs_or_the_queue_is_paused(self):
        self.mount()
        for scanning, paused in ((True, False), (False, True)):
            with mock.patch.object(type(CONTROL), "scanning", scanning), \
                    mock.patch.object(type(CONTROL), "paused", paused):
                self.assertRegex(web.render(self.state), r'id="ab-first-scan"[^>]* disabled>Scan now')

    def test_the_watcher_tab_button_is_what_it_was(self):
        self.assertEqual(
            web._wizard_open_button(),
            '<div class="ab-acct-row ab-wiz-open"><a class="btn ab-save" id="ab-wiz-open" '
            'href="/setup/downloading">Set up downloading</a><span class="ab-acct-who">A short guide, one '
            "question at a time. It fills in the same fields as below.</span></div>")
        self.assertIn('ab-wiz-open" hidden>', web._wizard_open_button(hidden=True))
        watcher = web.render_settings(self.state, tab="watcher")
        self.assertIn('id="ab-wiz-open"', watcher)


class WizardStep0(FreshInstall):
    def page(self, step=None, mode=""):
        if mode:
            self.state.set_meta(wizard.META_MODE, mode)
        return web.render_wizard(self.state, step)

    @staticmethod
    def title(page):
        return re.search(r'id="ab-wiz-title">([^<]*)<', page).group(1)

    @staticmethod
    def bar(page):
        return re.search(r'<ol class="ab-wiz-steps">.*?</ol>', page, re.S).group(0)


class TestStepZeroFolders(WizardStep0):
    def test_a_fresh_install_opens_on_your_folders(self):
        page = self.page()
        self.assertEqual(self.title(page), "Your folders")
        self.assertEqual(wizard.read(self.state)["step"], 0)
        self.assertIn(f'href="{wizard.PATH}?step=1">Next: how books arrive</a>', page)

    def test_it_says_the_same_sentences_as_the_library_checklist(self):
        for lib, out in ((False, False), (True, False), (True, True)):
            with self.subTest(library=lib, output=out):
                self.unmount()
                self.mount(lib, out)
                rows, _ok = web._folder_rows()
                self.assertIn(rows, self.page(0))
                self.assertIn(rows, web.render(self.state), "and the Library page uses the very same rows")

    def test_a_problem_says_what_to_do_and_never_blocks_the_next_step(self):
        page = self.page("0")
        text = re.sub(r"<[^>]+>", "", page)
        self.assertIn("\u2192 Library path \u2192 pick the folder your audiobooks are in \u2192 Apply.", text)
        self.assertIn("\u2192 Output path \u2192 pick a folder for the finished books", text)
        self.assertIn("Applying restarts the container.", page)
        self.assertIn('id="ab-wiz-next"', page)

    def test_when_both_folders_are_fine_it_says_ready_and_nothing_about_restarting(self):
        self.mount()
        page = self.page("0")
        self.assertEqual(page.count('class="ab-wiz-word">Ready</b>'), 2)
        self.assertNotIn("Applying restarts", page)

    def test_it_is_open_to_every_answer_and_the_heading_is_not_step_zero(self):
        for mode in ("", wizard.MODE_LIBRARY, wizard.MODE_FILES, wizard.MODE_TRACKER):
            with self.subTest(mode=mode):
                self.state.set_meta(wizard.META_MODE, mode)
                page = self.page("0")
                self.assertEqual(self.title(page), "Your folders")
                self.assertNotIn("Step 0", page)

    def test_no_environment_variable_name_in_the_copy(self):
        text = re.sub(r"<[^>]+>", "", self.page("0"))
        for name in ("OUTPUT_ROOT", "LIBRARY_ROOT", "INGEST_DIR", "PUID", "PGID"):
            self.assertNotIn(name, text)


class TestRenumberStaysConsistent(WizardStep0):
    def test_the_tables_agree_with_each_other(self):
        numbers = [n for n, _ in wizard.STEPS]
        self.assertEqual(numbers, list(range(wizard.FIRST_STEP, wizard.LAST_STEP + 1)))
        self.assertEqual(wizard.BUILT, tuple(numbers))
        self.assertEqual(wizard.DONE, wizard.LAST_STEP + 1)
        self.assertEqual(wizard.FIRST_STEP, 0)
        self.assertEqual(dict(wizard.STEPS)[0], "Your folders")
        self.assertEqual([name for n, name in wizard.STEPS if n], [
            "How books arrive", "Download client", "The address the tracker sees", "Your tracker"])

    def test_the_indicator_links_every_step_and_done_in_the_tracker_flow(self):
        self.state.set_meta(wizard.META_MODE, wizard.MODE_TRACKER)
        bar = self.bar(self.page("2"))
        for number, name in wizard.STEPS:
            self.assertIn(wizard.INDICATOR_LABELS.get(number, name), bar)  # step 0 prints "Start"
            if number != 2:
                self.assertIn(f'href="{wizard.PATH}?step={number}"', bar)
        self.assertIn(f'href="{wizard.PATH}?step=done"', bar)
        self.assertEqual(bar.count("<a "), len(wizard.STEPS) - 1 + 1)

    def test_every_step_in_the_range_answers_and_lands_on_itself(self):
        self.state.set_meta(wizard.META_MODE, wizard.MODE_TRACKER)
        for number, name in wizard.STEPS:
            with self.subTest(step=number):
                self.assertEqual(wizard.resolve_step(str(number), wizard.MODE_TRACKER, 0), number)
                heading = self.title(self.page(str(number)))
                want = name if number == 0 else f"Step {number} of 4: {name}"
                self.assertEqual(heading, want)
        self.assertEqual(self.title(self.page("done")), "Done")

    def test_an_old_bookmark_to_the_last_step_lands_on_the_last_step(self):
        self.state.set_meta(wizard.META_MODE, wizard.MODE_TRACKER)
        self.assertEqual(self.title(self.page("4")), "Step 4 of 4: Your tracker")
        self.assertEqual(self.title(self.page("5")), "Done")

    def test_a_step_stored_by_an_older_build_still_means_the_same_screen(self):
        self.state.set_meta(wizard.META_MODE, wizard.MODE_TRACKER)
        for stored, want in ((1, "Step 1 of 4: How books arrive"), (2, "Step 2 of 4: Download client"),
                             (3, "Step 3 of 4: The address the tracker sees"),
                             (4, "Step 4 of 4: Your tracker"), (5, "Done")):
            with self.subTest(stored=stored):
                self.state.set_meta(wizard.META_STEP, stored)
                self.assertEqual(wizard.read(self.state)["step"], stored)
                self.assertEqual(self.title(self.page()), want)

    def test_garbage_in_the_store_or_the_address_bar_never_crashes_and_lands_on_the_first_step(self):
        self.state.set_meta(wizard.META_MODE, wizard.MODE_TRACKER)
        for stored in (99, -1, 6, "x", True, 2.5, None, [3]):
            with self.subTest(stored=stored):
                self.state.set_meta(wizard.META_STEP, stored)
                self.assertEqual(wizard.read(self.state)["step"], 0)
                self.assertEqual(self.title(self.page()), "Your folders")
        for asked in ("99", "-1", "6", "x", "2.5", "%00", "", "4 "):
            with self.subTest(asked=asked):
                self.assertIn(self.title(self.page(asked)), {"Your folders", "Step 4 of 4: Your tracker"})

    def test_without_the_tracker_answer_only_the_folders_and_step_one_exist(self):
        for mode in ("", wizard.MODE_LIBRARY, wizard.MODE_FILES):
            with self.subTest(mode=mode):
                self.assertEqual(wizard.resolve_step("0", mode, 1), 0)
                for asked in ("1", "2", "3", "4", "done", "5"):
                    self.assertEqual(wizard.resolve_step(asked, mode, 1), 1)

    def test_the_short_route_indicator_is_folders_then_step_one_then_done(self):
        self.state.set_meta(wizard.META_MODE, wizard.MODE_LIBRARY)
        bar = self.bar(self.page("0"))
        self.assertEqual(re.findall(r'<li class="(ab-\w+)"', bar), ["ab-on", "ab-ahead", "ab-later"])
        self.assertEqual(bar.count("<a "), 1)
        self.assertEqual(self.title(self.page("1")), "Done")
        bar = self.bar(self.page("1"))
        self.assertEqual(re.findall(r'<li class="(ab-\w+)"', bar), ["ab-done", "ab-done", "ab-on"])

    def test_remembering_the_step_writes_once_and_a_reload_writes_nothing(self):
        self.page("0")
        with mock.patch.object(self.state, "set_meta") as write:
            self.page("0")
            self.page()
        write.assert_not_called()

    def test_what_the_review_build_hides_is_not_touched(self):
        self.state.set_meta(wizard.META_MODE, wizard.MODE_TRACKER)
        shown = self.title(self.page("2"))
        with mock.patch.object(web, "ACQUISITION_HIDDEN", True):
            self.assertEqual(self.title(self.page("2")), shown)

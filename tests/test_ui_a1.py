"""UI pass A1: confirmations before destructive actions, feedback on every control, form and
accessibility semantics. These pin the rendered markup/script; there is no browser in CI."""

import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from audiobind import web
from audiobind.state import State


def js(name):
    return getattr(web, name)


def body_of(src, name):
    """The text of one top-level ``function name(`` in a script, up to the next top-level function."""
    start = src.index(f"function {name}(")
    nxt = re.search(r"\n(?:function |let |const |document\.|window\.|//)", src[start + 10:])
    return src[start : start + 10 + nxt.start()] if nxt else src[start:]


class TestConfirmations(unittest.TestCase):
    def test_convert_anyway_names_the_book_and_confirms(self):
        fn = body_of(js("SCRIPT"), "abUnitAction")
        self.assertIn("action === 'force'", fn)
        self.assertIn("confirm(", fn)
        self.assertIn("abBookTitle(", fn)
        # the confirm comes before anything is sent
        self.assertLess(fn.index("confirm("), fn.index("fetch("))

    def test_rematch_all_confirms(self):
        fn = body_of(js("SCRIPT"), "act")
        self.assertIn("'recheck'", fn)
        self.assertIn("confirm(", fn)

    def test_stop_says_it_also_pauses(self):
        fn = body_of(js("SCRIPT"), "stop_now")
        self.assertIn("stay paused until you press Resume", fn)

    def test_reset_defaults_confirms_first(self):
        fn = body_of(js("SETTINGS_SCRIPT"), "abResetSettings")
        self.assertLess(fn.index("confirm("), fn.index("fetch("))

    def test_no_stray_apostrophes_in_confirm_strings(self):
        # an unescaped ' inside a '...' JS string breaks the whole script block
        for name in ("SCRIPT", "SETTINGS_SCRIPT"):
            for line in js(name).splitlines():
                if "confirm(" in line or re.match(r"\s+'[A-Z][^']*'\s*\+?\s*$", line):
                    self.assertEqual((line.count("'") - line.count("\\'")) % 2, 0, line)


class TestControlFeedback(unittest.TestCase):
    def test_controls_share_one_helper_that_reports_failure(self):
        src = js("SCRIPT")
        fn = body_of(src, "abControl")
        self.assertIn("working", fn)
        self.assertIn("out.ok", fn)
        self.assertIn("abToast(", fn)
        for name in ("act", "stop_now", "dry"):
            self.assertIn("abControl(", body_of(src, name))
            self.assertNotIn("location.reload()", body_of(src, name))

    def test_use_this_edition_reports_a_refusal(self):
        fn = body_of(js("SCRIPT"), "abApplyEdition")
        self.assertIn("out.ok", fn)
        self.assertIn("abToast(", fn)


class TestModalSemantics(unittest.TestCase):
    def test_every_modal_is_modal_and_described(self):
        for tpl in (web.PAGE, web.SETTINGS_PAGE):
            self.assertIn('role="dialog" aria-modal="true"', tpl)
            self.assertIn('aria-describedby="ab-modal-warning"', tpl)
            self.assertIn('id="ab-modal-warning"', tpl)

    def test_tab_stays_inside_an_open_modal(self):
        nav = web.NAV_SCRIPT
        self.assertIn("e.key !== 'Tab'", nav)
        self.assertIn("getElementById('ab-modal')", nav)
        self.assertIn("button:not([disabled])", nav)


class TestFormsAndLabels(unittest.TestCase):
    def render_settings(self, tab=None):
        with tempfile.TemporaryDirectory() as tmp:
            state = State(Path(tmp))
            try:
                return web.render_settings(state, tab) if tab else web.render_settings(state)
            finally:
                state.close()

    def test_filter_box_has_an_accessible_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = State(Path(tmp))
            try:
                page = web.render(state)
            finally:
                state.close()
        self.assertRegex(page, r'<input id="ab-search"[^>]*aria-label="Search books"')
        # every control in the filter bar is named
        for control in ("status", "source", "series", "sort"):
            self.assertRegex(page, rf'<select id="ab-f-{control}"[^>]*aria-label="[^"]+"')

    def test_settings_controls_get_named_from_their_label(self):
        src = web.SETTINGS_SCRIPT
        self.assertIn("'.ab-setting-label'", src)
        self.assertIn("setAttribute('aria-label', name)", src)
        self.assertIn("aria-describedby", src)

    def test_feedback_spans_are_live_regions(self):
        page = self.render_settings()
        for fb in re.findall(r'<span class="ab-fb"[^>]*>', page):
            self.assertIn('role="status"', fb, fb)
        self.assertTrue(re.findall(r'<span class="ab-fb"[^>]*>', page))

    def test_url_boxes_get_the_url_keyboard_and_no_capital(self):
        page = self.render_settings("watcher")
        box = re.search(r'<input type="text"[^>]*inputmode="url"[^>]*>', page)
        if box is None:  # the watcher tab only exists when the watcher is configured
            self.skipTest("no watcher fields on this tab in this configuration")
        self.assertIn('autocapitalize="none"', box.group(0))

    def test_account_submit_cannot_double_fire(self):
        fn = body_of(web.ACCOUNT_SCRIPT, "abAccountSubmit")
        self.assertIn("submit.disabled = true", fn)
        self.assertIn(".finally(", fn)

    def test_asin_box_is_named_and_enter_submits(self):
        src = js("SCRIPT")
        self.assertIn("function abEnterClicks(", src)
        self.assertIn("button[data-enter]", src)
        fn = body_of(src, "abUnitAction")
        self.assertIn("Paste the code for this edition on Audible", fn)


class TestSessionExpiry(unittest.TestCase):
    def test_every_signed_in_page_carries_the_401_redirect(self):
        for tpl in (web.PAGE, web.SETTINGS_PAGE, web.SERIES_PAGE, web.DISCOVER_PAGE):
            self.assertIn('<script src="{nav_src}" defer></script>', tpl)
        # sign-in and first-run setup are plain form posts: a wrong password must show its message,
        # never bounce the visitor back to the form they are already on
        for tpl in (web.LOGIN_PAGE, web.SETUP_PAGE):
            self.assertNotIn("{nav_src}", tpl)
            self.assertNotIn("<script", tpl)
            self.assertNotIn("fetch(", tpl)
        nav = web.NAV_SCRIPT
        self.assertIn("r.status === 401", nav)
        self.assertIn("location.href = '/login'", nav)
        # installed before anything else in the script block calls fetch
        self.assertLess(nav.index("window.fetch = "), nav.index("abNavMq"))


class TestFocusIsVisible(unittest.TestCase):
    def test_no_control_hides_its_focus_without_a_replacement(self):
        css = web.STYLES
        self.assertIn("input[type=range]:focus-visible{outline:2px solid", css)  # the slider had outline:none
        self.assertIn(".ab-search:focus{outline:2px solid", css)
        self.assertIn(".ab-rail-item:focus-visible{outline:2px solid", css)
        self.assertNotRegex(css, r"\.ab-search:focus\{outline:none")
        self.assertNotRegex(css, r"\.ab-rail-item:focus-visible\{outline:none")

    def test_row_menu_items_show_a_focus_ring(self):
        # audiobind-F07: the row action menu (it holds Delete) is arrow-key driven, but its focus
        # state was a 5% white veil on --ab-surface2 with outline:none, so the focused item was
        # nearly invisible. It must carry the same accent ring as ranges and selects.
        import re
        css = web.STYLES
        self.assertIn(".ab-menu button:focus-visible{outline:2px solid var(--ab-accent-bright)", css)
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
            sel, body = m.group(1), m.group(2)
            if ":focus" in sel:
                self.assertNotRegex(body, r"outline:\s*none", f"focus rule hides its ring: {sel.strip()}")


class TestWishlistButtonsNameTheBook(unittest.TestCase):
    ROW = {"asin": "B005EHN61O", "title": 'Dune "Deluxe" <1>', "status": "not_found", "added_at": 1.0,
           "authors": ["Frank Herbert"]}

    def test_every_row_button_says_which_book(self):
        html = web._wishlist_row_html(self.ROW)
        for verb in ("Retry", "Edit title", "Remove from wishlist"):
            self.assertIn(f'aria-label="{verb}: Dune &quot;Deluxe&quot; &lt;1&gt;"', html)

    def test_get_this_names_the_book_and_drops_the_name_when_the_words_change(self):
        item = {"asin": "B005EHN61O", "title": "Dune"}
        with mock.patch.object(web.watcher_mod, "configured", return_value=True):
            self.assertIn('aria-label="Add to wishlist: Dune"', web._disc_row(item, "search"))
        fn = body_of(js("DISCOVER_SCRIPT"), "abWant")
        # The accessible name follows the updated button text.
        self.assertIn("removeAttribute('aria-label')", fn)
        self.assertEqual(fn.count("speak()"), 2)  # and a refused or failed request puts it back


class TestWishlistConfirmsWhenTheTorrentIsAlreadyRunning(unittest.TestCase):
    def test_remove_confirms_for_downloading_and_downloaded_before_sending(self):
        script = js("DISCOVER_SCRIPT")
        self.assertIn("row.dataset.status === 'downloading' || row.dataset.status === 'downloaded'", script)
        fn = body_of(script, "abUnwant")
        self.assertIn("abWishlistInFlight(row)", fn)
        self.assertIn("does not stop or delete the torrent", fn)
        # P8: asked in the page's own dialog (focus starts on the safe answer), still before anything is sent
        self.assertLess(fn.index("abAsk("), fn.index("abPost("))

    def test_saving_a_title_no_longer_requeues_so_it_does_not_confirm(self):
        fn = body_of(js("DISCOVER_SCRIPT"), "abEditTitle")
        self.assertNotIn("confirm(", fn)
        # the page only flips the row to WANTED when the server says it did
        self.assertIn("item.status !== 'wanted'", fn)
        with tempfile.TemporaryDirectory() as tmp:
            state = State(Path(tmp))
            try:
                state.wishlist_add({"asin": "B005EHN61O", "title": "Dune"})
                state.connection.execute("UPDATE wishlist SET status='downloading' WHERE asin='B005EHN61O'")
                row = state.wishlist_set_search_title("B005EHN61O", "Dune Frank Herbert")
            finally:
                state.close()
        self.assertEqual((row["status"], row["search_title"]), ("downloading", "Dune Frank Herbert"))

    def test_requeue_names_the_book_warns_about_the_torrent_and_confirms_before_sending(self):
        fn = body_of(js("DISCOVER_SCRIPT"), "abRequeue")
        self.assertIn("abWishlistTitle(row)", fn)
        self.assertIn("is not removed from qBittorrent", fn)
        self.assertIn("second copy to qBittorrent", fn)
        self.assertLess(fn.index("confirm("), fn.index("/api/wishlist/requeue"))


class TestSettingsKeepUnsavedEdits(unittest.TestCase):
    def test_leaving_with_unsaved_values_asks_first(self):
        script = js("SETTINGS_SCRIPT")
        self.assertIn("window.addEventListener('beforeunload'", script)
        fn = body_of(script, "abSettingsDirty")
        self.assertIn("String(el.dataset.initial)", fn)  # the same test Save uses for "changed"
        # a successful save moves the baseline before it reloads, or Save itself would prompt
        save = body_of(script, "abSaveSettings")
        self.assertLess(save.index("el.dataset.initial = saved"), save.index("location.reload()"))


class TestPhoneInputs(unittest.TestCase):
    def test_phone_inputs_are_at_least_16px_so_ios_does_not_zoom(self):
        # the rule is a floor, not one number: iOS zooms the page when a box under 16px takes focus
        phone = web.STYLES.split("@media(max-width:640px){", 1)[1]
        found = re.search(r"select, textarea\{font-size:([0-9.]+)px\}", phone[:400])
        self.assertIsNotNone(found, "no phone input rule")
        self.assertGreaterEqual(float(found.group(1)), 16.0)

    def test_placeholder_and_focus_use_readable_colours(self):
        self.assertIn(".ab-in::placeholder{color:var(--ab-text4)", web.STYLES)
        self.assertNotIn("#5d6479", web.STYLES)
        self.assertRegex(web.STYLES, r"\.ab-in:focus\{outline:2px solid var\(--ab-accent-bright\)")
        self.assertNotIn("outline:none;border-color:#2b5ea8", web.STYLES)


# Pass 2 review build: the Settings page hides the acquisition source (web.ACQUISITION_HIDDEN). These tests
# cover that code, which is kept intact, so they render it the way the one-line restore would.
# tests/test_settings_tiles.py covers the hidden build.
_ACQUISITION_SHOWN = None


def setUpModule():
    global _ACQUISITION_SHOWN
    from unittest import mock as _mock

    from audiobind import web as _web

    _ACQUISITION_SHOWN = _mock.patch.object(_web, "ACQUISITION_HIDDEN", False)
    _ACQUISITION_SHOWN.start()


def tearDownModule():
    _ACQUISITION_SHOWN.stop()


if __name__ == "__main__":
    unittest.main()

"""Set up downloading, step 4 offers the tracker preset file the Watcher tab already knows.

With a good file the step names the preset by its own label, says how many fields it will fill and has ONE
button that applies it through POST /api/watcher/preset with overwrite false. With no file it says where to
put one and what one cannot carry. With everything already saved it offers nothing. A file that tries to
carry something personal shows preset.py's own refusal. A bare page render never writes a setting, and the
boxes stay editable so a person with no file finishes the guide as before."""

import codecs
import html
import json
import re
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from audiobind import config, preset, web, wizard
from audiobind.config import CONFIG

try:
    from test_wizard_step4 import COOKIE, Step4Case
except ImportError:
    from tests.test_wizard_step4 import COOKIE, Step4Case

GOOD = {
    "label": "Example tracker",
    "settings": {
        "TRACKER_URL": "https://tracker.example", "TRACKER_COOKIE_NAME": "session_id",
        "TRACKER_SEARCH_PATH": "/search.json", "TRACKER_SEARCH_METHOD": "post",
        "TRACKER_SEARCH_BODY": '{"q": "{{title}} {{author}}"}', "TRACKER_DOWNLOAD_PATH": "/download.php",
    },
}
#: every field a preset can fill, each with a value that is not the built-in one
EVERYTHING = {
    "label": "Everything tracker",
    "settings": {
        "TRACKER_URL": "https://tracker.example", "TRACKER_COOKIE_NAME": "session_id",
        "TRACKER_SEARCH_PATH": "/search.json", "TRACKER_SEARCH_BODY": '{"q": "{{title}}"}',
        "TRACKER_SEARCH_METHOD": "GET", "TRACKER_SEARCH_ENCODING": "form",
        "TRACKER_SEARCH_CATEGORY": "13", "TRACKER_DOWNLOAD_PATH": "/download.php",
        "TRACKER_DOWNLOAD_PARAM": "id", "TRACKER_FREELEECH_PARAM": "free",
        "TRACKER_USER_AGENT": "audiobind-test",
    },
}
#: the settings that belong to a person: never written by a preset
PERSONAL_KEYS = ("tracker_session", "tracker_vip", "tracker_proxy", "tracker_home_ip",
                 "tracker_expected_egress_ip")
#: what step 4 calls the five fields GOOD fills
FIVE_NAMES = ("Your tracker's address", "Cookie name", "Search path", "Search request", "Download path")
SITE = codecs.decode("zlnabanzbhfr", "rot13")
APPLY = 'id="ab-wiz-preset-apply"'


def words(page: str, element_id: str) -> str:
    """The visible text of the element with this id (up to its closing tag at the same depth)."""
    start = page.find(f'id="{element_id}"')
    if start < 0:
        raise AssertionError(f"the page has no element with id {element_id}")
    start = page.rfind("<div", 0, start)
    depth, pos = 0, start
    for tag in re.finditer(r"</?div\b", page[start:]):
        depth += -1 if tag.group(0) == "</div" else 1
        if depth == 0:
            pos = start + tag.end()
            break
    inner = re.sub(r"<[^>]+>", " ", page[start:pos])
    return " ".join(html.unescape(inner).split())


class PresetStepCase(Step4Case):
    def setUp(self):
        super().setUp()
        self.cfg_dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(self.cfg_dir, ignore_errors=True))
        patch = mock.patch.object(CONFIG, "state_dir", self.cfg_dir)
        patch.start()
        self.addCleanup(patch.stop)
        # the app ships one definition; these cases are about files the person places, so it is out of the way
        # (tests/test_definitions.py::TestTheShippedDefinition puts it back)
        shipped = mock.patch.object(preset, "SHIPPED_DIR", self.cfg_dir / "no-shipped-folder")
        shipped.start()
        self.addCleanup(shipped.stop)
        config._EFFECTIVE.clear()

    def put(self, data):
        (self.cfg_dir / preset.PRESET_FILE).write_text(data if isinstance(data, str) else json.dumps(data))

    def setting_keys(self):
        return {key for key in config.SETTING_KEYS if self.state.get_meta(f"setting_{key}") is not None}

    def apply(self, **payload):
        """What the button's script sends: POST /api/watcher/preset."""
        status, body = self.post("/api/watcher/preset", payload or {"overwrite": False})
        return status, json.loads(body)


class TestWhatTheStepOffers(PresetStepCase):
    def test_a_good_file_is_named_by_its_label_with_the_count_and_one_button(self):
        self.put(GOOD)
        page = self.page4()
        text = words(page, "ab-wiz-preset")
        self.assertIn("Example tracker", text)
        self.assertIn("It will fill 5 fields", text)
        for name in FIVE_NAMES:
            self.assertIn(name, text)
        self.assertEqual(page.count(APPLY), 1)
        self.assertEqual(page.count('data-on-click="abWizardPreset()"'), 1)
        self.assertLess(page.index(APPLY), page.index('id="ab-wiz-turl"'), "the offer is above the fields")

    def test_the_count_says_field_for_one(self):
        self.put({"label": "One", "settings": {"TRACKER_URL": "https://tracker.example"}})
        self.assertIn("It will fill 1 field:", words(self.page4(), "ab-wiz-preset"))

    def test_no_file_gives_the_path_and_what_a_preset_cannot_carry_and_no_button(self):
        page = self.page4()
        text = words(page, "ab-wiz-preset")
        self.assertIn(str(preset.path_of()), text)
        for kept in ("session", "VIP", "proxy", "addresses"):
            self.assertIn(kept, text)
        self.assertNotIn(APPLY, page)
        self.assertNotIn('data-on-click="abWizardPreset()"', page)

    def test_everything_already_saved_offers_nothing(self):
        self.put(GOOD)
        status, answer = self.apply()
        self.assertEqual(status, 200, answer)
        page = self.page4()
        text = words(page, "ab-wiz-preset")
        self.assertIn("Example tracker", text)
        self.assertIn("already saved", text)
        self.assertNotIn(APPLY, page)

    def test_a_field_holding_something_else_is_named_and_no_button_that_would_fail(self):
        self.put(GOOD)
        self.save({"tracker_url": "https://old.example"})
        page = self.page4()
        text = words(page, "ab-wiz-preset")
        self.assertIn("Your tracker's address", text)
        self.assertIn("Settings", text)
        self.assertNotIn(APPLY, page)
        self.assertEqual(self.apply(overwrite=False)[0], 409)  # the route would have refused it

    def test_a_category_list_with_nothing_to_fill_offers_nothing(self):
        self.put({"label": "Categories only", "categories": {"13": "Audiobooks"}})
        page = self.page4()
        text = words(page, "ab-wiz-preset")
        self.assertIn("Categories only", text)
        self.assertIn("nothing to fill", text)
        self.assertNotIn(APPLY, page)

    def test_the_label_is_escaped(self):
        self.put({**GOOD, "label": "<b>Evil</b>"})
        page = self.page4()
        self.assertIn("&lt;b&gt;Evil&lt;/b&gt;", page)
        self.assertNotIn("<b>Evil</b>", page)

    def test_no_tracker_site_is_named(self):
        for data in (None, GOOD):
            if data:
                self.put(data)
            self.assertNotIn(SITE, self.page4().lower())
        self.assertNotIn(SITE, web.WIZARD_SCRIPT.lower())


class TestApplying(PresetStepCase):
    def test_the_button_uses_the_existing_route_with_overwrite_false_and_no_new_one(self):
        self.assertIn("function abWizardPreset", web.WIZARD_SCRIPT)
        script = web.WIZARD_SCRIPT[web.WIZARD_SCRIPT.index("function abWizardPreset"):]
        script = script[:script.index("\nfunction ")]
        self.assertIn("'/api/watcher/preset'", script)
        self.assertIn("overwrite: false", script)
        self.assertNotIn("overwrite: true", script)
        self.assertIn("abFetchTimed", script)
        self.assertNotRegex(script, r"\bfetch\(")
        self.assertNotIn("\\'", script)
        self.assertNotIn("’", script)
        self.assertEqual(set(re.findall(r"/api/[a-z/]+", script)), {"/api/watcher/preset"})

    def test_applying_writes_exactly_the_fillable_settings_and_none_of_the_personal_ones(self):
        self.put(EVERYTHING)
        self.save({"tracker_session": COOKIE})
        before = {key: self.state.get_meta(f"setting_{key}") for key in PERSONAL_KEYS}
        written = []
        real = self.state.set_meta_many
        with mock.patch.object(self.state, "set_meta_many",
                               side_effect=lambda values: (written.append(set(values)), real(values))[1]):
            status, answer = self.apply()
        self.assertEqual(status, 200, answer)
        # 2026-12-20-core-2: the one write also binds the session (pasted before any address) to this origin
        self.assertEqual(self.state.get_meta(config.SESSION_BINDING_META)["origin"], "https://tracker.example:443")
        written = [keys - {config.SESSION_BINDING_META} for keys in written]
        self.assertEqual(written, [{f"setting_{key}" for key in preset.FILLABLE.values()}])
        self.assertEqual({key: self.state.get_meta(f"setting_{key}") for key in PERSONAL_KEYS}, before)
        self.assertEqual(self.state.get_meta("setting_tracker_session"), COOKIE)
        for key in PERSONAL_KEYS[1:]:
            self.assertIsNone(self.state.get_meta(f"setting_{key}"))

    def test_after_applying_the_step_has_the_fields_filled_and_says_which_came_from_the_preset(self):
        self.put(GOOD)
        status, answer = self.apply()
        self.assertEqual(status, 200, answer)
        url = wizard.PATH + "?step=4&filled=" + "%2C".join(answer["filled"]).replace(" ", "%20")
        page = self.get(url)[1]
        self.assertRegex(page, r'id="ab-wiz-turl"[^>]*value="https://tracker.example"')
        self.assertRegex(page, r'id="ab-wiz-tpath"[^>]*value="/search.json"')
        text = words(page, "ab-wiz-preset-done")
        self.assertIn("Example tracker", text)
        for name in FIVE_NAMES:
            self.assertIn(name, text)
        self.assertIn("session cookie", text)  # still yours to paste

    def test_the_notice_never_claims_a_field_the_preset_did_not_fill(self):
        self.put(GOOD)
        self.save({"tracker_search_path": "/typed-by-hand"})  # saved by hand, so a preset would replace it
        forged = wizard.PATH + "?step=4&filled=Search%20path%2CDownload%20path%2CNot%20a%20field"
        self.assertNotIn('id="ab-wiz-preset-done"', self.get(forged)[1])
        self.assertNotIn('id="ab-wiz-preset-done"', self.page4(), "the notice is only for the redraw")

    def test_the_fields_stay_editable_and_save_still_works_with_no_file(self):
        page = self.page4()
        for key in ("tracker_url", "tracker_cookie_name", "tracker_search_path", "tracker_search_body"):
            tag = re.search(rf'<(?:input|textarea)[^>]*data-key="{key}"[^>]*>', page).group(0)
            self.assertNotRegex(tag, r"readonly|disabled")
        for ident in ("ab-wiz-test", "ab-wiz-continue", "ab-wiz-back"):
            self.assertIn(f'id="{ident}"', page)
        self.save({"tracker_url": "https://tracker.example", "tracker_search_path": "/s"})
        self.assertIn('value="https://tracker.example"', self.page4())

    def test_the_fields_stay_editable_with_a_file_too(self):
        self.put(GOOD)
        page = self.page4()
        self.assertIn('id="ab-wiz-test"', page)
        tag = re.search(r'<input[^>]*data-key="tracker_url"[^>]*>', page).group(0)
        self.assertNotRegex(tag, r"readonly|disabled")


class TestRefusal(PresetStepCase):
    def test_a_preset_carrying_the_session_is_refused_and_the_step_shows_the_message(self):
        for name in ("TRACKER_SESSION", "TRACKER_VIP", "TRACKER_PROXY", "TRACKER_HOME_IP",
                     "TRACKER_EXPECTED_EGRESS_IP"):
            with self.subTest(name=name):
                self.put({**GOOD, "settings": {**GOOD["settings"], name: "x"}})
                _preset, why = preset.load()
                self.assertIn(f"{name} is yours to set, so a preset cannot carry it", why)
                page = self.page4()
                text = words(page, "ab-wiz-preset-error")
                self.assertIn(why, text)
                self.assertIn("Nothing was changed", text)
                self.assertNotIn(APPLY, page)
                status, answer = self.apply()
                self.assertEqual((status, answer["error"]), (400, why))
                self.assertEqual(self.setting_keys(), set())

    def test_a_file_that_cannot_be_read_is_shown_as_it_is(self):
        self.put("{ not json")
        _preset, why = preset.load()
        self.assertIn(why, words(self.page4(), "ab-wiz-preset-error"))


class TestARenderWritesNothing(PresetStepCase):
    def test_rendering_twice_writes_no_setting(self):
        for data in (None, GOOD, EVERYTHING, {**GOOD, "settings": {"TRACKER_SESSION": "x"}}):
            with self.subTest(file=bool(data)):
                if data:
                    self.put(data)
                spy = mock.Mock(wraps=self.state.set_meta_many)
                with mock.patch.object(self.state, "set_meta_many", spy):
                    first, second = self.page4(), self.page4()
                spy.assert_not_called()
                self.assertEqual(self.setting_keys(), set())
                self.assertEqual(first, second)
                self.assertEqual(self.state.get_meta("setting_tracker_url"), None)

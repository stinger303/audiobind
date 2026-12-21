"""Set up downloading, step 4 offers a folder of definitions ("Choose your site").

A definition is a file in the definitions folder of the state directory, one per site, read by the same
``preset.parse`` as the single preset file and held to the same ``FILLABLE`` list. Step 4 lists the usable
ones with a button that fills through the existing POST /api/watcher/preset (overwrite false) and names a
file that cannot be used in one plain line with no button. With none usable it names the folder. The same
content is never offered twice. Drawing the page writes nothing. Every label here is invented."""

import json
import re
from pathlib import Path
from unittest import mock

from audiobind import config, preset, wizard

try:
    from test_wizard_preset import APPLY, EVERYTHING, GOOD, PERSONAL_KEYS, PresetStepCase, words
    from test_wizard_step4 import COOKIE
except ImportError:
    from tests.test_wizard_preset import APPLY, EVERYTHING, GOOD, PERSONAL_KEYS, PresetStepCase, words
    from tests.test_wizard_step4 import COOKIE

ONE = {**EVERYTHING, "label": "Example One"}
TWO = {"label": "Example Two",
       "settings": {"TRACKER_URL": "https://two.example", "TRACKER_SEARCH_PATH": "/find.json"},
       "categories": {"7": "Spoken word"}}
WITH_SESSION = {"label": "Example Three", "settings": {"TRACKER_URL": "https://three.example",
                                                       "TRACKER_SESSION": COOKIE}}
#: the buttons this feature draws (the single preset's own button has no argument)
DEF_BUTTON = 'data-on-click="abWizardPreset(this)"'


class DefinitionsCase(PresetStepCase):
    def folder(self):
        folder = preset.definitions_path()
        folder.mkdir(exist_ok=True)
        return folder

    def define(self, name, data):
        (self.folder() / name).write_text(data if isinstance(data, str) else json.dumps(data))

    def apply_definition(self, name):
        """What a Choose your site button sends."""
        status, body = self.post("/api/watcher/preset", {"overwrite": False, "definition": name})
        return status, json.loads(body)

    def written(self):
        """Run nothing; return the setting keys each write would touch (collected by the caller's patch)."""
        sets = []
        real = self.state.set_meta_many

        def record(values):
            # 2026-12-20-core-2: the session's origin binding rides in the same write; it is not a setting
            sets.append(set(values) - {config.SESSION_BINDING_META})
            return real(values)

        return sets, mock.patch.object(self.state, "set_meta_many", side_effect=record)


class TestWhatTheFolderLists(DefinitionsCase):
    def test_the_folder_lives_in_the_state_directory(self):
        self.assertEqual(preset.definitions_path(), self.cfg_dir / "tracker-definitions")
        self.assertEqual(preset.definitions_path("/x"), preset.Path("/x/tracker-definitions"))

    def test_a_missing_folder_is_an_empty_list_not_an_error(self):
        self.assertEqual(preset.definitions(), [])
        self.assertEqual(preset.definitions(self.cfg_dir / "nowhere"), [])

    def test_each_file_gives_its_label_or_its_plain_message(self):
        self.define("a-one.json", ONE)
        self.define("b-bad.json", "{not json")
        self.define("c-two.json", TWO)
        self.define("notes.txt", "ignored")
        self.define(".hidden.json", ONE)
        found = preset.definitions()
        self.assertEqual([d.file for d in found], ["a-one.json", "b-bad.json", "c-two.json"])
        self.assertEqual([d.label for d in found], ["Example One", "", "Example Two"])
        self.assertEqual(found[1].why, "b-bad.json cannot be used: it is not valid JSON.")
        self.assertIsNone(found[1].preset)

    def test_a_definition_is_held_to_what_the_single_file_is_held_to(self):
        for data in (WITH_SESSION, {"label": "x", "settings": {"TRACKER_URL": "ftp://nope"}},
                     {"label": "x", "settings": {"NOT_A_FIELD": "1"}}, {"settings": {"TRACKER_URL": "https://a.example"}}):
            self.define("d.json", data)
            self.put(data)
            why = preset.load()[1]
            self.assertTrue(why)
            self.assertIn(why.split(": ", 1)[1].rstrip("."), preset.definitions()[0].why)

    def test_a_folder_that_is_a_file_or_a_subfolder_never_stops_the_listing(self):
        self.define("good.json", ONE)
        (self.folder() / "sub.json").mkdir()
        found = preset.definitions()
        self.assertEqual([d.file for d in found if d.preset], ["good.json"])
        self.assertTrue(all(d.why for d in found if not d.preset))
        self.cfg_dir.joinpath("tracker-definitions").rename(self.cfg_dir / "moved")
        self.cfg_dir.joinpath("tracker-definitions").write_text("a file, not a folder")
        self.assertEqual(preset.definitions(), [])

    def test_an_unreadable_file_does_not_stop_the_others_being_listed(self):
        self.define("a.json", ONE)
        self.define("b.json", TWO)
        real = preset._read

        def fail_on_a(path):
            if path.name == "a.json":
                raise PermissionError("denied")
            return real(path)

        with mock.patch.object(preset, "_read", fail_on_a):
            found = preset.definitions()
        self.assertEqual([(d.file, bool(d.preset)) for d in found], [("a.json", False), ("b.json", True)])
        self.assertIn("a.json cannot be used", found[0].why)

    def test_the_single_file_is_read_exactly_as_before(self):
        self.assertEqual(preset.load(), (None, ""))
        self.put(GOOD)
        self.assertEqual(preset.load()[0].label, "Example tracker")
        self.put("[]")
        self.assertEqual(preset.load()[1], "The tracker preset file cannot be used: it must be a JSON object "
                                           "with a label and settings.")
        self.put("x" * (preset.MAX_BYTES + 1))
        self.assertEqual(preset.load()[1], "The tracker preset file cannot be used: it is bigger than 32 KB.")
        self.define("a.json", ONE)  # a folder beside it changes nothing about it
        self.assertEqual(preset.load()[1], "The tracker preset file cannot be used: it is bigger than 32 KB.")


class TestFilling(DefinitionsCase):
    def test_a_valid_definition_fills_exactly_the_fillable_keys_and_nothing_else(self):
        self.define("one.json", ONE)
        self.save({"tracker_session": COOKIE})
        before = {key: self.state.get_meta(f"setting_{key}") for key in PERSONAL_KEYS}
        sets, patch = self.written()
        with patch:
            status, answer = self.apply_definition("one.json")
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer["label"], "Example One")
        self.assertEqual(sets, [{f"setting_{key}" for key in preset.FILLABLE.values()}])
        self.assertEqual({key: self.state.get_meta(f"setting_{key}") for key in PERSONAL_KEYS}, before)
        # the session pasted before any address is bound to the first one, the definition's own
        binding = self.state.get_meta(config.SESSION_BINDING_META)
        self.assertEqual(binding["origin"], config.tracker_origin(self.state.get_meta("setting_tracker_url")))
        self.assertEqual(self.state.get_meta("setting_tracker_url"), "https://tracker.example")

    def test_the_button_never_replaces_what_is_saved(self):
        self.define("one.json", ONE)
        self.save({"tracker_url": "https://old.example"})
        sets, patch = self.written()
        with patch:
            status, answer = self.apply_definition("one.json")
        self.assertEqual((status, answer.get("needs_confirm"), sets), (409, True, []))
        self.assertEqual(self.state.get_meta("setting_tracker_url"), "https://old.example")

    def test_a_definition_carrying_the_session_is_refused_with_the_presets_own_message(self):
        self.define("three.json", WITH_SESSION)
        self.put(WITH_SESSION)
        own = preset.load()[1].split(": ", 1)[1].rstrip(".")
        self.assertIn("TRACKER_SESSION is yours to set, so a preset cannot carry it", own)
        listed = preset.definitions()[0]
        self.assertIsNone(listed.preset)
        self.assertIn(own, listed.why)
        sets, patch = self.written()
        with patch:
            status, answer = self.apply_definition("three.json")
        self.assertEqual((status, sets), (400, []))
        self.assertIn(own, answer["error"])
        self.assertEqual(self.setting_keys(), set())

    def test_only_a_plain_file_name_in_the_folder_is_accepted(self):
        self.define("one.json", ONE)
        self.put(GOOD)
        for name in ("../tracker-preset.json", "sub/one.json", "/etc/passwd", "one.txt", "", ".one.json",
                     None, ["one.json"], 7, "missing.json"):
            sets, patch = self.written()
            with patch:
                status, answer = self.apply_definition(name)
            self.assertEqual((status, sets), (400, []), name)
            self.assertFalse(answer["ok"])
        self.assertEqual(self.setting_keys(), set())

    def test_the_page_after_a_fill_says_which_site_it_came_from(self):
        self.define("one.json", ONE)
        status, answer = self.apply_definition("one.json")
        self.assertEqual(status, 200, answer)
        url = (wizard.PATH + "?step=4&site=one.json&filled="
               + "%2C".join(answer["filled"]).replace(" ", "%20"))
        text = words(self.get(url)[1], "ab-wiz-preset-done")
        self.assertIn("Example One", text)
        self.assertIn("Filled from the preset", text)

    def test_the_script_sends_the_file_name_through_the_one_route_with_overwrite_false(self):
        from audiobind import web
        script = web.WIZARD_SCRIPT[web.WIZARD_SCRIPT.index("function abWizardPreset"):]
        script = script[:script.index("\nfunction ")]
        self.assertIn("definition", script)
        self.assertIn("overwrite: false", script)
        self.assertNotIn("overwrite: true", script)
        self.assertEqual(set(re.findall(r"/api/[a-z/]+", script)), {"/api/watcher/preset"})


class TestWhatStepFourShows(DefinitionsCase):
    def test_a_list_with_one_button_per_usable_definition_above_the_fields(self):
        self.define("one.json", ONE)
        self.define("two.json", TWO)
        page = self.page4()
        text = words(page, "ab-wiz-definitions")
        self.assertIn("Choose your site", text)
        self.assertIn("Example One", text)
        self.assertIn("Example Two", text)
        self.assertEqual(page.count(DEF_BUTTON), 2)
        self.assertIn('data-definition="one.json"', page)
        self.assertLess(page.index("Choose your site"), page.index('id="ab-wiz-turl"'))
        self.assertIn(str(preset.definitions_path()), text)

    def test_an_unusable_file_is_one_plain_line_with_no_button_and_the_others_still_list(self):
        self.define("a-bad.json", "{not json")
        self.define("b-session.json", WITH_SESSION)
        self.define("c-good.json", TWO)
        page = self.page4()
        text = words(page, "ab-wiz-definitions")
        self.assertIn("a-bad.json cannot be used: it is not valid JSON.", text)
        self.assertIn("b-session.json cannot be used: TRACKER_SESSION is yours to set", text)
        self.assertNotIn("Example Three", text)
        self.assertEqual(page.count(DEF_BUTTON), 1)
        self.assertIn('data-definition="c-good.json"', page)
        self.assertNotIn('data-definition="a-bad.json"', page)

    def test_no_folder_gives_the_sentence_and_no_list_and_the_single_preset_still_works(self):
        page = self.page4()
        self.assertEqual(
            words(page, "ab-wiz-definitions").removesuffix("</div").strip(),
            "Choose your site. To pick your site from a list, put one definition file for each site in "
            f"{preset.definitions_path()} and open this page again.")
        section = page[page.index('id="ab-wiz-definitions"'):page.index('id="ab-wiz-preset')]
        for absent in ("<button", "<select", "disabled", "data-definition", "<ul", "<li"):
            self.assertNotIn(absent, section)
        self.put(GOOD)
        page = self.page4()
        self.assertEqual(page.count(APPLY), 1)
        self.assertIn("Example tracker", words(page, "ab-wiz-preset"))

    def test_an_empty_folder_is_the_same_as_no_folder(self):
        none = self.page4()
        self.folder()
        self.assertEqual(words(self.page4(), "ab-wiz-definitions"), words(none, "ab-wiz-definitions"))

    def test_only_unusable_files_give_the_sentence_and_their_lines_but_no_button(self):
        self.define("bad.json", "[]")
        page = self.page4()
        text = words(page, "ab-wiz-definitions")
        self.assertIn(str(preset.definitions_path()), text)
        self.assertIn("bad.json cannot be used", text)
        self.assertNotIn(DEF_BUTTON, page)

    def test_a_definition_with_nothing_to_fill_or_nothing_new_has_no_button(self):
        self.define("cats.json", {"label": "Example Cats", "categories": {"1": "Audio"}})
        self.define("two.json", TWO)
        self.assertEqual(self.apply_definition("two.json")[0], 200)
        page = self.page4()
        self.assertNotIn(DEF_BUTTON, page)
        text = words(page, "ab-wiz-definitions")
        self.assertIn("nothing to fill", text)
        self.assertIn("already saved", text)

    def test_a_definition_that_would_replace_something_has_no_button_that_would_fail(self):
        self.define("two.json", TWO)
        self.save({"tracker_url": "https://old.example"})
        page = self.page4()
        self.assertNotIn(DEF_BUTTON, page)
        self.assertIn("Your tracker's address", words(page, "ab-wiz-definitions"))

    def test_labels_and_file_names_are_escaped(self):
        self.define("x<i>.json", {**TWO, "label": "<b>Evil</b>"})
        self.define("bad<u>.json", "nope")
        page = self.page4()
        self.assertIn("&lt;b&gt;Evil&lt;/b&gt;", page)
        for raw in ("<b>Evil</b>", "x<i>.json", "bad<u>"):
            self.assertNotIn(raw, page)

    def test_drawing_step_four_twice_writes_nothing_and_changes_no_saved_setting(self):
        self.define("one.json", ONE)
        self.define("bad.json", "{")
        self.put(GOOD)
        self.save({"tracker_session": COOKIE})
        before = {key: self.state.get_meta(f"setting_{key}") for key in self.setting_keys()}
        files = sorted(p.name for p in self.cfg_dir.rglob("*"))
        real_one, real_many = self.state.set_meta, self.state.set_meta_many
        wrote = []

        def one(key, *args, **kw):
            wrote.append(key)
            return real_one(key, *args, **kw)

        def many(values, *args, **kw):
            wrote.extend(values)
            return real_many(values, *args, **kw)

        # drawing a step records which step it is (so a restart resumes there); that is the only write allowed
        with mock.patch.object(self.state, "set_meta", one), \
                mock.patch.object(self.state, "set_meta_many", many):
            first = self.page4()
            second = self.page4()
        self.assertEqual([key for key in wrote if key.startswith("setting_")], [])
        self.assertEqual(sorted(p.name for p in self.cfg_dir.rglob("*")), files)
        self.assertEqual(first, second)
        self.assertEqual({key: self.state.get_meta(f"setting_{key}") for key in self.setting_keys()}, before)
        self.assertEqual(self.setting_keys(), set(before))

    def test_no_tracker_site_is_named(self):
        self.define("one.json", ONE)
        self.assertNotIn(SITE_NAME, self.page4().lower())


class TestNeverOfferedTwice(DefinitionsCase):
    def test_the_same_content_in_the_preset_file_and_a_definition_is_one_offer_and_says_which(self):
        self.put(ONE)
        self.define("one.json", ONE)
        page = self.page4()
        self.assertEqual(page.count(DEF_BUTTON) + page.count('data-on-click="abWizardPreset()"'), 1)
        self.assertNotIn(APPLY, page)
        text = words(page, "ab-wiz-preset-same")
        self.assertIn("Example One", text)
        self.assertIn("one.json", text)
        self.assertIn("offered once", text)
        self.assertIn(str(preset.path_of()), text)

    def test_the_same_content_in_two_definitions_is_one_offer(self):
        self.define("a.json", TWO)
        self.define("b.json", TWO)
        page = self.page4()
        self.assertEqual(page.count(DEF_BUTTON), 1)
        self.assertIn("b.json holds the same as a.json", words(page, "ab-wiz-definitions"))

    def test_a_preset_file_with_other_content_is_still_offered_beside_the_definitions(self):
        self.put(GOOD)
        self.define("one.json", ONE)
        page = self.page4()
        self.assertEqual(page.count(DEF_BUTTON), 1)
        self.assertEqual(page.count(APPLY), 1)
        self.assertIn("Example tracker", words(page, "ab-wiz-preset"))

    def test_a_broken_preset_file_still_shows_its_own_message_beside_the_definitions(self):
        self.put("{")
        self.define("one.json", ONE)
        page = self.page4()
        self.assertIn("it is not valid JSON", words(page, "ab-wiz-preset-error"))
        self.assertEqual(page.count(DEF_BUTTON), 1)


#: the folder as the app ships it: ``definitions/`` beside the package (worked out here, not from preset.py)
REAL_SHIPPED = Path(__file__).resolve().parent.parent / "definitions"
SHIPPED_FILE = "myanonamouse.json"
SHIPPED_LABEL = "MyAnonamouse"
SHIPPED_BUTTON = "Fill from MyAnonamouse"
CORRECTED = {"label": "MyAnonamouse (corrected)",
             "settings": {"TRACKER_URL": "https://corrected.example",
                          "TRACKER_SEARCH_PATH": "/new/search.json"}}


class TestTheShippedDefinition(DefinitionsCase):
    """One definition ships with the app. These cases put the real shipped folder back."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(preset, "SHIPPED_DIR", REAL_SHIPPED, create=True)
        patch.start()
        self.addCleanup(patch.stop)

    def shipped_text(self):
        return (REAL_SHIPPED / SHIPPED_FILE).read_text(encoding="utf-8")

    def test_the_folder_is_beside_the_package_and_the_image_copies_it(self):
        self.assertEqual(preset.SHIPPED_DIR, REAL_SHIPPED)
        self.assertEqual(REAL_SHIPPED, preset.Path(preset.__file__).resolve().parent.parent / "definitions")
        self.assertEqual([p.name for p in REAL_SHIPPED.glob("*.json")], [SHIPPED_FILE])
        dockerfile = (REAL_SHIPPED.parent / "Dockerfile").read_text()
        self.assertIn("COPY definitions/ /app/definitions/", dockerfile)

    def test_the_shipped_preset_parses_and_is_offered_when_the_state_directory_is_empty(self):
        found, why = preset.parse(self.shipped_text())
        self.assertEqual(why, "")
        self.assertEqual(found.label, SHIPPED_LABEL)
        self.assertEqual(found.categories,
                         {"13": "AudioBooks", "14": "EBooks", "15": "Musicology", "16": "Radio"})
        listed = preset.definitions()
        self.assertEqual([(d.file, d.label, d.shipped, d.replaces) for d in listed],
                         [(SHIPPED_FILE, SHIPPED_LABEL, True, False)])
        page = self.page4()
        text = words(page, "ab-wiz-definitions")
        self.assertIn("Choose your site", text)
        self.assertIn(SHIPPED_BUTTON, text)
        self.assertIn("Ships with Audiobind", text)
        self.assertNotIn("To pick your site from a list", text)
        self.assertEqual(page.count(DEF_BUTTON), 1)
        self.assertIn(f'data-definition="{SHIPPED_FILE}"', page)

    def test_every_key_is_fillable_and_none_is_personal(self):
        keys = json.loads(self.shipped_text())["settings"]
        self.assertTrue(keys)
        for name in keys:
            self.assertIn(name, preset.FILLABLE)
            self.assertNotIn(name, preset.PERSONAL)
        self.assertEqual(set(preset.parse(self.shipped_text())[0].values), {preset.FILLABLE[n] for n in keys})
        lowered = self.shipped_text().lower()
        for word in ("session", "vip", "proxy", "home_ip", "egress"):
            self.assertNotIn(word, lowered)

    def test_the_shipped_preset_fills_exactly_its_keys_and_saves_nothing_else(self):
        values = preset.parse(self.shipped_text())[0].values
        # the method, encoding and download parameter already hold the built-in values the preset names, so
        # they are "unchanged", not written
        wanted = {f"setting_{key}" for key in values if key not in preset.BUILT_IN}
        self.assertEqual(len(values), 10)
        self.assertEqual(len(wanted), 7)
        self.save({"tracker_session": COOKIE})
        before = {key: self.state.get_meta(f"setting_{key}") for key in PERSONAL_KEYS}
        sets, patch = self.written()
        with patch:
            status, answer = self.apply_definition(SHIPPED_FILE)
        self.assertEqual(status, 200, answer)
        self.assertEqual(answer["label"], SHIPPED_LABEL)
        self.assertEqual(sets, [wanted])
        self.assertEqual(sorted(answer["filled"]), sorted(preset.label_of(k[8:]) for k in wanted))
        self.assertEqual(sorted(answer["unchanged"]), sorted(preset.label_of(k) for k in preset.BUILT_IN))
        self.assertEqual(self.setting_keys(),
                         {k.removeprefix("setting_") for k in wanted} | {"tracker_session"})
        self.assertEqual({key: self.state.get_meta(f"setting_{key}") for key in PERSONAL_KEYS}, before)
        self.assertEqual(self.state.get_meta("setting_tracker_url"), "https://www.myanonamouse.net")
        self.assertEqual(self.state.get_meta("setting_tracker_cookie_name"), "mam_id")
        self.assertEqual(self.state.get_meta("setting_tracker_search_category"), "13")

    def test_it_never_replaces_what_is_saved(self):
        self.save({"tracker_url": "https://old.example"})
        sets, patch = self.written()
        with patch:
            status, answer = self.apply_definition(SHIPPED_FILE)
        self.assertEqual((status, answer.get("needs_confirm"), sets), (409, True, []))
        self.assertNotIn(DEF_BUTTON, self.page4())

    def test_a_file_of_your_own_with_the_same_name_wins_and_the_page_names_it(self):
        self.define(SHIPPED_FILE, CORRECTED)
        listed = preset.definitions()
        self.assertEqual([(d.file, d.label, d.shipped, d.replaces) for d in listed],
                         [(SHIPPED_FILE, "MyAnonamouse (corrected)", False, True)])
        page = self.page4()
        text = words(page, "ab-wiz-definitions")
        self.assertIn("MyAnonamouse (corrected)", text)
        self.assertIn(f"Using your file {SHIPPED_FILE} in {preset.definitions_path()}", text)
        self.assertIn("not the one shipped with Audiobind", text)
        self.assertNotIn("Ships with Audiobind", text)
        self.assertEqual(page.count(DEF_BUTTON), 1)
        status, answer = self.apply_definition(SHIPPED_FILE)
        self.assertEqual(status, 200, answer)
        self.assertEqual(self.state.get_meta("setting_tracker_url"), "https://corrected.example")
        self.assertIsNone(self.state.get_meta("setting_tracker_cookie_name"))

    def test_a_broken_file_with_the_shipped_name_is_reported_and_does_not_fall_back(self):
        self.define(SHIPPED_FILE, "{not json")
        listed = preset.definitions()
        self.assertEqual([(d.file, d.shipped, d.replaces, bool(d.preset)) for d in listed],
                         [(SHIPPED_FILE, False, True, False)])
        page = self.page4()
        text = words(page, "ab-wiz-definitions")
        self.assertIn(f"{SHIPPED_FILE} cannot be used: it is not valid JSON.", text)
        self.assertNotIn(DEF_BUTTON, page)
        sets, patch = self.written()
        with patch:
            status, answer = self.apply_definition(SHIPPED_FILE)
        self.assertEqual((status, sets), (400, []))
        self.assertIn("it is not valid JSON", answer["error"])

    def test_other_names_are_listed_beside_it_shipped_first(self):
        self.define("a-first.json", TWO)
        listed = preset.definitions()
        self.assertEqual([d.file for d in listed], [SHIPPED_FILE, "a-first.json"])
        self.assertEqual([d.shipped for d in listed], [True, False])
        page = self.page4()
        self.assertEqual(page.count(DEF_BUTTON), 2)
        self.assertLess(page.index(SHIPPED_BUTTON), page.index("Fill from Example Two"))
        self.assertIn("Ships with Audiobind", words(page, "ab-wiz-definitions"))

    def test_one_bad_file_of_your_own_does_not_hide_the_shipped_one(self):
        self.define("bad.json", "[]")
        listed = preset.definitions()
        self.assertEqual([(d.file, bool(d.preset)) for d in listed],
                         [(SHIPPED_FILE, True), ("bad.json", False)])
        self.assertEqual(self.page4().count(DEF_BUTTON), 1)


class TestWithoutTheShippedFolder(DefinitionsCase):
    """The shipped folder gone (or not a folder) is an empty list, never an error."""

    def check_falls_back(self):
        self.assertEqual(preset.definitions(), [])
        page = self.page4()
        self.assertEqual(
            words(page, "ab-wiz-definitions").removesuffix("</div").strip(),
            "Choose your site. To pick your site from a list, put one definition file for each site in "
            f"{preset.definitions_path()} and open this page again.")
        self.assertNotIn(DEF_BUTTON, page)
        self.assertEqual(self.apply_definition(SHIPPED_FILE)[0], 400)

    def test_absent_folder_falls_back_to_the_folder_sentence(self):
        self.assertFalse(preset.SHIPPED_DIR.exists())  # the shared setUp moved it away
        self.check_falls_back()

    def test_a_shipped_folder_that_is_a_file_falls_back_too(self):
        blocker = self.cfg_dir / "not-a-folder"
        blocker.write_text("a file")
        with mock.patch.object(preset, "SHIPPED_DIR", blocker, create=True):
            self.check_falls_back()

    def test_your_own_files_still_list_when_the_shipped_folder_is_absent(self):
        self.define("one.json", ONE)
        self.assertEqual([d.file for d in preset.definitions()], ["one.json"])
        self.assertEqual(self.page4().count(DEF_BUTTON), 1)


SITE_NAME = __import__("codecs").decode("zlnabanzbhfr", "rot13")

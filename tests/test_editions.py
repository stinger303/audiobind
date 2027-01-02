"""Detail panel: narrator shown as a book fact, other editions with edition previews."""

import json
import pathlib
import tempfile
import unittest

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details

try:
    from settingspage import full_settings
except ImportError:
    from tests.settingspage import full_settings
from audiobind import web
from audiobind.state import State, UnitState

try:
    from pageassets import inline_assets
except ImportError:
    from tests.pageassets import inline_assets


def review_unit(**kw):
    # deliberately the pre-0.15.0 shape (no title_sim/score/language evidence): rows recorded
    # before the "why this match" panel must keep the old match list and "Other editions seen"
    # until they are re-checked. The evidence shape is covered in test_match_evidence.
    kw.setdefault("path", "Michael Lewis/Moneyball")
    kw.setdefault("status", "review")
    kw.setdefault("confidence", "MEDIUM")
    detail = {
        "reopen": False,
        "action": "review",
        "hours": 10.43,
        "match": {
            "asin": "B00BEST",
            "title": "Moneyball",
            "authors": ["Michael Lewis"],
            "narrators": ["Scott Brick"],
            "hours": 10.4,
            "confidence": "MEDIUM",
            "image": "",
            "asin_pin_failed": "",
        },
        "source": {"parts": 1, "files": 3, "mb": 300, "hours": 10.43, "codecs": [], "channels": []},
        "output": None,
    }
    kw.setdefault("detail", json.dumps(detail))
    kw.setdefault("asin", "B00BEST")
    kw.setdefault(
        "alternates",
        json.dumps(
            [
                {
                    "asin": "B00ALT1",
                    "title": "Moneyball (Unabridged)",
                    "authors": ["Michael Lewis"],
                    "score": 0.91,
                },
                {
                    "asin": "B00ALT2",
                    "title": "Moneyball (Abridged)",
                    "authors": ["Michael Lewis"],
                    "score": 0.88,
                },
            ]
        ),
    )
    return UnitState(**kw)


class TestEditions(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.state.save(review_unit())

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def page(self):
        return render_with_details(self.state)

    def test_narrator_shown_as_a_book_fact(self):
        self.assertIn("Narrated by <b>Scott Brick</b>", self.page())

    def test_editor_narrator_field_prefilled_from_catalog(self):
        page = self.page()
        self.assertIn('data-field="narrator"', page)
        self.assertIn('placeholder="Scott Brick"', page)

    def test_other_editions_block_lists_alternates(self):
        page = self.page()
        self.assertIn("Other editions seen", page)
        self.assertIn("Moneyball (Unabridged)", page)
        self.assertIn("Moneyball (Abridged)", page)
        self.assertEqual(page.count("Use this edition"), 2)

    def test_current_asin_is_not_offered_again(self):
        self.assertNotIn('data-asin="B00BEST"', self.page())

    def test_pin_button_uses_the_existing_asin_endpoint(self):
        page = inline_assets(self.page())
        self.assertIn("abUseEdition(this)", page)
        self.assertIn("action:'set_asin'", page)

    def test_author_advisory(self):
        for left, right in [("J. O’Neil et al.", "Alice Baker; Jane ONeil"),
                            ("Jane Doe; André Smith", "A. Smith; Paul Doe"),
                            ("Doe, Jane", "J. Doe"), ("", "Jane Doe"), ("Jane Doe", "et al.")]:
            self.assertEqual(web._edition_warning(left, right), "")
        alt = dict(asin="B000NEW002", authors=["Jane Lewis", "A & B"], score=0.81)
        unit = review_unit(alternates=json.dumps([alt]))
        self.state.save(unit)
        page = self.page()
        warning = "Author changes: Michael Lewis → Jane Lewis; A &amp; B"
        self.assertEqual(page.count(warning), 2)
        self.assertIn('<tbody><tr><td colspan="2"><span class="ab-author-change">' + warning, page)
        self.assertIn("Apply edition", page)
        saved = self.state.get(unit.path)
        self.assertEqual(saved.confidence, "MEDIUM")
        self.assertEqual(json.loads(saved.alternates)[0]["score"], 0.81)

    def test_diff_and_identical_edition(self):
        unit = review_unit()
        match = json.loads(unit.detail)["match"]
        alt = dict(match, title="Another", hours=10.88, format_type="abridged")
        html = web._edition_comparison(unit, match, alt, {}, set())
        for expected in ("Another", "10.40 h", "10.88 h", "29 min longer", "Abridged", "Yes"):
            self.assertIn(expected, html)
        self.assertNotIn("Author(s)", html)
        self.assertNotIn("Narrator(s)", html)
        same = web._edition_comparison(unit, match, match, {}, set())
        self.assertIn("Nothing would change", same)
        self.assertNotIn("Apply edition", same)

    def test_fill_only_unlocked_blanks(self):
        alt = dict(asin="B000NEW002", title="New", series="Sport", sequence="2", narrators=["New"])
        unit = review_unit(alternates=json.dumps([alt]))
        self.state.save(unit)
        self.state.save_overrides(unit.path, {"title": "Mine"}, {"title"})
        self.state.lock_fields(unit.path, {"series_index"})
        html = self.page()
        self.assertIn("Kept</strong><br>Title: Mine", html)
        self.assertIn("Fill blanks", html)
        for fill in (False, True):
            with self.state.unit_writer(unit.path):
                web._save_edition(self.state, unit.path, alt["asin"], {"fill_blanks": fill})
            expected = {"title": "Mine"}
            if fill:
                expected["series"] = "Sport"
            self.assertEqual(self.state.get_overrides(unit.path), expected)
            self.assertEqual(self.state.get_asin_override(unit.path), alt["asin"])

    def test_no_alternates_no_block(self):
        self.state.save(review_unit(alternates=""))
        self.assertNotIn("Other editions seen", self.page())

    def test_corrupt_alternates_json_is_ignored(self):
        self.state.save(review_unit(alternates="not json"))
        self.assertNotIn("Other editions seen", self.page())


class TestSettingsPageProfiles(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def page(self):
        return full_settings(self.state)

    def test_profile_select_present_with_three_named_profiles(self):
        page = self.page()
        self.assertIn('id="ab-profile"', page)
        for label in ("Balanced", "High", "Source-match", "Custom"):
            self.assertIn(label, page)

    def test_profile_is_not_a_stored_setting(self):
        # the select must not carry data-setting, or the POST would send it
        self.assertNotIn('data-setting="ab-profile"', self.page())

    def test_profile_script_defines_the_presets(self):
        page = inline_assets(self.page())
        self.assertIn("abApplyProfile", page)
        self.assertIn("abSyncProfile", page)
        self.assertIn("audio_bitrate: '64k'", page)  # source-match floor
        self.assertIn("audio_bitrate: '128k'", page)  # balanced floor
        self.assertIn("audio_bitrate: '256k'", page)  # high floor

    def test_settings_script_is_valid_javascript(self):
        import re
        import shutil
        import subprocess

        page = inline_assets(self.page())
        scripts = re.findall(r"<script>(.*?)</script>", page, re.S)
        self.assertEqual(len(scripts), 1)
        if shutil.which("node"):
            js = pathlib.Path(self.dir.name) / "settings.js"
            js.write_text(scripts[0], encoding="utf-8")
            proc = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr[:400])

    def test_existing_six_settings_unchanged(self):
        page = self.page()
        for key in ("auto_convert", "audio_bitrate", "runtime_delta", "scan_interval", "nice", "region"):
            self.assertIn(f'data-setting="{key}"', page)


if __name__ == "__main__":
    unittest.main()

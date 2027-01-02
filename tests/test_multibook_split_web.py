"""AB-MULTIBOOK-SPLIT: the Split into books button, its preview and its confirmation (web.py)."""

import os
import unittest
from unittest import mock

from audiobind import pipeline, units, web
from audiobind.probe import Probe
from audiobind.state import SOURCE_LIBRARY, UnitState

try:
    from live import LiveServerCase
    from test_ingest_discovery import touch
except ImportError:
    from tests.live import LiveServerCase
    from tests.test_ingest_discovery import touch

HERO = ["Hero ch1.mp3", "Hero ch2.mp3", "Hero ch3.mp3"]
WELL = ["Well ch1.mp3", "Well ch2.mp3"]
BUTTON = 'data-on-click="abSplitBooks(this)">Split into books…</button>'
ROW = "Author/Pack"


def album_tags(path):
    return {"album": "Hero" if os.path.basename(path).startswith("Hero") else "Well"}


class SplitWebCase(LiveServerCase):
    def setUp(self):
        super().setUp()
        for name in HERO + WELL:
            touch(str(self.lib / "Author" / "Pack" / name))
        for patch in (
            mock.patch.object(pipeline, "probe",
                              return_value=Probe(duration=3600.0, codec="mp3", channels="2")),
            mock.patch.object(pipeline, "probe_tags", side_effect=album_tags),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.state.save(UnitState(ROW, "review", confidence="COLLECTION", files=5, title="Pack"))

    def detail(self, path=ROW):
        return web.render_detail(self.state, self.state.get(path))


class ButtonTests(SplitWebCase):
    def test_renders_on_a_review_folder_of_several_files(self):
        self.assertIn(BUTTON, self.detail())

    def test_renders_on_a_held_folder(self):
        self.state.save(UnitState(ROW, "held", confidence="LOW", files=5))
        self.assertIn(BUTTON, self.detail())

    def test_not_on_a_converted_row(self):
        self.state.save(UnitState(ROW, "converted", confidence="HIGH", files=5))
        self.assertNotIn(BUTTON, self.detail())

    def test_not_on_a_single_file_row(self):
        touch(str(self.lib / "Author" / "Solo" / "only.mp3"))
        self.state.save(UnitState("Author/Solo", "review", confidence="NONE", files=1))
        self.assertNotIn(BUTTON, self.detail("Author/Solo"))

    def test_not_once_the_folder_has_a_stored_split(self):
        both = [dict(name="Hero", files=HERO), dict(name="Well", files=WELL)]
        self.state.save_split(ROW, SOURCE_LIBRARY, both)
        self.assertNotIn(BUTTON, self.detail())

    def test_not_on_a_book_of_a_split_folder(self):
        key = f"{ROW}{units.BUCKET_SEPARATOR}book:hero"
        self.state.save(UnitState(key, "review", confidence="NONE", files=3))
        self.assertNotIn(BUTTON, self.detail(key))

    def test_not_on_a_folder_that_is_gone(self):
        self.state.save(UnitState("Author/Vanished", "review", confidence="NONE", files=4))
        self.assertNotIn(BUTTON, self.detail("Author/Vanished"))

    def test_the_served_scripts_keep_apostrophes_out_of_the_new_code(self):
        block = web.SCRIPT.split("let abSplitTrigger", 1)[1].split("let abDeleteTrigger", 1)[0]
        self.assertIn("abSplitOpen", block)
        self.assertNotIn("'", block)


class PreviewTests(SplitWebCase):
    def test_returns_the_groups_with_count_hours_and_files(self):
        status, body = self.post({"action": "split_preview", "path": ROW})
        self.assertEqual(status, 200, body)
        self.assertEqual([(g["name"], g["count"], g["hours"], g["files"]) for g in body["groups"]],
                         [("Hero", 3, 3.0, HERO), ("Well", 2, 2.0, WELL)])

    def test_writes_nothing(self):
        self.post({"action": "split_preview", "path": ROW})
        self.assertIsNone(self.state.get_split(ROW))
        self.assertIsNotNone(self.state.get(ROW))

    def test_says_so_when_nothing_splits(self):
        with mock.patch.object(pipeline, "probe_tags", return_value={"album": "One Book"}):
            status, body = self.post({"action": "split_preview", "path": ROW})
        self.assertEqual((status, body["groups"]), (200, []))
        self.assertIn("No clean split", body["message"])

    def test_refused_for_a_converted_row(self):
        self.state.save(UnitState(ROW, "converted", confidence="HIGH", files=5))
        status, _body = self.post({"action": "split_preview", "path": ROW})
        self.assertEqual(status, 409)


class ConfirmTests(SplitWebCase):
    def groups(self):
        return [dict(name="Hero", files=HERO), dict(name="The Well", files=WELL)]

    def test_confirm_stores_the_split_and_drops_the_folder_row(self):
        status, body = self.post({"action": "split", "path": ROW, "groups": self.groups()})
        self.assertEqual((status, body["split"]), (200, 2))
        stored = self.state.get_split(ROW, SOURCE_LIBRARY)
        self.assertEqual((stored["origin"], [g["name"] for g in stored["groups"]]),
                         ("owner", ["Hero", "The Well"]))
        self.assertIsNone(self.state.get(ROW))

    def test_the_stored_split_makes_the_next_discovery_emit_the_books(self):
        self.post({"action": "split", "path": ROW, "groups": self.groups()})
        found = units.apply_splits(units.discover_units(self.lib, []), self.state.all_splits(), self.lib)[0]
        self.assertEqual(sorted(u.rel_path for u in found),
                         [f"{ROW}{units.BUCKET_SEPARATOR}book:hero",
                          f"{ROW}{units.BUCKET_SEPARATOR}book:the-well"])

    def test_no_media_is_written(self):
        before = sorted(str(p) for p in self.lib.rglob("*"))
        self.post({"action": "split", "path": ROW, "groups": self.groups()})
        self.assertEqual(sorted(str(p) for p in self.lib.rglob("*")), before)

    def test_refuses_one_book_a_foreign_file_a_repeated_file_and_a_blank_name(self):
        for groups in (
            [dict(name="Hero", files=HERO)],
            [dict(name="Hero", files=HERO), dict(name="Well", files=["Nope.mp3"])],
            [dict(name="Hero", files=HERO), dict(name="Well", files=WELL[:1] + HERO[:1])],
            [dict(name="Hero", files=HERO), dict(name="  ", files=WELL)],
            [dict(name="Hero", files=HERO), dict(name="hero", files=WELL)],
        ):
            status, _body = self.post({"action": "split", "path": ROW, "groups": groups})
            self.assertEqual(status, 400, groups)
        self.assertIsNone(self.state.get_split(ROW))
        self.assertIsNotNone(self.state.get(ROW))

    def test_a_cross_site_post_is_refused_like_the_other_actions(self):
        headers = {"Content-Type": "application/json", "Origin": "http://evil.example"}
        for action in ("split", "split_preview"):
            status, _body = self.request(
                "/api/unit", {"action": action, "path": ROW, "groups": self.groups()}, headers=headers)
            self.assertEqual(status, 403, action)
        self.assertIsNone(self.state.get_split(ROW))
        self.assertIsNotNone(self.state.get(ROW))


if __name__ == "__main__":
    unittest.main()

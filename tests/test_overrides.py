"""Operator metadata overrides: stored, applied to tags and metadata.json, shown as custom."""

import json
import pathlib
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock

from audiobind import encode, overrides, web

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.catalog import Product
from audiobind.config import CONFIG
from audiobind.matching import Match
from audiobind.state import State, UnitState

try:
    from live import sign_in_urllib, sign_out_urllib
except ImportError:
    from tests.live import sign_in_urllib, sign_out_urllib

BOOK = {
    "asin": "B005EHN61O",
    "title": "Moneyball",
    "subtitle": "The Art of Winning an Unfair Game",
    "authors": [{"name": "Michael Lewis"}],
    "narrators": [{"name": "Scott Brick"}],
    "seriesPrimary": {"name": "Baseball", "position": "2"},
    "releaseDate": "2011-03-01",
    "publisherName": "Norton",
    "language": "english",
    "description": "<p>Baseball.</p>",
}


class TestNormalise(unittest.TestCase):
    def test_unknown_fields_are_dropped(self):
        self.assertEqual(overrides.normalise({"title": "T", "evil": "x"}), {"title": "T"})

    def test_empty_means_no_override(self):
        self.assertEqual(overrides.normalise({"title": "", "series": "   "}), {})

    def test_whitespace_is_trimmed(self):
        self.assertEqual(overrides.normalise({"title": "  Moneyball  "}), {"title": "Moneyball"})

    def test_authors_split_on_semicolons(self):
        self.assertEqual(overrides.normalise({"authors": "A; B ;C"})["authors"], ["A", "B", "C"])

    def test_authors_accept_a_list(self):
        self.assertEqual(overrides.normalise({"authors": ["A", " B "]})["authors"], ["A", "B"])

    def test_absurd_lengths_are_capped(self):
        value = overrides.normalise({"title": "x" * 5000})["title"]
        self.assertEqual(len(value), overrides.MAX_LENGTH)

    def test_garbage_input_is_not_an_error(self):
        self.assertEqual(overrides.normalise(None), {})
        self.assertEqual(overrides.normalise("nope"), {})

    def test_custom_fields_lists_what_was_set(self):
        self.assertEqual(overrides.custom_fields({"title": "T", "series": "S"}), {"title", "series"})
        self.assertEqual(overrides.custom_fields({}), set())

    def test_describe_round_trips_for_the_form(self):
        described = overrides.describe({"authors": ["A", "B"], "series_index": "3"})
        self.assertEqual(described["authors"], "A;B")
        self.assertEqual(described["series_index"], "3")
        self.assertEqual(described["title"], "")


class TestApply(unittest.TestCase):
    def test_nothing_set_leaves_the_payload_alone(self):
        self.assertEqual(overrides.apply(BOOK, {}), BOOK)

    def test_the_original_payload_is_not_mutated(self):
        overrides.apply(BOOK, {"title": "Other"})
        self.assertEqual(BOOK["title"], "Moneyball")

    def test_title_author_narrator_series_are_replaced(self):
        merged = overrides.apply(
            BOOK,
            {
                "title": "Moneyball: Revised",
                "authors": "M. Lewis; Co Author",
                "narrator": "New Narrator",
                "series": "Sabermetrics",
                "series_index": "7",
            },
        )
        self.assertEqual(merged["title"], "Moneyball: Revised")
        self.assertEqual([a["name"] for a in merged["authors"]], ["M. Lewis", "Co Author"])
        self.assertEqual([n["name"] for n in merged["narrators"]], ["New Narrator"])
        self.assertEqual(merged["seriesPrimary"]["name"], "Sabermetrics")
        self.assertEqual(merged["seriesPrimary"]["position"], "7")

    def test_series_index_alone_updates_the_existing_series(self):
        merged = overrides.apply(BOOK, {"series_index": "9"})
        self.assertEqual(merged["seriesPrimary"], {"name": "Baseball", "position": "9"})

    def test_a_series_index_with_no_series_at_all_is_ignored(self):
        merged = overrides.apply({"title": "T"}, {"series_index": "9"})
        self.assertNotIn("seriesPrimary", merged)

    def test_unset_fields_keep_the_catalog_value(self):
        merged = overrides.apply(BOOK, {"title": "New"})
        self.assertEqual([a["name"] for a in merged["authors"]], ["Michael Lewis"])


class TestOverridesReachTheWrittenFiles(unittest.TestCase):
    """The whole point: a correction must end up in the tags and in metadata.json."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.tmp = pathlib.Path(self.dir.name)
        self.match = Match(
            product=Product(
                asin="B005EHN61O", title="Moneyball", authors=["Michael Lewis"], narrators=["Scott Brick"]
            )
        )
        self.custom = {
            "title": "Moneyball (Corrected)",
            "authors": "Fixed Author",
            "narrator": "Fixed Narrator",
            "series": "Fixed Series",
            "series_index": "4",
        }

    def tearDown(self):
        self.dir.cleanup()

    def test_ffmetadata_tags_use_the_overrides(self):
        book = overrides.apply(BOOK, self.custom)
        tags = encode.write_ffmetadata(self.tmp / "meta.ff", book, self.match, [])
        self.assertEqual(tags["title"], "Moneyball (Corrected)")
        self.assertEqual(tags["album"], "Moneyball (Corrected)")
        self.assertEqual(tags["artist"], "Fixed Author")
        self.assertEqual(tags["narrator"], "Fixed Narrator")
        self.assertEqual(tags["composer"], "Fixed Narrator")
        self.assertEqual(tags["series"], "Fixed Series #4")
        written = (self.tmp / "meta.ff").read_text(encoding="utf-8")
        self.assertIn("Moneyball (Corrected)", written)
        self.assertIn("Fixed Author", written)

    def test_metadata_json_uses_the_overrides(self):
        book = overrides.apply(BOOK, self.custom)
        encode.write_abs_metadata(self.tmp / "metadata.json", book, self.match, [], 3600.0)
        data = json.loads((self.tmp / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(data["title"], "Moneyball (Corrected)")
        self.assertEqual(data["authors"], ["Fixed Author"])
        self.assertEqual(data["narrators"], ["Fixed Narrator"])
        self.assertEqual(data["series"], ["Fixed Series #4"])

    def test_without_overrides_the_catalog_still_wins(self):
        encode.write_abs_metadata(self.tmp / "metadata.json", BOOK, self.match, [], 3600.0)
        data = json.loads((self.tmp / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(data["title"], "Moneyball")
        self.assertEqual(data["authors"], ["Michael Lewis"])
        self.assertEqual(data["series"], ["Baseball #2"])


class TestStateStorage(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_round_trip(self):
        self.state.set_overrides("A/B", {"title": "T"})
        self.assertEqual(self.state.get_overrides("A/B"), {"title": "T"})

    def test_no_overrides_is_an_empty_dict(self):
        self.assertEqual(self.state.get_overrides("nothing/here"), {})

    def test_overrides_survive_a_rescan_of_the_unit(self):
        """save() must not wipe a correction, exactly like the ASIN override."""
        self.state.set_overrides("A/B", {"title": "T"})
        self.state.save(UnitState(path="A/B", status="converted", title="catalog title"))
        self.assertEqual(self.state.get_overrides("A/B"), {"title": "T"})

    def test_saving_empty_overrides_clears_them(self):
        self.state.set_overrides("A/B", {"title": "T"})
        self.state.set_overrides("A/B", {})
        self.assertEqual(self.state.get_overrides("A/B"), {})

    def test_corrupt_json_is_not_fatal(self):
        self.state.save(UnitState(path="A/B", status="ready"))
        with self.state._lock:
            self.state.connection.execute("UPDATE units SET overrides = '{bad' WHERE path = ?", ("A/B",))
        self.assertEqual(self.state.get_overrides("A/B"), {})


class TestEditorUI(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.state.save(
            UnitState(
                path="Lewis/Moneyball",
                status="converted",
                title="Moneyball",
                author="Michael Lewis",
                asin="B005EHN61O",
                detail=json.dumps({"match": {"title": "Moneyball", "authors": ["Michael Lewis"]}}),
            )
        )

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_panel_has_an_input_per_editable_field(self):
        page = render_with_details(self.state)
        for name in overrides.FIELDS:
            self.assertIn(f'data-field="{name}"', page)
        self.assertIn('class="ab-edit"', page)
        self.assertIn("abSaveMeta(this)", page)

    def test_catalog_values_are_offered_as_placeholders_not_values(self):
        page = render_with_details(self.state)
        self.assertIn('placeholder="Moneyball"', page)
        self.assertIn('data-field="title" value=""', page)

    def test_lock_chips_follow_the_locked_fields(self):
        page = render_with_details(self.state)
        self.assertIn('class="ab-lock ab-lock-off" data-field="title"', page)
        self.assertIn(">Unlocked</button>", page)
        self.assertNotIn(">Locked by you</button>", page)
        self.assertIn('locked by you" hidden>locked</span>', page)  # row badge, hidden
        self.state.set_overrides("Lewis/Moneyball", {"title": "Corrected"})
        self.state.lock_fields("Lewis/Moneyball", {"title"})
        page = render_with_details(self.state)
        self.assertIn('class="ab-lock ab-lock-on" data-field="title"', page)
        self.assertIn(">Locked by you</button>", page)
        self.assertIn('class="ab-lock ab-lock-off" data-field="narrator"', page)
        self.assertIn('data-field="title" value="Corrected"', page)
        self.assertIn('locked by you">locked</span>', page)  # row badge, shown

    def test_endpoint_saves_and_clears_overrides(self):
        CONFIG.web_port = 0  # kernel picks a free port: no contention
        web.Handler.state = self.state
        server = web.serve(self.state)
        sign_in_urllib(self.state)
        try:

            def post(body):
                request = urllib.request.Request(
                    f"http://127.0.0.1:{CONFIG.web_port}/api/unit",
                    method="POST",
                    data=json.dumps(body).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(request, timeout=10) as response:
                    return json.loads(response.read())

            result = post(
                {
                    "action": "set_meta",
                    "path": "Lewis/Moneyball",
                    "fields": {"title": "Corrected", "series_index": "3"},
                }
            )
            self.assertTrue(result["ok"])
            self.assertEqual(result["custom"], ["series_index", "title"])
            self.assertEqual(
                self.state.get_overrides("Lewis/Moneyball"), {"title": "Corrected", "series_index": "3"}
            )

            result = post(
                {"action": "set_meta", "path": "Lewis/Moneyball", "fields": {"title": "", "series_index": ""}}
            )
            self.assertEqual(result["custom"], [])
            self.assertEqual(self.state.get_overrides("Lewis/Moneyball"), {})

            with self.assertRaises(urllib.error.HTTPError) as caught:
                post({"action": "set_meta", "path": "nope/nope", "fields": {"title": "x"}})
            caught.exception.close()
            self.assertEqual(caught.exception.code, 404)
        finally:
            sign_out_urllib()
            server.shutdown()
            server.server_close()


class TestConcurrentMetadataSaves(unittest.TestCase):
    """2026-12-19-web-5: a metadata save is one transaction under the book's writer claim."""

    REL = "Lewis/Moneyball"

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.state.save(UnitState(
            path=self.REL, status="converted", title="Moneyball", author="Michael Lewis",
            detail=json.dumps({"match": {"title": "Moneyball", "authors": ["Michael Lewis"]}}),
        ))
        CONFIG.web_port = 0
        web.Handler.state = self.state
        self.server = web.serve(self.state)
        sign_in_urllib(self.state)

    def tearDown(self):
        sign_out_urllib()
        self.server.shutdown()
        self.server.server_close()
        self.state.close()
        self.dir.cleanup()

    def post(self, body):
        """(status, json body) - an HTTP error is an answer here, not an exception."""
        request = urllib.request.Request(
            f"http://127.0.0.1:{CONFIG.web_port}/api/unit", method="POST",
            data=json.dumps(body).encode(), headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read())

    def test_an_overlapping_save_never_loses_its_correction_to_the_other_ones_unlock(self):
        """Save A clears the title while save B sets one. B lands inside A's save: B's 200 must
        mean B's title is stored and locked, never wiped by A's unlock a moment later."""
        self.state.set_overrides(self.REL, {"title": "Old"})
        self.state.lock_fields(self.REL, {"title"})
        real = overrides.custom_fields
        fired, b_result = [], []

        def custom_fields(data):
            # A's save asks for custom_fields of its own (empty) correction set: B goes then
            # (before the fix that was after A wrote {} and before A unlocked the old title)
            if data == {} and not fired:
                fired.append(True)
                b_result.append(self.post(
                    {"action": "set_meta", "path": self.REL, "fields": {"title": "From B"}}))
            return real(data)

        with mock.patch.object(overrides, "custom_fields", custom_fields):
            a_status, _ = self.post({"action": "set_meta", "path": self.REL, "fields": {"title": ""}})
        self.assertEqual(a_status, 200)
        self.assertEqual(len(b_result), 1, "the second save never ran inside the first")
        b_status, b_body = b_result[0]
        if b_status == 200:  # B was told its title is saved and locked: it must be
            self.assertEqual((self.state.get_overrides(self.REL), self.state.locked_fields(self.REL)),
                             ({"title": "From B"}, {"title"}), "A's unlock erased B's correction")
        # the claim is held for the whole of A's save, so B is told to try again
        self.assertEqual(b_status, 409, b_body)
        self.assertEqual(self.state.get_overrides(self.REL), {})
        self.assertEqual(self.state.locked_fields(self.REL), set())

    def test_a_save_racing_a_delete_does_not_recreate_the_book(self):
        """The book is deleted after the page loaded: Save is a 404 and the row stays gone."""
        real = overrides.normalise
        deleted = []

        def normalise(data):
            # the save has read the form (and, before the fix, already checked the row is
            # there): the book is deleted now, before anything is written
            if not deleted:
                deleted.append(self.state.delete(self.REL))
            return real(data)

        with mock.patch.object(overrides, "normalise", normalise):
            status, body = self.post({"action": "set_meta", "path": self.REL, "fields": {"title": "X"}})
        self.assertEqual(deleted, [True])
        self.assertEqual(status, 404, body)
        self.assertIsNone(self.state.get(self.REL))
        self.assertEqual(self.state.locked_fields(self.REL), set())

    def test_save_overrides_locks_unlocks_and_refuses_a_missing_row(self):
        self.assertEqual(
            self.state.save_overrides(self.REL, {"title": "T", "series": "S"}, {"title", "series"}),
            {"title", "series"})
        self.assertEqual(self.state.save_overrides(self.REL, {"series": "S"}, {"series"}), {"series"})
        self.assertEqual(self.state.get_overrides(self.REL), {"series": "S"})
        self.assertEqual(self.state.get(self.REL).title, "Moneyball")  # back to the catalog
        self.assertIsNone(self.state.save_overrides("gone/book", {"title": "T"}, {"title"}))
        self.assertIsNone(self.state.get("gone/book"))

    def test_a_malformed_save_keeps_the_stored_corrections_and_locks(self):
        """2026-12-26-web-4: a body with no 'fields', a non-object, an unknown-only object or a
        non-text value was a 200 that erased every correction and unlocked every field."""
        stored = {"title": "Mine", "narrator": "Reader", "authors": ["A. Author"]}
        self.state.save_overrides(self.REL, stored, set(stored))
        bodies = [
            {"action": "set_meta", "path": self.REL},
            {"action": "set_meta", "path": self.REL, "fields": None},
            {"action": "set_meta", "path": self.REL, "fields": []},
            {"action": "set_meta", "path": self.REL, "fields": ["title", "Mine"]},
            {"action": "set_meta", "path": self.REL, "fields": "title=Mine"},
            {"action": "set_meta", "path": self.REL, "fields": {}},
            {"action": "set_meta", "path": self.REL, "fields": {"titel": "typo", "asin": "B000000000"}},
            {"action": "set_meta", "path": self.REL, "fields": {"title": {"x": 1}}},
            {"action": "set_meta", "path": self.REL, "fields": {"narrator": ["R"]}},
            {"action": "set_meta", "path": self.REL, "fields": {"authors": [1, 2]}},
        ]
        for body in bodies:
            with self.subTest(body=body):
                status, answer = self.post(body)
                self.assertEqual(status, 400, answer)
                self.assertIn("nothing was changed", answer["error"])
                self.assertEqual(self.state.get_overrides(self.REL), stored)
                self.assertEqual(self.state.locked_fields(self.REL), set(stored))

    def test_well_formed_saves_still_clear_and_set(self):
        """The editor's own shapes keep working: every box sent, an emptied box clears its
        field, null clears too, and authors may be a list of names."""
        self.state.save_overrides(self.REL, {"title": "Mine", "narrator": "Reader"}, {"title", "narrator"})
        status, body = self.post({"action": "set_meta", "path": self.REL, "fields": {
            "title": "New", "authors": "", "narrator": None, "series": "", "series_index": ""}})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.state.get_overrides(self.REL), {"title": "New"})
        self.assertEqual(self.state.locked_fields(self.REL), {"title"})
        status, body = self.post({"action": "set_meta", "path": self.REL,
                                  "fields": {"authors": ["X", "Y"], "unknown": "ignored"}})
        self.assertEqual(status, 200, body)
        self.assertEqual(self.state.get_overrides(self.REL), {"authors": ["X", "Y"]})

    def test_a_save_while_another_run_holds_the_book_is_refused(self):
        with self.state.unit_writer(self.REL):
            status, body = self.post({"action": "set_meta", "path": self.REL, "fields": {"title": "X"}})
        self.assertEqual(status, 409, body)
        self.assertEqual(self.state.get_overrides(self.REL), {})


if __name__ == "__main__":
    unittest.main()

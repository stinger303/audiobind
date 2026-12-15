"""B2: the status page reads overrides and detail in bulk, and one odd row cannot take the page down."""

import json
import pathlib
import tempfile
import unittest
from unittest import mock

from audiobind import abs_layout, discover, series, web

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.state import State, UnitState
from audiobind.util import loads_dict


class TestLoadsDict(unittest.TestCase):
    def test_only_a_json_object_survives(self):
        self.assertEqual(loads_dict('{"a": 1}'), {"a": 1})
        for raw in (None, "", "{}", "[]", "null", "5", '"x"', "{bad", "not json", b"\xff", 7):
            self.assertEqual(loads_dict(raw), {}, repr(raw))

    def test_the_modules_that_each_had_a_copy_share_it(self):
        for module in (abs_layout, series, discover):
            self.assertIs(module._loads, loads_dict, module.__name__)


class TestAllOverrides(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.state = State(pathlib.Path(self.dir.name))
        self.addCleanup(self.state.close)

    def test_it_agrees_with_get_overrides_for_every_row(self):
        for name in ("A/One", "A/Two", "A/Three", "A/Four"):
            self.state.save(UnitState(path=name, status="review"))
        self.state.set_overrides("A/One", {"title": "Mine", "series": "S"})
        self.state.set_overrides("A/Two", {})
        self.state.connection.execute("UPDATE units SET overrides = '[1]' WHERE path = 'A/Three'")  # not an object
        self.state.connection.execute("UPDATE units SET overrides = 'junk' WHERE path = 'A/Four'")
        every = self.state.all_overrides()
        self.assertEqual(every, {"A/One": {"title": "Mine", "series": "S"}})
        for path in ("A/One", "A/Two", "A/Three", "A/Four", "A/Missing"):
            self.assertEqual(every.get(path, {}), self.state.get_overrides(path), path)


class TestNarrowReaders(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.state = State(pathlib.Path(self.dir.name))
        self.addCleanup(self.state.close)
        for i, status in enumerate(("review", "held", "review", "converted")):
            self.state.save(
                UnitState(path=f"A/B{i}", status=status, title=f"T{i}", author="Au", hours=1.5, output=f"/o/{i}.m4b" if i == 3 else "",
                          detail=json.dumps({"x": "y" * 500}), alternates=json.dumps([{"asin": "B0"}]))
            )

    def test_all_without_blobs_keeps_every_field_but_the_blobs(self):
        full, light = self.state.all(), self.state.all(blobs=False)
        self.assertEqual([u.path for u in full], [u.path for u in light])  # same order
        for a, b in zip(full, light):
            self.assertEqual(
                {**a.__dict__, "detail": "", "alternates": ""}, b.__dict__, a.path
            )
        self.assertTrue(all(u.detail and u.alternates for u in full))
        self.assertEqual([u.path for u in self.state.all("review", blobs=False)], [u.path for u in self.state.all("review")])

    def test_statuses_of_looks_up_only_the_asked_rows(self):
        self.assertEqual(self.state.statuses_of(["A/B0", "A/B3", "A/Gone", "A/B0"]), {"A/B0": "review", "A/B3": "converted"})
        self.assertEqual(self.state.statuses_of([]), {})
        many = [f"A/B{i}" for i in range(1200)]  # more than one chunk
        self.assertEqual(set(self.state.statuses_of(many)), {"A/B0", "A/B1", "A/B2", "A/B3"})

    def test_rail_counts_subtract_the_queued_books_by_status(self):
        counts = self.state.counts()
        with mock.patch.object(web, "in_flight_units", return_value={"A/B0", "A/B1", "A/Gone", "A/B3"}):
            rail = web.rail_counts(self.state, counts)
        # A/B0 review, A/B1 held; the converted one is not an attention status; A/Gone is not in the table
        self.assertEqual((rail["review"], rail["held"]), (counts["review"] - 1, counts["held"] - 1))
        with mock.patch.object(web, "in_flight_units", return_value=set()):
            self.assertEqual(web.rail_counts(self.state, counts)["review"], counts["review"])


class TestRenderReadsInBulk(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.state = State(pathlib.Path(self.dir.name))
        self.addCleanup(self.state.close)

    def test_a_row_whose_detail_is_not_an_object_does_not_break_the_page(self):
        for i, raw in enumerate(("[]", "null", "5", '"text"', "{bad", "")):
            self.state.save(UnitState(path=f"A/B{i}", status="review", title=f"Book {i}", detail=raw))
        self.state.save(UnitState(path="A/Good", status="review", title="Good Book", detail=json.dumps({"match": {"title": "Good"}})))
        for status in ("", "attention", "review", "all"):
            html = web.render(self.state, status)
            self.assertIn("Good Book", html, status)
            self.assertIn("Book 0", html, status)

    def test_render_makes_no_per_row_overrides_query(self):
        for i in range(25):
            self.state.save(UnitState(path=f"A/B{i}", status="held", title=f"Book {i}"))
        self.state.set_overrides("A/B3", {"title": "Corrected"})
        with mock.patch.object(State, "get_overrides", side_effect=AssertionError("per-row query")):
            html = web.render(self.state, "held")
        self.assertIn("Book 7", html)

    def test_filtered_page_fetches_blobs_only_for_rendered_rows(self):
        for path, status, title in (
            ("A/Shown", "review", "Target shown"),
            ("A/Overflow", "review", "Target overflow"),
            ("A/Queued", "review", "Target queued"),
            ("A/Other", "review", "Other"),
            ("A/Converted", "converted", "Target converted"),
        ):
            self.state.save(UnitState(
                path=path, status=status, title=title,
                detail=json.dumps({"source": {"codecs": ["test codec"]}}),
            ))
        self.state.connection.execute("UPDATE units SET updated_at = 1 WHERE path = 'A/Shown'")
        self.state.connection.execute("UPDATE units SET updated_at = 0 WHERE path = 'A/Overflow'")

        queries = []
        self.state.connection.set_trace_callback(queries.append)
        try:
            with mock.patch.object(web, "in_flight_units", return_value={"A/Queued"}), \
                    mock.patch.object(web, "MAX_ROWS", 1), \
                    mock.patch.object(web, "read_sort", return_value=("scan", "desc")):
                page = web.render(self.state, "review", "Target")
        finally:
            self.state.connection.set_trace_callback(None)

        self.assertIn('<span class="ab-count" id="ab-rail-total">4</span>', page)  # p7-perf item 4 added the id
        self.assertIn("Target shown", page)
        self.assertNotIn("Audio format: test codec", page)  # P7: the window is fetched when the book opens
        self.assertIn("Audio format: test codec", web.render_detail(self.state, self.state.get("A/Shown")))
        self.assertIn("Showing 1&ndash;1 of 2", page)
        self.assertIn('<option value="attention">Needs your review (3)</option>', page)
        self.assertNotIn("Target queued", page)
        self.assertNotIn("Target overflow", page)
        self.assertNotIn("Target converted", page)

        lookups = [sql for sql in queries if sql.startswith("SELECT path, status FROM units WHERE path IN")]
        self.assertEqual(lookups, ["SELECT path, status FROM units WHERE path IN ('A/Queued')"])
        # The series shelf reads match metadata independently of the table view.
        blob_reads = [
            sql for sql in queries
            if "FROM units" in sql and not sql.startswith("SELECT path, status, asin, asin_override,")
            # P8: the Series filter's names come from one SQL query that reads series names, not rows
            and not sql.startswith("SELECT DISTINCT")
            and (sql.startswith("SELECT *") or "detail" in sql or "alternates" in sql)
        ]
        # P7 item 2: one query selects, orders and bounds the page (LIMIT = MAX_ROWS), blobs included; no
        # second pass hydrates, and no query reads rows past the limit
        self.assertEqual(len(blob_reads), 1, blob_reads)
        select = "SELECT * FROM units WHERE status = 'review' AND path NOT IN"
        self.assertTrue(blob_reads[0].startswith(select), blob_reads[0])
        self.assertTrue(blob_reads[0].endswith(" LIMIT 1 OFFSET 0"), blob_reads[0])

    def test_an_override_still_shows_in_the_detail_panel(self):
        self.state.save(UnitState(path="A/One", status="review", title="One"))
        self.state.set_overrides("A/One", {"title": "Corrected Title"})
        self.assertIn("Corrected Title", render_with_details(self.state, "review"))

    def test_rendering_leaves_the_reopen_flag_alone(self):  # P2-4: only an acknowledgement clears it
        self.state.save(UnitState(path="A/One", status="review", title="One", detail=json.dumps({"reopen": True})))
        web.render(self.state, "review")
        self.assertTrue(json.loads(self.state.get("A/One").detail)["reopen"])


if __name__ == "__main__":
    unittest.main()

import json
import pathlib
import tempfile
import unittest
import urllib.error
import urllib.request

from audiobind import web

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.config import CONFIG
from audiobind.state import State, UnitState

try:
    from pageassets import inline_assets
except ImportError:
    from tests.pageassets import inline_assets

try:
    from live import audited_row, published_row, sign_in_urllib, sign_out_urllib
except ImportError:
    from tests.live import audited_row, published_row, sign_in_urllib, sign_out_urllib


class TestEncodingBookHidden(unittest.TestCase):
    """The book encoding right now is not in the queue, but must leave the lists too."""

    def setUp(self):
        from audiobind.control import CONTROL

        self.control = CONTROL
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.state.save(UnitState(path="A/Zorblax", status="review", title="Zorblax Saga", hours=1))
        self.control._queue.clear()
        self.control.end_unit()

    def tearDown(self):
        self.control.end_unit()
        self.control._queue.clear()
        self.state.close()
        self.dir.cleanup()

    @staticmethod
    def sections(page):
        # LIBRARY-REDESIGN: the counts live in the status filter, not in chips
        table = page.split('<tbody id="ab-body">')[1].split("</tbody>")[0]
        statuses = page.split('<select id="ab-f-status"')[1].split("</select>")[0]
        return table, statuses

    def test_encoding_book_leaves_table_chips_and_needs_you(self):
        self.control.begin_unit("A/Zorblax")
        page = render_with_details(self.state)
        table, chips = self.sections(page)
        self.assertNotIn("Zorblax Saga", table)
        self.assertNotIn("Zorblax Saga", page)  # nowhere else either; banner shows the path
        self.assertNotIn('value="review"', chips)
        self.assertNotIn("Needs your review", chips)
        self.assertNotIn("ab-shelf", page)
        self.assertEqual(web.rail_counts(self.state, self.state.counts())["review"], 0)

    def test_current_and_queued_together_are_not_double_counted(self):
        self.control.enqueue("A/Zorblax")
        self.control.current_unit = "A/Zorblax"  # both at once, as a race could leave it
        self.assertEqual(web.rail_counts(self.state, self.state.counts())["review"], 0)
        page = render_with_details(self.state)
        self.assertNotIn('value="attention"', self.sections(page)[1])
        self.assertEqual(web.rail_counts(self.state, self.state.counts())["attention"], 0)

    def test_idle_book_still_listed(self):
        page = render_with_details(self.state)
        table, chips = self.sections(page)
        self.assertIn("Zorblax Saga", table)
        self.assertIn('<option value="review">Check matches (1)</option>', chips)
        self.assertIn("Needs your review (1)</option>", chips)
        self.assertEqual(web.rail_counts(self.state, self.state.counts())["review"], 1)


class TestRender(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        for i, status in enumerate(["converted", "ready", "ready", "review", "held", "failed"]):
            self.state.save(
                UnitState(
                    path=f"Author/Book {i}",
                    status=status,
                    confidence="HIGH",
                    title=f"Book {i}",
                    hours=2.5,
                    files=3,
                    src_mb=120,
                )
            )

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_keyboard_listeners_follow_book_field_focus(self):
        page = inline_assets(render_with_details(self.state, "all"))
        helper = page.split("function abKeepFieldVisible(event) {", 1)[1].split("function abBookWin()", 1)[0]
        self.assertIn("document.addEventListener('focusin', abKeepFieldVisible)", helper)
        self.assertIn("if (!viewport ||", helper)
        self.assertIn("field.addEventListener('blur'", helper)
        for event in ("resize", "scroll"):
            self.assertIn(f"viewport.addEventListener('{event}', reveal)", helper)
            self.assertIn(f"viewport.removeEventListener('{event}', reveal)", helper)

    def test_shows_every_book_not_just_a_page_of_them(self):
        page = render_with_details(self.state, "all")
        for i in range(6):
            self.assertIn(f"Book {i}", page)

    def test_status_filter_narrows_the_table(self):
        page = render_with_details(self.state, "ready")
        # Table rows show only ready books; there is no shelf repeating problem books any more
        self.assertIn("Book 1", page)
        self.assertIn("Book 2", page)
        self.assertNotIn("Book 0", page)  # converted
        self.assertNotIn("Book 3", page)  # review
        body_content = page.split('<tbody id="ab-body">')[1].split("</tbody>")[0]
        self.assertNotIn("Book 3", body_content)

    def test_status_filter_carries_counts(self):
        page = render_with_details(self.state)
        self.assertIn('<option value="ready">Ready (2)</option>', page)

    def test_unknown_filter_falls_back_to_everything(self):
        page = render_with_details(self.state, "nonsense")
        self.assertIn("Book 0", page)

    def test_detail_panel_carries_source_and_output(self):
        page = render_with_details(self.state, "all")
        self.assertIn("Author/Book 0", page)  # source path in the panel
        self.assertIn("120 MB", page)

    def test_version_string_is_real(self):
        from audiobind import __version__

        page = render_with_details(self.state)
        self.assertIn(f"v{__version__}", page)

    def test_encoding_strip_hidden_when_idle(self):
        page = render_with_details(self.state)
        self.assertNotIn('class="ab-queue"', page)

    def test_status_filters_are_offered_in_the_status_control(self):
        page = render_with_details(self.state)
        statuses = page.split('<select id="ab-f-status"', 1)[1].split("</select>", 1)[0]
        page = statuses + page.split("</aside>", 1)[0]
        self.assertIn('<option value="review"', page)
        self.assertIn('<option value="held"', page)
        self.assertIn('<option value="failed"', page)
        # Each rail item carries the live count
        self.assertIn('class="ab-count"', page)

    def test_needs_you_renders_from_held_review_failed(self):
        page = render_with_details(self.state)
        # 3 problem units: review, held, failed - the default view, no shelf
        self.assertNotIn('id="ab-shelf"', page)
        self.assertIn('<option value="attention" selected>Needs your review (3)</option>', page)
        body = page.split('<tbody id="ab-body">')[1].split("</tbody>")[0]
        for title in ("Conversion failed", "Held", "Review"):
            self.assertIn(f'<span class="ab-group-t">{title}</span>', body)
        # Each problem row rendered, nothing else
        self.assertIn("Book 3", body)
        self.assertIn("Book 4", body)
        self.assertIn("Book 5", body)
        self.assertNotIn("Book 0", body)

    def test_all_clear_when_nothing_needs_attention(self):
        import pathlib
        import tempfile

        from audiobind.state import State

        d = tempfile.TemporaryDirectory()
        s = State(pathlib.Path(d.name))
        try:
            s.save(UnitState(path="Done/Book", status="converted", title="Done", hours=1))
            s.save(UnitState(path="Ready/Book", status="ready", title="Ready", hours=1))
            page = render_with_details(s)
            self.assertIn("Nothing needs your review.</p>", page)
            self.assertNotIn("ab-shelf", page)
            statuses = page.split('<select id="ab-f-status"', 1)[1].split("</select>", 1)[0]
            self.assertNotIn('value="attention"', statuses)
        finally:
            s.close()
            d.cleanup()


class TestReasonLine(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.state.save(
            UnitState(
                path="Author/Held Book",
                status="held",
                confidence="HIGH",
                title="Held Book",
                hours=5.2,
                files=3,
                src_mb=120,
                note="",
            )
        )
        self.state.save(
            UnitState(
                path="Author/Failed Book",
                status="failed",
                confidence="MEDIUM",
                title="Failed Book",
                hours=0,
                files=1,
                src_mb=0,
                note="the encoder returned an error",
            )
        )
        self.state.save(
            UnitState(
                path="Author/Review Book",
                status="review",
                confidence="LOW",
                title="Review Book",
                hours=0,
                files=1,
                src_mb=0,
                note="",
            )
        )

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_held_rows_render_a_reason_line(self):
        page = render_with_details(self.state)
        self.assertIn('class="ab-why"', page)
        self.assertNotIn("ab-breason", page)
        self.assertIn("5.2", page)  # hours in the reason

    def test_failed_rows_render_a_short_reason(self):
        page = render_with_details(self.state)
        self.assertIn('<span class="ab-why-l">Conversion failed</span>', page)

    def test_converted_rows_do_not_render_a_reason(self):
        self.state.save(UnitState(path="Author/Done", status="converted", title="Done", hours=1, files=1))
        page = render_with_details(self.state, "all")
        # Only the Done row itself should have no reason
        done_row_start = page.find('data-path="Author/Done"')
        done_row = page[done_row_start:page.find("</tr>", done_row_start)]
        self.assertNotIn("ab-breason", done_row)
        self.assertNotIn('class="ab-why"', done_row)


class TestCompactActions(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.state.save(
            UnitState(path="Author/Book", status="held", confidence="LOW", title="Book", hours=1, files=1)
        )

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_row_actions_are_a_visible_kebab_not_hover_buttons(self):
        page = render_with_details(self.state)
        self.assertNotIn("ab-rowact", page)  # the hover-only button strip is gone
        self.assertNotIn("tr:hover .ab-", web.STYLES)  # hover is orientation only
        self.assertIn(".ab-tbl tbody tr:hover{background", web.STYLES)
        row = page.split('<tr class="urow"')[1].split("</tr>")[0]
        self.assertIn('class="ab-kebab"', row)

    def test_actions_still_render_for_problem_rows(self):
        page = inline_assets(render_with_details(self.state))
        # LIBRARY-REDESIGN: the book window's action row and the kebab carry the four actions
        self.assertIn(">Check match</button>", page)
        self.assertIn(">Convert</button>", page)
        self.assertRegex(page, r'data-act="asin"[^>]*>Use this ASIN</button>')
        self.assertIn("function abEditAsin(", page)
        self.assertIn("set_asin')\">Choose the exact Audible edition</button>", page)


class TestDeleteUI(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.state.save(
            UnitState(path="Author/Book", status="held", confidence="LOW", title="Book", hours=1, files=1)
        )

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_delete_button_is_in_detail_panel_not_the_row(self):
        page = render_with_details(self.state)
        # Delete appears in the book window's action row (the section waiting in #ab-bookstore)
        detail_section = page.split('<section class="dd"')[1].split("</section>")[0]
        self.assertIn(">Delete<", detail_section)
        # The confirmation is now a shared modal, not inline
        self.assertIn('id="ab-modal"', page)
        # The row itself should NOT have Delete (the kebab says "Delete&hellip;"), and no shelf
        row = page.split('<tr class="urow"')[1].split("</tr>")[0]
        self.assertNotIn(">Delete<", row)
        self.assertNotIn('id="ab-shelf"', page)

    def test_confirm_strip_warns_of_permanent_deletion(self):
        self.addCleanup(setattr, CONFIG, "trash_retention_days", CONFIG.trash_retention_days)
        CONFIG.trash_retention_days = 0
        page = render_with_details(self.state)
        # the warning leads with the permanence (fetched when Delete opens, P7), and the second step is
        # an explicit button
        self.assertIn("This permanently ", web.delete_preflight(self.state, "Author/Book")["summary"])
        self.assertNotIn("This permanently ", page)
        self.assertIn("DELETE PERMANENTLY", page)
        self.assertNotIn("if the checks pass", page)
        self.assertIn(">Cancel<", page)
        self.assertNotIn("Move to trash", page)
        self.assertNotIn("Type DELETE", page)

    def test_delete_js_functions_present(self):
        page = inline_assets(render_with_details(self.state))
        self.assertIn("function unitDelete(", page)
        self.assertIn("function abModalConfirm(", page)
        self.assertIn("function abModalCancel(", page)
        self.assertIn("function abOpenDeleteModal(", page)
        self.assertIn('id="ab-modal"', page)
        self.assertIn("Escape", page)  # escape key handler wired


class TestDeleteHandler(unittest.TestCase):
    """Hard delete, exercised through the real HTTP handler."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.lib = self.root / "library"
        self.out = self.root / "output"
        self.lib.mkdir()
        self.out.mkdir()
        self.state = State(self.root / "state")
        self.addCleanup(setattr, CONFIG, "state_dir", CONFIG.state_dir)
        CONFIG.state_dir = self.root / "state"
        self.saved = (CONFIG.library_root, CONFIG.output_root, CONFIG.web_port)
        CONFIG.library_root, CONFIG.output_root = self.lib, self.out
        CONFIG.web_port = 0
        self.server = web.serve(self.state)
        self.base = "http://127.0.0.1:%d" % CONFIG.web_port
        sign_in_urllib(self.state)

    def tearDown(self):
        sign_out_urllib()
        self.server.shutdown()
        self.server.server_close()
        web.Handler.state = None
        CONFIG.library_root, CONFIG.output_root, CONFIG.web_port = self.saved
        self.state.close()
        self.tmp.cleanup()

    def post(self, payload):
        req = urllib.request.Request(
            self.base + "/api/unit",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def make_book(self):
        src = self.lib / "Author" / "Book"
        src.mkdir(parents=True, exist_ok=True)
        (src / "01.mp3").write_text("audio")
        out_book = self.out / "Author" / "Book"
        out_book.mkdir(parents=True, exist_ok=True)
        (out_book / "Book.m4b").write_text("m4b")
        self.state.save(
            audited_row(self.lib, published_row(UnitState(
                path="Author/Book", status="converted", title="Book", output=str(out_book / "Book.m4b")
            )))
        )
        return src, out_book

    def test_delete_refuses_without_confirm(self):
        status, body = self.post({"action": "delete", "path": "Author/Book"})
        self.assertEqual(status, 400)
        self.assertIn("confirmation", body["error"])

    def test_hard_delete_removes_source_output_and_row(self):
        src, out_book = self.make_book()
        status, body = self.post({"action": "delete", "path": "Author/Book", "confirm": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["source_removed"])
        self.assertEqual(body["output"], "removed")
        self.assertFalse(src.exists())
        self.assertFalse(out_book.exists())
        self.assertIsNone(self.state.get("Author/Book"))

    def test_delete_with_no_published_output_still_removes_the_source(self):
        src = self.lib / "Author" / "Book"
        src.mkdir(parents=True)
        (src / "01.mp3").write_text("audio")
        self.state.save(audited_row(self.lib, UnitState(path="Author/Book", status="review")))
        status, body = self.post({"action": "delete", "path": "Author/Book", "confirm": True})
        self.assertEqual(status, 200)
        self.assertTrue(body["source_removed"])
        self.assertEqual(body["output"], "absent")
        self.assertFalse(src.exists())
        self.assertIsNone(self.state.get("Author/Book"))

    def test_delete_on_a_read_only_library_keeps_the_source(self):
        # the documented, recommended setup mounts the library :ro - a delete then
        # removes the published output and forgets the book, and says so
        src, out_book = self.make_book()
        src.chmod(0o500)
        try:
            status, body = self.post({"action": "delete", "path": "Author/Book", "confirm": True})
        finally:
            src.chmod(0o755)
        self.assertEqual(status, 200)
        self.assertFalse(body["source_removed"])
        self.assertTrue(body["source_kept"])
        self.assertEqual(body["output"], "removed")
        self.assertTrue(src.exists())
        self.assertIsNone(self.state.get("Author/Book"))

    def test_delete_refuses_path_traversal(self):
        # the row must exist for the request to reach the traversal guard
        self.state.save(UnitState(path="../escape", status="review"))
        status, body = self.post({"action": "delete", "path": "../escape", "confirm": True})
        self.assertEqual(status, 400)
        self.assertIn("escapes", body["error"])
        # and nothing outside the library root was touched
        self.assertFalse((self.root / "escape").exists())

    def test_delete_refuses_while_encoding(self):
        from audiobind.control import CONTROL

        self.make_book()
        CONTROL.begin_unit("Author/Book")
        try:
            status, body = self.post({"action": "delete", "path": "Author/Book", "confirm": True})
            self.assertEqual(status, 409)
            self.assertIn("encoding", body["error"])
            self.assertTrue((self.lib / "Author" / "Book").exists())
        finally:
            CONTROL.end_unit()


if __name__ == "__main__":
    unittest.main()

"""0.16.0 ingest in the web UI: badge, source path, delete (output only), shelf, API fields."""

import re
import unittest
from dataclasses import replace
from unittest import mock

from audiobind import ingest, web

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.advice import explain
from audiobind.config import CONFIG
from audiobind.state import UnitState

try:
    from live import LiveServerCase, audited_row, published_row
except ImportError:
    from tests.live import LiveServerCase, audited_row, published_row

try:
    from test_ingest_discovery import touch, tree_snapshot
except ImportError:
    from tests.test_ingest_discovery import touch, tree_snapshot

TORRENT = "Andy Weir - Project Hail Mary (2021) [TRACKER]"
KEY = "ingest:" + TORRENT
SEEDING = "the files are a torrent that is still seeding in qBittorrent"


class IngestWebCase(LiveServerCase):
    def setUp(self):
        super().setUp()
        self.ingest_root = self.root / "ingest"
        self.ingest_root.mkdir()
        self.saved_ingest = (CONFIG.ingest_dir, ingest._DISABLED_AT_START)
        CONFIG.ingest_dir = str(self.ingest_root)
        ingest._DISABLED_AT_START = ""
        touch(str(self.ingest_root / TORRENT / "01.mp3"))
        touch(str(self.lib / "Author" / "Book" / "01.mp3"))
        self.state.save(UnitState(path=KEY, status="review", confidence="LOW", title="Project Hail Mary",
                                  author="Andy Weir", note="", hours=16.2))
        self.state.save(UnitState(path="Author/Book", status="review", confidence="LOW", title="Library Book",
                                  author="Someone", hours=8.0))

    def tearDown(self):
        CONFIG.ingest_dir, ingest._DISABLED_AT_START = self.saved_ingest
        super().tearDown()

    def row_html(self, html, key):
        """The table row and its book window section for one book (LIBRARY-REDESIGN: the section waits
        in #ab-bookstore, outside the list)."""
        attr = web._attr(key)
        start = html.index(f'<tr class="urow" data-on-click="abOpenBook(this, event)" data-path="{attr}"')
        row = html[start:html.index("</tr>", start)]
        found = re.search(rf'<section class="dd" data-path="{re.escape(attr)}".*?</section>', html, re.S)
        return row + found.group(0)


class TestIngestRows(IngestWebCase):
    def test_ingest_rows_carry_the_badge_and_library_rows_do_not(self):
        html = render_with_details(self.state)
        ingest_row = self.row_html(html, KEY)
        library_row = self.row_html(html, "Author/Book")
        self.assertIn('class="ab-ingest-badge"', ingest_row)
        self.assertIn("&#8675; watch folder", ingest_row)
        self.assertNotIn("ab-ingest-badge", library_row)
        # same table, same columns
        cells = [r.split("</tr>")[0].count("<td") for r in (ingest_row, library_row)]
        self.assertEqual(cells[0], cells[1])

    def test_badge_class_is_new_and_styled(self):
        self.assertIn(".ab-ingest-badge{", web.STYLES)
        self.assertEqual(web.STYLES.count(".ab-ingest-badge{"), 1)

    def test_a_row_with_no_measured_length_still_renders(self):
        """Live, 2026-12-07: two interrupted ingests had no match and no hours, and the book window
        crashed the whole library page with a TypeError on {hr:.2f} - the app was unreachable."""
        self.state.save(UnitState(path=KEY, status="review", note="", hours=None))
        html = render_with_details(self.state)
        panel = self.row_html(html, KEY)
        self.assertIn("length not measured yet", panel)
        self.assertNotIn("hours of audio", panel)

    def test_detail_panel_shows_the_container_source_dir(self):
        html = render_with_details(self.state)
        expected = web._html(str(self.ingest_root / TORRENT))
        self.assertIn(f"Watch folder source (read-only, still seeding): <span class=\"dim\"><code>{expected}</code>",
                      self.row_html(html, KEY))
        # the library panel is unchanged: its rel path, no ingest wording
        library_row = self.row_html(html, "Author/Book")
        self.assertIn('<span class="dim"><code>Author/Book</code></span>', library_row)
        self.assertNotIn("Watch folder source", library_row)

    def test_delete_controls_are_marked_for_ingest_rows_only(self):
        html = render_with_details(self.state)
        ingest_row = self.row_html(html, KEY)
        library_row = self.row_html(html, "Author/Book")
        # the row (the Source filter reads it) + the kebab + the book window's Delete
        self.assertEqual(ingest_row.count('data-source="ingest"'), 3)
        # P7: the wording is no longer in the page; it is fetched when Delete is opened
        self.assertNotIn("keep seeding", ingest_row)
        self.assertIn(f'data-delete-preflight="{web.DELETE_PREFLIGHT_ROUTE}"', ingest_row)
        self.assertIn("keep seeding", web.delete_preflight(self.state, KEY)["summary"])
        self.assertIn(">Remove from library</button>", ingest_row)
        self.assertNotIn(">Remove from library</button>", library_row)
        self.assertNotIn('data-source="ingest"', library_row)
        self.assertEqual(library_row.count('data-source="library"'), 1)  # the row only
        self.assertIn("Library Book goes to Trash",
                      web.delete_preflight(self.state, "Author/Book")["summary"])

    def test_ux5_ingest_delete_trashes_the_published_copy_and_names_the_source(self):
        """2026-12-17-ux-5: deleting a watch-folder book's converted copy deletes published audio. The
        preflight must say so (the modal's button reads DELETE PERMANENTLY from it) and name the source
        files that stay."""
        folder = self.out / "Andy Weir" / "Project Hail Mary"
        touch(str(folder / "Project Hail Mary.m4b"), b"m4b")
        row = self.state.get(KEY)
        self.state.save(published_row(replace(row, status="converted",
                                              output=str(folder / "Project Hail Mary.m4b"))))
        found = web.delete_preflight(self.state, KEY)
        self.assertIs(found["deletes_files"], True)
        self.assertIn("Project Hail Mary goes to Trash", found["summary"])
        self.assertIn("Restore deleted files for 7 days from Settings → Trash.", found["summary"])
        source = str(self.ingest_root / TORRENT)
        self.assertIn(f"Your source files in {source} stay untouched", found["summary"])

    def test_ux5_ingest_delete_with_no_published_copy_deletes_nothing(self):
        found = web.delete_preflight(self.state, KEY)
        self.assertIs(found["deletes_files"], False)
        self.assertNotIn("cannot be undone", found["summary"])

    def test_search_for_ingest_narrows_to_ingest_rows(self):
        body = re.search(r'<tbody id="ab-body">(.*?)</tbody>', render_with_details(self.state, query="ingest"), re.S)
        self.assertIn("Project Hail Mary", body.group(1))
        self.assertNotIn("Library Book", body.group(1))

    def test_unmatched_ingest_row_is_in_needs_you_with_the_usual_wording(self):
        html = render_with_details(self.state)
        self.assertNotIn('id="ab-shelf"', html)
        body = html.split('<tbody id="ab-body">')[1].split("</tbody>")[0]
        row_start = body.index(
            f'<tr class="urow" data-on-click="abOpenBook(this, event)" data-path="{web._attr(KEY)}"')
        self.assertLess(body.index('<span class="ab-group-t">Review</span>'), row_start)
        row = body[row_start:body.index("</tr>", row_start)]
        why, _todo = explain("review", "LOW", "", {}, tier=str(CONFIG.auto_convert))
        self.assertIn(web._attr(why), row)  # the full sentence on the WHY cell's hover
        self.assertIn('<span class="ab-why-l">Low match</span>', row)
        self.assertIn("ab-ingest-badge", row)
        actions = self.row_html(html, KEY)
        for label in (">Check match<", ">Convert<", ">Use this ASIN<", "Choose the exact Audible edition"):
            self.assertIn(label, actions)

    def test_no_badge_anywhere_when_there_are_no_ingest_rows(self):
        self.state.delete(KEY)
        CONFIG.ingest_dir = ""
        html = render_with_details(self.state)
        self.assertNotIn('class="ab-ingest-badge"', html)
        self.assertNotIn('data-source="ingest"', html)


class TestIngestDelete(IngestWebCase):
    """0.19.0-dev13: Delete on an ingest row removes only the converted output and forgets the
    row; the torrent's files under /ingest are never touched (tests/test_ingest_dismiss.py has
    the rest)."""

    def test_delete_on_an_ingest_row_never_touches_the_torrent(self):
        before = tree_snapshot(self.ingest_root)
        status, body = self.post({"action": "delete", "path": KEY, "confirm": True})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["source_kept"])
        self.assertEqual(body["source_kept_reason"], SEEDING)
        self.assertFalse(body["source_removed"])
        self.assertIsNone(self.state.get(KEY))
        self.assertEqual(tree_snapshot(self.ingest_root), before)

    def test_ingest_off_still_only_removes_the_row(self):
        CONFIG.ingest_dir = ""
        status, body = self.post({"action": "delete", "path": KEY, "confirm": True})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["dismissed"])
        self.assertTrue((self.ingest_root / TORRENT / "01.mp3").exists())

    def test_library_delete_still_works(self):
        self.state.save(audited_row(self.lib, self.state.get("Author/Book")))
        status, body = self.post({"action": "delete", "path": "Author/Book", "confirm": True})
        self.assertEqual(status, 200, body)
        self.assertIsNone(self.state.get("Author/Book"))
        self.assertNotIn("dismissed", body)
        self.assertFalse(self.state.is_dismissed("Author/Book"))
        self.assertTrue((self.ingest_root / TORRENT / "01.mp3").exists())


class TestIngestApi(IngestWebCase):
    def test_units_endpoint_includes_source(self):
        status, body = self.request("/api/units")
        self.assertEqual(status, 200)
        sources = {u["path"]: u["source"] for u in body["units"]}
        self.assertEqual(sources, {KEY: "ingest", "Author/Book": "library"})

    def test_state_endpoint_reports_the_ingest_dir(self):
        status, body = self.request("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(body["ingest_dir"], str(self.ingest_root))
        self.assertTrue(body["ingest_enabled"])
        self.assertIn("counts", body)  # additive: the existing fields are all still there

    def test_state_endpoint_with_ingest_off(self):
        CONFIG.ingest_dir = ""
        _status, body = self.request("/api/state")
        self.assertEqual(body["ingest_dir"], "")
        self.assertFalse(body["ingest_enabled"])


class TestPageScript(unittest.TestCase):
    def test_ingest_delete_opens_the_confirm_modal_with_its_own_wording(self):
        start = web.SCRIPT.index("function abOpenDeleteModal")
        body = web.SCRIPT[start:web.SCRIPT.index("function abModalCancel", start)]
        self.assertIn("dataset.source === 'ingest'", body)
        # the modal confirms first: the only request it makes is the read-only warning (P7), never the delete
        self.assertIn("fetch('/api/delete-preflight?path='", body)
        self.assertNotIn("'/api/unit'", body)
        self.assertIn("'Remove from Audiobind?'", body)
        self.assertIn("warning.textContent = result.summary", body)
        self.assertIn("'Remove from library'", body)
        self.assertIn("'DELETE PERMANENTLY'", body)  # a library row puts the usual label back

    def test_ux5_the_button_is_permanent_unless_the_server_says_nothing_is_deleted(self):
        """2026-12-17-ux-5: the confirm button said "Remove from library" for every watch-folder book,
        even when confirming deleted its converted copy for good."""
        start = web.SCRIPT.index("function abOpenDeleteModal")
        body = web.SCRIPT[start:web.SCRIPT.index("function abModalCancel", start)]
        self.assertNotIn("ingest ? 'Remove from library'", body)
        self.assertIn("confirmBtn.textContent = 'DELETE PERMANENTLY';", body)
        soften = body.index("result.deletes_files === false")
        self.assertLess(soften, body.index("'Remove from library'"))
        self.assertLess(body.index("confirmBtn.textContent = 'DELETE PERMANENTLY';"), soften)
        confirm = web.SCRIPT[web.SCRIPT.index("function abModalConfirm"):]
        confirm = confirm[:confirm.index("const sendDelete")]
        self.assertIn("btn.dataset.deletes === '0'", confirm)

    def test_ingest_success_toast(self):
        start = web.SCRIPT.index("function abModalConfirm")
        body = web.SCRIPT[start:web.SCRIPT.index("window.addEventListener('keydown'", start)]
        self.assertIn("confirm: true", body)
        self.assertIn("Removed from Audiobind.", body)
        self.assertIn("The torrent is still seeding in qBittorrent.", body)


if __name__ == "__main__":
    unittest.main()

"""Search filtering and column sorting - the rules the page mirrors in JS."""

import pathlib
import re
import tempfile
import unittest
from unittest import mock

from audiobind import web

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.control import CONTROL
from audiobind.state import State, UnitState

try:
    from pageassets import inline_assets
except ImportError:
    from tests.pageassets import inline_assets


def unit(**kw):
    kw.setdefault("path", "Author/Book")
    kw.setdefault("status", "ready")
    return UnitState(**kw)


class TestSearchFilter(unittest.TestCase):
    def test_empty_query_matches_everything(self):
        self.assertTrue(web.search_matches(unit(title="Anything"), ""))
        self.assertTrue(web.search_matches(unit(title="Anything"), "   "))

    def test_matches_title_case_insensitively(self):
        u = unit(title="The Burning Room")
        self.assertTrue(web.search_matches(u, "burning"))
        self.assertTrue(web.search_matches(u, "BURNING"))
        self.assertFalse(web.search_matches(u, "freezing"))

    def test_matches_author(self):
        u = unit(title="The Burning Room", author="Michael Connelly")
        self.assertTrue(web.search_matches(u, "connelly"))

    def test_matches_path(self):
        u = unit(path="Lee Child/61 Hours", title="")
        self.assertTrue(web.search_matches(u, "61 hours"))
        self.assertTrue(web.search_matches(u, "lee"))

    def test_all_terms_must_match_and_order_does_not_matter(self):
        u = unit(title="The Burning Room", author="Michael Connelly")
        self.assertTrue(web.search_matches(u, "connelly burning"))
        self.assertTrue(web.search_matches(u, "burning connelly"))
        self.assertFalse(web.search_matches(u, "connelly dragons"))

    def test_partial_words_match(self):
        self.assertTrue(web.search_matches(unit(title="Persepolis Rising"), "sepol"))

    def test_missing_fields_do_not_explode(self):
        self.assertFalse(web.search_matches(UnitState(path="", status="ready"), "x"))


class TestSortComparator(unittest.TestCase):
    def test_title_sorts_case_insensitively_on_title_then_path(self):
        self.assertEqual(web.sort_value(unit(title="Zebra"), "title"), "zebra")
        self.assertEqual(web.sort_value(unit(path="A/b", title=""), "title"), "a/b")

    def test_tier_ranks_best_match_first(self):
        tiers = ["NONE", "HIGH", "LOW", "MEDIUM"]
        ranked = sorted(tiers, key=lambda t: web.tier_rank(t))
        self.assertEqual(ranked, ["HIGH", "MEDIUM", "LOW", "NONE"])

    def test_unknown_tier_sorts_last(self):
        self.assertGreater(web.tier_rank("WHAT"), web.tier_rank("NONE"))
        self.assertGreater(web.tier_rank(""), web.tier_rank("NONE"))

    def test_status_rank_follows_the_chip_order(self):
        self.assertLess(web.status_rank("converted"), web.status_rank("failed"))
        self.assertGreater(web.status_rank("nonsense"), web.status_rank("interrupted"))

    def test_runtime_and_scan_sort_numerically(self):
        self.assertEqual(web.sort_value(unit(hours=12.5), "runtime"), 12.5)
        self.assertEqual(web.sort_value(unit(updated_at=99.0), "scan"), 99.0)
        self.assertEqual(web.sort_value(unit(), "runtime"), 0.0)

    def test_sort_units_ascending_and_descending(self):
        units = [unit(path="a", title="B", hours=3), unit(path="b", title="A", hours=9)]
        self.assertEqual([u.title for u in web.sort_units(units, "title", "asc")], ["A", "B"])
        self.assertEqual([u.title for u in web.sort_units(units, "title", "desc")], ["B", "A"])
        self.assertEqual([u.hours for u in web.sort_units(units, "runtime", "desc")], [9, 3])

    def test_ties_break_on_title_ascending(self):
        units = [
            unit(path="c", title="Mango", hours=5),
            unit(path="a", title="Apple", hours=5),
            unit(path="b", title="Zuch", hours=5),
        ]
        ordered = web.sort_units(units, "runtime", "desc")
        self.assertEqual([u.title for u in ordered], ["Apple", "Mango", "Zuch"])

    def test_unknown_column_falls_back_to_last_scan(self):
        units = [unit(path="a", updated_at=1), unit(path="b", updated_at=2)]
        ordered = web.sort_units(units, "nonsense", "desc")
        self.assertEqual([u.path for u in ordered], ["b", "a"])


class TestRenderedSearchAndSort(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.state.save(
            UnitState(
                path="Connelly/Burning Room",
                status="ready",
                title="The Burning Room",
                author="Michael Connelly",
                confidence="HIGH",
                hours=12.0,
            )
        )
        self.state.save(
            UnitState(
                path="Child/61 Hours",
                status="review",
                title="61 Hours",
                author="Lee Child",
                confidence="LOW",
                hours=14.0,
            )
        )

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_search_box_and_sortable_headers_are_rendered(self):
        page = render_with_details(self.state)
        self.assertIn('id="ab-search"', page)
        self.assertIn('class="ab-search"', page)
        for column in web.SORT_COLUMNS:
            self.assertIn(f'data-column="{column}"', page)

    def test_rows_carry_search_and_sort_data(self):
        page = render_with_details(self.state, "all")
        self.assertIn("Michael Connelly", page)  # in the data-search haystack
        self.assertIn('data-sort-runtime="12.0"', page)
        self.assertIn('data-sort-tier="0"', page)  # HIGH

    def test_widen_only_scoped_searches(self):
        for scope in (dict(status="ready"), dict(source="library"), dict(series="A & B")):
            page = web.render(self.state, query="Lost & Found", **scope)
            self.assertIn('Search all books for “Lost &amp; Found”', page)
            self.assertIn('id="ab-widen"', page)
        for status in ("", "all"):
            page = web.render(self.state, status=status, query="absent")
            self.assertNotIn('id="ab-widen"', page)
            self.assertIn("no books match this filter", page)

    def test_server_side_query_narrows_the_table(self):
        page = render_with_details(self.state, "", "connelly")
        self.assertIn("The Burning Room", page)
        self.assertNotIn("61 Hours</td>", page)

    def test_stored_sort_preference_is_restored(self):
        self.state.set_meta("sort_column", "title")
        self.state.set_meta("sort_dir", "asc")
        self.assertEqual(web.read_sort(self.state), ("title", "asc"))
        page = render_with_details(self.state, "all")
        self.assertLess(page.index("61 Hours"), page.index("The Burning Room"))
        self.assertIn('"AB_SORT_COLUMN": "title"', page)

    def test_bad_stored_sort_falls_back(self):
        self.state.set_meta("sort_column", "evil")
        self.state.set_meta("sort_dir", "sideways")
        self.assertEqual(web.read_sort(self.state), ("scan", "desc"))

    def test_quotes_in_titles_do_not_break_attributes(self):
        self.state.save(UnitState(path='Odd/Book "Quoted"', status="ready", title='A "Quoted" Title'))
        page = render_with_details(self.state, "all")
        self.assertNotIn('data-search="A "Quoted"', page)
        self.assertIn("&quot;Quoted&quot;", page)

    def test_fixed_column_widths_are_declared(self):
        page = render_with_details(self.state)
        self.assertIn("<colgroup>", page)
        self.assertIn('class="ab-tbl"', page)

    def test_book_cell_has_max_width_and_actcol_is_fixed(self):
        page = render_with_details(self.state)
        self.assertIn("td.ab-bookcell{display:flex;flex-direction:column;gap:1px;min-width:0;max-width:min(720px,100%)}", web.STYLES)
        # Book: no width, takes the rest; Status (LIBRARY-REDESIGN) follows it
        self.assertIn('<col class="ab-cw-50px"><col><col class="ab-col-status ab-cw-120px">'
                      '<col class="ab-col-why', page)
        self.assertIn('<col class="ab-col-tier ab-cw-150px">', page)
        self.assertIn("text-overflow:ellipsis", web.STYLES)

    def test_the_table_layout_is_fixed_so_columns_never_grow(self):
        """Auto table layout let long titles push columns past any max-width."""
        page = inline_assets(render_with_details(self.state))
        self.assertIn("table-layout:fixed", page)
        self.assertIn("white-space:nowrap", web.STYLES.split(".ab-bookcell .ab-btitle{")[1][:200])
        self.assertNotIn("max-width:38%", web.STYLES)

    def test_the_sticky_header_spans_every_column(self):
        """A .ab-bookcell th once got display:flex from the cell rule and broke the bar."""
        page = inline_assets(render_with_details(self.state))
        self.assertNotIn('<th class="ab-sort ab-bookcell"', page)
        self.assertIn("td.ab-bookcell{", page)
        self.assertNotIn("\n.ab-bookcell{", page)

    def test_rail_glyphs_are_real_html_entities(self):
        page = render_with_details(self.state)
        self.assertNotIn("&flag;", page)
        self.assertNotIn("&boxur;", page)

    # LIBRARY-REDESIGN: the container paths are configuration - gone from the Library page's rail, still
    # on the Settings page's
    def test_the_rail_footer_labels_its_paths(self):
        page = web.render_settings(self.state)
        self.assertIn("<b>library</b>", page)
        self.assertIn("<b>output</b>", page)
        library_rail = render_with_details(self.state).split('<aside class="ab-rail">')[1].split("</aside>")[0]
        self.assertNotIn("<b>library</b>", library_rail)
        self.assertNotIn("<b>output</b>", library_rail)

    def test_the_rail_footer_prefers_the_host_paths(self):
        saved = (web.CONFIG.host_library, web.CONFIG.host_output)
        web.CONFIG.host_library = "/mnt/user/data/media/audiobooks"
        web.CONFIG.host_output = "/mnt/user/data/media/audiobooks-fixed"
        try:
            page = web.render_settings(self.state)
        finally:
            web.CONFIG.host_library, web.CONFIG.host_output = saved
        self.assertIn("/mnt/user/data/media/audiobooks", page)
        self.assertIn("/mnt/user/data/media/audiobooks-fixed", page)
        self.assertNotIn(">&nbsp;/library<", page)

    def test_rail_footer_paths_wrap_and_carry_title_attributes(self):
        saved = (web.CONFIG.host_library, web.CONFIG.host_output)
        web.CONFIG.host_library = "/mnt/user/data/media/audiobooks-extra-long-path"
        web.CONFIG.host_output = "/mnt/user/data/media/audiobooks-fixed-long-path"
        try:
            page = web.render_settings(self.state)
        finally:
            web.CONFIG.host_library, web.CONFIG.host_output = saved
        self.assertIn("overflow-wrap:anywhere", web.STYLES)
        self.assertIn('title="/mnt/user/data/media/audiobooks-extra-long-path"', page)
        self.assertIn('title="/mnt/user/data/media/audiobooks-fixed-long-path"', page)

    def test_the_action_toast_exists(self):
        page = inline_assets(render_with_details(self.state))
        self.assertIn('id="ab-toast"', page)
        self.assertIn("function abToast(", page)

    def test_control_buttons_carry_hover_tooltips(self):
        page = render_with_details(self.state)
        self.assertIn('title="Re-read the folders now and check the books that have no decision yet', page)
        self.assertIn('title="Re-check every book against Audible', page)  # Re-match all
        # Pause after this book / Stop now exist only while a book is encoding
        self.assertNotIn('title="Finish the book that is encoding', page)
        self.assertNotIn('title="Abort the current conversion immediately', page)
        with mock.patch.object(CONTROL, "current_unit", "Some/Book"):
            running = render_with_details(self.state)
        self.assertIn('title="Finish the book that is encoding', running)
        self.assertIn('title="Abort the current conversion immediately', running)
        self.assertIn('title="Preview mode: reports what it would do', page)
        self.assertIn('title="Ask Audible about this book again and convert it if it passes your rules.',
                      page)
        self.assertIn('title="Convert this book even though', page)
        self.assertIn('title="Choose the exact Audible edition and check this book against it.', page)
        self.assertIn('title="Review what this delete will remove"', page)

    def test_dry_run_sits_with_the_other_controls(self):
        page = render_with_details(self.state)
        controls = page.split('aria-label="Controls"')[1].split("</section>")[0]
        dry_at = controls.find(">Preview library conversions")
        spacer_at = controls.find("ab-spacer")
        self.assertGreater(dry_at, 0)
        self.assertGreater(spacer_at, dry_at)

    def test_new_classes_do_not_collide_with_existing_ones(self):
        """Every class added in 0.10.0 is ab- prefixed (the .bar collision bug)."""
        existing = {
            "sub",
            "toolbar",
            "working",
            "wline",
            "pct",
            "ptrack",
            "wmeta",
            "pill",
            "grid",
            "card",
            "ok",
            "warn",
            "err",
            "dim",
            "urow",
            "drow",
            "dd",
            "explain",
            "todo",
            "acts",
            "chips",
            "chip",
            "primary",
            "armed",
            "danger",
            "run",
            "paused",
            "on",
            "held",
            "active",
            "encoding",
            "interrupted",
            "converted",
            "ready",
            "review",
            "failed",
            "dry",
            "btn",
            "n",
            "pdot",
        }
        declared = set(re.findall(r"\.([a-zA-Z][\w-]*)\s*\{", web.STYLES))
        for name in declared - existing:
            self.assertTrue(name.startswith("ab-"), f"{name} is neither pre-existing nor ab-")


if __name__ == "__main__":
    unittest.main()


class TestSortAttributes(unittest.TestCase):
    """A shadowed variable once rendered rows with a literal {} instead of the
    data-sort-* attributes - clicking any column header then sorted nothing."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.state.save(UnitState(path="A/One", status="converted", confidence="HIGH", hours=6, files=1))
        self.state.save(
            UnitState(
                path="A/Two",
                status="review",
                confidence="LOW",
                hours=1,
                files=1,
                note="runtime 1.0h vs catalog 9.0h",
            )
        )

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_every_row_carries_its_sort_attributes(self):
        page = render_with_details(self.state)
        for column in ("title", "why", "tier", "runtime", "scan"):
            self.assertIn("data-sort-%s=" % column, page)
        self.assertNotIn("{}=", page)

    def test_sort_attributes_survive_the_reason_line(self):
        """The reason block used to shadow the sort-attribute string."""
        page = render_with_details(self.state)
        row = [
            seg
            for seg in page.split('<tr class="urow"')
            if 'data-path="A/Two"' in seg.split(">")[0] or 'data-path="A/Two"' in seg[:120]
        ]
        self.assertTrue(row, "review row not found")
        review_row = row[-1].split("</tr>")[0]
        self.assertIn("data-sort-why=", review_row)
        self.assertIn("data-sort-tier=", review_row)
        self.assertNotIn("{}=", review_row)


if __name__ == "__main__":
    unittest.main()


class Dev4LayoutTests(unittest.TestCase):
    def test_book_column_flexes_and_widths_fit_1280(self):
        # 0.21.0-dev4: Book is the column without a width (it absorbs the room); Match is a
        # fixed 150 px. This used to pin the reverse (Match flexed, Book was 30vw).
        widths = {k: w for k, _l, w, _c in web.COLUMNS}
        self.assertEqual(widths["title"], "")
        self.assertEqual(widths["tier"], "150px")
        why_1280 = min(300, 1280 * 20 / 100)  # the narrow-screen Why rule below 1360 px
        fixed = sum(int(w[:-2]) for k, w in widths.items() if w.endswith("px"))
        # 1280px window - 212px rail - 48px padding = 1020px; Book keeps >= 300px after the rest
        self.assertLessEqual(50 + fixed + why_1280 + 48, 1020 - 300)
        self.assertIn("width:48px", web.STYLES)
        self.assertIn("overflow:visible!important", web.STYLES)

    def test_series_name_links_to_missing_panel(self):
        view = {"slug": "jr", "name": "Jack Reacher", "author": "", "known": True, "unnumbered": 0,
                "between": [], "other": [], "missing": [{"n": 2}], "have": 1, "total": 3,
                "tiles": [], "next_gap": {"n": 2, "title": "x"}}
        html = web._series_card(view)
        self.assertIn('<a class="ab-series-name" href="#ab-series-missing-jr"', html)
        self.assertIn('href="#ab-series-missing-jr">Show the 1 missing', html)
        view.update(missing=[], known=True)
        self.assertIn('<div class="ab-series-name">', web._series_card(view))


class RowCapSearchTests(unittest.TestCase):
    """UXUI-01: the filter box reaches past the 400-row cap by submitting ``?q=``.

    Real rows are used (MAX_ROWS + 1 of them), not a patched cap."""

    UNIQUE = "Zzyzx Unique Title"

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.state = State(pathlib.Path(cls.dir.name))
        for i in range(web.MAX_ROWS):
            cls.state.save(UnitState(path=f"Shelf/Book {i:04d}", status="converted", title=f"Book {i:04d}"))
        cls.state.save(UnitState(path="Shelf/Zzyzx", status="converted", title=cls.UNIQUE))
        cls.state.connection.execute("UPDATE units SET updated_at = 0 WHERE path = 'Shelf/Zzyzx'")
        cls.state.connection.commit()

    @classmethod
    def tearDownClass(cls):
        cls.state.close()
        cls.dir.cleanup()

    def render(self, *args):
        with mock.patch.object(web, "read_sort", return_value=("scan", "desc")), \
                mock.patch.object(web, "in_flight_units", return_value=set()):
            return render_with_details(self.state, *args)

    def test_a_book_past_the_cap_is_hidden_from_the_capped_page(self):
        page = self.render("all")
        self.assertNotIn(self.UNIQUE, page)
        self.assertIn(f"Showing 1&ndash;{web.MAX_ROWS} of {web.MAX_ROWS + 1}", page)

    def test_the_pager_offers_the_next_page_not_an_api_url(self):
        page = self.render("all")
        pager = re.search(r'<nav class="ab-pager".*?</nav>', page, re.S).group(0)
        self.assertNotIn("/api/", pager)
        self.assertNotIn("<code>", pager)
        self.assertIn('rel="next" href="/?status=all&amp;page=2"', pager)

    def test_the_filter_box_submits_q(self):
        page = self.render("all")
        form = re.search(r'<form[^>]*class="ab-filterbar"[^>]*>', page).group(0)
        self.assertIn('method="get"', form)
        box = re.search(r'<input id="ab-search"[^>]*>', page).group(0)
        self.assertIn('name="q"', box)

    def test_a_status_view_keeps_its_status_when_searching(self):
        # LIBRARY-REDESIGN: the status filter is a field of the same form, so Enter keeps the view
        page = self.render("converted")
        self.assertRegex(page, r'<select id="ab-f-status" class="ab-fsel" name="status"')
        self.assertRegex(page, r'<option value="converted" selected>Converted \(\d+\)</option>')
        self.assertEqual(page.count('name="status"'), 1)

    def test_the_q_path_reaches_it(self):
        """Confirmation, not a regression: the server-side filter already ran before the cap."""
        page = self.render("all", "zzyzx")
        self.assertIn(self.UNIQUE, page)
        self.assertNotIn('<nav class="ab-pager"', page)

    def test_a_search_that_still_overflows_pages_and_keeps_its_words(self):
        with mock.patch.object(web, "MAX_ROWS", 100):  # "book" matches only 400 rows: cap below that
            page = self.render("all", "book")
        self.assertIn("Showing 1&ndash;100 of 400", page)
        self.assertIn('rel="next" href="/?status=all&amp;q=book&amp;page=2"', page)
        self.assertIn('"AB_QUERY": "book"', page)

    def test_the_empty_row_offers_a_whole_library_search_when_capped(self):
        row = re.search(r'<tr id="ab-empty".*?</tr>', self.render("all"), re.S).group(0)
        self.assertIn("press Enter to search all", row)

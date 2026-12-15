"""LIBRARY-REDESIGN: the library page rebuilt around the question being asked.

One filter bar, three views of one book list (grid / list / table), the book's detail in a
dialog instead of an expanding row, covers with an initials fallback, row actions behind one
kebab, and configuration (the feed card, the container paths) moved off the page.
"""

import json
import pathlib
import re
import tempfile
import unittest
from dataclasses import replace
from unittest import mock

from audiobind import catalog, web

try:
    from detailpage import render_with_details
except ImportError:
    from tests.detailpage import render_with_details
from audiobind.state import State, UnitState

try:
    from pageassets import inline_assets
except ImportError:
    from tests.pageassets import inline_assets

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase


def review_unit():
    """One book in review, with a match, for the window's own tests."""
    match = {"asin": "B00LOWLOW1", "title": "Echo Burning", "authors": ["Lee Child"],
             "narrators": ["Dick Hill"], "score": 0.42, "title_sim": 0.5, "author_sim": 1.0,
             "confidence": "LOW", "series": "Jack Reacher", "sequence": "5"}
    return UnitState(
        path="Child/Echo Burning", status="review", title="Echo Burning", author="Lee Child",
        confidence="LOW", asin="B00LOWLOW1", hours=14.5, files=12, src_mb=420.0,
        detail=json.dumps({"match": match, "source": {"files": 12, "parts": 12, "mb": 420.0,
                                                      "hours": 14.5, "codecs": ["mp3"]}}),
    )

COLOUR = re.compile(
    r"#[0-9a-fA-F]{3,8}\b|\brgba?\([^)]*\)|\bhsla?\([^)]*\)"
    r"|(?<![\w-])(?:white|black|red|green|blue|gray|grey|orange|yellow|purple|pink|silver|navy)(?![\w-])"
)


def _main(page: str) -> str:
    return page.split('<main class="ab-main">')[1].split("</main>")[0]


def _rail(page: str) -> str:
    return page.split('<aside class="ab-rail">')[1].split("</aside>")[0]


class LibraryRedesignBase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        match = {"asin": "B00LOWLOW1", "title": "Echo Burning", "authors": ["Lee Child"],
                 "narrators": ["Dick Hill"], "score": 0.42, "title_sim": 0.5, "author_sim": 1.0,
                 "confidence": "LOW", "series": "Jack Reacher", "sequence": "5"}
        self.state.save(UnitState(
            path="Child/Echo Burning", status="review", title="Echo Burning", author="Lee Child",
            confidence="LOW", asin="B00LOWLOW1", hours=14.5, files=12, src_mb=420.0,
            detail=json.dumps({"match": match, "source": {"files": 12, "parts": 12, "mb": 420.0,
                                                          "hours": 14.5, "codecs": ["mp3"]}}),
        ))
        self.state.save(UnitState(
            path="Connelly/Burning Room", status="converted", title="The Burning Room",
            author="Michael Connelly", confidence="HIGH", asin="B00HIGHHI1", hours=10.0,
            output="/output/Connelly/The Burning Room/The Burning Room.m4b",
        ))
        # nothing to show: no ASIN, no output - the initials tile, never a broken image
        self.state.save(UnitState(path="Unknown/Quiet Hours", status="review", title="Quiet Hours",
                                  author="Ann Nobody", confidence="NONE"))
        self.patches = [mock.patch.object(web, "in_flight_units", return_value=set())]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.state.close()
        self.dir.cleanup()

    @staticmethod
    def section(page: str, path: str) -> str:
        """The book window section for one book."""
        found = re.search(rf'<section class="dd" data-path="{re.escape(path)}".*?</section>', page, re.S)
        return found.group(0)

    @staticmethod
    def window(page: str, path: str) -> str:
        """The whole book window: a section that nests others, so slice to the next window
        rather than to the first closing tag (``section`` stops short of the tab panels)."""
        start = page.index(f'<section class="dd" data-path="{path}"')
        rest = page[start:]
        nxt = rest.find('<section class="dd" data-path=', 1)
        return rest if nxt == -1 else rest[:nxt]

    @staticmethod
    def row(page: str, path: str) -> str:
        return re.search(rf'<tr class="urow"[^>]*data-path="{re.escape(path)}".*?</tr>', page, re.S).group(0)


class OneFilterMechanismTests(LibraryRedesignBase):
    def test_the_page_has_exactly_one_filter_mechanism(self):
        for status in ("", "all", "converted", "attention"):
            main = _main(render_with_details(self.state, status))
            # no count chips anywhere in the page body, and no second filter box
            self.assertNotIn('class="chip', main, status)
            self.assertNotIn("ab-library-chips", main, status)
            self.assertEqual(main.count("<form"), 1, status)
            self.assertEqual(main.count('role="search"'), 1, status)
            self.assertEqual(main.count('type="search"'), 1, status)
            self.assertEqual(main.count('name="q"'), 1, status)
            # one control per dimension: search, status, source, series, sort and one Clear
            self.assertEqual(main.count('name="status"'), 1, status)
            for control in ('id="ab-search"', 'id="ab-f-status"', 'id="ab-f-source"',
                            'id="ab-f-series"', 'id="ab-f-sort"'):
                self.assertEqual(main.count(control), 1, (status, control))
            self.assertEqual(len(re.findall(r">\s*Clear\s*<", main)), 1, status)
            # status links in the page body would be a second status filter
            self.assertNotIn('href="/?status=', main, status)

    def test_the_counts_live_in_the_status_filter(self):
        page = render_with_details(self.state, "all")
        select = re.search(r'<select id="ab-f-status".*?</select>', page, re.S).group(0)
        self.assertIn("Needs your review (2)", select)
        self.assertIn("Converted (1)", select)
        self.assertIn("All (3)", select)
        self.assertRegex(select, r'<option value="all" selected>')
        # the heading names the view and carries no count of its own
        attention = render_with_details(self.state, "attention")
        heading = re.search(r"<h1>.*?</h1>", attention, re.S).group(0)
        self.assertIn("Needs your review", heading)
        self.assertNotIn("&middot;", heading)


class ViewModeTests(LibraryRedesignBase):
    def _mode(self, page: str) -> str:
        return re.search(r'<div class="ab-tablewrap ab-books" id="ab-books" data-view="(\w+)"',
                         page).group(1)

    @staticmethod
    def _body(page: str) -> str:
        return page.split('<tbody id="ab-body">')[1].split("</tbody>")[0]

    def test_each_view_parameter_renders_its_mode_and_grid_is_the_default(self):
        self.assertEqual(self._mode(render_with_details(self.state, "all")), "grid")
        self.assertEqual(self._mode(render_with_details(self.state, "all", "", "")), "grid")
        self.assertEqual(self._mode(render_with_details(self.state, "all", "", "nonsense")), "grid")
        for mode in ("grid", "list", "table"):
            page = render_with_details(self.state, "all", "", mode)
            self.assertEqual(self._mode(page), mode)
            switch = re.search(r'<div class="ab-viewswitch".*?</div>', page, re.S).group(0)
            self.assertEqual(switch.count('role="radio"'), 3)
            self.assertIn(f'data-view="{mode}" aria-checked="true"', switch)
            self.assertEqual(switch.count('aria-checked="true"'), 1)

    def test_the_three_modes_read_the_same_rows(self):
        rows = {}
        for mode in ("grid", "list", "table"):
            body = self._body(render_with_details(self.state, "all", "", mode))
            rows[mode] = re.findall(r'<tr class="urow"[^>]*data-path="([^"]+)"', body)
        self.assertEqual(rows["grid"], rows["list"])
        self.assertEqual(rows["grid"], rows["table"])
        self.assertEqual(len(rows["grid"]), 3)

    def test_the_chosen_mode_is_remembered_in_local_storage(self):
        page = inline_assets(render_with_details(self.state, "all"))
        self.assertIn("localStorage.setItem(AB_VIEW_KEY", page)
        self.assertIn("localStorage.getItem(AB_VIEW_KEY", page)

    def test_the_table_mode_has_a_34px_thumbnail_and_a_status_column(self):
        self.assertIn('data-column="status"', render_with_details(self.state, "all", "", "table"))
        self.assertRegex(web.STYLES,
                         r"\.ab-books\[data-view=\"table\"\] \.ab-covcell \.ab-cov\{[^}]*width:34px")


class DetailDialogTests(LibraryRedesignBase):
    def test_the_detail_is_a_dialog_not_an_inline_expansion(self):
        page = render_with_details(self.state, "all")
        body = page.split('<tbody id="ab-body">')[1].split("</tbody>")[0]
        # every <tr> in the list is a book row (or the hidden empty-search row): opening a book
        # adds none, because the detail is not a row
        self.assertNotIn("drow", page)
        self.assertNotIn('class="dd"', body)
        self.assertEqual(body.count("<tr"), 3 + 1)
        win = re.search(r'<div id="ab-bookwin".*?<div id="ab-bookwin-body"></div>', page, re.S).group(0)
        self.assertIn('role="dialog"', win)
        self.assertIn('aria-modal="true"', win)
        self.assertIn('aria-labelledby="ab-book-title"', win)
        self.assertIn('class="ab-bookwin-scrim" data-on-click="abCloseBook()"', win)
        # the details wait outside the list and are moved into the dialog when opened
        store = page.split('<div id="ab-bookstore" hidden>')[1]
        self.assertEqual(store.count('<section class="dd"'), 3)
        self.assertIn("function abOpenBook(", inline_assets(page))
        self.assertNotIn("toggleRow", page)

    def test_rows_are_focusable_and_open_the_window(self):
        page = render_with_details(self.state, "all")
        for row in re.findall(r'<tr class="urow"[^>]*>', page):
            self.assertIn('tabindex="0"', row)
            self.assertIn('data-on-click="abOpenBook(this, event)"', row)
            self.assertIn('data-on-keydown="abRowKey(event,this)"', row)
            self.assertNotIn("aria-expanded", row)

    def test_the_book_window_exposes_tabs_close_and_the_match_reason(self):
        page = render_with_details(self.state, "all")
        self.assertRegex(page, r'<button type="button" class="ab-bookwin-close" aria-label="Close[^"]*"')
        section = self.window(page, "Child/Echo Burning")
        tablist = re.search(r'<div class="ab-bw-tabs" role="tablist"[^>]*>(.*?)</div>',
                            section, re.S).group(1)
        tabs = re.findall(r'<button type="button" role="tab"[^>]*>([^<]+)</button>', tablist)
        # LIBRARY-REDESIGN: Match is its own tab; Overview answers "what is this book?"
        self.assertEqual(tabs, ["Overview", "Match", "Files", "History"])
        self.assertEqual(section.count('role="tabpanel"'), 4)
        for tab_id in re.findall(r'role="tab" id="([^"]+)"', tablist):
            self.assertIn(f'aria-labelledby="{tab_id}"', section)
        self.assertIn('aria-selected="true"', tablist)
        self.assertEqual(tablist.count('aria-selected="true"'), 1)
        self.assertIn('<h2 class="ab-bw-title">Echo Burning</h2>', section)
        # the match evidence sits on the Match tab, never in the Overview the window opens on
        n = re.search(r'id="ab-bwt-(\d+)-overview"', section).group(1)
        overview = section.split(f'role="tabpanel" id="ab-bwp-{n}-overview"', 1)[1].split(
            f'role="tabpanel" id="ab-bwp-{n}-match"', 1)[0]
        match = section.split(f'role="tabpanel" id="ab-bwp-{n}-match"', 1)[1].split('role="tabpanel"', 1)[0]
        self.assertIn('class="ab-bw-syn"', overview)
        self.assertIn('<h4 class="ab-bw-syn-head">About this book</h4>', overview)
        self.assertIn('ab-bw-syn-body ab-clamped', overview)
        self.assertIn('class="ab-syn-more"', overview)
        self.assertNotIn('class="ab-detail-match"', overview)
        self.assertIn('class="ab-detail-match"', match)
        rail = re.search(r'<aside class="ab-bw-rail".*?</aside>', section, re.S).group(0)
        # the rail is DETAILS: the match verdict is not here, it is on the Match tab
        for label in ("ASIN", "Duration", "Narrator", "Series", "Bitrate", "Added", "Source"):
            self.assertIn(f"<dt>{label}</dt>", rail)
        self.assertNotIn("<dt>Match</dt>", rail)
        # the plain-language reason lives with the evidence now
        self.assertIn("Low confidence", match)
        self.assertIn("Why it&#x27;s waiting for you", match.replace("'", "&#x27;"))
        # the rail carries identifiers and numbers; our confidence and its plain-language
        # reason are on the Match tab, never a star rating
        self.assertIn("B00LOWLOW1", rail)
        self.assertIn("Dick Hill", rail)
        self.assertIn("Jack Reacher #5", rail)

    def test_the_window_has_the_existing_actions(self):
        page = render_with_details(self.state, "all")
        section = self.section(page, "Child/Echo Burning")
        actions = re.search(r'<div class="ab-bw-actions">.*?</div>', section, re.S).group(0)
        for needle in ("abUnitAction(this,'recheck')", "abUnitAction(this,'force')", "abUseAsin(this)",
                       "unitDelete(this)"):
            self.assertIn(needle, actions)

    def test_escape_focus_trap_and_focus_return_are_wired(self):
        page = inline_assets(render_with_details(self.state, "all"))
        script = page.split("<script>")[1]
        self.assertIn("abBookTrap", script)
        self.assertIn("abBookReturn", script)
        self.assertRegex(script, r"key === 'Escape'[^\n]*abCloseBook")


class RowActionTests(LibraryRedesignBase):
    def test_one_kebab_per_row_with_the_four_actions_and_no_reading_path_buttons(self):
        page = render_with_details(self.state, "attention")
        self.assertNotIn("Check Audible match", page)
        self.assertNotIn("ab-row-detail", page)
        body = page.split('<tbody id="ab-body">')[1].split("</tbody>")[0]
        for row in re.findall(r'<tr class="urow".*?</tr>', body, re.S):
            self.assertEqual(row.count('class="ab-kebab"'), 1)
            self.assertEqual(row.count("<button"), 1 + 4)
            labels = re.findall(r'role="menuitem"[^>]*>([^<]+)<', row)
            self.assertEqual(labels, ["Check match", "Convert", "Use this ASIN", "Delete&hellip;"])

    def test_row_actions_are_hidden_until_hover_or_focus(self):
        self.assertIn(".ab-books .urow .ab-kebabwrap{opacity:0", web.STYLES)
        self.assertIn(".ab-books .urow:hover .ab-kebabwrap,.ab-books .urow:focus-within .ab-kebabwrap",
                      web.STYLES)

    def test_control_row_tops_align_when_the_preview_note_wraps(self):
        """The Preview switch shares its flex box with a two-line note; with the row centred that box
        lifted the button ~11 px above Scan and Re-match. The row aligns to the top instead."""
        self.assertIn(".ab-controls{flex:none;display:flex;align-items:flex-start;", web.STYLES)

    def test_status_and_match_are_one_pill_each(self):
        body = render_with_details(self.state, "all").split('<tbody id="ab-body">')[1].split("</tbody>")[0]
        for row in re.findall(r'<tr class="urow".*?</tr>', body, re.S):
            self.assertEqual(row.count('class="ab-statuscell"'), 1)
            self.assertEqual(row.count('class="pill '), 1)
            self.assertEqual(row.count('class="ab-match"'), 1)


class ColourTokenTests(LibraryRedesignBase):
    def test_every_colour_literal_in_the_served_page_lives_in_root(self):
        page = inline_assets(render_with_details(self.state, "all"))
        styles = "".join(re.findall(r"<style>(.*?)</style>", page, re.S))
        root = re.search(r":root\s*\{[^}]*\}", styles).group(0)
        outside = styles.replace(root, "")
        inline = " ".join(re.findall(r'style="([^"]*)"', page))
        found = sorted(set(m.group(0) for m in COLOUR.finditer(outside + " " + inline)))
        self.assertEqual(found, [], "colour literals outside :root")
        # and every token a rule reads is one :root defines
        defined = set(re.findall(r"(--ab-[\w-]+)\s*:", root))
        used = set(re.findall(r"var\((--ab-[\w-]+)", styles))
        self.assertEqual(sorted(used - defined), [])


class CoverTests(LibraryRedesignBase):
    def test_a_book_with_no_cover_renders_the_initials_tile(self):
        page = render_with_details(self.state, "all")
        row = self.row(page, "Unknown/Quiet Hours")
        self.assertNotIn("<img", row)
        self.assertRegex(row, r'<div class="ab-cov ab-tile-\d">'
                              r'<span class="ab-cov-ini" aria-hidden="true">QH</span></div>')

    def test_the_tile_is_deterministic(self):
        a = web.cover_tile(UnitState(path="x", status="ready", title="Quiet Hours"))
        b = web.cover_tile(UnitState(path="y", status="review", title="Quiet Hours"))
        self.assertEqual(a, b)
        self.assertEqual(web.cover_initials("The Burning Room"), "BR")
        self.assertEqual(web.cover_initials("61 Hours"), "6H")
        self.assertEqual(web.cover_initials(""), "?")

    def test_a_fetched_cover_sits_on_the_tile_lazily_with_a_fixed_ratio(self):
        page = render_with_details(self.state, "all")
        row = self.row(page, "Connelly/Burning Room")
        img = re.search(r"<img [^>]*>", row).group(0)
        self.assertIn('loading="lazy"', img)
        self.assertIn('width="300" height="300"', img)
        self.assertIn('data-on-error="abCoverFail(this)"', img)
        self.assertIn('<span class="ab-cov-ini" aria-hidden="true">BR</span>', row)
        self.assertIn("aspect-ratio:1/1", web.STYLES)


class ConfigurationMovedTests(LibraryRedesignBase):
    def test_the_container_paths_are_gone_from_the_rail(self):
        page = render_with_details(self.state, "all")
        rail = _rail(page)
        for word in ("<b>library</b>", "<b>output</b>", "<b>ingest</b>", "Files dropped in the ingest"):
            self.assertNotIn(word, rail)
        self.assertIn("Version v", rail)
        # the paths are still on the settings page
        self.assertIn("<b>library</b>", web.render_settings(self.state))

    def test_the_feed_card_left_the_library_page_for_the_watcher_tab(self):
        page = render_with_details(self.state)
        self.assertNotIn("Fetch books too?", page)
        self.assertNotIn('id="ab-wizcard"', page)
        line = re.findall(r'<p class="ab-feedline">.*?</p>', page, re.S)
        self.assertEqual(len(line), 1)
        self.assertIn('href="/settings?tab=watcher"', line[0])
        watcher = inline_assets(web.render_settings(self.state, "watcher"))
        panel = watcher.split('id="ab-tab-watcher"')[1]
        self.assertIn('id="ab-wizcard"', panel)
        self.assertIn("Fetch books too?", panel)
        self.assertIn("function abWizardDismiss(", watcher)


class SynopsisTests(LiveServerCase):
    """The Overview tab's synopsis comes from the catalogue record, and never breaks the window."""

    def setUp(self):
        super().setUp()
        self.state.save(review_unit())

    def describe(self):
        return self.post({"action": "describe", "path": "Child/Echo Burning"})

    def test_the_record_is_handed_over_as_paragraphs(self):
        record = {
            "asin": "B00LOWLOW1",
            "summary": "A short pitch.",
            "description": "<p>First para.</p><p>Second para.</p>",
        }
        with mock.patch.object(catalog, "cached_book", return_value=record):
            status, body = self.describe()
        self.assertEqual(status, 200)
        self.assertEqual(body["summary"], "A short pitch.")
        self.assertEqual(body["paragraphs"], ["First para.", "Second para."])

    def test_a_repeated_paragraph_is_shown_once(self):
        # Audible repeats its promotional opener inside the description itself
        record = {"asin": "B00LOWLOW1", "summary": "",
                  "description": "<p>Same pitch.</p><p>Real text.</p><p>Same pitch.</p>"}
        with mock.patch.object(catalog, "cached_book", return_value=record):
            status, body = self.describe()
        self.assertEqual(status, 200)
        self.assertEqual(body["paragraphs"], ["Same pitch.", "Real text."])

    def test_a_wall_of_text_is_broken_into_paragraphs(self):
        # Audible sends the whole description as one paragraph; one 3,000-character block is unreadable
        wall = " ".join(f"Sentence {i} says something about the book and its people." for i in range(40))
        record = {"asin": "B00LOWLOW1", "summary": "", "description": f"<p>{wall}</p>"}
        with mock.patch.object(catalog, "cached_book", return_value=record):
            status, body = self.describe()
        self.assertEqual(status, 200)
        self.assertGreater(len(body["paragraphs"]), 1)
        self.assertTrue(all(len(p) <= 380 for p in body["paragraphs"]))
        self.assertEqual(" ".join(body["paragraphs"]), wall)

    def test_the_longer_of_the_two_fields_is_the_body(self):
        # Audible sometimes puts the whole blurb in the summary and one line in the description
        blurb = " ".join(f"Detail {i} about the story and its people." for i in range(30))
        record = {"asin": "B00LOWLOW1", "summary": blurb, "description": "<p>One line.</p>"}
        with mock.patch.object(catalog, "cached_book", return_value=record):
            status, body = self.describe()
        self.assertEqual(status, 200)
        self.assertEqual(body["summary"], "One line.")
        self.assertGreater(len(body["paragraphs"]), 1)
        self.assertTrue(body["paragraphs"][0].startswith("Detail 0 about"))

    def test_a_summary_as_long_as_the_description_is_not_a_lede(self):
        # Audible sometimes puts the entire description in the summary: a lede that long is a
        # wall of text above the same story, so the text belongs to the body and gets split
        long_text = " ".join(["A sentence about the book and its people."] * 30)
        record = {"asin": "B00LOWLOW1", "summary": long_text, "description": f"<p>{long_text}</p>"}
        with mock.patch.object(catalog, "cached_book", return_value=record):
            status, body = self.describe()
        self.assertEqual(status, 200)
        self.assertEqual(body["summary"], "")
        self.assertGreater(len(body["paragraphs"]), 1)

    def test_a_short_summary_still_leads(self):
        record = {"asin": "B00LOWLOW1", "summary": "A short pitch.",
                  "description": "<p>Different opening.</p><p>More text.</p>"}
        with mock.patch.object(catalog, "cached_book", return_value=record):
            status, body = self.describe()
        self.assertEqual(body["summary"], "A short pitch.")
        self.assertEqual(body["paragraphs"][0], "Different opening.")

    def test_the_summary_is_not_repeated_as_the_first_paragraph(self):
        record = {"asin": "B00LOWLOW1", "summary": "A short pitch.",
                  "description": "<p>A short pitch.</p><p>The real first paragraph.</p>"}
        with mock.patch.object(catalog, "cached_book", return_value=record):
            status, body = self.describe()
        self.assertEqual(status, 200)
        self.assertEqual(body["summary"], "A short pitch.")
        self.assertEqual(body["paragraphs"], ["The real first paragraph."])

    def test_an_outage_is_unavailable_not_an_empty_synopsis(self):
        # P1-4: the window stays whole and offers Retry; it no longer claims "no description"
        with mock.patch.object(catalog, "cached_book", return_value=None), \
                mock.patch.object(catalog, "book_strict", side_effect=RuntimeError("catalog down")):
            status, body = self.describe()
        self.assertEqual(status, 503)
        self.assertIs(body["unavailable"], True)

    def test_no_asin_means_no_lookup(self):
        self.state.save(replace(review_unit(), asin=""))
        with mock.patch.object(catalog, "cached_book") as cached, \
                mock.patch.object(catalog, "book_strict") as live:
            status, body = self.describe()
        self.assertEqual(status, 200)
        self.assertEqual(body["paragraphs"], [])
        cached.assert_not_called()
        live.assert_not_called()


class RailSpacingTests(unittest.TestCase):
    """A two-line label must grow its pill instead of overflowing it."""

    def test_rail_items_are_min_height_not_fixed_height(self):
        rule = web.STYLES.split(".ab-rail-item{", 1)[1].split("}", 1)[0]
        self.assertIn("min-height:34px", rule)
        # a bare height (not min-height) is what clips a wrapped label
        self.assertIsNone(re.search(r"(?<!min-)height:34px", rule))
        self.assertIn("padding:7px 10px", rule)
        self.assertIn("line-height:1.3", rule)


class GridDensityTests(unittest.TestCase):
    """Five across at a desktop width. The old auto-fill floor of 150 px put eight across at
    1600 px and truncated titles; a wider window must grow the covers, not add a column."""

    def test_five_columns_is_the_desktop_default_and_never_auto_fills(self):
        grid = web.STYLES.split('.ab-books[data-view="grid"] .ab-tbl tbody{', 1)[1].split("}", 1)[0]
        self.assertIn("grid-template-columns:repeat(5,minmax(0,1fr))", grid)
        self.assertNotIn("auto-fill", grid)

    def test_wide_windows_do_not_add_a_sixth_column(self):
        # any rule that widens the desktop grid must not; only the narrow steps down
        styles = web.STYLES
        self.assertNotIn("repeat(6,minmax(0,1fr))", styles)
        self.assertIn("@media(max-width:1279px){.ab-books[data-view=\"grid\"] .ab-tbl tbody{"
                      "grid-template-columns:repeat(4,minmax(0,1fr))}}", styles)
        self.assertIn("@media(max-width:999px){.ab-books[data-view=\"grid\"] .ab-tbl tbody{"
                      "grid-template-columns:repeat(3,minmax(0,1fr))}}", styles)

    def test_review_view_uses_the_same_grid(self):
        # every status view renders the same #ab-books container, so the density is shared
        self.assertNotIn('[data-status="review"] .ab-tbl tbody{grid-template-columns', web.STYLES)
        self.assertNotIn('#ab-books[data-status', web.STYLES)


class NarrowScreenTests(unittest.TestCase):
    def test_400px_rules(self):
        narrow = web.STYLES.split("@media(max-width:480px){")[1]
        self.assertIn(".ab-filterbar{grid-template-columns:1fr 1fr", narrow)
        self.assertIn(".ab-viewswitch .ab-vlab{", narrow)
        self.assertIn(".ab-bookwin-dialog{inset:0;width:100%;height:100%;max-width:none;max-height:none;"
                      "border-radius:0", narrow)


class ConversionErrorNoteTests(unittest.TestCase):
    """A failed conversion says why, in the window, on the tab that opens first.

    The advice used to send people to a "conversion error" view that never existed: the message
    lived in units.note and only appeared inside the Match tab's evidence list.
    """

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def page_for(self, **changes):
        fields = {
            "status": "failed",
            "note": "[Errno 13] Permission denied: '/config/media-output-0c78ad.lock'",
        }
        fields.update(changes)
        unit = replace(review_unit(), **fields)
        self.state.save(unit)
        return render_with_details(self.state)

    def overview(self, page: str) -> str:
        return page.split('role="tabpanel" id="ab-bwp-0-overview"')[1].split('role="tabpanel"')[0]

    def test_a_failed_book_shows_the_recorded_message_on_overview(self):
        page = self.page_for()
        self.assertIn("What Audiobind recorded", page)
        self.assertIn("Permission denied", self.overview(page))

    def test_the_message_is_not_repeated_on_the_other_tabs(self):
        page = self.page_for()
        for tab in ("match", "files", "history"):
            panel = page.split(f'role="tabpanel" id="ab-bwp-0-{tab}"')[1].split('role="tabpanel"')[0]
            self.assertNotIn("What Audiobind recorded", panel)

    def test_a_stopped_conversion_shows_it_too(self):
        page = self.page_for(status="interrupted", note="stopped by operator")
        self.assertIn("What Audiobind recorded", self.overview(page))

    def test_a_converted_book_never_shows_it(self):
        page = self.page_for(status="converted")
        self.assertNotIn("What Audiobind recorded", page)

    def test_the_message_is_escaped(self):
        page = self.page_for(note="<script>alert(1)</script> failed")
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;", page)


if __name__ == "__main__":
    unittest.main()

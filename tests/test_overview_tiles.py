"""The numbered setup tiles (Settings > Library since pass 2): status, subtitles, checks, markup."""

import errno
import os
import pathlib
import re
import tempfile
import unittest
from contextlib import closing
from unittest import mock

from audiobind import ingest, overview, web
from audiobind.config import CONFIG
from audiobind.state import State

try:
    from pageassets import inline_assets
except ImportError:
    from tests.pageassets import inline_assets

try:
    from live import LiveServerCase
    from test_series import book
except ImportError:
    from tests.live import LiveServerCase
    from tests.test_series import book


class FoldersCase(unittest.TestCase):
    """A throwaway library and output folder, and an ingest folder setting the test chooses."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.lib = self.root / "library"
        self.out = self.root / "output"
        self.lib.mkdir()
        self.out.mkdir()
        saved = (CONFIG.library_root, CONFIG.output_root, CONFIG.host_output)
        CONFIG.library_root, CONFIG.output_root, CONFIG.host_output = self.lib, self.out, ""
        self.addCleanup(self._restore, saved)
        self.ingest_dir("")
        patcher = mock.patch.object(ingest, "_DISABLED_AT_START", "")
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def _restore(saved):
        CONFIG.library_root, CONFIG.output_root, CONFIG.host_output = saved

    def ingest_dir(self, value):
        patcher = mock.patch.object(ingest, "configured_dir", return_value=str(value))
        patcher.start()
        self.addCleanup(patcher.stop)

    def settings(self, **values):
        base = {"output_format": "M4B", "audio_bitrate": "128k"}
        base.update(values)
        patcher = mock.patch.object(overview, "setting_effective", side_effect=lambda key: base[key])
        patcher.start()
        self.addCleanup(patcher.stop)


class TestLibraryTile(FoldersCase):
    def test_red_when_unset_says_what_that_means(self):
        CONFIG.output_root = pathlib.Path("")
        tile = overview.library_tile(0)
        self.assertEqual(tile, {"status": "red", "subtitle": "not set, so finished books have nowhere to go"})

    def test_red_when_the_folder_is_not_there(self):
        CONFIG.output_root = self.root / "gone"
        tile = overview.library_tile(0)
        self.assertEqual(tile["status"], "red")
        self.assertIn("not found, so finished books have nowhere to go", tile["subtitle"])

    def test_amber_when_the_folder_cannot_be_written(self):
        with mock.patch.object(overview.os, "access", return_value=False):
            tile = overview.library_tile(2)
        self.assertEqual(tile["status"], "amber")
        self.assertIn("not writable, so every conversion will fail", tile["subtitle"])

    def test_amber_when_it_overlaps_the_library(self):
        CONFIG.output_root = self.lib / "inside"
        CONFIG.output_root.mkdir()
        tile = overview.library_tile(0)
        self.assertEqual(tile["status"], "amber")
        self.assertIn("overlaps the library folder", tile["subtitle"])

    def test_green_names_the_folder_and_the_book_count(self):
        self.assertEqual(overview.library_tile(3),
                         {"status": "green", "subtitle": f"Output folder · {self.out} · 3 books"})
        self.assertTrue(overview.library_tile(1)["subtitle"].endswith("· 1 book"))

    def test_the_host_path_is_shown_when_the_template_passes_it(self):
        CONFIG.host_output = "/mnt/user/audiobooks"
        self.assertIn("/mnt/user/audiobooks", overview.library_tile(0)["subtitle"])

    def test_subtitles_never_name_the_variable(self):
        for root in (pathlib.Path(""), self.root / "gone", self.out):
            CONFIG.output_root = root
            self.assertNotIn("OUTPUT_ROOT", overview.library_tile(0)["subtitle"])


class TestIncomingTile(FoldersCase):
    def test_red_when_unset_says_what_that_means(self):
        self.assertEqual(overview.incoming_tile(),
                         {"status": "red", "subtitle": "not set, so nothing appears to audit"})

    def test_amber_when_the_folder_is_missing(self):
        self.ingest_dir(self.root / "nope")
        tile = overview.incoming_tile()
        self.assertEqual(tile["status"], "amber")
        self.assertEqual(tile["subtitle"], f"Watch folder · {self.root / 'nope'} · not found, "
                                           "so nothing appears to audit")

    def test_amber_when_it_overlaps_the_output_folder(self):
        self.ingest_dir(self.out)
        tile = overview.incoming_tile()
        self.assertEqual(tile["status"], "amber")
        self.assertIn("overlaps", tile["subtitle"])

    def test_green_names_the_folder(self):
        folder = self.root / "downloads"
        folder.mkdir()
        self.ingest_dir(folder)
        self.assertEqual(overview.incoming_tile(),
                         {"status": "green", "subtitle": f"Watch folder · {folder}"})

    def test_subtitles_never_name_the_variable(self):
        for value in ("", self.root / "nope"):
            self.ingest_dir(value)
            self.assertNotIn("INGEST_DIR", overview.incoming_tile()["subtitle"])


class TestPublishingTile(FoldersCase):
    def test_green_names_layout_floor_and_format(self):
        self.settings(audio_bitrate="192k", output_format="M4B")
        self.assertEqual(overview.publishing_tile(),
                         {"status": "green", "subtitle": "Naming · Author/Series/1 - Title · 192k floor "
                                                         "· M4B"})

    def test_amber_when_the_floor_is_not_a_bitrate(self):
        self.settings(audio_bitrate="fast")
        tile = overview.publishing_tile()
        self.assertEqual(tile["status"], "amber")
        self.assertIn("is not a bitrate, so 128k is used instead", tile["subtitle"])

    def test_amber_when_the_format_is_unknown(self):
        self.settings(output_format="")
        tile = overview.publishing_tile()
        self.assertEqual(tile["status"], "amber")
        self.assertIn("format blank is unknown", tile["subtitle"])

    def test_never_red_because_both_settings_always_have_a_value(self):
        cases = ({}, {"audio_bitrate": ""}, {"output_format": ""}, {"audio_bitrate": "", "output_format": ""})
        for values in cases:
            self.settings(**values)
            self.assertNotEqual(overview.publishing_tile()["status"], "red", values)


class TestTileList(FoldersCase):
    def test_three_numbered_tiles_and_no_tracker_safety_or_alerts_tile(self):
        tiles = overview.tiles(0)
        self.assertEqual([(t["number"], t["key"], t["name"]) for t in tiles],
                         [(1, "library", "Library"), (2, "incoming", "Incoming"),
                          (3, "publishing", "Publishing rules")])


class TestLibraryCheck(FoldersCase):
    def test_writes_and_deletes_one_probe_and_touches_nothing_else(self):
        book = self.out / "Author" / "Book.m4b"
        book.parent.mkdir()
        book.write_bytes(b"audio")
        before = sorted(p.relative_to(self.out) for p in self.out.rglob("*"))
        seen = []
        real_open = os.open

        def spy(path, *args, **kwargs):
            seen.append((pathlib.Path(path), args))
            return real_open(path, *args, **kwargs)

        with mock.patch.object(overview.os, "open", side_effect=spy):
            result = overview.check_library()
        self.assertEqual(result["status"], "green", result)
        self.assertTrue(result["ok"])
        self.assertIn(f"Wrote and deleted a test file in {self.out}", result["message"])
        self.assertEqual(sorted(p.relative_to(self.out) for p in self.out.rglob("*")), before)
        self.assertEqual(book.read_bytes(), b"audio")
        self.assertEqual(len(seen), 1)
        probe, (flags, _mode) = seen[0]
        self.assertEqual(probe.parent, self.out)
        self.assertTrue(probe.name.startswith(overview.PROBE_PREFIX))
        self.assertTrue(flags & os.O_EXCL, "the probe must never replace an existing file")

    def test_a_permission_failure_says_what_was_tested_and_the_fix(self):
        denied = PermissionError(errno.EACCES, "Permission denied")
        with mock.patch.object(overview.os, "open", side_effect=denied):
            result = overview.check_library()
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "amber")
        self.assertIn(f"Could not write to {self.out}", result["message"])
        self.assertIn("the container user cannot create files there (PUID/PGID mismatch)", result["message"])
        self.assertNotIn("invalid", result["message"].lower())

    def test_read_only_mount_is_named(self):
        read_only = OSError(errno.EROFS, "Read-only file system")
        with mock.patch.object(overview.os, "open", side_effect=read_only):
            self.assertIn("mounted read-only", overview.check_library()["message"])

    def test_refuses_to_write_when_output_overlaps_the_library(self):
        CONFIG.output_root = self.lib
        with mock.patch.object(overview.os, "open") as opened:
            result = overview.check_library()
        opened.assert_not_called()
        self.assertFalse(result["ok"])
        self.assertIn("Audiobind never writes to", result["message"])
        self.assertEqual(list(self.lib.iterdir()), [])

    def test_missing_folder_says_so_without_creating_it(self):
        CONFIG.output_root = self.root / "gone"
        result = overview.check_library()
        self.assertEqual(result["status"], "red")
        self.assertIn("does not exist inside the container", result["message"])
        self.assertFalse((self.root / "gone").exists())


class TestIncomingCheck(FoldersCase):
    def test_lists_read_only(self):
        folder = self.root / "downloads"
        (folder / "Some Book").mkdir(parents=True)
        self.ingest_dir(folder)
        before = folder.stat().st_mtime_ns
        result = overview.check_incoming()
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "green")
        self.assertIn("1 folder inside, nothing was changed", result["message"])
        self.assertEqual(folder.stat().st_mtime_ns, before)
        self.assertEqual([p.name for p in folder.iterdir()], ["Some Book"])

    def test_missing_folder_says_what_was_tested_and_the_fix(self):
        self.ingest_dir(self.root / "nope")
        result = overview.check_incoming()
        self.assertFalse(result["ok"])
        self.assertIn(f"Could not find {self.root / 'nope'}", result["message"])
        self.assertIn("Watch folder", result["message"])

    def test_unreadable_folder_names_the_permission_fix(self):
        folder = self.root / "downloads"
        folder.mkdir()
        self.ingest_dir(folder)
        with mock.patch.object(ingest.os, "access", return_value=False):
            result = overview.check_incoming()
        self.assertIn("cannot read it (PUID/PGID mismatch)", result["message"])

    def test_unset_says_there_was_nothing_to_test(self):
        result = overview.check_incoming()
        self.assertEqual(result["status"], "red")
        self.assertIn("No watch folder is set", result["message"])


class TestMarkup(FoldersCase):
    """Pass 2 moved the tiles from the Library page to Settings > Library (1 Output folder,
    2 Publishing rules, 3 Scanning). These are pass 1's markup checks, pointed at where the tiles now live."""

    def render(self, **kwargs):
        with closing(State(self.root / "state")) as state:
            return web.render(state, **kwargs)

    def settings(self, tab="library"):
        with closing(State(self.root / "state")) as state:
            return web.render_settings(state, tab)

    @staticmethod
    def overview_html(page):
        start = page.index('<section class="ab-ov ab-ov-settings" aria-label="Library settings">')
        return page[start:page.index("</section>", page.index('<details class="ab-ov-opt"', start))]

    def test_a_configured_tile_still_renders_dimmed(self):
        block = self.overview_html(self.settings())
        pattern = (r'<li class="ab-ov-tile ab-ov-green ab-ov-done" id="ab-tile-output" data-tile="output"'
                   r"[^>]*>(.*?)</li>")
        tile = re.search(pattern, block, re.S)
        self.assertIsNotNone(tile, block[:600])
        self.assertIn(f"Output folder · {self.out} · 0 books", tile.group(1))
        self.assertIn(">Ready</span>", tile.group(1))
        self.assertRegex(web.STYLES, r"\.ab-ov-tile\.ab-ov-done\{opacity:")

    def test_unset_tiles_show_the_consequence(self):
        CONFIG.output_root = pathlib.Path("")
        block = self.overview_html(self.settings())
        self.assertIn("not set, so finished books have nowhere to go", block)
        self.assertEqual(block.count(">Not set</span>"), 1)  # Incoming is not a Settings > Library tile

    def test_every_tile_folds_open_in_place_with_steps(self):
        block = self.overview_html(self.settings())
        self.assertEqual(block.count('<li class="ab-ov-tile'), 4)  # Output, Publishing, Scanning, ABS
        self.assertEqual(block.count('<details><summary>'), 4)
        self.assertEqual(block.count('<ol class="ab-ov-steps">'), 1)  # the container-set Output folder
        self.assertIn("abOvCheck(this, 'library')", block)
        self.assertIn('data-setting="output_format"', block)
        self.assertIn('data-setting="audio_bitrate"', block)

    def test_no_tracker_tile(self):
        block = self.overview_html(self.settings())
        self.assertNotIn("tracker", block.lower())
        self.assertNotIn("MyAnonamouse", block)

    def test_one_optional_group_with_the_remaining_settings(self):
        block = self.overview_html(self.settings())
        self.assertEqual(block.count('<details class="ab-ov-opt"'), 1)
        for key in ("auto_convert", "runtime_delta"):
            self.assertIn(f'data-setting="{key}"', block)

    def test_dry_run_has_exactly_one_control_on_the_page(self):
        # the compact header pill duplicated the labelled switch twenty pixels below it
        page = self.render()
        header = page.split('<header class="ab-topbar">', 1)[1].split("</header>", 1)[0]
        self.assertNotIn("dry", header)
        self.assertEqual(page.count('data-on-click="dry('), 1)
        self.assertIn("Preview library conversions", page)

    def test_number_badge_is_top_aligned(self):
        rule = web.STYLES.split(".ab-ov-n{", 1)[1].split("}", 1)[0]
        self.assertIn("align-self:start", rule)
        summary = web.STYLES.split(".ab-ov-tile summary{", 1)[1].split("}", 1)[0]
        self.assertIn("align-items:start", summary)
        self.assertIn("min-height:44px", summary)

    def test_only_on_the_plain_library_view_and_the_wizard_card_is_kept(self):
        # pass 2: the tiles are on Settings, never on the Library page; the wizard card stays
        for page in (self.render(status="all"), self.render(status="review"), self.render(query="dune")):
            self.assertNotIn('<li class="ab-ov-tile', page)
            self.assertNotIn('id="ab-ov"', page)
        # the card itself lives on Settings > Watcher once the setup is unfinished;
        # the Library page keeps exactly one line pointing there. With no books the first-run checklist is
        # that pointer (test_first_run_once), so this is the page of a library that holds a book.
        with closing(State(self.root / "state")) as state:
            state.save(book("Author/Book", "Book", "Author", "", ""))
        page = self.render()
        self.assertNotIn('id="ab-wizcard"', page)
        self.assertEqual(page.count('<p class="ab-feedline">'), 1)
        self.assertIn('href="/settings?tab=watcher"', page)
        self.assertIn('id="ab-wizcard"', self.settings("watcher"))

    def test_no_unexpanded_placeholders(self):
        # The naming-template tokens are user-facing examples (the tracker body and the layout
        # preview show them on purpose); anything else in braces is an unexpanded placeholder.
        template_tokens = {"{title}", "{author}", "{series}", "{part}", "{narrator}", "{year}", "{category}",
                           "{publisher}"}
        for page in (inline_assets(self.render()), inline_assets(self.settings())):
            body = page.split("</style>", 1)[1].split("<script>", 1)[0]
            leftovers = [t for t in re.findall(r"\{[a-z_]+\}", body) if t not in template_tokens]
            self.assertEqual(leftovers, [])


class TestCheckRoute(LiveServerCase):
    def test_library_check_over_http(self):
        status, body = self.request(web.OVERVIEW_CHECK_ROUTE, {"tile": "library"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_unknown_tile_is_refused(self):
        status, body = self.request(web.OVERVIEW_CHECK_ROUTE, {"tile": "tracker"})
        self.assertEqual((status, body), (400, {"error": "unknown tile"}))


if __name__ == "__main__":
    unittest.main()

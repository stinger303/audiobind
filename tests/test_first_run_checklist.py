"""First run: the Library page's empty state is a checklist, not two meaningless buttons."""

import os
import pathlib
import re
import tempfile
import unittest
from unittest import mock

from audiobind import overview, web
from audiobind.config import CONFIG
from audiobind.control import CONTROL
from audiobind.state import State

try:
    from test_series import book
except ImportError:
    from tests.test_series import book

IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0


class FreshInstall(unittest.TestCase):
    """A State with no settings and no books, and folder paths the test controls."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = pathlib.Path(self.dir.name)
        (self.root / "state").mkdir()
        self.state = State(self.root / "state")
        self.addCleanup(self.state.close)
        saved = (CONFIG.library_root, CONFIG.output_root, CONFIG.host_library, CONFIG.host_output)
        self.addCleanup(lambda: [setattr(CONFIG, k, v) for k, v in zip(
            ("library_root", "output_root", "host_library", "host_output"), saved)])
        CONFIG.host_library = CONFIG.host_output = ""
        self.lib, self.out = self.root / "lib", self.root / "out"
        CONFIG.library_root, CONFIG.output_root = self.lib, self.out

    def mount(self, lib=True, out=True):
        if lib:
            self.lib.mkdir(exist_ok=True)
        if out:
            self.out.mkdir(exist_ok=True)

    def unmount(self):
        for folder in (self.lib, self.out):
            if folder.exists():
                folder.rmdir()

    def checklist(self, page=None):
        page = page or web.render(self.state)
        found = re.search(r'<section class="ab-first".*?</section>', page, re.S)
        return found.group(0) if found else ""

    @staticmethod
    def rows(section):
        return re.findall(r"<li class=\"(ab-good|ab-bad|ab-warn)\">(.*?)</li>", section, re.S)

    @staticmethod
    def words(html):
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html)).strip()


class TestChecklistShown(FreshInstall):
    def test_a_fresh_install_shows_three_rows_and_no_scan_or_rematch_buttons(self):
        page = web.render(self.state)
        self.assertEqual(len(self.rows(self.checklist(page))), 3)
        self.assertNotIn('id="ab-scanbtn"', page)
        self.assertNotIn('id="ab-recheckbtn"', page)
        self.assertNotIn("Re-match all", page)
        self.assertNotIn("Scan for new books", page.split("<script")[0])

    def test_every_row_is_a_glyph_and_a_word_not_colour_alone(self):
        self.mount()
        for klass, body in self.rows(self.checklist()):
            self.assertIn('class="ab-wiz-glyph" aria-hidden="true"', body)
            self.assertRegex(body, r'class="ab-wiz-(word|sr)"')

    def test_both_folders_fine_gives_ready_rows_and_scan_now_leads(self):
        self.mount()
        section = self.checklist()
        kinds = [k for k, _ in self.rows(section)]
        self.assertEqual(kinds, ["ab-good", "ab-good", "ab-warn"])
        self.assertIn("Ready", self.words(self.rows(section)[0][1]))
        self.assertIn('id="ab-first-scan"', section)
        self.assertRegex(section, r'id="ab-wiz-open"')
        # one primary, at most one secondary: Set up downloading is the plain one when Scan now leads
        self.assertRegex(section, r'<a class="btn" id="ab-wiz-open"')
        self.assertEqual(section.count("<button"), 1)

    def test_scan_now_needs_both_folders(self):
        for lib, out in ((False, False), (True, False), (False, True)):
            with self.subTest(library=lib, output=out):
                self.unmount()
                self.mount(lib, out)
                section = self.checklist()
                self.assertNotIn("ab-first-scan", section)
                self.assertIn('id="ab-wiz-open"', section)
                self.assertRegex(section, r'<a class="btn ab-save" id="ab-wiz-open"')

    def test_a_missing_folder_says_what_to_do_in_unraid(self):
        section = self.checklist()
        rows = self.rows(section)
        self.assertEqual([k for k, _ in rows][:2], ["ab-bad", "ab-bad"])
        lib, out = (self.words(body) for _, body in rows[:2])
        self.assertTrue(lib.endswith("Library path → pick the folder your audiobooks are in → Apply."), lib)
        self.assertTrue(out.endswith("Output path → pick a folder for the finished books, not your library "
                                     "folder → Apply."), out)
        for text in (lib, out):
            self.assertIn("In Unraid: Docker → Audiobind → Edit →", text)

    def test_the_output_folder_inside_the_library_is_refused_and_nothing_is_written(self):
        self.mount(out=False)
        CONFIG.output_root = self.lib / "inside"
        CONFIG.output_root.mkdir()
        rows = self.rows(self.checklist())
        self.assertEqual(rows[1][0], "ab-bad")
        self.assertIn("overlap", self.words(rows[1][1]))
        self.assertEqual(list(CONFIG.output_root.iterdir()), [], "the library is never written to")
        self.assertEqual(list(self.lib.glob(".audiobind-*")), [])

    def test_the_output_probe_leaves_nothing_behind(self):
        self.mount()
        self.checklist()
        self.assertEqual(list(self.out.iterdir()), [])

    @unittest.skipIf(IS_ROOT, "root can write to a read-only folder")
    def test_a_read_only_output_folder_is_a_problem_with_a_way_out(self):
        self.mount()
        os.chmod(self.out, 0o500)
        self.addCleanup(os.chmod, self.out, 0o700)
        row = self.words(self.rows(self.checklist())[1][1])
        self.assertIn("cannot save a file", row)
        self.assertTrue(row.endswith("→ Apply."), row)

    def test_the_host_path_is_shown_when_the_template_passed_one(self):
        self.mount()
        CONFIG.host_library, CONFIG.host_output = "/mnt/user/books", "/mnt/user/books-fixed"
        text = self.words(self.checklist())
        self.assertIn("/mnt/user/books", text)
        self.assertIn("/mnt/user/books-fixed", text)
        self.assertNotIn(str(self.lib), text)


class TestFirstScanRow(FreshInstall):
    def row3(self):
        return self.rows(self.checklist())[2]

    def test_amber_while_no_scan_has_finished(self):
        self.mount()
        kind, body = self.row3()
        self.assertEqual(kind, "ab-warn")
        self.assertIn("No scan has finished yet", self.words(body))

    def test_amber_while_a_scan_is_running(self):
        self.mount()
        running = {"scanning": True, "done": 3, "total": 10}
        with mock.patch.object(CONTROL, "scan_progress", return_value=running):
            kind, body = self.row3()
        self.assertEqual(kind, "ab-warn")
        self.assertIn("The first scan is running. 3 of 10 books looked at so far.", self.words(body))

    def test_a_finished_scan_with_books_is_green_with_the_count(self):
        self.mount()
        run = self.state.start_run()
        self.state.finish_run(run, 2, 0, 0, 0)
        row = web._first_scan_row(self.state, 2, True)
        self.assertIn('class="ab-good"', row)
        self.assertIn("found 2 books", self.words(row))
        self.assertIn("found 1 book.", self.words(web._first_scan_row(self.state, 1, True)))

    def test_a_finished_scan_that_found_nothing_is_not_a_green_tick(self):
        self.mount()
        run = self.state.start_run()
        self.state.finish_run(run, 0, 0, 0, 0)
        kind, body = self.row3()
        self.assertEqual(kind, "ab-warn")
        text = self.words(body)
        self.assertIn("found no books", text)
        self.assertTrue(text.endswith("→ Apply."), text)


class TestNoChangeWithBooks(FreshInstall):
    def test_a_library_with_books_has_no_checklist_and_keeps_its_buttons(self):
        self.mount()
        self.state.save(book("Author/Book", "Book", "Author", "", ""))
        page = web.render(self.state)
        self.assertEqual(self.checklist(page), "")
        self.assertNotIn("ab-first", page.split("<style")[0] + page.split("</style>")[-1])
        self.assertIn('id="ab-scanbtn"', page)
        self.assertIn('id="ab-recheckbtn"', page)

    def test_a_filtered_empty_page_is_not_a_first_run(self):
        self.mount()
        self.state.save(book("Author/Book", "Book", "Author", "", ""))
        page = web.render(self.state, query="nothing-matches-this")
        self.assertEqual(self.checklist(page), "")
        self.assertIn('id="ab-scanbtn"', page)


class TestStylesAndCopy(FreshInstall):
    def test_new_classes_are_ab_prefixed(self):
        self.mount()
        section = self.checklist()
        for group in re.findall(r'class="([^"]+)"', section):
            for name in group.split():
                self.assertTrue(name.startswith("ab-") or name == "btn", name)

    def test_the_checklist_reflows_without_a_fixed_width(self):
        css = web.STYLES
        block = css[css.index(".ab-first{"):css.index(".ab-wiz-fix b{")]
        self.assertNotRegex(block, r"(?<![-\w])(width|min-width):\s*\d+px")
        self.assertIn("flex-wrap:wrap", block)
        self.assertIn("overflow-wrap:anywhere", block)
        self.assertIn("min-width:0", block)

    def test_no_environment_variable_name_in_the_copy(self):
        for lib, out in ((False, False), (True, True)):
            self.unmount()
            self.mount(lib, out)
            text = self.words(self.checklist())
            for name in ("OUTPUT_ROOT", "LIBRARY_ROOT", "INGEST_DIR", "PUID", "PGID"):
                self.assertNotIn(name, text)

    def test_the_styles_still_never_say_the_word_that_belongs_to_the_login_page(self):
        self.assertNotIn("checked", web.STYLES)


class TestFirstRunFolders(FreshInstall):
    def test_the_reasons(self):
        got = overview.first_run_folders()
        self.assertEqual((got["library"]["why"], got["output"]["why"]), ("missing", "missing"))
        self.mount()
        got = overview.first_run_folders()
        self.assertEqual((got["library"]["why"], got["output"]["why"]), ("ok", "ok"))
        CONFIG.output_root = pathlib.Path("")
        self.assertEqual(overview.first_run_folders()["output"]["why"], "unset")

    def test_the_output_test_is_the_settings_tiles_own_check(self):
        self.mount()
        with mock.patch.object(overview, "check_library",
                               return_value={"ok": False, "status": "amber", "message": "x"}) as check:
            self.assertEqual(overview.first_run_folders()["output"]["why"], "unwritable")
        check.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()

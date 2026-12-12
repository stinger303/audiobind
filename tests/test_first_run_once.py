"""First run, pass 2: the checklist is the only first-run pointer."""

import pathlib
import re
import unittest
from html.parser import HTMLParser

from audiobind import web
from audiobind.config import CONFIG

try:
    from test_first_run_checklist import FreshInstall
    from test_series import book
except ImportError:
    from tests.test_first_run_checklist import FreshInstall
    from tests.test_series import book


class _Elements(HTMLParser):
    """Every element's visible text, in document order, with script and style left out."""

    def __init__(self):
        super().__init__()
        self.found = []  # (tag, text)
        self._open = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        self._open.append([tag, ""])

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        while self._open:
            name, text = self._open.pop()
            self.found.append((name, re.sub(r"\s+", " ", text).strip()))
            if name == tag:
                break

    def handle_data(self, data):
        if not self._skip:
            for entry in self._open:
                entry[1] += data


def elements(page):
    parser = _Elements()
    parser.feed(page)
    return parser.found


def visible(page):
    return re.sub(r"\s+", " ", re.sub(r"<script>.*?</script>|<style>.*?</style>", "", page, flags=re.S))


class TestOnePointer(FreshInstall):
    """On a fresh install the checklist is the only pointer: no red strip, no grey line."""

    def test_a_fresh_render_has_exactly_one_set_up_downloading_and_no_second_pointer(self):
        # the worst case: the output folder is missing, which is what used to raise the red strip
        self.mount(lib=True, out=False)
        page = web.render(self.state)
        found = elements(page)
        self.assertEqual(sum(1 for _tag, text in found if text == "Set up downloading"), 1)
        self.assertEqual(sum(1 for tag, text in found if tag == "a" and text == "Open Settings"), 0)
        self.assertEqual(visible(page).count("set up downloading in Settings"), 0)
        self.assertEqual(page.count('id="ab-ov-line"'), 0)
        self.assertEqual(page.count('class="ab-feedline"'), 0)
        self.assertEqual(page.count('id="ab-first"'), 1)

    def test_the_same_holds_with_both_folders_missing_and_with_both_fine(self):
        for lib, out in ((False, False), (True, True)):
            with self.subTest(library=lib, output=out):
                self.unmount()
                self.mount(lib, out)
                page = web.render(self.state)
                self.assertEqual(sum(1 for _t, text in elements(page) if text == "Set up downloading"), 1)
                links = [text for tag, text in elements(page) if tag == "a" and text == "Open Settings"]
                self.assertEqual(len(links), 0)
                self.assertEqual(visible(page).count("set up downloading in Settings"), 0)

    def test_an_unset_output_folder_does_not_raise_the_strip_on_a_fresh_install(self):
        CONFIG.output_root = pathlib.Path("")
        self.lib.mkdir()
        page = web.render(self.state)
        self.assertEqual(page.count('id="ab-ov-line"'), 0)
        self.assertEqual(page.count('id="ab-first"'), 1)

    def test_with_a_book_both_pointers_are_exactly_as_before(self):
        self.mount(lib=True, out=False)
        self.state.save(book("Author/Book", "Book", "Author", "", ""))
        page = web.render(self.state)
        self.assertEqual(page.count('id="ab-first"'), 0)
        self.assertEqual(page.count('id="ab-ov-line"'), 1)
        self.assertEqual(page.count('<p class="ab-feedline">'), 1)
        self.assertEqual(sum(1 for t, text in elements(page) if t == "a" and text == "Open Settings"), 1)
        self.assertEqual(visible(page).count("set up downloading in Settings"), 1)

    def test_a_filter_or_view_on_a_library_with_books_changes_nothing(self):
        self.mount(lib=True, out=False)
        self.state.save(book("Author/Book", "Book", "Author", "", ""))
        # the plain view and "all" show both; a status filter or a search shows neither (as before)
        for kwargs, strip, feed in (({}, 1, 1), ({"status": "all"}, 1, 1),
                                    ({"status": "review"}, 0, 0), ({"query": "dune"}, 0, 0)):
            with self.subTest(**kwargs):
                page = web.render(self.state, **kwargs)
                self.assertEqual(page.count('id="ab-ov-line"'), strip)
                self.assertEqual(page.count('<p class="ab-feedline">'), feed)

    def test_the_all_view_with_no_books_is_the_first_run_page_too(self):
        # pass 3: the guide's "Back to the Library" arrives with the status filter set to all. With no books
        # there is nothing to filter, so it is the same page as a plain visit: the checklist and no older
        # pointers (tests/test_first_run_back.py has the rest)
        self.mount(lib=True, out=False)
        page = web.render(self.state, status="all")
        self.assertEqual(page.count('id="ab-first"'), 1)
        self.assertEqual(page.count('id="ab-ov-line"'), 0)
        self.assertEqual(page.count('<p class="ab-feedline">'), 0)


if __name__ == "__main__":
    unittest.main()

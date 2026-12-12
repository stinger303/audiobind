"""First run, pass 3: the checklist follows the person back from the guide."""

import unittest

from audiobind import web

try:
    from test_first_run_checklist import FreshInstall
    from test_first_run_once import elements, visible
    from test_series import book
except ImportError:
    from tests.test_first_run_checklist import FreshInstall
    from tests.test_first_run_once import elements, visible
    from tests.test_series import book


class TestBackToTheLibrary(FreshInstall):
    """The guide's Done page links to the library with the status filter set to all."""

    def test_zero_books_with_the_status_filter_set_to_all_shows_the_checklist(self):
        self.mount(lib=True, out=False)  # the worst case: the one that used to raise the red strip
        page = web.render(self.state, status="all")
        self.assertEqual(page.count('id="ab-first"'), 1)
        self.assertEqual(len(self.rows(self.checklist(page))), 3)
        self.assertEqual(page.count('id="ab-ov-line"'), 0, "the red setup strip stays out")
        self.assertEqual(page.count('class="ab-feedline"'), 0, "and so does the grey feed line")
        self.assertEqual(visible(page).count("set up downloading in Settings"), 0)
        self.assertEqual(sum(1 for _t, text in elements(page) if text == "Set up downloading"), 1)
        self.assertNotIn('id="ab-scanbtn"', page)

    def test_it_is_the_same_page_as_with_no_filter_at_all(self):
        self.mount()
        self.assertEqual(self.checklist(web.render(self.state, status="all")),
                         self.checklist(web.render(self.state)))

    def test_any_status_value_is_treated_like_none_when_there_are_no_books(self):
        self.mount()
        for status in ("all", "review", "failed", "converted", "no-such-status"):
            with self.subTest(status=status):
                self.assertEqual(web.render(self.state, status=status).count('id="ab-first"'), 1)

    def test_a_search_with_no_books_is_still_not_a_first_run(self):
        self.mount(lib=True, out=False)
        for kwargs in (dict(query="dune"), dict(status="all", query="dune")):
            with self.subTest(**kwargs):
                page = web.render(self.state, **kwargs)
                self.assertEqual(self.checklist(page), "")
                self.assertEqual(page.count('id="ab-first"'), 0)

    def test_with_books_a_status_filter_changes_nothing(self):
        self.mount(lib=True, out=False)
        self.state.save(book("Author/Book", "Book", "Author", "", ""))
        for status, strip, feed in (("", 1, 1), ("all", 1, 1), ("review", 0, 0)):
            with self.subTest(status=status):
                page = web.render(self.state, status=status)
                self.assertEqual(page.count('id="ab-first"'), 0)
                self.assertEqual(page.count('id="ab-ov-line"'), strip)
                self.assertEqual(page.count('<p class="ab-feedline">'), feed)


if __name__ == "__main__":
    unittest.main()

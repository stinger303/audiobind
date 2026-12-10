"""F13: rendering the library resolve()d the output path of every converted book in the DB - one lstat
per parent, per book, per render - to build a count used only by the rows actually shown."""

import pathlib
import tempfile
import unittest
from collections import Counter
from unittest import mock

from audiobind import web
from audiobind.config import CONFIG
from audiobind.state import State, UnitState


class OutputCountsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.out = root / "output"
        self.out.mkdir()
        self.saved = CONFIG.output_root
        CONFIG.output_root = self.out
        self.state = State(root / "state")

    def tearDown(self):
        CONFIG.output_root = self.saved
        self.state.close()
        self.tmp.cleanup()

    def test_a_render_does_not_touch_the_disk_for_books_it_does_not_show(self):
        for n in range(40):
            self.state.save(UnitState(path=f"Author/Book {n}", status="converted", title=f"Book {n}",
                                      output=str(self.out / "Author" / f"Book {n}" / f"Book {n}.m4b")))
        self.state.save(UnitState(path="Other/Held", status="review", title="Held"))
        real = pathlib.Path.resolve
        touched = []

        def counting(path, *args, **kwargs):
            if str(path).startswith(str(self.out / "Author")):
                touched.append(str(path))
            return real(path, *args, **kwargs)

        with mock.patch.object(pathlib.Path, "resolve", counting):
            page = web.render(self.state)  # the default view: Needs your review - the one held book
        self.assertIn("Held", page)
        self.assertEqual(touched, [], f"{len(touched)} resolve() calls for books not on the page")

    def test_a_shared_output_folder_still_says_another_book_uses_it(self):
        folder = self.out / "Author" / "Shared"
        folder.mkdir(parents=True)
        one = UnitState(path="Author/One", status="converted", output=str(folder / "One.m4b"))
        two = UnitState(path="Author/Two", status="converted", output=str(folder / "Two.m4b"))
        alone = UnitState(path="Author/Alone", status="converted",
                          output=str(self.out / "Author" / "Alone" / "Alone.m4b"))
        counts = Counter()
        for unit in (one, two, alone):
            key = web._output_folder_key(unit.output)
            counts.update((key, *key.parents))
        with mock.patch.object(web, "audiobind_wrote_output", return_value=True):
            self.assertEqual(web._delete_output_confirmation(one, counts),
                             "The output stays because another book uses it.")
            self.assertNotEqual(web._delete_output_confirmation(alone, counts),
                                "The output stays because another book uses it.")

    def test_the_key_is_normalised_text(self):
        self.assertEqual(web._output_folder_key("/output/A//B/./c.m4b"), pathlib.PurePosixPath("/output/A/B"))


if __name__ == "__main__":
    unittest.main()

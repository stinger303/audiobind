"""TITLE-FMT: a trailing container/format token in a library name never survives into the title."""

import unittest
from pathlib import Path

from audiobind.units import BookUnit, Part, _name_units, strip_format_token


def library_unit(relative: str, *, ingest: bool = False) -> BookUnit:
    """The unit the scanner names for a library folder holding one audio file."""
    root = Path("/fixture")
    path = root / relative
    unit = BookUnit(str(path), path.name, str(path.parent), [Part("", [str(path / "track-01.mp3")])])
    _name_units([unit], root, ingest=ingest)
    return unit


class StripsTheToken(unittest.TestCase):
    """The four live shapes: bare, parenthesised, dot-attached, and after a long title."""

    CASES = (
        ("World War Z m4b", "World War Z"),
        ("Exit Strategy (M4b)", "Exit Strategy"),
        ("The Name of the Wind Kingkiller Chronicles, Day 1.M4B",
         "The Name of the Wind Kingkiller Chronicles, Day 1"),
        ("Golden Son Book II of the Red Rising Trilogy m4b", "Golden Son Book II of the Red Rising Trilogy"),
    )

    def test_helper(self):
        for name, expected in self.CASES:
            with self.subTest(name=name):
                self.assertEqual(strip_format_token(name), expected)

    def test_title_guess_of_a_library_folder(self):
        for name, expected in self.CASES:
            with self.subTest(name=name):
                self.assertEqual(library_unit(name).title_guess, expected)

    def test_author_folder_above_does_not_change_the_title(self):
        unit = library_unit("Lee Child/Exit Strategy (M4b)")
        self.assertEqual((unit.author_guess, unit.title_guess), ("Lee Child", "Exit Strategy"))

    def test_series_prefix_and_bracketed_token(self):
        self.assertEqual(library_unit("Reacher 31 - Chain Reaction (M4B)").title_guess, "Chain Reaction")
        self.assertEqual(library_unit("Pierce Brown/World War Z [M4B]").title_guess, "World War Z")

    def test_every_token_in_every_case(self):
        for token in "m4b m4a mp3 aac flac ogg wav aiff alac".split():
            for form in (token, token.upper(), token.title()):
                for name in (f"Some Book {form}", f"Some Book ({form})", f"Some Book [{form}]",
                             f"Some Book.{form}", f"Some Book - {form}"):
                    with self.subTest(name=name):
                        self.assertEqual(strip_format_token(name).replace("Some Book", "").strip(), "")
                        self.assertTrue(strip_format_token(name).startswith("Some Book"))


class LeavesAlone(unittest.TestCase):
    def test_ordinary_titles(self):
        for name in ("Morning Star", "Private 20 - Private Dublin", "1984", "2001 A Space Odyssey"):
            with self.subTest(name=name):
                self.assertEqual(strip_format_token(name), name)
        self.assertEqual(library_unit("Morning Star").title_guess, "Morning Star")
        self.assertEqual(library_unit("1984").title_guess, "1984")
        self.assertEqual(library_unit("2001 A Space Odyssey").title_guess, "2001 A Space Odyssey")
        unit = library_unit("Private 20 - Private Dublin")
        self.assertEqual((unit.author_guess, unit.title_guess), ("Private Dublin", "Private 20"))

    def test_a_token_in_the_middle_stays(self):
        for name in ("The m4b Conspiracy", "FLAC Attack Returns", "Wav Rider (Part 2)"):
            with self.subTest(name=name):
                self.assertEqual(strip_format_token(name), name)

    def test_nothing_left_means_nothing_stripped(self):
        for name in ("m4b", "M4B", "(m4b)", "[M4B]", ".m4b", "m4b."):
            with self.subTest(name=name):
                self.assertEqual(strip_format_token(name), name)
        self.assertEqual(library_unit("m4b").title_guess, "m4b")


class AccidentalTokens(unittest.TestCase):
    """A word that is a token by accident keeps its place; ``opus`` is the one real word in the set."""

    def test_a_bare_opus_is_a_title_word(self):
        for name in ("Magnum Opus", "The Great Opus", "Opus"):
            with self.subTest(name=name):
                self.assertEqual(strip_format_token(name), name)
        self.assertEqual(library_unit("Magnum Opus").title_guess, "Magnum Opus")
        self.assertEqual(library_unit("Lee Child/Magnum Opus").title_guess, "Magnum Opus")

    def test_a_bracketed_or_dotted_opus_is_a_format(self):
        for name in ("Some Book (Opus)", "Some Book [OPUS]", "Some Book.opus"):
            with self.subTest(name=name):
                self.assertEqual(strip_format_token(name), "Some Book")

    def test_a_token_inside_a_word_stays(self):
        for name in ("Somemp3", "Wavm4b", "Ogg's Tale mp3x"):
            with self.subTest(name=name):
                self.assertEqual(strip_format_token(name), name)

    def test_a_leading_token_stays(self):
        self.assertEqual(strip_format_token("MP3: The Story of a Format"), "MP3: The Story of a Format")
        unit = library_unit("MP3: The Story of a Format")
        self.assertTrue(unit.title_guess.endswith("The Story of a Format"), unit.title_guess)

    def test_a_year_with_a_format_suffix_loses_only_the_suffix(self):
        self.assertEqual(strip_format_token("1999 m4b"), "1999")


if __name__ == "__main__":
    unittest.main()

"""Author readings from actual library trees (AB-AUTHOR-GUESS)."""

import tempfile
import unittest
from pathlib import Path

from audiobind.units import discover_units


class AuthorGuessTests(unittest.TestCase):
    def assert_reading(self, path, author, title, series=""):
        with tempfile.TemporaryDirectory() as root:
            audio = Path(root) / path
            audio.parent.mkdir(parents=True, exist_ok=True)
            audio.touch()
            (unit,) = discover_units(root, [])
        self.assertEqual(unit.author_guess, author)
        self.assertEqual(unit.title_guess, title)
        self.assertEqual(unit.series_guess, series)

    def test_comma_separated_coauthors(self):
        for author, title in (
            ("Ellery Queen, Mark Peckham", "The Greek Coffin Mystery"),
            ("Andy Greene, Holter Graham", "The Office"),
        ):
            with self.subTest(author=author):
                self.assert_reading(f"{author}/{title}/01.mp3", author, title)

    def test_compact_initials(self):
        title = "The Watchmaker's Daughter"
        self.assert_reading(f"C.J. Archer/{title}/01.mp3", "C.J. Archer", title)

    def test_credential_and_generational_suffixes(self):
        title = "The Empath's Survival Guide"
        for suffix in ("M.D", "Ph.D", "Jr.", "Sr", "II", "III"):
            with self.subTest(suffix=suffix):
                author = f"Judith Orloff {suffix}"
                self.assert_reading(f"{author}/{title}/01.mp3", author, title)

    def test_one_word_author_folder(self):
        self.assert_reading("Voltaire/Letters on England/01.mp3", "Voltaire", "Letters on England")
        self.assert_reading("Clocks.mp3", "", "Clocks")
        self.assert_reading("Clocks - Bells.mp3", "", "Bells")
        self.assert_reading("Reacher/01 - Killing Floor/01.mp3", "", "Killing Floor")

    def test_series_keeps_the_grandparent_author(self):
        for author, series, title in (
            ("A. J. Waines", "Samantha Willerby Mystery Series", "The Lost Girls"),
            ("Judith Keim", "Seashell Cottage", "A Christmas Star"),
        ):
            with self.subTest(author=author):
                self.assert_reading(f"{author}/{series}/02 - {title}/01.mp3", author, title, series)
        self.assert_reading("Judith Keim/Seashell Cottage Series/A Christmas Star/01.mp3",
                            "Judith Keim", "A Christmas Star", "Seashell Cottage Series")

    def test_all_caps_author_before_one_word_title(self):
        self.assert_reading("JIM STOVALL - Clocks.mp3", "JIM STOVALL", "Clocks")
        self.assert_reading("THE CLOCKS - Bells.mp3", "", "Bells")

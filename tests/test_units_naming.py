"""Folder naming regressions through the scanner's unit naming step."""

import unittest
from pathlib import Path

from audiobind.units import BookUnit, Part, _name_units

CHANGED = (
    ("Extra26/Magus Reborn/Book 3", "track", ("Extra26", "Magus Reborn", "Magus Reborn")),
    (
        "Aaron Renfroe/Apocalypse Breaker/Book 4",
        "track",
        ("Aaron Renfroe", "Apocalypse Breaker", "Apocalypse Breaker"),
    ),
    (
        "A.S. Tamaki/The Book of Fallen Leaves/Book 1",
        "track",
        ("A.S. Tamaki", "The Book of Fallen Leaves", "The Book of Fallen Leaves"),
    ),
    (
        "RinoZ/RinoZ; Chrysalis; Book 06; Antvance into the Unknown",
        "track",
        ("RinoZ", "Antvance into the Unknown", "Chrysalis"),
    ),
    ("Someone; Dead Six; Book 02; Swords of Exodus", "track", ("Someone", "Swords of Exodus", "Dead Six")),
    ("Dead Six; Book 02; Swords of Exodus", "track", ("", "Swords of Exodus", "Dead Six")),
    (
        "Aer-ki Jyr/Star Force/Volume 1 - Star Force - Outcast",
        "track",
        ("Aer-ki Jyr", "Star Force - Outcast", "Star Force"),
    ),
    ("Jane Doe/Quest/Vol. 1 - Dungeon Diving", "track", ("Jane Doe", "Dungeon Diving", "Quest")),
    ("Eric Vall/Metal Mage/Book 14", "track", ("Eric Vall", "Metal Mage", "Metal Mage")),
    ("J.B. Rockwell/Serengeti/Book 1", "track", ("J.B. Rockwell", "Serengeti", "Serengeti")),
    ("Jane Doe/Book 03", "Vol. 03 - Actual Title", ("Jane Doe", "Actual Title", "")),
    ("Book 3", "Part 1", ("", "", "")),
    ("Book 4", "Volume 4: True Title", ("", "True Title", "")),
)

UNCHANGED = (
    (
        "Lee Child/Past Tense - Lee Child",
        ("Past Tense", "Lee Child", "", "Lee Child", "Past Tense", "", ""),
    ),
    (
        "Dungeon Crawler Carl - 04 - The Gate of the Feral Gods",
        ("", "The Gate of the Feral Gods", "Dungeon Crawler Carl", "", "", "", ""),
    ),
    ("Author/Some Title/book.m4b", ("Some Title", "book", "", "", "", "", "")),
    ("Book 4 - Winter", ("", "Winter", "", "", "", "", "")),
)


def read_name(relative, file_stem="track"):
    root = Path("/fixture")
    path = root / relative
    audio = path if path.suffix == ".m4b" else path / f"{file_stem}.m4b"
    unit = BookUnit(str(path), path.name, str(path.parent), [Part("", [str(audio)])])
    _name_units([unit], root)
    return (
        unit.author_guess,
        unit.title_guess,
        unit.series_guess,
        unit.alt_author_guess,
        unit.alt_title_guess,
        unit.narrator_guess,
        unit.asin_hint,
    )


class FolderNamingTests(unittest.TestCase):
    def test_marker_shapes(self):
        for relative, file_stem, expected in CHANGED:
            with self.subTest(path=relative):
                self.assertEqual(read_name(relative, file_stem)[:3], expected)

    def test_unchanged_readings(self):
        for relative, expected in UNCHANGED:
            with self.subTest(path=relative):
                self.assertEqual(read_name(relative), expected)

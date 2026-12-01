"""TITLE-FMT: a trailing container/format token in a library name never survives into the title."""

import importlib.util
import json
import sys
import tempfile
import unittest
import urllib.request
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from audiobind import catalog, config, ingest, pipeline, units
from audiobind.probe import Probe
from audiobind.units import BookUnit, Part, _name_units, strip_format_token

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("match_replay", REPO / "docs" / "match-replay.py")
replay_mod = importlib.util.module_from_spec(_spec)
sys.modules["match_replay"] = replay_mod  # dataclasses resolve their module by name
_spec.loader.exec_module(replay_mod)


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


class IngestPath(unittest.TestCase):
    """TITLE-FMT-2: the same strip on an ingest unit, through ``discover_ingest_units``."""

    def title_of(self, name: str) -> str:
        with tempfile.TemporaryDirectory(prefix="title-fmt-ingest-") as tmp:
            folder = Path(tmp) / name
            folder.mkdir()
            (folder / "track-01.mp3").touch()
            (unit,) = units.discover_ingest_units(tmp, [])
            return unit.title_guess

    def test_the_token_goes(self):
        for name, expected in (
            ("World War Z m4b", "World War Z"),
            ("Exit Strategy (M4b)", "Exit Strategy"),
            # the "Reacher 31 -" series prefix was already dropped from an ingest guess, as in a library one
            ("Reacher 31 - Chain Reaction (M4B)", "Chain Reaction"),
            ("Golden Son Book II of the Red Rising Trilogy (Unabridged) m4b",
             "Golden Son Book II of the Red Rising Trilogy"),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.title_of(name), expected)

    def test_names_that_were_already_right_stay(self):
        """Each guess is what it was before the strip existed (the literal, and the strip-off result)."""
        for name, expected in (
            # clean_torrent_name keeps "(2016)"; the guess has always dropped the year and the tags
            ("Morning Star (Unabridged) (2016) [M4B - 64 Kbps]", "Morning Star"),
            # clean() has always removed a mid-name "mp3" (known-issues.md); not this strip's doing
            ("Some Book MP3 2020", "Some Book 2020"),
            ("Somemp3", "Somemp3"),
            ("Magnum Opus", "Magnum Opus"),
            ("The m4b Conspiracy", "The m4b Conspiracy"),
            ("m4b", "m4b"),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.title_of(name), expected)
                with mock.patch.object(units, "strip_format_token", lambda title: title):
                    self.assertEqual(self.title_of(name), expected)

    def test_a_bare_file_in_the_ingest_root(self):
        with tempfile.TemporaryDirectory(prefix="title-fmt-ingest-") as tmp:
            (Path(tmp) / "World War Z m4b.m4b").touch()
            (unit,) = units.discover_ingest_units(tmp, [])
            self.assertEqual(unit.title_guess, "World War Z")

    def test_the_strip_runs_once(self):
        calls = []
        real = units.strip_format_token
        with mock.patch.object(units, "strip_format_token", lambda t: calls.append(t) or real(t)):
            library_unit("World War Z m4b", ingest=True)
            self.assertEqual(len(calls), 1)
            library_unit("World War Z m4b")
            self.assertEqual(len(calls), 2)


class AcceptanceWorldWarZ(unittest.TestCase):
    """The owner's folder: ``World War Z m4b``, 12.21 h, audited the way the page audits a unit."""

    def audit(self, folder: str, *, ingest_unit: bool = False):
        """pipeline.audit_unit on a real (temporary) tree, the frozen catalogue, and no network.

        ``ingest_unit``: the folder sits in the ingest root and is found by ``discover_ingest_units``."""
        data = json.loads((REPO / "docs" / "match-catalog-cache.json").read_text(encoding="utf-8"))
        frozen = replay_mod.Frozen(data)
        real_effective = catalog.effective_val
        durations: dict[str, float] = {}
        with tempfile.TemporaryDirectory(prefix="title-fmt-") as tmp, ExitStack() as stack:
            library, ingest_root = Path(tmp) / "library", Path(tmp) / "ingest"
            library.mkdir()
            ingest_root.mkdir()
            key = units.RESERVED_KEY_PREFIX + folder if ingest_unit else folder
            row = {"key": key, "shape": "folder", "files": 61, "parts": 1, "hours": 12.21}
            self.assertEqual(replay_mod.lay_out(row, library, ingest_root, durations), "")
            if ingest_unit:
                (unit,) = units.discover_ingest_units(ingest_root, [])
            else:
                (unit,) = units.discover_units(library, [])

            def fake_probe(path, timeout: int = 60, raise_on_timeout: bool = False) -> Probe:
                return Probe(duration=durations.get(str(path), 0.0), codec="mp3", channels="2",
                             sample_rate="44100")

            stack.enter_context(mock.patch.object(config.CONFIG, "library_root", library))
            stack.enter_context(mock.patch.object(ingest, "configured_dir", return_value=str(ingest_root)))
            stack.enter_context(mock.patch.object(pipeline, "probe", fake_probe))
            stack.enter_context(mock.patch.object(ingest, "embedded_names", lambda _unit: ("", "")))
            stack.enter_context(mock.patch.object(catalog, "_get_json", frozen))
            stack.enter_context(mock.patch.object(
                catalog, "effective_val", lambda name: "us" if name == "region" else real_effective(name)))
            stack.enter_context(mock.patch.object(urllib.request, "urlopen", replay_mod._offline))
            catalog.cache_clear()
            stack.callback(catalog.cache_clear)
            audit = pipeline.audit_unit(unit)
        return unit, audit, frozen.misses

    def test_the_folder_matches_the_complete_edition(self):
        unit, audit, misses = self.audit("World War Z m4b")
        self.assertEqual(unit.title_guess, "World War Z")
        self.assertEqual(misses, [])
        self.assertEqual(audit.match.asin, "B00BIKAVHS")

    def test_it_is_the_same_answer_as_the_folder_without_the_token(self):
        _, plain, _ = self.audit("World War Z")
        _, tagged, _ = self.audit("World War Z m4b")
        self.assertEqual((tagged.match.asin, tagged.confidence), (plain.match.asin, plain.confidence))

    def test_without_the_strip_the_token_changes_the_search(self):
        # the test is sensitive: with the strip off the title keeps "m4b" and the query differs
        with mock.patch.object(units, "strip_format_token", lambda title: title):
            unit, _audit, misses = self.audit("World War Z m4b")
        self.assertEqual(unit.title_guess, "World War Z m4b")
        self.assertNotEqual(misses, [])  # a query the frozen catalogue has never seen


    def test_the_ingest_folder_matches_the_complete_edition(self):
        unit, audit, misses = self.audit("World War Z m4b", ingest_unit=True)
        self.assertEqual(unit.source, units.SOURCE_INGEST)
        self.assertEqual(unit.title_guess, "World War Z")
        self.assertEqual(misses, [])
        self.assertEqual(audit.match.asin, "B00BIKAVHS")

    def test_the_ingest_folder_is_the_same_answer_as_without_the_token(self):
        _, plain, _ = self.audit("World War Z", ingest_unit=True)
        _, tagged, _ = self.audit("World War Z m4b", ingest_unit=True)
        self.assertEqual((tagged.match.asin, tagged.confidence), (plain.match.asin, plain.confidence))

    def test_without_the_strip_the_ingest_title_keeps_the_token(self):
        with mock.patch.object(units, "strip_format_token", lambda title: title):
            unit, _audit, misses = self.audit("World War Z m4b", ingest_unit=True)
        self.assertEqual(unit.title_guess, "World War Z m4b")
        self.assertNotEqual(misses, [])  # a query the frozen catalogue has never seen


if __name__ == "__main__":
    unittest.main()

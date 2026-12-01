"""Class I must put each suffix shape on the library scanner's TITLE-FMT path."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from audiobind import units
from tests.matchbench import random200


class TestRandom200Format(unittest.TestCase):
    @unittest.skipUnless(random200.LIBRARY_BOOKS.exists(), "needs the LibraForge library file")
    def test_seed_redraws_class_i_offline(self):
        sample = random200.build_format_sample(random200.FORMAT_SEED)
        self.assertEqual(random200.dump(sample), random200.FORMAT_SAMPLE.read_text(encoding="utf-8"))

    def test_every_format_suffix_reaches_the_library_stripper(self):
        sample = json.loads(random200.FORMAT_SAMPLE.read_bytes())
        self.assertEqual(sample["classes"], {"I": 24})
        self.assertEqual(len(sample["rows"]), 24)
        self.assertEqual({r["query"]["format_shape"] for r in sample["rows"]}, set(random200.FORMAT_SUFFIXES))
        with tempfile.TemporaryDirectory() as tmp:
            for row in sample["rows"]:
                with self.subTest(row=row["id"]):
                    durations = {}
                    base = random200.lay_out(row, Path(tmp), durations)
                    [normal] = units.discover_units(base, [])
                    with patch.object(units, "strip_format_token", lambda title: title):
                        [identity] = units.discover_units(base, [])
                    answer = row["answer"]
                    title = units.clean(random200.fs_name(answer["title"]))
                    noisy_title = units.clean(title + row["query"]["format_suffix"])
                    self.assertEqual(normal.title_guess, title)
                    self.assertEqual(identity.title_guess, noisy_title)
                    self.assertNotEqual(title, noisy_title)
                    self.assertEqual(normal.author_guess, units.clean(random200.fs_name(answer["author"])))
                    self.assertEqual(identity.author_guess, normal.author_guess)
                    self.assertEqual(identity.series_guess, normal.series_guess)
                    self.assertEqual(list(durations.values()), [answer["minutes"] * 60])
                    self.assertIsNone(row["decoy"])

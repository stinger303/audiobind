"""AB-RANDOM200 harness invariants: a reproducible sample, decoys that cannot pass for real products."""

import json
import random
import re
import unittest

from tests.matchbench import random200


class TestRandom200(unittest.TestCase):
    def test_language_substitution_requires_a_same_work_pick_in_the_library_language(self):
        for pick_language, expected in (("english", True), ("german", False)):
            with self.subTest(pick_language=pick_language):
                row = {
                    "answer": "B000000001",
                    "answer_language": "german",
                    "pick": {"asin": "B000000002", "language": pick_language},
                    "verdict": "E",
                }
                self.assertIs(random200.is_language_substitution(row, "english"), expected)

    def test_language_substitution_requires_known_languages_and_distinct_editions(self):
        row = {
            "answer": "B000000001",
            "answer_language": "german",
            "pick": {"asin": "B000000002", "language": "english"},
            "verdict": "E",
        }
        for changes, language in (
            ({"answer_language": "und"}, "english"),
            ({"pick": {"asin": "B000000002", "language": " "}}, "english"),
            ({"pick": {"asin": "B000000001", "language": "english"}}, "english"),
            ({"verdict": "W"}, "english"),
            ({}, ""),
        ):
            with self.subTest(changes=changes, language=language):
                self.assertFalse(random200.is_language_substitution(row | changes, language))

    @unittest.skipUnless(random200.LIBRARY_BOOKS.exists() and random200.FRAME.exists(),
                         "needs the LibraForge library file and the frozen frame")
    def test_the_same_seed_redraws_the_committed_sample_byte_for_byte_offline(self):
        sample, frame = random200.build_sample(random200.DEFAULT_SEED, offline=True)
        self.assertEqual(frame.fetched, [])
        self.assertEqual(random200.dump(sample), random200.SAMPLE.read_text(encoding="utf-8"))

    def test_the_committed_sample_meets_the_brief(self):
        sample = json.loads(random200.SAMPLE.read_text(encoding="utf-8"))
        rows = sample["rows"]
        self.assertEqual(len(rows), 200)
        buckets = sample["buckets"]
        self.assertGreaterEqual(buckets["series3"], 60)
        self.assertGreaterEqual(buckets["non-english"], 15)
        self.assertGreaterEqual(buckets["abridged"], 15)
        self.assertEqual(set(sample["classes"].values()), {random200.PER_CLASS})
        self.assertEqual(len({r["answer"]["asin"] for r in rows}), 200)
        for row in rows:
            decoy = row["decoy"]
            if row["class"] in "AF":
                self.assertIsNone(decoy)
                continue
            self.assertNotEqual(decoy["asin"], row["answer"]["asin"])
            # B is a real catalogue volume; every other decoy is derived and must look synthetic
            self.assertEqual(decoy["synthetic"], row["class"] != "B")
            self.assertEqual(decoy["asin"].startswith(random200.SYNTHETIC_PREFIX), decoy["synthetic"])

    def test_a_synthetic_asin_is_a_legal_asin_no_real_product_has(self):
        asin = random200.synthetic_asin("ab200", "B0BXK22XJV", "C")
        self.assertRegex(asin, r"^ZR[A-Z2-7]{8}$")
        self.assertEqual(asin, random200.synthetic_asin("ab200", "B0BXK22XJV", "C"))
        self.assertNotEqual(asin, random200.synthetic_asin("ab200", "B0BXK22XJV", "D"))

    def test_author_noise_variants(self):
        r = random.Random(0)
        seen = {random200.author_variant("Michael J. Sullivan", "Tim Gerard Reynolds", r) for _ in range(40)}
        self.assertEqual(seen, {("initials undotted", "Michael J Sullivan"),
                                ("middle name missing", "Michael Sullivan"),
                                ("narrator appended", "Michael J. Sullivan, Tim Gerard Reynolds")})
        undotted = {v for v in (random200.author_variant("J.R.R. Tolkien", "", r) for _ in range(20))}
        self.assertIn(("initials undotted", "JRR Tolkien"), undotted)

    def test_one_word_away_changes_exactly_one_word(self):
        r = random.Random(1)
        for _ in range(20):
            new = random200.replace_one_word("The Frozen River", ["realm", "garden", "tower"], r)
            old_words, new_words = "The Frozen River".split(), new.split()
            self.assertEqual(len(new_words), 3)
            self.assertEqual(sum(a != b for a, b in zip(old_words, new_words)), 1)
            self.assertEqual(new_words[0], "The")  # a stopword is never the word replaced
            self.assertTrue(re.fullmatch(r"[A-Z][a-z]+", new_words[1] if new_words[1] != "Frozen"
                                         else new_words[2]))


if __name__ == "__main__":
    unittest.main()

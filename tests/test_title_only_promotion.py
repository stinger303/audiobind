"""Exact title-only promotion through discovery and the regular audit."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from audiobind import matching, pipeline
from audiobind.catalog import Product
from audiobind.config import CONFIG
from audiobind.probe import Probe
from audiobind.units import discover_units

PRODUCT = Product(
    "B0FD4CV4BF", "The Power of Habit", authors=["Charles Duhigg"], hours=9.28, language="english"
)


class TestTitleOnlyPromotion(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "The Power of Habit"
        self.folder.mkdir()
        (self.folder / "01.mp3").touch()

    def match(self, *products, hours=9.5):
        unit, = discover_units(self.root, [])
        with (
            mock.patch.object(matching.catalog, "search", return_value=products),
            mock.patch.object(matching.catalog, "book", return_value={}),
        ):
            return matching.match_unit(unit, local_hours=hours)

    def test_exact_title_with_one_survivor_promotes(self):
        match = self.match(replace(PRODUCT, title="The power of habit!"))
        self.assertEqual(match.confidence, "HIGH")
        self.assertFalse(match.author_known)
        for evidence in ("exact", "runtime", "one candidate", "author taken from catalog"):
            self.assertIn(evidence, match.author_note)

    def test_similar_title_stays_low(self):
        match = self.match(replace(PRODUCT, title="The Power of Habits"))
        self.assertEqual(match.confidence, "LOW")
        self.assertGreaterEqual(match.title_sim, 0.90)

    def test_another_title_above_the_floor_stays_low(self):
        rival = Product("B0B8QN2K1Q", "The Power to Change", authors=["Craig Groeschel"],
                        hours=5.7, language="english")
        match = self.match(PRODUCT, rival)
        self.assertEqual(match.confidence, "LOW")
        self.assertIn("2 candidates", match.author_note)

    def test_missing_author_runtime_conflict_and_foreign_edition_stay_low(self):
        variants = (
            replace(PRODUCT, authors=[]), replace(PRODUCT, hours=6), replace(PRODUCT, language="german")
        )
        for product in variants:
            with self.subTest(product=product):
                self.assertEqual(self.match(product).confidence, "LOW")

    def test_title_only_rule_leaves_a_collection_for_review(self):
        (self.folder / "02.mp3").touch()
        unit, = discover_units(self.root, [])
        probe = Probe(duration=9 * 3600, codec="mp3", channels="2")
        with (
            mock.patch.object(CONFIG, "library_root", self.root),
            mock.patch.object(matching.catalog, "search", return_value=[replace(PRODUCT, hours=18)]),
            mock.patch.object(pipeline, "probe", return_value=probe),
        ):
            audit = pipeline.audit_unit(unit)
        self.assertTrue(audit.match.title_only)
        self.assertEqual((audit.confidence, audit.action), ("COLLECTION", "review"))

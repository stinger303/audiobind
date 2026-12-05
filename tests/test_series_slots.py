"""AB-SERIES-SLOT: which entry a series number names, and honest owned counts.

Fixtures only: no network, and never the real recording index (a tiny one is built in a temp dir).
"""

import json
import pathlib
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from audiobind import catalog_index, series, web
from audiobind import config as config_mod
from audiobind.config import CONFIG
from audiobind.state import State, UnitState

SERIES_ASIN = "B0SERIES01"


def product(asin, title, seq, minutes, fmt="unabridged", series_name="Red Rising Saga", language="english"):
    """One raw Audible catalog product, as ``catalog.series_products`` returns it."""
    return {
        "asin": asin,
        "title": title,
        "language": language,
        "runtime_length_min": minutes,
        "format_type": fmt,
        "series": [{"asin": SERIES_ASIN, "title": series_name, "sequence": str(seq)}],
    }


def pick(products, owned=(), name="Red Rising Saga"):
    return series.pick_series(products, name, set(owned))


def slot(result, number):
    """The numbered entry at ``number`` in a pick_series result."""
    found = [e for e in result["entries"] if series.seq_number(e["sequence"]) == number and not e.get("part")]
    assert len(found) <= 1, found
    return found[0] if found else None


WHOLE = product("B0C28WLQP1", "Light Bringer", 6, 1808)
PART = product("B0HGNJYKW9", "Light Bringer (1 of 3) [Dramatized Adaptation]", 6, 603)


# ------------------------------------------------------------------ change 1: the fullest entry wins
class TestPreferFullest(unittest.TestCase):
    def test_longer_wins_dramatised_first(self):
        self.assertEqual(slot(pick([product("B0SHORT0001", "Light Bringer", 6, 603), WHOLE]), 6)["asin"],
                         "B0C28WLQP1")

    def test_longer_wins_whole_first(self):
        self.assertEqual(slot(pick([WHOLE, product("B0SHORT0001", "Light Bringer", 6, 603)]), 6)["asin"],
                         "B0C28WLQP1")

    def test_owned_short_edition_beats_longer_unowned(self):
        short = product("B0SHORT0001", "Light Bringer", 6, 603)
        for order in ([short, WHOLE], [WHOLE, short]):
            self.assertEqual(slot(pick(order, owned={"B0SHORT0001"}), 6)["asin"], "B0SHORT0001")

    def test_equal_runtime_falls_to_unabridged_in_both_orders(self):
        abr = product("B0ABRIDGED1", "Light Bringer", 6, 900, fmt="abridged")
        full = product("B0UNABRIDG1", "Light Bringer", 6, 900, fmt="unabridged")
        for order in ([abr, full], [full, abr]):
            self.assertEqual(slot(pick(order), 6)["asin"], "B0UNABRIDG1")

    def test_equal_runtime_and_format_keeps_earlier_arrival(self):
        a = product("B0FIRST0001", "Light Bringer", 6, 900)
        b = product("B0SECOND001", "Light Bringer", 6, 900)
        self.assertEqual(slot(pick([a, b]), 6)["asin"], "B0FIRST0001")
        self.assertEqual(slot(pick([b, a]), 6)["asin"], "B0SECOND001")

    def test_runtime_beats_format_type(self):
        """format_type is a tie-break only: a longer abridged-labelled edition still wins."""
        long_abr = product("B0LONGABR01", "World War Z: The Complete Edition", 1, 729, fmt="abridged")
        short_full = product("B0SHORTFUL1", "World War Z", 1, 400, fmt="unabridged")
        for order in ([long_abr, short_full], [short_full, long_abr]):
            self.assertEqual(slot(pick(order, name="Red Rising Saga"), 1)["asin"], "B0LONGABR01")

    def test_missing_runtime_loses_to_any_runtime(self):
        none = product("B0NORUNTIM1", "Light Bringer", 6, 0)
        for order in ([none, WHOLE], [WHOLE, none]):
            self.assertEqual(slot(pick(order), 6)["asin"], "B0C28WLQP1")

    def test_prefer_entry_docstring_states_the_order(self):
        doc = series.prefer_entry.__doc__
        for word in ("own", "runtime_min", "unabridged", "earlier arrival"):
            self.assertIn(word, doc)

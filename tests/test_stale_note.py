"""AB-STALE-NOTE: a forced conversion no longer claims it was not converted.

A book graded LOW carries a note ending ", not converted automatically". After Convert anyway the
row is ``converted``, so that clause - and only that clause - becomes ", converted because you
asked". Every other reason in the note stays, and a book that is not converted keeps the clause.
"""

import json
import unittest
from unittest import mock

from audiobind import catalog, encode, ingest, matching, pipeline
from audiobind.catalog import Product
from audiobind.config import effective_val
from audiobind.probe import Probe

try:
    from test_ingest_pipeline import KEY, PHM, PipelineCase
except ImportError:
    from tests.test_ingest_pipeline import KEY, PHM, PipelineCase

#: the same book, listed in the catalog at 16 h: two 1 h files are far outside the runtime tolerance
LONG = Product(asin=PHM.asin, title=PHM.title, authors=PHM.authors, hours=16.0, language="english")

OLD = "not converted automatically"
NEW = "converted because you asked"
#: AB-STALE-NOTE-B: a hand-set ASIN the catalog never knows, abandoned on the PIN_GIVE_UP_AFTER-th check
DEAD = "B0DEADPIN1"
PHM_BOOK = {"title": "Project Hail Mary", "authors": [{"name": "Andy Weir"}]}


class NoteCase(PipelineCase):
    def book(self, asin):
        return {} if asin == DEAD else dict(PHM_BOOK)

    def run_unit(self, **kw):
        with (
            mock.patch.object(catalog, "search", return_value=[LONG]),
            mock.patch.object(catalog, "book", side_effect=self.book),
            mock.patch.object(catalog, "chapters", return_value=[]),
            mock.patch.object(pipeline, "probe",
                              return_value=Probe(duration=3600.0, codec="mp3", channels="2")),
            mock.patch.object(encode, "probe_chapters", return_value=[]),
            mock.patch.object(encode, "encode", side_effect=self.fake_encode),
        ):
            pipeline.process_unit(self.state, ingest.find_any_unit(KEY), log=lambda *_: None, **kw)
        return self.state.get(KEY)

    def gate_note(self):
        """The runtime gate's own note for this unit, as matching writes it today."""
        note = matching.runtime_gate(2.0, LONG.hours, effective_val("max_runtime_delta"))
        self.assertTrue(note.endswith(", " + OLD), note)  # the case really carries the clause
        return note


class TestForcedConversionNote(NoteCase):
    def test_a_forced_conversion_drops_only_the_not_converted_claim(self):
        self.add_torrent()
        held = self.run_unit()
        self.assertEqual(held.confidence, "LOW")
        self.assertNotEqual(held.status, "converted")
        self.assertIn(self.gate_note(), held.note)

        row = self.run_unit(force=True, manual=True)
        self.assertEqual((row.status, row.confidence), ("converted", "LOW"))
        self.assertEqual(len(self.encode_calls), 1)
        self.assertNotIn(OLD, row.note)
        self.assertIn(NEW, row.note)
        # the runtime mismatch is still true and still said; nothing else in the note moved
        self.assertIn(self.gate_note().replace(", " + OLD, ", " + NEW), row.note)
        self.assertEqual(row.note, held.note.replace(", " + OLD, ", " + NEW))

    def test_an_automatic_scan_still_says_not_converted_automatically(self):
        self.add_torrent()
        row = self.run_unit()
        self.assertEqual((row.status, row.confidence), ("review", "LOW"))
        self.assertEqual(self.encode_calls, [])
        self.assertIn(self.gate_note(), row.note)
        self.assertNotIn(NEW, row.note)

    def test_a_forced_conversion_that_fails_keeps_the_failure_note(self):
        self.add_torrent()

        def broken(*_a, **_kw):
            raise RuntimeError("ffmpeg exited 1")

        self.fake_encode = broken
        row = self.run_unit(force=True, manual=True)
        self.assertEqual((row.status, row.note), ("failed", "ffmpeg exited 1"))


class TestAbandonedPinNote(NoteCase):
    """AB-STALE-NOTE-B: the pin-abandoned note uses matching.NOT_AUTO, so Convert anyway drops it too."""

    def abandon_pin(self):
        """A pin that has already failed PIN_GIVE_UP_AFTER - 1 checks: the next check abandons it."""
        self.add_torrent()
        self.state.set_asin_override(KEY, DEAD)
        for _ in range(matching.PIN_GIVE_UP_AFTER - 1):
            self.state.record_pin_failure(KEY)

    def pin_note(self, clause):
        return (f"ASIN {DEAD} you set had no catalog data on {matching.PIN_GIVE_UP_AFTER} checks in a row"
                f" - matched without it{clause}")

    def test_a_forced_conversion_drops_the_claim_from_the_abandoned_pin_note(self):
        self.abandon_pin()
        row = self.run_unit(force=True, manual=True)
        self.assertEqual((row.status, row.confidence), ("converted", "LOW"))
        self.assertEqual(json.loads(row.detail)["match"]["asin_pin_abandoned"], DEAD)
        self.assertEqual(len(self.encode_calls), 1)
        self.assertNotIn(OLD, row.note)
        self.assertIn(NEW, row.note)
        self.assertIn(self.pin_note(", " + NEW), row.note)

    def test_an_abandoned_pin_not_converted_still_says_so(self):
        self.abandon_pin()
        row = self.run_unit()
        self.assertEqual((row.status, row.confidence), ("review", "LOW"))
        self.assertEqual(json.loads(row.detail)["match"]["asin_pin_abandoned"], DEAD)
        self.assertEqual(self.encode_calls, [])
        self.assertIn(OLD, row.note)
        self.assertIn(self.pin_note(matching.NOT_AUTO), row.note)
        self.assertNotIn(NEW, row.note)


if __name__ == "__main__":
    unittest.main()

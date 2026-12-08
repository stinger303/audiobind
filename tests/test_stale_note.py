"""AB-STALE-NOTE: a forced conversion no longer claims it was not converted.

A book graded LOW carries a note ending ", not converted automatically". After Convert anyway the
row is ``converted``, so that clause - and only that clause - becomes ", converted because you
asked". Every other reason in the note stays, and a book that is not converted keeps the clause.
"""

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


class TestForcedConversionNote(PipelineCase):
    def run_unit(self, **kw):
        with (
            mock.patch.object(catalog, "search", return_value=[LONG]),
            mock.patch.object(catalog, "book", return_value={"title": "Project Hail Mary",
                                                              "authors": [{"name": "Andy Weir"}]}),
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


if __name__ == "__main__":
    unittest.main()

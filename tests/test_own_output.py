"""AB-OWN-OUTPUT: a re-check must not replay an already-published book as a collision.

Rows written before the ``wrote``/``wrote_id`` manifest existed record only path/mb/asin. With
the same ASIN, the same file name and a size within max(2 MB, 2 %) of ``mb``, the file is ours.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from audiobind import pipeline
from audiobind.control import CONTROL

ASIN = "B014JWR5I4"
SIZE = 30_000_000  # 30 MB, sparse: large enough that 40 % exceeds the 2 MB floor


class _State:
    def __init__(self, row):
        self.row = row

    def get(self, key):
        return self.row


class OwnOutputTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "David Baldacci" / "Will Robie" / "04 - The Guilty"
        self.folder.mkdir(parents=True)
        self.book = self.folder / "The Guilty.m4b"
        self.book.touch()
        os.truncate(self.book, SIZE)

    def row(self, output):
        detail = {"output": output, "match": {"asin": ASIN}}
        return pipeline.UnitState(path="Baldacci/The Guilty", status="converted", asin=ASIN,
                                  output=str(self.book), detail=json.dumps(detail))

    def legacy(self, **kw):
        output = {"path": str(self.book), "mb": round(SIZE / 1e6, 1), "hours": 11.77,
                  "chapters": 41, "chapters_from": "audnex", "asin": ASIN}
        output.update(kw)
        return output

    def check(self, output, match_asin=ASIN):
        state = _State(self.row(output))
        audit = SimpleNamespace(unit=SimpleNamespace(state_key="Baldacci/The Guilty"),
                                match=SimpleNamespace(asin=match_asin))
        snapshot = pipeline._publication_snapshot(self.book)
        return pipeline._output_collision(state, audit, [self.book], snapshot)

    def test_legacy_row_at_recorded_size_is_ours(self):
        self.assertEqual(self.check(self.legacy()), "")

    def test_legacy_row_with_sidecars_is_ours(self):
        (self.folder / "cover.jpg").write_bytes(b"jpg")
        (self.folder / "metadata.json").write_text("{}")
        self.assertEqual(self.check(self.legacy()), "")

    def test_file_40_percent_larger_still_collides(self):
        os.truncate(self.book, int(SIZE * 1.4))
        self.assertIn("Output collision: The Guilty.m4b", self.check(self.legacy()))

    def test_different_recorded_asin_still_collides(self):
        self.assertIn("Output collision", self.check(self.legacy(asin="B000OTHER1")))

    def test_different_match_asin_still_collides(self):
        self.assertIn("Output collision", self.check(self.legacy(), match_asin="B000OTHER1"))

    def test_recorded_path_names_another_file_still_collides(self):
        other = str(self.folder / "The Guilty (Unabridged).m4b")
        output = self.legacy(path=other)
        state = _State(pipeline.UnitState(
            path="Baldacci/The Guilty", status="converted", asin=ASIN, output=other,
            detail=json.dumps({"output": output, "match": {"asin": ASIN}})))
        audit = SimpleNamespace(unit=SimpleNamespace(state_key="Baldacci/The Guilty"),
                                match=SimpleNamespace(asin=ASIN))
        snapshot = pipeline._publication_snapshot(self.book)
        self.assertIn("Output collision: The Guilty.m4b",
                      pipeline._output_collision(state, audit, [self.book], snapshot))

    def test_manifest_row_with_tampered_file_still_collides(self):
        st = os.lstat(self.book)
        output = self.legacy(wrote=["The Guilty.m4b"],
                             wrote_id={"The Guilty.m4b": [st.st_size, st.st_mtime_ns]})
        self.assertEqual(self.check(output), "")  # untouched: the identity pair matches
        with open(self.book, "r+b") as handle:
            handle.write(b"tampered")
        os.utime(self.book, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
        self.assertIn("Output collision", self.check(output))

    def test_row_without_mb_still_collides(self):
        output = self.legacy()
        del output["mb"]
        self.assertIn("Output collision", self.check(output))


try:
    from test_ingest_pipeline import KEY, PipelineCase
except ImportError:
    from tests.test_ingest_pipeline import KEY, PipelineCase


class NothingWrittenOutcomeTest(PipelineCase):
    """AB-OWN-OUTPUT-2: what a check that wrote nothing records for the row."""

    def test_already_published_book_is_recorded_converted(self):
        self.add_torrent()
        out = self.root / "out" / "Project Hail Mary.m4b"

        def published(audit, log=print, **_kw):
            # convert_unit found every format on disk and proven ours: todo empty, nothing written
            audit.out_path = str(out)
            audit.already_published = True
            return None

        with mock.patch.object(pipeline, "convert_unit", side_effect=published):
            self.scan()
        row = self.state.get(KEY)
        self.assertEqual((row.status, row.output, row.note),
                         ("converted", str(out), "already in your library - Audiobind made this file"))
        self.assertEqual(self.encode_calls, [])

    def test_dry_run_with_nothing_written_stays_ready(self):
        self.add_torrent()
        CONTROL.set_dry_run(True)
        self.scan()
        row = self.state.get(KEY)
        self.assertEqual((row.status, row.note), ("ready", "dry run - nothing written"))
        self.assertEqual(self.encode_calls, [])


if __name__ == "__main__":
    unittest.main()

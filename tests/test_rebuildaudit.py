import json
import shutil
import subprocess
import unittest
import unittest.mock

from audiobind import drift, rebuildaudit
from audiobind.state import UnitState
from tests.test_library_drift import DriftCase

PROBLEMS = (
    "metadata_missing", "metadata_unreadable", "metadata_incomplete",
    "cover_missing", "cover_unreadable", "m4b_missing", "m4b_untagged",
)
# a 1x... PNG header with real, usable dimensions is all the cover reader looks at
COVER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + (500).to_bytes(4, "big") * 2
META = {
    "title": "Good Book", "authors": ["An Author"], "asin": "B000000001",
    "chapters": [{"start": 0, "end": 1, "title": "One", "id": 0}], "duration": 1.0,
}
_m4b_cache = {}


def make_m4b(path, title="Good Book", artist="An Author"):
    """A one-second silent m4b with (or without) title/artist tags; built once per tag set."""
    key = (title, artist)
    if key not in _m4b_cache:
        import tempfile
        from pathlib import Path

        directory = Path(tempfile.mkdtemp(prefix="rebuildaudit-m4b-"))
        target = directory / "b.m4b"
        command = [
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono", "-t", "1",
            "-c:a", "aac", "-b:a", "16k",
        ]
        if title:
            command += ["-metadata", f"title={title}"]
        if artist:
            command += ["-metadata", f"artist={artist}"]
        subprocess.run([*command, "-f", "ipod", str(target)], check=True)
        _m4b_cache[key] = target
    shutil.copyfile(_m4b_cache[key], path)


def tearDownModule():
    for target in {path.parent for path in _m4b_cache.values()}:
        shutil.rmtree(target, ignore_errors=True)
    _m4b_cache.clear()


class RebuildFixture(DriftCase):
    def book(self, name, asin="", meta=META, cover=COVER, tags=("Good Book", "An Author"), m4b=True):
        folder = self.out / name
        folder.mkdir()
        output = folder / "book.m4b"
        if m4b:
            make_m4b(output, *tags)
        if meta is not None:
            text = meta if isinstance(meta, str) else json.dumps(meta)
            (folder / "metadata.json").write_text(text, encoding="utf-8")
        if cover is not None:
            (folder / "cover.jpg").write_bytes(cover)
        self.state.save(UnitState(name, "converted", asin=asin, output=str(output)))

    def problems(self, report, name):
        return next((o["problems"] for o in report["offenders"] if o["path"] == name), [])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class TestRebuildAudit(RebuildFixture):

    def test_ok_book_is_counted_and_not_listed(self):
        self.book("Good", "B000000001")
        report = rebuildaudit.report(self.state)
        self.assertEqual(report["published"], 1)
        self.assertEqual(report["offenders"], [])
        self.assertEqual(report["counts"], {**dict.fromkeys(PROBLEMS, 0), "ok": 1})

    def test_each_problem_fires_on_its_own_mutation(self):
        cases = {
            "metadata_missing": dict(meta=None),
            "metadata_unreadable": dict(meta="{not json"),
            "metadata_incomplete": dict(meta={**META, "title": ""}),
            "cover_missing": dict(cover=None),
            "cover_unreadable": dict(cover=b"junk"),
            "m4b_missing": dict(m4b=False),
            "m4b_untagged": dict(tags=("", "")),
        }
        for problem, mutation in cases.items():
            with self.subTest(problem=problem):
                self.book(problem, **mutation)
                report = rebuildaudit.report(self.state)
                self.assertEqual(self.problems(report, problem), [problem])
        report = rebuildaudit.report(self.state)
        self.assertEqual(report["published"], len(PROBLEMS))
        self.assertEqual(report["counts"], {**dict.fromkeys(PROBLEMS, 1), "ok": 0})

    def test_each_incomplete_field_is_flagged(self):
        variants = [{**META, "title": ""}, {**META, "authors": []}, {**META, "asin": " "},
                    {**META, "chapters": []}]
        for number, meta in enumerate(variants):
            with self.subTest(number=number):
                self.book(f"inc{number}", meta=meta)
                self.assertEqual(self.problems(rebuildaudit.report(self.state), f"inc{number}"),
                                 ["metadata_incomplete"])
        # a JSON list is a different kind of broken: not an object at all
        self.book("list", meta="[1, 2]")
        self.assertEqual(self.problems(rebuildaudit.report(self.state), "list"), ["metadata_unreadable"])

    def test_metadata_without_duration_is_complete(self):
        # Audiobookshelf rewrites metadata.json and drops duration; the book still rebuilds
        self.book("noduration", meta={k: v for k, v in META.items() if k != "duration"})
        report = rebuildaudit.report(self.state)
        self.assertEqual(self.problems(report, "noduration"), [])
        self.assertEqual(report["counts"]["metadata_incomplete"], 0)

    def test_missing_m4b_skips_the_tag_check(self):
        self.book("Gone", m4b=False)
        with unittest.mock.patch("audiobind.rebuildaudit.probe_tags",
                                 side_effect=AssertionError("no m4b, no probe")):
            report = rebuildaudit.report(self.state)
        self.assertEqual(self.problems(report, "Gone"), ["m4b_missing"])

    def test_two_problems_listed_sorted_counts_sum_and_read_only(self):
        self.book("b two", "B000000002", meta=None, cover=None)
        self.book("a good", "B000000001")
        self.book("c tags", tags=("", ""))
        self.state.save(UnitState("Dry run", "ready"))  # not published: not counted
        before = self.snapshot()
        report = rebuildaudit.report(self.state)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(report["published"], 3)
        self.assertEqual([o["path"] for o in report["offenders"]], ["b two", "c tags"])
        two = report["offenders"][0]
        self.assertEqual(two["problems"], ["metadata_missing", "cover_missing"])
        self.assertEqual(two["asin"], "B000000002")
        self.assertEqual(two["folder"], str(self.out / "b two"))
        self.assertNotIn("asin", report["offenders"][1])
        counts = report["counts"]
        self.assertEqual(counts["ok"], 1)
        self.assertEqual(counts["metadata_missing"], 1)
        self.assertEqual(counts["cover_missing"], 1)
        self.assertEqual(counts["m4b_untagged"], 1)
        # a book is either ok or an offender, so those two always sum to the published count
        self.assertEqual(counts["ok"] + len(report["offenders"]), report["published"])
        self.assertEqual(len(drift.published_units(self.state)), report["published"])

    def test_one_probe_per_book(self):
        self.book("A")
        self.book("B")
        with unittest.mock.patch("audiobind.rebuildaudit.probe_tags",
                                 return_value={"title": "t", "artist": "a"}) as probe:
            rebuildaudit.report(self.state)
        self.assertEqual(probe.call_count, 2)

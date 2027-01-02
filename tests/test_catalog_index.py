"""AB-INDEX-RETRIEVAL: the local recording index as evidence only.

Every test builds its own small SQLite index inside a temporary directory (the real file is ~2.2 GB) and
replaces ``catalog_index._request``, so nothing here touches the network or an existing file. The fixture
has the same table and column names as schema_version 14 and two works that share one recording slug
(``jh-2005``), which is the trap the (work_id, recording_id) join exists for.
"""

import contextlib
import dataclasses
import gzip
import hashlib
import io
import json
import os
import shutil
import sqlite3
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from audiobind import catalog, catalog_index, config, matching, pipeline, web
from audiobind.catalog import Product
from audiobind.config import CONFIG

try:
    import test_narrator_match as nm
    from test_watcher_gui_settings import WatcherSettingsCase
except ImportError:
    from tests import test_narrator_match as nm
    from tests.test_watcher_gui_settings import WatcherSettingsCase

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE people (id TEXT PRIMARY KEY, name TEXT);
CREATE TABLE works (id TEXT PRIMARY KEY, title TEXT, language TEXT);
CREATE TABLE work_authors (work_id TEXT, person_id TEXT, ord INTEGER);
CREATE TABLE recordings (work_id TEXT, id TEXT, abridged INTEGER, language TEXT, runtime_min INTEGER,
                         release_date TEXT, publisher TEXT, copyright_year INTEGER,
                         PRIMARY KEY (work_id, id));
CREATE TABLE recording_asins (region TEXT, asin TEXT, work_id TEXT, recording_id TEXT);
CREATE TABLE recording_isbns (work_id TEXT, recording_id TEXT, isbn TEXT);
CREATE TABLE work_isbns (work_id TEXT, isbn TEXT);
CREATE TABLE chapters (work_id TEXT, recording_id TEXT, idx INTEGER, start_ms INTEGER, length_ms INTEGER);
CREATE TABLE series (id TEXT PRIMARY KEY, name TEXT);
CREATE TABLE series_works (series_id TEXT, work_id TEXT, position TEXT);
CREATE TABLE recording_narrators (work_id TEXT, recording_id TEXT, person_id TEXT, ord INTEGER);
CREATE VIRTUAL TABLE search_fts USING fts5(kind UNINDEXED, id UNINDEXED, title, names);
"""

PEOPLE = [("p-child", "Lee Child"), ("p-hays", "Jeff Hays"), ("p-second", "Second Reader"),
          ("p-other", "Ann Other"), ("p-zed", "Zed Zimmer"), ("p-reader3", "Reader Three"),
          ("p-sa", "Series Author"), ("p-dh", "Dick Hill")]
#: (id, title, author person)
WORKS = [("w-kf", "Killing Floor", "p-child"), ("w-dt", "Die Trying", "p-child"),
         ("w-dt2", "Die Trying", "p-other"), ("w-mg", "Moonlight Garden", "p-zed"),
         ("w-ms3", "Rise of the Supers", "p-sa"), ("w-ms1", "Dawn of the Supers", "p-sa")]
#: (work, slug, abridged, minutes, release date, publisher)
RECORDINGS = [
    ("w-kf", "jh-2005", 0, 600, "2005-03-01", "Pub A"),
    ("w-kf", "dh-2010", 1, 300, "2010-01-01", "Pub B"),
    ("w-dt", "jh-2005", 0, 700, "2005-09-01", "Pub A"),  # the same slug as Killing Floor's
    ("w-dt2", "x-2001", 0, 400, "2001-01-01", "Pub C"),
    ("w-mg", "rt-2019", 0, 480, "2019-05-05", "Pub D"),
    ("w-ms3", "a-2020", 0, 900, "2020-02-02", "Pub E"),
    ("w-ms1", "a-2019", 0, 800, "2019-02-02", "Pub E"),
]
ASINS = [("us", "B0KILLFLR1", "w-kf", "jh-2005"), ("uk", "B0KILLFLR2", "w-kf", "jh-2005"),
         ("us", "B0DIETRY01", "w-dt", "jh-2005")]
NARRATORS = [
    ("w-kf", "jh-2005", "p-hays", 0), ("w-kf", "dh-2010", "p-dh", 0), ("w-dt", "jh-2005", "p-hays", 0),
    ("w-dt", "jh-2005", "p-second", 1), ("w-mg", "rt-2019", "p-reader3", 0),
]
#: chapter lengths are MILLISECONDS; 3 x 12,000,000 ms = 600 min
CHAPTERS = {("w-kf", "jh-2005"): 3, ("w-dt", "jh-2005"): 5}


def build_index(path: Path, *, version="14", drop=(), extra_works=()) -> Path:
    """A small, valid index at ``path`` (``drop`` removes tables to make a wrong-schema one)."""
    con = sqlite3.connect(str(path))
    con.executescript(SCHEMA)
    con.execute("INSERT INTO meta VALUES ('schema_version', ?)", (version,))
    con.executemany("INSERT INTO people VALUES (?, ?)", PEOPLE)
    names = dict(PEOPLE)
    for work_id, title, person in [*WORKS, *extra_works]:
        con.execute("INSERT INTO works VALUES (?, ?, 'english')", (work_id, title))
        con.execute("INSERT INTO work_authors VALUES (?, ?, 0)", (work_id, person))
        con.execute("INSERT INTO search_fts VALUES ('work', ?, ?, ?)", (work_id, title, names[person]))
    for work_id, _title, _person in extra_works:
        con.execute("INSERT INTO recordings VALUES (?, 'x-2024', 0, 'english', 100, '2024-01-01', 'Pub X', "
                    "NULL)", (work_id,))
    for work_id, slug, abridged, minutes, released, publisher in RECORDINGS:
        con.execute("INSERT INTO recordings VALUES (?, ?, ?, 'english', ?, ?, ?, NULL)",
                    (work_id, slug, abridged, minutes, released, publisher))
    con.executemany("INSERT INTO recording_asins VALUES (?, ?, ?, ?)", ASINS)
    con.executemany("INSERT INTO recording_narrators VALUES (?, ?, ?, ?)", NARRATORS)
    for (work_id, slug), count in CHAPTERS.items():
        con.executemany("INSERT INTO chapters VALUES (?, ?, ?, ?, 12000000)",
                        [(work_id, slug, i, i * 12_000_000) for i in range(count)])
    con.execute("INSERT INTO recording_isbns VALUES ('w-ms1', 'a-2019', '9781234567897')")
    con.execute("INSERT INTO work_isbns VALUES ('w-mg', '9780000000002')")
    con.execute("INSERT INTO series VALUES ('s-ms', 'Making Supers')")
    con.execute("INSERT INTO search_fts VALUES ('series', 's-ms', 'Making Supers', '')")
    con.executemany("INSERT INTO series_works VALUES ('s-ms', ?, ?)", [("w-ms3", "3"), ("w-ms1", "1")])
    for table in drop:
        con.execute(f"DROP TABLE {table}")
    con.commit()
    con.close()
    return path


def gz_of(path: Path) -> bytes:
    return gzip.compress(path.read_bytes())


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class IndexMixin:
    """A temporary state dir, the setting switched on, and every module-level memory reset."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.state_dir = self.work / "index-state"
        self.state_dir.mkdir()
        for target, name, value in ((CONFIG, "state_dir", self.state_dir), (CONFIG, "index_enabled", "on"),
                                    (CONFIG, "index_url", ""), (CONFIG, "index_max_age_days", 1),
                                    (catalog_index, "_refresh_not_before", 0.0)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        saved_overrides = dict(config._EFFECTIVE)
        config._EFFECTIVE.clear()
        self.addCleanup(lambda: (config._EFFECTIVE.clear(), config._EFFECTIVE.update(saved_overrides)))
        catalog_index.reset()
        catalog_index.set_busy_probe(None)
        self.addCleanup(catalog_index.set_busy_probe, None)
        self.addCleanup(catalog_index.reset)

    def install(self, **kwargs) -> Path:
        catalog_index.index_dir().mkdir(parents=True, exist_ok=True)
        path = build_index(catalog_index.db_path(), **kwargs)
        catalog_index.reset()
        return path

    def off(self):
        patcher = mock.patch.object(CONFIG, "index_enabled", "off")
        patcher.start()
        self.addCleanup(patcher.stop)

    def rungs(self):
        """Patch _rung_rows to record which rungs ran, in order (the real function still runs)."""
        spy = mock.patch.object(catalog_index, "_rung_rows", wraps=catalog_index._rung_rows)
        self.spy = spy.start()
        self.addCleanup(spy.stop)

    def rungs_run(self):
        return [call.args[1] for call in self.spy.call_args_list]

    def dir_files(self):
        return sorted(p.name for p in catalog_index.index_dir().iterdir())


class IndexCase(IndexMixin, unittest.TestCase):
    pass


# ------------------------------------------------------------------------------------ rung order
class TestRungs(IndexCase):
    def setUp(self):
        super().setUp()
        self.install()
        self.rungs()

    def test_an_embedded_asin_answers_alone_and_stops(self):
        found = catalog_index.lookup(title="Die Trying", author="Lee Child", asin="B0KILLFLR1")
        self.assertEqual(self.rungs_run(), ["asin"])
        self.assertEqual([(c["work_id"], c["recording_id"], c["rung"]) for c in found],
                         [("w-kf", "jh-2005", "asin")])

    def test_an_embedded_isbn_is_the_second_identity_rung(self):
        found = catalog_index.lookup(asin="978-1-234-56789-7")
        self.assertEqual(self.rungs_run(), ["isbn"])
        self.assertEqual([(c["work_id"], c["rung"]) for c in found], [("w-ms1", "isbn")])

    def test_a_print_isbn_names_the_work_and_is_narrowed_by_runtime(self):
        found = catalog_index.lookup(asin="9780000000002", runtime_min=480)
        self.assertEqual([(c["work_id"], c["rung"]) for c in found], [("w-mg", "isbn")])
        self.assertEqual(catalog_index.lookup(asin="9780000000002", runtime_min=60), [])

    def test_title_and_author_stop_before_title_alone(self):
        found = catalog_index.lookup(title="Die Trying", author="Lee Child")
        self.assertEqual(self.rungs_run(), ["title_author"])
        self.assertEqual({c["work_id"] for c in found}, {"w-dt"}, "the other Die Trying is title evidence")

    def test_title_alone_finds_both_when_no_author_is_known(self):
        found = catalog_index.lookup(title="Die Trying")
        self.assertEqual(self.rungs_run(), ["title"])
        self.assertEqual({c["work_id"] for c in found}, {"w-dt", "w-dt2"})

    def test_a_wrong_author_falls_through_to_title_alone(self):
        found = catalog_index.lookup(title="Moonlight Garden", author="Nobody Known")
        self.assertEqual(self.rungs_run(), ["title_author", "title"])
        self.assertEqual([(c["work_id"], c["rung"]) for c in found], [("w-mg", "title")])

    def test_series_and_position_is_the_last_rung(self):
        found = catalog_index.lookup(series="Making Supers", position=3)
        self.assertEqual(self.rungs_run(), ["series_position"])
        self.assertEqual([(c["work_id"], c["rung"]) for c in found], [("w-ms3", "series_position")])

    def test_every_rung_is_tried_in_order_until_one_yields(self):
        found = catalog_index.lookup(title="Nonexistent Volume", author="Lee Child", series="Making Supers",
                                     position="03", asin="B0ZZZZZZZZ")
        self.assertEqual(self.rungs_run(), ["asin", "title_author", "title", "series_position"])
        self.assertEqual([c["work_id"] for c in found], ["w-ms3"])

    def test_nothing_anywhere_is_an_empty_list(self):
        self.assertEqual(catalog_index.lookup(title="Zzyzx Qwerty", author="Nobody"), [])
        self.assertEqual(catalog_index.lookup(), [])
        self.assertEqual(catalog_index.lookup(title="The"), [], "filler alone would match half the index")

    def test_the_candidate_carries_its_evidence(self):
        found = catalog_index.lookup(title="Killing Floor", author="Lee Child", runtime_min=600)
        self.assertEqual(len(found), 1)
        c = found[0]
        self.assertEqual(
            (c["work_id"], c["recording_id"], c["asin"], c["title"], c["runtime_min"], c["abridged"],
             c["language"], c["narrators"], c["publisher"], c["release_year"], c["chapter_count"], c["rung"],
             c["runtime_delta_pct"]),
            ("w-kf", "jh-2005", "B0KILLFLR1", "Killing Floor", 600, False, "english", ["Jeff Hays"], "Pub A",
             2005, 3, "title_author", 0.0))

    def test_the_limit_is_honoured_and_unabridged_comes_first(self):
        found = catalog_index.lookup(title="Killing Floor", limit=1)
        self.assertEqual([(c["recording_id"], c["abridged"]) for c in found], [("jh-2005", False)])
        both = catalog_index.lookup(title="Killing Floor")
        self.assertEqual([c["recording_id"] for c in both], ["jh-2005", "dh-2010"])


# --------------------------------------------------------------------------- minutes vs seconds
class TestUnits(IndexCase):
    def setUp(self):
        super().setUp()
        self.install()

    def test_minutes_match_and_the_same_length_in_seconds_or_ms_finds_nothing(self):
        ask = dict(title="Killing Floor", author="Lee Child")
        exact = catalog_index.lookup(runtime_min=600, **ask)
        self.assertEqual([c["recording_id"] for c in exact], ["jh-2005"])
        self.assertEqual(catalog_index.lookup(runtime_min=600 * 60, **ask), [], "seconds")
        self.assertEqual(catalog_index.lookup(runtime_min=600 * 60_000, **ask), [], "milliseconds")

    def test_the_window_is_two_percent_and_the_delta_is_signed(self):
        ask = dict(title="Killing Floor", author="Lee Child")
        inside = catalog_index.lookup(runtime_min=612, **ask)
        self.assertEqual([(c["recording_id"], c["runtime_delta_pct"]) for c in inside], [("jh-2005", 2.0)])
        self.assertEqual(catalog_index.lookup(runtime_min=620, **ask), [])
        self.assertEqual(catalog_index.lookup(runtime_min=588, **ask)[0]["runtime_delta_pct"], -2.0)

    def test_an_unknown_length_filters_nothing_and_reports_no_delta(self):
        found = catalog_index.lookup(title="Killing Floor", author="Lee Child")
        self.assertEqual(len(found), 2)
        self.assertTrue(all(c["runtime_delta_pct"] is None for c in found))


# ------------------------------------------------------------------------------------------ the join
class TestKeyIsThePair(IndexCase):
    def setUp(self):
        super().setUp()
        self.install()

    def test_the_fixture_has_the_trap(self):
        con = sqlite3.connect(str(catalog_index.db_path()))
        self.addCleanup(con.close)
        naive = con.execute("SELECT COUNT(*) FROM chapters c JOIN recordings r ON r.id = c.recording_id "
                            "WHERE r.id = 'jh-2005' AND r.work_id = 'w-kf'").fetchone()[0]
        self.assertEqual(naive, 8, "a join on the slug alone mixes the two books' chapters (3 + 5)")

    def test_chapters_asins_and_narrators_stay_with_their_own_work(self):
        kf = catalog_index.lookup(asin="B0KILLFLR1")[0]
        dt = catalog_index.lookup(asin="B0DIETRY01")[0]
        keys = ("work_id", "recording_id", "chapter_count", "asin", "narrators")
        self.assertEqual(tuple(kf[k] for k in keys), ("w-kf", "jh-2005", 3, "B0KILLFLR1", ["Jeff Hays"]))
        self.assertEqual(tuple(dt[k] for k in keys),
                         ("w-dt", "jh-2005", 5, "B0DIETRY01", ["Jeff Hays", "Second Reader"]))
        self.assertEqual(kf["recording_id"], dt["recording_id"], "one slug, two works")

    def test_a_title_lookup_does_not_borrow_the_other_works_asin(self):
        found = catalog_index.lookup(title="Die Trying", author="Lee Child")
        self.assertEqual([(c["work_id"], c["asin"], c["chapter_count"]) for c in found],
                         [("w-dt", "B0DIETRY01", 5)])
        # Die Trying by someone else has the slug-less recording and no ASIN at all
        other = [c for c in catalog_index.lookup(title="Die Trying") if c["work_id"] == "w-dt2"][0]
        self.assertEqual((other["asin"], other["chapter_count"], other["narrators"]), ("", 0, []))

    def test_the_us_asin_is_the_one_reported(self):
        self.assertEqual(catalog_index.lookup(asin="B0KILLFLR2")[0]["asin"], "B0KILLFLR1")


# -------------------------------------------------------------------------------------- unavailable
class TestUnavailable(IndexCase):
    def one_line(self, cm):
        return [r for r in cm.records if r.name == "audiobind" and "catalog index" in r.getMessage()]

    def check(self, expect_in_line):
        with self.assertLogs("audiobind", level="WARNING") as logged:
            first = catalog_index.lookup(title="Killing Floor", author="Lee Child")
            again = catalog_index.lookup(title="Killing Floor", author="Lee Child")
            third = catalog_index.lookup(asin="B0KILLFLR1")
        self.assertEqual((first, again, third), ([], [], []))
        lines = self.one_line(logged)
        self.assertEqual(len(lines), 1, [r.getMessage() for r in lines])
        self.assertIn(expect_in_line, lines[0].getMessage())
        self.assertIn(expect_in_line, catalog_index.status()["unavailable"], "the Settings page can say why")

    def test_an_absent_file(self):
        self.check("no index file")

    def test_a_corrupt_file(self):
        catalog_index.index_dir().mkdir(parents=True)
        catalog_index.db_path().write_bytes(b"this is not a database " * 400)
        self.check("file is not a database")

    def test_a_truncated_file(self):
        self.install()
        data = catalog_index.db_path().read_bytes()
        catalog_index.db_path().write_bytes(data[:len(data) // 3])
        catalog_index.reset()
        with self.assertLogs("audiobind", level="WARNING"):
            self.assertEqual(catalog_index.lookup(title="Killing Floor"), [])

    def test_a_missing_table(self):
        self.install(drop=("chapters",))
        self.check("chapters is missing")

    def test_a_missing_search_table(self):
        self.install(drop=("search_fts",))
        self.check("search_fts is missing")

    def test_an_old_schema_version(self):
        self.install(version="3")
        self.check("schema_version 3")

    def test_a_missing_column(self):
        catalog_index.index_dir().mkdir(parents=True)
        con = sqlite3.connect(str(catalog_index.db_path()))
        con.executescript(SCHEMA.replace("runtime_min INTEGER,", ""))
        con.execute("INSERT INTO meta VALUES ('schema_version', '14')")
        con.commit()
        con.close()
        self.check("no column runtime_min")

    def test_a_query_that_fails_later_is_unavailable_not_an_error(self):
        self.install()
        self.assertEqual(len(catalog_index.lookup(asin="B0KILLFLR1")), 1)
        with self.assertLogs("audiobind", level="WARNING") as logged:
            damaged = sqlite3.DatabaseError("malformed")
            with mock.patch.object(catalog_index, "_rung_rows", side_effect=damaged):
                self.assertEqual(catalog_index.lookup(asin="B0KILLFLR1"), [])
            self.assertEqual(catalog_index.lookup(asin="B0KILLFLR1"), [], "cached as unavailable")
        self.assertEqual(len(self.one_line(logged)), 1)

    def test_the_file_is_opened_read_only(self):
        self.install()
        catalog_index.lookup(asin="B0KILLFLR1")
        con = catalog_index._connection()
        with self.assertRaises(sqlite3.OperationalError):
            con.execute("DELETE FROM works")

    def test_a_repaired_file_is_picked_up_after_a_reset(self):
        with self.assertLogs("audiobind", level="WARNING"):
            self.assertEqual(catalog_index.lookup(asin="B0KILLFLR1"), [])
        self.install()  # reset() inside, as a refresh does
        self.assertEqual(len(catalog_index.lookup(asin="B0KILLFLR1")), 1)


# ---------------------------------------------------------------------------------- refresh / fetch
class FakeNet:
    """Stands in for ``catalog_index._request``: the releases list, the checksum file and the asset."""

    def __init__(self, gz: bytes, digest: str | None = None, size: int | None = None, tag="data-v1"):
        self.gz, self.digest, self.tag = gz, digest or sha(gz), tag
        self.size = len(gz) if size is None else size
        self.calls: list[str] = []

    def __call__(self, url, accept="*/*"):
        self.calls.append(url)
        if url == catalog_index.DEFAULT_RELEASES_API:
            asset = "https://example.invalid/dl/meta.sqlite.gz"
            body = json.dumps([{"tag_name": self.tag, "draft": False, "assets": [
                {"name": "meta.sqlite.gz", "size": self.size, "browser_download_url": asset},
                {"name": "meta.sqlite.gz.sha256", "size": 81,
                 "browser_download_url": asset + ".sha256"}]}]).encode()
        elif url.endswith(".sha256"):
            body = f"{self.digest}  meta.sqlite.gz\n".encode()
        elif url.endswith(".gz"):
            body = self.gz
        else:
            raise AssertionError(f"unexpected address {url}")
        response = io.BytesIO(body)
        response.headers = {"Content-Length": str(len(body))}
        return response

    def downloaded(self):
        return any(url.endswith("meta.sqlite.gz") for url in self.calls)


KEPT_WITH_PREVIOUS = ["current.json", "meta.sqlite", "meta.sqlite.gz", "meta.sqlite.gz.prev"]


class _Crash(BaseException):
    """The process stopping mid-installation: nothing in the module gets to handle it."""


class TestRefresh(IndexCase):
    def setUp(self):
        super().setUp()
        self.src = build_index(self.work / "src1.sqlite")
        self.gz1 = gz_of(self.src)
        self.src2 = build_index(self.work / "src2.sqlite", extra_works=[("w-new", "Brand New Book", "p-zed")])
        self.gz2 = gz_of(self.src2)

    def run_refresh(self, net, **kwargs):
        with mock.patch.object(catalog_index, "_request", side_effect=net):
            return catalog_index.refresh(**kwargs)

    def test_a_first_download_verifies_unpacks_and_works(self):
        net = FakeNet(self.gz1)
        result = self.run_refresh(net, force=True)
        self.assertEqual((result["ok"], result["outcome"]), (True, "downloaded"), result)
        self.assertIn("downloaded", result["message"])
        self.assertEqual(self.dir_files(), ["current.json", "meta.sqlite", "meta.sqlite.gz"])
        self.assertEqual(catalog_index.db_path().read_bytes(), self.src.read_bytes())
        self.assertEqual(catalog_index.validate(catalog_index.db_path()), "")
        self.assertEqual(catalog_index.lookup(asin="B0KILLFLR1")[0]["work_id"], "w-kf")
        self.assertEqual(catalog_index.progress()["outcome"], "downloaded")
        self.assertFalse(catalog_index.progress()["active"])

    def test_a_second_release_keeps_exactly_one_previous_compressed_copy(self):
        self.run_refresh(FakeNet(self.gz1, tag="one"), force=True)
        self.run_refresh(FakeNet(self.gz2, tag="two"), force=True)
        self.assertEqual(self.dir_files(), KEPT_WITH_PREVIOUS)
        self.assertEqual((catalog_index.index_dir() / "meta.sqlite.gz.prev").read_bytes(), self.gz1)
        self.assertEqual((catalog_index.index_dir() / "meta.sqlite.gz").read_bytes(), self.gz2)
        self.assertEqual(catalog_index.lookup(title="Brand New Book")[0]["work_id"], "w-new")
        gz3 = gz_of(build_index(self.work / "src3.sqlite", extra_works=[("w-newer", "Newest Book", "p-zed")]))
        self.run_refresh(FakeNet(gz3, tag="three"), force=True)
        self.assertEqual(self.dir_files(), KEPT_WITH_PREVIOUS)
        self.assertEqual((catalog_index.index_dir() / "meta.sqlite.gz.prev").read_bytes(), self.gz2)

    def test_a_checksum_mismatch_keeps_the_old_copy(self):
        self.run_refresh(FakeNet(self.gz1), force=True)
        before = {name: (catalog_index.index_dir() / name).read_bytes() for name in self.dir_files()}
        net = FakeNet(self.gz2, digest=sha(b"something else"))
        with self.assertLogs("audiobind", level="WARNING") as logged:
            result = self.run_refresh(net, force=True)
        self.assertEqual((result["ok"], result["outcome"]), (False, "failed"))
        self.assertIn("checksum", result["message"])
        self.assertTrue(net.downloaded(), "it was fetched, then judged")
        after = {name: (catalog_index.index_dir() / name).read_bytes() for name in self.dir_files()}
        self.assertEqual(after, before, "live file, compressed copy and record untouched; no .part, no .tmp")
        self.assertEqual(sum("checksum" in r.getMessage() for r in logged.records), 1)
        self.assertEqual(len(catalog_index.lookup(asin="B0KILLFLR1")), 1)
        self.assertEqual(catalog_index.lookup(title="Brand New Book"), [])

    def test_a_checksum_mismatch_on_a_first_download_leaves_no_file(self):
        result = self.run_refresh(FakeNet(self.gz1, digest="0" * 64), force=True)
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual(self.dir_files(), [])
        self.assertFalse(catalog_index.db_path().exists())

    def test_a_failed_refresh_waits_before_the_next_automatic_try(self):
        self.run_refresh(FakeNet(self.gz1, digest="0" * 64), force=True)
        net = FakeNet(self.gz1)
        result = self.run_refresh(net)
        self.assertEqual(result["outcome"], "skipped")
        self.assertEqual(net.calls, [])

    def test_a_download_that_is_not_gzip_is_refused_and_the_old_copy_kept(self):
        self.run_refresh(FakeNet(self.gz1), force=True)
        junk = b"not gzip at all" * 100
        with self.assertLogs("audiobind", level="WARNING"):
            result = self.run_refresh(FakeNet(junk), force=True)
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual(self.dir_files(), ["current.json", "meta.sqlite", "meta.sqlite.gz"])
        self.assertEqual(len(catalog_index.lookup(asin="B0KILLFLR1")), 1)

    def test_a_download_with_the_wrong_schema_is_refused_and_the_old_copy_kept(self):
        self.run_refresh(FakeNet(self.gz1), force=True)
        bad = gz_of(build_index(self.work / "bad.sqlite", drop=("chapters",)))
        with self.assertLogs("audiobind", level="WARNING"):
            result = self.run_refresh(FakeNet(bad), force=True)
        self.assertEqual(result["outcome"], "failed")
        self.assertIn("chapters", result["message"])
        self.assertEqual(self.dir_files(), ["current.json", "meta.sqlite", "meta.sqlite.gz"])
        self.assertEqual(catalog_index.db_path().read_bytes(), self.src.read_bytes())

    def test_an_asset_over_the_cap_is_refused_with_one_log_line_and_no_exception(self):
        net = FakeNet(self.gz1, size=catalog_index.MAX_ASSET_BYTES + 1)
        with self.assertLogs("audiobind", level="WARNING") as logged:
            result = self.run_refresh(net, force=True)
        self.assertEqual((result["ok"], result["outcome"]), (False, "failed"))
        self.assertIn("cap", result["message"])
        self.assertFalse(net.downloaded())
        self.assertEqual(len(logged.records), 1)
        self.assertEqual(self.dir_files(), [])

    def test_a_body_that_outgrows_the_cap_while_streaming_is_cut_off(self):
        net = FakeNet(self.gz1)
        with mock.patch.object(catalog_index, "MAX_ASSET_BYTES", len(self.gz1) - 1):
            with self.assertLogs("audiobind", level="WARNING"):
                result = self.run_refresh(net, force=True)
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual(self.dir_files(), [])

    def test_the_same_release_is_already_current(self):
        self.run_refresh(FakeNet(self.gz1), force=True)
        net = FakeNet(self.gz1)
        result = self.run_refresh(net, force=True)
        self.assertEqual((result["ok"], result["outcome"]), (True, "current"))
        self.assertIn("already current", result["message"])
        self.assertFalse(net.downloaded())

    def test_a_damaged_live_file_of_the_same_release_is_fetched_again(self):
        """2026-12-30-matching-10: the record's checksum still matches upstream, but the live file was
        truncated; "Update index now" reinstalls it instead of reporting it current."""
        self.run_refresh(FakeNet(self.gz1, tag="one"), force=True)
        self.run_refresh(FakeNet(self.gz2, tag="two"), force=True)
        data = catalog_index.db_path().read_bytes()
        catalog_index.db_path().write_bytes(data[:len(data) // 3])
        catalog_index.reset()
        with self.assertLogs("audiobind", level="WARNING"):
            self.assertEqual(catalog_index.lookup(title="Brand New Book"), [])
        net = FakeNet(self.gz2, tag="two")
        with self.assertLogs("audiobind", level="WARNING") as logged:
            result = self.run_refresh(net, force=True)
        self.assertEqual((result["ok"], result["outcome"]), (True, "downloaded"), result)
        self.assertTrue(net.downloaded())
        self.assertTrue(any("not usable" in r.getMessage() for r in logged.records))
        self.assertEqual(catalog_index.db_path().read_bytes(), self.src2.read_bytes())
        self.assertEqual(catalog_index.lookup(title="Brand New Book")[0]["work_id"], "w-new")
        # the rollback copy is still the release before, not a second copy of this one
        self.assertEqual(self.dir_files(), KEPT_WITH_PREVIOUS)
        self.assertEqual((catalog_index.index_dir() / "meta.sqlite.gz.prev").read_bytes(), self.gz1)
        self.assertEqual(catalog_index._read_current()["prev"]["sha256"], sha(self.gz1))
        self.assertEqual(catalog_index.rollback()["outcome"], "downloaded")
        self.assertEqual(catalog_index.db_path().read_bytes(), self.src.read_bytes())

    def test_a_damaged_first_release_is_fetched_again_with_no_rollback_copy_made(self):
        self.run_refresh(FakeNet(self.gz1), force=True)
        catalog_index.db_path().write_bytes(b"not a database " * 300)
        catalog_index.reset()
        with self.assertLogs("audiobind", level="WARNING"):
            result = self.run_refresh(FakeNet(self.gz1), force=True)
        self.assertEqual(result["outcome"], "downloaded", result)
        self.assertEqual(self.dir_files(), ["current.json", "meta.sqlite", "meta.sqlite.gz"])
        self.assertIsNone(catalog_index._read_current()["prev"])
        self.assertEqual(len(catalog_index.lookup(asin="B0KILLFLR1")), 1)

    def test_at_most_one_check_per_max_age(self):
        self.run_refresh(FakeNet(self.gz1), force=True)
        net = FakeNet(self.gz2)
        self.assertEqual(self.run_refresh(net)["outcome"], "skipped")
        self.assertEqual(net.calls, [], "no request at all inside the interval")
        record = catalog_index._read_current()
        catalog_index._write_current({**record, "checked_at": time.time() - 2 * 86400})
        self.assertEqual(self.run_refresh(net)["outcome"], "downloaded")
        with mock.patch.object(CONFIG, "index_max_age_days", 7):
            two_days_ago = time.time() - 2 * 86400
            catalog_index._write_current({**catalog_index._read_current(), "checked_at": two_days_ago})
            net2 = FakeNet(self.gz1)
            self.assertEqual(self.run_refresh(net2)["outcome"], "skipped", "inside a 7-day interval")

    def test_never_while_a_run_or_the_queue_is_busy(self):
        catalog_index.set_busy_probe(lambda: "a book is converting")
        net = FakeNet(self.gz1)
        result = self.run_refresh(net, force=True)
        self.assertEqual((result["ok"], result["outcome"]), (False, "skipped"))
        self.assertIn("a book is converting", result["message"])
        self.assertEqual(net.calls, [])
        self.assertFalse(catalog_index.index_dir().exists(), "not even the directory")

    def test_a_probe_that_raises_counts_as_busy(self):
        def broken():
            raise RuntimeError("nope")

        catalog_index.set_busy_probe(broken)
        net = FakeNet(self.gz1)
        self.assertEqual(self.run_refresh(net, force=True)["outcome"], "skipped")
        self.assertEqual(net.calls, [])

    def test_a_run_that_starts_during_the_download_stops_before_unpacking(self):
        states = iter(["", "a book is converting"])
        catalog_index.set_busy_probe(lambda: next(states, "a book is converting"))
        result = self.run_refresh(FakeNet(self.gz1), force=True)
        self.assertEqual(result["outcome"], "skipped")
        self.assertIn("not unpacked", result["message"])
        self.assertFalse(catalog_index.db_path().exists())
        self.assertEqual(self.dir_files(), [], "the verified download was dropped, not left half-installed")

    def test_the_network_failing_is_a_result_not_an_exception(self):
        with mock.patch.object(catalog_index, "_request", side_effect=OSError("unreachable")):
            with self.assertLogs("audiobind", level="WARNING") as logged:
                result = catalog_index.refresh(force=True)
        self.assertEqual((result["ok"], result["outcome"]), (False, "failed"))
        self.assertEqual(len(logged.records), 1)

    def test_rollback_goes_back_one_release_and_is_not_fetched_again(self):
        self.run_refresh(FakeNet(self.gz1, tag="one"), force=True)
        self.run_refresh(FakeNet(self.gz2, tag="two"), force=True)
        result = catalog_index.rollback()
        self.assertEqual(result["outcome"], "downloaded", result)
        self.assertEqual(catalog_index.db_path().read_bytes(), self.src.read_bytes())
        self.assertEqual(self.dir_files(), ["current.json", "meta.sqlite", "meta.sqlite.gz"])
        net = FakeNet(self.gz2, tag="two")
        again = self.run_refresh(net, force=True)
        self.assertEqual(again["outcome"], "current")
        self.assertFalse(net.downloaded())

    def assert_consistent(self, release_srcs):
        """The live file, both compressed copies and the record describe the same releases, and a rollback
        from here is accepted (2026-12-23-matching-11)."""
        index = catalog_index.index_dir()
        record = catalog_index._read_current()
        live_gz = (index / "meta.sqlite.gz").read_bytes()
        self.assertEqual(record.get("sha256"), sha(live_gz), "the record names the live compressed copy")
        self.assertEqual(catalog_index.db_path().read_bytes(), gzip.decompress(live_gz),
                         "the live file was unpacked from the copy the record names")
        prev = record.get("prev") or {}
        if (index / "meta.sqlite.gz.prev").exists() and prev.get("sha256"):
            self.assertEqual(prev["sha256"], sha((index / "meta.sqlite.gz.prev").read_bytes()),
                             "the previous copy matches the checksum recorded for it")
        self.assertFalse(any(n in self.dir_files() for n in ("install.json", "meta.sqlite.tmp",
                                                             "meta.sqlite.gz.part")))
        return release_srcs[record["sha256"]]

    def interrupted(self, action, k, *, after, exc):
        """Run ``action`` with its k-th os.replace interrupted (before or after the rename is made).
        Returns True when the k-th rename was reached."""
        real, seen = os.replace, [0]

        def replace(src, dst, *args, **kwargs):
            seen[0] += 1
            if seen[0] == k:
                if after:
                    real(src, dst, *args, **kwargs)
                raise exc("interrupted")
            return real(src, dst, *args, **kwargs)

        with mock.patch("os.replace", side_effect=replace):
            try:
                action()
            except _Crash:
                pass
        catalog_index.reset()  # a restart: nothing held over in memory
        return seen[0] >= k

    @contextlib.contextmanager
    def fresh_state(self):
        """An empty index directory; the sweep's warnings are expected, so they are captured, not shown."""
        shutil.rmtree(catalog_index.index_dir(), ignore_errors=True)
        catalog_index.reset()
        with self.assertLogs("audiobind", level="DEBUG"):
            catalog_index.log.debug("sweep step")
            yield

    def test_an_installation_interrupted_at_any_step_is_finished_and_rollback_still_works(self):
        gz3 = gz_of(build_index(self.work / "src3.sqlite", extra_works=[("w-newer", "Newest Book", "p-zed")]))
        srcs = {sha(self.gz1): "one", sha(self.gz2): "two", sha(gz3): "three"}
        for exc in (_Crash, OSError):
            for after in (False, True):
                for k in range(1, 40):
                    with self.subTest(exc=exc.__name__, after=after, k=k), self.fresh_state():
                        self.run_refresh(FakeNet(self.gz1, tag="one"), force=True)
                        self.run_refresh(FakeNet(self.gz2, tag="two"), force=True)
                        reached = self.interrupted(
                            lambda: self.run_refresh(FakeNet(gz3, tag="three"), force=True), k,
                            after=after, exc=exc)
                        # the next attempt (the daemon's, after a restart) finds the directory as it was left
                        self.run_refresh(FakeNet(gz3, tag="three"), force=True)
                        self.assertEqual(self.assert_consistent(srcs), "three")
                        result = catalog_index.rollback()
                        self.assertEqual(result["outcome"], "downloaded", result)
                        self.assertEqual(self.assert_consistent(srcs), "two")
                    if not reached:
                        break
                self.assertLess(k, 39, "the sweep reached a run with no interruption")

    def test_a_rollback_interrupted_at_any_step_is_finished_and_not_reported_current(self):
        srcs = {sha(self.gz1): "one", sha(self.gz2): "two"}
        for exc in (_Crash, OSError):
            for after in (False, True):
                for k in range(1, 40):
                    with self.subTest(exc=exc.__name__, after=after, k=k), self.fresh_state():
                        self.run_refresh(FakeNet(self.gz1, tag="one"), force=True)
                        self.run_refresh(FakeNet(self.gz2, tag="two"), force=True)
                        reached = self.interrupted(catalog_index.rollback, k, after=after, exc=exc)
                        # the same release is offered again: it must not be called current unless it is live
                        self.run_refresh(FakeNet(self.gz2, tag="two"), force=True)
                        live = self.assert_consistent(srcs)
                        if live == "one":
                            self.assertEqual(catalog_index._read_current().get("skip_sha"), sha(self.gz2))
                        else:  # the rollback never began: it can still be made
                            self.assertEqual(catalog_index.rollback()["outcome"], "downloaded")
                            self.assertEqual(self.assert_consistent(srcs), "one")
                    if not reached:
                        break
                self.assertLess(k, 39, "the sweep reached a run with no interruption")

    def test_an_unreadable_journal_is_dropped_with_the_record_and_never_guessed_at(self):
        self.run_refresh(FakeNet(self.gz1, tag="one"), force=True)
        catalog_index._journal_path().write_text('{"moves": [["../../etc/passwd", "meta.sqlite"]], '
                                                 '"record": {}, "done": 0}')
        net = FakeNet(self.gz1, tag="one")
        with self.assertLogs("audiobind", level="WARNING") as logged:
            result = self.run_refresh(net, force=True)
        self.assertTrue(any("journal" in r.getMessage() for r in logged.records))
        self.assertEqual(result["outcome"], "downloaded", "the record was cleared, so it is fetched afresh")
        self.assertTrue(net.downloaded())
        self.assertEqual(self.dir_files(), KEPT_WITH_PREVIOUS)
        self.assertIsNone(catalog_index._read_current().get("prev"), "no previous copy is vouched for")
        self.assertEqual(catalog_index.rollback()["outcome"], "failed")

    def test_a_custom_asset_address_reads_its_checksum_beside_it(self):
        with mock.patch.object(CONFIG, "index_url", "https://mirror.invalid/x/meta.sqlite.gz"):
            net = FakeNet(self.gz1)
            result = self.run_refresh(net, force=True)
        self.assertEqual(result["outcome"], "downloaded", result)
        self.assertEqual(net.calls, ["https://mirror.invalid/x/meta.sqlite.gz.sha256",
                                     "https://mirror.invalid/x/meta.sqlite.gz"])

    def test_an_address_that_is_not_http_is_refused_before_a_request(self):
        with self.assertRaises(ValueError):
            catalog_index._request("file:///etc/passwd")
        with self.assertRaises(ValueError):
            catalog_index._request("ftp://example.invalid/meta.sqlite.gz")

    def test_plain_http_is_refused_before_a_request(self):
        """audiobind-F08: the checksum travels with the asset, so plain http lets a man in the middle
        swap both. Refused even when the address was saved as a setting before the startup check."""
        with mock.patch.object(catalog_index._opener, "open") as opened:
            with self.assertRaises(ValueError):
                catalog_index._request("http://mirror.invalid/x/meta.sqlite.gz")
        opened.assert_not_called()
        with mock.patch.object(CONFIG, "index_url", "http://mirror.invalid/x/meta.sqlite.gz"), \
                mock.patch.object(catalog_index._opener, "open") as opened:
            result = catalog_index.refresh(force=True)
        self.assertEqual(result["outcome"], "failed", result)
        self.assertIn("https://", result["message"])
        opened.assert_not_called()

    def test_a_redirect_to_plain_http_is_refused(self):
        handler = catalog_index._HttpsOnlyRedirects()
        req = urllib.request.Request("https://github.invalid/dl/meta.sqlite.gz")
        with self.assertRaises(urllib.error.HTTPError) as refused:
            handler.redirect_request(req, None, 302, "Found", {}, "http://cdn.invalid/meta.sqlite.gz")
        refused.exception.close()
        self.assertIsNotNone(
            handler.redirect_request(req, None, 302, "Found", {}, "https://cdn.invalid/meta.sqlite.gz"))

    def test_a_prerelease_is_skipped_for_the_newest_full_release(self):
        """audiobind-F08: the releases list is newest first; a prerelease above the stable release is
        the publisher's test build and is never what gets installed."""
        stable = "https://example.invalid/stable/meta.sqlite.gz"
        test_build = "https://example.invalid/pre/meta.sqlite.gz"

        def release(tag, url, **flags):
            return {"tag_name": tag, **flags, "assets": [
                {"name": "meta.sqlite.gz", "size": 10, "browser_download_url": url},
                {"name": "meta.sqlite.gz.sha256", "size": 81, "browser_download_url": url + ".sha256"}]}

        listing = json.dumps([release("data-v3-rc", test_build, prerelease=True, draft=False),
                              release("data-v2-draft", test_build, draft=True),
                              release("data-v1", stable, prerelease=False, draft=False)]).encode()
        with mock.patch.object(catalog_index, "_read_small", return_value=listing):
            src = catalog_index._resolve_source()
        self.assertEqual((src["gz_url"], src["tag"]), (stable, "data-v1"))
        only_pre = json.dumps([release("data-v3-rc", test_build, prerelease=True)]).encode()
        with mock.patch.object(catalog_index, "_read_small", return_value=only_pre):
            with self.assertRaises(ValueError):
                catalog_index._resolve_source()


# ------------------------------------------------------------------------------- the switch is off
class TestOff(IndexCase):
    def setUp(self):
        super().setUp()
        self.off()

    def test_nothing_downloads_and_no_file_or_directory_is_made(self):
        net = FakeNet(b"x")
        with mock.patch.object(catalog_index, "_request", side_effect=net):
            for result in (catalog_index.refresh(), catalog_index.refresh(force=True)):
                self.assertEqual((result["ok"], result["outcome"]), (False, "skipped"))
            self.assertFalse(catalog_index.start_refresh(force=True))
            self.assertFalse(catalog_index.maybe_refresh())
        self.assertEqual(net.calls, [])
        self.assertEqual(os.listdir(self.state_dir), [])
        self.assertEqual(catalog_index.status()["state"], "off")

    def test_no_candidates_even_when_a_file_is_sitting_there(self):
        self.install()
        self.assertEqual(catalog_index.lookup(asin="B0KILLFLR1"), [])
        self.assertEqual(catalog_index.lookup(title="Killing Floor", author="Lee Child"), [])
        self.assertIsNone(catalog_index._conn, "the file is not even opened")

    def test_no_match_line_even_for_a_row_recorded_while_it_was_on(self):
        data = {"match": {"index_candidates": [{"title": "Killing Floor", "runtime_min": 600,
                                                "narrators": ["Jeff Hays"], "asin": "B0KILLFLR1"}]}}
        self.assertEqual(web.index_line(data), "")
        with mock.patch.object(CONFIG, "index_enabled", "on"):
            line = web.index_line(data)
        self.assertIn("unverified", line)
        self.assertIn("Killing Floor", line)
        self.assertIn("10 h 00 min", line)
        self.assertIn("Jeff Hays", line)


class TestMatchLine(IndexCase):
    def test_a_row_with_no_candidates_has_no_line(self):
        with mock.patch.object(CONFIG, "index_enabled", "on"):
            for data in (None, {}, {"match": {}}, {"match": {"index_candidates": []}},
                         {"match": {"index_candidates": ["x"]}}):
                self.assertEqual(web.index_line(data), "", data)

    def test_the_line_names_best_candidate_runtime_narrators_and_says_unverified(self):
        found = catalog_index.lookup(title="Die Trying", author="Lee Child") if self.install() else []
        line = web.index_line({"match": {"index_candidates": found + [{"title": "Other"}]}})
        self.assertEqual(line.count("<p "), 1, "one line")
        for text in ("Die Trying", "11 h 40 min", "Jeff Hays; Second Reader", "unverified", "B0DIETRY01",
                     "1 other candidate"):
            self.assertIn(text, line)
        self.assertIn("Not used to grade or convert", line)

    def test_a_hostile_title_is_escaped(self):
        hostile = {"title": "<script>x</script>", "narrators": ["<b>"]}
        line = web.index_line({"match": {"index_candidates": [hostile]}})
        self.assertNotIn("<script>", line)
        self.assertNotIn("<b>;", line)


# ------------------------------------------------------------------------------- pipeline wiring
LOW_UNIT_TITLE = "Moonlight Garden"
LOW_UNIT_AUTHOR = "Zed Zimmer"
UNRELATED = Product("B0UNRELATE", "A Completely Different Story", authors=["Someone Else"], narrators=["N N"],
                    hours=3.0, language="english")


class PipelineIndexCase(IndexMixin, nm.PipelineCase):
    """audit_unit on a real folder; the index is on but NOT installed unless the test calls ``install()``."""

    def unit_for(self, title, author):
        path = self.root / author / title
        path.mkdir(parents=True, exist_ok=True)
        if not (path / "01.mp3").exists():
            (path / "01.mp3").touch()
        found = [u for u in nm.discover_units(self.root, []) if u.title_guess == title]
        self.assertEqual(len(found), 1)
        return found[0]


def _audit_low(case, hours=8.0, asin=""):
    """An audit of a unit the matcher cannot place (review at LOW/NONE). ``case`` is a PipelineIndexCase."""
    unit = case.unit_for(LOW_UNIT_TITLE, LOW_UNIT_AUTHOR)
    return case.audit(unit, [UNRELATED], hours=hours)


class TestHook(PipelineIndexCase):
    def setUp(self):
        super().setUp()
        self.install()

    def test_the_pipeline_asks_in_minutes(self):
        with mock.patch.object(catalog_index, "lookup", return_value=[]) as lookup:
            audit = _audit_low(self, hours=10.0)
        self.assertEqual(audit.hours, 10.0)
        self.assertEqual(lookup.call_count, 1)
        self.assertEqual(lookup.call_args.kwargs["runtime_min"], 600.0, "10 h is 600 min, not 36000 s")

    def test_an_unresolved_unit_is_looked_up_and_the_candidates_are_stored(self):
        audit = _audit_low(self, hours=8.0)
        self.assertEqual(audit.action, "review")
        self.assertNotIn(audit.confidence, ("HIGH", "MEDIUM"))
        self.assertEqual([c["work_id"] for c in audit.index_candidates], ["w-mg"])
        self.assertLessEqual(len(audit.index_candidates), 5)
        row, detail = self.detail(audit)
        self.assertEqual([c["asin"] for c in detail["match"]["index_candidates"]], [""])
        self.assertEqual(detail["match"]["index_candidates"][0]["narrators"], ["Reader Three"])

    def test_a_unit_publishing_at_high_is_not_looked_up(self):
        unit = nm.PipelineCase.folder(self, "Killing Floor")
        with mock.patch.object(catalog_index, "lookup") as lookup:
            audit = self.audit(unit, [nm.A])
        self.assertEqual((audit.confidence, audit.action), ("HIGH", "convert"), audit.notes)
        lookup.assert_not_called()
        self.assertEqual(audit.index_candidates, [])
        self.assertNotIn("index_candidates", self.detail(audit)[1]["match"])

    def test_a_pinned_unit_is_not_looked_up(self):
        unit = self.unit_for(LOW_UNIT_TITLE, LOW_UNIT_AUTHOR)
        with mock.patch.object(catalog_index, "lookup") as lookup, \
                mock.patch.object(catalog, "book", return_value={}):
            with self._enter(self.patches([UNRELATED])):
                audit = pipeline.audit_unit(unit, asin_override="B0KILLFLR1")
        lookup.assert_not_called()
        self.assertEqual(audit.index_candidates, [])

    def test_a_held_high_is_looked_up(self):
        """HIGH that the narrator check holds (never published) still counts as unresolved."""
        unit = nm.PipelineCase.folder(self, "Killing Floor (Read by Dick Hill)")
        with mock.patch.object(catalog_index, "lookup", return_value=[]) as lookup:
            audit = self.audit(unit, [nm.A])
        self.assertNotIn(audit.action, pipeline._PUBLISH_ACTIONS,
                         (audit.confidence, audit.action, audit.notes))
        self.assertEqual(lookup.call_count, 1)

    def test_a_medium_below_the_auto_tier_is_looked_up_and_one_above_is_not(self):
        audit = pipeline.Audit(unit=mock.Mock(), action="convert", confidence="MEDIUM")
        with mock.patch.object(config, "_EFFECTIVE", {"auto_convert": "HIGH"}):
            self.assertTrue(pipeline._index_asked(audit, ""))
        with mock.patch.object(config, "_EFFECTIVE", {"auto_convert": "MEDIUM"}):
            self.assertFalse(pipeline._index_asked(audit, ""))
        self.assertFalse(pipeline._index_asked(dataclasses.replace(audit, confidence="HIGH"), ""))
        pinned = dataclasses.replace(audit, action="review", confidence="LOW")
        self.assertFalse(pipeline._index_asked(pinned, "B0X"))

    def test_a_lookup_that_raises_never_fails_the_audit(self):
        with mock.patch.object(catalog_index, "lookup", side_effect=RuntimeError("boom")):
            with self.assertLogs("audiobind", level="ERROR"):
                audit = _audit_low(self)
        self.assertEqual((audit.action, audit.index_candidates), ("review", []))

    def test_a_series_and_number_folder_is_not_searched_as_a_title(self):
        unit = self.unit_for(LOW_UNIT_TITLE, LOW_UNIT_AUTHOR)
        unit.title_guess, unit.series_guess = "Book 3", "Making Supers"
        with mock.patch.object(catalog_index, "lookup", return_value=[]) as lookup:
            self.audit(unit, [UNRELATED])
        self.assertIsNone(lookup.call_args.kwargs["title"])
        self.assertEqual(lookup.call_args.kwargs["series"], "Making Supers")

    def test_it_is_asked_after_the_action_is_chosen_and_the_matcher_never_sees_it(self):
        import inspect
        source = inspect.getsource(pipeline.audit_unit)
        self.assertGreater(source.index("_index_evidence"), source.index("audit.action = choose_action"))
        self.assertEqual(source.count("index_candidates"), 1, "written once, read nowhere in audit_unit")
        matcher = inspect.getsource(matching)
        self.assertNotIn("catalog_index", matcher)
        self.assertNotIn("index_candidates", matcher)


# ----------------------------------------------------- the regression guard: nothing else moves
class TestNothingElseMoves(PipelineIndexCase):
    def setUp(self):
        super().setUp()
        self.install()

    """A review-at-LOW unit, audited and recorded with the index off and on: the decision and every detail
    key outside ``match.index_candidates`` are byte-identical."""

    def snapshot(self, enabled: bool):
        from audiobind.state import State
        with mock.patch.object(CONFIG, "index_enabled", "on" if enabled else "off"):
            catalog_index.reset()
            unit = self.unit_for(LOW_UNIT_TITLE, LOW_UNIT_AUTHOR)
            audit = self.audit(unit, [UNRELATED], hours=8.0)
            row, detail = self.detail(audit)
            state = State(self.work / f"cfg-{enabled}")
            self.addCleanup(state.close)
            converts = []
            extra = [mock.patch.object(pipeline, "convert_unit",
                                       side_effect=lambda a, **k: converts.append(a) or None)]
            with self._enter(self.patches([UNRELATED], 8.0) + extra):
                pipeline.process_unit(state, unit, log=lambda *_: None)
            return audit, row, detail, state.get(unit.state_key), converts

    def test_the_decision_and_the_detail_are_byte_identical(self):
        off_audit, off_row, off_detail, off_state, off_converts = self.snapshot(False)
        on_audit, on_row, on_detail, on_state, on_converts = self.snapshot(True)
        self.assertEqual(off_audit.action, "review")
        self.assertEqual(off_audit.index_candidates, [])
        self.assertEqual([c["work_id"] for c in on_audit.index_candidates], ["w-mg"], "the index did answer")
        # the audit's decision, note by note
        for field in ("action", "confidence", "notes", "hours", "output_path", "name_source"):
            if hasattr(off_audit, field):
                self.assertEqual(getattr(on_audit, field), getattr(off_audit, field), field)
        self.assertEqual((on_audit.match.asin, on_audit.match.score, on_audit.match.confidence),
                         (off_audit.match.asin, off_audit.match.score, off_audit.match.confidence))
        # the stored detail: one key more, then byte-identical
        added = on_detail["match"].pop("index_candidates")
        self.assertTrue(added)
        self.assertNotIn("index_candidates", off_detail["match"])
        self.assertEqual(json.dumps(on_detail), json.dumps(off_detail))
        self.assertEqual(json.dumps(on_detail, sort_keys=True), json.dumps(off_detail, sort_keys=True))
        # the row the queue sees, field by field except the detail blob and clocks
        for field in dataclasses.fields(off_row):
            if field.name in ("detail", "updated", "updated_at", "last_seen", "checked_at", "mtime"):
                continue
            self.assertEqual(getattr(on_row, field.name), getattr(off_row, field.name), field.name)
        # and what process_unit stored and did
        self.assertEqual(len(on_converts), len(off_converts))
        self.assertEqual(on_state.status, off_state.status)
        on_stored, off_stored = json.loads(on_state.detail), json.loads(off_state.detail)
        self.assertTrue(on_stored["match"].pop("index_candidates"))
        self.assertEqual(json.dumps(on_stored, sort_keys=True), json.dumps(off_stored, sort_keys=True))

    def test_a_unit_the_index_has_nothing_for_stores_no_key_at_all(self):
        unit = self.unit_for("Zzyzx Qwerty", "Nobody Known")
        audit = self.audit(unit, [UNRELATED], hours=8.0)
        self.assertEqual(audit.index_candidates, [])
        self.assertNotIn("index_candidates", self.detail(audit)[1]["match"])


class TestOffPipeline(PipelineIndexCase):
    def test_the_audit_does_not_ask_and_nothing_is_created(self):
        self.off()
        with mock.patch.object(catalog_index, "lookup") as lookup:
            audit = _audit_low(self)
        lookup.assert_not_called()
        self.assertEqual(audit.index_candidates, [])
        self.assertEqual(os.listdir(self.state_dir), [])
        self.assertNotIn("index_candidates", self.detail(audit)[1]["match"])


# ------------------------------------------------------------------------------------- settings
class TestConfigValues(unittest.TestCase):
    def test_enabled(self):
        self.assertEqual([config._index_enabled(v) for v in ("", "off", "OFF", "0", "on", "ON", "true", "1")],
                         ["off", "off", "off", "off", "on", "on", "on", "on"])
        with self.assertRaises(RuntimeError):
            config._index_enabled("maybe")

    def test_max_age_days(self):
        self.assertEqual((config._index_max_age_days(""), config._index_max_age_days("1"),
                          config._index_max_age_days("30")), (1, 1, 30))
        for bad in ("0", "31", "-1", "x", "1.5"):
            with self.assertRaises(RuntimeError, msg=bad):
                config._index_max_age_days(bad)

    def test_url(self):
        self.assertEqual(config._index_url(""), "")
        self.assertEqual(config._index_url(" https://example.invalid/a/meta.sqlite.gz "),
                         "https://example.invalid/a/meta.sqlite.gz")
        for bad in ("ftp://x", "example.invalid/x", "https://a b", "https://x\ny", "https://" + "a" * 600,
                    "http://example.invalid/a/meta.sqlite.gz", "HTTP://example.invalid/releases"):
            with self.assertRaises(RuntimeError, msg=bad):
                config._index_url(bad)

    def test_plumbing(self):
        for key in config.INDEX_SETTING_KEYS:
            self.assertIn(key, config.SETTING_KEYS)
            self.assertIn(key, config.SETTING_MAP)
            self.assertIn(key, config.SETTING_TYPES)
            self.assertNotIn(key, config.GENERAL_SETTING_KEYS, "never wiped by Reset to defaults")
        self.assertEqual(config.SETTING_CHOICES["index_enabled"], ("off", "on"))
        self.assertEqual(config.SETTING_BOUNDS["index_max_age_days"], (1, 30))
        self.assertIn("index_max_age_days", config.FIXED_BOUNDS)

    def test_defaults(self):
        fresh = config.Config.from_env() if hasattr(config.Config, "from_env") else config.Config()
        self.assertEqual((fresh.index_enabled, fresh.index_url, fresh.index_max_age_days), ("off", "", 1))


class TestSettingsPage(IndexMixin, WatcherSettingsCase):
    def test_the_enhanced_matching_group(self):
        page = self.page()
        library = page[page.index('id="ab-tab-library"'):page.index('id="ab-tab-watcher"')]
        self.assertIn('<div class="ab-acct-title">Enhanced matching</div>', library)
        self.assertIn("CC0", library)
        self.assertIn("570 MB", library)
        self.assertIn('id="ab-idx-update"', library)
        self.assertIn("Update index now", library)

    def test_saving_the_switch_and_the_interval(self):
        self.assertEqual(self.save({"settings": {"index_enabled": "on", "index_max_age_days": 7}})[0], 200)
        self.assertEqual(config.setting_effective("index_enabled"), "on")
        self.assertEqual(config.setting_effective("index_max_age_days"), 7)
        self.assertTrue(catalog_index.enabled())
        self.assertEqual(catalog_index.max_age_days(), 7)
        self.assertEqual(os.listdir(self.state_dir), [], "saving the switch downloads nothing")

    def test_bad_values_are_refused(self):
        for settings in ({"index_enabled": "maybe"}, {"index_url": "ftp://example.invalid/x"},
                         {"index_max_age_days": "soon"}):
            status, body, _ = self.save({"settings": settings})
            self.assertEqual(status, 400, settings)
            self.assertTrue(body["error"], settings)

    def test_the_interval_is_a_politeness_limit_pulled_back_into_one_to_thirty(self):
        """Like the Watcher's limits (FIXED_BOUNDS): an out-of-range number is saved as the nearest allowed
        value and the answer says so; it is never stored raw."""
        for asked, saved in ((0, 1), (-5, 1), (31, 30), (9999, 30), (14, 14)):
            status, body, _ = self.save({"settings": {"index_max_age_days": asked}})
            self.assertEqual(status, 200, asked)
            self.assertEqual(config.setting_effective("index_max_age_days"), saved, asked)
            if saved != asked:
                self.assertEqual(body["clamped"]["index_max_age_days"]["saved"], saved)
                self.assertIn("1-30", body["clamped"]["index_max_age_days"]["message"])
            else:
                self.assertNotIn("clamped", body)

    def test_update_index_now_is_refused_while_off(self):
        self.off()
        with mock.patch.object(catalog_index, "start_refresh") as start:
            status, _h, body = self.call("/api/index/refresh", {})
        self.assertEqual(status, 409)
        self.assertIn("Turn Enhanced matching on", json.loads(body)["message"])
        start.assert_not_called()

    def test_update_index_now_is_refused_while_busy_and_starts_one_refresh_otherwise(self):
        self.assertEqual(self.save({"settings": {"index_enabled": "on"}})[0], 200)
        with mock.patch.object(catalog_index, "start_refresh", return_value=True) as start, \
                mock.patch.object(web, "index_busy_reason", return_value="a book is converting"):
            status, _h, body = self.call("/api/index/refresh", {})
            self.assertEqual(status, 409)
            self.assertIn("a book is converting", json.loads(body)["message"])
            start.assert_not_called()
        with mock.patch.object(catalog_index, "start_refresh", return_value=True) as start, \
                mock.patch.object(web, "index_busy_reason", return_value=""):
            status, _h, body = self.call("/api/index/refresh", {})
            self.assertEqual((status, json.loads(body)["started"]), (200, True))
            start.assert_called_once_with(force=True)

    def test_update_index_now_is_post_only_and_progress_is_readable(self):
        status, headers, _ = self.call("/api/index/refresh", method="GET")
        self.assertEqual((status, headers.get("Allow")), (405, "POST"))
        self.off()
        status, _h, body = self.call("/api/index/status", method="GET")
        data = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual((data["state"], data["progress"]["active"]), ("off", False))
        self.assertIn("Off", data["line"])

    def test_the_busy_reason_names_what_is_running(self):
        self.assertEqual(web.index_busy_reason(), "")
        running = mock.PropertyMock(return_value=True)
        with mock.patch.object(type(web.CONTROL), "running", running):
            self.assertEqual(web.index_busy_reason(), "a book is converting")


if __name__ == "__main__":
    unittest.main()

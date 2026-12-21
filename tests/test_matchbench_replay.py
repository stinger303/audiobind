"""``python -m tests.matchbench replay``: the owner's decisions replayed through the current matcher.

The fixture is a tiny on-disk SQLite state DB (``--db`` takes a path, so ``:memory:`` is no use) whose
``units`` rows are real corpus rows written back in the shape the app stores them. Which row plays
which part is read off the bench's own run, so these tests do not hard-code today's baseline:

* ``same``       a row the matcher converts unseen, pinned to the ASIN it picks
* ``wrong_auto`` that row again, pinned to some other ASIN
* ``ambiguous``  a row the matcher holds or reviews
* ``unknown``    a folder no frozen search answers
"""

import contextlib
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import unittest

from tests.matchbench import bench, replay
from tests.matchbench.__main__ import main

OTHER_ASIN = "B0NOTTHEPIN"
UNSEEN = "Nobody Wrote This/A Book No Frozen Search Has Heard Of"

SCHEMA = """CREATE TABLE units (
    path TEXT PRIMARY KEY, status TEXT NOT NULL, confidence TEXT, asin TEXT, hours REAL, files INTEGER,
    detail TEXT DEFAULT '', asin_override TEXT DEFAULT ''{pin_source})"""


def _plain(row: dict) -> bool:
    """A corpus row that survives the DB round trip unchanged: a library folder with nothing hand-set."""
    return (row["shape"] == "folder" and row["source"] == "library" and not row["name"]
            and not row["tag_title"] and not row["tag_author"])


def _make_db(path: str, units: list[dict], pin_source_column: bool = True) -> None:
    if os.path.exists(path):
        os.remove(path)
    db = sqlite3.connect(path)
    db.execute(SCHEMA.format(pin_source=", pin_source TEXT DEFAULT ''" if pin_source_column else ""))
    for u in units:
        source = {"files": int(u.get("files") or 1), "parts": int(u.get("parts") or 1)}
        detail = json.dumps({"source": source})
        db.execute("INSERT INTO units (path, status, confidence, asin, hours, files, detail, asin_override) "
                   "VALUES (?,?,?,?,?,?,?,?)",
                   (u["key"], u.get("status", "review"), u.get("db_tier", ""), u.get("db_asin", ""),
                    float(u.get("hours") or 0), int(u.get("files") or 1), detail, u.get("pin", "")))
        if pin_source_column and u.get("pin_source"):
            db.execute("UPDATE units SET pin_source = ? WHERE path = ?", (u["pin_source"], u["key"]))
    db.commit()
    db.close()


def _sha(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


class ReplayCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run, _ = bench.run_bench()
        rows = {r["key"]: r for r in bench.read_csv(bench.CORPUS)}
        plain = [o for o in run.corpus if _plain(rows[o.key]) and not o.error and not o.skipped]
        converts = [o for o in plain if o.decision in ("convert", "remux") and o.pick]
        holds = [o for o in plain if o.decision in ("hold", "review") and o.pick]
        if not converts or not holds:
            raise unittest.SkipTest("the corpus has no plain convert row and no plain hold/review row")
        cls.convert, cls.hold = converts[0], holds[0]
        cls.rows = rows

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.db = os.path.join(self.dir, "state.db")

    def unit(self, outcome, **extra) -> dict:
        return {**self.rows[outcome.key], **extra}

    def replayed(self, units: list[dict], **kwargs) -> dict[str, replay.Replayed]:
        _make_db(self.db, units, **kwargs)
        return {r.key: r for r in replay.replay(self.db)}

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["replay", "--db", self.db, *argv])
        return code, out.getvalue(), err.getvalue()


class TestClassification(ReplayCase):
    def test_same_when_the_matcher_would_convert_the_owners_asin(self):
        got = self.replayed([self.unit(self.convert, pin=self.convert.pick)])[self.convert.key]
        self.assertEqual(got.status, replay.SAME)
        self.assertEqual((got.pick, got.owner_asin), (self.convert.pick, self.convert.pick))
        self.assertIn(got.decision, ("convert", "remux"))

    def test_wrong_auto_when_the_matcher_would_convert_a_different_asin(self):
        got = self.replayed([self.unit(self.convert, pin=OTHER_ASIN)])[self.convert.key]
        self.assertEqual(got.status, replay.WRONG_AUTO)
        self.assertEqual((got.pick, got.owner_asin), (self.convert.pick, OTHER_ASIN))
        self.assertIn(self.convert.pick, got.reason)

    def test_the_pin_does_not_steer_the_matcher(self):
        a = self.replayed([self.unit(self.convert, pin=self.convert.pick)])[self.convert.key]
        b = self.replayed([self.unit(self.convert, pin=OTHER_ASIN)])[self.convert.key]
        self.assertEqual((a.pick, a.tier, a.decision), (b.pick, b.tier, b.decision))

    def test_ambiguous_when_the_matcher_no_longer_converts_unseen(self):
        for pin in (self.hold.pick, OTHER_ASIN):  # leaning to the owner's edition is still not an auto pick
            with self.subTest(pin=pin):
                got = self.replayed([self.unit(self.hold, pin=pin)])[self.hold.key]
                self.assertEqual(got.status, replay.AMBIGUOUS)
                self.assertIn(got.decision, ("hold", "review"))
                self.assertIn("would not convert unseen", got.reason)

    def test_unknown_when_a_lookup_is_missing_from_the_frozen_cache(self):
        unit = {"key": UNSEEN, "files": 5, "hours": 9.5, "pin": "B0ASINNOTHERE"}
        got = self.replayed([unit])[UNSEEN]
        self.assertEqual(got.status, replay.UNKNOWN)
        self.assertIn("missing from the frozen cache", got.reason)
        self.assertEqual((got.pick, got.tier, got.decision), ("", "", ""))  # no judgement is claimed

    def test_unknown_when_a_row_cannot_be_rebuilt(self):
        # an ingest key the scanner would never name back to itself
        got = self.replayed([{"key": "[ingest]/", "files": 1, "hours": 1.0, "pin": "B0ASINNOTHERE"}])
        (only,) = got.values()
        self.assertEqual(only.status, replay.UNKNOWN)
        self.assertIn("row cannot be rebuilt", only.reason)

    def test_a_matcher_that_raises_is_unknown_and_does_not_hide_the_other_rows(self):
        from unittest import mock

        real = bench.evaluate_row

        def boom(row, label, frozen=None):
            if row["key"] == self.hold.key:
                raise ValueError("boom")
            return real(row, label, frozen)

        units = [self.unit(self.hold, pin=OTHER_ASIN), self.unit(self.convert, pin=self.convert.pick)]
        _make_db(self.db, units)
        with mock.patch.object(bench, "evaluate_row", boom):
            got = {r.key: r for r in replay.replay(self.db)}
        self.assertEqual(got[self.hold.key].status, replay.UNKNOWN)
        self.assertIn("ValueError: boom", got[self.hold.key].reason)
        self.assertEqual(got[self.convert.key].status, replay.SAME)

    def test_only_units_with_a_non_empty_asin_override_are_replayed(self):
        units = [self.unit(self.convert, pin=self.convert.pick), self.unit(self.hold, pin=""),
                 {"key": UNSEEN, "pin": "   "}]
        self.assertEqual(list(self.replayed(units)), [self.convert.key])

    def test_the_pin_source_is_reported_and_an_old_db_without_the_column_still_replays(self):
        marked = self.replayed([self.unit(self.convert, pin=self.convert.pick, pin_source="download")])
        self.assertEqual(marked[self.convert.key].pin_source, "download")
        os.remove(self.db)
        old = self.replayed([self.unit(self.convert, pin=self.convert.pick)], pin_source_column=False)
        self.assertEqual(old[self.convert.key].pin_source, "")
        self.assertEqual(old[self.convert.key].status, replay.SAME)


class TestCli(ReplayCase):
    def test_exit_1_on_a_wrong_auto(self):
        _make_db(self.db, [self.unit(self.convert, pin=OTHER_ASIN), self.unit(self.hold, pin=self.hold.pick)])
        code, out, _ = self.cli()
        self.assertEqual(code, 1)
        self.assertIn("WRONG_AUTO (1)", out)
        self.assertIn("REPLAY: FAIL, 1 wrong_auto", out)

    def test_exit_0_when_every_row_is_same_ambiguous_or_unknown(self):
        _make_db(self.db, [self.unit(self.convert, pin=self.convert.pick),
                           self.unit(self.hold, pin=OTHER_ASIN),
                           {"key": UNSEEN, "files": 3, "hours": 4.0, "pin": "B0ASINNOTHERE"}])
        code, out, _ = self.cli()
        self.assertEqual(code, 0)
        self.assertIn("1 same", out.splitlines()[0])
        self.assertIn("AMBIGUOUS (1)", out)
        self.assertIn("UNKNOWN (1)", out)
        self.assertIn("REPLAY: ok", out)

    def test_same_rows_print_only_with_all(self):
        _make_db(self.db, [self.unit(self.convert, pin=self.convert.pick),
                           self.unit(self.hold, pin=OTHER_ASIN)])
        _, quiet, _ = self.cli()
        _, full, _ = self.cli("--all")
        self.assertNotIn(self.convert.key, quiet)
        self.assertIn(self.hold.key, quiet)
        self.assertIn(self.convert.key, full)
        self.assertIn("SAME (1)", full)

    def test_json_is_a_list_of_the_non_same_rows_worst_first(self):
        _make_db(self.db, [self.unit(self.convert, pin=self.convert.pick),
                           self.unit(self.hold, pin=OTHER_ASIN),
                           {"key": UNSEEN, "files": 3, "hours": 4.0, "pin": "B0ASINNOTHERE"}])
        code, out, _ = self.cli("--json")
        rows = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual([r["status"] for r in rows], [replay.AMBIGUOUS, replay.UNKNOWN])
        fields = {"key", "status", "owner_asin", "pick", "tier", "decision", "reason", "pin_source"}
        self.assertLessEqual(fields, set(rows[0]))
        _, every, _ = self.cli("--json", "--all")
        self.assertEqual(len(json.loads(every)), 3)

    def test_a_database_that_cannot_be_opened_is_exit_2_not_a_verdict(self):
        self.db = os.path.join(self.dir, "missing.db")
        code, out, err = self.cli()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot read", err)
        self.assertFalse(os.path.exists(self.db))


class TestReadOnly(ReplayCase):
    def test_the_connection_refuses_every_write(self):
        _make_db(self.db, [self.unit(self.convert, pin=self.convert.pick)])
        db = replay.open_readonly(self.db)
        self.addCleanup(db.close)
        for sql in ("INSERT INTO units (path, status) VALUES ('x', 'y')",
                    "UPDATE units SET asin_override = ''", "DELETE FROM units", "CREATE TABLE t (a)"):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.OperationalError):
                db.execute(sql)

    def test_replaying_leaves_the_database_and_its_directory_untouched(self):
        _make_db(self.db, [self.unit(self.convert, pin=OTHER_ASIN), self.unit(self.hold, pin=OTHER_ASIN)])
        before = (_sha(self.db), os.stat(self.db).st_mtime_ns, sorted(os.listdir(self.dir)))
        self.assertEqual(self.cli()[0], 1)
        self.assertEqual(self.cli("--json", "--all")[0], 1)
        self.assertEqual((_sha(self.db), os.stat(self.db).st_mtime_ns, sorted(os.listdir(self.dir))), before)

    def test_a_wal_database_is_read_and_its_file_is_not_written(self):
        # SQLite leaves empty -wal/-shm sidecars beside a WAL database even when it is opened read-only
        # (they are not the DB, and the live one is WAL: point --db at a copy). The DB file is what counts.
        _make_db(self.db, [self.unit(self.convert, pin=OTHER_ASIN)])
        db = sqlite3.connect(self.db)
        db.execute("PRAGMA journal_mode = WAL")
        db.close()
        before = _sha(self.db)
        self.assertEqual(self.cli()[0], 1)
        self.assertEqual(_sha(self.db), before)
        self.assertEqual(set(os.listdir(self.dir)) - {"state.db-wal", "state.db-shm"}, {"state.db"})

    def test_the_path_is_escaped_so_a_question_mark_or_hash_in_it_is_not_a_uri_option(self):
        odd = os.path.join(self.dir, "state?mode=rwc#x.db")
        _make_db(odd, [self.unit(self.convert, pin=self.convert.pick)])
        self.db = odd
        self.assertEqual(self.cli()[0], 0)


if __name__ == "__main__":
    unittest.main()

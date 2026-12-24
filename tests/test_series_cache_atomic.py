"""2026-12-23-matching-10: a series cache refresh is all-or-nothing.

The connection is autocommit, so without a transaction an interruption between the listing
upsert, the allowlist rewrite and the revision bump persists a new listing with a partial cover
allowlist and an unchanged series_rev. The whole replacement must commit together or not at all.
"""

import pathlib
import shutil
import tempfile
import unittest

from audiobind.state import State


class _Interrupted(Exception):
    pass


class _FailAllowlistInsert:
    """Delegates to the real connection, but dies when the new allowlist rows are written."""

    def __init__(self, real):
        self._real = real

    def executemany(self, sql, rows):
        if "INSERT INTO series_asins" in sql:
            raise _Interrupted("interrupted mid-refresh")
        return self._real.executemany(sql, rows)

    def __getattr__(self, name):
        return getattr(self._real, name)


class SeriesCacheRefreshIsAtomic(unittest.TestCase):
    KEY = "jack reacher|lee child"

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state = State(pathlib.Path(self.tmp))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.addCleanup(self.state.connection.close)
        self.state.series_cache_put(self.KEY, True, {"title": "old"}, [("B0OLD00001", "https://img/old.jpg")])
        self.rev = self.state.series_rev()

    def test_interrupted_refresh_leaves_the_previous_listing_whole(self):
        real = self.state.connection
        self.state.connection = _FailAllowlistInsert(real)
        try:
            with self.assertRaises(_Interrupted):
                self.state.series_cache_put(self.KEY, True, {"title": "new"},
                                            [("B0NEW00001", "https://img/new.jpg")])
        finally:
            self.state.connection = real

        cached = self.state.series_cache_all()[self.KEY]
        self.assertEqual(cached["payload"], {"title": "old"}, "new listing persisted without its allowlist")
        self.assertEqual(self.state.series_image("B0OLD00001"), "https://img/old.jpg",
                         "previous cover allowlist was deleted by a refresh that never finished")
        self.assertIsNone(self.state.series_image("B0NEW00001"))
        self.assertEqual(self.state.series_rev(), self.rev)
        self.assertFalse(real.in_transaction, "transaction left open after the interruption")

    def test_completed_refresh_replaces_listing_allowlist_and_rev_together(self):
        self.state.series_cache_put(self.KEY, True, {"title": "new"}, [("B0NEW00001", "https://img/new.jpg")])
        self.assertEqual(self.state.series_cache_all()[self.KEY]["payload"], {"title": "new"})
        self.assertIsNone(self.state.series_image("B0OLD00001"))
        self.assertEqual(self.state.series_image("B0NEW00001"), "https://img/new.jpg")
        self.assertEqual(self.state.series_rev(), self.rev + 1)
        self.assertFalse(self.state.connection.in_transaction)


if __name__ == "__main__":
    unittest.main()

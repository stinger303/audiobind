"""AUDIT-TOP5-1 (P7): a render walks nothing, a delete warning at most one walk, the executor always live."""

from unittest import mock

from audiobind import units, web
from audiobind.state import UnitState
from tests.live import LiveServerCase


class RenderWalksTheLibraryOnce(LiveServerCase):
    BOOKS = ("Author/One", "Author/Two", "Author/Three", "Other/Four")

    def setUp(self):
        super().setUp()
        # legacy rows: no recorded source ownership, so every delete wording inventories the folder
        for rel in self.BOOKS:
            folder = self.lib / rel
            folder.mkdir(parents=True)
            (folder / "01.mp3").write_bytes(b"audio")
            self.state.save(UnitState(path=rel, status="review"))
        real = units.discover_units
        self.walks = 0

        def counting(*args, **kwargs):
            self.walks += 1
            return real(*args, **kwargs)

        patcher = mock.patch.object(units, "discover_units", side_effect=counting)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_page_of_legacy_rows_costs_no_walk(self):
        # P7: the delete wording is not built while a page renders, so a page walks nothing at all
        web.render(self.state)
        self.assertEqual(self.walks, 0, f"{self.walks} library walks for one render")

    def test_opening_one_delete_costs_at_most_one_walk(self):
        for rel in self.BOOKS:
            before = self.walks
            # the wording is unchanged: every row still names its own folder's contents
            self.assertIn(f"will delete everything in {rel}: 1 file, under 1 MB.",
                          web.delete_preflight(self.state, rel)["summary"])
            self.assertLessEqual(self.walks - before, 1, f"{self.walks - before} walks for one preflight")

    def test_the_delete_executor_is_not_cached(self):
        web.render(self.state)
        before = self.walks
        status, body = self.post({"action": "delete", "path": "Author/One", "confirm": True})
        self.assertEqual(status, 200, body)
        self.assertGreater(self.walks, before, "the delete executor reused a render's library walk")
        self.assertFalse((self.lib / "Author" / "One").exists())

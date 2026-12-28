"""2026-12-25-ux-7: a re-check that ends in a hold says why it is still held, on the Match tab.

Before this fix the re-check banner called every hold except a narrator conflict "still not a runtime
match", so a book held for a missing disc (a hold made before any catalog lookup) showed "Disc or
part missing" on Match and an edition-length banner on Overview. The banner now comes from
advice.short_reason, the same reason the row and the explanation use. For a book that opens on Match
it renders on Match, beside the explanation.
"""

import json
import pathlib
import re
import tempfile
import unittest

from audiobind import web
from audiobind.state import State, UnitState

PATH = "Brandon Sanderson/Oathbringer"


def held(note, reopen=True, hours=40.0, catalog_hours=55.0, status="held"):
    detail = {
        "reopen": reopen,
        "action": "hold",
        "hours": hours,
        "match": {"asin": "B0OATHBRNG", "title": "Oathbringer", "authors": ["Brandon Sanderson"],
                  "narrators": [], "hours": catalog_hours, "confidence": "HIGH", "image": "",
                  "asin_pin_failed": ""},
        "source": {"parts": 4, "files": 4, "mb": 900, "hours": hours, "codecs": [], "channels": []},
        "output": None,
    }
    return UnitState(path=PATH, status=status, confidence="HIGH", asin="B0OATHBRNG", note=note,
                     detail=json.dumps(detail))


def panels(section: str) -> dict:
    """tab key -> that tab panel's HTML (panels are siblings, so each runs to the next one)."""
    panel = re.compile(r'<div class="ab-bw-panel"[^>]*id="ab-bwp-\d+-(\w+)"')
    starts = [(m.start(), m.group(1)) for m in panel.finditer(section)]
    out = {}
    for i, (pos, key) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(section)
        out[key] = section[pos:end]
    return out


class RecheckBannerReason(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def section(self, unit):
        self.state.save(unit)
        return web.render_detail(self.state, self.state.get(unit.path))

    def test_a_missing_disc_is_not_called_a_runtime_mismatch(self):
        page = self.section(held("incomplete book: part 3 of 4 is missing"))
        self.assertNotIn("still not a runtime match", page)
        self.assertNotIn("disagrees with the catalog runtime", page)
        self.assertIn("Re-checked &mdash; a disc or part is still missing.", page)

    def test_each_non_runtime_hold_names_its_own_reason(self):
        cases = {
            "unsafe file name: a line break in part 2": "a file name is still unsafe",
            "no catalog match for this folder": "still no catalog match",
            "2 unreadable of 4 source files": "a source file still can't be read",
            "Not converted: one file could not be measured. ffprobe could not read 02.mp3, so the "
            "book's length is unknown": "a file still can't be measured",
        }
        for note, words in cases.items():
            with self.subTest(note=note):
                page = self.section(held(note))
                self.assertIn(f"Re-checked &mdash; {words}", page)
                self.assertNotIn("still not a runtime match", page)

    def test_a_runtime_hold_keeps_the_runtime_banner(self):
        page = self.section(held(""))
        self.assertIn("Re-checked &mdash; still not a runtime match", page)

    def test_the_held_banner_sits_with_the_explanation_on_match(self):
        tabs = panels(self.section(held("incomplete book: part 3 of 4 is missing")))
        self.assertIn('class="ab-rebanner"', tabs["match"])
        self.assertNotIn('class="ab-rebanner"', tabs["overview"])
        # above the explanation it qualifies
        match = tabs["match"]
        self.assertLess(match.index('class="ab-rebanner"'), match.index('class="explain"'))

    def test_a_review_banner_is_on_match_too(self):
        tabs = panels(self.section(held("", status="review")))
        self.assertIn("Re-checked &mdash; still", tabs["match"])
        self.assertNotIn('class="ab-rebanner"', tabs["overview"])

    def test_a_failed_recheck_keeps_its_banner_beside_the_recorded_error(self):
        # a failed book opens on Overview, where the recorded error is shown
        tabs = panels(self.section(held("ffmpeg exited 1", status="failed")))
        self.assertIn("Re-checked &mdash; the conversion failed again.", tabs["overview"])
        self.assertNotIn('class="ab-rebanner"', tabs["match"])

    def test_no_banner_without_a_recheck(self):
        page = self.section(held("incomplete book: part 3 of 4 is missing", reopen=False))
        self.assertNotIn('class="ab-rebanner"', page)


if __name__ == "__main__":
    unittest.main()

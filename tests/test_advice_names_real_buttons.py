"""Advice must name buttons that are actually on the screen.

The card said "press Retry now" while the button in front of the owner was labelled **Convert** - the
only place a real Retry button exists is a wishlist row. Copy that sends someone hunting for a control
that is not there is the same class of defect as a dead end: it costs a round trip with the owner and
makes a working feature look broken.
"""

import pathlib
import re
import unittest

from audiobind import advice, encode, pipeline, prefetch, provenance, web

ADVICE = pathlib.Path(advice.__file__).read_text()
PAGE = (pathlib.Path(web.__file__).parent / "web.py").read_text()


class VocabularyTests(unittest.TestCase):
    def test_book_advice_never_says_retry_now(self):
        """A book card has Convert, not Retry - 'Retry now' only exists on a wishlist row."""
        offenders = [line.strip() for line in ADVICE.splitlines() if "Retry now" in line]
        self.assertEqual(offenders, [], "a book card has no Retry now button")

    def test_the_failure_block_names_convert(self):
        self.assertIn("Convert runs the conversion again", PAGE)
        self.assertNotIn("Retry now runs the conversion again", PAGE)

    def test_every_button_the_copy_names_exists_on_the_card(self):
        card = PAGE.split('redownload_button = (', 1)[1].split('ab-bw-actions-end', 1)[0]
        card = PAGE.split('actions_row = (', 1)[1].split('ab-bw-actions-end', 1)[0] + card
        for label in ("Convert", "Check match", "Use this ASIN", "Re-download", "Split into books"):
            self.assertIn(label, card, f"{label} is named in the copy but not on the card")

    def test_the_wishlist_row_is_the_one_with_retry(self):
        """So the wishlist copy may say Retry - it is the row's own button."""
        self.assertRegex(PAGE, r">Retry<")


#: 2026-12-17-ux-12: the labels a book's recovery copy may tell someone to press - the detail window's
#: action row and row menu (Convert, Check match, Use this ASIN, Re-download) and the Library toolbar's
#: scan button. "Retry now", "Convert anyway" and "Scan now" are not on a library book's screen.
#: 2026-12-25-ux-5: "Choose the exact Audible edition" is the Match tab's ASIN-row button, the only
#: control that applies a pasted ASIN, so copy that says to paste one names it.
#: AB-MULTIBOOK-SPLIT: "Split into books\u2026" is the detail window's action-row button on a Review or held
#: folder of several files; the COLLECTION advice names it as its second option.
BOOK_BUTTONS = ("Convert", "Check match", "Scan for new books", "Use this ASIN", "Re-download",
                "Choose the exact Audible edition", "Split into books\u2026")
OLD_LABELS = ("Retry now", "Convert anyway", "Scan now", "scan again")


def _narrator_case():
    asin = "B0KFBBBBBB"
    note = provenance.narrator_conflict_note("Jeff Hays", asin, ["Dick Hill"])
    conflict = {"file": "Jeff Hays", "source": "name", "asin": asin, "catalog": ["Dick Hill"]}
    match = {"asin": asin, "hours": 17.0, "narrators": ["Dick Hill"], "narrator_conflict": conflict}
    return ("held", "LOW", note, {"match": match, "source": {"hours": 17.2}}, "high")


def rendered_copy():
    """Every sentence a book's status can put in front of someone, as the screen shows it (a sentence
    split over two source lines is one sentence here, which the line scan above cannot see)."""
    unmeasured = encode.unmeasured_reason(["/lib/Book/part1.mp3"])
    cases = (
        ("ready", "HIGH", "dry run - nothing written", {}, "high"),
        ("interrupted", "HIGH", "", {}, "high"),
        ("failed", "HIGH", unmeasured, {}, "high"),
        ("held", "HIGH", pipeline.UNMEASURED_HELD + " " + unmeasured, {}, "high"),
        ("failed", "HIGH", encode._signalled(encode.killed_by_signal(-9), "merging"), {}, "high"),
        ("failed", "HIGH", encode._signalled(encode.killed_by_signal(-15), "merging"), {}, "high"),
        ("failed", "HIGH", "ffmpeg failed: invalid data", {}, "high"),
        ("held", "HIGH", "unsafe file name: line break in part1.mp3", {}, "high"),
        ("held", "HIGH", "incomplete book: could not read Disc 2", {}, "high"),
        ("held", "HIGH", "incomplete book: Disc 2 missing - found Disc 1, 3", {}, "high"),
        ("held", "NONE", "no catalog match for 'Book'", {}, "high"),
        _narrator_case(),
        ("held", "", provenance.conflict_note(provenance.Claim(
            asins=["B0PVAAAAAA", "B0VNBBBBBB"],
            titles={"B0PVAAAAAA": "Private Vegas", "B0VNBBBBBB": "Vegas Nights"})), {}, "high"),
        ("held", "HIGH", "runtime 9.74h vs catalog 3.45h",
         {"source": {"hours": 9.74}, "match": {"hours": 3.45}}, "high"),
        ("held", "MEDIUM", "1 unreadable; runtime 1.38h vs catalog 7.72h", {"source": {"files": 18}}, "high"),
        ("review", "HIGH", "3 unreadable source file(s); not converted", {}, "high"),
        ("review", "NONE", "", {}, "high"),
        ("review", "COLLECTION", "", {}, "high"),
        ("review", "LOW", "", {}, "high"),
        ("review", "MEDIUM", "", {}, "off"),
        ("review", "MEDIUM", "", {}, "high"),
        ("", "", "", {}, "high"),
    )
    texts = {}
    for status, confidence, note, detail, tier in cases:
        why, todo = advice.explain(status, confidence, note, detail, tier=tier)
        texts[f"explain({status!r}, {confidence!r}, {note[:30]!r})"] = why + " " + todo
    for key, (_title, sentence) in advice.GROUP_REASONS.items():
        texts[f"GROUP_REASONS[{key!r}]"] = sentence
    texts["encode.unmeasured_reason"] = unmeasured
    texts["encode._signalled"] = encode._signalled("was killed by SIGKILL", "merging")
    return texts


class RecoveryCopyNamesTheScreensButtons(unittest.TestCase):
    """2026-12-17-ux-12: every status explanation names the control as it is labelled."""

    def test_the_labels_exist_on_the_page(self):
        for label in BOOK_BUTTONS:
            self.assertIn(label, PAGE, f"{label} is named in the advice but is not a control")
        self.assertIn(">Check match</button>", PAGE)
        self.assertIn(">Convert</button>", PAGE)
        self.assertIn(">Choose the exact Audible edition</button>", PAGE)
        self.assertIn('"Scan for new books"', PAGE)

    def test_no_explanation_names_an_old_button(self):
        offenders = [(where, old) for where, text in rendered_copy().items() for old in OLD_LABELS
                     if old.lower() in text.lower()]
        self.assertEqual(offenders, [])

    def test_every_press_names_a_real_button(self):
        offenders = []
        for where, text in rendered_copy().items():
            for hit in re.finditer(r"\b[Pp]ress ", text):
                rest = text[hit.end():]
                if not any(rest.startswith(label) for label in BOOK_BUTTONS):
                    offenders.append((where, rest[:40]))
        self.assertEqual(offenders, [])

    def test_a_scan_is_only_advised_where_a_scan_rechecks_the_book(self):
        """A plain scan skips a held or review row (prefetch.DECIDED); a renamed file in a held book is
        picked up by Check match, which reads the folder again. A dry-run "ready" row and a split
        collection's new folders are what a scan does pick up."""
        _why, todo = advice.explain("held", "HIGH", "unsafe file name: line break in part1.mp3", {})
        self.assertIn("press Check match", todo)
        self.assertNotIn("Scan", todo)
        self.assertIn("press Check match", advice.GROUP_REASONS["unsafe_name"][1])
        self.assertIn("held", prefetch.DECIDED)
        self.assertNotIn("ready", prefetch.DECIDED)
        _why, todo = advice.explain("ready", "HIGH", "dry run - nothing written", {})
        self.assertIn("press Scan for new books or Convert", todo)


if __name__ == "__main__":
    unittest.main()

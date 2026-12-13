"""A tick must show the value it is ticking: the folder checks read label, path, verdict, with the path in
an element of its own - on the Library page's first-run checklist, the guide's step 0 and step 1's watch folder."""

import html
import re

from audiobind import wizard, web

try:
    from test_wizard_step1 import Step1Case
except ImportError:
    from tests.test_wizard_step1 import Step1Case

GOOD = {"library": {"ok": True, "why": "ok", "path": "/library"},
        "output": {"ok": True, "why": "ok", "path": "/output"}}
BAD = {"library": {"ok": False, "why": "missing", "path": "/library"},
       "output": {"ok": False, "why": "unset", "path": ""}}

ROW = re.compile(r'<li class="(ab-good|ab-bad)"><span class="ab-wiz-glyph" aria-hidden="true">[^<]*</span>'
                 r'<dl class="ab-fact"><dt class="ab-fact-label">([^<]*)</dt>'
                 r'<dd class="ab-fact-where">(.*?)</dd><dd class="ab-fact-verdict">(.*?)</dd></dl></li>', re.S)


def plain(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


class TestTheRowMarkup(Step1Case):
    def test_each_folder_row_is_label_then_path_in_its_own_code_then_verdict(self):
        rows, ok = web._folder_rows(GOOD)
        self.assertTrue(ok)
        found = ROW.findall(rows)
        self.assertEqual([(klass, label) for klass, label, _w, _v in found],
                         [("ab-good", "Library"), ("ab-good", "Output")])
        self.assertEqual([where for _k, _l, where, _v in found],
                         ["<code>/library</code>", "<code>/output</code>"], "the path is a value on its own")
        self.assertEqual([plain(verdict) for _k, _l, _w, verdict in found],
                         ["Ready - Audiobind can read it", "Ready - wrote a test file and removed it again"])

    def test_the_path_is_no_longer_buried_mid_sentence(self):
        rows, _ok = web._folder_rows(GOOD)
        text = plain(rows)
        for old in ("Your library folder", "Your output folder", "is there and Audiobind can read it"):
            self.assertNotIn(old, text)
        self.assertLess(text.index("Library"), text.index("/library"))
        self.assertLess(text.index("/library"), text.index("Ready"))

    def test_a_path_is_escaped_inside_its_element(self):
        rows, _ok = web._folder_rows({"library": {"ok": True, "why": "ok", "path": "/a<b>&c"}, "output": GOOD["output"]})
        self.assertIn("<code>/a&lt;b&gt;&amp;c</code>", rows)

    def test_a_failure_keeps_its_reason_and_the_unraid_click_path(self):
        rows, ok = web._folder_rows(BAD)
        self.assertFalse(ok)
        library, output = ROW.findall(rows)
        self.assertEqual(library[0], "ab-bad")
        self.assertEqual(library[2], "<code>/library</code>")
        self.assertIn("was not found, so there are no books to look at.", plain(library[3]))
        self.assertIn(web.WIZARD_LIBRARY_MISSING, library[3])
        self.assertIn("no output folder is set, so finished books have nowhere to go.", plain(output[3]))
        self.assertIn('<span class="ab-fact-none">not set</span>', output[2])
        self.assertIn(web.WIZARD_OUTPUT_MISSING, output[3])
        self.assertTrue(plain(library[3]).startswith("Problem -"))

    def test_every_failure_still_says_why_and_how_to_fix_it(self):
        cases = (
            ({"library": {"ok": False, "why": "unreadable", "path": "/library"}, "output": GOOD["output"]},
             "cannot read this folder", web.WIZARD_LIBRARY_MISSING),
            ({"library": GOOD["library"], "output": {"ok": False, "why": "overlap", "path": "/output"}},
             "overlap", web.WIZARD_OUTPUT_MISSING),
            ({"library": GOOD["library"], "output": {"ok": False, "why": "missing", "path": "/output"}},
             "was not found", web.WIZARD_OUTPUT_MISSING),
            ({"library": GOOD["library"], "output": {"ok": False, "why": "unwritable", "path": "/output"}},
             "cannot save a file in this folder", web.WIZARD_OUTPUT_READONLY),
        )
        for folders, said, fix in cases:
            with self.subTest(said=said):
                rows, ok = web._folder_rows(folders)
                self.assertFalse(ok)
                self.assertIn(said, plain(rows))
                self.assertIn(fix, rows)


class TestWhereTheRowsAreDrawn(Step1Case):
    def test_step_zero_uses_the_same_rows(self):
        self.set_mode(wizard.MODE_TRACKER)
        _status, page = self.get(wizard.PATH + "?step=0")
        box = re.search(r'<div class="ab-hintbox ab-wiz-folders".*?</div>', page, re.S).group(0)
        labels = [label for _k, label, _w, _v in ROW.findall(box)]
        self.assertEqual(labels, ["Library", "Output"])

    def test_the_library_page_checklist_uses_the_same_rows(self):
        _status, page = self.get("/")
        block = re.search(r'<section class="ab-first".*?</section>', page, re.S).group(0)
        self.assertEqual([label for _k, label, _w, _v in ROW.findall(block)], ["Library", "Output"])
        self.assertIn('<dd class="ab-fact-where"><code>', block)

    def test_the_watch_folder_row_looks_the_same(self):
        self.mount_ingest(2)
        page = self.answer("tracker")
        box = re.search(r'<div class="ab-hintbox ab-wiz-ingest".*?</ul>', page, re.S).group(0)
        label, where, verdict = ROW.findall(box)[0][1:]
        self.assertEqual(label, "Watch folder")
        self.assertEqual(where, f"<code>{self.ingest_dir}</code>")
        self.assertEqual(plain(verdict),
                         "Ready - Audiobind can read it, and it does not overlap your library or output folder")

    def test_a_missing_watch_folder_row_shows_not_set_and_the_click_path(self):
        page = self.answer("files")
        box = re.search(r'<div class="ab-hintbox ab-wiz-ingest".*?</div>', page, re.S).group(0)
        _k, label, where, verdict = ROW.findall(box)[0]
        self.assertEqual((label, where), ("Watch folder", '<span class="ab-fact-none">not set</span>'))
        self.assertIn("no watch folder yet", plain(verdict))
        self.assertIn(web.WIZARD_INGEST_MISSING, box)


if __name__ == "__main__":
    import unittest

    unittest.main()

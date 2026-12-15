"""The page ships its own CSS/JS: check they are syntactically sound and self-contained."""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from audiobind import web


class TestPageAssets(unittest.TestCase):
    def test_script_parses(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "page.js"
            js.write_text(web.SCRIPT, encoding="utf-8")
            proc = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_no_external_assets(self):
        """Hard-refresh-friendly: nothing may be fetched from a CDN."""
        page = web.PAGE + web.STYLES + web.SCRIPT
        for marker in ("http://", "https://", "//cdn", "fonts.googleapis"):
            self.assertNotIn(marker, page, f"page references {marker}")

    def test_braces_in_styles_and_script_are_not_format_placeholders(self):
        """STYLES/SCRIPT are served as assets, never formatted: a stray {} must stay harmless. The page
        template only carries their URLs."""
        self.assertIn("{", web.STYLES)
        self.assertIn("{", web.SCRIPT)
        placeholders = set(re.findall(r"\{(\w+)\}", web.PAGE))
        self.assertIn("styles_href", placeholders)
        self.assertIn("page_src", placeholders)
        self.assertIn("nav_src", placeholders)

    def test_automatic_reloads_keep_the_reading_position(self):
        """Live, 2026-12-06: "Show the 1 missing" opened the right panel and the page jumped away a
        few seconds later, and Add to wishlist threw the reader back to the top. Both were the
        auto-reload that follows a revision bump, which used to be a bare location.reload()."""
        page = web.SCRIPT + web.SERIES_SCRIPT
        self.assertNotIn(
            "!abBusy() && !(d.scan && d.scan.scanning)) { location.reload(); }", page,
            "the main watcher must not reload without keeping the scroll position")
        self.assertNotIn(
            "!abSeriesBusy()) location.reload();", page,
            "the series watcher must not reload without keeping the scroll position")
        self.assertIn("abReloadKeepPlace()", web.SCRIPT)
        self.assertIn("abReloadKeepPlace", web.SERIES_SCRIPT)
        shared = web.NAV_SCRIPT
        self.assertIn("function abReloadKeepPlace", shared, "every page loads NAV_SCRIPT")
        self.assertIn("function abRestorePlace", shared)
        self.assertIn("document.addEventListener('DOMContentLoaded', abRestorePlace)", shared)
        self.assertIn("history.scrollRestoration = 'manual'", shared)
        self.assertIn("details[open][id]", shared, "an open panel is part of the place to keep")
        self.assertNotIn("if (location.hash) return;", shared,
                         "a reload must land where the reader was, hash or not")

    def test_a_reload_never_fires_out_from_under_an_open_window(self):
        shared = web.NAV_SCRIPT
        self.assertIn("function abPlaceLocked", shared)
        self.assertIn("if (abPlaceLocked()) return;", shared)

    def test_the_row_says_converting_while_it_encodes(self):
        """CONVERTING-IS-VISIBLE: read from /api/state, never written to the row (a stored mirror
        would survive a crash and lie about it)."""
        script = web.SCRIPT
        self.assertIn("function abMarkEncoding", script)
        self.assertIn("abMarkEncoding(d);", script)
        self.assertIn("d.current_unit", script)
        self.assertNotIn("status = 'converting'", script)

    def test_scan_line_does_not_repeat_the_encode(self):
        """0.26.10: one encode, one line.

        A scan encodes inline, so while the Now-encoding card is on the page the scan line
        keeps to the pass counter; naming the book twice made two statuses disagree about the
        same encode, and the card froze because the poll returned before refreshing it.
        """
        self.assertIn("abScanUI(d.scan, d.scan_label, d.running)", web.SCRIPT)
        self.assertIn("text.textContent = running ? counter : (label || counter)", web.SCRIPT)
        # the card must be refreshed before any early return, scan or not
        self.assertIn("if (d.running) { abQBar(d); return 'active'; }", web.SCRIPT)
        self.assertNotIn("abScanUI(d.scan, d.scan_label); return;", web.SCRIPT)
        # the button reads the pass counter ("Scanning N / M...") and is disabled for the whole pass
        self.assertIn("btn.disabled = true;\n    btn.textContent = 'Scanning ' + (scan.done || 0)", web.SCRIPT)


if __name__ == "__main__":
    unittest.main()

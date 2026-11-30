"""Documentation links that point at nothing are worse than no link: they read as instructions.

The known-issues doc is where a trap gets written down after it bites. This keeps it reachable from
the README and keeps every file it and the README name actually on disk.
"""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
LINK = re.compile(r"\]\((docs/[^)#]+\.md|\.\./README\.md)")


class DocLinkTests(unittest.TestCase):
    def test_known_issues_is_linked_from_the_readme(self):
        readme = (ROOT / "README.md").read_text()
        self.assertIn("](docs/known-issues.md)", readme)

    def test_known_issues_exists_and_opens_with_the_way_back(self):
        page = ROOT / "docs" / "known-issues.md"
        self.assertTrue(page.exists(), "docs/known-issues.md is missing")
        self.assertIn("[← Back to the README](../README.md)", page.read_text())

    def test_every_markdown_link_in_the_readme_resolves(self):
        broken = [target for target in LINK.findall((ROOT / "README.md").read_text())
                  if not (ROOT / target).exists()]
        self.assertEqual(broken, [], f"README links files that are not there: {broken}")

    def test_every_page_the_readme_offers_can_find_its_way_back(self):
        """The user-facing pages. Maintainer notes (PUBLISHING, backlog, ...) are not offered to
        readers, so they are not held to it."""
        linked = [target for target in LINK.findall((ROOT / "README.md").read_text())
                  if target.startswith("docs/")]
        missing = [target for target in linked
                   if "[← Back to the README](../README.md)" not in (ROOT / target).read_text()]
        self.assertEqual(missing, [], f"linked docs with no path back to the README: {missing}")


if __name__ == "__main__":
    unittest.main()

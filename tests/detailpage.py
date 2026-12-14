"""P7: the library page carries no book detail, so a test about what a book's window CONTAINS asks for the
page as the browser has it once every listed book has been opened: the page, then each listed row's
``render_detail`` (what GET /api/detail sends), gathered under the id the page used to keep them in.
Tests about the page itself (rows, filters, the empty dialog) call ``web.render`` directly."""

import html
import re

from audiobind import web

_ROW = re.compile(r'<tr\b([^>]*)>')
_PATH = re.compile(r'\bdata-path="([^"]*)"')


def listed_paths(page: str) -> list[str]:
    paths = []
    for attrs in _ROW.findall(page):
        if "urow" not in attrs:
            continue
        found = _PATH.search(attrs)
        if found:
            paths.append(html.unescape(found.group(1)))
    return paths


def with_details(state, page: str) -> str:
    """``page`` followed by the detail window of every book it lists."""
    sections = []
    for path in listed_paths(page):
        unit = state.get(path)
        if unit is not None:
            sections.append(web.render_detail(state, unit))
    return page + '<div id="ab-bookstore" hidden>' + "".join(sections) + "</div>"


def render_with_details(state, *args, **kwargs) -> str:
    """web.render(state, ...) plus the window of each listed book."""
    return with_details(state, web.render(state, *args, **kwargs))

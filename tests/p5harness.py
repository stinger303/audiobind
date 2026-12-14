"""P5: run the page's real scripts in node against a fake DOM built from the page's real HTML.

No browser is needed to prove that delegation reaches the same code the inline handlers did: the nav and page
assets the server serves are loaded into a ``vm`` context whose ``document`` is made from the rendered page's
tags, a click is fired at one element, and what the page code then did (fetch calls, element state) is
returned. The node side is p5harness.js.
"""

import json
import pathlib
import shutil
import subprocess
from html.parser import HTMLParser

from audiobind import web

NODE = shutil.which("node")

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class Tags(HTMLParser):
    """Every start tag of a page as {tag, attrs, parent, text} in document order."""

    def __init__(self, page: str):
        super().__init__(convert_charrefs=True)
        self.nodes: list[dict] = []
        self._stack: list[int] = []
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        parent = self._stack[-1] if self._stack else -1
        self.nodes.append({"tag": tag, "attrs": {k: (v if v is not None else "") for k, v in attrs},
                           "parent": parent, "text": ""})
        if tag not in VOID:
            self._stack.append(len(self.nodes) - 1)

    def handle_startendtag(self, tag, attrs):
        parent = self._stack[-1] if self._stack else -1
        self.nodes.append({"tag": tag, "attrs": {k: (v if v is not None else "") for k, v in attrs},
                           "parent": parent, "text": ""})

    def handle_endtag(self, tag):
        for i in range(len(self._stack) - 1, -1, -1):
            if self.nodes[self._stack[i]]["tag"] == tag:
                del self._stack[i:]
                return

    def handle_data(self, data):
        if self._stack:
            self.nodes[self._stack[-1]]["text"] += data


def page_scripts(tags: Tags) -> list[str]:
    """The asset sources a page loads, in order."""
    return [web.ASSETS[n["attrs"]["src"]].body.decode("utf-8")
            for n in tags.nodes if n["tag"] == "script" and n["attrs"].get("src")]


HARNESS = pathlib.Path(__file__).with_name("p5harness.js")


def run(nodes: list[dict], scripts: list[str], steps: list[dict]) -> dict:
    """Load ``scripts`` against a fake DOM of ``nodes`` and play ``steps``; the JSON node printed."""
    request = json.dumps({"nodes": nodes, "scripts": scripts, "steps": steps})
    proc = subprocess.run([NODE, str(HARNESS)], input=request, capture_output=True, text=True, timeout=60)
    if proc.returncode:
        raise AssertionError(f"node failed:\n{proc.stderr[-3000:]}")
    return json.loads(proc.stdout)

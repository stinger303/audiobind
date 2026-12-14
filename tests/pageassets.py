"""P4: a rendered page names its stylesheet and scripts at /assets/ URLs instead of carrying them.

Tests that assert on the CSS or JS a browser ends up with call ``inline_assets(page)``: every referenced
asset is put back where the pre-P4 page carried it - the stylesheets as <style>, and the shared script,
the inline data blob and the page's own script as the one <script> at the end of <body>, in run order."""

import json
import re

from audiobind import web

_TAG = re.compile(
    r'<link rel="stylesheet" href="(/assets/[^"]+)">|<script src="(/assets/[^"]+)" defer></script>')


def inline_assets(page: str) -> str:
    sources: list[str] = []

    def put(match):
        asset = web.ASSETS[match.group(1) or match.group(2)]
        text = asset.body.decode("utf-8")
        if match.group(1):
            return f"<style>{text}</style>"
        sources.append(text)
        return ""

    page = _TAG.sub(put, page)
    if not sources:
        return page
    data = re.findall(r"<script>(.*?)</script>", page, re.S)
    page = re.sub(r"<script>.*?</script>\n?", "", page, flags=re.S)
    # P5: the per-request values are a JSON block, not a script; the old tests still read them as the
    # window.AB_* assignments the shared script turns that block into
    for blob in re.findall(r'<script type="application/json" id="ab-data">(.*?)</script>', page, re.S):
        data.append("\n".join(f"window.{k} = {json.dumps(v)};" for k, v in json.loads(blob).items()))
    page = re.sub(r'<script type="application/json" id="ab-data">.*?</script>\n?', "", page, flags=re.S)
    merged = "\n".join([sources[0], *data, *sources[1:]])
    return page.replace("</body>", f"<script>\n{merged}\n</script>\n</body>", 1)

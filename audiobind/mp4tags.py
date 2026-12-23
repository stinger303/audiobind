"""Add iTunes metadata atoms to an m4b that ffmpeg's mp4 muxer will not write, standard library only.

2026-12-22-core-8: without ``+use_metadata_tags`` (which drops the cover, so it is never used) the
mp4 muxer keeps only the tags it has an atom for. Publisher and ASIN are not among them and vanished
while ffmpeg still exited 0. After the encode they are added to ``moov/udta/meta/ilst`` as the
freeform atoms ``----:com.apple.iTunes:PUBLISHER`` and ``----:com.apple.iTunes:ASIN``, which ffprobe
reads back as ``PUBLISHER`` and ``ASIN``. The publisher also goes into ``\\xa9pub``, which ffprobe does
not read but Audible's own files use. Every other byte of ``moov`` is kept. When ``moov`` sits
before the media data (``+faststart``), every chunk offset (``stco``/``co64``) is moved by however
much ``moov`` grew, and a 32-bit table that would overflow becomes a ``co64``.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import struct
import tempfile
from pathlib import Path

#: tag-dict key -> the ilst atoms that carry it; ``----:NAME`` is a com.apple.iTunes freeform atom.
#: ffprobe (so Audiobookshelf) reads only the freeform ones; ``\xa9pub`` is Audible's own atom
ATOMS = {
    "publisher": (b"\xa9pub", b"----:PUBLISHER"),
    "asin": (b"----:ASIN",),
}
FREEFORM_MEAN = b"com.apple.iTunes"
_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"udta", b"meta", b"ilst"}
_COPY_BLOCK = 1024 * 1024
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class Mp4Error(RuntimeError):
    """The file is not an MP4 this module can safely rewrite."""


class Box:
    """One box. A container has ``children`` (and ``prefix``: a full box's version and flags);
    any other box keeps its payload byte for byte."""

    def __init__(self, kind: bytes, payload: bytes = b"", children: list | None = None, prefix: bytes = b""):
        self.kind = kind
        self.payload = payload
        self.children = children
        self.prefix = prefix

    def to_bytes(self) -> bytes:
        body = self.payload
        if self.children is not None:
            body = self.prefix + b"".join(c.to_bytes() for c in self.children)
        if len(body) + 8 > 0xFFFFFFFF:
            return struct.pack(">I4sQ", 1, self.kind, len(body) + 16) + body
        return struct.pack(">I4s", len(body) + 8, self.kind) + body

    def child(self, kind: bytes):
        return next((c for c in self.children or [] if c.kind == kind), None)


def _parse(data: bytes, start: int = 0, end: int | None = None) -> list[Box]:
    end = len(data) if end is None else end
    boxes, pos = [], start
    while pos < end:
        if end - pos < 8:
            raise Mp4Error(f"truncated box header at {pos}")
        size, kind = struct.unpack_from(">I4s", data, pos)
        header = 8
        if size == 1:
            if end - pos < 16:
                raise Mp4Error(f"truncated box header at {pos}")
            (size,) = struct.unpack_from(">Q", data, pos + 8)
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            raise Mp4Error(f"box {kind!r} at {pos} runs past its parent")
        body_start, body_end = pos + header, pos + size
        if kind in _CONTAINERS:
            prefix = b""
            if kind == b"meta" and data[body_start + 4:body_start + 8] != b"hdlr":
                prefix = data[body_start:body_start + 4]  # ISO full box: version + flags
            boxes.append(Box(kind, children=_parse(data, body_start + len(prefix), body_end), prefix=prefix))
        else:
            boxes.append(Box(kind, payload=data[body_start:body_end]))
        pos = body_end
    return boxes


def _top_level(path: Path) -> list[tuple[bytes, int, int]]:
    """(type, offset, size) of each top-level box, read without loading the media data."""
    boxes, length = [], path.stat().st_size
    with path.open("rb") as handle:
        pos = 0
        while pos < length:
            handle.seek(pos)
            header = handle.read(16)
            if len(header) < 8:
                raise Mp4Error("truncated top-level box header")
            size, kind = struct.unpack_from(">I4s", header)
            if size == 1:
                if len(header) < 16:
                    raise Mp4Error("truncated top-level box header")
                (size,) = struct.unpack_from(">Q", header, 8)
            elif size == 0:
                size = length - pos
            if size < 8 or pos + size > length:
                raise Mp4Error(f"top-level box {kind!r} at {pos} runs past the end of the file")
            boxes.append((kind, pos, size))
            pos += size
    return boxes


def _clean(value) -> str:
    return _CONTROL.sub(" ", str(value or "")).strip()


def _data(value: str) -> Box:
    return Box(b"data", payload=struct.pack(">II", 1, 0) + value.encode("utf-8"))  # type 1: UTF-8


def _item(atom: bytes, value: str) -> Box:
    if atom.startswith(b"----:"):
        return Box(b"----", children=[
            Box(b"mean", payload=b"\0\0\0\0" + FREEFORM_MEAN),
            Box(b"name", payload=b"\0\0\0\0" + atom[5:]),
            _data(value),
        ])
    return Box(atom, children=[_data(value)])


def _is_item(box: Box, atom: bytes) -> bool:
    if not atom.startswith(b"----:"):
        return box.kind == atom
    if box.kind != b"----":
        return False
    name = mean = b""
    for sub in _parse(box.payload) if box.children is None else box.children:
        if sub.kind == b"name":
            name = sub.payload[4:]
        elif sub.kind == b"mean":
            mean = sub.payload[4:]
    return mean == FREEFORM_MEAN and name.lower() == atom[5:].lower()


def _ilst(moov: Box) -> Box:
    """``moov/udta/meta/ilst``, each level created when ffmpeg wrote none."""
    udta = moov.child(b"udta")
    if udta is None:
        udta = Box(b"udta", children=[])
        moov.children.append(udta)
    meta = udta.child(b"meta")
    if meta is None:
        hdlr = Box(b"hdlr", payload=b"\0" * 8 + b"mdirappl" + b"\0" * 9)
        meta = Box(b"meta", children=[hdlr], prefix=b"\0\0\0\0")
        udta.children.append(meta)
    ilst = meta.child(b"ilst")
    if ilst is None:
        ilst = Box(b"ilst", children=[])
        meta.children.append(ilst)
    return ilst


def _chunk_tables(moov: Box) -> list[Box]:
    tables = []
    for trak in moov.children:
        if trak.kind != b"trak":
            continue
        stbl = ((trak.child(b"mdia") or Box(b"")).child(b"minf") or Box(b"")).child(b"stbl")
        tables += [box for box in (stbl.children if stbl else []) if box.kind in (b"stco", b"co64")]
    return tables


def _offsets(table: Box) -> list[int]:
    if len(table.payload) < 8:
        raise Mp4Error(f"short {table.kind.decode()} table")
    (count,) = struct.unpack_from(">I", table.payload, 4)
    width = 8 if table.kind == b"co64" else 4
    if len(table.payload) < 8 + count * width:
        raise Mp4Error(f"short {table.kind.decode()} table")
    return list(struct.unpack_from(f">{count}{'Q' if width == 8 else 'I'}", table.payload, 8))


def _shift(moov: Box, originals: list[list[int]], after: int, delta: int) -> None:
    """Set every chunk table to its original offsets, those at or past ``after`` moved by ``delta``."""
    for table, offsets in zip(_chunk_tables(moov), originals, strict=True):
        moved = [o + delta if o >= after else o for o in offsets]
        if table.kind == b"stco" and moved and max(moved) > 0xFFFFFFFF:
            table.kind = b"co64"
        fmt = "Q" if table.kind == b"co64" else "I"
        table.payload = table.payload[:4] + struct.pack(f">I{len(moved)}{fmt}", len(moved), *moved)


def write_tags(path: str | Path, tags: dict) -> dict:
    """Write each ``ATOMS`` tag present in ``tags`` into the m4b at ``path`` (replacing any copy
    already there) and return what was written, key -> value. Raises Mp4Error for a file this
    cannot safely rewrite (no single ``moov``, fragmented, malformed boxes)."""
    path = Path(path)
    wanted = {key: _clean(tags.get(key)) for key in ATOMS}
    wanted = {key: value for key, value in wanted.items() if value}
    if not wanted:
        return {}
    top = _top_level(path)
    if any(kind == b"moof" for kind, _, _ in top):
        raise Mp4Error("fragmented mp4: tags cannot be added")
    moovs = [(offset, size) for kind, offset, size in top if kind == b"moov"]
    if len(moovs) != 1:
        raise Mp4Error(f"expected one moov box, found {len(moovs)}")
    offset, size = moovs[0]
    with path.open("rb") as handle:
        handle.seek(offset)
        raw = handle.read(size)
    (moov,) = _parse(raw)

    ilst = _ilst(moov)
    for key, value in wanted.items():
        for atom in ATOMS[key]:
            ilst.children = [box for box in ilst.children if not _is_item(box, atom)]
            ilst.children.append(_item(atom, value))

    originals = [_offsets(table) for table in _chunk_tables(moov)]
    after = offset + size  # media data behind moov moves when moov grows
    delta = 0
    for _ in range(len(originals) + 2):  # a table turned co64 grows moov again; never turned back
        _shift(moov, originals, after, delta)
        new = moov.to_bytes()
        if len(new) - size == delta:
            break
        delta = len(new) - size
    else:
        raise Mp4Error("chunk offsets did not settle")

    if offset + size == path.stat().st_size:
        with path.open("r+b") as handle:  # moov is last: nothing behind it moves
            handle.seek(offset)
            handle.write(new)
            handle.truncate()
            handle.flush()
            os.fsync(handle.fileno())
        return wanted
    fd, temp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".part", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out, path.open("rb") as src:
            _copy(src, out, offset)
            out.write(new)
            src.seek(offset + size)
            shutil.copyfileobj(src, out, _COPY_BLOCK)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp)
        raise
    return wanted


def _copy(src, out, count: int) -> None:
    while count > 0:
        block = src.read(min(_COPY_BLOCK, count))
        if not block:
            raise Mp4Error("file shrank while its tags were written")
        out.write(block)
        count -= len(block)

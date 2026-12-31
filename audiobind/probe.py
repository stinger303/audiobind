"""ffprobe wrappers - duration, codec and channel layout of a media file."""

from __future__ import annotations

import json
import logging
import math
import subprocess
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("audiobind")


@dataclass
class Probe:
    duration: float = 0.0
    codec: str = ""
    kbps: int = 0
    sample_rate: str = ""
    channels: str = ""

    @property
    def ok(self) -> bool:
        return self.duration > 0


#: Untrusted media (torrents) is opened with only local files and pipes allowed: a crafted
#: file (an HLS/concat playlist renamed .mp3, say) cannot make ffmpeg fetch URLs or open
#: other protocols. An input option, so it goes before every ``-i`` / input path.
PROTOCOL_WHITELIST = ["-protocol_whitelist", "file,pipe"]

#: 2026-12-22-core-6: the demuxers a source file may be read with - the containers of
#: units.AUDIO_EXT (mov is .m4b/.m4a/.mp4, ogg is .opus too, asf is .wma), plus matroska, which
#: such a file may really be (it was always read, and FFmpeg's matroska opens no other file).
#: The protocol whitelist still lets a playlist demuxer (hls, concat, ...) open any *local*
#: file, and the source-root check only ever saw the file named, so a crafted "01.mp3" could
#: pull audio from outside the library. With only these demuxers allowed it is refused instead.
MEDIA_DEMUXERS = "mp3,mov,aac,flac,ogg,wav,asf,matroska"
#: the input options for every library / ingest media file (and an output being verified)
MEDIA_INPUT = [*PROTOCOL_WHITELIST, "-format_whitelist", MEDIA_DEMUXERS]


def _first_audio_stream(streams: list) -> dict:
    """The first stream ffprobe calls audio; {} when there is none (a cover, a chapter track or a
    video can sit at index 0 - AB-MONO-b)."""
    for stream in streams:
        if isinstance(stream, dict) and stream.get("codec_type") == "audio":
            return stream
    return {}


def _audio_duration(audio: dict) -> float:
    """The audio stream's own length, or 0 when ffprobe gave none (then the container's counts).

    CORE-01d: the audio, not the container. An MP4 whose video runs past its audio is the audio's
    length long, and that is what the output (its mapped audio stream) is measured against."""
    try:
        return max(0.0, float(audio.get("duration") or 0))
    except (TypeError, ValueError):  # "N/A"
        return 0.0


def _answer(result: subprocess.CompletedProcess) -> dict:
    """ffprobe's parsed JSON, or {} when it exited nonzero (ValueError when stdout is not JSON).

    2026-12-24-support-9: a failed run is not an answer. ffprobe can exit nonzero after printing
    partial but valid JSON (a duration, tags, chapters), and that must not be trusted as metadata."""
    if result.returncode != 0:
        log.debug("ffprobe exited %s: %s", result.returncode, (result.stderr or "").strip()[-300:])
        return {}
    return json.loads(result.stdout or "{}")


def probe(path: str | Path, timeout: int = 60, raise_on_timeout: bool = False) -> Probe:
    """The file's duration, codec and layout; an empty ``Probe()`` (duration 0) when ffprobe fails.

    Codec, sample rate and channels are the first *audio* stream's, the same stream the duration is
    read from, so they cannot describe a cover or attachment at index 0 (AB-MONO-b).

    With ``raise_on_timeout`` a timeout raises ProbeTimeout instead, so the caller can tell a file
    ffprobe answered about (and which has no duration) from one it never answered for."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                *MEDIA_INPUT,
                "-v",
                "error",
                "-show_entries",
                "format=duration,bit_rate:stream=codec_name,codec_type,duration,sample_rate,channels",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        data = _answer(result)
        fmt = data.get("format", {})
        streams = data.get("streams") or []
        audio = _first_audio_stream(streams)
        # 2026-12-17-support-12: no audio stream, no measurement - a video-only file's container
        # duration is not audio, so it reads as unmeasured (``ok`` False) rather than a playable book
        duration = (_audio_duration(audio) or float(fmt.get("duration") or 0)) if audio else 0.0
        return Probe(
            duration=duration,
            codec=audio.get("codec_name") or "",
            kbps=int(fmt.get("bit_rate") or 0) // 1000,
            sample_rate=str(audio.get("sample_rate") or ""),
            channels=str(audio.get("channels") or ""),
        )
    except subprocess.TimeoutExpired:
        if raise_on_timeout:
            log.warning("ffprobe timed out after %ss on %s", timeout, path)
            raise ProbeTimeout(path, timeout, "duration") from None
        log.warning("ffprobe timed out after %ss on %s: its duration is unknown", timeout, path)
        return Probe()
    except (subprocess.SubprocessError, ValueError, OSError):
        return Probe()


def probe_tags(path: str | Path, timeout: int = 30) -> dict[str, str]:
    """The file's embedded text tags (title, album, artist, album_artist, composer, ...).

    Keys are lower-cased (FLAC/Vorbis write ``TITLE``, MP4 writes ``title``); container
    (format) tags win over per-stream ones. {} when ffprobe fails or the file has none.
    """
    try:
        result = subprocess.run(
            [
                "ffprobe",
                *MEDIA_INPUT,
                "-v",
                "error",
                "-show_entries",
                "format_tags:stream_tags",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        data = _answer(result)
    except (subprocess.SubprocessError, ValueError, OSError):
        return {}
    tags: dict[str, str] = {}
    sources = [(s or {}).get("tags") or {} for s in (data.get("streams") or [])]
    sources.append((data.get("format") or {}).get("tags") or {})
    for source in sources:  # later sources (the format) overwrite stream tags
        if not isinstance(source, dict):
            continue
        for key, value in source.items():
            text = str(value or "").strip()
            if text:
                tags[str(key).lower()] = text
    return tags


#: probe_chapters / probe_streams read only container metadata, so a healthy run is
#: sub-second; the cap is for an ffprobe wedged on a dying NAS disk, which used to hold the
#: encoder (or the manual-action thread) forever
LIST_PROBE_TIMEOUT = 120


class ProbeTimeout(Exception):
    """ffprobe did not answer within its cap. Only raised on request (``raise_on_timeout=True``):
    by default a timeout reads as an empty list, which a caller cannot tell from a file that
    genuinely has no chapters / streams."""

    def __init__(self, path: str | Path, timeout: int, what: str):
        super().__init__(f"ffprobe {what} timed out after {timeout}s on {path}")
        self.path = str(path)
        self.timeout = timeout


def probe_chapters(path: str | Path, timeout: int = LIST_PROBE_TIMEOUT, raise_on_timeout: bool = False) -> list[dict]:
    """The file's chapters; [] when there are none, ffprobe's output is unreadable, it exited
    nonzero, could not be run, or timed out.

    With ``raise_on_timeout`` a timeout raises ProbeTimeout instead (and a launch error its own
    exception), so the caller can tell a file that answered "no chapters" from one that never answered."""
    try:
        result = subprocess.run(
            ["ffprobe", *MEDIA_INPUT, "-v", "error", "-show_chapters", "-of", "json", str(path)],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        if raise_on_timeout:
            log.warning("ffprobe -show_chapters timed out after %ss on %s", timeout, path)
            raise ProbeTimeout(path, timeout, "-show_chapters") from None
        # an empty answer reads as "no chapters" to the caller, so say why it is empty
        log.warning("ffprobe -show_chapters timed out after %ss on %s: treating it as no chapters", timeout, path)
        return []
    except (subprocess.SubprocessError, OSError) as exc:  # 2026-12-24-support-9: ffprobe not runnable
        if raise_on_timeout:  # the caller must tell "never answered" from "no chapters": it gets the error
            raise
        log.warning("ffprobe -show_chapters could not run on %s (%s): treating it as no chapters", path, exc)
        return []
    try:
        return _answer(result).get("chapters", []) or []
    except ValueError:
        return []


def probe_streams(path: str | Path, timeout: int = LIST_PROBE_TIMEOUT, raise_on_timeout: bool = False) -> list[dict]:
    """The file's streams; [] when ffprobe's output is unreadable, it exited nonzero, could not be
    run, or timed out (with ``raise_on_timeout``, a timeout raises ProbeTimeout and a launch error
    its own exception instead)."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                *MEDIA_INPUT,
                "-v",
                "error",
                "-show_entries",
                "stream=index,codec_type,codec_name,channels,bit_rate,duration:stream_disposition=attached_pic",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        if raise_on_timeout:
            log.warning("ffprobe -show_entries stream timed out after %ss on %s", timeout, path)
            raise ProbeTimeout(path, timeout, "-show_entries stream") from None
        log.warning("ffprobe -show_entries stream timed out after %ss on %s: treating it as no streams", timeout, path)
        return []
    except (subprocess.SubprocessError, OSError) as exc:  # 2026-12-24-support-9: ffprobe not runnable
        if raise_on_timeout:  # the caller must tell "never answered" from "no streams": it gets the error
            raise
        log.warning("ffprobe -show_entries stream could not run on %s (%s): no streams", path, exc)
        return []
    try:
        return _answer(result).get("streams", []) or []
    except ValueError:
        return []


#: reading every packet header of a long output (no decoding) takes seconds to a minute; the cap
#: is for a wedged ffprobe, like LIST_PROBE_TIMEOUT
PACKET_PROBE_TIMEOUT = 900


def finite_seconds(value) -> float:
    """``value`` as a positive, finite number of seconds, or 0.0 ("N/A", "nan", "inf", <= 0, junk)."""
    try:
        seconds = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return seconds if math.isfinite(seconds) and seconds > 0 else 0.0


def audio_packet_seconds(path: str | Path, timeout: int = PACKET_PROBE_TIMEOUT) -> float:
    """The first audio stream's length summed from its own packets; 0.0 when it cannot be read.

    2026-12-27-core-11: the independent measurement for an output whose audio stream reports no
    duration. The container's duration is never a substitute - a chapter track carries it to the
    planned length while the audio stops short. A packet whose duration is unreadable makes the
    whole answer 0.0 (unmeasured), never a shorter sum."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                *MEDIA_INPUT,
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "packet=duration_time",
                "-of",
                "csv=p=0",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        log.warning("ffprobe packet read timed out after %ss on %s: its audio length is unknown",
                    timeout, path)
        return 0.0
    except (subprocess.SubprocessError, OSError):
        return 0.0
    if result.returncode != 0:
        log.debug("ffprobe exited %s: %s", result.returncode, (result.stderr or "").strip()[-300:])
        return 0.0
    total = 0.0
    for line in (result.stdout or "").splitlines():
        line = line.strip().rstrip(",")
        if not line:
            continue
        try:
            seconds = float(line)
        except ValueError:  # "N/A"
            return 0.0
        if not math.isfinite(seconds) or seconds < 0:
            return 0.0
        total += seconds  # a zero-length packet adds nothing, and is no reason to refuse
    return finite_seconds(total)


def has_embedded_cover(path: str | Path) -> bool:
    return any(
        s.get("codec_type") == "video" and (s.get("disposition") or {}).get("attached_pic") == 1
        for s in probe_streams(path)
    )

"""Turn a book's state into "why is it like this" and "what should I do".

Kept separate from the web layer so it can be tested directly and reused by the CLI.

The copy here is operator-facing: plain sentences that say what happened, why the
book is in this state, and what pressing each button will do. Approved wording,
v0.12.3 - keep new strings in the same voice.
"""

from __future__ import annotations

import re

from . import provenance


def _n(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _hours_pair(note: str, detail: dict | None) -> tuple[float, float]:
    """(your files' hours, the catalog's hours); 0.0 for whichever is unknown."""
    detail = detail or {}
    match = detail.get("match") or {}
    src = detail.get("source") or {}
    hours = _n(src.get("hours")) or _n(detail.get("hours"))
    catalog_hours = _n(match.get("hours"))
    note = note or ""
    # rows recorded before the detail blob existed keep both numbers in the note
    if not catalog_hours:
        found = re.search(r"catalog\s+([\d.]+)\s*h", note, re.I)
        catalog_hours = _n(found.group(1)) if found else 0.0
    if not hours:
        found = re.search(r"runtime\s+([\d.]+)\s*h", note, re.I)
        hours = _n(found.group(1)) if found else 0.0
    return hours, catalog_hours


def _unreadable(note: str, detail: dict | None) -> tuple[int, int]:
    """(unreadable files, total source files) from the note; 0 for whichever is unknown."""
    found = re.search(r"(\d+)\s+unreadable", note or "", re.I)
    if not found:
        return 0, 0
    src = (detail or {}).get("source") or {}
    try:
        total = int(src.get("files") or 0)
    except (TypeError, ValueError):
        total = 0
    return int(found.group(1)), max(total, 0)


#: AB-NARRATOR-MATCH: provenance.narrator_conflict_note, the lead of a narrator hold's note
_NARRATOR_NOTE = re.compile(
    r"^this file is read by (?P<file>.+?), and (?P<asin>\S+) is read by (?P<catalog>.+?)\. "
    r"Is this the right recording\?",
    re.I,
)


def narrator_conflict(note: str, detail: dict | None) -> dict:
    """The narrator disagreement a held book was held for: {"file", "source", "asin", "catalog"},
    or {} when it was held for something else. The note must lead with the narrator question
    (pipeline holds on it first), so a hold that merely carries the evidence keeps its own reason."""
    note = (note or "").strip()
    found = _NARRATOR_NOTE.match(note)
    if not found:
        return {}
    conflict = ((detail or {}).get("match") or {}).get("narrator_conflict") or {}
    catalog = [str(n) for n in (conflict.get("catalog") or []) if n]
    if conflict.get("file") and catalog:
        return {"file": str(conflict["file"]), "source": str(conflict.get("source") or ""),
                "asin": str(conflict.get("asin") or found.group("asin")), "catalog": catalog}
    # a row without the detail blob still names both in its note
    return {"file": found.group("file"), "source": "", "asin": found.group("asin"),
            "catalog": [found.group("catalog")]}


def _readers(names) -> str:
    return " and ".join(names)


def download_conflict(note: str) -> list[tuple[str, str]]:
    """2027-01-01-ux-3: the (asin, title) pairs of the wishlist downloads that all landed in a held
    book's folder (provenance.conflict_note), or [] when it was held for something else."""
    if not provenance.is_conflict_note(note):
        return []
    return provenance.conflict_claims(note) or [("", "")]


def _claimed(pairs) -> str:
    """'"Private Vegas" (B0X) and "Vegas Nights" (B0Y)'; a title-less download is its ASIN alone."""
    names = [f'"{title}" ({asin})' if title else asin for asin, title in pairs if title or asin]
    if not names:
        return "more than one book"
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


# --- the one-line WHY cell and the "Needs you" groups (0.21.0) -----------------------------

#: the statuses that wait on the operator: the "Needs you" view lists exactly these
ATTENTION_STATUSES = ("failed", "held", "interrupted", "review")

#: status -> group title in the "Needs you" view
GROUP_TITLES = {"failed": "Conversion failed", "held": "Held", "interrupted": "Stopped", "review": "Review"}

_RUNTIME_HEADER = (
    "Your files and Audible's runtime disagree by more than your 15 % tolerance. That gap "
    "usually means a different edition (radio drama, abridged, omnibus) or missing files."
)

#: short-reason key -> (group title, the one sentence under the group header)
GROUP_REASONS = {
    "damaged_files": (
        "Review",
        "Some of your source files can't be read. Replace or re-rip them, then press Convert.",
    ),
    "not_on_audible": (
        "Review",
        "We couldn't find these books on Audible. Converting needs an Audible entry, so paste "
        "the right ASIN for each one - or leave it here in Review.",
    ),
    "collection": (
        "Review",
        "These folders look like several books bundled together. Split them into one folder per book.",
    ),
    "low_match": (
        "Review",
        "The folder name and the Audible entry disagree on these books. Check the match before "
        "anything is written.",
    ),
    "medium_match": (
        "Review",
        "We found these books on Audible, but the match isn't sure enough to convert on its own. "
        "Check the cover and title, then convert.",
    ),
    "check_match": ("Review", "These books are waiting for your OK before they convert."),
    "unsafe_name": (
        "Held",
        "A file or folder name has a line break or another unsafe character in it. Rename it on "
        "the share, then press Check match.",
    ),
    "incomplete_book": (
        "Held",
        "A disc or part of these books is missing or could not be read. Check the folders on the "
        "share, then press Check match.",
    ),
    "no_catalog_match": (
        "Held",
        "Nothing in the catalog looked like these folders. Find the book on Audible and paste its ASIN.",
    ),
    "narrator_conflict": (
        "Held",
        "Your files name a different narrator than the Audible edition we found. Choose the "
        "edition that matches your recording before anything is written.",
    ),
    "download_conflict": (
        "Held",
        "More than one wishlist download landed in the same folder, so Audiobind can't tell which "
        "book it holds. Paste the ASIN of the book that is really there and press Choose the exact "
        "Audible edition.",
    ),
    "runtime_short": ("Held", _RUNTIME_HEADER),
    "runtime_long": ("Held", _RUNTIME_HEADER),
    "runtime_gap": ("Held", _RUNTIME_HEADER),
    "encoder_error": (
        "Conversion failed",
        "Open the book to see what Audiobind recorded. Convert runs it again.",
    ),
    "encoder_killed": (
        "Conversion failed",
        "The conversion was stopped. Open the book to see what Audiobind recorded.",
    ),
    "unmeasured": (
        "Held",
        "Audiobind could not measure a file in these books, so nothing was converted. Replace or "
        "re-rip that file, then press Convert.",
    ),
    "stopped": (
        "Stopped",
        "These conversions were stopped part way. Nothing broken reached your library; Convert "
        "starts them over.",
    ),
}


#: C4: the note is the evidence. B2's refusal note (encode.unmeasured_reason), alone on an older
#: failed row or after C3's lead line on a held one (pipeline.UNMEASURED_HELD)
_UNMEASURED_FAILED = "ffprobe could not read "
_UNMEASURED_HELD = "Not converted: one file could not be measured"
_UNMEASURED_NAMES = re.compile(r"ffprobe could not read (.+?), so the book's length is unknown")
#: B3: an ffmpeg ended by a signal (encode.killed_by_signal)
_SIGNALLED = re.compile(r"ffmpeg was killed by (SIG[A-Z0-9]+|signal \d+)")


def _refused_unmeasured(note: str) -> bool:
    return note.startswith(_UNMEASURED_FAILED) or note.startswith(_UNMEASURED_HELD)


def _signal_name(note: str) -> str:
    found = _SIGNALLED.search(note)
    return found.group(1) if found else ""


def group_order() -> tuple:
    """The "Needs you" groups, most severe first."""
    return ("failed", "held", "interrupted", "review")


def short_reason(status, confidence="", note="", detail=None) -> tuple[str, str]:
    """(key, label) for the one-line WHY cell. Label is 2-6 words, plain words, no codes."""
    status = (status or "").lower()
    confidence = (confidence or "").upper()
    note = (note or "").strip()
    lower = note.lower()
    if status in ("failed", "held") and _refused_unmeasured(note):
        # ffmpeg never started: Audiobind declined to convert what it could not check
        return "unmeasured", "Couldn't measure a file"
    if status == "failed":
        if _signal_name(note):
            return "encoder_killed", "Encoder was stopped"
        return "encoder_error", "Conversion failed"
    if status == "interrupted" and provenance.is_unreachable_note(note):
        return "catalogue_unreachable", "Catalogue unreachable"
    if status == "interrupted":
        return "stopped", "Stopped part way"
    if status == "review":
        if re.search(r"\d+\s+unreadable", lower):
            return "damaged_files", "Damaged files"
        if confidence == "NONE":
            return "not_on_audible", "Not on Audible"
        if confidence == "COLLECTION":
            return "collection", "Looks like a collection"
        if confidence == "LOW":
            return "low_match", "Low match"
        if confidence == "MEDIUM":
            return "medium_match", "Medium match"
        return "check_match", "Check the match"
    if status == "held":
        if lower.startswith("unsafe file name"):
            return "unsafe_name", "Unsafe file name"
        if lower.startswith("incomplete book"):
            # 2026-12-24-support-2: an unreadable or missing disc, never a runtime question
            return "incomplete_book", "Disc or part missing"
        if lower.startswith("no catalog match"):
            return "no_catalog_match", "No catalog match"
        if download_conflict(note):
            # 2027-01-01-ux-3: held before any match - which book is in the folder, not its length
            return "download_conflict", "Downloads share a folder"
        if narrator_conflict(note, detail):
            # held for a different recording, not for its length
            return "narrator_conflict", "Different narrator"
        if re.search(r"\d+\s+unreadable", lower):
            # a damaged rip, not an edition question (0.21.0: never blamed on the edition)
            return "damaged_files", "Damaged files"
        hours, catalog_hours = _hours_pair(note, detail)
        if hours and catalog_hours and hours != catalog_hours:
            pct = round(abs(hours - catalog_hours) / catalog_hours * 100)
            if hours < catalog_hours:
                return "runtime_short", f"Runtime {pct}% short"
            return "runtime_long", f"Runtime {pct}% long"
        return "runtime_gap", "Runtime differs"
    return "converted", ""


def reason_numbers(status, confidence="", note="", detail=None) -> str:
    """The specific numbers beside the WHY label ("1.38 h vs 7.72 h · 82% short"); may be empty."""
    key, _label = short_reason(status, confidence, note, detail)
    hours, catalog_hours = _hours_pair(note or "", detail)
    both = bool(hours and catalog_hours)
    pair = f"{hours:.2f} h vs {catalog_hours:.2f} h" if both else ""
    if key in ("runtime_short", "runtime_long"):
        return pair
    if key == "narrator_conflict":
        conflict = narrator_conflict(note, detail)
        return f"{conflict['file']} vs {_readers(conflict['catalog'])}"
    if key == "download_conflict":
        return " vs ".join(title or asin for asin, title in download_conflict(note) if title or asin)
    if key == "damaged_files":
        bad, _total = _unreadable(note or "", detail)
        parts = [f"{bad} file{'' if bad == 1 else 's'} unreadable"] if bad else []
        if both and (status or "").lower() == "held":
            delta = hours - catalog_hours
            pct = round(abs(delta) / catalog_hours * 100)
            parts += [pair, f"{pct}% {'long' if delta > 0 else 'short'}"]
        return " · ".join(parts)
    return ""


def explain(
    status: str, confidence: str, note: str = "", detail: dict | None = None, tier: str = "high"
) -> tuple[str, str]:
    """Return (why, what_to_do) in plain English for one unit."""
    why, what = _explain_base(status, confidence, note, detail, tier)
    match = (detail or {}).get("match") or {}
    pin = str(match.get("asin_pin_failed") or "").strip()
    if pin:
        why = (
            f"The ASIN you set ({pin}) is not in Audible's catalog - nothing is published "
            f"under it - so nothing was matched. {why}"
        )
        what = what + " The ASIN you set stays saved until you replace it with a live one."
    conflict = match.get("asin_hint_conflict") or {}
    if conflict.get("asin") and conflict.get("title") and match.get("title"):
        why += (
            f' The ASIN in your folder name, {conflict["asin"]} ({conflict["title"]}), '
            f'belongs to a different book than the suggested match ({match["title"]}).'
        )
    return why, what


def _explain_base(
    status: str, confidence: str, note: str = "", detail: dict | None = None, tier: str = "high"
) -> tuple[str, str]:
    """The status-specific explanation, without the hand-set-ASIN annotation."""
    detail = detail or {}
    note = (note or "").strip()
    hours, catalog_hours = _hours_pair(note, detail)

    if status == "converted":
        out = detail.get("output") or {}
        chapters = out.get("chapters")
        tail = f" with {chapters} chapters" if chapters else ""
        return (f"Converted and filed in your library{tail}.", "Nothing to do. It's already on your shelf.")

    if status == "ready":
        return (
            "This book passed every check. Preview library conversions is on, so no files were written.",
            "Turn off Preview library conversions in Library, then press Scan for new books or Convert.",
        )

    if status == "gone":
        return (
            "The saved source path is missing.",
            "A scan restores the previous status when the source returns.",
        )

    if status == "interrupted" and provenance.is_unreachable_note(note):
        return (
            "The catalogue could not be reached, so this book's edition could not be looked up. "
            "Nothing was changed and the edition we downloaded is still the one kept for this book.",
            "Nothing to do - it is checked again on the next scan.",
        )
    if status == "interrupted":
        return (
            "The encoding was stopped partway through. The half-written file was thrown "
            "away, so nothing broken reached your library.",
            "Press Convert - it starts over from the beginning.",
        )

    if status in ("failed", "held") and _refused_unmeasured(note):
        names = _UNMEASURED_NAMES.search(note)
        what_file = names.group(1) if names else "one of your files"
        return (
            f"Audiobind could not measure {what_file}, so it had no length to check a converted "
            "copy against - nothing was converted.",
            "Replace or re-rip that file, then press Convert."
            + (" Audiobind also checks it again on the next scan." if status == "held" else ""),
        )

    signal_name = _signal_name(note) if status == "failed" else ""
    if signal_name == "SIGKILL":
        return (
            "ffmpeg was stopped part way by the system (SIGKILL), so nothing was converted. The "
            "system may have run out of memory.",
            "Check the server's free memory (stop other heavy jobs, or give the container more), "
            "then press Convert. If it stops again, check the container log.",
        )
    if signal_name:
        return (
            f"ffmpeg was stopped part way by {signal_name}, so nothing was converted. Something "
            "outside the conversion stopped it, such as a container restart or shutdown.",
            "Press Convert. If it stops again, check the container log.",
        )

    if status == "failed":
        reason = note or "the encoder returned an error"
        return (
            f"Conversion failed. Recorded error: {reason}.",
            "Check the error, then press Convert to try again.",
        )

    if status == "held" and note.startswith("unsafe file name"):
        return (
            f"Held: {note[len('unsafe file name: '):] or 'a file or folder name is unsafe'}. "
            "Audiobind won't hand a name with a line break or NUL byte to ffmpeg - it could "
            "smuggle extra instructions into the merge.",
            "Rename the file or folder on the share (no line breaks), then press Check match.",
        )

    if status == "held" and note.startswith("incomplete book: could not read"):
        return (
            f"Held: Audiobind {note[len('incomplete book: '):]}, so some of this book's files "
            "may be missing. Converting now could publish a book with a disc left out.",
            "Check the folder on the share (permissions, a dropped mount), then press Check match.",
        )

    if status == "held" and note.startswith("incomplete book"):
        return (
            f"Held: {note[len('incomplete book: '):] or 'a part is missing'}. The parts on disk skip a "
            "number, so the book may have a disc left out.",
            "Add the missing part and press Check match, or press Convert if nothing is missing.",
        )

    if status == "held" and note.startswith("no catalog match"):
        return (
            f"{note[0].upper()}{note[1:]}. Nothing in the catalog looked like this folder's title, "
            "so no other book's title was put on it.",
            "Find the book on Audible, paste its ASIN and press Choose the exact Audible edition.",
        )

    claims = download_conflict(note) if status == "held" else []
    if claims:
        # 2027-01-01-ux-3: never "Sure the files are complete? Press Convert." - the open question
        # is which book the folder holds, and Convert does not answer it
        return (
            f"More than one wishlist download landed in this folder: {_claimed(claims)}. Audiobind "
            "can't tell which of these books the files are, so nothing was matched and no ASIN was "
            "set - this is a question of which book the folder holds, not of its runtime.",
            "Check which book the files really are, paste its ASIN and press Choose the exact "
            "Audible edition.",
        )

    conflict = narrator_conflict(note, detail) if status == "held" else {}
    if conflict:
        mine, asin, theirs = conflict["file"], conflict["asin"], _readers(conflict["catalog"])
        where = {"name": " (from the folder name)", "tags": " (from the files' tags)"}.get(
            conflict["source"], ""
        )
        return (
            f"Your files are read by {mine}{where}, but the Audible edition we found, {asin}, is "
            f"read by {theirs}. A different narrator means a different recording, so this is a "
            "question of which edition you have - the runtime is not what held it.",
            f"Paste the ASIN of the edition read by {mine} and press Choose the exact Audible edition. "
            f"Sure your copy is the one read by {theirs}? Press Convert to keep {asin}.",
        )

    if status == "held":
        options = (
            "Sure the files are complete? Press Convert. Wrong edition in the "
            "catalog? Paste the right ASIN and press Choose the exact Audible edition."
        )
        bad, total = _unreadable(note, detail)
        if bad:
            # a damaged rip is the cause, not the edition: say so and never blame the edition
            if bad == 1 and total:
                lead = f"One of your {total} source files can't be read"
            elif bad > 1 and total:
                lead = f"{bad} of your {total} source files can't be read"
            elif bad > 1:
                lead = f"{bad} source files can't be read"
            else:
                lead = "One source file can't be read"
            if catalog_hours and hours:
                delta = hours - catalog_hours
                pct = abs(delta) / catalog_hours * 100
                why = (
                    f"{lead}, which probably explains why your files run {hours:.2f} hours when "
                    f"Audible lists {catalog_hours:.2f} for this edition "
                    f"({pct:.0f}% {'longer' if delta > 0 else 'shorter'})."
                )
            else:
                why = f"{lead}."
            return why, options
        if catalog_hours and hours:
            delta = hours - catalog_hours
            pct = abs(delta) / catalog_hours * 100
            why = (
                f"Your files run {hours:.2f} hours, but Audible lists {catalog_hours:.2f} for "
                f"this edition - {pct:.0f}% {'longer' if delta > 0 else 'shorter'}."
            )
        else:
            why = note or "The runtime does not match the catalog entry."
        return (
            why + " That gap usually means a different edition (radio drama, abridged, "
            "omnibus) or missing files.",
            options,
        )

    if status == "review":
        lower = note.lower()
        unreadable = re.search(r"(\d+)\s+unreadable", lower)
        if unreadable:
            return (
                f"{unreadable.group(1)} source files are damaged or in a format we can't read.",
                "Replace or re-rip those files, then press Convert. Converting before that won't "
                "help - it hits the same broken file.",
            )
        if confidence == "NONE":
            return (
                "We couldn't find this book on Audible, so there's nothing trustworthy to label it with.",
                "Converting needs an Audible entry to label the book with - it can't go ahead on "
                "the folder name alone. Find the book on Audible, paste its ASIN and press Choose "
                "the exact Audible edition, or leave it here in Review.",
            )
        if confidence == "COLLECTION":
            return (
                "This folder looks like several books bundled together, not one title.",
                "Split it into one folder per book and press Scan for new books. If this row offers "
                "Split into books…, it shows the books in this folder and splits it without moving "
                "anything - or set it to one exact Audible entry: paste its ASIN and press Choose the "
                "exact Audible edition.",
            )
        if confidence == "LOW":
            return (
                "The match we found isn't trustworthy - the folder name and the Audible entry disagree.",
                "Paste the correct ASIN and press Choose the exact Audible edition. Sure the title is right? "
                "Press Convert - it skips the check.",
            )
        low_tier = (tier or "high").lower()
        if low_tier == "off":
            return (
                "We found the Audible entry for this book and it matched, but "
                "auto-convert is off - every conversion waits for your OK.",
                "Cover and title below look right? Press Convert. Want to "
                "keep this match? Open Choose the exact Audible edition.",
            )
        return (
            note
            or (
                "We found the Audible entry for this book, but the match is only "
                "Medium Confidence - the folder name and the listing don't line up "
                f"exactly. Auto-convert is set to {low_tier.capitalize()}, so anything less than a sure "
                "match waits for your OK."
            ),
            "Cover and title below look right? Press Convert. Want to keep this "
            "match? Open Choose the exact Audible edition.",
        )

    return (note or "We haven't looked at this book yet.", "Press Scan for new books and we'll take a look.")

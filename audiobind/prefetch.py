"""Look ahead one book: do the next unit's catalog work while the current one encodes.

An encode is minutes of CPU; the catalog search and the chapter fetch that follow it are seconds
of waiting on someone else's API. Doing the next book's lookups in a background thread while
ffmpeg is busy removes that wait from the main loop entirely.

Three rules this module exists to keep:

* **One lookahead unit.** Never a queue of threads - exactly one in flight, and a second request
  while it runs is dropped.
* **It cannot hurt the encode.** Everything the thread does is wrapped: a failure is logged and
  forgotten, the normal path simply fetches again.
* **It cannot corrupt the state.** The thread only *reads* State, through the same RLock as
  everyone else, and writes nothing. The prefetched payload lands in the catalog's URL cache,
  which is where the pipeline already looks, so the main loop picks it up by itself.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from . import catalog, encode, matching
from .config import effective_val
from .control import CONTROL
from .units import BookUnit

log = logging.getLogger("audiobind")

#: statuses that mean "already decided" - the daemon skips these, so prefetching them is waste
DECIDED = ("converted", "held", "failed", "review", "gone")


def refused_unmeasured(previous) -> bool:
    """C3: the row was held by the B2 refusal (pipeline.record's ``unmeasured`` flag), not by a
    decision the owner has to make. Read from the detail, never from the note text."""
    try:
        detail = json.loads(previous.detail or "{}")
    except (TypeError, ValueError):
        return False
    return isinstance(detail, dict) and detail.get("unmeasured") is True


def already_decided(previous) -> bool:
    """True when a normal (non-forced) scan has nothing new to do for this row.

    A "ready" row whose requested files all exist was published before - re-matching it
    against the catalog every scan only costs lookups. A dry-run "ready" row (no output)
    is not skipped: it must convert once dry run is switched off. Neither is one that kept
    a published file while a requested sibling format is still missing (2026-12-27-core-6:
    a dry run of an M4B -> M4B + MP3 upgrade records the M4B, and the MP3 is still owed).
    """
    if previous.status == "held" and refused_unmeasured(previous):
        # C3: B2 declined to verify it - checked again, so a replaced file is picked up
        return False
    if previous.status in DECIDED:
        return True
    if previous.status == "ready" and previous.output and not CONTROL.dry_run:
        primary = Path(previous.output)
        formats = encode.formats_for(effective_val("output_format"))
        return primary.exists() and all(primary.with_suffix(f".{fmt}").exists() for fmt in formats)
    return False


def next_eligible(state, units: list[BookUnit], after_index: int, force: bool = False):
    """The next unit the daemon would actually work on, or None."""
    for unit in units[after_index + 1 :]:
        if force:
            return unit
        try:
            previous = state.get(unit.state_key)
        except Exception:  # noqa: BLE001 - never break the caller
            return None
        if previous and already_decided(previous):
            continue
        return unit
    return None


class Prefetcher:
    """Runs at most one catalog lookahead at a time."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        #: set inside the lock *before* the thread starts; is_alive() is False until then,
        #: which would otherwise let a second caller slip past and start a second lookahead
        self._running = False
        self._current: str = ""
        #: counters, for the tests and for anyone reading the logs
        self.started = 0
        self.completed = 0
        self.failed = 0
        self.skipped = 0

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._running

    @property
    def current(self) -> str:
        with self._lock:
            return self._current

    def schedule(self, state, unit: BookUnit | None) -> bool:
        """Start a lookahead for ``unit``. False when one is already running or there is nothing."""
        if unit is None:
            return False
        with self._lock:
            if self._running:
                self.skipped += 1
                return False
            self._running = True
            self._current = unit.state_key
            self.started += 1
            thread = threading.Thread(target=self._run, args=(state, unit), name="prefetch", daemon=True)
            self._thread = thread
            # started while holding the lock: the flag and the thread must not disagree
            thread.start()
        return True

    def join(self, timeout: float | None = None) -> None:
        """Wait for the in-flight lookahead. Only the tests and a clean shutdown need this."""
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _run(self, state, unit: BookUnit) -> None:
        try:
            self._prefetch(state, unit)
            self.completed += 1
            log.debug("prefetched catalog data for %s", unit.state_key)
        except Exception as exc:  # noqa: BLE001 - must never reach the encode
            self.failed += 1
            log.debug("prefetch for %s failed, the normal path will retry: %s", unit.state_key, exc)
        finally:
            with self._lock:
                self._current = ""
                self._running = False

    @staticmethod
    def _prefetch(state, unit: BookUnit) -> None:
        """The actual lookups. Read-only against State; results land in the catalog cache."""
        asin_override = state.get_asin_override(unit.state_key)
        match = matching.match_unit(unit, asin_override)
        if not match.product:
            return
        # the audit only fetches chapters for a tier it would convert, so mirror that
        if match.confidence in ("HIGH", "MEDIUM"):
            catalog.chapters(match.asin)
            catalog.book(match.asin)


#: the daemon's single lookahead
PREFETCH = Prefetcher()

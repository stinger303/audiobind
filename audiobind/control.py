"""Shared run controls, driven by the status page.

The daemon asks this object whether it may start another book, whether writes are allowed, and
the web handlers flip those switches at runtime. Nothing here touches the filesystem -
persistence lives in State.set_meta() ("paused", "dry_run", "watcher_dry_run"), so a restart keeps your choices.

Three ways to intervene, and they are not the same thing:

* **pause**   - finish the book being converted, then start nothing new.
* **stop**    - abort the current conversion, including any running ffmpeg. Unpublished files
                are discarded, and the book is retried on the next scan after resuming.
* **dry run** - decide everything, write nothing.
"""

from __future__ import annotations

import logging
import subprocess
import threading
import time

from .config import CONFIG


class Stopped(Exception):
    """Raised when the operator aborts the conversion that is currently running.

    2026-12-22-core-10: it carries the generation of the Stop it answers, so the handler that
    catches it can tell whether a Resume has happened since (see Control.hold_after_stop)."""

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.generation = CONTROL.stop_generation


#: at most one encode-progress heartbeat this often (each one is a small DB write)
HEARTBEAT_EVERY_S = 30.0

#: AB-CLAIM-RACE-PROD: begin_delete's answer when the same book's delete is already in flight.
#: /api/unit answers it as done (200, already "deleting"), not as a refusal.
DELETE_IN_FLIGHT = "this book is already being deleted"


class ModeSaveError(Exception):
    """A runtime switch could not be saved, so it was not applied: the running state is still
    the last one that was saved."""


class Control:
    def __init__(self) -> None:
        #: P2-2: ONE lock for pause / stop / the two dry-run switches. A change takes it, saves the
        #: desired mode, and only then applies it; readers take it too, so nobody sees half a change.
        #: Re-entrant because describe() and the appliers read the properties while holding it.
        self._mode_lock = threading.RLock()
        self._scan = threading.Event()
        self._paused = threading.Event()
        self._stop = threading.Event()
        #: 2026-12-22-core-10: bumped (under _mode_lock) by every Stop and every Resume;
        #: _stop_gen is the value the latest Stop set. A Stopped handler re-applies the hold only
        #: while the two still agree, so an old Stop cannot undo a newer Resume.
        self._mode_gen = 0
        self._stop_gen = 0
        #: 2026-12-27-core-3: a conversion attempt is running (begin_unit .. end_unit), and a Stop
        #: cancelled it. Recorded before the Stop terminates the attempt's ffmpeg and kept until the
        #: attempt ends, so a Resume clearing _stop cannot make the killed process read as a failure.
        self._attempt_active = False
        self._attempt_cancelled = False
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        #: None = use the DRY_RUN env default; True/False = the user chose in the web UI
        self._dry_run: bool | None = None
        #: the acquisition watcher's own switch, never read by the pipeline; None = WATCH_DRY_RUN default
        self._watcher_dry_run: bool | None = None
        self.current_unit: str = ""
        #: the catalog title of the book being encoded ("" = name it from current_unit)
        self.current_title: str = ""
        #: live encode progress: {"percent", "elapsed", "eta", "speed"}
        self.progress: dict = {}
        #: live scan progress for the status page's busy indicator
        self._scanning = False
        self._scan_done = 0
        self._scan_total = 0
        self._scan_force = False
        #: manually requested conversions waiting for the one-at-a-time encoder
        self._queue: list[str] = []
        #: QD-FIX F2: the token of the claim each queued book holds, so a release names its own claim
        self._queue_tokens: dict[str, int] = {}
        self._next_token = 0
        self._deleting: set[str] = set()
        self._auditing: set[str] = set()
        #: called (throttled) from encode progress so a long encode keeps the healthcheck fresh
        self._heartbeat = None
        self._heartbeat_at = 0.0

    # ---------------------------------------------------------------- pause
    @property
    def paused(self) -> bool:
        with self._mode_lock:
            return self._paused.is_set()

    def pause(self) -> None:
        with self._mode_lock:
            self._paused.set()

    def resume(self) -> None:
        with self._mode_lock:
            self._mode_gen += 1
            self._paused.clear()
            self._stop.clear()
        self.request_scan()  # resuming should not wait for the next interval

    # ------------------------------------------- P2-2: the one coordinator for saved switches
    # pause()/resume()/set_dry_run()/set_watcher_dry_run() only APPLY a mode (the daemon uses them
    # to restore what was saved). A change made from the UI goes through the three change_*
    # methods: save first, apply only when the save worked, all under _mode_lock.
    def _persist(self, state, key: str, value: bool) -> None:
        try:
            state.set_meta(key, value)
        except Exception as exc:  # noqa: BLE001 - any failed save means "not applied"
            logging.getLogger("audiobind").error("could not save the %s setting: %s", key, exc)
            raise ModeSaveError(f"could not save the setting ({exc}); nothing was changed") from exc

    def change_paused(self, state, paused: bool) -> None:
        with self._mode_lock:
            self._persist(state, "paused", bool(paused))
            if paused:
                self.pause()
            else:
                self.resume()

    def change_stop(self, state) -> None:
        """Stop = hold + abort the running ffmpeg. The hold is saved and applied under the lock;
        the (slow) process termination happens after it is released."""
        with self._mode_lock:
            self._persist(state, "paused", True)
            self._begin_stop()
            with self._lock:
                proc = self._proc
        self._terminate(proc)

    def change_dry_run(self, state, key: str, value: bool) -> None:
        """``key`` is "dry_run" (the pipeline) or "watcher_dry_run" (acquisition only)."""
        if key not in ("dry_run", "watcher_dry_run"):
            raise ValueError(key)
        with self._mode_lock:
            self._persist(state, key, bool(value))
            if key == "dry_run":
                self.set_dry_run(value)
            else:
                self.set_watcher_dry_run(value)

    # ---------------------------------------------------------------- stop
    def stop(self) -> None:
        """Abort the running conversion immediately, then hold.

        2026-12-22-core-10: the hold is applied with the stop, under _mode_lock, before the slow
        termination - not after it, where it could land on top of a Resume made meanwhile."""
        with self._mode_lock:
            self._begin_stop()
            with self._lock:
                proc = self._proc
        self._terminate(proc)

    def _begin_stop(self) -> None:
        """Set stop + hold as one new generation. Caller holds _mode_lock."""
        self._mode_gen += 1
        self._stop_gen = self._mode_gen
        if self._attempt_active:
            self._attempt_cancelled = True  # 2026-12-27-core-3: before anything is terminated
        self._stop.set()
        self._paused.set()

    @property
    def stop_generation(self) -> int:
        """The generation of the latest Stop (captured by every Stopped raised)."""
        with self._mode_lock:
            return self._stop_gen

    def hold_after_stop(self, generation: int | None) -> bool:
        """Re-apply the hold for an interrupted conversion - but only while the Stop it answers is
        still the latest mode change. A Resume (or a newer Stop) since then wins; returns whether
        the hold was applied."""
        with self._mode_lock:
            if generation is not None and generation != self._mode_gen:
                return False
            self._paused.set()
            return True

    @staticmethod
    def _terminate(proc) -> None:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()

    @property
    def stop_requested(self) -> bool:
        """A Stop is pending, or one cancelled the running attempt (2026-12-27-core-3: a Resume
        clears the first but not the second - the attempt it killed still ends as stopped).

        Lock-free on purpose: it is read inside state.publication_lock(), and change_stop holds
        _mode_lock while it writes through State. _begin_stop sets the record before _stop."""
        return self._attempt_cancelled or self._stop.is_set()

    def clear_stop(self) -> None:
        with self._mode_lock:
            self._stop.clear()
            self._attempt_cancelled = False

    # ---------------------------------------------------------------- current book
    @property
    def running(self) -> bool:
        return bool(self.current_unit)

    def begin_unit(self, name: str, title: str = "") -> None:
        with self._mode_lock:  # 2026-12-27-core-3: a new attempt, with no cancellation yet
            self._attempt_active = True
            self._attempt_cancelled = False
        self.current_unit = name
        self.current_title = title or ""
        self.progress = {}
        self.dequeue(name)

    def begin_delete(self, rel: str) -> str:
        """Acquire the per-unit delete claim, or return the reason it is busy."""
        with self._lock:
            if self.current_unit == rel:
                return "cannot delete a book that is currently encoding"
            if rel in self._queue or rel in self._auditing:
                return "this book is being checked or waiting for a manual action"
            if rel in self._deleting:
                return DELETE_IN_FLIGHT
            self._deleting.add(rel)
            return ""

    def end_delete(self, rel: str) -> None:
        with self._lock:
            self._deleting.remove(rel)

    def deleting(self, rel: str) -> bool:
        with self._lock:
            return rel in self._deleting

    def claims(self) -> dict:
        """Snapshot of the per-unit delete and audit claims (AB-TEST-CLAIM-LEAK: the test harness
        proves on teardown that a test released every claim it took)."""
        with self._lock:
            return {"deleting": sorted(self._deleting), "auditing": sorted(self._auditing)}

    def reset_claims(self) -> None:
        """Drop every delete and audit claim. Test isolation only: the daemon never calls this."""
        with self._lock:
            self._deleting.clear()
            self._auditing.clear()

    def begin_audit(self, rel: str, *, manual: bool = False) -> bool:
        with self._lock:
            if rel in self._deleting or rel in self._auditing or (not manual and rel in self._queue):
                return False
            self._auditing.add(rel)
            return True

    def end_audit(self, rel: str) -> None:
        with self._lock:
            self._auditing.remove(rel)

    # ---------------------------------------------------------------- queue
    def _claim(self, rel: str) -> int:
        """Append ``rel`` under a fresh token (caller holds the lock). Tokens start at 1, so truthy."""
        self._next_token += 1
        self._queue.append(rel)
        self._queue_tokens[rel] = self._next_token
        return self._next_token

    def enqueue(self, rel: str) -> None:
        """Mark a manually requested conversion as waiting for the encoder."""
        with self._lock:
            if rel not in self._queue:
                self._claim(rel)

    def try_enqueue(self, rel: str) -> int:
        """Queue ``rel`` unless it is already waiting (atomic check-and-add).

        Returns the claim's token (a positive int), or 0 when refused. QD-FIX F2: hand the token
        back to ``dequeue`` so a release can only ever remove the claim it took."""
        with self._lock:
            if rel in self._queue or rel in self._deleting or rel in self._auditing:
                return 0
            return self._claim(rel)

    def dequeue(self, rel: str, token: int | None = None) -> None:
        """Take ``rel`` off the queue. With ``token``, only if the claim there is still that one:
        a late release for an earlier request must not remove a newer request's claim."""
        with self._lock:
            if rel not in self._queue:
                return
            if token is not None and self._queue_tokens.get(rel) != token:
                return
            self._queue.remove(rel)
            self._queue_tokens.pop(rel, None)

    def queue_snapshot(self) -> dict:
        with self._lock:
            return {"units": list(self._queue), "count": len(self._queue)}

    def end_unit(self) -> None:
        with self._mode_lock:  # 2026-12-27-core-3: the attempt has exited; its record goes with it
            self._attempt_active = False
            self._attempt_cancelled = False
        self.current_unit = ""
        self.current_title = ""
        self.progress = {}

    def set_progress(self, **values) -> None:
        self.progress = values
        self._beat()

    def set_heartbeat(self, fn) -> None:
        """Install (or with None, remove) the callable an encode's progress keeps alive."""
        self._heartbeat = fn
        self._heartbeat_at = 0.0

    def _beat(self) -> None:
        fn = self._heartbeat
        if fn is None:
            return
        now = time.monotonic()
        if self._heartbeat_at and now - self._heartbeat_at < HEARTBEAT_EVERY_S:
            return
        self._heartbeat_at = now
        try:
            fn()
        except Exception:  # noqa: BLE001 - a heartbeat must never break an encode
            logging.getLogger("audiobind").debug("heartbeat failed", exc_info=True)

    def clear_progress(self) -> None:
        self.progress = {}

    def attach_process(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._proc = proc
        if self.stop_requested:  # stop arrived between the check and the spawn
            proc.terminate()

    def detach_process(self) -> None:
        with self._lock:
            self._proc = None

    # ---------------------------------------------------------------- dry run
    @property
    def dry_run(self) -> bool:
        """Effective dry-run state: the UI override wins over the DRY_RUN environment."""
        with self._mode_lock:
            return CONFIG.dry_run if self._dry_run is None else self._dry_run

    def set_dry_run(self, value: bool) -> None:
        with self._mode_lock:
            self._dry_run = bool(value)

    @property
    def dry_run_source(self) -> str:
        with self._mode_lock:
            return "default" if self._dry_run is None else "set in UI"

    # ------------------------------------------------- watcher dry run (separate switch)
    @property
    def watcher_dry_run(self) -> bool:
        """Acquisition only: search and decide, never download. Independent of dry_run."""
        with self._mode_lock:
            return CONFIG.watch_dry_run if self._watcher_dry_run is None else self._watcher_dry_run

    def set_watcher_dry_run(self, value: bool) -> None:
        with self._mode_lock:
            self._watcher_dry_run = bool(value)

    @property
    def watcher_dry_run_source(self) -> str:
        with self._mode_lock:
            return "default" if self._watcher_dry_run is None else "set in UI"

    # ---------------------------------------------------------------- scan progress
    def begin_scan(self, total: int) -> None:
        with self._lock:
            self._scanning = True
            self._scan_done = 0
            self._scan_total = int(total)

    def scan_tick(self, done: int) -> None:
        with self._lock:
            self._scan_done = int(done)

    def end_scan(self) -> None:
        with self._lock:
            self._scanning = False
            self._scan_done = 0
            self._scan_total = 0

    @property
    def scanning(self) -> bool:
        with self._lock:
            return self._scanning

    def scan_progress(self) -> dict:
        with self._lock:
            return {"scanning": self._scanning, "done": self._scan_done, "total": self._scan_total}

    # ---------------------------------------------------------------- scan
    def request_scan(self, force: bool = False) -> None:
        """Ask for a pass. ``force`` re-audits books that already have a verdict.

        Requests coalesce: the flag is one Event, so any number of requests before the daemon reads it
        (or during a pass) are exactly one more pass. A plain request never cancels a pending ``force``,
        so a finished download cannot downgrade the owner's deliberate Re-match all."""
        with self._lock:  # 2026-12-20-core-11: flag and event move together, see consume_scan
            self._scan_force = self._scan_force or bool(force)
            self._scan.set()

    def scan_requested(self) -> bool:
        return self._scan.is_set()

    @property
    def scan_force(self) -> bool:
        """One-shot: the next pass re-audits decided books, then the flag resets."""
        with self._lock:
            force = self._scan_force
            self._scan_force = False
            return force

    def consume_scan(self) -> bool:
        """Take the pending request for the pass about to start: clear it, return and reset its force flag.

        2026-12-20-core-11: one lock covers both, as in ``request_scan``, so a request is either wholly in
        this pass or wholly pending for the next. Reading ``scan_force`` and then ``clear_scan`` separately
        let a Re-match all landing in between be erased until the next scheduled scan."""
        with self._lock:
            self._scan.clear()
            force = self._scan_force
            self._scan_force = False
            return force

    def clear_scan(self) -> None:
        self._scan.clear()

    def wait(self, timeout: float) -> bool:
        """Sleep until the timeout or until someone clicks 'Scan now'."""
        return self._scan.wait(timeout)

    # ---------------------------------------------------------------- helpers
    def describe(self) -> dict:
        scan = self.scan_progress()
        with self._mode_lock:  # the mode fields all come from one moment
            modes = {
                "paused": self.paused,
                "dry_run": self.dry_run,
                "dry_run_source": self.dry_run_source,
                "watcher_dry_run": self.watcher_dry_run,
                "watcher_dry_run_source": self.watcher_dry_run_source,
            }
        return {
            **modes,
            "scan_pending": self.scan_requested(),
            "running": self.running,
            "current_unit": self.current_unit,
            "current_title": self.current_title,
            "progress": self.progress,
            "scan": scan,
            "scan_label": scan_label(scan, self.current_unit, self.progress, self.current_title),
            "queue": self.queue_snapshot(),
        }


def unit_display_name(current_unit: str, title: str = "") -> str:
    """What to call the book being encoded: its catalog title, else its folder name.

    ``current_unit`` is a state key: ``Author/Book``, ``ingest:Book`` or ``Parent#key``.
    """
    if (title or "").strip():
        return title.strip()
    key = current_unit or ""
    if key.startswith("ingest:"):
        key = key[len("ingest:"):]
    from .units import split_unit_key

    base, _, part = split_unit_key(key)
    name = base.rstrip("/").rsplit("/", 1)[-1]
    return f"{name} ({part})" if part else name


def scan_label(scan: dict, current_unit: str = "", progress: dict | None = None, title: str = "") -> str:
    """The status page's scan line while a scan is running ("" when it is not).

    A scan encodes eligible books inline and one encode can run for a quarter of an hour, so
    while a book is encoding the line names it and shows its progress instead of a frozen
    ``Scanning n/m...``; ``Scanning n/m...`` is only the fallback when nothing is encoding.
    """
    if not (scan or {}).get("scanning"):
        return ""
    if current_unit:
        name = unit_display_name(current_unit, title)
        percent = (progress or {}).get("percent")
        try:
            pct = " - {}%".format(int(float(percent))) if percent is not None else ""
        except (TypeError, ValueError):
            pct = ""
        return "Encoding " + name + pct + "…"
    return "Scanning {}/{}…".format(int(scan.get("done") or 0), int(scan.get("total") or 0))


CONTROL = Control()

"""The long-running mode: scan on a timer, convert what we are sure about."""

from __future__ import annotations

import dataclasses
import logging
import os
import signal
import sqlite3
import time

from . import (
    abs_layout,
    backups,
    catalog_index,
    drift,
    encode,
    ingest,
    provenance,
    queue_reconcile,
    trash,
    web,
)
from . import series as series_mod
from . import watcher as watcher_mod
from .config import CONFIG, deprecated_env_lines, effective_val, rejected_env_lines, set_effective
from .control import CONTROL
from .pipeline import process_unit, recover_publications
from .prefetch import PREFETCH, already_decided, next_eligible
from .state import SOURCE_INGEST, SOURCE_LIBRARY, State, UnitState, WriterBusy
from .units import BookUnit, apply_splits, discover_units, is_single_file, split_unit_key

log = logging.getLogger("audiobind")


def _ingest_source_gone(unit: BookUnit) -> bool:
    """A torrent removed (or being removed) since discovery: nothing to read any more.

    The unit's path is the torrent folder, or the file itself for a single-file torrent.
    """
    try:
        if is_single_file(unit):
            return not os.path.isfile(unit.path)
        return not os.path.isdir(unit.path) or not all(os.path.isfile(f) for f in unit.files)
    except OSError:
        return True


def source_side_error(unit: BookUnit, exc: OSError) -> bool:
    """True only when ``exc`` names a path of this book's source: its folder (or loose file), or
    anything inside it.

    Decided from the paths the error carries, never from its message. An error with no path, or
    one naming the output tree, the work dir or a binary, is not about the source: the caller must
    not record it as a source failure, because that would rewrite the row's status on a guess.
    """
    roots = {os.path.normpath(unit.path), *(os.path.normpath(f) for f in unit.files)}
    for name in (exc.filename, exc.filename2):
        if name is None or isinstance(name, int):
            continue
        try:
            path = os.path.normpath(os.fsdecode(name))
        except (TypeError, ValueError):
            continue
        for root in roots:
            if path == root or path.startswith(root.rstrip(os.sep) + os.sep):
                return True
    return False


def _record_unreadable(state: State, unit: BookUnit, exc: OSError) -> None:
    """Record a library book whose files could not be read as failed, with the reason.

    Whatever its row already knew (title, published output, match evidence) is kept: only the
    status and note change, so a converted book whose source went away still lists its output.
    """
    note = f"a source file could not be read: {exc}"[:300]
    previous = state.get(unit.state_key)
    if previous is not None:
        row = dataclasses.replace(previous, status="failed", note=note)
    else:
        row = UnitState(path=unit.state_key, status="failed", title=unit.title_guess,
                        author=unit.author_guess, files=unit.n_files, note=note)
    state.save(row)


def prune_dismissals(state: State) -> int:
    """Forget dismissals whose ingest folder (or single file) is gone; returns how many.

    Only while the ingest root is configured, enabled and reachable this run: an unmounted or
    disabled ingest folder would otherwise look like every torrent was removed, and one
    transient outage would bring every dismissed book back.
    """
    root = ingest.ingest_root()
    if root is None:
        return 0
    try:
        if not root.is_dir():
            return 0
        pruned = 0
        for key in sorted(state.dismissed_keys()):
            if not ingest.is_ingest(key):
                continue
            rel = ingest.rel_of(key)
            # "Torrent#CD1"-style keys live in "Torrent"; a folder may also really contain a "#"
            if rel and not any(os.path.lexists(root / p) for p in {rel, split_unit_key(rel)[0]} if p):
                state.undismiss(key)
                pruned += 1
                log.info("watch folder: %s is gone from the watch folder - dismissal forgotten", key)
        return pruned
    except OSError as exc:
        log.warning("watch folder: could not check dismissed books in %s (%s) - kept them all", root, exc)
        return 0


def skip_dismissed(state: State, units: list[BookUnit]) -> list[BookUnit]:
    """Ingest units the operator removed from Audiobind stay out of the scan (the torrent seeds on)."""
    dismissed = state.dismissed_keys()
    if not dismissed:
        return units
    kept = []
    for unit in units:
        if unit.source == SOURCE_INGEST and unit.state_key in dismissed:
            log.debug("[%s] removed from Audiobind - skipped", unit.state_key)
            continue
        kept.append(unit)
    if len(kept) != len(units):
        log.info("watch folder: %d unit(s) removed from Audiobind - skipped", len(units) - len(kept))
    return kept


def skip_legacy_keys(state: State, units: list[BookUnit]) -> list[BookUnit]:
    """Preserve old ambiguous rows and dismissals for explicit ownership resolution."""
    legacy = {path for path, _ in state.path_statuses()} | state.dismissed_keys()
    aliases = set(legacy)
    for path in legacy:
        base, sep, number = path.rpartition("#")
        while sep and number.isdecimal() and int(number) >= 2:
            aliases.add(base)
            base, sep, number = base.rpartition("#")
    kept = []
    for unit in units:
        prefix = "ingest:" if unit.source == SOURCE_INGEST else ""
        conflicts = sorted(prefix + key for key in unit.legacy_keys if prefix + key in aliases)
        if conflicts and unit.state_key not in legacy:
            log.warning("[%s] legacy key ownership needs review (%s) - skipped", unit.state_key, conflicts)
        else:
            kept.append(unit)
    return kept


def with_splits(state: State, units: list[BookUnit], root, source: str) -> list[BookUnit]:
    """AB-MULTIBOOK-SPLIT: each stored-split folder's unit replaced by one unit per book. A split
    whose folder is gone, or whose files are all gone, is forgotten. Read-only on the source."""
    splits = [split for split in state.all_splits() if split["source"] == source]
    if not splits or not units:
        # nothing discovered is never proof that a folder is gone: an unmounted root lists as empty
        return units
    books, forget = apply_splits(units, splits, root, source)
    for folder in forget:
        log.info("split of %s forgotten - the folder or its files are gone", folder)
        state.clear_split(folder, source)
    return books


def scan_once(state: State, force: bool = False) -> dict:
    """One pass over the library (and the ingest folder, when INGEST_DIR is set).

    Already-decided units are skipped unless forced."""
    try:
        # ADOPT-LEGACY: records true before anything is counted or shown; never fails a scan
        drift.adopt_legacy_outputs(state)
    except (OSError, sqlite3.Error) as exc:
        log.warning("drift: legacy output adoption skipped: %s", exc)
    try:
        abs_layout.recover(state)
    except WriterBusy as exc:
        log.info("layout recovery deferred: %s", exc)
    recover_publications(state)
    set_effective(state)
    queue_reconcile.reconcile(state)
    run_id = state.start_run()
    state.heartbeat()  # "last scan" should read fresh the moment a pass begins
    units = with_splits(state, discover_units(CONFIG.library_root, CONFIG.ignore_globs),
                        CONFIG.library_root, SOURCE_LIBRARY)
    log.info("scan: %d unit(s) on disk", len(units))
    # Read completion before listing files: a torrent that finishes during this request must be
    # discovered with its final file set. Incomplete paths never enter the audit or prefetch loop.
    claims = provenance.Claims(state)
    root = ingest.ingest_root()
    if root is not None and root.is_dir():
        claims.load()
    # ingest units (empty when INGEST_DIR is unset) go through the very same loop below
    ingest_units = ingest.discover()
    if root is not None:
        ingest_units = with_splits(state, ingest_units, root, SOURCE_INGEST)
    prune_dismissals(state)
    # dismissed before anything reads them: never checked, prefetched or converted again
    ingest_units = skip_dismissed(state, ingest_units)
    claims.units = ingest_units
    if ingest_units:
        # 2026-12-29-core-3: a torrent handed to the client after load() is in no map yet - ask again
        # about it before these paths are trusted (process_unit relists one that finished meanwhile)
        claims.refresh()
        log.info("watch folder: %d unit(s) in %s", len(ingest_units), ingest.ingest_root())
        for unit in ingest_units:
            if claims.deferred(unit):
                log.info("[%s] download incomplete - waiting for completion", unit.state_key)
            else:
                units.append(unit)
    units = skip_legacy_keys(state, units)
    CONTROL.begin_scan(len(units))
    try:
        seen = converted = planned = held = failed = 0
        for index, unit in enumerate(units):
            if CONTROL.paused:
                log.info("paused - stopping before the next book")
                break
            previous = state.get(unit.state_key)
            if previous and (previous.status == "gone" or (not force and already_decided(previous))):
                CONTROL.scan_tick(index + 1)
                continue
            if unit.source == SOURCE_INGEST and _ingest_source_gone(unit):
                # the torrent was removed after this scan listed it: its row (if any) is kept
                # as it was, and nothing is recorded for files that are no longer there
                log.info("[%s] gone from the watch folder - skipped", unit.state_key)
                CONTROL.scan_tick(index + 1)
                continue
            seen += 1
            log.info("[%s]", unit.state_key)
            before = previous.status if previous else ""
            # look the next book up while this one encodes; failure here changes nothing
            PREFETCH.schedule(state, next_eligible(state, units, index, force))
            if unit.source == SOURCE_INGEST:
                try:
                    process_unit(state, unit, log=log.info, claims=claims)
                except OSError as exc:
                    # a seeding torrent can be removed while its files are being read; that
                    # is one skipped book, never a failed scan
                    log.warning("[%s] watch folder source vanished while being checked: %s", unit.state_key, exc)
                    CONTROL.scan_tick(index + 1)
                    continue
            else:
                try:
                    process_unit(state, unit, log=log.info)
                except OSError as exc:
                    if not source_side_error(unit, exc):
                        # C1: not about this book's source (the output mount, the work dir, an
                        # error with no path): end the pass as before B1 and rewrite no row
                        log.exception("[%s] scan stopped - an error not about this book's source",
                                      unit.state_key)
                        raise
                    # B1: a library file deleted, replaced or unreadable between the scan and the read
                    # (a mount that dropped, say) fails this one book; the rest of the pass goes on
                    log.warning("[%s] FAILED - a source file could not be read: %s", unit.state_key, exc)
                    if CONTROL.begin_audit(unit.state_key):
                        try:
                            if previous is None or state.get(unit.state_key) is not None:
                                _record_unreadable(state, unit, exc)
                        finally:
                            CONTROL.end_audit(unit.state_key)
            CONTROL.scan_tick(index + 1)
            current = state.get(unit.state_key)
            status = current.status if current else ""
            # 2026-12-25-ux-2: "ready" is a dry run's plan (nothing written), never a conversion
            if status == "converted" and before != status:
                converted += 1
            elif status == "ready" and before != status:
                planned += 1
            elif status == "held":
                held += 1
            elif status == "failed":
                failed += 1
    finally:
        CONTROL.end_scan()

    state.finish_run(run_id, seen, converted, held, failed, planned)
    state.heartbeat()
    log.info("scan done: %d new, %d converted, %d planned (dry run), %d held, %d failed",
             seen, converted, planned, held, failed)
    resolve_wishlist(state)
    return {"seen": seen, "converted": converted, "planned": planned, "held": held, "failed": failed}


def scan_failure_reason(exc: BaseException) -> str:
    """2026-12-28-F03: one sentence for the status page - what failed and what to check."""
    root = str(CONFIG.library_root)
    if isinstance(exc, OSError):
        why = exc.strerror or str(exc)
        name = exc.filename
        if name and os.path.abspath(str(name)) == os.path.abspath(root):
            why = why.removeprefix("library root cannot be listed: ")  # units.discover's own wording
            return (f"the library folder {root} cannot be listed ({why}) - "
                    "check that it is mounted and readable")
        where = f" ({name})" if name else ""
        return (f"a file or folder could not be read or written: {why}{where} - "
                "the container log has the details")
    if isinstance(exc, sqlite3.Error):
        return f"the state database failed: {exc} - check that /config is writable and not full"
    return f"an unexpected error ({type(exc).__name__}: {exc}) - the container log has the details"


def record_scan_failure(state: State, exc: BaseException) -> None:
    """Store why the last pass ended early, for the header line and /api/state. ``run_id`` is the pass's
    run row when it was opened (and left unfinished); 0 when the pass failed before opening one."""
    try:
        last = state.last_run()
        run_id = int(last["id"]) if last and not last.get("finished_at") else 0
        reason = scan_failure_reason(exc)
        if len(reason) > 400:
            reason = reason[:399] + "…"
        state.set_meta(web.SCAN_ERROR_KEY, {"at": time.time(), "reason": reason, "run_id": run_id})
    except Exception:  # noqa: BLE001 - the database itself may be what failed; the log has the scan error
        log.warning("the scan failure could not be recorded for the status page", exc_info=True)


def resolve_wishlist(state: State) -> None:
    """Wishlist rows whose book is now converted become "in_library" (local only, idempotent;
    runs whether or not the watcher is on - a book can arrive by a manual bookmark too)."""
    try:
        watcher_mod.resolve_library(state)
    except Exception:  # noqa: BLE001 - the wishlist must never fail a scan
        log.exception("wishlist: library match failed")


def refresh_series(state: State) -> None:
    """Queue stale series listings for the background refresher. Only the daemon loop (and
    an explicit POST) does this - page and API GETs read the cache and never go outbound."""
    try:
        series_mod.aggregate(state, refresh=True)
    except Exception:  # noqa: BLE001 - the shelf must never stop the loop
        log.exception("series refresh could not be scheduled")


def restore_controls(state: State) -> None:
    """Restore pause and the two dry-run switches at startup. Each is independent: DRY_RUN
    (library pipeline) and WATCH_DRY_RUN (acquisition watcher) are floors for their own switch only:
    true in the environment starts it on whatever was saved (the UI can turn it off after)."""
    if state.get_meta("paused", False):
        CONTROL.pause()  # a paused container stays paused across restarts
    saved = state.get_meta("dry_run")
    if CONFIG.dry_run:
        CONTROL.set_dry_run(True)
        log.info("dry run: on (DRY_RUN=true in the environment)")
    elif saved is not None:
        CONTROL.set_dry_run(bool(saved))
        log.info("dry run: %s (saved switch)", "on" if saved else "off")
    else:
        log.info("dry run: off (saved switch)")
    saved = state.get_meta("watcher_dry_run")
    if CONFIG.watch_dry_run:
        CONTROL.set_watcher_dry_run(True)
        log.info("watcher dry run: on (WATCH_DRY_RUN=true in the environment)")
    elif saved is not None:
        CONTROL.set_watcher_dry_run(bool(saved))
        log.info("watcher dry run: %s (saved switch)", "on" if saved else "off")
    else:
        log.info("watcher dry run: off (saved switch)")


def paused_tick(state: State, wait_s: float = 60) -> None:
    """One idle turn of the loop while paused."""
    CONTROL.clear_scan()  # a click while paused must not busy-loop
    state.heartbeat()  # paused is alive, not stalled: the healthcheck must stay green
    refresh_series(state)  # a no-op unless a listing is a day old
    CONTROL.wait(wait_s)
    set_effective(state)


def _on_sigterm(signum, frame) -> None:
    """AUDIT-TOP5-2: ``docker stop`` sends SIGTERM to PID 1, which ignores it by default, then SIGKILLs -
    and no ``finally`` runs, so the attempt's scratch stayed on disk. Stop the running ffmpeg through
    CONTROL (killed, not orphaned), then exit by SystemExit: every ``except Exception`` lets it through,
    so each ``finally`` on the way out runs."""
    log.info("SIGTERM: stopping the running conversion and exiting")
    CONTROL.stop()
    raise SystemExit(0)


def install_sigterm() -> None:
    """Route SIGTERM through _on_sigterm (main thread only, as signal.signal requires). SIGINT stays."""
    signal.signal(signal.SIGTERM, _on_sigterm)


def _check_backup(state) -> None:
    try:
        if not CONTROL.scanning:
            result = backups.maybe_run(state)
            if result and not result["ok"]:
                log.warning("State snapshot failed: %s", result["error"])
    except Exception:
        log.exception("Could not check state backups")


def run() -> None:
    """Loop forever, honouring SCAN_INTERVAL_MIN."""
    install_sigterm()
    restore_result = backups.apply_pending_restore(CONFIG.state_dir)
    state = State(CONFIG.state_dir)
    backups.record_result(state, restore_result)
    CONFIG.ensure_dirs()
    # AUDIT-TOP5-2: scratch an earlier hard-killed attempt left behind; a locked (live) one is never touched
    for stale in encode.reclaim_stale_attempts():
        log.info("reclaimed stranded scratch: %s", stale)
    # WEBAPI-02c: a Delete interrupted between its renames and the removal is undone first, so the
    # first scan finds every book where its row says it is
    with state.layout_writer(blocking=True):
        trash.recover_interrupted()
        web.recover_deletes(web.delete_journal(state))
        recover_publications(state)
        abs_layout._recover_locked(state)
    restore_controls(state)
    log.info(
        "audiobind daemon: %s -> %s every %d min",
        CONFIG.library_root,
        CONFIG.output_root,
        CONFIG.scan_interval_min,
    )
    for line in deprecated_env_lines():  # one line per renamed variable still in use; never a value
        log.warning(line)
    # SEC-05: a client URL variable that was not used (never its value); ADOPT-ROOTS: a dropped fallback root
    for line in rejected_env_lines():
        log.warning(line)
    set_effective(state)
    # a set-but-missing INGEST_DIR is a warning, not a crash: the library keeps converting
    ingest.check_at_start()
    queue_reconcile.reconcile(state, startup=True)
    if CONFIG.web_enabled:
        web.serve(state)
        log.info("status page on http://0.0.0.0:%d", CONFIG.web_port)
    # the wishlist watcher: starts its own thread only when the tracker settings are complete and qBittorrent
    # credentials exist; otherwise one log line and nothing else (no thread, no network). From here on a
    # Settings page save that completes the configuration starts it too, with no restart.
    watcher_mod.WATCHER.autostart = True
    watcher_mod.WATCHER.start(state)

    set_effective(state)
    _check_backup(state)
    while True:
        if CONTROL.paused:
            paused_tick(state)
            _check_backup(state)
            trash.purge_expired()
            continue

        # a Re-check all click re-audits decided books; anything clicked during a scan triggers another.
        # 2026-12-20-core-11: one atomic consume, so a click between the two steps is never erased
        force = CONTROL.consume_scan()
        try:
            scan_once(state, force=force)
        except Exception as exc:  # noqa: BLE001 - never let the loop die
            log.exception("scan failed")
            record_scan_failure(state, exc)  # 2026-12-28-F03: the page says so, not only the log
        refresh_series(state)
        # AB-INDEX-RETRIEVAL: between scans, never during one; a no-op unless Enhanced matching is on and the
        # last check is older than its interval (and it re-checks the manual queue itself)
        catalog_index.maybe_refresh()

        # Sleep in 15-second chunks so a lowered interval takes effect within ~15s.
        set_effective(state)
        interval_s = max(60, effective_val("scan_interval_min") * 60)
        deadline = time.time() + interval_s
        while time.time() < deadline and not CONTROL.paused and not CONTROL.scan_requested():
            _check_backup(state)
            trash.purge_expired()
            chunk = min(15, deadline - time.time())
            if chunk <= 0:
                break
            if CONTROL.wait(chunk):
                log.info("scan requested from the status page")
                break

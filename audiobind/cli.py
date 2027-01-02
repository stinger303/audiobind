"""Command line entry points."""

from __future__ import annotations

import argparse
import csv
import getpass
import json
import logging
import logging.handlers
import sqlite3
import sys
from pathlib import Path

from . import __version__, abs_layout, backups, coveraudit, daemon, drift, rebuildaudit
from . import auth as auth_mod
from .config import CONFIG, effective_val, set_effective
from .control import CONTROL
from .pipeline import audit_unit, process_unit
from .state import State, WriterBusy
from .units import discover_units


LOG_FORMAT = "%(asctime)s %(levelname)-7s %(message)s"
LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUPS = 3


def setup_logging(
    verbose: bool = False,
    log_file: str | None = None,
    max_bytes: int = LOG_MAX_BYTES,
    backups: int = LOG_BACKUPS,
) -> None:
    """Console (stdout) handler plus a rotating file handler (LOG_FILE, 5 MB x 3 backups).

    ``log_file`` None = the configured LOG_FILE; "" = no file log. A file that cannot be opened
    costs one console warning and the app carries on with stdout only.
    """
    level = logging.DEBUG if verbose else logging.INFO
    if log_file is None:
        log_file = CONFIG.log_file
    formatter = logging.Formatter(LOG_FORMAT, LOG_DATEFMT)
    root = logging.getLogger()
    # replace our own handlers from an earlier call; never touch foreign ones
    for handler in list(root.handlers):
        if getattr(handler, "_audiobind", False):
            root.removeHandler(handler)
            handler.close()
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    console._audiobind = True  # type: ignore[attr-defined]
    root.addHandler(console)
    root.setLevel(level)
    if not log_file:
        return
    try:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            log_file, maxBytes=max_bytes, backupCount=backups, encoding="utf-8"
        )
    except OSError as exc:
        logging.getLogger("audiobind").warning(
            "log file %s cannot be opened (%s) - logging to stdout only", log_file, exc
        )
        return
    file_handler.setFormatter(formatter)
    file_handler._audiobind = True  # type: ignore[attr-defined]
    root.addHandler(file_handler)


def _find(units, wanted: str):
    exact = [u for u in units if u.rel_path == wanted]
    if exact:
        return exact[0]
    partial = [u for u in units if wanted.lower() in u.rel_path.lower() or wanted.lower() in u.name.lower()]
    if len(partial) == 1:
        return partial[0]
    if not partial:
        sys.exit(f"no unit matching {wanted!r}")
    sys.exit(f"ambiguous: {[u.rel_path for u in partial][:5]}")


def _restore_saved(state: State) -> None:
    """2026-12-17-support-5: what the daemon restores at startup - the saved Settings overrides (a saved
    AUTO_CONVERT=OFF, say) and the persisted switches (pause, dry run, with the DRY_RUN env floor) -
    so a CLI run decides and writes exactly as the daemon would, never with the env defaults."""
    set_effective(state)
    daemon.restore_controls(state)


# 2026-12-24-support-11: characters a spreadsheet reads as the start of a formula (OWASP CSV injection).
_FORMULA_LEAD = ("=", "+", "-", "@", "\t", "\r", "\n")


def _spreadsheet_safe(value):
    """2026-12-24-support-11: neutralise a text cell that a spreadsheet would evaluate as a formula.

    Folder names and catalogue text are untrusted; CSV quoting keeps the cell boundary but a leading
    '=' (or + - @, or a control character) is still run when the operator opens audit.csv. Prefix such
    text with a single quote so it shows as literal text. Leading spaces are looked past too, since an
    import with "trim spaces" would otherwise expose the formula. Numbers are left as numbers."""
    if not isinstance(value, str) or not value:
        return value
    if value[0] in _FORMULA_LEAD or value.lstrip(" ")[:1] in _FORMULA_LEAD:
        return "'" + value
    return value


def _open_state() -> State:
    result = backups.apply_pending_restore(CONFIG.state_dir)
    state = State(CONFIG.state_dir)
    backups.record_result(state, result)
    return state


def cmd_audit(args) -> int:
    state = _open_state()
    set_effective(state)
    units = discover_units(CONFIG.library_root, CONFIG.ignore_globs)
    print(f"{len(units)} unit(s) under {CONFIG.library_root}")
    rows = []
    for unit in units:
        audit = audit_unit(unit)
        row = {
            "rel_path": unit.rel_path,
            "parts": len(unit.parts),
            "files": unit.n_files,
            "hours": audit.hours,
            "author_guess": unit.author_guess,
            "title_guess": unit.title_guess,
            "confidence": audit.confidence,
            "score": audit.match.score,
            "margin": audit.match.margin,
            "asin": audit.match.asin,
            "match_title": audit.match.product.title if audit.match.product else "",
            "match_authors": "; ".join(audit.match.product.authors) if audit.match.product else "",
            "match_narrators": "; ".join(audit.match.product.narrators) if audit.match.product else "",
            "match_hours": audit.match.product.hours if audit.match.product else "",
            "chapters": audit.chapters_available,
            "action": audit.action,
            "notes": "; ".join(audit.notes),
        }
        rows.append(row)
        print(f"  {audit.confidence:10} {audit.hours:>7.2f}h {unit.n_files:>4}f  {unit.rel_path[:64]}")

    out = Path(CONFIG.state_dir) / "audit.csv"
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()) if rows else ["rel_path"])
        writer.writeheader()
        writer.writerows({key: _spreadsheet_safe(val) for key, val in row.items()} for row in rows)
    print(f"\nreport: {out}")
    summary = {}
    for row in rows:
        summary[row["confidence"]] = summary.get(row["confidence"], 0) + 1
    print("confidence:", summary)
    return 0


def cmd_scan(args) -> int:
    state = _open_state()
    _restore_saved(state)
    result = daemon.scan_once(state, force=args.force)
    print(json.dumps(result))
    return 0


def cmd_convert(args) -> int:
    state = _open_state()
    _restore_saved(state)
    try:
        abs_layout.recover(state)
    except WriterBusy as exc:
        print(exc)
        return 1
    units = discover_units(CONFIG.library_root, CONFIG.ignore_globs)
    unit = _find(units, args.unit)
    print(f"unit: {unit.rel_path}  ({len(unit.parts)} parts, {unit.n_files} files)")
    audit = process_unit(state, unit, log=print)
    code = convert_exit_code(getattr(audit, "outcome", ""))
    print(f"outcome: {getattr(audit, 'outcome', '') or 'nothing recorded'} (exit {code})")
    return code


#: 2026-12-24-support-8: `audiobind convert` exit statuses, read from what process_unit recorded.
#: 2 is left to argparse (a usage error).
EXIT_PUBLISHED = 0  # the book is in the library: converted now, or already published
EXIT_FAILED = 1  # encode or publication failed, interrupted, busy, deferred - nothing published
EXIT_DRY_RUN = 3  # dry run: what would be written was logged, nothing was written
EXIT_REVIEW = 4  # held or waiting for review - the owner decides before anything is published


def convert_exit_code(outcome: str) -> int:
    if outcome == "converted":
        return EXIT_PUBLISHED
    if outcome == "ready" and CONTROL.dry_run:
        return EXIT_DRY_RUN
    if outcome in ("review", "held"):
        return EXIT_REVIEW
    return EXIT_FAILED


def cmd_daemon(args) -> int:
    daemon.run()
    return 0


def cmd_health(args) -> int:
    state = _open_state()
    set_effective(state)
    age = state.heartbeat_age()
    limit = effective_val("scan_interval_min") * 60 * 2.5 + 300
    if age == float("inf"):
        print(f"stale (no scan recorded yet, limit {limit:.0f}s)")
        return 1
    if age <= limit:
        print(f"ok ({age:.0f}s since last scan)")
        return 0
    print(f"stale ({age:.0f}s since last scan, limit {limit:.0f}s)")
    return 1


def _read_secret(prompt: str, interactive: bool) -> str:
    """A hidden prompt on a terminal; one line of stdin otherwise (only reachable with
    --username, for scripted resets: ``printf '%s\\n' "$PW" | audiobind reset-password ...``)."""
    if interactive:
        return getpass.getpass(prompt)
    line = sys.stdin.readline()
    return line[:-1] if line.endswith("\n") else line


def cmd_reset_password(args) -> int:
    """Forgot the password: set a new username/password, replacing the account if there is
    one (that IS the reset) or creating it on a fresh database. Needs shell access to the
    container - there is deliberately no way to do this over HTTP without signing in."""
    interactive = sys.stdin.isatty()
    if not interactive and args.username is None:
        print(
            "audiobind: reset-password needs a terminal (docker exec -it ...). For a scripted "
            "reset pass --username and the new password on stdin.",
            file=sys.stderr,
        )
        return 2
    state = _open_state()
    try:
        current = state.get_credentials()
        if args.username is not None:
            username = args.username.strip()
        else:
            default = current.username if current else "admin"
            username = input(f"Username [{default}]: ").strip() or default
        problem = auth_mod.username_problem(username)
        if problem:
            print(f"audiobind: {problem}", file=sys.stderr)
            return 2
        password = _read_secret("New password: ", interactive)
        confirm = _read_secret("Repeat new password: ", interactive) if interactive else None
        problem = auth_mod.password_problem(password, confirm)
        if problem:
            print(f"audiobind: {problem} Nothing was changed.", file=sys.stderr)
            return 2
        state.set_credentials(username, auth_mod.hash_password(password))
    except (EOFError, KeyboardInterrupt):
        print("\naudiobind: cancelled - nothing was changed.", file=sys.stderr)
        return 1
    finally:
        state.close()
    verb = "replaced" if current else "created"
    print(f"Account {verb}: sign in as {username!r}. Every other signed-in browser is signed out.")
    if CONFIG.auth_token:
        print("AUTH_TOKEN no longer signs in now that an account exists; you can remove it.")
    return 0


def cmd_version(args) -> int:
    print(f"audiobind {__version__}")
    return 0


def _adopt_legacy() -> list[tuple[str, str]]:
    """Run the ADOPT-LEGACY step. Looks read-only first and opens a writer only when a legacy row
    has a root to record, so a report over a consistent manifest still writes nothing."""
    with State.read_only(CONFIG.state_dir) as state:
        pending = drift.legacy_roots(state)
    if not pending:
        return []
    state = _open_state()
    try:
        # the read-only look above already logged any unreadable path: one line per run
        return drift.adopt_legacy_outputs(state, log_unreadable=False)
    finally:
        state.close()


def cmd_library_adopt(args) -> int:
    recorded = _adopt_legacy()
    if not recorded:
        print("No legacy outputs to adopt.")
    for path, root in recorded:
        print(f"  {path} -> {root}")
    return 0


def cmd_library_drift(args) -> int:
    _adopt_legacy()
    with State.read_only(CONFIG.state_dir) as state:
        report = drift.report(state, args.limit)
    if args.json:
        print(json.dumps(report))
        return 0
    for key in ("missing_sources", "missing_outputs", "elsewhere_outputs", "orphans"):
        entries = report[key]
        heading = "Older output folder" if key == "elsewhere_outputs" else key.replace("_", " ").capitalize()
        print(f"{heading} ({len(entries)})")
        for entry in entries:
            output = f" -> {entry['output'] or '(no recorded path)'}" if "output" in entry else ""
            folder = f" (found in {entry['folder']})" if "folder" in entry else ""
            print(f"  {entry['path']}{output}{folder}")
    if report["truncated"]:
        print("Orphan walk incomplete (directory limit reached or directory unreadable).")
    return 0


REBUILD_LABELS = {
    "metadata_missing": "metadata.json missing",
    "metadata_unreadable": "metadata.json unreadable",
    "metadata_incomplete": "metadata.json incomplete",
    "cover_missing": "cover.jpg missing",
    "cover_unreadable": "cover.jpg unreadable",
    "m4b_missing": "m4b missing or unreadable",
    "m4b_untagged": "m4b without title/artist",
}


def cmd_library_rebuild(args) -> int:
    with State.read_only(CONFIG.state_dir) as state:
        report = rebuildaudit.report(state)
    if args.json:
        print(json.dumps(report))
        return 0
    counts = report["counts"]
    print(f"Rebuild audit - {report['published']} published books")
    print(f"  {'ok':<27} {counts['ok']}")
    for problem in rebuildaudit.PROBLEMS:
        print(f"  {REBUILD_LABELS[problem]:<27} {counts[problem]}")
    if not report["offenders"]:
        print("Every published book is self-describing.")
        return 0
    print("Books at risk if Audiobookshelf's data is lost:")
    for entry in report["offenders"]:
        print(f"  {entry['path']}   {', '.join(entry['problems'])}")
    return 0


def cmd_cover_audit(args) -> int:
    with State.read_only(CONFIG.state_dir) as state:
        report = coveraudit.report(state)
    if args.json:
        print(json.dumps(report))
        return 0
    print("Cover audit")
    for classification, count in report["counts"].items():
        print(f"  {classification}: {count}")
    for entry in report["offenders"]:
        size = f" ({entry['width']} × {entry['height']})" if "width" in entry else ""
        asin = f" [{entry['asin']}]" if "asin" in entry else ""
        print(f"  {entry['path']}: {entry['classification']}{size}{asin}")
    print(f"Duplicate groups ({len(report['duplicates'])})")
    for group in report["duplicates"]:
        print(f"  {group['md5']}")
        for entry in group["units"]:
            print(f"    {entry['path']} [{entry['asin']}]")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="audiobind", description="Merge, convert and correctly tag audiobooks."
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("audit", help="report what is on disk and how confident the match is").set_defaults(
        func=cmd_audit
    )
    scan = sub.add_parser("scan", help="one pass: convert new books that are safe to convert")
    scan.add_argument("--force", action="store_true", help="reconsider units already seen")
    scan.set_defaults(func=cmd_scan)
    convert = sub.add_parser("convert", help="process a single unit")
    convert.add_argument("--unit", required=True, help="path relative to LIBRARY_ROOT (substring ok)")
    convert.set_defaults(func=cmd_convert)
    sub.add_parser("daemon", help="scan forever + status page").set_defaults(func=cmd_daemon)
    sub.add_parser("health", help="exit 0 when the daemon is alive").set_defaults(func=cmd_health)
    sub.add_parser("version").set_defaults(func=cmd_version)
    reset = sub.add_parser(
        "reset-password",
        help="set a new username/password (replaces the account; creates it on a fresh install)",
    )
    reset.add_argument("--username", help="the account's username (skips the username prompt)")
    reset.set_defaults(func=cmd_reset_password)

    library = sub.add_parser("library", help="library reports (read-only) and legacy-row adoption")
    library_sub = library.add_subparsers(dest="library_command", required=True)
    drift_parser = library_sub.add_parser("drift", help="report missing sources, missing outputs and orphans")
    drift_parser.add_argument("--json", action="store_true", help="emit JSON")
    drift_parser.add_argument("--limit", type=drift.parse_limit, default=drift.DEFAULT_LIMIT,
                              help="maximum directories to check (default: %(default)s)")
    drift_parser.set_defaults(func=cmd_library_drift)
    library_sub.add_parser(
        "adopt", help="record the older output folder each legacy row's file was found in"
    ).set_defaults(func=cmd_library_adopt)
    rebuild_parser = library_sub.add_parser(
        "rebuild", help="report published books that could not rebuild without Audiobookshelf's database"
    )
    rebuild_parser.add_argument("--json", action="store_true", help="emit JSON")
    rebuild_parser.set_defaults(func=cmd_library_rebuild)

    covers = sub.add_parser("covers", help="read-only cover reports")
    covers_sub = covers.add_subparsers(dest="covers_command", required=True)
    cover_parser = covers_sub.add_parser("audit", help="check published cover art")
    cover_parser.add_argument("--json", action="store_true", help="emit JSON")
    cover_parser.set_defaults(func=cmd_cover_audit)

    args = parser.parse_args(argv)
    if args.command in ("library", "covers"):
        try:
            return args.func(args)
        except (OSError, sqlite3.Error) as exc:
            print(f"audiobind: cannot read state: {exc}", file=sys.stderr)
            return 2
    setup_logging(args.verbose)
    # version/health must work even with no volumes mounted (healthchecks, `docker run ... version`);
    # reset-password only needs the state volume - a missing library must not stop a lockout fix
    if args.command not in ("version", "health", "reset-password"):
        try:
            CONFIG.preflight()
        except RuntimeError as exc:
            print(f"audiobind: {exc}", file=sys.stderr)
            return 2
    return args.func(args)

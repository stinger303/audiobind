# FIXES — pass/ab-drain-20261218-1

## 2026-12-17-support-1 — HIGH — cross-device layout move could delete files that arrived during the copy

- **Status:** fixed
- **Commit:** the single commit `2026-12-17-support-1: keep a layout source folder that changed during a
  cross-device copy` on `pass/ab-drain-20261218-1` (this file is part of it; the gate below ran on the
  code commit `69b526d`, which the final commit only extends by adding this file).
- **What changed:** `_settle` no longer removes the original folder after a cross-device move on the
  folder inode alone: it inventories source and promoted copy (files by `pipeline.file_identity`,
  symlinks by link target, folders) and, when any source entry has no identical counterpart in the copy,
  keeps the source untouched, takes the copy back and records the move `rolled_back`.

### Code vs brief

The cited code matched the brief (`_move_dir` cross-device branch, `_settle` commit path, `_intent`
journaling only renamed pairs, recovery via `_recover_locked`). No drift.

### Recovery option chosen: roll back

Picked **roll back**, not "keep both folders": the promoted copy is at that point a strict, stale subset
of the source and the state row was never updated (it still points at the source), so taking the copy
back loses nothing and leaves no dead end. The next Preview offers the same move again and the
late-arrived file travels with the book (the new test proves this). Keeping both would leave a
duplicate book in `/output` and the next Preview would skip the book forever with "… already exists".
It is also the smaller diff: the existing rollback branch and stage cleanup are reused.

How the copy is taken back: `_withdraw_copy` first checks that every entry in the copy is accounted for
by the source inventory or by a journal identity (renamed files and the main file); if not, it raises
`OSError("Layout copy and source both changed: …")` and removes nothing (both folders survive, journal
stays open). Otherwise it logs one warning naming the folder and the entry that broke the match, then
renames the copy back to its `.audiobind-layout-<id>` stage name; `_settle`'s existing stage cleanup
removes it. That rename is atomic, so a crash right after it recovers as an ordinary
"stage present, target absent" rollback.

### One deliberate deviation from expected-behaviour item 3

Item 3 also asks that the copy hold no file the source does not account for. That half is **not** a gate
for removing the source, because it would break an existing recovery: when the process dies part-way
through `shutil.rmtree(src.parent)`, the half-removed source (same inode) is a strict subset of the copy,
and today recovery simply finishes the removal. Requiring two-way equality would make that startup
recovery raise on every start. Removing a source whose every entry the copy holds identically loses no
data, so the gate is "every source entry has an identical counterpart in the copy (journaled renames
applied)". Copy-only entries are still checked before the copy is ever deleted (see `_withdraw_copy`).
Checked with a throwaway test (not committed): crash mid-rmtree, then `recover()` gives a committed
entry, row at the new path, every file present. A clean move with a subfolder and a relative symlink
also still commits.

### Test

`tests/test_abs_layout.py::TestApply::test_cross_device_move_keeps_a_file_that_arrived_during_the_copy`,
beside `test_cross_device_move_promotes_a_complete_staged_copy` (unchanged, still passes). It drives the
cross-device path (EXDEV for the folder rename, `os.replace` captured) and writes `cover.jpg` into the
source folder at promotion time, i.e. after copytree and before settle. It asserts: cover and main file
intact, nothing moved, the copy gone, row output and detail unchanged, journal entry `rolled_back` with
no open journal, a warning naming the folder and `cover.jpg`; then a fresh preview+apply moves the book
with the cover.

Against HEAD before the fix (scratch `git archive` copy with only the new test file swapped in):

```
test_cross_device_move_keeps_a_file_that_arrived_during_the_copy ... FAIL
test_cross_device_move_promotes_a_complete_staged_copy ... ok
AssertionError: False is not true : the cover that arrived during the copy was deleted
Ran 2 tests in 0.121s
FAILED (failures=1)
```

Docs: `docs/configuration.md` "Match Audiobookshelf layout" says when the old folder is kept.
No operator-facing UI copy added; no version bump, tag, push or deploy.

## Gate (run on commit 69b526d)

### `python3 -m unittest discover -s tests -q` (tail; FAIL/ERROR lines in the whole log: 0)

```
----------------------------------------------------------------------
Ran 4474 tests in 858.545s

OK

[exited with code 0]
```

### `python3 docs/verify-page.py` (VERIFY_PORT=8213 in-process; 8099 was held by another run)

```
249 checks printed `ok`
...
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

### `ruff check . --statistics` (invalid-syntax findings: 0)

Identical to base `b3ac05d` (same command on a `git archive` copy): 1049 E501 before and after, every
other rule's count unchanged, 1144 total both sides. No new E501 from this change.

```
1049	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  21	F401 	[*] unused-import
  16	B905 	[ ] zip-without-explicit-strict
  15	UP031	[ ] printf-string-formatting
   4	F541 	[*] f-string-missing-placeholders
   2	UP032	[*] f-string
   2	B023 	[ ] function-uses-loop-variable
   2	UP037	[*] quoted-annotation
   2	F811 	[*] redefined-while-unused
   2	B007 	[ ] unused-loop-control-variable
   1	E741 	[ ] ambiguous-variable-name
   1	W292 	[*] missing-newline-at-end-of-file
   1	F841 	[ ] unused-variable
Found 1144 errors.
[*] 58 fixable with `--fix` (23 unsafe fixes available with `--fix --unsafe-fixes`).
```

---

_Earlier record kept as committed in 29d4aeb:_

# FIXES - audit 2026-12-09

Branch `fix/audit-20261209`, base `b0b2ef8`. One commit per finding; nothing pushed, tagged,
merged, bumped, built or deployed. No live instance, live config or library was touched.

| id | status | commit | what changed |
|---|---|---|---|
| F01 | fixed | 29ca152 | `absscan` reads `abs_url`/`abs_token` through `config.setting_effective` (Settings value, else env) in `configured`, `libraries`, `check`, `request_scan`; test saves both via POST /api/settings and asserts the scan calls the saved URL with the saved token |
| F02 | fixed | d25f739 | `State.__init__` pre-creates a missing `audiobind.db` with 0600 (SQLite gives `-wal`/`-shm` the same mode) and tightens an existing 0644 db/-wal/-shm to 0600 on open; `configuration.md` says so |
| F03 | fixed | e73edf9 | `abSettleUnit` reads `body.units` and polls new `GET /api/units?path=<key>` (one row, same `{count, units}` shape); verify-page and the suite run the real `abSettleUnit` in node against the server's JSON |
| F04 | fixed | 791b368 | NAV_SCRIPT `abModalOpen()` (modal shown, or `abHoldReload` set) is checked by `abPlaceLocked()` and `abBusy()`; `abModalConfirm` holds reloads until its own reload |
| F05 | fixed | dc521d5 | delete outcomes followed by a reload are saved as `sessionStorage.abFlash` and re-shown once by NAV_SCRIPT `abShowFlash`; `abToast` keeps >120-char messages up 15 s |
| F06 | fixed | 85a1b24 | `abModalConfirm` reads the trigger and re-download intent before the request, sets `abDeleteBusy` and disables Cancel; `abModalCancel` (Cancel/Escape/backdrop) does nothing while busy |
| F07 | fixed | 1d7b757 | `_handle_abs_test` returns when `_read_json()` is None - no second response, no outbound call |
| F08 | fixed | ca5fc14 | `_setup_code_override` requires 8-64 characters; a shorter value takes the existing invalid path (generated code + log.error, now "8-64"); `install.md` says why |
| F09 | fixed (part) + needs decision | 90be03d | `ab_user` is set only when "Keep me signed in" is ticked. Clearing it on sign-out is **not** done - see Needs decision |
| F10 | fixed | 2e49725 | `absscan.check` uses the saved token only when the typed address is the saved one (case of scheme/host and a trailing slash ignored); otherwise "Enter the token again to test a new address." and nothing is sent |
| F11 | fixed | 4ac5600 | a refused/unreachable re-download queue step keeps the delete outcome and says: open Discover, search for the title, press Add to wishlist on the edition with ASIN <asin>; closes the modal, no reload |
| F12 | fixed | 58291d6 | `watch()` and its 5 s interval are gone; `tick()` (2 s) passes its `/api/state` answer to `abWatchState(d)`, same reload rule |
| F13 | fixed | fb4fd6b | `output_counts` is built from `os.path.normpath`'d `PurePosixPath` parents of the stored strings, and the "another book uses it" lookup uses the same key - no `resolve()` for rows not shown |
| F14 | fixed | cc3d7eb | `abJson(r)`: a non-JSON answer becomes `{ok:false, error}` - "Audiobind is busy - try again in a few seconds." (503) or "Audiobind refused that (HTTP n)."; used by abControl, abUnitAction, set ASIN, set_meta, unlock, delete and re-download; AB_DOWN stays for network failures |
| F15 | fixed | 7273a2b | the `window.confirm` is replaced by the library modal with "Delete book and these files" / "Delete book, keep these files" (new `#ab-modal-keep`) / "Stop - delete nothing"; Cancel, Escape and the backdrop stop and send no second request; `using.md` updated |
| F06 F12 F14 F15 | cleanup | f168195 | wraps 11 test-file lines over 110 columns that 85a1b24, 58291d6, cc3d7eb and 7273a2b added (no behaviour change) |

Every fix has a test that fails on the code before it and passes after (checked by swapping the
pre-fix file back in and running the test module; output kept in the session log). JS fixes are
tested by running the page's own function source in node against stubbed DOM/fetch, as the repo's
existing B9/C2 delete-toast tests do.

## Needs decision

- **F09, sign-out keeps the username cookie.** The finding asks `_handle_logout` to also expire
  `ab_user`. `docs/install.md` ("Signing out keeps it."), the CHANGELOG ("signing out leaves it") and
  `tests/test_sessions_persist.py::test_logout_revokes_session_and_keeps_username_cookie` record
  keeping it as a deliberate choice, so changing it overrides a documented owner decision. Not done.
  If the owner wants it: add `auth.expired_username_cookie()` (`ab_user=; Path=/; Max-Age=0; HttpOnly;
  SameSite=Strict`), send it alongside `expired_cookie()` in `_handle_logout`, and flip that test
  and the two doc lines. What landed (no cookie when "Keep me signed in" is unticked) is the
  conservative half: an owner who ticks the box still gets the documented convenience.
- **F02, `chmod 700 "$STATE_DIR"` in `entrypoint.sh`.** Offered by the finding as an alternative
  or addition. Not done: `/config` also holds `audiobind.log`, `audit.csv`, caches and the ABS layout
  undo journals, and owners on Unraid may read those over SMB as another user. Making the whole
  directory owner-only is a posture change for the owner. The DB files themselves are now 0600.

## Deviations from the suggested fix

- **F03**: the `?path=` lookup was added to the existing `/api/units` route (same response shape)
  rather than a new route, so the client fix (`body.units`) and the cheaper poll are one change.
- **F11**: the finding suggested "Search <ASIN> in Discover". Discover's search (`discover.search`)
  queries the catalog by title and author, not by ASIN, so that instruction may find nothing. The
  message names the title to search, and the ASIN to pick the right edition.
- **F12**: the revision check now runs on every 2 s tick (not every 2nd/3rd). It costs no request,
  and a change is picked up within 2 s instead of 5.
- **F04**: the dead `dialog[open]` test in `abPlaceLocked` was kept (harmless; the finding allowed either).
- **F14**: `abLoadSynopsis` and `abSettleUnit` still use `r.json()`: neither reports a failure as
  AB_DOWN (the synopsis stays blank; the poll ends and reloads).

## Could not verify

- **ruff was not run.** It is not installed in this sandbox (`python3 -m ruff`: "No module named
  ruff"; no binary), and the task forbids adding a dependency. Stand-in, per commit, on an isolated
  copy: `compile()` of every `.py` (invalid-syntax count), and per changed file the count of lines
  over 110 columns, base `b0b2ef8` vs the commit. Those can show no new E501 or syntax errors. They
  cannot show I001/F401/B905/UP findings, so the baseline counts in AGENTS.md were not re-measured.
- **No browser.** Every UI change (F03-F06, F11, F12, F14, F15) was proven in node against the real
  function source with a stubbed DOM, and verify-page `node --check`s every served page. Nothing was
  clicked in a real browser, and focus/Tab behaviour of the new third modal button was not observed.
- **F02 on Tower**: the live DB's current mode was not checked (that would touch the live instance).
  On first start after deploy an existing 0644 DB is tightened only if the container's PUID owns it.
  Otherwise one warning is logged and the mode is left. `docs/inspect-db.py` and the CLI must run as
  the same uid (or root) to keep reading it - not verified on Tower.
- **F08**: an 8-character code the owner chooses can still be weaker than a generated one (e.g.
  `AAAAAAAA`); only length is enforced, as the finding asked.
- **F13**: two stored outputs that differ as text but resolve to the same folder (a symlink in the
  output path) are no longer counted together, so the delete wording could say "will be deleted"
  where it said "another book uses it". The delete handler re-checks ownership under the
  publication lock, so only the wording is affected.
- **matchbench** was not run: no change touches matching, tiering or unit selection.
- **E501 drift between commits.** The pre-commit long-line check skipped files that were still
  untracked, so 85a1b24 (F06) added 1 test line over 110 columns, and 58291d6, cc3d7eb and 7273a2b
  added 10 more in their new test files. Their gate blocks below show it (e.g. `0 -> 1`).
  f168195 wraps all 11, and its gate is the one that shows the branch back to the baseline (no
  E501 added in any file the branch touches).
- One process note: F03 and F14 were each amended once before their gate ran. F03 fixed a
  111-column line; F14 folded in a test-harness fix for `tests/test_fix_c2_delete_truth.py`, which
  was red at the first F14 commit. Only the amended shas above were gated; nothing was pushed.

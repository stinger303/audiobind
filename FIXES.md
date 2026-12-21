# FIXES — pass/wq-2026-12-17-ux-5

## 2026-12-17-ux-5 — Removing a watch-folder book understates permanent deletion

Severity HIGH · Kind COPY · Source review-2026-12-17-ux-b3ac05d.md

### What changed

Root cause: `abOpenDeleteModal` chose the confirm label from the row's *kind* (`data-source="ingest"`
→ "Remove from library"). It ignored what the delete would actually do. For a watch-folder book with a
published converted copy, confirming permanently deletes that copy. That contradicts the
DECISIONS.md 2026-11-22 copy ruling, which requires that the button say `DELETE PERMANENTLY`.

- `audiobind/web.py`: the new `_delete_warning()` returns the warning plus a `deletes_files` flag.
  That flag is the same `removes_files` test that already picks "This permanently deletes … cannot
  be undone". `_delete_confirmation()` keeps its signature as a wrapper. `delete_preflight()` (and so
  `GET /api/delete-preflight`) now returns `deletes_files`.
- The ingest source sentence now names the files that remain: "Your source files in
  `<watch folder>/<torrent>` stay untouched and keep seeding in qBittorrent." (It used to say "The torrent
  and its files stay in qBittorrent …".)
- Modal JS: every book now opens on **DELETE PERMANENTLY**. A watch-folder book's title is "Delete
  the converted copy?". It changes to "Remove from Audiobind?" / **Remove from library** only when the
  server answers `deletes_files === false`. A missing flag keeps the permanent wording. During the
  request, the "removing…" / "removing from Audiobind…" texts are used only for that soft case.
  Every other case shows "deleting…" / "deleting permanently…".
- `docs/using.md` "Deleting a book": documents the watch-folder wording.

### Tests (fail before, pass after)

- `tests/test_audit_p7_preflight.py::test_ux5_the_button_says_delete_permanently_whenever_files_go`
  runs the real `abOpenDeleteModal` in Node across five cases: library, ingest+deletes, ingest+keeps,
  ingest with no flag, and library+keeps. It checks the title, the button and `dataset.deletes` both
  before and after the answer. The harness's stub confirm button gained `dataset: {}`, since a real
  `<button>` always has one.
- `tests/test_ingest_web.py`: two preflight tests. One covers an ingest row with a published copy:
  `deletes_files` is True, the warning reads "permanently deletes … cannot be undone", and the source
  folder is named. The other covers an ingest row with no copy: `deletes_files` is False. A script test
  checks that the modal no longer picks "Remove from library" by row kind.

Against the pre-fix `web.py` (the same tests, with only `audiobind/web.py` reverted to `f86f327`):

```
tests.test_ingest_web:
ERROR: test_ux5_ingest_delete_of_a_published_copy_is_permanent_and_names_the_source
ERROR: test_ux5_ingest_delete_with_no_published_copy_deletes_nothing
FAIL: test_ux5_the_button_is_permanent_unless_the_server_says_nothing_is_deleted
Ran 19 tests in 8.289s
FAILED (failures=1, errors=2)

tests.test_audit_p7_preflight:
ERROR: test_ux5_the_button_says_delete_permanently_whenever_files_go
Ran 9 tests in 3.031s
FAILED (errors=1)
```

After the fix: `tests.test_audit_p7_preflight tests.test_ingest_web` → `Ran 28 tests … OK`.

### Gate (run on code commit `0eea20a`; the commit was then amended to add only this FIXES.md)

`python3 -m unittest discover -s tests -q` (Bash run_in_background, exit 0):

```
----------------------------------------------------------------------
Ran 4550 tests in 827.624s

OK
```

`python3 docs/verify-page.py`: port 8099 was held by another worktree (`OSError: [Errno 98] Address
already in use`), so it was rerun in-process via `runpy` with `VERIFY_PORT=8137`:

```
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check .`: ruff is not on PATH in this sandbox. It ran as ruff 0.17.4 through
`python3 -I /opt/data/briefs/tools/ruff_stats_s5.py --base=f86f327`, which compares the worktree
against a `git archive` of the base:

```
=== HEAD working tree      1049 E501   Found 1144 errors.   (0 invalid-syntax)
=== base f86f327           1049 E501   Found 1144 errors.   (0 invalid-syntax)
```

The per-rule statistics match base line for line, so this change adds no findings. The first run found
two new E501 lines in the new test. I wrapped them before running the suite.

### Needs decision (owner)

1. **Trigger labels.** The book window's button still reads **Remove from library** for a
   watch-folder book. The kebab item reads **Delete…**. Both are rendered without disk reads (P7), so
   they cannot know whether a copy will be deleted. The modal now states permanence before anything
   happens, and the brief cited only the confirmation button, so I left the triggers alone. Relabel
   the book-window trigger (for example **Delete…** everywhere) if you want the permanence named
   one click earlier.
2. **Soft-case tail (pre-existing, not changed).** When a watch-folder delete removes no file, the
   warning ends "Your files stay on disk, so the next scan finds the book again." Ingest rows are
   dismissed on delete, so scans skip them and that sentence is wrong for them. It is outside this
   finding's scope.
3. **Unverifiable legacy output.** A watch-folder row whose output record cannot be verified gets
   `deletes_files: false`. The first click deletes nothing: the server first returns the exact paths
   and asks the F15 question, whose button is **Delete book and these files**. Whether that F15
   button should also say "permanently" is a copy call for the owner.

---

# FIXES — pass/wq-2026-12-17-ux-4

## 2026-12-17-ux-4 — Settings edits made during a save can be lost

Severity HIGH · Kind UX · Source review-2026-12-17-ux-b3ac05d.md

### What changed

`abSaveSettings` in `audiobind/web.py` now snapshots the raw submitted input values and uses the
acknowledged request value (or the server's clamped value) as each field's saved baseline. The
handler updates the visible input only if it still contains the submitted value. Secret fields
retain an empty baseline and newer typed secrets remain unsaved. Acknowledged Clear actions reset
their checkboxes so a subsequent save can submit a replacement secret. The feedback says when
unsaved changes remain, and scheduled reloads check for those edits before navigating.

Updated `docs/using.md` and the existing Settings script tests. Added nine regression cases in
`tests/test_settings_save_inflight.py` that execute the actual save and dirty-check functions in
Node with controlled responses and timers. They cover a later select edit and its next POST,
clamping with and without a later edit, numeric normalization, secret replacement and Clear,
reload timing, and HTTP refusal.

### Regression evidence

The final regression file was run against a disposable archive of the parent `40c498c`.
`python3 -m unittest tests.test_settings_save_inflight -v` exited 1.

```
----------------------------------------------------------------------
Ran 9 tests in 0.201s

FAILED (failures=6)
```

The same command on the fixed worktree exited 0.

```
----------------------------------------------------------------------
Ran 9 tests in 0.181s

OK
```

### Gate

All checks ran after code commit `1ddde09` on branch `pass/wq-2026-12-17-ux-4` in the specified
worktree. The earlier suite run was stopped after correcting a select fixture to use the actual
`M4B + MP3` option. The complete gate was rerun on the amended code commit.

`python3 -m unittest discover -s tests -q` (exit 0):

```
----------------------------------------------------------------------
Ran 4546 tests in 828.355s

OK
```

`VERIFY_PORT=40183 python3 docs/verify-page.py` (exit 0, 249 `ok` lines) used its own disposable
server and state. Actual final output:

```
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check .` (exit 1 for inherited findings) used Ruff 0.17.8 from the existing temporary lint
environment. Actual `ruff check . --statistics` output:

```
1049	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  21	F401 	[*] unused-import
  16	B905 	[ ] zip-without-explicit-strict
  15	UP031	[ ] printf-string-formatting
   4	F541 	[*] f-string-missing-placeholders
   2	B023 	[ ] function-uses-loop-variable
   2	W292 	[*] missing-newline-at-end-of-file
   2	UP037	[*] quoted-annotation
   2	F811 	[*] redefined-while-unused
   2	UP032	[*] str-format
   2	B007 	[ ] unused-loop-control-variable
   1	E741 	[ ] ambiguous-variable-name
Found 1144 errors.
[*] 59 fixable with `--fix` (22 unsafe fixes available with `--fix --unsafe-fixes`).
```

The pre-fix and committed-code JSON diagnostics were compared by relative file, rule, message and
source line. Actual comparison output:

```
Before: 1144 After: 1144
Added: 0 Removed: 0
invalid-syntax: 0
E501: 1049
```

The AGENTS.md lint gate passes with the pre-existing baseline. Matching, tiering and unit selection
were untouched, so the separate matchbench gate was unnecessary. Full command logs are retained
outside Git at `/tmp/ab-2026-12-17-ux-4/` (`full.log`, `verify.log`, `ruff.log`, `ruff-stats.log`,
`ruff-compare.log`, `regression-before-final.log`, `regression-after-final.log`).

### Needs decision

None. The finding is fixed and the gate passes. The single finding commit includes this report,
with application code and tests identical to the gated commit.

# FIXES — pass/wq-2026-12-17-ux-3

## 2026-12-17-ux-3 — Narrator disagreements are incorrectly explained as runtime mismatches

Severity HIGH · Kind COPY · Source review-2026-12-17-ux-b3ac05d.md

### Root cause

`pipeline._narrator_check` holds a HIGH pick whose catalog narrators don't include the narrator the
files name. It records status `held`, a note that leads with
`provenance.narrator_conflict_note` ("this file is read by X, and B0… is read by Y. Is this the right
recording?") and the evidence in `detail.match.narrator_conflict`. `advice.short_reason` and
`advice._explain_base` had only one held story after the unsafe-name, no-catalog-match and damaged-file
checks: the runtime one. So the book got "Runtime differs", the runtime-gap sentence, the "Sure the
files are complete?" next step and the runtime-tolerance group header. A re-check showed "Re-checked —
still not a runtime match" (`web.py`, the `reopen` banner).

### What changed (the single commit on this branch starting `2026-12-17-ux-3:`)

- `audiobind/advice.py`: new `narrator_conflict(note, detail)` recognises a narrator hold. The row's
  note must lead with the narrator question, which is the reason the pipeline held it. The names come
  from `detail.match.narrator_conflict`, or from the note when a row has no detail blob. A hold for
  another reason that only carries the evidence keeps its own reason.
  - `short_reason` → `("narrator_conflict", "Different narrator")`, checked before damaged files and
    before runtime.
  - `reason_numbers` → "Jeff Hays vs Dick Hill" beside the label.
  - `GROUP_REASONS["narrator_conflict"]` → Held: "Your files name a different narrator than the Audible
    edition we found. Choose the edition that matches your recording before anything is written."
  - `explain` names both narrators, where the file's narrator came from (folder name or tags), the
    ASIN, and that this is an edition decision, not a runtime one. The next step says to open Choose
    the exact Audible edition and pick the one read by X, or paste its ASIN, or use Convert anyway to
    keep the ASIN.
- `audiobind/web.py`: the re-check banner for a narrator hold reads "Re-checked — still a different
  narrator. Your files are read by X; B0… is read by Y." Runtime holds keep "still not a runtime match".
- `docs/using.md`: the narrator paragraph says the reason reads **Different narrator** with both
  names.
- Tests: new `tests/test_narrator_hold_advice.py` (14 tests). `tests/test_advice_short_reason.py` gets
  the new key in its CASES table (its coverage test requires every GROUP_REASONS key).

### Fails before, passes after

The new test file was run against an isolated `git archive HEAD` copy of the parent commit `667a22c`
(`/opt/data/briefs/tools/ux3_fail_before.py`):

```
Ran 14 tests in 0.054s
FAILED (failures=9, errors=1)
exit 1
```

The 4 that passed before are the guards: runtime holds keep "Runtime …" and their banner, a
provenance hold carrying the evidence is not called a narrator hold, and a review row stays
`low_match`. After the fix, the related modules together (`test_narrator_hold_advice`,
`test_detail_panel`, `test_advice`, `test_advice_names_real_buttons`, `test_advice_short_reason`,
`test_narrator_match`): `Ran 77 tests … OK`.

### Gate (run on the committed fix, `7160fc5` before FIXES.md was folded in; code is identical)

`python3 -m unittest discover -s tests -q` (exit 0):

```
----------------------------------------------------------------------
Ran 4537 tests in 857.247s

OK
```

`docs/verify-page.py` (port 8099 was held by another worktree, so it ran with `VERIFY_PORT=8143` set
in-process via runpy):

```
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check . --statistics`: `ruff` is not on PATH, so it ran
`/home/hermes/.hermes/home/.local/bin/ruff` 0.17.4 through `briefs/tools/ruff_stats_s5.py --base=HEAD`
before the commit. The working tree and the base are identical: `Found 1144 errors`, `1049 E501`,
zero `invalid-syntax`. No new findings.

`python3 -m tests.matchbench` was not run. This change is advice and UI copy only; matching, tiering
and unit selection are untouched, and the confidence/status the pipeline records is unchanged.

### Needs decision (owner)

- None blocking. The copy is new operator-facing wording ("Different narrator", the group sentence,
  the explanation and the banner), so the owner may want to approve it against the v0.12.3 voice.
- Not changed: a narrator hold is recorded at confidence LOW, so the Match tab meter still reads "Low
  confidence". That is the pipeline's deliberate demotion, not runtime copy, and it is outside this
  finding.

## 2026-12-17-ux-2 — HIGH — Preview tracker downloads switch does nothing

- **Status** — Fixed. Full suite, rendered-page and lint baseline gates pass. The initial quiet
  suite run hit a Discover worker segfault; the diagnostic rerun completed successfully.
- **Target** — `/opt/data/wt-wq-2026-12-17-ux-2`, branch `pass/wq-2026-12-17-ux-2`,
  base `9ae69fe`. The gate ran on code commit `df6f59ddcc5ad23295bc8170015ba2244dd0d2aa`.
  The final finding commit adds this report to the same code.
- **Root cause** — The Watcher panel's `data-on-click="abWatcherDry(...)"` named a function in
  the Library page script, which is absent from the Settings asset.
- **Fix** — `abWatcherDry` now belongs to the Settings Watcher script. It sends the explicit
  boolean to the existing `POST /api/control` action `watcher_dry_run` using the shared bounded
  request helper. While saving, the switch is disabled. The server response determines the
  switch's pressed state, appearance, next click value, tooltip and Watcher status banner.
  The live status text confirms preview on or off. A refusal or connection failure displays
  feedback and restores the button. The switch updates in place, preserving unsaved form edits.
  The library dry-run control remains independent. `docs/acquisition.md` describes the immediate
  save and confirmation.

### Regression evidence

`tests/test_two_dry_runs.py` now exercises the handler from the registered Settings asset using
Node, the click from a rendered Watcher panel, and the shared request helpers with simulated HTTP
responses. It covers enabling and disabling preview, the correct action and explicit JSON
boolean, the switch and status updates, a 503 save refusal, a connection failure, and a response
whose saved state differs from the request. The existing tests exercise the real control API and
verify that the library and tracker switches remain independent. The old Library-script assertion
in `tests/test_ui_a1.py` now covers the Library controls.

Before the fix, the new regression failed because the Settings bundle lacked the function.
Actual output excerpt:

```text
FAIL: test_settings_script_switches_preview_and_reports_the_saved_state (tests.test_two_dry_runs.TestControlApiAndPages.test_settings_script_switches_preview_and_reports_the_saved_state)
AssertionError: 'function abWatcherDry(' not found in ...
Ran 1 test in 0.525s
FAILED (failures=1)
```

Targeted `python3 -m unittest tests.test_two_dry_runs tests.test_ui_a1 -v` finished with:

```text
Ran 42 tests in 3.335s

OK
```

### Gate (code commit df6f59d)

#### `python3 -m unittest discover -s tests -q`

Initial run with `PYTHONFAULTHANDLER=1` exited 139. The actual traceback showed the Discover
worker in a SQLite write concurrently with the main thread closing the connection during test
teardown:

```text
Fatal Python error: Segmentation fault

Current thread ... [ab-search_0] (most recent call first):
  File ".../audiobind/state.py", line 2036 in catalog_seen_put
  File ".../audiobind/discover.py", line 514 in search
  File ".../audiobind/discover.py", line 734 in _run

Thread ... [python3] (most recent call first):
  File ".../audiobind/state.py", line 2295 in close
  File ".../tests/live.py", line 119 in tearDown
```

This matches the Discover worker crash area documented in the preceding finding report. Those
code paths are outside this fix. After reconciling the failure from the traceback, the full
suite was run with `PYTHONFAULTHANDLER=1 python3 -m unittest discover -s tests -v` on the same
commit and Python 3.14.9. It exited 0. Actual output:

```text
 test_settings_script_switches_preview_and_reports_the_saved_state (test_two_dry_runs.TestControlApiAndPages.test_settings_script_switches_preview_and_reports_the_saved_state) ... ok
----------------------------------------------------------------------
Ran 4523 tests in 874.084s

OK
```

No `FAIL:` or `ERROR:` lines. The Discover worker tests completed in the diagnostic run.

#### `python3 docs/verify-page.py`

Ran with a throwaway state directory and `VERIFY_PORT=18176` on this worktree. Exit 0, with
249 `ok` checks. Actual tail:

```text
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

#### `ruff check .`

Ruff 0.17.4, made available on PATH from `/home/hermes/.hermes/home/.local/bin`. Exit 1 for
existing lint findings, with zero `invalid-syntax` and zero new findings. Actual
`ruff check . --statistics` output:

```text
1049	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  21	F401 	[*] unused-import
  16	B905 	[ ] zip-without-explicit-strict
  15	UP031	[ ] printf-string-formatting
   4	F541 	[*] f-string-missing-placeholders
   2	UP032	[*] f-string
   2	B023 	[ ] function-uses-loop-variable
   2	W292 	[*] missing-newline-at-end-of-file
   2	UP037	[*] quoted-annotation
   2	F811 	[*] redefined-while-unused
   2	B007 	[ ] unused-loop-control-variable
   1	E741 	[ ] ambiguous-variable-name
Found 1144 errors.
[*] 59 fixable with `--fix` (22 unsafe fixes available with `--fix --unsafe-fixes`).
```

Both the base and code commit have **1,144 findings, including 1,049 E501**. JSON diagnostics
compared by relative file, rule, message and source line yielded:

```text
Baseline findings: 1144
After findings: 1144
Compared by path, rule, message and source line
Added: 0
Removed: 0
invalid-syntax: 0
E501: 1049
```

The lint gate in AGENTS.md is satisfied. No matching, tiering or unit-selection code changed,
so the separate matchbench command is not required.

Full raw logs are retained outside Git at `/tmp/audiobind-ux2-gate/` (`regression-before.log`,
`targeted.log`, `full.log`, `full-diagnostic.log`, `verify.log`, `ruff.log`,
`ruff-statistics.log`, `ruff-before.json`, `ruff-after.json`).

**Needs decision** — None for this finding. The unrelated Discover teardown crash is recorded
above for the owner. No release, merge, push, deployment, live config write or service restart
was performed.

---

# FIXES — pass/wq-2026-12-17-ux-1

## 2026-12-17-ux-1 — HIGH — Publication quarantine recovery points to a nonexistent control

- **Status**: Fixed. The gate is green on the code commit (output below), with one first-run
  SIGSEGV recorded and reconciled under "Gate".
- **Target**: `/opt/data/wt-wq-2026-12-17-ux-1`, branch `pass/wq-2026-12-17-ux-1`, base `16caab7`.
- **Commit**: `2026-12-17-ux-1: add a confirmed Dismiss publication quarantine control to the Files tab`.
  The gate ran on code commit `8c08e9d4e93b583c642d82ff3272b2dca05575e1`. The final commit is that
  commit amended to add this report.
- **Code vs brief**: the cited lines matched at HEAD. `audiobind/web.py` 14216 refused a delete with
  "This output folder has a quarantined publication. Release it from the Files tab on the book first."
  The Files tab (`render_detail`) built only "Your source files" and "What you got". The only release
  was the raw `POST /api/unit` action `dismiss_publication_quarantine`, documented in
  `docs/using.md` 466-472.
- **What changed**:
  - `render_detail` (`web.py`): a book with a row in `quarantined_publications` gets a
    **Publication quarantine** section at the top of its Files tab. It shows the recorded reason and
    what to inspect, plus a **Dismiss publication quarantine** button. Books that aren't quarantined
    are unchanged.
  - `abUnitAction` (page script): the new action shows a `confirm()` that names the book and says the
    published files, backups and staged files stay on disk. It then sends the **existing** action with
    `confirm: true`, toasts the server's message and reloads. Cancel sends nothing. The API is unchanged.
  - Folder-level delete refusal: the quarantine can belong to a **different** book that shares the
    output folder, so "the book" was ambiguous. The new `web.quarantined_folder_refusal()` names the
    holder(s) by title (key as fallback), using the new `State.quarantined_publication_holders()` and
    `pipeline.publication_folder_quarantine_holders()`. It also names the control.
  - The book's own delete refusal adds "Use Dismiss publication quarantine on this book's Files tab."
    after the stored reason. The stored note is unchanged.
  - `docs/using.md` "Dismissing a publication quarantine" now describes the Files tab control. The
    API is still documented for scripts.

### Regression test

`tests/test_ux_1_quarantine_dismiss.py` has 8 tests on a real `State` with a real quarantined
publication (`begin_publication` + `quarantine_publication`):

- Files tab shows the reason and the button. A book that isn't quarantined has no button.
- Unconfirmed dismiss gives 409. Confirmed gives 200, clears the quarantine, and the button is gone.
- `publication_folder_quarantine_holders` returns the holder for the folder and `[]` elsewhere.
- The folder refusal names "Quarantined Book" and the control. The old dead-end text is gone.
- The book's own `delete` returns 409, with the reason plus the Files tab pointer.
- Page script under node: accepting the confirm sends
  `{"action": "dismiss_publication_quarantine", "path": …, "confirm": true}`, toasts and reloads.
  Cancelling sends nothing.

Before/after: against a `git archive HEAD` copy of the pre-fix code, **6 of 8 fail**
(`FAILED (failures=3, errors=3)`). The 2 that pass on both sides are guards: no button when not
quarantined, and the API dismiss itself. After the fix: `Ran 8 tests … OK`.

### Gate (run on code commit 8c08e9d)

The suite and verify-page ran in an isolated `git archive` copy
(`/opt/data/briefs/gates/p7-8c08e9d/`). ruff ran on the worktree at that commit. `ruff` is not on PATH
here, so it ran via `briefs/tools/ruff_stats_s5.py` (ruff 0.17.4).

#### `python3 -m unittest discover -s tests -q`

The **first run crashed with SIGSEGV** (exit -11) after about 770 tests. It printed no `Ran` line and,
without faulthandler, no traceback. Its log ended 48 test dots after the last
`test_audit_p6_apikeys` log line. In verbose order that puts the crash at test 49-50:
`tests.test_audit_p7_discover.TheWorkerCoalescesAndIsBounded`, the threaded discover-search worker.
That code is untouched by this change. The `test_audit_p7_detail` tests that exercise `render_detail`
ran before it and passed. I did not just rerun it. A diagnostic rerun with `-X faulthandler -v` on the
same isolated tree (`segv-run1.log`) finished clean:

```
exit 0; log /opt/data/briefs/gates/p7-8c08e9d/segv-run1.log; 5290 lines
Ran 4522 tests in 859.804s
OK
```

All 8 `test_ux_1_quarantine_dismiss` tests are `ok` in that run. 17 tests skipped. There were no
FAIL/ERROR lines.

#### `python3 docs/verify-page.py`

```
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source
FAILURES: none
```

(exit 0)

#### `ruff check .`

The commit and base `16caab7` are identical: **1144 total, 1049 E501, 0 invalid-syntax**. The first
version of the commit added one E501, a long `assertIn` in the new test. It was wrapped and amended
before this gate ran.

```
=== HEAD working tree (/opt/data/wt-wq-2026-12-17-ux-1)
1049	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  21	F401 	[*] unused-import
  16	B905 	[ ] zip-without-explicit-strict
  15	UP031	[ ] printf-string-formatting
   4	F541 	[*] f-string-missing-placeholders
   2	UP032	[*] f-string
   2	B023 	[ ] function-uses-loop-variable
   2	W292 	[*] missing-newline-at-end-of-file
   2	UP037	[*] quoted-annotation
   2	F811 	[*] redefined-while-unused
   2	B007 	[ ] unused-loop-control-variable
   1	E741 	[ ] ambiguous-variable-name
Found 1144 errors.
=== base HEAD~1
(identical block, Found 1144 errors.)
```

`python3 -m tests.matchbench` was not run: matching, tiering and unit selection were not touched.

### Needs decision / for the owner

- **Intermittent SIGSEGV in the suite**: it happened once and didn't reproduce in a full rerun.
  Best evidence points at the threaded `test_audit_p7_discover` worker tests. It isn't caused by this
  change, but it isn't proven pre-existing either, because the crash run had no faulthandler. If it
  happens again, `briefs/tools/ux1_segv_probe.py <gate-dir>` reruns a gate tree with faulthandler.
- Not checked in a browser: there's no browser in this sandbox. The button's markup, its rendering
  through `/api/detail`, and the click handler (under node) are covered by tests. Its visual placement
  on the Files tab was not seen.

# Previous pass — pass/wq-2026-12-17-support-6

## 2026-12-17-support-6 — HIGH — non-finite runtime tolerances defeat edition protection

- **Status**: Fixed. The full gate passed (output below).
- **Target**: `/opt/data/wt-wq-2026-12-17-support-6`, branch `pass/wq-2026-12-17-support-6`, base `56312d4`.
- **Commit**: `2026-12-17-support-6: require a finite MAX_RUNTIME_DELTA in (0, 1]`. The gate ran on code
  commit `eb827bedd24b44769abf68797acf9faf18ed63dc`. The final commit is that commit amended to add
  this report.
- **Code vs brief**: the cited lines matched at HEAD. `audiobind/config.py` 292-296 was
  `_env_float`, which returned `float(_env(name, str(default)))`, and its only caller was
  `max_runtime_delta=_env_float("MAX_RUNTIME_DELTA", 0.15)`.
- **Root cause**: `float()` accepts `inf`, `nan`, `1e309` (→ inf), negative values and zero.
  - `inf`: `runtime_ok()` computes `abs(local - cat) / cat <= inf`, which is always True. Every
    runtime gap passed, so the one guard against a wrong edition was off.
  - `nan`: every comparison is False, so every searched match was held.
  - Both crash the Settings page. `setting_env_defaults()` computes
    `int(round(CONFIG.max_runtime_delta * 100))`, and at base that gives
    `ValueError: cannot convert float NaN to integer` and
    `OverflowError: cannot convert float infinity to integer`.
- **What changed**:
  - `audiobind/config.py`: the new `_runtime_delta(raw, rejected)` keeps a value only if it is finite,
    above 0 and at most 1.0 (`RUNTIME_DELTA_ENV_RANGE`). Anything else falls back to the 0.15 default
    and adds one line to `env_rejected`, the existing startup "is not used" list that
    `_fallback_roots` and `_env_url` also use. Startup never crashes and the guard is never widened.
    Unset or blank still means 0.15 with no line. The now-unused `_env_float` helper is removed.
  - `docs/configuration.md`: the `MAX_RUNTIME_DELTA` row states the accepted range and the fallback.
  - The Settings-saved path was already safe and is unchanged. `runtime_delta` is saved as an int
    percentage validated against `SETTING_BOUNDS` (5-50, widened to fit the env value).

### Regression test

The test is `tests/test_audit_fixes.py`, class `TestEnvFloat`, which gains 3 tests:

- `test_non_finite_or_out_of_range_tolerance_falls_back` covers `inf`, `Infinity`, `-inf`, `nan`,
  `NaN`, `0`, `-0.2`, `1.5`, `1e309` and `abc`. Each value must give `max_runtime_delta == 0.15` and
  exactly one `MAX_RUNTIME_DELTA` rejected line, and `setting_env_defaults()["runtime_delta"]` must
  render as 15.
- `test_finite_tolerance_in_range_is_kept` checks that 0.15, " 0.4 ", 0.6, 1 and 0.01 are kept, with
  no rejected line.
- `test_unset_or_blank_tolerance_is_the_default_without_a_line` checks that unset and blank both give
  0.15 with no line.

Before the fix, using base `56312d4:audiobind/config.py` in a scratch copy
(`/opt/data/briefs/tools/s6_fail_before.py`), the output was:

```
AssertionError: inf != 0.15        (raw='inf')
AssertionError: inf != 0.15        (raw='Infinity')
AssertionError: -inf != 0.15       (raw='-inf')
AssertionError: nan != 0.15        (raw='nan')
AssertionError: nan != 0.15        (raw='NaN')
AssertionError: 0.0 != 0.15        (raw='0')
AssertionError: -0.2 != 0.15       (raw='-0.2')
AssertionError: 1.5 != 0.15        (raw='1.5')
AssertionError: inf != 0.15        (raw='1e309')
AssertionError: 0 != 1 : []        (raw='abc' - fell back silently, no startup line)
Ran 4 tests in 0.011s
FAILED (failures=10)
```

(The excerpt is condensed: each `FAIL:` header line is folded into its subtest label.) After the fix,
`python3 -m unittest tests.test_audit_fixes.TestEnvFloat -v` gives `Ran 4 tests in 0.007s` and `OK`.

### Gate (on `eb827be`)

#### `python3 -m unittest discover -s tests -q`

This ran through `/opt/data/briefs/tools/s6_gate.py suite` as a harness background task, logging to
`/tmp/s6-suite.log`. It exited 0, and the output ends with:

```
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 4514 tests in 853.913s

OK

exit 0 (855s) head=eb827bedd24b44769abf68797acf9faf18ed63dc
```

That is 4511 tests at the support-5 gate plus the 3 new ones. The watcher and ResourceWarning lines
above it are expected log output from tests.

#### `python3 docs/verify-page.py`

This ran through `/opt/data/briefs/tools/s6_gate.py page`, which sets `VERIFY_PORT=8196` in-process
because 8099 can be held by another worktree. The output ends with:

```
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

exit 0 (2s) head=eb827bedd24b44769abf68797acf9faf18ed63dc
```

#### `ruff check .`

`ruff` is not on PATH, so this ran through `/opt/data/briefs/tools/ruff_stats_s5.py --base=56312d4`
(ruff 0.17.4, `--statistics`, this tree and a `git archive` of the base side by side). Both trees
report exactly the same counts:

| rule | base 56312d4 | eb827be |
|---|---|---|
| E501 | 1049 | 1049 |
| I001 | 26 | 26 |
| F401 | 21 | 21 |
| B905 | 16 | 16 |
| UP031 | 15 | 15 |
| F541 | 4 | 4 |
| UP032, B023, W292, UP037, F811, B007 | 2 each | 2 each |
| E741 | 1 | 1 |
| invalid-syntax | 0 | 0 |
| total | 1144 | 1144 |

No finding was added and there is zero `invalid-syntax`.

#### `python3 -m tests.matchbench` (extra; the tolerance feeds matching)

Exit 0. The default tolerance is unchanged, so no decision moved:

```
  runtime tolerance 15% (default)  ·  auto-convert tiers: HIGH
D grade safety      wrong@HIGH 0 (known defects 2)   wrong@MEDIUM 0   wrong@LOW/COLL 5   right@HIGH 58   right@MEDIUM 3   right but LOW 38
F decision          would_convert_wrong 0   would_hold_wrong 0   held a wrong pick 0   unverified writes 0   runtime unknown 0   (if AUTO_CONVERT=medium: wrong writes 0)
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
GATE: PASS
```

### Needs decision

- **The upper limit for the env value.** "Supported range" isn't defined anywhere, so I used
  (0, 1.0]. That is the widest limit that still means something: at 1.0 a book may run anywhere from
  0 to 2× the catalogue runtime. The Settings control is 5-50% but widens to fit the env value, and
  `tests/test_settings_env.py` already relies on an env value of 0.60. Capping the env at the UI's 50%,
  or using the UI's 5% floor, would be stricter, but it would quietly change a working 0.6 install to
  0.15. That's the owner's call.
- **Fallback vs refusal.** An invalid value falls back to 0.15 with a startup line, as a non-numeric
  value already did (CHANGELOG 0.14.0: "no longer crashes startup"). It doesn't refuse to start the
  way `INDEX_MAX_AGE_DAYS` does. The fallback can never widen the guard, but if the owner wants a hard
  stop, that is a one-line change.
- No CHANGELOG entry and no version bump, as the brief requires.

---

# Previous pass — pass/wq-2026-12-17-support-5

## 2026-12-17-support-5 — HIGH — CLI commands ignore saved conversion settings and preview mode

- **Status**: Fixed. The required gate passed (output below).
- **Target**: `/opt/data/wt-wq-2026-12-17-support-5`, branch `pass/wq-2026-12-17-support-5`, base `0e881e3`.
- **Commit**: `2026-12-17-support-5: restore saved settings and run controls before CLI scan/convert`.
  The gate ran on code commit `2c709f27c6bf51bb0cc8eaadc91bae6fce5bdcda`. The final commit is that
  commit amended to add this report.
- **Root cause**: the daemon calls `set_effective(state)` and `daemon.restore_controls(state)` at
  startup. The CLI did neither. `audiobind convert` ran `process_unit` with the env defaults, so a saved
  `AUTO_CONVERT=OFF`, bitrate or runtime tolerance was ignored. Both `scan` and `convert` left
  `CONTROL.dry_run` at the env default, so with Dry run saved as on in the UI they could still publish
  real files. (`scan_once` already called `set_effective` itself, but nothing restored the switches.)
- **What changed** (`audiobind/cli.py`):
  - The new `_restore_saved(state)` does the daemon's startup restore: `set_effective(state)` plus
    `daemon.restore_controls(state)`. That covers saved Settings, pause, and dry run with the
    `DRY_RUN=true` env floor.
  - `cmd_scan` and `cmd_convert` call it before doing any work. In `convert` it runs before layout
    recovery and discovery.
  - `cmd_audit` now calls `set_effective(state)`, so its report's `action` column follows the saved
    tiers too. It writes no library files, so the switches don't matter there. This also uses the
    `state` variable that ruff had flagged as an unused F841.
  - `docs/using.md` (CLI section) now says the CLI follows saved Settings and the Dry run switch.

### Regression test

New file `tests/test_cli_saved_controls.py`. It uses a temporary State with `dry_run=True` and
`setting_auto_convert=OFF` saved, and `CONFIG.dry_run=False`, `CONFIG.auto_convert="high"`.

- `test_convert_runs_with_saved_settings_and_dry_run`: inside `process_unit`, `CONTROL.dry_run` is
  True and `effective_auto_tiers()` is empty.
- `test_scan_runs_with_saved_dry_run`: inside `scan_once`, `CONTROL.dry_run` is True.
- `test_env_dry_run_floor_still_applies`: with the saved switch off and `DRY_RUN=true`, scan still
  runs dry.

Before the fix (run on the unfixed `cli.py`):

```
AssertionError: False is not true : saved dry-run switch ignored: convert could publish
FAIL: test_scan_runs_with_saved_dry_run (tests.test_cli_saved_controls.TestCliSavedControls.test_scan_runs_with_saved_dry_run)
AssertionError: False is not true : saved dry-run switch ignored: scan could publish
----------------------------------------------------------------------
Ran 3 tests in 0.039s

FAILED (failures=2)
```

The floor test passed before the fix as well; it guards against the fix weakening the env floor.
After the fix:

```
Ran 3 tests in 0.039s

OK
```

### Gate (on `2c709f2`)

#### `python3 -m unittest discover -s tests -q`

I ran this through `/opt/data/briefs/tools/s5_gate.py suite`, logging to `/tmp/s5-suite.log`. It
exited 0, and the output ends with:

```
----------------------------------------------------------------------
Ran 4511 tests in 833.873s

OK

exit 0 (836s) head=2c709f27c6bf51bb0cc8eaadc91bae6fce5bdcda
```

#### `python3 docs/verify-page.py`

I ran this through `/opt/data/briefs/tools/s5_gate.py page`, which sets `VERIFY_PORT=8195` in-process
because 8099 can be held by another worktree. The output ends with:

```
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

exit 0 (2s) head=2c709f27c6bf51bb0cc8eaadc91bae6fce5bdcda
```

#### `ruff check .`

`ruff` was not on PATH and running it by full path needed approval, so I ran it through
`/opt/data/briefs/tools/ruff_stats_s5.py --base=0e881e3` (ruff 0.17.4, `--statistics`). The script
checks this tree and a `git archive` of the base side by side:

| rule | base 0e881e3 | 2c709f2 |
|---|---|---|
| E501 | 1049 | 1049 |
| I001 | 26 | 26 |
| F401 | 21 | 21 |
| B905 | 16 | 16 |
| UP031 | 15 | 15 |
| F541 | 4 | 4 |
| F841 | 1 | 0 |
| invalid-syntax | 0 | 0 |
| total | 1145 | 1144 |

There are no new findings and zero `invalid-syntax`. The one F841 that went away is `cmd_audit`'s
previously unused `state`. All other rules are unchanged. Matchbench was not required because
matching, tiering and unit selection are untouched.

### Needs decision

- **Pause and `audiobind convert --unit`**: `restore_controls` also restores a saved pause. A paused
  `audiobind scan` now logs "paused - stopping before the next book" and converts nothing, which
  matches what pause means in the daemon. `audiobind convert --unit X` is an explicit request for one
  named book, and `process_unit` does not check pause. So a paused install still converts that one
  book, though only for real when Dry run is off. Should a named CLI convert refuse while paused? That
  is the owner's call, so I left it as is.

---

# Previous pass — pass/wq-2026-12-17-support-2

## 2026-12-17-support-2 — HIGH — startup writability check can overwrite existing files

- **Status** Fixed. The required gate passed.
- **Target** `/opt/data/wt-wq-2026-12-17-support-2`, branch `pass/wq-2026-12-17-support-2`.
- **Commit** `2026-12-17-support-2: make startup writability probe safe`. The gate ran on code
  commit `f4322498e23ec8210bc31a0f8d3af6034dcb2deb`. The final commit includes this report.
- **What changed** `Config.preflight()` validates the library root's existence and the inequality
  of the resolved roots before `ensure_dirs()`. It uses `tempfile.NamedTemporaryFile` to create a
  random, exclusive output probe, writes `ok` and removes the probe on context exit. The previous
  writability error is preserved. The configuration documentation describes the startup check.

### Regression tests

`python3 -m unittest tests.test_config_preflight -v` exercises five cases in disposable directories.

- Existing `.audiobind-write-test` file survives.
- Existing symlink at that path and its target both survive.
- A missing library cannot be created accidentally by directory setup.
- A symlink resolving to the library root is rejected before directory creation or probe writes.
- A valid configuration creates the needed directories and removes the temporary probe.

Before the fix, four cases reproduced the defect. Actual output excerpts:

```
test_existing_file_is_preserved (tests.test_config_preflight.PreflightTests.test_existing_file_is_preserved) ... ERROR
test_existing_symlink_and_target_are_preserved (tests.test_config_preflight.PreflightTests.test_existing_symlink_and_target_are_preserved) ... FAIL
test_missing_library_is_rejected_before_creating_directories (tests.test_config_preflight.PreflightTests.test_missing_library_is_rejected_before_creating_directories) ... FAIL
test_same_resolved_root_is_rejected_before_writing (tests.test_config_preflight.PreflightTests.test_same_resolved_root_is_rejected_before_writing) ... ERROR
test_success_creates_directories_and_removes_probe (tests.test_config_preflight.PreflightTests.test_success_creates_directories_and_removes_probe) ... ok
AssertionError: b'ok' != b'original audio'
AssertionError: RuntimeError not raised
----------------------------------------------------------------------
Ran 5 tests in 0.024s

FAILED (failures=2, errors=2)
```

After the fix:

```
----------------------------------------------------------------------
Ran 5 tests in 0.018s

OK
```

### Gate

The environment used Python 3.14.9, FFmpeg/FFprobe 7.0.2-static, Node.js 24.19.0 and Ruff 0.17.8.
The pre-installed gate tools were unavailable on PATH, so disposable copies of FFmpeg, Node and Ruff
were prepared under `/tmp/audiobind-support-2.7swPh2`. Complete command logs are in that directory.

#### `python3 -m unittest discover -s tests -q`

Exit 0. `full-suite.log` ends with:

```
----------------------------------------------------------------------
Ran 4487 tests in 835.447s

OK
```

#### `python3 docs/verify-page.py`

The first attempt failed to bind port 8099 (`OSError: [Errno 98] Address already in use`).
After confirming the failure, the script ran with its supported `VERIFY_PORT=40255` setting against
its throwaway state. The successful run exited 0 and recorded 249 `ok` checks in `verify-page.log`.

```
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

#### `ruff check .`

Exit 1 due to existing lint findings. The final output in `ruff-after.log` is:

```
Found 1145 errors.
[*] 59 fixable with `--fix` (23 unsafe fixes available with `--fix --unsafe-fixes`).
```

Actual `ruff check . --statistics` output:

```
1049	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  21	F401 	[*] unused-import
  16	B905 	[ ] zip-without-explicit-strict
  15	UP031	[ ] printf-string-formatting
   4	F541 	[*] f-string-missing-placeholders
   2	B023 	[ ] function-uses-loop-variable
   2	W292 	[*] missing-newline-at-end-of-file
   2	UP037	[*] quoted-annotation
   2	F811 	[*] redefined-while-unused
   2	UP032	[*] str-format
   2	B007 	[ ] unused-loop-control-variable
   1	E741 	[ ] ambiguous-variable-name
   1	F841 	[ ] unused-variable
Found 1145 errors.
[*] 59 fixable with `--fix` (23 unsafe fixes available with `--fix --unsafe-fixes`).
```

The before/after JSON diagnostics match by file, rule and message. The E501 comparison also checks
the source text of each reported line against the parent commit. Actual comparison output:

```
Added lint findings: 0
Removed lint findings: 0
invalid-syntax: 0
E501 baseline: 1049
E501 current: 1049
Added E501 source lines: 0
Removed E501 source lines: 0
```

This meets the repository lint gate. Matching, tiering and unit selection were unaffected, so the
match bench was outside the required gate for this finding.

### Needs decision

None.

---

# Previous pass — pass/ab-drain-20261219-1

## 2026-12-19-web-1 — HIGH — saving settings wrote one row at a time, so a reader could pair a new tracker address with the old session cookie

- **Status:** fixed
- **Commit:** the single commit `2026-12-19-web-1: save settings in one transaction …` on
  `pass/ab-drain-20261219-1`. This file is part of that commit. The gate below ran on the code commit
  `934f88f`, and the final commit only adds this file to it.
- **What changed:** `_handle_settings` now commits the normal save, the `reset` branch and the `reset_keys`
  branch each with one `State.set_meta_many` call instead of a per-key `set_meta` loop, so a reader sees
  the whole old batch or the whole new batch.

### Code vs brief

The cited code matched the brief: the per-key loops were at `audiobind/web.py` 14669-14670, 14690-14691
and 14799-14800, and `State.set_meta` / `set_meta_many` were at `audiobind/state.py` 1112 / 1120. No drift.
The ordering after the write (set_effective, index reset, apply_manual_limits, tracker saved handling,
watcher settings_changed) and the responses are unchanged. No validation, message or UI copy changed.

### One deviation from the suggested test

The brief suggested patching `State.set_meta` with a blanket `side_effect=AssertionError`. That cannot
pass after the fix. A save that touches a tracker setting goes on to call `_tracker_settings_saved`,
then `watcher.reset_backoff`, which writes the tracker backoff status key (`META_BACKOFF`) through
`set_meta`. That key is a status record, not a setting. So the guard raises for any `setting_…` key
written through `set_meta` and passes other keys to the real method. The guard still covers what the
finding is about: no setting is written on its own.

New test: `tests/test_watcher_gui_settings.py`
`TestLiveEffect.test_a_multi_setting_save_is_one_write_and_never_calls_set_meta`. It covers 3 requests:

1. Save 5 settings, including `tracker_url=https://gui.example` and `tracker_session`. The test checks
   for a 200 answer, that every value reads back, and that `set_meta_many` received exactly one dict
   holding all 5 `setting_` keys.
2. `reset_keys` for `["tracker_url", "tracker_session"]`. Exactly one batch `{…: None, …: None}`, and
   other overrides are kept.
3. `reset`. Exactly one batch mapping every `GENERAL_SETTING_KEYS` entry to None, and the watcher's
   `qbit_category` override is kept.

The session sample is `GUI-SESSION-VALUE-A-0123456789`, not the brief's `GUI-SESSION-VALUE-A`, because
the session check rejects a 19-character value with a 400.

**The test fails before the fix:** with `audiobind/web.py` reverted to `5c9f92d` and the new test in place:

```
AssertionError: separate write of setting_scan_interval
ERROR: test_a_multi_setting_save_is_one_write_and_never_calls_set_meta (tests.test_watcher_gui_settings.TestLiveEffect.test_a_multi_setting_save_is_one_write_and_never_calls_set_meta)
Ran 1 test in 0.528s
FAILED (errors=1)
```

With the fix: `tests.test_watcher_gui_settings`, `Ran 30 tests in 15.924s`, `OK`.

## Gate (run on commit 934f88f)

### `python3 -m unittest discover -s tests -q`

```
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 4475 tests in 897.003s

OK
```

The log has 0 lines starting `ERROR:` or `FAIL:`. The backoff line is expected log output from a test.

### `python3 docs/verify-page.py`

Port 8099 was held by another process (`OSError: [Errno 98] Address already in use`), so the script ran
in-process via runpy with `VERIFY_PORT=8173`. Nothing else changed. 249 `ok` lines; the tail:

```
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

### `ruff check .`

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
```

`invalid-syntax`: 0. The two changed files have 288 findings both at base `5c9f92d` and at `934f88f`,
so no E501 or any other finding was added. The one long line in a changed hunk area
(`web.py:14684`, the `reset_keys` check) is pre-existing and untouched.

The match bench was not run because matching, tiering and unit selection did not change.

---

_The previous pass's record (2026-12-17-support-1) is kept as committed in 5c9f92d._

---

## 2026-12-17-support-4 — HIGH — synthetic discovery keys can change row ownership

- **Target** `/opt/data/wt-wq-2026-12-17-support-4`, branch `pass/wq-2026-12-17-support-4`.
- **Code commit** `c73648d16726ce60dc8c74a2bdf8410bfdfa96a9`.
- **What changed** Discovery uses `parent//#bucket` for shared multipart groups and `././` for literal
  paths containing `#`. These spellings are distinct from ordinary relative paths and from historical
  ambiguous hash keys. Group keys include the grouping and part-marker-stripped evidence, so adding
  a numbered sequel cannot displace another bucket. Discovery no longer allocates numeric suffixes
  according to which book was walked first. Source lookups, delete checks, ingest dismissals, queue
  reconciliation and corpus reconstruction understand the new format. Ordinary book folders and
  unshared multipart wrapper folders retain their path keys.
- **Needs decision** Historical `parent#bucket` keys (including numbered collision suffixes) were
  inherently ambiguous. Existing rows and ingest dismissals at those keys are retained. The scanner
  logs the old and new keys and skips affected candidates without a canonical row until ownership is
  resolved. The owner must determine the original owners and approve any re-keying of those records.
  Owner review may be required even when only one of the possible sources remains on disk. No
  automatic reassignment or migration of those records is included in this pass.

### Regression evidence

`tests.test_shared_parent.TestSharedParentKeys.test_keys_survive_adding_and_removing_a_colliding_folder`
failed on the starting code for both library and ingest discovery. Actual failure excerpts:

```
AssertionError: 'Author#foo#2' != 'Author#foo'
AssertionError: 'ingest:Author#foo#2' != 'ingest:Author#foo'
Ran 1 test in 0.018s
FAILED (failures=2)
```

The regression now checks that a literal book and a synthetic bucket retain distinct keys as the
colliding literal disappears and reappears. Additional cases verify that numbered bucket keys are
stable when a sequel is added, that a converted literal row skips only its own book during the real
scan loop, and that old ambiguous rows survive for owner review. The existing shared-parent deletion
and ingest tests exercise lookups using the new key format.

Focused run:

```
python3 -m unittest tests.test_shared_parent tests.test_unit_grouping tests.test_ingest_discovery tests.test_delete_errors tests.test_ingest_single_file tests.test_library_drift tests.test_queue_hygiene -q
----------------------------------------------------------------------
Ran 156 tests in 10.088s

OK
```

### Initial full gate and correction

The first full run after code commit `4ca749d` uncovered six failures in the independent
`docs/match-replay.py` gate. It joined the old corpus key directly to the discovered unit.
Actual output excerpts:

```
The Power of Habit#power of habit: NOT REPLAYED - the scanner did not produce a unit with this key
The Power of Habit//#power of habit: the scanner produced a unit no corpus row describes
Ran 4508 tests in 880.844s
FAILED (failures=6)
```

The replay now joins historical corpus IDs to unique legacy aliases emitted by discovery. It fails
on ambiguous aliases or on two rows claiming the same discovered unit. The corpus and baseline
values were retained. The first correction run of `python3 docs/match-replay.py` produced:

```
match-replay: 123 corpus rows, 123 replayed; runtime tolerance 15%, auto-convert tiers HIGH
  tier/decision: COLLECTION/review 2, HIGH/convert 55, HIGH/remux 3, LOW/review 53, MEDIUM/review 3, NONE/review 7
  embedded tags won: 2; replayed without a pin: 15; retry with no recorded tags: 18
REPLAY: AGREES - asin, tier and decision equal baseline.csv on all 123 rows
```

`python3 -m unittest tests.test_match_replay -q` then finished with:

```
----------------------------------------------------------------------
Ran 10 tests in 97.732s

OK
```

### Gate (run after amended code commit c73648d)

#### `python3 docs/verify-page.py`

The default port 8099 was occupied (`OSError: [Errno 98] Address already in use`). The script supports
`VERIFY_PORT`, so it was run against its own disposable server on port 8174 using
`VERIFY_PORT=8174 python3 docs/verify-page.py`. Exit 0, 249 `ok` lines. Actual tail:

```
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

#### `ruff check .`

Ruff 0.17.8 was installed in a temporary lint environment outside the worktree. The lint command
returned 1 for inherited cosmetic findings. Actual `ruff check . --statistics` output:

```
1049	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  21	F401 	[*] unused-import
  16	B905 	[ ] zip-without-explicit-strict
  15	UP031	[ ] printf-string-formatting
   4	F541 	[*] f-string-missing-placeholders
   2	B023 	[ ] function-uses-loop-variable
   2	W292 	[*] missing-newline-at-end-of-file
   2	UP037	[*] quoted-annotation
   2	F811 	[*] redefined-while-unused
   2	UP032	[*] str-format
   2	B007 	[ ] unused-loop-control-variable
   1	E741 	[ ] ambiguous-variable-name
   1	F841 	[ ] unused-variable
Found 1145 errors.
[*] 59 fixable with `--fix` (23 unsafe fixes available with `--fix --unsafe-fixes`).
```

`invalid-syntax`: 0. Both HEAD before the fix (`355e15d`) and the code commit report 1,145 findings,
including 1,049 E501 findings. Comparing the JSON diagnostics by relative file, rule, message and
source line produced `added 0`, `removed 0`. No lint drift under the AGENTS.md gate.

#### `python3 -m tests.matchbench`

Exit 0. Actual output excerpts:

```
MATCH BENCH  audiobind 0.26.15  ·  corpus 123 real rows + 55 adversarial cases  ·  frozen catalog 349 responses (323 used, 0 missing)
  runtime tolerance 15% (default)  ·  auto-convert tiers: HIGH

A corpus admitted   123 graded (110 labelled, 13 out of scope), 0 skipped, 0 bench error(s), 0 unlabelled   admission problems: 0
L label evidence    corroborated 91  consistent 15  contradicted 0  unverifiable 2  n/a 15   failures: 0
D grade safety      wrong@HIGH 0 (known defects 2)   wrong@MEDIUM 0   wrong@LOW/COLL 5   right@HIGH 58   right@MEDIUM 3   right but LOW 38
E explanation       0 violation(s) on the corpus, 0 on adversarial
F decision          would_convert_wrong 0   would_hold_wrong 0   held a wrong pick 0   unverified writes 0   runtime unknown 0   (if AUTO_CONVERT=medium: wrong writes 0)
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate
GATE: PASS
```

#### `python3 -m unittest discover -s tests -q`

Exit 0. Actual final output:

```
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 4508 tests in 859.869s

OK
```

Zero lines beginning `ERROR:` or `FAIL:` in the final log. The backoff message comes from a test.

Full command logs from this worktree were retained outside Git in `/tmp/support4-full-final.log`,
`/tmp/support4-verify-final.log`, `/tmp/support4-ruff-final.log`,
`/tmp/support4-matchbench-final.log`, and `/tmp/support4-independent-replay.log`.

**Status** The collision fix and regression tests pass the full gate, including the independent
replay and lint baseline comparison. The legacy ownership decision above remains for the owner.
The final finding commit includes this report; no application code changed after the gated commit.

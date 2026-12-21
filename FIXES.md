# FIXES — pass/wq-2026-12-19-web-3

## 2026-12-19-web-3 — HIGH — Delete confirmation can authorize removal of a subsequently replaced book

- **Status** Fixed. The required gate passed on the code commit (see below).
- **Target** `/opt/data/wt-wq-2026-12-19-web-3`, branch `pass/wq-2026-12-19-web-3`, base `9bef773`.
- **Commit** `3d16f15 2026-12-19-web-3: bind delete confirmation to the preflight revision and file
  inventory`. The gate ran on that commit. The next commit adds only this report.
- **Code vs brief** The cited lines resolve at the base, a few lines off. 12218-12223 is
  `_delete_source_confirmation` (the warning text, built by the preflight). 2027-2028 is
  `abModalConfirm`. 14201-14209 is the start of the `delete` branch of `_handle_unit_action`. The
  evidence line `JSON.stringify({action:'delete', path: path, confirm: true, ...extra})` was at 2045.
  It sent nothing that tied the confirm to the warning the operator had read. The executor re-read
  the row under its locks and deleted whatever that row and its folders held *then*.

### What changed

- `audiobind/web.py`, new `delete_revision(unit)`. It is a sha256 over three things:
  - the whole row, every column. This covers `output` and the recorded source ownership in `detail`.
    Only `detail.reopen` is left out: the page clears it when it shows the book, and it does not
    change what a delete removes.
  - the source inventory a delete would take, through `pipeline.source_entries` (each entry's
    size/mtime_ns, or kind/inode for links). It covers the recorded targets, or the unit's folder
    for a legacy row with nothing recorded.
  - the output folder's files, each with `file_identity` [size, mtime_ns], or just the output file
    when it sits directly in the output root.

  An unreadable or absent part becomes a marker string that is hashed with everything else, so it
  never raises.
- `delete_preflight` returns `"revision"`. It is computed *before* the warning text reads the disk,
  so a change made while the warning is being built also invalidates the confirm.
- In the delete executor, the revision is recomputed inside the `unit_writer` and `publication_lock`
  hold, right after the post-recovery re-read of the row. If the confirm carries a `revision` that no
  longer matches, the response is 409 `{"revision_changed": true, "source_partial": false, "error": …}`.
  That happens before any output claim, legacy-file question, staging or removal, so nothing is
  touched. An empty string counts as a mismatch.
- Page script:
  - `abOpenDeleteModal` stores the preflight's revision on the confirm button and arms
    DELETE PERMANENTLY only when the answer carries one.
  - `abModalConfirm` sends the revision with both requests (the first, and the F15 legacy-files
    follow-up).
  - On `revision_changed` it leaves the window open and fetches the current warning. It shows
    "This book changed after this window opened … nothing was deleted. Check what Delete will
    remove now, then confirm again." ahead of the new warning, and the button stays disabled until
    that warning arrives.
- `docs/using.md` (Deleting a book) describes the renewed confirmation.

### Regression tests

New file `tests/test_delete_revision.py`. It runs against a real server, with a node harness for the
page script.

- `test_a_book_reconverted_in_another_tab_is_not_deleted_on_the_old_confirmation` is the finding's
  own scenario. After the preflight, the row is re-pointed to a new output in another folder. The
  old revision gets a 409, and both outputs, the source and the row survive. A fresh preflight
  returns a different revision, and that confirm deletes the book.
- `test_a_source_file_that_arrived_after_the_warning_needs_a_new_confirmation` uses a legacy row
  (the executor takes "what the folder holds now"). `02.mp3` is added after the warning, and the
  delete is refused with the file intact.
- `test_an_output_file_replaced_after_the_warning_needs_a_new_confirmation`: the output is rewritten
  in place, and the delete is refused.
- `test_an_unchanged_book_is_deleted_on_its_confirmation` and `test_an_empty_revision_is_not_a_confirmation`.
- `test_seeing_the_recheck_notice_does_not_move_the_revision`.
- `DialogSendsAndRenewsTheRevision` (node): the confirm sends `revision: "r1"`. On `revision_changed`
  the window stays open and re-fetches `/api/delete-preflight`, disarmed and not busy. The new answer
  re-arms it with `"CHANGED. NEW WARNING"` and revision `r2`, which the next confirm sends. An answer
  without a revision does not arm the button.

`tests/test_audit_p7_preflight.py`: the existing harness's fake preflight answers now carry
`revision: 'r'`. Without it the button stays disarmed by design. The assertions are unchanged.

Before the fix (the new test file run against base `9bef773`'s `web.py` in a throwaway copy):
`Ran 7 tests` / `FAILED (failures=2, errors=5)`. The errors are `KeyError: 'revision'` (the base
preflight has none). The live failure is `test_an_empty_revision_is_not_a_confirmation`: base
answered 200 and deleted the book. After the fix: `Ran 7 tests` / `OK`.

The first full-suite run (on the uncommitted change) was **red**: `Ran 4565 tests` /
`FAILED (failures=19)`. Every failure was `TypeError: Cannot read properties of undefined (reading
'revision')` in eight older node harnesses (`test_claim_race_toast`, `test_delete_modal_inflight`,
`test_fix_b9_delete_toast`, `test_fix_c2_delete_truth`, `test_legacy_output_prompt`,
`test_non_json_refusal`). Their stub confirm button has no `dataset`. The read became
`(btn.dataset && btn.dataset.revision) || ''`, and those modules plus the new tests then gave
`Ran 62 tests` / `OK`. The fix was committed and the gate below ran on that commit.

### Gate (run on `3d16f15`)

#### `python3 -m unittest discover -s tests -q`  (exit 0, 990 s)

```
watcher test (session) failed: RuntimeError
watcher test (tracker) failed: RuntimeError
watcher test (qbit) failed: ValueError
watcher test (ip) failed: OSError
watcher test (session) failed: TrackerAuthError
.../tempfile.py:538: ResourceWarning: Implicitly cleaning up <HTTPError 404: 'Not Found'>
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 4565 tests in 989.611s

OK
```

The lines above the rule are expected log output from tests. They are not failures.

#### `python3 docs/verify-page.py`

The first run exited 1 with `OSError: [Errno 98] Address already in use`. Port 8099 was held
elsewhere, and no check ran. It was rerun unchanged on a free port, with `VERIFY_PORT` set
in-process through `runpy`: 249 `ok` checks. The last lines were:

```
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

#### `ruff check .`

`ruff` 0.17.4 is not on PATH. It was run through `briefs/tools/ruff_stats_s5.py --base=9bef773`, on
the work tree and on a `git archive` copy of the base. There were zero `invalid-syntax` findings.
The per-rule counts are identical (1049 E501, 26 I001, 21 F401, 16 B905, 15 UP031, 4 F541, …), with
`Found 1144 errors.` on both sides. The first draft added 4 E501, and all four were wrapped before
the commit.

`tests.matchbench` was not run. The change does not touch matching, tiering or unit selection.

### Needs decision

- **A delete with no `revision` still runs as before.** The page always sends one now. A
  script calling `POST /api/unit` `{"action":"delete","confirm":true}` without a revision (for
  example with an API key) still deletes the book as it is at that moment. That is the old
  contract, and it was kept so existing automation does not break. If you want every delete bound
  to a reviewed preflight, make `revision` mandatory: a missing one would get the same 409. About 55
  test posts and `docs/verify-page.py`'s ingest delete would then need to fetch
  `/api/delete-preflight` first.
- **The revision is strict.** Any change to the row, even one that leaves the files alone (for
  example a scan updating `source_missed` or `updated_at`), asks the operator to confirm again. That
  is the safe direction. If it proves noisy, the row part could be narrowed to `output`,
  `output_root`, `source` and the ownership in `detail`.

# Previous pass — pass/wq-2026-12-19-web-2

## 2026-12-19-web-2 — HIGH — Account forms can expose passwords in URLs

- **Status** Fixed. The required gate passed on the code commit (see below).
- **Target** `/opt/data/wt-wq-2026-12-19-web-2`, branch `pass/wq-2026-12-19-web-2`.
- **Commit** `cb697c2 2026-12-19-web-2: credential forms say method="post"`. The gate ran on that
  commit. The next commit adds only this report.
- **Code vs brief** The cited lines have moved a few lines down at HEAD, but they point at the same
  forms. Lines 3660-3680 and 3692-3705 are `ACCOUNT_HTML` (change password, change username). Line
  3704 on is `ACCOUNT_LEGACY_HTML` (create account). The 3727-3736 range is the start of
  `API_KEYS_HTML`, whose new-credential form also carries a named `current` password field. That
  makes four forms. None named a method, so without the script they submitted as GET.

### What changed

- `audiobind/web.py`: the four forms now carry `method="post"` with an explicit `action`. The
  three account forms post to `/api/account`, and the new-credential form posts to
  `/api/credentials`. These are the endpoints that `abAccountSubmit` / `abKeyCreate` already call.
  When the script runs, nothing changes: the handler builds a JSON body, `fetch`es it and cancels
  the native submit. When it does not run, the browser sends a urlencoded POST body to that path.
  No password goes into the URL, history or proxy log. `_post_refusal` answers that request 415
  ("requests must be sent as application/json") before it routes, so nothing is changed. CSP
  `form-action 'self'` allows both actions.
- Nothing else was touched. Every other `<form>` in `web.py` was checked:
  - login, setup and sign-out already say `method="post"`.
  - search and discover are deliberate GETs with no secrets.
  - The secret inputs in Settings (`_watch_secret_control`) and the wizard (`ab-wiz-pass`,
    `ab-wiz-tsession`) have **no `name`**, so a native submit never serialises them. See "Needs
    decision".

### Regression tests

`tests/test_account_web.py`, new class `CredentialFormsPost`. It parses the HTML with
`html.parser` and finds every `<form>` that contains a named `type="password"` input:

- `test_account_and_credential_forms_post`: with an account, there are exactly 3 such forms in
  the section render and 3 in the full Settings page. Each one has `method="post"` and an action
  starting with `/`.
- `test_legacy_create_account_form_posts`: on an AUTH_TOKEN install, the create-account form does
  the same.
- `test_a_scriptless_form_post_changes_nothing`: a same-origin urlencoded POST (what a scriptless
  submit sends) to `/api/account` and `/api/credentials` gets a 415. The password hash is unchanged
  and no API key is created. This pins the server behaviour that makes the new `action` safe. It
  passed before the fix as well.

Before the fix (new test, old `web.py`): `Ran 3 tests` / `FAILED (failures=2)`. The failure was
`AssertionError: '' != 'post'` for `data-acct="password"` and for `data-acct="create"`.
After: `python3 -m unittest tests.test_account_web tests.test_settings_tabs tests.test_settings_tiles`
→ `Ran 112 tests in 49.291s` / `OK`.

### Gate (run on `cb697c2`)

#### `python3 -m unittest discover -s tests -q`  (exit 0, 857 s)

```
watcher test (qbit) failed: ValueError
watcher test (ip) failed: OSError
watcher test (session) failed: TrackerAuthError
.../tempfile.py:538: ResourceWarning: Implicitly cleaning up <HTTPError 404: 'Not Found'>
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 4558 tests in 856.914s

OK
```

The lines above the rule are expected log output from tests. They are not failures.

#### `python3 docs/verify-page.py`

The first run exited 1 with `OSError: [Errno 98] Address already in use`. Port 8099 was held
elsewhere, and no check ran. It was rerun unchanged with `VERIFY_PORT=8219`, set in-process
through `runpy`: 249 `ok` checks, including "settings: API credentials panel (... new-credential
form with label, scope and password ...)". The last lines were:

```
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

#### `ruff check .`

`ruff` 0.17.4 was run through `briefs/tools/ruff_stats_s5.py --base=HEAD`, on the work tree and on
a `git archive` copy of the base `3d0880b`. There were zero `invalid-syntax` findings. The per-rule
counts are identical: 1049 E501, 26 I001, 21 F401, 16 B905, 15 UP031, 4 F541, ...,
`Found 1144 errors.` on both sides. The first draft of the test added 2 E501, and both lines were
wrapped before the commit.

`tests.matchbench` was not run. The change does not touch matching, tiering or unit selection.

### Needs decision

- **Settings and wizard forms still name no method.** `#ab-settings-form` and the three wizard
  forms rely on `data-prevent-submit` (JS). Their secret inputs (qBittorrent password, tracker
  session) have no `name`, so a scriptless GET cannot carry them today, and they were left alone
  to keep this fix to the finding. If you want defence in depth, so that a future `name=` on a
  secret input cannot reintroduce the leak, add `method="post"` to those forms as well. Without the
  script, those forms would then POST to the page path and get a 404 JSON instead of reloading the
  page.
- A scriptless submit of an account form now shows a raw JSON 415 page. Nothing leaks and nothing
  changes. A friendlier no-script page would mean accepting urlencoded bodies on `/api/account`,
  which `_post_refusal` refuses on purpose (cross-site request guard), so it was not done.

# Previous pass — pass/wq-2026-12-17-support-3

## 2026-12-17-support-3 — HIGH — URL credential stripping can redirect credentials to an unintended host

- **Status** Fixed. The required gate passed (verify-page on a free port, see below).
- **Target** `/opt/data/wt-wq-2026-12-17-support-3`, branch `pass/wq-2026-12-17-support-3`.
- **Commit** `2026-12-17-support-3: take a saved URL's login only from its authority`. The gate ran on
  code commit `67fd298`. The final commit adds this report and is otherwise the same code.
- **Code vs brief** The brief cites `config.py` lines 308-309. At HEAD those lines are `_qbit_url`,
  the Settings validator. It already uses `urlsplit` and was not the bug. The defect was
  `util.strip_url_login` (`text.rfind("@")`). Its only caller is `config._without_login`, which runs
  on every saved `*_url` setting in `set_effective`.

### What changed

- `audiobind/util.py` `strip_url_login`: the login is now looked for only in the authority. That is
  the text after `scheme://` (or from the start when there is no scheme) up to the first `/`, `?`
  or `#`, the same split urllib uses to choose the host the clients connect to. Within the
  authority the login still ends at the last `@`, so a password containing `@` is still removed
  whole. An `@` in the path, query or fragment is not touched. If the value has an `@` and what
  remains of the authority is not a well-formed `host[:port]`, the function raises `ValueError`.
  A well-formed `host[:port]` is an RFC 3986 reg-name or a bracketed IPv6 literal, with an optional
  numeric port no higher than 65535 and no `\` anywhere in the authority. A `\` is rejected because
  a browser-style parser ends the host there and urllib does not.
- `audiobind/config.py` `_without_login`: when the cleaned value equals the saved one, nothing is
  logged. Before, `http://nas/qbit@other.example` was logged as "held a login". A `ValueError`
  makes the effective value `""`, so the client reports itself unusable (`watcher._Unusable`) and
  no request is sent. This is logged once per value, without the value: "has an @ but no clear
  host[:port]; it is not used - save the field again".

Before → after:

| saved value | before | after |
|---|---|---|
| `http://nas/qbit@other.example` | `http://other.example` | unchanged, no warning |
| `http://nas:8080/x?y=a@b` | `http://b` | unchanged, no warning |
| `http://u@nas:8080/q@other` | `http://other` | `http://nas:8080/q@other` |
| `http://u@s@host:8080/rpc` | `http://host:8080/rpc` | same |
| `http://u:p/w@host:8080` | `http://host:8080` | `""` (not used), warning |

### Regression tests

`tests/test_saved_urls.py`:
- New: `test_an_at_outside_the_authority_is_not_a_login`,
  `test_a_login_before_a_path_with_at_keeps_the_real_host`, `test_an_unclear_host_is_not_used`,
  and `StripUrlLoginTests` (two unit tests on `strip_url_login`).
- `test_a_password_with_slash_or_at_is_removed_whole` is renamed to
  `test_a_password_with_at_is_removed_whole`. Its `/`-in-password case moved to
  `test_an_unclear_host_is_not_used`, because strictly that value has the authority `user:p`.

Fail-before check: the new test file ran against a `git archive HEAD~1` copy of the code
(`/tmp/ab_s3_before.py`). Actual output:

```
FAIL: test_login_is_taken_only_from_the_authority (tests.test_saved_urls.StripUrlLoginTests.test_login_is_taken_only_from_the_authority)
FAIL: test_malformed_authority_is_rejected (tests.test_saved_urls.StripUrlLoginTests.test_malformed_authority_is_rejected)
FAIL: test_a_login_before_a_path_with_at_keeps_the_real_host (tests.test_saved_urls.StrippedOnReadTests.test_a_login_before_a_path_with_at_keeps_the_real_host)
FAIL: test_an_at_outside_the_authority_is_not_a_login (...) (raw='http://nas/qbit@other.example')
FAIL: test_an_at_outside_the_authority_is_not_a_login (...) (raw='http://nas:8080/x?to=a@other.example')
FAIL: test_an_at_outside_the_authority_is_not_a_login (...) (raw='https://nas/rpc#me@other.example')
FAIL: test_an_unclear_host_is_not_used (...) (raw='http://legacyuser:p/s3cret-legacy-pw@host:8080')
FAIL: test_an_unclear_host_is_not_used (...) (raw='http://legacyuser@')
FAIL: test_an_unclear_host_is_not_used (...) (raw='http://legacyuser@h:99999')
FAIL: test_an_unclear_host_is_not_used (...) (raw='http://legacyuser@a b')
FAIL: test_an_unclear_host_is_not_used (...) (raw='http://legacyuser@h\\@other.example')
Ran 19 tests in 7.293s
FAILED (failures=11)
```

After: `python3 -m unittest tests.test_saved_urls tests.test_env_urls` → `Ran 29 tests in 7.833s` / `OK`.

### Gate (run on `67fd298`)

#### `python3 -m unittest discover -s tests -q`  (exit 0, 888 s)

```
watcher test (session) failed: TrackerAuthError
.../tempfile.py:538: ResourceWarning: Implicitly cleaning up <HTTPError 404: 'Not Found'>
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 4492 tests in 886.241s

OK
```

The three lines above the rule are expected log output from tests. They are not failures.

#### `python3 docs/verify-page.py`

The first run exited 1 with `OSError: [Errno 98] Address already in use`. Port 8099 was held by
another worktree, and no check ran. It was rerun unchanged on a free port, with `VERIFY_PORT` set
in-process through `runpy` (`/tmp/ab_s3_verify.py`): 249 `ok` checks. The last lines were:

```
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

#### `ruff check .`

Zero `invalid-syntax` findings. The per-rule counts are identical to the base commit `2fc9c35`,
which was run on a `git archive` copy:

```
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
   1	F841 	[ ] unused-variable
Found 1145 errors.            (base 2fc9c35: Found 1145 errors, same per-rule counts)
```

`tests.matchbench` was not run. The change does not touch matching, tiering or unit selection.

### Needs decision

- **A saved legacy URL with an unencoded `/` in its password is no longer used.** An example is
  `http://user:p/w@host`. Before, it was read as host `host`. Now it is `""` until the field is
  saved again, and one warning is logged. Read strictly, the host is `user` with port `p`. That is
  the same shape as the finding: credentials before a `/` cannot be told apart from a path. The
  brief says to reject malformed authorities, so this is what was implemented. If you would rather
  fall back to the environment default than to `""`, `_without_login` would need to drop the key
  instead of storing `""`.
- Not changed (display only, no credentials go anywhere): `redact_url` still masks up to the single
  `@`. So `http://nas/qbit@other.example` is shown as `http://***@other.example`. That hides too
  much and does not leak anything, but it shows the wrong host on the page.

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

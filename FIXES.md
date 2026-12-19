# FIXES — pass/ab-drain-20261219-1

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

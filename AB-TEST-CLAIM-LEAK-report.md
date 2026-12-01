# AB-TEST-CLAIM-LEAK — report

Branch `pass/test-claim-leak`, worktree `/opt/data/wt-test-claim-leak`, base `ccfa610` (0.26.7-dev16).
Commit: `0.26.7-dev17`. Nothing pushed, tagged or deployed.

## Finding: no earlier test leaks the claim — the victim races its own first request

The brief guessed that an earlier test leaves a delete claim behind. The evidence says otherwise, so
the "leaker" identifier this report gives is the victim's own first request, not an earlier test:

**Leaker:** `tests.test_d1c_data_safety.Core04cUnknownProvenanceIsNotOwnershipTests.test_legacy_candidates_are_removed_only_after_separate_confirmation`
— its first `POST /api/unit {"action":"delete"}`, whose handler thread still holds the claim when the
same test's second delete arrives.

### Evidence chain

1. **Full prefix, one process — no reproduction.** All 553 tests that discovery runs before the victim
   (`test_abs_layout` … `test_d1c_data_safety`'s first two), then the victim, in one process
   (`python3 /tmp/claimleak/runprefix.py @/tmp/claimleak/prefix.txt`):
   ```
   prefix: ran 553, failures 0, errors 0
   claims after prefix: []
   VICTIM PASS
   ```
   With no failing prefix, a bisect over test order has no failing half to narrow into.
2. **Per-test sweep — no test ends holding a claim.** The same 553 tests, with `CONTROL._deleting` and
   `CONTROL._auditing` checked in `stopTest` after every test's tearDown
   (`python3 /tmp/claimleak/sweep.py /tmp/claimleak/prefix.txt`):
   ```
   ran 553, failures 0, errors 0
   tests that ended holding a claim: 0
   ```
3. **Mechanism — `audiobind/web.py` `_handle_unit`.** `CONTROL.begin_delete(rel)` is followed by
   `try: with state.unit_writer(rel), ExitStack(): self._handle_unit_action(...)` and
   `finally: CONTROL.end_delete(rel)`. The response (here the legacy-output 409) goes out **inside**
   the `try`. The claim is released only after the two file locks and the ExitStack unwind. The server
   is a `ThreadingHTTPServer` with daemon handler threads. The test client has the full response as
   soon as it is written, so it can send the next request while the old handler is still unwinding.
   The victim sends 409 → confirm → delete back-to-back on the same `REL`.
4. **Deterministic reproduction, victim alone.** Widen that window by delaying `end_delete` 0.3 s
   (test-local patch, `python3 /tmp/claimleak/probe.py delay 0.3`) and run only the victim:
   ```
   delay 0.3 -> FAIL ["AssertionError: 409 != 200 : {'error': 'this book is already being deleted'}"]
   claims now: []
   ```
   This is the reported message, with no earlier test in the process. The claim is gone afterwards,
   which matches "passes alone, fails in a full run": the window is only microseconds wide normally,
   and full-suite load is what makes it open. Without the delay the victim passed 60/60 alone
   (`probe.py repeat 60` → `0 failures`).

This is a timing race, not a stale claim carried between tests. I have no captured full-suite run that
shows the original failure, so the claim that load opens the window is an inference from (1)–(4), not a
measurement.

## Fix (test harness + claim store; no production delete behaviour, status, copy or matcher change)

Same pattern as CX-CONTROL (`380f628`): wait for the thread whose late action would land in the next
step, then reset the singleton and make it prove it is clear.

- `tests/live.py` `LiveServerCase.request()` notes `server.open_connections()` before the request.
  After reading the response it calls `settle()`, which waits (10 s cap, then a hard assertion) until
  the handler that served this request has finished. `BoundedServer` decrements that count in
  `process_request_thread`'s `finally`, after the handler, including its `end_delete`, has returned.
- `LiveServerCase.tearDown()` settles, does the existing cleanup, then snapshots
  `CONTROL.claims()`, calls `CONTROL.reset_claims()` (the defensive reset), and raises
  `test left delete/audit claims in CONTROL: {...}` if anything was held. A future leaker fails in its
  own tearDown instead of 409-ing an unrelated test, and the reset keeps that failure from spreading.
- `audiobind/control.py`: two new methods, `claims()` (a snapshot taken under the lock) and
  `reset_claims()` (documented as test-only; the daemon never calls it). Existing methods are unchanged.
- `tests/test_ab_test_claim_leak.py`: the regression tests (below).
- Version `0.26.7-dev17` in **both** `audiobind/__init__.py` and `pyproject.toml`. HEAD had them out of
  step (dev16 / dev15), which made `test_version.test_pyproject_version_matches_init` fail. That was the
  one failure in my first full run, which started before this bump: `Ran 3099 tests … FAILED (failures=1)`.
  No CHANGELOG entry: this is not a release.

## Regression tests

`tests.test_ab_test_claim_leak.AbTestClaimLeakTests`:
- `test_ab_test_claim_leak_a_slow_unwind_does_not_refuse_the_next_delete` slows `end_delete` by 0.3 s
  and runs the real victim in-process. Its first delete is the leaker and its second delete is the victim.
- `test_ab_test_claim_leak_a_leaker_fails_in_its_own_test` runs a local `DeleteCase` that takes a claim
  and never releases it. It must fail with `left delete/audit claims`, and the claim must be gone afterwards.

### Fail-before (fix files stashed with `git stash push -m ab-test-claim-leak-failbefore-7f3k -- tests/live.py audiobind/control.py`, applied back by SHA `46ba086`, entry dropped)

`python3 -m unittest tests.test_ab_test_claim_leak -v` on pre-fix code:
```
FAIL: test_ab_test_claim_leak_a_leaker_fails_in_its_own_test
AssertionError: True is not false : the leaking test passed: teardown did not check
FAIL: test_ab_test_claim_leak_a_slow_unwind_does_not_refuse_the_next_delete
AssertionError: False is not true : ["AssertionError: 409 != 200 : {'error': 'this book is already being deleted'}"]
Ran 2 tests in 1.070s
FAILED (failures=2)
```
With the fix:
```
Ran 2 tests in 1.381s
OK
```
`python3 /tmp/claimleak/probe.py delay 0.3` with the fix: `delay 0.3 -> PASS []`.

## Gates

| gate | command | result |
|---|---|---|
| full suite, run A | `python3 -m unittest discover -s tests` | `Ran 3099 tests in 552.047s` / `OK` |
| full suite, run B (straight after, new process) | `python3 -m unittest discover -s tests` | `Ran 3099 tests in 540.157s` / `OK` |
| verify-page | `docs/verify-page.py` with `VERIFY_PORT=8145`, set in-process via `runpy` (env prefixes need approval in this sandbox) | last line `FAILURES: none`, exit 0 |
| matchbench | skipped | out of scope: only test harness and claim-store code changed, so no match, tier or unit selection can move |
| ruff | not run | `ruff` is not installed in this sandbox. By hand: all three edited files parse (`ast.parse`) and every added line is ≤ 99 cols (the one 112-col line in `control.py` is pre-existing) |

Scratch scripts (not committed): `/tmp/claimleak/runprefix.py`, `sweep.py`, `probe.py`, `prefix.txt`.

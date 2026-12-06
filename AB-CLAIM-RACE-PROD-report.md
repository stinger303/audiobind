# AB-CLAIM-RACE-PROD: a duplicate delete succeeds instead of erroring

Branch `pass/claim-race-prod`, base `main` at `817c36f` (0.26.8). Lands as **0.26.9-dev1**.

## What changed

| item | file | change |
|---|---|---|
| 1 | `audiobind/control.py` | New module constant `DELETE_IN_FLIGHT = "this book is already being deleted"`. `begin_delete` returns it from the `rel in self._deleting` branch. The other refusals keep their strings and conditions. `end_delete`, the lock and the check order are unchanged. |
| 2 | `audiobind/web.py` `_handle_unit` | When `begin_delete` returns `DELETE_IN_FLIGHT` the handler sends `200 {"ok":true,"already":"deleting"}` instead of 409. It does not wait, sleep or retry. Any other non-empty answer is still a 409 with its own text. |
| 3 | `audiobind/web.py` `_handle_unit_action`, `action == "delete"` | `unit_state is None` now sends `200 {"ok":true,"already":"gone"}` instead of the 404. **Both** places in the delete branch were changed: the first read, and the re-read under the publication lock after `_recover_publications`. Both are the same case ("this row is not here"), and the brief's wording covers every `unit_state is None` in the branch. The second one gets its own test (below). Other actions' 404s are untouched. |
| 4 | - | The claim release, the `unit_writer` lock and the `ExitStack` are **not** reordered. |

Also changed: `CHANGELOG.md` (an `[Unreleased]` entry), `pyproject.toml` and `audiobind/__init__.py` (version `0.26.9-dev1`),
`DECISIONS.md` (one block recording the rejected reorder), and the new `tests/test_claim_race_prod.py`.

## How the race is made deterministic

The tests use `LiveServerCase` (real `BoundedServer`, threaded, ephemeral port). They send their requests through
their own `wire()` helper, which reads the response off the socket and does **not** call `settle()`. The
"still unwinding" window is held open by patching `CONTROL.end_delete` with a wrapper that waits on an Event
before calling the real one. The first handler's response is already on the wire while its claim is still
taken, which is the window the bug lives in, and it is now there every time rather than by timing. The
"after completion" case waits on an Event set just after the real `end_delete` has run. That is the claim
release, not `settle()`. Production code is not patched beyond that wrapper, and the real `end_delete` always runs.

## Tests: base vs after

Base = `817c36f` with only the new test file added. After = this branch.
Command: `python3 -m unittest tests.test_claim_race_prod -v`.

| test | brief item | base | after |
|---|---|---|---|
| `test_second_delete_while_first_unwinds_is_200_already_deleting` | second delete while the first unwinds → 200 `deleting` | **FAIL**: `(409, {'error': 'this book is already being deleted'})` | ok |
| `test_second_delete_after_first_finished_is_200_already_gone` | second delete after completion → 200 `gone` | **FAIL**: `(404, {'error': 'That book is no longer here - ...'})` | ok |
| `test_duplicate_delete_has_no_second_side_effect` | one `move_aside` of the source folder, one `State.delete`, no ERROR log, across first + in-flight + after-completion | **FAIL**: the in-flight duplicate got the 409 | ok |
| `test_encoding_book_is_still_refused` | encoding → 409 unchanged | ok (did **not** fail first; it guards behaviour that must not change) | ok |
| `test_queued_book_is_still_refused` | queued → 409 unchanged | ok (did not fail first; guard) | ok |
| `test_auditing_book_is_still_refused` | auditing → 409 unchanged | ok (did not fail first; guard) | ok |
| `test_never_there_path_is_200_already_gone_and_changes_nothing` | never-there path → 200 `gone`; disk tree, every DB row and CONTROL claims identical before and after | **FAIL**: the 404 | ok |
| `test_ordinary_single_delete_keeps_its_body_shape` | single delete → 200, exactly the 8 keys it had before, no `already` | ok (did not fail first; guard) | ok |
| `test_new_responses_never_appear_for_a_non_delete_action` | `describe`, `recheck`, `retry`, `force`, `set_asin` on a missing path → 404 with the exact *no longer here* body, no `already` | ok (did not fail first; guard) | ok |
| `test_row_gone_after_recovery_reread_is_200_already_gone` | (extra) the second `unit_state is None`: the row vanishes during publication recovery → 200 `gone`, source untouched | **FAIL**: the 404 | ok |
| `test_constant_names_the_duplicate_refusal` | (extra) `DELETE_IN_FLIGHT` has the exact old string and is what `begin_delete` returns | **ERROR**: `AttributeError: module 'audiobind.control' has no attribute 'DELETE_IN_FLIGHT'` | ok |

Base run: `Ran 11 tests ... FAILED (failures=5, errors=1)`. After: `Ran 11 tests in 5.950s  OK`.
Five tests passed on the base as well. They were never expected to fail: they pin behaviour this pass must leave alone.

## Test changes

None. No existing test was edited, and `tests/live.py` was not touched.

## Gates

- Full suite, `python3 -m unittest discover -s tests`, on the final tree with the version, changelog and decisions
  edits in place: `Ran 3649 tests in 650.719s` / `OK`. An earlier run was started before the version edits. It was
  stopped mid-run and discarded so that no result mixes two trees. The run took 650 s against the usual ~315 s.
  The cause was not established. `verify-page` ran at the same time for part of it, and other worktrees share this host.

- `docs/verify-page.py`: port 8099 was held by another worktree (`OSError: [Errno 98] Address already in use`),
  so it was rerun in-process with `VERIFY_PORT=8317` through `runpy`. Last line: `FAILURES: none`.
- `python3 -m tests.matchbench`: not run. Nothing in matching, tiering or unit selection changed.
- `ruff check .`: **not run**. `ruff` is not installed in this sandbox (`shutil.which('ruff')` → `None`).
  As a stand-in, every added line in `audiobind/` and the whole new test file were checked for length: none is over 110 columns.
  The new test file's imports are all used.

## Known limit (not fixed, out of scope)

The delete dialog's JS (`abModalConfirm` in `web.py`) treats any `ok: true` as an ordinary success and builds its toast
from `source_kind` / `source_removed` / `output`. An `already` answer has none of those, so a duplicate click would toast
"Removed from Audiobind. There was no source to remove. There was no converted copy to remove." The book is gone
and the dialog closes correctly, but the sentence about the source is not accurate. The brief limited this pass to the
four server-side items, so the UI was left alone. A follow-up could show "Already deleted." when `already` is set.

## AB-CLAIM-RACE-PROD-2 (0.26.9-dev2)

Exactly two changes, both in `audiobind/web.py`:

1. **Spacing restored** (`ea91b27`). `ingest_row = ingest_mod.is_ingest(...)` and `planned = plan_output(...)`
   read byte for byte as at `817c36f`. `git diff 817c36f -- audiobind/web.py` no longer lists either line.
2. **Duplicate-delete toast** (`b3fcc64`). In the library page's `abModalConfirm`, right after `if (!result.ok)`,
   `already: "deleting"` toasts *This book is already being deleted in another tab.* and `already: "gone"` toasts
   *This book was already deleted.* The button is re-enabled with its label restored, and the "Removed from
   Audiobind." message is skipped. The ordinary success path already reloaded after 500 ms, and the duplicate keeps
   that. It does not fire the re-download follow-up, because that belongs to the request that actually deleted.
   The other `abModalConfirm` (Settings, Audiobookshelf layout move) is untouched.

Version 0.26.9-dev2 in `pyproject.toml` and `audiobind/__init__.py`, with a CHANGELOG entry (`2cb312f`).

### Tests: `tests/test_claim_race_toast.py` (new; no existing test edited)

| test | on HEAD before the fix | after |
|---|---|---|
| `test_library_page_serves_the_already_branch` | fails (strings absent; not run separately) | ok |
| `test_already_deleting` | **FAIL**: `'Removed from Audiobind. There was no sour[48 chars]ove.' != 'This book is already being deleted in another tab.'` | ok |
| `test_already_gone` | **FAIL**: same, against *This book was already deleted.* | ok |
| `test_an_ordinary_delete_still_composes_the_full_message` | ok (guard) | ok |

The red run loaded `git show HEAD:audiobind/web.py` as a module and ran the node tests against its `SCRIPT`.

**The page assertion is weaker than it sounds.** It GETs `/` from a live server and checks that both sentences
appear and that `result.already === 'deleting'` comes before `'Removed from Audiobind.'` inside
`abModalConfirm`. That proves the branch is served, but not that it runs. The behaviour proof is the node tests.
They execute the real `abModalConfirm` source from `web.SCRIPT` (the B9 harness) with a stubbed DOM, fetch and
`location`, and assert the final toast, that no toast says "Removed from Audiobind", that the button is re-enabled
with its label, and that the page reloads. They are still not a browser: no real DOM, no real network.

### Gates

- Full suite, `python3 -m unittest discover -s tests`: `Ran 3653 tests in 657.361s` / `OK` (3649 before plus 4 new).
  It ran on the same tree as the three commits above. Only this report was edited afterwards.
- `test_claim_race_prod` + `test_fix_b9_delete_toast` + the new file: `Ran 20 tests` / `OK`.
- `docs/verify-page.py`: 8099 was busy again, so it was rerun in-process with `VERIFY_PORT=8187`. Last line: `FAILURES: none`.
- `python3 -m tests.matchbench`: not run. No matching, tiering or unit-selection change.
- `ruff check .`: **not run**, because ruff is not installed in this sandbox. Every added line in `web.py` and the
  new test file is 110 columns or less, checked by script.

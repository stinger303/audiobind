# WATCHER-RE-SNATCH: a torrent you snatched before is downloaded again when the client no longer has it

Branch `pass/watcher-resnatch`, base `main` at b0b2ef8 (0.26.10-dev12). No version bump, no CHANGELOG,
no tag, no push, no deploy.

| commit | what |
|---|---|
| 4e0504d | `audiobind/watcher.py` + `tests/test_adopt_snatched.py`: the fix and its tests |
| f34b6ff | `docs/acquisition.md`: new step 5, a snatch no longer in qBittorrent |
| (this one) | this report |

## The branch as it was

`_one` -> `pick.snatched` -> `return self._adopt(...)`. In `_adopt`, after the .torrent was read for its
info hash and the client asked about it:

```python
if done is None:
    gone = f"only match(es) already snatched but not in {label} (#{pick.tid}) - skipped"
    return self._not_found(state, row, gone, when)
```

Nothing was ever added. After `MISS_LIMIT` (3) cycles the row was parked NOT FOUND with exactly the note in
the owner's screenshot, and Retry could only run the same branch again.

## The branch as it now reads

```python
if done is None and not digest:            # unreadable .torrent: the old miss, unchanged
    gone = f"only match(es) already snatched but not in {label} (#{pick.tid}) - skipped"
    return self._not_found(state, row, gone, when)
if done is None:
    if _owns(_library_index(state), current):   # 1. you have the book: never download it again
        note = (f"already in the library ({when}) - you snatched #{pick.tid} before and it is no "
                f"longer in {label}; nothing downloaded")
        moved = state.wishlist_set_status(asin, WISHLIST_IN_LIBRARY, expect=WISHLIST_WANTED,
                                          checked=True, note=note)
        return "resolved" if moved else "skipped"
    return RE_ADD                                # 2. the ordinary download path, in _one
```

and in `_one`:

```python
if pick.snatched:
    outcome = self._adopt(state, client, row, pick, why, when, dry_run, holder)
    if outcome != RE_ADD:
        return outcome
    why = (f"you snatched #{pick.tid} before and it is no longer in {client_label()}, so it was "
           f"downloaded again - {why}")
# ... falls through to the existing, unmodified add path
```

Case 3 (the client has it: complete, downloading or paused) is not reached by either new branch. The
dramatization guard, the complete-but-no-book branch (waiting for the next scan vs. deleted while
seeding), and both client-error branches are byte-for-byte as before.

## Where the ordinary add path is reused

`_one` from `use_credit, credit_why = tracker.freeleech_decision(pick.raw, client.can_spend)` down to
`return "sent"` is unchanged and not copied. A re-snatch goes through it with the same `pick`:
`freeleech_decision`, `budget.may_spend()` when it would cost a credit, the `WANTED` re-check,
`self._qbit(holder)`, `begin_tracker_handoff` / `prepare_tracker_add` / `settle_tracker_handoff`, and
`qb.add_torrent(torrent, f"tracker-{tid}.torrent", category)`. The only input that changes is `why`.

Cost: a re-snatch makes **two** tracker download requests, the plain one `_adopt` already made to read
the hash and then the ordinary one (with the freeleech parameter when the decision says to spend a
credit). That is deliberate. The first cannot double as the second, because the freeleech decision has to
choose the URL, and reusing it would mean a second add path, which the brief forbids. Both go through the
client's rate limiter.

## Case 1: "the existing resolver"

`resolve_library`'s test for a row that is not `downloaded` ((1) ASIN, then (4) title + first author,
against converted units and ready units with an output) is extracted as `_owns(index, row)` plus
`_library_units(rows)`. `resolve_library` now calls them, with the same order and the same early return. `_adopt` calls
the same `_owns`. No new matching rule.

Two things the owner should know, both decisions taken here:

- **The row is moved to `in_library` with a note, not deleted.** `resolve_library` itself deletes owned
  rows, so a deleted row could not carry the note the brief asks for. `wanted -> in_library` is an existing
  transition ("reached ... only by a library match"), and the next cycle's `resolve_library` removes the
  row through its existing `in_library` path, so it ends where every owned book ends. The test asserts that.
  If you would rather it be deleted at once with the reason only in the log, that is a one-line change.
- **In practice this only fires on a mid-cycle race.** `run_cycle` runs `resolve_library` before it
  searches anything, with the same test, so a wanted row that is already owned never reaches the tracker.
  Case 1 catches a book that converts while the cycle runs, which is possible because a cycle with several
  rows takes minutes at 3 s per request. The test reproduces exactly that. A book that is in the library
  under an ASIN **and** title/author the resolver does not match will be downloaded again. That gap is the
  resolver's, and it was not widened here.

## Note wording (captured from the tests, not typed)

- Re-downloaded (live shape, #557757):
  `sent to qBittorrent 2026-12-10 20:43: you snatched #557757 before and it is no longer in qBittorrent, so it was downloaded again - #557757 'Retaliation' (title 1.00, 1 file(s), series match) - already snatched; already freeleech (free) - no freeleech credit spent`
- In the library: `already in the library (<when>) - you snatched #557757 before and it is no longer in qBittorrent; nothing downloaded`
- Budget refuses: the ordinary path's own note, e.g. `not downloaded (<when>): 1 freeleech credit spent in the last 24 hours`
  (row stays `wanted`, no handoff, no new credit)
- Dry run:
  `dry run (2026-12-10 20:43): would adopt the torrent already in qBittorrent, or download #557757 again if qBittorrent no longer has it - #557757 'Retaliation' (title 1.00, 1 file(s), series match) - already snatched`.
  A dry run makes no download request and never asks the client, as before, so it cannot know which of
  the two will happen. It names both.

## Tests

`tests/test_adopt_snatched.py`, new class `TestReSnatch` (Retaliation / Ryk Brown / #557757):

| test | asserts |
|---|---|
| `test_the_live_shape_downloads_it_again_down_the_ordinary_path` | `add_torrent` once, with the fetched .torrent; row `downloading`; note has `#557757`, "downloaded again"; handoff settled; two plain download requests |
| `test_a_book_already_in_the_library_is_resolved_and_nothing_is_added` | nothing added, one download request (the hash read); `in_library`, note says so; next `resolve_library` removes it |
| `test_a_credit_the_budget_refuses_adds_nothing_and_leaves_no_handoff` | nothing added, the credit download is never requested, `tracker_handoffs()` empty, note names the budget, ledger unchanged |
| `test_complete_in_the_client_is_still_adopted_unchanged` | regression guard: `downloaded`, adopted, nothing added |
| `test_a_dry_run_adds_nothing_and_says_it_would_download_it_again` | `wanted`, no download request, note says it would download #557757 again |

`TestWatcherAdopts.test_a_hash_the_client_does_not_know_is_a_normal_not_found` asserted the old dead end.
It is replaced by `test_a_hash_the_client_does_not_know_is_downloaded_again`.

**The tests bite.** On a `git archive` copy of HEAD with `audiobind/watcher.py` reset to b0b2ef8
(`/opt/data/briefs/tools/resnatch_bite.py`):

```
FAIL: test_a_book_already_in_the_library_is_resolved_and_nothing_is_added
FAIL: test_a_credit_the_budget_refuses_adds_nothing_and_leaves_no_handoff
FAIL: test_a_dry_run_adds_nothing_and_says_it_would_download_it_again
FAIL: test_the_live_shape_downloads_it_again_down_the_ordinary_path
FAIL: test_a_hash_the_client_does_not_know_is_downloaded_again
Ran 17 tests in 0.257s
FAILED (failures=5)
```

The regression guard passes on both base and branch, which is what it is for.

## Not changed

`tracker.select_candidate` and its ranking (including `adopt_snatched`), `freeleech_decision`, `Budget`,
the VIP rule, the dramatization vocabulary, `_not_found` and every other caller's wording, and the
`snatched` flag everywhere else. `matching.py` is untouched.

## Gate

Run on the worktree at 4e0504d + f34b6ff (code and docs committed, report not yet written), using
`/opt/data/briefs/tools/resnatch_gate.py`.

**Full suite** `python3 -m unittest discover -s tests -v` (log `/tmp/resnatch-suite.log`):

```
Ran 3777 tests in 626.082s

OK
```

**verify-page** `python3 docs/verify-page.py` (VERIFY_PORT=8137; log `/tmp/resnatch-verify.log`):

```
  ok   no password, hash or salt in any served page

FAILURES: none
```

**matchbench:** not run. `matching.py`, tiering and unit selection are untouched. `_adopt` already
called `matching.adaptation_label`, and that call is unchanged. The candidate is chosen by
`select_candidate` before any of this code runs.

**ruff:** not run. ruff is not installed in this sandbox (`shutil.which('ruff')` is None and there is no
`ruff` module), and CI does not run it. Instead every added line in the `.py` diff was checked by hand
against 110 columns: there are 0 over 110. Two lines came in over the limit (114 and 112 columns), and
both were wrapped before the commit. No syntax findings are possible: `py_compile` and the suite import
both files. Imports added: `time` and `UnitState` in the test module, both used.

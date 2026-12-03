# AB-WISHLIST-HELD report — 0.26.7-dev31

Worktree `/opt/data/wt-wishlist-held`, branch `pass/wishlist-held`, base `main` @ `6550c46` (0.26.7-dev30,
AB-MATCH-L23 landed). Nothing pushed, tagged, deployed or restarted. Live instance and live DB not touched.

## The pairing rule as built

**Recording** (`watcher._mark_downloaded`, and the `_adopt` already-finished path). When a `downloading` row
becomes `downloaded`, the same single read-only client request that reads progress also yields the download's
on-disk name: for qBittorrent, `QbitClient.places` (the same `/api/v2/torrents/info?hashes=` call `progress` made),
then `_first_component(content_path, save_path)`. That name is stored in the new column
`wishlist.download_name` (`TEXT NOT NULL DEFAULT ''`, added in `state._migrate` beside the other wishlist columns)
in the same transaction as the status move (`wishlist_set_status(..., download_name=)`). Deluge, Transmission and
rTorrent have no `places`, so they keep calling `progress` and record no name. An empty name means "not
recorded", and those rows pair exactly as before.

**Pairing** (`watcher.resolve_library`, network-free; it reads `state` only). For a `downloaded` row, in this order:

1. library unit (converted, or ready with output) carrying the row's ASIN (`asin` or `asin_override`) → remove;
2. if `download_name` is set: the unit(s) at `ingest:<name>`, or every unit under `ingest:<name>/` for a
   multi-book download. All of them in the library → remove. Otherwise the first `held` unit (held before
   review), else the first `review` unit → note. Anything else → stop here, row untouched;
3. `held` / `review` unit carrying the row's ASIN → note;
4. library unit with the same normalised title + first author → remove;
5. `held` / `review` unit with the same normalised title + first author → note.

Rows in any other status (wanted, downloading, not_found, error) get steps 1 and 4 only, which is exactly
today's rule. A re-queued row keeps its old `download_name`, but it is `wanted`, so the name is never read.

**Note.** `held` → `held - needs your decision` + `\n` + the unit's `note` (whitespace collapsed). `review` →
`in review - needs your decision` + the unit's note. With no unit note there is just the one line. The note is
written by the new `State.wishlist_set_note(asin, note, expect="downloaded")`, which touches only `note` and writes
nothing when the note is unchanged. The status stays `downloaded`, and `WISHLIST_TRANSITIONS` is unchanged.
`web._wishlist_row_html` renders the `\n` as `<br>`, and one-line notes render byte-for-byte as before.

**Beyond the brief's step list, and why:** the brief's live held/review rows were all downloaded before this
version, so none has a `download_name`. With name-only pairing, none of the five would have moved after deploy.
The corpus snapshot shows *King and Maxwell* (`B00G2H2L5W`) and *Tidying Up* (`B0DPR9BSLT`) as **library** units
pinned to the wishlist ASIN, which no `ingest:` key can ever reach. So steps 3 and 5 apply "once paired, report
the unit's state" (change §3) to the ASIN and title pairings too. They only ever write a note on a
`downloaded` row.

## The five tests (`tests/test_wishlist_held.py`, `TestTheFiveCases`)

Before = the same test file run against an export of HEAD `6550c46` (`work/run_before.py`; the helper adds the
column by SQL if it is missing, so "before" measures behaviour, not a TypeError). After = this branch.

| # | test | before (dev30) | after (dev31) |
|---|---|---|---|
| 1 | mode 3, World War Z: row `B002V8DH36` / name `World War Z by Max Brooks`; unit `ingest:World War Z by Max Brooks` converted as `B00BIKAVHS` | FAIL `Lists differ: [] != ['B002V8DH36']` (row untouched, note "waiting") | ok (row removed) |
| 2 | mode 1, same pairing, unit `held` | FAIL `'downloaded - waiting for the converted book' != 'held - needs your decision\ntwo candidates within 2 points - pick one'` | ok (note set, row kept, status `downloaded`) |
| 3 | mode 2, unit `review` | FAIL `'downloaded - waiting for the converted book' != 'in review - needs your decision\nHIGH match - confirm to convert'` | ok |
| 4 | unpaired row byte-identical (`SELECT *` tuple) | ok | ok (regression guard; holds by construction on both sides) |
| 5 | `download_name` empty: pairs by ASIN, by title+author, and a re-pinned book is still not paired | ok | ok (regression guard for every existing install) |

Before-run summary: `Ran 5 tests ... FAILED (failures=3)`. The whole new module against dev30:
`Ran 27 tests ... FAILED (failures=11, errors=4)`. After: `Ran 27 tests ... OK`.

The other 22 tests in the module cover: other unit states leave the row untouched; ready without output; held with
no note; idempotence and the note following the unit; multi-book prefix; prefix-only name (`World War` ≠
`World War Z…`); a library key with the same relative path does not pair; only `downloaded` rows pair by name;
ASIN wins over name; King and Maxwell shape (held library unit by ASIN, no name); review by title; converted beats
held by title; held never writes on non-downloaded rows; no network (`make_client` / `urlopen` patched to raise);
transition table unchanged; name recording (folder, single file, unfinished, client without `places`); migration
of an old DB without the column; `<br>` rendering and unchanged one-line rendering.

## Live rows the change would move (read-only reasoning, no live DB in this sandbox)

Sources: the brief's live list and `tests/matchbench/corpus.csv` (an older snapshot; its statuses differ from
the live counts). No row has a `download_name` (all were downloaded before dev31), so only steps 1, 3, 4 and 5 can act.

| row | live unit (brief) | expected after deploy |
|---|---|---|
| *King and Maxwell Part 1* `B00G2H2L5W` | held | **moves**: held note, via step 3 (corpus: library unit `David Baldacci/David Bldacci - King and Maxwell` pinned `B00G2H2L5W`) |
| *The Life-Changing Magic of Tidying Up* `B0DPR9BSLT` | held | **moves**: held note, via step 3 (corpus unit carries `B0DPR9BSLT`) |
| *Exit Strategy* `B0DTZ6C6Z6` | review/HIGH | **moves**: review note, via step 3 (corpus unit `ingest:Exit Strategy_ A Reacher Novel [B0DTZ6J2SG].m4b`, db_asin `B0DTZ6C6Z6`) |
| *Private Dublin* `B0H7RGY4GG` | held | **probably moves**: the bench picks `B0H7RGY4GG` for `ingest:James Patterson - Private 20 - Private Dublin.mp3`, but the corpus db_asin is `B002V081PI`. Step 3 fires only if the live unit carries `B0H7RGY4GG`; the title `Private 20 - Private Dublin` will not pass step 5. **Unverified.** |
| *World War Z* `B002V8DH36` | converted as `B00BIKAVHS` | **does not move.** No name was recorded for it, and both ASIN and title changed. Mode 3 is fixed for downloads from dev31 on, not retroactively. The owner can Remove this one row by hand. A backfill would need the client (network) or provenance, and is out of this pass's scope. |

## Gates

- `python3 -m unittest discover -s tests` (backgrounded, final tree) → `Ran 3427 tests in 544.140s` / `OK`
  (0 FAIL/ERROR lines). Matchbench and verify-page below were re-run on the same final tree.
- `python3 -m tests.matchbench` → `GATE: PASS`. `baseline 0 decision change(s), 0 regression(s), 0 score-only drift,
  0 new wrong pick(s)`, search cost 439 (baseline 439). No matching code changed, and the bench confirms it.
- `VERIFY_PORT=8149 python3 docs/verify-page.py` (run via `runpy` with `VERIFY_PORT=8149` set in-process) → last
  line `FAILURES: none`.
- `ruff check .` → **not run: ruff is not installed in this sandbox** (`No module named ruff`) and is not in CI.
  Stand-in `python3 work/lint_diff.py`: `added lines over 110: 0`, all four touched files compile (no
  invalid-syntax), and no unused imports in the new test file. The E501 / I001 / F401 baseline could not be re-counted.

## Files

`audiobind/state.py` (column, `download_name` in `_wishlist_row`, `wishlist_set_status(download_name=)`,
`wishlist_set_note`), `audiobind/watcher.py` (`_progress_and_names`, recording, pairing, notes), `audiobind/web.py`
(second note line), `tests/test_wishlist_held.py`, `docs/using.md`, `docs/acquisition.md`, `CHANGELOG.md`,
`DECISIONS.md`, version in `audiobind/__init__.py` and `pyproject.toml`. Not touched: `matching.py`,
`pipeline.py`, conversion, deletion, the publish gate, `WISHLIST_TRANSITIONS`.

## Follow-ups for the owner

- A unit that leaves `held` for a non-terminal state (for example `converting`) leaves the row's "held" note in
  place until it converts. That is the brief's "anything else → leave the row exactly as it is", applied
  literally.
- World War Z's row needs one manual Remove, or a separately approved backfill.

# AB-SERIES-SLOT report

Branch `pass/series-slot` (worktree `/opt/data/wt-series-slot`), base `1cf8eac` (0.26.8-dev1), version `0.26.8-dev2`.
Not pushed, not tagged, no Docker, `/opt/data/audiobind` untouched. `audiobind/matching.py` has no diff.

Files: `audiobind/series.py` (all four rules), `audiobind/web.py` (render of the new states only),
`tests/test_series_slots.py` (new, 41 tests), `CHANGELOG.md`, `docs/using.md`, both version files.

## What each change does

### 1. Fullest entry at an equal number (`7f0fea5`)
`series.prefer_entry(candidate, incumbent, owned_asins)` is the one named comparison, docstring states the order.
`pick_series` calls it for every product that lands on an occupied number. Items now also carry `runtime_min`
(exact minutes; `hours` is rounded to 0.1 h) and `format_type`.

**Exact rule order, first difference wins:**
1. entry whose ASIN you own over one you do not;
2. greater `runtime_min` (a missing runtime is 0 and loses to any runtime);
3. `format_type == "unabridged"` over any other value;
4. otherwise the incumbent stays, i.e. the earlier arrival.

`format_type` only breaks ties at step 3; nothing is ever excluded for being `abridged`.

### 2. A part of a book is not a book (`d93d0b1`)
`series.is_part_title(title)`, case-insensitive, on the **title** only: `\d+ of \d+` (covers `(1 of 3)`, `Part 2 of 4`),
`Dramatized Adaptation`, `Full Cast` (also `Full-Cast`), `Graphic Audio` (also `GraphicAudio`), `Audio Drama`,
`Radio Drama`. A match is kept in `extras` with `part: True`; `compute()` skips flagged entries when numbering and
lists them as extras of kind `part`. The existing "Show the N not-numbered entries" block renders them; no new UI.
"Abridged" is not a signal (test: *World War Z: The Complete Edition (Abridged)* keeps slot 1).

### 3. Owned counts entries (`30531eb`)
For a card with a known listing `view["owned"]` is now `view["have"]`: distinct numbers held (library, pins, "I have
this" marks), the set the missing list is computed against. New key `books` keeps the row count and is what
`on_shelf()` and `_order()` read, so which series get a card and their order are unchanged. A card with no listing
(pending / not found / unreachable) still shows the row count, because there are no numbers to count against.

### 4. The index gets a veto, never a vote (`0f4a96a`)
Only when `catalog_index.enabled()`, only for numbered slots you do not hold (not owned, not marked), through
`catalog_index.lookup(series=<listing's series title>, position=n, limit=20)`; the confirm check is
`lookup(asin=<entry asin>, limit=20)`. Both are existing entry points: no new SQL, no network.
- the position has a recording with a runtime, and the entry's runtime is more than 5% (of the index's) away from
  **every** recording of that work: slot **uncertain**;
- otherwise the entry's ASIN is a recording of that same work (any region): slot **confirmed**;
- no series, no position, no runtime at the position, or an exception: nothing.

Uncertain: removed from `missing` (so from the want list, `discover.want_missing` and the rail badge), shown as a
quiet line under the card (`#6 Light Bringer - check which edition: index says 30.1h`), tile kind `uncertain`, listed
in `/api/series` as `uncertain` (with `confirmed`). `have`/`owned` do not count it; `total` does. A card with an
uncertain slot and nothing missing does not say COMPLETE or "nothing to chase".
Answers are memoised for 10 minutes and keyed on the index file's mtime/size, because the shelf is rebuilt on every
page view and for the rail badge.

## Decisions where the brief left room
- "Differs by more than 5%" is measured against the index runtime, and against the **nearest** recording of the work,
  so a work that has both a full and an abridged recording is not vetoed by an entry matching either. The hours
  shown are the first unabridged recording's.
- A position with no runtime stays silent even when the ASIN matches (bullet 3 read over bullet 2).
- Owned or marked slots are never questioned or confirmed; this also bounds the lookups to the want list.
- `Dramatised` (British spelling) is matched as well as `Dramatized`.
- The uncertain slot keeps counting in `total`; a number in the listing is still a number.

## Fixtures (`tests/test_series_slots.py`, 41 tests, no network, a 6-work index built in a temp dir)
- `product()` builds raw catalog products. `WHOLE` = Light Bringer `B0C28WLQP1` 1808 min; `PART` = *Light Bringer (1 of 3)
  [Dramatized Adaptation]* `B0HGNJYKW9` 603 min (both from the brief); a Dark Age 2038 min vs 684 min pair.
- Change 1: longer wins in both arrival orders; owned short beats longer unowned (both orders); equal runtime falls
  to unabridged (both orders); equal runtime and format keeps the earlier arrival (both orders); a longer
  `abridged`-labelled *Complete Edition* beats a shorter `unabridged` one; a missing runtime loses; docstring states the order.
- Change 2: 13 title patterns (`(1 of 3)`, `(2 of 3)`, `3 of 3`, `Part 1 of 2`, Dramatized Adaptation in two cases,
  Full Cast, full-cast, GraphicAudio, Graphic Audio, Audio Drama, Radio Drama, Dramatised) each land in extras, alone
  or beside the whole book; part-first arrival loses the slot; *World War Z: The Complete Edition (Abridged)* keeps
  slot 1; 8 ordinary titles are not parts; a series of only parts has no numbered slot; on the shelf a part is an
  extra of kind `part` and never a missing row.
- Change 3: Marie Kondo, two rows of `B0DPR9BSLT` (`review` + `converted`) -> owned 1, missing [2], JSON owned 1; two
  ASINs of one number count once; owned + missing == total; every number owned renders "3 of 3 owned", COMPLETE,
  no MISSING, no panel; an "I have this" mark counts once; shelf membership still gates on rows; an unknown total still shows rows.
- Change 4 (index on): 1808 vs 603 -> uncertain, out of missing, out of `discover.want_missing` (wishlist gets the
  other four and not `B0HGNJYKW9`), quiet line in the card and none in the panel; threshold at 1718/1898 (kept) and
  1717/1900 (uncertain); ASIN of the work (other region too) -> confirmed and still wanted; a work with a 2038 and a
  700 min recording is not vetoed by either; position with no runtime, position the index lacks, series the index
  lacks -> nothing; held slot never questioned; all-held-but-one-uncertain is not called COMPLETE; JSON carries
  `uncertain`; a raising index never breaks the shelf; only `lookup` is called, no `urlopen`; answers memoised.
- Index off: no `lookup` call, slot missing as before; and a **byte-for-byte golden** of card + panel + detail hook
  for a Jack Reacher fixture, captured by rendering it with the base release `1cf8eac` (throwaway worktree, removed).

## Verification (all run on the final tree)
1. `python3 -m py_compile audiobind/series.py audiobind/web.py audiobind/__init__.py tests/test_series_slots.py`: no output, exit 0.
2. `python3 -m unittest discover -s tests`: `Ran 3584 tests in 555.358s` / `OK` (3543 base + 41 new).
3. `python3 docs/verify-page.py` (port 8099 was held by another process; ran with `VERIFY_PORT=8187` set in-process): last line `FAILURES: none`.
4. `python3 -m tests.matchbench`: `baseline 0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)`,
   `search cost 439 catalog searches per run (baseline 439)`, last line `GATE: PASS`.
5. `git diff --stat 1cf8eac -- audiobind/matching.py`: empty. No change to `matching.py`.
6. `ruff` is not installed in this sandbox, so it was **not run**. By hand: no line over 110 columns in the code I
   added (the golden string literal in the test is one long line by nature and carries a `GOLDEN` marker), no unused imports.
7. Version `0.26.8-dev2` in `audiobind/__init__.py` and `pyproject.toml`; one `[Unreleased]` entry; four commits, one
   per change, each with AB-SERIES-SLOT; a fifth for version, changelog, docs and this report. No push, no tag, no Docker.

## Listing shapes the four rules do not cover
- **Only parts at a number.** If Audible lists just the dramatised parts at a number and not the whole book, that
  number leaves the numbered slots (total drops by one, nothing is missing). Rule 2 forbids a numbered slot for a part;
  the book is invisible rather than wrongly named. Audible's other products for the series are not searched for it.
- **Stored listings from before dev2** keep the entry the old rule chose and carry no `part` flag and no
  `runtime_min` (the index check falls back to `hours * 60`). They heal on the next refetch (24 h, or 2 h after a failure).
  `compute()` does not re-test titles on stored entries, because the whole book may not be in the stored listing.
- **A separate production with none of the six markers** (a "Cast Recording", a "Dramatisation" without "Adaptation")
  is still a numbered candidate; only rule 1 (longest wins) and, with the index on, rule 4 protect against it.
- **`N of M` can match a real title** ("Book 1 of 3"-style subtitles on a genuine whole book). Per the brief it is a part.
- **Two works at one index position** (a whole book and a dramatisation both filed at 6): `lookup` returns nothing without a
  runtime and the shelf stays silent. Position with an ASIN match but no runtime also stays silent (see decisions).
- **Owned slots are not questioned.** A dramatised part you already own and matched to #6 still counts as holding #6.
- **A card with no listing** (pending / not found / unreachable) still reads "owned N" in rows, since there are no numbers.
- The index memo lives per process; a refreshed index file changes its key (mtime/size), so it is not served stale.

# AB-MATCH-L23 — score below the title floor, promote only on independent agreement

Version `0.26.7-dev30`, branch `pass/match-l23`. Base `6fccec3` (`0.26.7-dev29`) was verified before any edit:
`7ec0338` (the `_same_work` guard) is an ancestor, `_enrich_runtime` was at `matching.py:1007`, the runtime
tie-tier was in `_rank_key`, and `TITLE_FLOOR = 0.60` was applied at the `_search_match` early return (line 707).

## The rule as built

All of this is in `audiobind/matching.py`, in `_series_promotion` and its helpers, called once from `_search_match`
after ranking.

1. **Retrieval floor ≠ publish gate.** Every candidate is still scored and ranked exactly as before. The 0.60
   floor still decides publication on title evidence: a below-floor best with no promotion is rejected with the
   same message as before.
2. **Promotion needs every independent signal at once** (`_series_agrees`):
   - The folder names a series (`unit.series_guess`) and the candidate's catalog series name matches it.
     Both sides are normalised; only a leading article and a trailing `Series/Saga/Trilogy/Novels/Books` are
     dropped (`_series_key`).
   - The folder names **exactly one explicit** position ("Book 3"), and it equals the candidate's catalog
     `sequence`.
   - The folder names an author of its own, and the candidate's `author_sim` is ≥ 0.85. An author inferred from
     the series is circular, so it is refused.
   - The candidate is in the library's language (the scorer's `language_penalized` rule: English).
   - It is no knockoff, no other edition, volume or collection member (`_conflicted`), and no unwanted
     production.
   - Runtime is checked **last, as a veto only**. `runtime_conflict` against `max_runtime_delta` (the existing
     tolerance; no new constant) refuses the candidate. An unknown runtime refuses nothing, and the existing
     runtime gate still holds the grade at LOW.
3. **When it applies:**
   - The best candidate is below the floor.
   - Or the best candidate is above the floor but the folder's own words contradict it (`_contradicted`):
     another language, an author under 0.85, another catalog series name, or another catalog position.
   - A silent pick is **not** a contradiction: an above-floor pick with no catalog series, the right author and
     English keeps its place.
   - The best-ranked agreeing candidate is published.
4. **Grading and reason:**
   - `Match.series_promotion` carries the note, for example: *"published on series evidence over 'The Frozen
     River' (its author agrees 0.43), not on its title: catalog series '12 Miles Below' Book 1 matches your
     folder, author 1.00, english, runtime 14:29 vs your 14:30 files within 15% - graded LOW, not converted
     automatically"*.
   - `grade()` holds every promotion at **LOW**, so nothing promoted is ever converted unseen.
   - `pipeline.audit_unit` appends the note the same way it appends `runtime_rank_note`. This is one line, and the
     only change outside `matching.py`. Without it the UI could not say why, because notes persist and Match
     fields do not.

RUNTIME-RANK is untouched: `_enrich_runtime`, `_rank_runtime`, `_may_lift`, `_rank_key`, `_base_rank_key` and
their constants are byte-identical. `tests/test_runtime_rank.py` passes unedited.

Stricter than the brief: author agreement is also required, and the folder must name its own author. Not done:
rejected (NONE) matches still carry no `alternates`. Persisting them would change what the panel shows for every
rejected book, which is a UI decision for the owner. Box sets (`Book 01-04`) are excluded, because a range is never
one explicit position.

## How it was measured: a frozen pool

`/opt/data/briefs/tools/l23_lfbench.py` runs the `lf_bench.py` verdict rule (`do_one` / `same_book`, copied
verbatim) over the `capture_misses.py` file-order slice of `benchmark-books.json`.

- The run took the full set: 3,622 confirmed listings, of which **3,612** have minutes and a scanner unit. The
  other 10 are skipped exactly as the capture skips them.
- `record` ran **live once on the base tree** (6,435 s). Every catalogue answer went through the real
  `catalog._get_json` (production pacing and validation), trimmed by `tests.matchbench.bench.trim`, into
  `full-snap.json` (8,383 URLs).
- Every other run is an offline `replay` of that snapshot with `urlopen` disabled.
- All artefacts are in `/opt/data/briefs/l23/`. The full comparison output is `full-compare.txt`.

Fidelity:

- The live base run and the replayed base run agree on **all 3,612 rows**: 0 decisions changed, 0 pools
  differing.
- Replay reports 43 "misses": URLs the live run answered with nothing worth storing, which also answer nothing on
  replay. They change no decision.
- The base replayed twice agrees with itself on every row. So does the branch.

## Before / after on the full benchmark (3,612 books, frozen pool)

| run | C | E | W | N | published HIGH | W at HIGH | promoted |
|---|---|---|---|---|---|---|---|
| base, live record | 2,789 | 427 | 108 | 288 | 2,076 | 3 | 0 |
| base, replay 1 | 2,789 | 427 | 108 | 288 | 2,076 | 3 | 0 |
| base, replay 2 | 2,789 | 427 | 108 | 288 | 2,076 | 3 | 0 |
| **branch, replay 1** | **2,914** | 429 | **91** | **178** | 2,076 | 3 | 128 |
| branch, replay 2 | 2,914 | 429 | 91 | 178 | 2,076 | 3 | 128 |

- 128 decisions changed, all of them promotions: **108 N→C, 17 W→C, 2 N→E, 1 E→E**.
- **0** promotions to a wrong book. **0** base `C` rows changed. **0** rows changed without a promotion.
- The published-HIGH set is identical row for row (no promotion is HIGH).

The 3 non-C promotions all pick the right book in another recording:

- #1344 *Alex Rider 9 — Scorpia Rising*: the German edition gave way to an English edition, not the answer's one.
- #1831 and #1834 *Theodore Boone 3 and 6*: an English edition, not the answer's ASIN.

**Acceptance against the brief:**

- Coverage rose against my own base measured twice: C 2,789 → 2,914 (+125).
- The two branch runs agree on every row.
- The currently correct books did not regress.
- Wrong books did not rise: 108 → 91 overall, and W at HIGH stayed at 3 → 3.
- **One target was not met, and it is not this change's doing:** the brief asks for W at HIGH "at or below 1".
  The base is **already at 3** on this frozen pool, and this change does not touch HIGH. Those 3 rows predate the
  pass and are unchanged by it.

### Drift from the old capture

The capture-misses slice (rows 1–200) was taken on pre-dev19 commit `ccfa610`. On today's base, live:

| | C | E | W | N |
|---|---|---|---|---|
| capture | 157 | 16 | 3 | 23 |
| base `6fccec3` | 164 | 16 | 5 | 14 |

11 rows moved:

- Rows 18, 19, 20, 67, 68, 104, 105, 106 and 195 went N→C. This was already done by the head-floor and
  runtime-rank work since the capture.
- **Rows 133 and 134 went C→W** (*Ascend Online 2 and 3*). The cause is either dev19+ code or catalogue drift. The
  change was already on the base before this pass, and this pass does not move these rows.

The "157 C" figure therefore no longer reproduces. The acceptance baseline above is the one measured here.

## Runtime-perturbed variant

`--perturb SEED`: the injected runtime for each book is multiplied by `1 ± u`, with u uniform in [2%, 6%].
Sign and u come from `random.Random(f"{seed}:{book_number}")`. Two seeds were run on both base and branch.

| run | C | E | W | N | W at HIGH | promoted |
|---|---|---|---|---|---|---|
| base, seed 7 | 2,785 | 431 | 108 | 288 | 2 | 0 |
| branch, seed 7 | 2,910 | 433 | 91 | 178 | 2 | 128 |
| base, seed 11 | 2,783 | 433 | 108 | 288 | 3 | 0 |
| branch, seed 11 | 2,908 | 435 | 91 | 178 | 3 | 128 |

- **The promotion decision is identical** at exact, seed-7 and seed-11 runtimes: the same 128 rows, the same
  picks, and the same 128 base→branch transitions.
- Perturbation moves 37 rows on the branch, and **the same 37 rows on the base**. None of them is a promoted row,
  so that movement is existing runtime-ranking behaviour, not this rule.
- Coverage does not collapse when runtime is imperfect. The rule does not lean on runtime.

## Fixtures

| fixture | base | branch |
|---|---|---|
| `12 Miles Below/Book 1 - The Frozen Realm` (#84), answer `B0C1PZR5TS` | **W** `B0BXK22XJV` *The Frozen River*, LOW | **C** `B0C1PZR5TS`, LOW |
| `Battle Mage Farmer/Book 7 - Separation` (#163), answer `B0CQQGL5YH` | **W** `B0D2FSHN2Q` *Trennung*, LOW | **C** `B0CQQGL5YH` (English), LOW |
| `Dungeon Crawler Carl/Book 1` (#2), answer `B08V8B2CGV` | **N** | **C** `B08V8B2CGV`, LOW |
| Negative: wrong-volume siblings of #84 (`B0CJKKMBNX` … `B0GP3J241V`) | not published | not published (position refuses them, including `B0CJKKMBNX`, which is inside the runtime tolerance) |
| Negative: runtime-conflicting `B0BXK22XJV` | published (W) | never lifted above the answer, under exact or perturbed runtimes |
| (withdrawn) `Sherlock Holmes/The Definitive Collection` (#82) | W `B0DGRDDPT9` | W `B0DGRDDPT9`, not promoted (out of scope, #29/#30) |

Fail-before set: the capture's 25 answer-present misses. On the branch **24 are C**. The 25th is #82, which is out
of scope. On the base, 8 of the 25 were already C (rows 18–20, 67, 68, 104–106); the branch turns the other 16
that are in scope into C. The
per-row table comes from `python3 -I /opt/data/briefs/tools/l23_failbefore.py`.

`tests/test_series_promotion.py` (20 tests) pins all of the fixtures above, built from the captured pools:

- Every signal missing one at a time.
- Runtime agreement alone, and the runtime veto.
- The silent above-floor pick keeping its place.
- The LOW cap in `grade()`.
- Stability at ±3% and ±6% runtime.

Run against the base tree, the four positive fixtures and the perturbation test FAIL. The rest ERROR on the missing
`series_promotion` attribute.

## Gates

- `python3 -m unittest discover -s tests`: `Ran 3400 tests in 584.006s` · `OK` (code commit). Re-run on the final
  tree after the version bump (`b647cf5`): `Ran 3400 tests in 544.578s` · `OK`.
- `python3 -m tests.matchbench`: `GATE: PASS`, with **0 decision change(s)**, 0 regressions, 0 score-only drift and
  439 searches (baseline 439). It read the same on the base before the change. The sealed corpus has no row this
  rule touches, so the frozen LibraForge replay above is the evidence that matters.
- `VERIFY_PORT=8148 python3 docs/verify-page.py`: run in-process via
  `/opt/data/briefs/tools/run_verify_page.py /opt/data/wt-match-l23 8148`. Last line `FAILURES: none`.
- `ruff check .`: **not run, because ruff is not installed in this sandbox** (`No module named ruff`).
  Substitutes:
  - `longlines.py` over the changed Python files reports 0 added lines over 110 columns.
  - `py_compile` passes on every changed file.
  - The new code has no f-string without placeholders, no `zip`, and no unused import.
  - The baseline counts in AGENTS.md could not be re-measured.

## Commits

- `4151255` — 0.26.7-dev30: AB-MATCH-L23 - below the title floor, promote only on independent series agreement
- `b647cf5` — 0.26.7-dev30: AB-MATCH-L23 - version bump, changelog, using and known-issues docs
- (this report) — 0.26.7-dev30: AB-MATCH-L23 - report

Nothing was pushed, tagged or deployed.

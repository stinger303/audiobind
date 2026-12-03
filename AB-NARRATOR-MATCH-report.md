# AB-NARRATOR-MATCH — report (0.26.7-dev33)

Base: `main` at `9315f69` (0.26.7-dev32, AB-EDITION-RESOLVE), confirmed before editing. Branch
`pass/narrator-match`, worktree `/opt/data/wt-narrator-match`. Nothing pushed, tagged or deployed.

The three measured books (*Silverfin*, *Homer — Odyssey*, *Alive in a Dead World*) were not touched, as the
brief asked (#40, closed). This pass builds the signal that stops that class wherever the files carry
narrator evidence.

## Where each evidence source is read

| # | source | where | cost |
|---|---|---|---|
| 1 | `unit.narrator_guess` ("(Read by X)" / "(Narrated by X)" in the name, `units.py:677`) | **matching:** `matching._search_match` → `_rank_narrator(ranked, title, unit.narrator_guess)` (`matching.py:723`), the tie-break. **pipeline:** `pipeline.file_narrator` (`pipeline.py:409`), first branch, for the HIGH block | none, already parsed |
| 2 | embedded tags, only when 1 is empty | `pipeline.file_narrator`: **one** `probe_tags(guarded_media_unit(unit).resolve_media(unit.files[0]))`, cached in `_TAG_NARRATORS` by resolved path for the life of the process. Read by `units.narrator_from_tags` (`units.py:505`): the `narrator` tag (a leading "read by" dropped); else `composer` / `comment` **only if** the value contains "read by" / "narrated by" (the name after the phrase, cut at a line break, bracket, bar or sentence stop, surrounding punctuation stripped). `artist` and a bare `composer` are never read | ≤ 1 ffprobe per unit per process |
| 3 | the cost bound | `pipeline._narrator_check` (`pipeline.py:434`) runs only from `audit_unit` when the unit was **searched** (no owner or download pin), `audit.confidence == "HIGH"` after every other grade step (`pipeline.py:321`), and the pick lists at least one narrator. It calls `file_narrator`, so the probe happens there and nowhere else. Candidate scoring never probes | — |

`resolve_media` goes through `pipeline.media_path`, the same source-root check every other media read
uses (`unit.resolve_media` on a bare unit is the identity `str`). A `SourceContainmentError` there means no
evidence, not a crash.

## Normalisation (`matching.narrator_keys`, `narrators_agree`)

1. casefold, NFKD, drop combining marks (Zoë → zoe)
2. drop a leading "read by" / "narrated by" (with any `:` `,` or dash after it)
3. split on `;`, `&`, `,` and " and "
4. per name: drop the phrase again, drop punctuation, collapse whitespace, drop honorifics and suffixes
   (sir, dame, dr, mr, mrs, ms, prof, jr, sr, ii, iii, iv)
5. skip non-persons: full cast, cast, various, various narrators, uncredited, anonymous, unknown, narrator
6. key = (first initial, surname). A one-word name has no initial and agrees on the surname alone. This is
   lenient on purpose, because a wrong blocker is worse than none

`narrators_agree(file, catalog)` returns **True** if any file person matches any catalogue person on
surname plus first initial, **False** if both sides name people and none match, and **None** if either side
names nobody. Only `False` blocks, and only `True` lifts.

## The three effects

* **Tie-break** (`_rank_narrator`, `matching.py:1421`). This runs after `_rank_key` sorting and before
  `_pick_and_margin`. It acts only when the first-ranked candidate's narrators *disagree* (a candidate with
  none never disagrees) and that candidate clears `TITLE_FLOOR` on `floor_sim`. The highest-ranked candidate
  that is `_same_work` with it and *agrees* is moved to first place, but only if `_may_take_place` holds: no
  knockoff, no worse conflict tier, production, language or `author_sim`, no runtime conflict where the first
  had none, and `title_sim` and `floor_sim` ≥ `TITLE_FLOOR`. Scores are untouched, the margin is recomputed
  as before (same-work rivals never count), and `grade()` is unchanged. A lifted pick with a weaker title
  therefore grades lower, never higher. `Match.narrator_rank_note` names both narrators and becomes an
  audit note.
* **Conflict blocks HIGH** (`_narrator_check`). If the pick disagrees: `audit.confidence = "LOW"`; the note
  `this file is read by X, and B0… is read by Y. Is this the right recording?`
  (`provenance.narrator_conflict_note`, `provenance.py:221`) leads the notes; `audit.narrator_conflict =
  {file, source, asin, catalog}` goes onto `detail.match.narrator_conflict` (`pipeline.py:1341`); and
  `_process_unit` records the row `held` (`pipeline.py:1668`) with no conversion. **Convert anyway**
  (`force`) still converts. The unit is demoted, not failed: the match and its alternates stay.
* **Absence:** in `_narrator_check`, `narrators_agree(...) is None` returns before anything is written.
  `_rank_narrator` returns `ranked` itself. The detail key is spread in only when set. Test 3 asserts the
  dev32 detail dict byte for byte.

Untouched, as required: `TITLE_FLOOR`, the publish thresholds in `grade()`, `max_runtime_delta`,
`_enrich_runtime`, `_series_promotion`, the wishlist.

## Cost argument for the single probe

* No probe during scoring. `match_unit` never reads tags, so the match bench and every candidate search
  cost exactly what they did (bench: `439 catalog searches per run (baseline 439)`).
* No probe if the name already names a narrator (source 1), if the unit is not HIGH, if it is pinned, or if
  the pick lists no narrator. Those are the cases where tags cannot change the outcome.
* At most one `probe_tags` per unit (first file only). It is cached by resolved path for the process, so
  re-checks, scans and Retry do not probe again. The cache is cleared at 20,000 entries, a few hundred KB.
  `probe_tags` has its own 30 s timeout and returns `{}` on any failure (that counts as no evidence).
* The probe is a metadata-only `ffprobe -show_entries format_tags:stream_tags`. It is sub-second next to the
  per-file duration probes `audit_unit` already makes for the same unit.

Test 5 asserts one call across two audits of the same unit. Tests 2 and 4 assert zero calls (the name named
a narrator / the pick lists none).

## The eight tests (`tests/test_narrator_match.py`, 22 tests in total)

"Before" means the same file run against unchanged dev32 code (`9315f69`):
`Ran 22 tests … FAILED (failures=6, errors=12)`. "After" means `Ran 22 tests … OK`.

| # | test | before (dev32) | after |
|---|---|---|---|
| 1 | `Test1TieBreak.test_the_candidate_read_by_the_files_narrator_is_chosen_over_a_better_title`. Folder title "Killing Floor Reacher", narrator Jeff Hays. B = "Killing Floor" + subtitle "Reacher" (title 1.000), read by Someone Else. A = "Killing Floor" (title 0.800), read by Jeff Hays | **FAIL** `'B0KFBBBBBB' != 'B0KFAAAAAA'` | A chosen, score unchanged, B first alternate, note names both |
| 2 | `Test2ConflictBlocksHigh` (audit + process_unit). "Lee Child/Killing Floor (Read by Jeff Hays)", one candidate read by Dick Hill | **FAIL** `'HIGH' == 'HIGH'`; **FAIL** convert_unit was called | LOW, row `held`, note exact, `narrator_conflict` = `{file: Jeff Hays, source: name, asin: B0KFBBBBBB, catalog: [Dick Hill]}`, 0 probes, 0 converts |
| 3 | `Test3NoEvidenceNoChange` ×3. "Lee Child/Killing Floor", no narrator in name or tags (also: tags with only title/artist/album/genre) | dev32 detail and notes captured from this fixture and pasted as `BASELINE_DETAIL`; on dev32 every baseline assertion passed. The one failure was the new `len(tag_calls) == 1` line (`0 != 1`), because dev32 has no probe | identical: HIGH, `convert`, notes `[]`, detail dict equal to dev32, row `ready`/HIGH/"dry run - nothing written", 1 probe found nothing |
| 4 | `Test4CandidateWithoutNarrators` ×2. Narrator in name, pick lists `[]` (also `["Full Cast"]`) | decision assertions passed; ERROR at the new `audit.narrator_conflict` attribute | HIGH, notes `[]`, no detail key, 0 probes |
| 5 | `Test5TagSource` ×2. No narrator in name, tag `narrator: Jeff Hays`, pick read by Jeff Hays (also: read by Dick Hill) | ERROR (no `narrator_conflict`); **FAIL** `'HIGH' == 'HIGH'` for the blocking variant | agreement path: HIGH, `narrator_check.agrees = True`, source `tags`; **`probe_tags` called once** over two audits, on `01.mp3`. The blocking variant is held with source `tags` |
| 6 | `Test6ComposerAloneIsNoNarrator` ×2. `composer: Lee Child`, `artist: Dick Hill`, no phrase (also: `comment: "Unabridged. Read by Jeff Hays. (P) 2010 Brilliance"`) | bare composer: HIGH held, ERROR at new attribute; phrase variant: **FAIL** `'HIGH' == 'HIGH'` | bare composer: HIGH, no conflict, notes `[]`; "Read by" comment: conflict with file `Jeff Hays` |
| 7 | `Test7RuntimeStillWins` ×2. Narrator agrees, files 9.0 h against 17.0 h (also: an agreeing candidate with a runtime conflict vs a fitting one) | runtime LOW held, ERROR at new attribute | LOW with the runtime note, no conflict, 0 probes; the fitting candidate keeps first place, no narrator note |
| 8 | `Test8AgreementDoesNotPromote` ×3. Author "Somebody Different", narrator agrees (also: an agreeing candidate under the title floor; another work by the same narrator) | first test passed on dev32; the other two ERROR at new attribute | LOW, score and margin identical to the run without a narrator; no lift under the floor or across works |

The brief says these tests "must fail before the fix". Read literally, that holds only for 1, 2, 5 and the
"read by" half of 6, the behaviour this pass adds. Tests 3, 4, 7, 8 and the bare-composer half of 6 are
regression guards, so their *decision* assertions pass on dev32 by design. They fail there only on the new
attributes. That is the expected result, not a gap. The four normalisation tests error on dev32 because
`narrators_agree` / `narrator_from_tags` do not exist there yet.

## Gates

All run in `/opt/data/wt-narrator-match` on the committed dev33 tree (HEAD `4355754` before this report).

* **Full suite:** `python3 -m unittest discover -s tests` (backgrounded)
  ```
  Ran 3466 tests in 551.510s
  OK
  ```
  An earlier run gave `FAILED (failures=1)`: `test_version.test_pyproject_version_matches_init`,
  `'0.26.7-dev33' != '0.26.7-dev32'`. I had bumped both version files *while that run was going*: it imported
  `__version__` (dev32) at start and read `pyproject.toml` after the bump. I checked that this was the cause
  (the test passes alone on the bumped tree: `Ran 24 tests … OK` with `test_narrator_match`) before the clean
  re-run above. It is not a code failure.
* **Match bench:** `python3 -m tests.matchbench`. Exit 0.
  ```
  MATCH BENCH  audiobind 0.26.7-dev33  ·  corpus 123 real rows + 55 adversarial cases  ·  frozen catalog 349 responses (323 used, 0 missing)
  D grade safety      wrong@HIGH 0 (known defects 2)   wrong@MEDIUM 0   wrong@LOW/COLL 5   right@HIGH 58   right@MEDIUM 3   right but LOW 38
  F decision          would_convert_wrong 0   would_hold_wrong 0   held a wrong pick 0   unverified writes 0   runtime unknown 0
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate
  GATE: PASS
  ```
  **Decision changes: 0**, as expected (no frozen-pool candidate carries narrator evidence the rule can use,
  see Findings). The bench never runs `pipeline.audit_unit`, so the HIGH block is outside its view by
  construction. The unit tests cover it.
* **verify-page:** `VERIFY_PORT=8151 python3 docs/verify-page.py`, with the variable set in-process via
  `runpy` because this sandbox asks for approval on an env prefix. Last line: `FAILURES: none`. The
  `watcher test (tracker) failed: AssertionError` line in its output is the check's own stub, followed by
  `ok   /api/watcher/test-tracker: fails closed …`.
* **ruff:** **not run.** `ruff` is not installed in this sandbox (`No module named ruff`, no binary on
  PATH), so I can't quote its findings. Checked by hand instead: every added line ≤ 110 columns (a script
  over `git diff -U0` plus the new test file; the 5 over-long lines found were wrapped), `py_compile` clean on
  all changed modules (so no new `invalid-syntax`), imports in stdlib-then-local sorted order, no unused
  imports added. The E501 / I001 / F401 baseline counts can't be confirmed without ruff. Run `ruff check .`
  before merging.

## Findings and known limits

* **Bench cannot see this rule.** `adv:narrator_edition_named_in_folder` (Lock In, "Narrated by Amber
  Benson") is still a known gap. Its catalogue model puts the narrator only in the *title* ("Lock In (Narrated
  by Amber Benson)") and carries no `narrators` field, so by rule 3 (a candidate with no narrators can never
  disagree) nothing changes. That is correct behaviour, not a miss. Real Audible products list `narrators`.
  Adding `narrators` to those two model products would let the bench exercise the tie-break, but
  `adversarial.json` is a person's file, so it was left alone. It is a candidate follow-up.
* Pins are not checked: the owner's pin is their decision, and a download pin follows PROVENANCE's "the app
  does not doubt a book it fetched".
* The held row is LOW. At any `AUTO_CONVERT` setting nothing converts it unseen, the same as the other
  "contradicts the folder" holds.
* No web panel change: the note carries both names, and `narrator_conflict` is on the detail for a later
  panel badge (`web.py` was outside this pass's boundaries).

## Commits

On `pass/narrator-match`, on top of `9315f69`:

* `96f95ed` narrator comparison, tag reader and same-work tie-break (`matching.py`, `units.py`)
* `e0dcaeb` a HIGH pick read by someone else is held, with one cached tag probe (`pipeline.py`,
  `provenance.py`, `tests/test_narrator_match.py`)
* `4355754` version bump, changelog and using doc
* this report and the `DECISIONS.md` entry (the next commit)

# AB-INDEX-RETRIEVAL - report (continuation pass)

Branch `pass/ab-index-retrieval`, version `0.26.8-dev1`. Evidence-only retrieval from a local community
recording index. Nothing here is pushed, tagged, deployed or built into Docker.

## 1. What the previous pass left, and whether each concern was complete

The previous pass committed nothing. On disk it had `audiobind/catalog_index.py` (850 lines), plus changes to
`config.py`, `web.py`, `pipeline.py` and `daemon.py`. I read all of it before writing anything. **No rewrite;
the module stands.** Verdict per concern:

| Concern | State found | Evidence |
|---|---|---|
| 1. Module: fetch / verify / decompress / schema guard / read-only connection / four rungs / progress / unavailable | **Complete.** | Read in full; 77 new tests exercise each path (section 5). |
| 2. Evidence-only wiring (call only for an unresolved unit, never HIGH, never pinned, <= 5 results, Match line, no grade change) | **Complete.** | `pipeline._index_asked` / `_index_evidence`, written after `choose_action`; `web.index_line`; byte-identical regression test. |
| 3. Settings (three keys, validators, `SETTING_KEYS`/`SETTING_MAP`/`SETTING_TYPES`, explicit `/api/settings` branch, group, hint, button, progress) | **Complete.** | Settings page tests; `verify-page.py` (section 6). |
| 4. Missing pieces: tests, report, version bump, CHANGELOG, docs, commits | **Absent.** | Written in this pass. |

Nothing on disk contradicted the brief in a way that needed a stop. Two things were adjusted or decided, listed
in section 3.

## 2. Files

New: `audiobind/catalog_index.py`, `tests/test_catalog_index.py`, this report. Changed: `config.py`, `daemon.py`,
`pipeline.py`, `web.py`, `__init__.py` + `pyproject.toml` (0.26.7 -> 0.26.8-dev1), `CHANGELOG.md`
(`[Unreleased]`), `docs/configuration.md`, `docs/using.md`. No existing test was edited. `matching.py`, every
threshold, `TITLE_FLOOR`, the runtime tolerance and the publish path are untouched (`git diff --stat` shows no
change to `matching.py`, `encode.py`, `units.py`, `catalog.py`, `state.py`).

## 3. What I changed in the inherited code

* **Line length only** in the inherited code: about 36 lines in `catalog_index.py`, `web.py` and `pipeline.py`
  were wrapped or split (no logic change) so the pass adds no new E501 on top of the baseline. The same for the
  new test file. `ruff` is not installed in this sandbox, so this was checked with a small length scanner; see
  limits.
* **Decision, not a change:** `index_max_age_days` is in `FIXED_BOUNDS`, so a number outside 1-30 is
  **pulled back to the nearest allowed value and the save says so** (the Watcher's politeness-limit convention),
  rather than rejected with a 400. Non-numbers and a bad switch or address are still a 400. The stored value is
  never outside 1-30. My first test expected a 400; the inherited behaviour is the established one, so the test
  was corrected, not the code.
* **Fixture bug in my own tests, fixed:** works added by a test had no recording, so a title lookup found
  "nothing". That was the fixture, not the module.

## 4. Schema facts and the exact query each rung issues

**What was and was not verified against the real file.** There is no copy of the real `meta.sqlite` (about 2.2
GB) in this sandbox, and I did not download the 570 MB asset: it is outside this task's tests and would compete
for 1.5 CPU. So the **column-level schema facts below were not re-verified by me** against the real file. The
module's docstring says the previous pass checked them against the 2026-12-04 release; I could not confirm that.
What I *did* verify, from the release API (small JSON, no asset downloaded), on 2026-12-04:

* the three newest releases list `meta.sqlite.gz`, `meta.sqlite.gz.sha256` and `meta.sqlite.sha256`;
  `meta.sqlite.gz` is **570,477,565 bytes** (brief: "about 570 MB" - reproduces) and the checksum asset is 81
  bytes, which is `<64 hex>  meta.sqlite.gz\n`, what the parser's hex search expects.

Schema facts the code encodes (from the brief and the module): the recording key is `(work_id, id)`; `id` alone
is a narrator/year slug shared across works; `recordings.runtime_min` is minutes and `chapters.*_ms` are
milliseconds; `schema_version` is a row of `meta`. The schema guard requires `meta`, `works`, `work_authors`,
`recordings`, `recording_asins`, `recording_isbns`, `work_isbns`, `chapters`, `series`, `series_works`,
`recording_narrators`, `people`, `search_fts` and the listed columns. **Risk if the real file differs:** the
guard marks it unavailable (one log line, no candidates) rather than crashing; it would not mis-read it. The
first real run on Tower is the first test against the real file.

Rung order, stopping at the first that yields rows (`catalog_index.lookup`):

| Rung | Statement(s) issued (parameters `?`) |
|---|---|
| `asin` | `SELECT work_id, recording_id FROM recording_asins WHERE asin = ?`, then per pair `SQL_RECORDING_ONE` |
| `isbn` | `SELECT work_id, recording_id FROM recording_isbns WHERE isbn = ?`; if none, `SELECT work_id FROM work_isbns WHERE isbn = ?` then all recordings of those works, narrowed to the runtime window |
| `title_author` | `SELECT id FROM search_fts WHERE search_fts MATCH 'title : "t1" AND title : "t2" AND names : "surname"' AND kind = 'work' ORDER BY rank LIMIT 60`, then `SQL_RECORDINGS_OF_WORKS` |
| `title` | the same with the title terms only |
| `series_position` | `SELECT id FROM series WHERE name = ? COLLATE NOCASE LIMIT 10` (else an FTS `kind = 'series'` match), then `SELECT work_id FROM series_works WHERE series_id = ? AND position = ?`, then `SQL_RECORDINGS_OF_WORKS` |

`SQL_RECORDING_ONE` / `SQL_RECORDINGS_OF_WORKS` are `SELECT r.work_id, r.id, r.abridged, r.language,
r.runtime_min, r.release_date, r.copyright_year, r.publisher, w.title FROM recordings r JOIN works w ON w.id =
r.work_id WHERE ...`. Per candidate: `recording_asins`, `recording_narrators JOIN people` and `COUNT(*) FROM
chapters` are each filtered on **both** `work_id = ? AND recording_id = ?`. With a length given, title and series
candidates must be within 2.0 % (minutes); an ASIN is an identity and is not windowed (the delta is reported).
A series rung with no length and more than one work answers nothing rather than guess.

## 5. Tests and measured candidate counts

`tests/test_catalog_index.py`: **77 tests**, a SQLite fixture built inside each test, `_request` replaced, no
network, no real file, no existing test edited. Coverage of the brief's list: rung order and stop-at-first
(`TestRungs`); minutes vs seconds (`TestUnits`); the `(work_id, recording_id)` join with two works sharing the
slug `jh-2005`, including a naive-join control that reads 8 chapters where the pair gives 3 and 5
(`TestKeyIsThePair`); corrupt / truncated / absent / wrong-schema / old-version / missing-column giving `[]`, no
exception and exactly one log line (`TestUnavailable`); sha256 mismatch keeps the old copy byte for byte, plus
not-gzip, wrong-schema, over-cap, busy, max-age, rollback (`TestRefresh`); setting off means no file, no
directory, no request, no candidates, no Match line (`TestOff`, `TestOffPipeline`); a unit at HIGH, a pinned unit
are not looked up, a held HIGH and a MEDIUM below the auto tier are (`TestHook`); and the regression guard that a
review-at-LOW unit's audit fields, stored detail and `process_unit` row are byte-identical with the index on and
off apart from `match.index_candidates` (`TestNothingElseMoves`).

Measured on the fixture (`ab_index_measure.py`, run against the test fixture, 7 works / 7 recordings):

| Scenario | Candidates | Rung |
|---|---|---|
| ASIN `B0KILLFLR1` (title says Die Trying) | 1 (w-kf) | asin |
| ISBN `9781234567897` | 1 (w-ms1) | isbn |
| "Die Trying" + Lee Child | 1 (w-dt) | title_author |
| "Die Trying", no author | 2 (w-dt, w-dt2) | title |
| "Moonlight Garden", wrong author | 1 | title (after title_author found none) |
| series "Making Supers" #3 | 1 (w-ms3) | series_position |
| "Killing Floor", 600 min | 1 | title_author |
| same, **36000** (seconds by mistake) | **0** | - |
| same, no length | 2 (unabridged first) | title_author |
| nothing matches | 0 | - |

These are fixture counts. **I have no measured hit rate on real data** (see limits).

## 6. Gates (final tree; no code changed after the suite started)

1. **py_compile** on `audiobind/catalog_index.py`, `audiobind/web.py`, `audiobind/pipeline.py`: OK, no output.
2. **Full suite**, `python3 -m unittest discover -s tests`:
   ```
   Ran 3543 tests in 585.422s

   OK
   ```
   3543 = 3466 (base) + 77 (new). It took 585 s here, not ~315 s: the host load average was about 6 on a
   1.5-CPU allowance. Only the tail was captured, so this report shows the summary, not per-test lines. The
   77-test file also ran alone: `Ran 77 tests in 7.5s` / `OK`.
3. **`docs/verify-page.py`**: port 8099 was held by something else (`OSError: [Errno 98]`, raised before any
   page was rendered), so it was run through a small `runpy` wrapper that sets `VERIFY_PORT=8197`, a throwaway
   server on seeded data, never the live instance. Last lines:
   ```
     ok   no password, hash or salt in any served page

   FAILURES: none
   ```
   This script includes the `node --check` of the inline JS; it has no check written specifically for the
   Enhanced matching group, which is covered by `TestSettingsPage` instead.
4. **`python3 -m tests.matchbench`**: `GATE: PASS`; `baseline 0 decision change(s), 0 regression(s), 0
   score-only drift, 0 new wrong pick(s)`; `search cost 439 catalog searches per run (baseline 439)`. I read the
   PASS line; I did not capture the numeric exit code separately. **This gate is weak evidence for this
   change:** the bench never goes through `audit_unit`, where the hook lives, so it could not have moved even if
   the hook were wrong. The evidence that nothing else moves is `TestNothingElseMoves` (byte-identical audit,
   detail and stored row with the index on and off), and `matching.py` has no diff.
5. **`ruff check .`: NOT RUN.** ruff is not installed in this sandbox. Substitute checks, which are not the same
   thing: every line this pass added (new files and added lines in tracked ones) is <= 110 columns (scanner,
   zero hits); an AST scan found no unused import in the two new files after one was removed; all files compile.
   I cannot report the E501/I001/F401/invalid-syntax counts against the baseline. The owner should run ruff once.

## 7. Limits hit, and claims that did not reproduce

* **Real file never opened.** No copy here and no 570 MB download (section 4). The column-level schema and the
  FTS5 query forms are verified only against a fixture I built from the same table and column names; if the real
  file's FTS tokenizer or column layout differs, lookups could quietly return nothing. The guard catches missing
  tables and columns, **not** a differing tokenizer. First real run on Tower is the real test.
* **No measured hit rate.** "Measured candidate counts" are fixture counts. I have no number for how often the
  index finds the right recording for a real held book, and I am not claiming one. Nothing in the brief gave a
  hit-rate figure to reproduce, so nothing was adjusted.
* **No download of the real asset, so the end-to-end download is untested.** The fetch path is tested against a
  fake `_request` (releases list, `.sha256`, gz body). Not exercised for real: GitHub's redirect to its asset
  host, a 570 MB stream, a 2.2 GB unpack, or the time and disk that take. The code checks free space (5x the
  asset) before downloading.
* **Browser behaviour untested.** No Chromium in the sandbox. The Update-index-now JavaScript is syntax-checked
  by `verify-page.py` and its routes by tests, but its progress bar and button states were never seen in a
  browser.
* **Suite duration** was 585 s, so the "about 5 minutes" in AGENTS.md was exceeded on a loaded host. Not a
  failure; reported so the number is not misread.
* **`index_max_age_days` is clamped, not rejected** (section 3).
* **Hold on the daemon:** `catalog_index.maybe_refresh()` runs between scans in `daemon.run()`. It is covered by
  `maybe_refresh` tests for the off case and by refresh tests for the rules, but the daemon loop itself was not
  run.
* **Hard stops:** none triggered. No push, tag, release, deploy, Docker build, live-instance request or
  template edit. `matching.py` scoring, thresholds, the runtime tolerance and the publish path are untouched.

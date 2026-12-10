# DIS-COVER-SERIES — Discover search reads in series order; one click wants a whole series

Branch `pass/discover-series`, base `main` @ 9df1430 (0.26.10-dev11). No version bump, no CHANGELOG entry,
no tag, no push, no deploy.

## The real vector

Taken live on 2026-12-09 through the app's own `catalog.query(title="frontiers saga", author="ryk brown",
limit=30)`, the same single api.audible.com request a search makes. The catalog returned **29** products.
It logged `Dropped catalogue product 'B00JELPJ0W': invalid field runtime_length_min` for the 30th. The vector
is frozen in `tests/test_discover_series.py` as `FRONTIERS`, in relevance order.

This live answer differs from the brief's measured shape. The brief says "sequences 1..26", but the live
results have gaps: plain series 1, 4, 5, 7–13, 15, 21, 22, 26–28; Part 2 has only #2 and #5; Part 3 has 1, 2,
4, 5, 7–12. The four series strings and both separators ("Saga, Part 2:", "Saga - Part 4:") match the brief.

**Before** (relevance order, P = part):

```
P4 #1, P2 #2, P1 #21, P3 #10, P3 #5, P1 #8, P3 #7, P1 #1, P1 #22, P3 #8, P1 #5, P3 #11, P1 #13, P3 #9,
P1 #11, P3 #2, P1 #12, P1 #27, P1 #28, P1 #4, P1 #26, P3 #12, P1 #9, P3 #1, P1 #15, P1 #7, P1 #10, P3 #4, P2 #5
```

**After** `series_order`:

| bucket (part) | rows in order |
|---|---|
| `Frontiers Saga` (1) | #1 Aurora: CV-01, #4 Freedom's Dawn, #5 Rise of the Corinari, #7 The Expanse, #8 Celestia CV-02, #9 Resistance, #10 Liberation, #11 Born of the Ashes, #12 Rise of the Alliance, #13 A Show of Force, #15 That Which Other Men Cannot Do, #21 For the Triumph of Evil, #22 Who Takes No Risk, #26 A Rock and a Hard Place, #27 A Price Too High, #28 Return of the Corinari |
| `Frontiers Saga, Part 2: Rogue Castes` (2) | #2 Rescue, #5 Balance |
| `Frontiers Saga, Part 3: Fringe Worlds` (3) | #1 Aurora: EV-01, #2 No Risk Too Great, #4 Not The Hill We Die On, #5 Escape of the Free Fleet, #7 Birth of an Empire, #8 A Few Against Many, #9 Lesser of Two Evils, #10 Enemies of My Enemy, #11 The First Ranger, #12 The Vengeance |
| More results | Rise of the Alpha (`Frontiers Saga - Part 4: Leviathan` #1: the only result for that series string, so not a bucket) |

**Note for the owner: the page shows 25 results, not 30.** `SEARCH_LIMIT` is 25. If the catalog returns the
same top 25, these four rows drop off the end: The Expanse, Liberation, Not The Hill We Die On, and Balance.
Part 2 is then left with only Rescue, so Rescue goes under **More results**, after Rise of the Alpha. The rule
does what it was specified to do here. Raising `SEARCH_LIMIT` would show whole sub-series, but that was out
of scope, so I left it alone.

## The ordering rule (`discover.series_buckets` / `series_order`)

- A bucket is one distinct `series` string with at least 2 results, at least one of them carrying a
  sequence. A sequence counts when it starts with a number (`1`, `2.5`, `3-4`).
- The part number comes from one tolerant expression, `Part\s+(\d+)` (case-insensitive). A series string
  with no part is part 1. Buckets are ordered by (part, series name, case-folded).
- Inside a bucket, rows go by sequence ascending. Rows with no sequence go last, by title. The catalog's
  order breaks any remaining tie.
- These rows go into one trailing block, in the catalog's own relevance order:
  - rows with no series;
  - a series string with only one result;
  - a series string where no result carries a sequence.
- Nothing is dropped. The function is pure and stable, and running it on its own output changes nothing.
- `search()` orders the rows **before** `catalog_seen_put` and `mark()`, so the page, `/api/discover/search`
  and the stored rows all agree.

## The endpoint contract

`POST /api/discover/want-series`, body `{"asins": [...]}`.

- **Auth:** it is routed inside `do_POST` after `_auth_refused` and `_post_refusal`, the same gate as every
  other POST. It is also listed in `POST_ONLY_ROUTES`, so a GET gets 405.
- **400 answers:**
  - `asins` is not a list: `send "asins" as a list of ASINs`;
  - more than 60 ASINs: `That is 61 books - one click adds at most 60.` Nothing is stored and nothing is
    truncated.
- **200 answers:** `{"ok": true, "added": [...], "already": [...], "owned": [...], "unknown": [...], "count": N}`.
  An empty effective list is a 200 with empty lists.
- **What the server checks** (`discover.add_series`). It never trusts the page. ASINs are upper-cased and
  de-duplicated. Each one is then checked in this order:
  1. No `catalog_seen` record with a title (or not an ASIN): goes to `unknown`.
  2. Already on the wishlist: goes to `already`.
  3. `LibraryIndex.owns()`: goes to `owned`.
  4. Otherwise a row is built from the **server's record**:
     - `hours_source = HOURS_CATALOG`, `origin = "series"`;
     - authors come from the record, and the catalog is asked only when the record has none (the same
       fallback as `want_missing`).
- **Storage:** all new rows go into one `state.wishlist_add_many` call, which is one transaction.
- **What it does not touch:** it does not call `want_missing`. `abWant`, `/api/wishlist` and
  `catalog.query` are unchanged.
- **Downloads:** nothing is downloaded. The watcher and its budgets still gate every download.

## The page, before and after

**Before:** one heading, "29 results for “frontiers saga” by “ryk brown”", then 29 rows in relevance order.
Each row has its own **Add to wishlist**.

**After:**

- The same heading comes first.
- Then one section per bucket. Its header line is the series name as the catalog gives it, then
  "N of M in your library", then **Add all K missing to wishlist**. K counts the rows that are neither in
  your library nor already wanted.
- The button is not drawn when K is 0 or when the watcher is not configured.
- The bucket's rows follow in reading order, each with its own unchanged button.
- Last comes a **More results** block with everything else.

**Click flow:** `abWantAll(btn)` posts the bucket's missing ASINs.

- **On success:** the button reads "Added N to your wishlist" (or "Nothing to add") and stays disabled. Each
  added or already-wanted row's button becomes the "On your wishlist" pill. The rail count updates. There is
  no reload.
- **On failure:** the button reads "Not added: … - try again" and stays clickable.

**Intro paragraph:** it now names **Add all missing** and says, in one clause, that every download still
waits on the watcher and its budgets.

**A search with no bucket** (unrelated books) renders exactly as before. The panel has no section header,
no **More results** and no `abWantAll`, and a test checks this.

**Discrepancy with the brief:** the brief says the trailing block "keeps its current heading ('More
results')". No such heading exists on `main`; the panel only has the "N results for …" line. So I added
**More results**, and it appears only when at least one bucket exists.

`docs/using.md` (Discover and the wishlist) describes the order, the button and the endpoint.

## Tests (`tests/test_discover_series.py`, 25 tests)

- **Ordering, on the real 29-row vector:**
  - the first row is Aurora: CV-01 and the last is Rise of the Alpha;
  - the series runs are contiguous, in order P1, P2, P3, P4;
  - sequences ascend inside each bucket;
  - bucket sizes are 16 / 2 / 10;
  - the order is idempotent.
- **Ordering edge cases:**
  - unrelated books keep relevance order and produce no bucket;
  - a bucket of one is not a bucket;
  - a series with no sequence at all is not a bucket;
  - rows with no sequence sort last, by title;
  - the part parse handles both separators.
- **`search()`:** results come back ordered and then marked; every result is stored in `catalog_seen`.
- **K:** the count excludes an owned row and a wanted row.
- **`add_series`:**
  - skips the unknown, owned and already-wanted ASINs and a duplicate in different case;
  - adds the rest in one `wishlist_add_many` call, using the server's metadata, `origin=series` and
    `HOURS_CATALOG`;
  - an empty effective list gives zeros and makes no store call;
  - 61 ASINs give a 400 with a sentence and store nothing;
  - a body that is not a list is refused;
  - `want_missing` is not called.
- **Page:**
  - section headers in order, then More results;
  - "1 of 16 in your library" and "Add all 14 missing", with 14 ASINs that exclude the owned and wanted rows;
  - no button when K is 0, and no button without the watcher;
  - a search with no bucket renders unchanged.
- **Endpoint (live server):**
  - adds what a search showed and reports the unknown ASIN;
  - a repeat click gives `already`;
  - 61 ASINs give a 400;
  - GET gives 405;
  - a signed-out POST is refused.

## Gate

### Full suite

Run with `python3 -m unittest discover -s tests -v` on the committed tree (`8bf9fb5`). The log lists all
25 `test_discover_series` tests, and none of them FAIL or ERROR. The run ends:

```
Ran 3763 tests in 625.333s

OK
```

### `python3 docs/verify-page.py`

Run on the final tree, with `VERIFY_PORT=8138` set in-process via runpy because 8099 may be held by another
worktree. 208 `ok` lines, and the last line is:

```
FAILURES: none
```

verify-page's own discover fixture has no series bucket, so this run proves the page and script still render
and parse (`node --check` ok). The new sections are covered by the unit tests above.

### `ruff check .` — not run

`ruff` is not installed in this sandbox (`which ruff` exits 1), so I could not compare against the baseline.
Instead I checked by hand:

- every added line is ≤ 110 columns: a Python scan of `git diff -U0` plus the new test file found 0 lines
  over 110;
- all three touched Python files parse (`ast.parse`);
- there are no new imports apart from `re` in discover.py, which is used.

The owner should run `ruff check .` where ruff exists.

### `python3 -m tests.matchbench`

Not required. Matching, tiering and unit selection were not touched.

---

# Pass B — the whole search is shown, and a one-book sub-series still gets its group

Branch `pass/discover-series-b`, stacked on `pass/discover-series` @ 1915d08. Commits:

```
42d41ae DIS-COVER-SERIES-B: SEARCH_LIMIT 25 -> 50, the catalog's own page size, still one catalog call
3ff3947 DIS-COVER-SERIES-B: a part-sibling is a bucket even with one row
962c6e5 DIS-COVER-SERIES-B: using.md - 50 results per search, a one-book saga part keeps its section
```

No version bump, no CHANGELOG, no tag, no push, no deploy.

## The limit: 25 -> 50

`discover.SEARCH_LIMIT = 50`, with the brief's measurement in the comment: on api.audible.com
`num_results=50` returns 50 products and `num_results=60` is refused with HTTP 400. `catalog.QUERY_MAX_RESULTS`
was already 50, so the value is not silently clamped. A test asserts this. The request did not change: one
`catalog.query` call with the same response groups. Tests assert `call_count == 1` for both `discover.search`
and the rendered page.

**Measured today, and it differs from the brief.** The brief says the catalog returned 29 products for this
search. 29 was only the cap from Pass A's `num_results=30`. The live answer is bigger:

| `catalog.query(..., limit=N)` | products kept | note |
|---|---|---|
| 25 | 24 | B00JELPJ0W dropped (invalid `runtime_length_min`) |
| 30 | 29 | the frozen `FRONTIERS` vector |
| 50 | 49 | `total_results` = **52** |

So even at 50, two of the catalog's 52 products for this search are never returned. Showing them would need
a second page, which means a second call. The brief rules that out, so this pass does not do it.

## The bucket rule

`series_buckets` makes a series string a bucket when **either**:

- it has ≥ 2 rows and at least one of them carries a sequence (Pass A's rule, unchanged), **or**
- it is a **part-sibling**: its base name is shared with another distinct series string in the same results.

`series_base(name)` is the string up to the `SERIES_PART` match (`Part\s+(\d+)`, the same expression
`series_part` uses), with separators `, ; : - – —` stripped, then casefolded. "Frontiers Saga, Part 2: Rogue
Castes", "Frontiers Saga - Part 4: Leviathan" and "Frontiers Saga" all have the base `frontiers saga`. An empty
base ("Part 2: X" alone) is never a sibling. "Frontiers Saga (Polish Edition)" has its own base, so it is not
a sibling of the English saga. It is still a bucket under the two-row rule.

The order did not change: buckets by (part, name), rows by sequence then title, the rest in relevance order.
A sibling bucket gets the same header and the same "Add all N missing" button as any other bucket. That
button is "Add all 1 missing to wishlist" for Part 4.

## The same real search, before and after

Live through the app's `catalog.query(title="frontiers saga", author="ryk brown", ...)` on 2026-12-09.
Pass A's rule is reproduced by patching `series_base` to the identity, which leaves no siblings.

**Before: limit 25, Pass A rule** (24 rows)

| bucket | rows |
|---|---|
| Frontiers Saga | 12: #1, 4, 5, 8, 9, 11, 12, 13, 15, 21, 27, 28 |
| Part 2: Rogue Castes | 3: #2 Rescue, #7 Who Takes No Risk, #11 A Rock and a Hard Place |
| Part 3: Fringe Worlds | 8: #1, 2, 5, 8, 9, 10, 11, 12 |
| More results | **Rise of the Alpha (Part 4 #1)** |

**After: limit 50, Pass B rule** (49 rows)

| bucket | rows |
|---|---|
| Frontiers Saga | 23: #1–15, 19, 21, 23, 27–30, then Fall of the Core (no sequence) |
| Frontiers Saga (Polish Edition) | 2: #4, #10 |
| Part 2: Rogue Castes | 8: #1 Escalation, 2 Rescue, 3, 5, 7, 9, 10, 11 |
| Part 3: Fringe Worlds | 14: #1–14 |
| **Frontiers Saga - Part 4: Leviathan** | **1: #1 Rise of the Alpha** (Add all 1) |
| More results | The Frontiers Saga (Polish edition): no series |

Effect of each change on its own:

- Limit 50 with Pass A's rule still leaves Rise of the Alpha in More results.
- Pass B's rule at limit 25 already gives Part 4 its own bucket.

Both changes are needed for the result above.

**Observations for the owner (not changed in this pass):**

1. **The catalog's `series` order for one book is not stable between requests.** "Who Takes No Risk" belongs to
   both "Part 2" (#7) and "Frontiers Saga" (#22). `Product.from_audible` keeps `series[0]`. In Pass A's
   limit-30 capture that was the plain saga, and today it is Part 2. "A Rock and a Hard Place" (Part 2 #11 /
   plain #26) behaves the same way. This is why today's limit-25 answer has three Part 2 rows, where the brief
   saw only Rescue. Both vectors are frozen exactly as answered (`FRONTIERS` and `FRONTIERS_50`).
2. Bucket order is (part, name), so the Polish Edition (part 1) sorts between the plain saga and Part 2.
   This follows the rule as written.
3. `SERIES_PART` has no word boundary, so a string like "Counterpart 2" parses as part 2 with base "Counter".
   This is unchanged from Pass A. A false sibling would need two such strings with the same base in one
   search.

## Tests added or changed (`tests/test_discover_series.py`)

- The frozen `FRONTIERS`, searched through `discover.search` with the limit asserted as 50, gives buckets
  P1, P2, P3, P4. Part 4 is Rise of the Alpha on its own, and Part 2 keeps both of its rows (Rescue, Balance).
- `test_buckets_and_rest` now expects 16 / 2 / 10 / 1 and an empty rest. It used to assert that Part 4 was
  in the rest.
- `series_base` handles both separators, an en dash, a lowercase "part 12", the Polish Edition and the empty
  base.
- An unrelated single-row series (The Expanse beside Dune) stays in More results. This is also checked on
  the page: FRONTIERS + Leviathan Wakes.
- A single-row sibling ("Saga - Part 2: Tide" beside "Saga") is a bucket after its part-1 sibling. Two lone
  "Part N:" strings with no base are not siblings.
- Page: headers are P1, P2, P3, P4 with no More results. The Part 4 section reads "0 of 1 in your library"
  and "Add all 1 missing to wishlist", with `data-asins="B0HPHSKCL6"`.
- The real 49-row limit-50 vector gives buckets 23 / 2 / 8 / 14 / 1 and one row in the rest. The unnumbered
  row sorts last, and nothing is dropped.
- `SEARCH_LIMIT == 50`, it is ≤ `QUERY_MAX_RESULTS`, and both `search()` and the page make exactly one
  catalog call.

The endpoint contract, `want_missing`, the single-book add flow, the row markup and `catalog.query`'s request
shape are untouched. Their existing tests still pass unchanged.

## Gate (Pass B)

### Full suite

`python3 -m unittest discover -s tests -v` on the committed code (`3ff3947`; `962c6e5` after it touches only
`docs/using.md`). The log lists 34 `test_discover_series` tests (25 in Pass A, plus 9), with no FAIL or ERROR
lines. Exit code 0. It ends:

```
Ran 3772 tests in 623.081s

OK
```

That is 3763 (Pass A) + 9 new = 3772.

### `python3 docs/verify-page.py`

Run on `3ff3947`, with `VERIFY_PORT=8117` set in-process via runpy. The last line is:

```
FAILURES: none
```

### `ruff check .` — not run

ruff is not installed in this sandbox (`python3 -m ruff` gives "No module named ruff"), so I could not make the
baseline comparison (1072 E501 / 23 F401 / 14 B905 / 4 F541). Checked by hand instead:

- `git diff -U0 pass/discover-series -- '*.py'` has **0** added lines over 110 columns;
- both touched Python files pass `ast.parse`;
- there are no new imports.

The owner should run `ruff check .` where ruff exists.

### `python3 -m tests.matchbench`

Not required. Matching, tiering and unit selection were not touched.

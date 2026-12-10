# AB-SERIES-TILE-LINK — an owned tile in the series shelf opens that book in the library

Branch `pass/series-tile-link`, base `main` at b331018 (0.26.10-dev10). No version bump, no CHANGELOG, no
tag, no push, no deploy. Files: `audiobind/web.py`, `tests/test_series.py`, `tests/test_series_slots.py`,
`docs/verify-page.py`.

## Markup, one owned tile (GOLDEN_JACK fixture, path `j/1`)

Before:

```html
<div class="ab-series-tile" title="#1 Book 1"><img src="/cover?asin=B0000000J1" alt="" loading="lazy" onerror="abCoverFail(this)"><span class="ab-series-n">01</span></div>
```

After:

```html
<a class="ab-series-tile" href="/?book=j%2F1" title="#1 Book 1"><img src="/cover?asin=B0000000J1" alt="" loading="lazy" onerror="abCoverFail(this)"><span class="ab-series-n">01</span></a>
```

The inner markup is byte-identical. The href is `"/?book=" + quote(path, safe="")` passed through
`_attr`, the same way `/cover?path=` is built in this file. `ingest:David Baldacci - Divine Justice`
becomes `/?book=ingest%3ADavid%20Baldacci%20-%20Divine%20Justice` and round-trips exactly. A path with
`&`, `?` or `#` round-trips too, and there's a test for that.

The rule is **a non-empty `path` makes an anchor**:
- A `marked` tile has no path, so it stays a `div`.
- Gap and uncertain tiles return before the path is looked at, so they stay `div`s with the same
  wording ("Missing #N …" / "Check which edition is #N …").

CSS: `a.ab-series-tile` keeps the `.ab-series-tile` box and only adds:
- `text-decoration:none; color:inherit; cursor:pointer`
- on hover, a 2px `--ab-accent-bright` ring (the accent `.ab-series-card.ab-series-flash` uses). It's
  drawn with `box-shadow`, not a real `border`, so the 34×51 box doesn't grow by 2px and push the
  strip around on hover.
- on `:focus-visible`, a 2px `--ab-accent-bright` outline offset 2px. Anchors are in the tab order, so a
  keyboard user can reach each owned tile.

The gap tile CSS is untouched.

The series hook strip on the library page calls the same `_series_tile`, so its owned tiles link the
same way with no second copy of the logic. A test checks that the hook's hrefs equal the card's first 8.

## Library side

`DOMContentLoaded` in `SCRIPT`, in this order:
1. `?open=<path>`: unchanged. If its row is found it calls `abFocusAsin(row)` and returns, so a stale
   `book` never wins over it.
2. `?book=<path>`: `book` is first removed from the address (`history.replaceState`). Otherwise the page's
   own reloads (`tick` → `location.reload()`) would reopen the window every few seconds. Then
   `abOpenBookFromLink(path)` runs:
   - `abFindRow(path)`. No row: return. No toast, no error, no window.
   - `abRevealRow(row)`: if a search box or the 12-per-group paging hid the row, show it.
   - `row.scrollIntoView({block:'center', behavior:'smooth'})`
   - add `ab-row-flash` (accent outline + accent-line ring) and remove it after 2400 ms
   - `abOpenBook(row, null)`
3. Otherwise the existing `data-reopen` re-open runs as before.

`abRevealRow` is the "hidden by the search box or past its group's first rows" block that was inline in
`abEditAsin`, moved into a function. `abEditAsin` now calls it, and its behaviour is identical.

### Departure from the brief, needs your review: a server-side `book` parameter

The brief says "no new state, no new endpoint". Both still hold. But a bare `/?book=<path>` would not
work on the real library in its two most common states:

- **Default view.** `render()` opens on **Needs your review** whenever anything needs attention
  (0.21.0 rule). An owned, converted book isn't on that page, so `abFindRow` finds nothing and, as
  specified, nothing happens. To the owner, the click looks broken.
- **Row cap.** `MAX_ROWS = 400`. In a larger library, a book past row 400 isn't on the page either.

So the `/` route now also passes `params.get("book", "")` to `render(..., book="")`:
- With `book` and no `status`/`q`, the view is **All**, not Needs you.
- If that path is past `MAX_ROWS`, its unit is added to the page as row 401. The page script sorts the
  rows anyway, so it lands in its sort position.

It's the same route and the same HTML. A stale or unknown `book` just renders the All view. One side
effect: the "showing the first 400 of N" line doesn't count that extra row. A book that's queued for
encoding is still left out of the list, as it is today, so its link does nothing.

If you'd rather keep strictly to the brief, drop the 4 server-side lines and the
`test_book_link_opens_on_all_and_keeps_the_row_past_the_cap` test. The tile and the script stand alone.

## Tests touched

- `tests/test_series_slots.py`: `GOLDEN_JACK` was changed on purpose. Its three owned tiles, in both the
  card and the hook (6 replacements, done by script, not by hand), are now
  `<a class="ab-series-tile" href="/?book=j%2FN" …>…</a>`. Nothing else in the golden changed. The test
  passing against the rest of the 0.26.8-dev1 bytes is the proof. The docstring says so.
- `tests/test_series.py`: the existing assertions all still hold. The hook count matches
  `class="ab-series-tile"`, which the anchor still carries. New tests:
  - `TestPages.test_hook_strip_tiles_carry_the_same_hrefs_as_the_card`
  - `TestTileLink.test_owned_tile_is_an_anchor_whose_href_round_trips_the_path`: the Baldacci path,
    the exact href, a `parse_qs` round-trip, and the inner markup byte-identical to the `div` form
  - `TestTileLink.test_an_ampersand_in_the_path_cannot_break_the_query`
  - `TestTileLink.test_marked_and_gap_tiles_stay_inert`: marked, gap and uncertain (even with a path)
    get no `<a`, no `href`, and keep the gap wording
  - `TestTileLink.test_page_script_reads_book_after_open`: the `book` read is in the handler,
    `abFocusAsin(row); return;` comes before `abOpenBookFromLink(book)`, the no-row path returns, and
    the order is scroll → flash → 2400 → `abOpenBook`
  - `TestTileLink.test_book_link_opens_on_all_and_keeps_the_row_past_the_cap`
- `docs/verify-page.py`, two new real-HTTP checks:
  - the `/series` owned tiles carry the three expected hrefs and no gap tile is an anchor
  - fetching the first tile's href returns a library page holding that exact `tr.urow`

## Not verified

There's no browser in this sandbox, so the scroll, flash and window opening were not watched in a real
page. What is covered: the order is pinned by the test, `node --check` parses the library script inside
verify-page, and the HTTP check proves the target row is on the page the link lands on.

## Gate

**Full suite** (`python3 -m unittest discover -s tests -v`, final code, run in the background):

```
----------------------------------------------------------------------
Ran 3738 tests in 630.315s

OK
```

That run loaded `tests/test_series.py` before a last one-line reflow of an assertion in
`test_marked_and_gap_tiles_stay_inert` (a long line split in two, same check). The two series files
were then re-run on the final tree:

```
Ran 84 tests in 4.418s

OK
```

**verify-page**: run in-process through `runpy` with `VERIFY_PORT=8123`, because 8099 can be held by
another worktree. Last line: `FAILURES: none`. The series section, including both new checks:

```
  ok   series: covers go through the local proxy
  ok   series: each owned tile links to its book in the library (AB-SERIES-TILE-LINK)
  ok   series: a tile's link lands on a library page that holds that row
  ok   series: the only external URLs are Audible book links
  ok   series: exactly one inline script
  ok   series: inline JS parses (node --check)
  ok   inline JS parses (node --check)          <- the library SCRIPT carrying the ?book= handler
FAILURES: none
```

**ruff: not run.** `python3 -m ruff` gives `No module named ruff`, and ruff isn't in CI either. The
stand-ins that did run:
- `py_compile` on all 4 changed files: OK, so no syntax findings.
- A scan of every added diff line for >110 columns: 1 hit, and that's the `GOLDEN_JACK` string literal,
  which was already over 110 before this change. It's the same line in the E501 baseline, not a new one.
- The two new imports in `tests/test_series.py` (`html as htmlmod`, `urllib.parse`) are both used and
  in isort order.

No new findings are expected, but none were proven by ruff itself.

**matchbench**: not required. No matching, tiering or unit-selection code was touched.

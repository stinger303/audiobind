# AB-EDITION-GUARD — a download is never adopted as the abridged edition

Branch `pass/edition-guard`, base `85b1abf` (0.26.10-dev9). No version bump, no CHANGELOG, no push, no deploy.

## The rule as built

When `matching._pin_editions` would move a download pin, it now refuses when the edition it would
move to is **abridged** and the pin is **not**. The pin stays. The other editions are still listed as
alternates, and the existing runtime gate holds the row. Because the held row shows only the
provenance stop, the stop is now the new abridged note:

> Downloaded as "Divine Justice" (B002V8KKTK) - that edition is 11.55h and this file is 5.98h. The only
> edition that fits is the abridged "Divine Justice" (B002V0Q7SG) at 5.97h, so this download looks like
> the abridged reading and was not re-pinned to B002V0Q7SG. Delete the file and Retry to fetch the full
> reading.

A product counts as abridged when **either** `format_type.strip().lower() == "abridged"` **or**
`markers.ABRIDGED in markers.edition_markers(title, subtitle)`. Only the existing marker vocabulary is
used, so "Unabridged" never counts. A product with no label and no marker is not abridged. The guard
only ever stops a pin from moving. It never ranks or filters a candidate.

## Files and functions touched (3 commits)

| commit | file | change |
|---|---|---|
| d4f7879 | `audiobind/catalog.py` | `Product.format_type: str = ""`; `Product.from_audible` reads raw `format_type` (`None`/absent → `""`) |
| 6eb72bc | `audiobind/matching.py` | `Match.edition_abridged: dict` (empty default); `_product_from_book` passes a record's `format_type` through (absent → `""`, never guessed); new `is_abridged(product)`; the guard in `_pin_editions` after the four existing agreements, only when `resolve` is set |
| bd99f26 | `audiobind/provenance.py` | `abridged_hold_note(blocked)`, the sibling of `resolved_note` |
| bd99f26 | `audiobind/pipeline.py` | `audit_unit` appends the note right after the `edition_resolved` block; stored detail gains `edition_abridged` only when set; `_provenance_notes` uses the note as the stop (see deviation 1) |
| bd99f26 | `tests/test_edition_abridged.py` | 12 new tests |

`edition_abridged` = `{from_asin, from_title, from_hours, asin, title, hours, file_hours, author}`.
`hours` is the length the edition search found (`edition_hours`), and the record is never fetched on a
refusal. Only the guard writes it, and `edition_resolved` is never set on that path.
`series.py`, the wishlist, the tracker, the web UI and the series card are untouched.

## Deviations from the brief — owner please confirm

1. **The note also had to become the hold reason.** The brief has `audit_unit` append the note. That
   alone does nothing visible: a held download pin's row note is `audit.provenance_stop` only
   (`pipeline.py`, `rec("held", note=audit.provenance_stop)`), so the appended note never reached the
   row. `_provenance_notes` now uses `abridged_hold_note` as the stop when `edition_abridged` is set
   and the runtime contradicts. It replaces the generic contradiction note, which states the same two
   lengths, and is removed from the trailing notes so it doesn't appear twice. Rows without
   `edition_abridged` are unchanged.
2. **One extra test file case.** There are 12 tests rather than about 10. The extras are a scan-level
   check that an unlabelled fit still converts and stores no `edition_abridged`, and an `is_abridged`
   vocabulary check.

## Open findings — not fixed, owner decides

1. **Live, the matcher never sees `format_type`.** `catalog.search`, the matcher's search, asks for
   `product_desc,media,series,contributors,product_extended_attrs` and **not** `product_attrs`, which is
   the group that carries `format_type`. (`query` and `series_products` do ask for it.) So in the live
   app every candidate in `_pin_editions` has `format_type == ""`, and the guard fires only when the
   title or subtitle says "Abridged". Whether Audible titles B002V0Q7SG "Divine Justice" or "Divine
   Justice (Abridged)" was not checked: no live probe was run this pass. **If the title is plain, this
   pass does not stop the Divine Justice case live.** The fix is to add `product_attrs` to `search`'s
   response groups. That changes every search URL, which can affect the URL memo and the frozen
   bench catalogue's keys, so it was left for the owner rather than slipped in.
2. **The OR rule versus the World War Z warning.** The brief says the complete World War Z carries an
   abridged label, and step 2 defines abridged as label **or** marker. If the fix in finding 1 lands,
   the WWZ case (pin B002V8DH36, the 5.98h abridgement with no marker in its Audnex title, moving to
   B00BIKAVHS "The Complete Edition") would be **refused**. The pin is from Audnex with no
   `format_type`, so it reads as not abridged, while the pick would carry the lying abridged label.
   Today it still resolves, only because the search lacks `format_type`. Before enabling finding 1,
   decide whether the label alone should count, or whether the pin's own abridged label should be
   fetched.
3. **Audnex key spelling.** `_product_from_book` reads the literal key `format_type`, as the brief
   says. Audnex answers in camelCase, so if it ever sends the field it would be `formatType`, which is
   not read. That's deliberate ("never guess"), but noted.

## What a wrong implementation would have broken

- Filtering abridged candidates out of the pool, instead of refusing the move, would drop them from
  the alternates. Then the owner could not pick the abridged edition in one click, and the WWZ-style
  label lie would hide real editions.
- Applying the guard without the pin check would block a legitimately abridged pin from moving to
  another abridged edition (covered by `test_an_abridged_pin_may_resolve_onto_an_abridged_edition`).
- Writing `edition_resolved` on the refusal, or `edition_abridged` unconditionally, would change the
  stored detail of every other unit and show "chosen by Audiobind to fit your files" in the panel for
  a pin that was never moved.
- A home-made `"abridged" in title` test would match "Unabridged". Reusing `markers._ABRIDGED_RE`
  avoids that (covered by `test_unabridged_in_a_title_is_not_abridged`).
- Appending the note without making it the stop would leave the held row saying only "Is this the
  right file?", with no edition or action named.

## Gate

### Full suite — `python3 -m unittest discover -s tests -v`

Run on commit bd99f26:

```
----------------------------------------------------------------------
Ran 3723 tests in 692.601s

OK

EXIT=0
```

No `FAIL`/`ERROR` lines anywhere in the log. All 12 `test_edition_abridged` cases report `... ok`.

### Match bench — `python3 -m tests.matchbench` (exit 0)

```
MATCH BENCH  audiobind 0.26.10-dev9  ·  corpus 123 real rows + 55 adversarial cases  ·  frozen catalog 349 responses (323 used, 0 missing)
F decision          would_convert_wrong 0   would_hold_wrong 0   held a wrong pick 0   unverified writes 0   runtime unknown 0   (if AUTO_CONVERT=medium: wrong writes 0)
  baseline          0 decision change(s), 0 regression(s), 0 score-only drift, 0 new wrong pick(s)
  search cost       439 catalog searches per run (baseline 439), 0 row(s) moved - score-only, never fails the gate

GATE: PASS
EXIT=0
```

The bench has no abridged-pin case, so it shows no change. That is expected, not proof that the
guard works; the proof is the unit and scan tests.

### verify-page — `python3 docs/verify-page.py` (VERIFY_PORT=8147, since 8099 was held by another worktree)

```
  ok   wizard: an answer it does not know is refused
  ok   no password, hash or salt in any served page

FAILURES: none
```

### ruff — `ruff check .`: **not run**

`ruff` is not installed in this sandbox (`FileNotFoundError: 'ruff'`). As a substitute, a script
checked every added line in the diff against 110 columns: none are over (one 114-column test line
was found and wrapped before commit). New imports are all used. No baseline comparison was possible;
run `ruff check .` before merging.

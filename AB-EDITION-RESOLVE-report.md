# AB-EDITION-RESOLVE — a disagreeing download pin either resolves itself or offers the choice

Version `0.26.7-dev32`, branch `pass/edition-resolve`, base `c2b7f9a` (`0.26.7-dev31`, verified: `main`
carried `download_name` and the note-only wishlist pairing before any edit).

> **Process note, on the record:** this pass was cut off by the Claude 5-hour limit at 07:14 MST with the
> tree **uncommitted and no report written**. The code and the 17 tests below were on disk as found; this
> report, the commits and every gate result were produced by **Hermes** afterwards. No line of the
> implementation was written or altered by Hermes.

## The rule as built

`matching._pin_editions` (`matching.py:834`), called from the pin path when a **live** pin's known runtime
contradicts the files (outside `max_runtime_delta`). Before this change `matching.py:612` returned
`match_from_asin(...)` immediately, so a pinned row never searched, never produced runner-ups, and stored
`alternates: []` — which is why the panel's "Other editions seen" list was empty on exactly the rows that
needed it.

1. **One ordinary search, nothing scored differently.** It reuses `_score_reading` with the folder's own
   title and author, then keeps candidates whose *title head* (`_edition_head`) is the folder's or the
   pin's and who share an author with either side. Another author's book of the same name is dropped; a
   candidate that lists no author stays in the list but can never be picked.
2. **Every listed edition carries its length**, with unknown lengths enriched through `_detail_hours`
   (bounded by `RUNTIME_ENRICH_MAX`). A candidate that fits the files is listed first.
3. **The pin moves only on three agreements at once:**
   - exactly **one** listed edition fits the files within `max_runtime_delta`, **and no listed edition's
     runtime is unknown** (so "the only one" is proven, not assumed);
   - its title head is the **folder's own** (not merely the pin's);
   - the folder names an **author** and that candidate lists the same author;
   - plus: not a knockoff, no language penalty.
   The pick is then re-verified with `match_from_asin` before it is used; if the record behind it reports a
   different length than the search did, nothing is proven and the row holds.
4. **Runtime never promotes.** Length is what *rejects* an edition (dev29). It is only allowed to leave
   exactly one candidate standing after title and author already said "same work".
5. **An operator pin is never moved.** `resolve_edition` is passed only for the app's own download pin
   (`pipeline.py`: `{"strict_pin": True, "resolve_edition": True}` when `audit.pin_source`); a pin the
   owner set still gets the edition list with runtimes, and nothing else.

### What the owner sees

- `pipeline.audit_unit` appends `provenance.resolved_note(...)` when a pin was moved: both editions'
  lengths, the file's length, the new ASIN and the tolerance — *"that edition is 5.98h and this file is
  13.95h. 'World War Z: The Complete Edition' (B00BIKAVHS) is 12.15h, the only edition of this book by
  Max Brooks within 15% of the file - pinned to it instead."* The substitution is also stored in the
  detail as `edition_resolved`.
- `web.edition_runtime()` (`web.py`) prints **each edition's length against the files** with the delta, and
  marks the one inside tolerance; the panel heading reads "Other editions of this book — and their length".

## Tests — `tests/test_edition_resolve.py`, 17 tests, all passing

- **Positive:** World War Z resolves to `B00BIKAVHS` and converts at HIGH on the Complete Edition; an
  operator pin is never moved but still lists the editions; an agreeing pin records byte-identical detail
  and never searches.
- **Ambiguous:** two same-work editions inside tolerance hold with both listed; a same-work edition with no
  runtime anywhere leaves the fit unproven.
- **No candidate:** nothing inside tolerance holds unchanged (the *Private Dublin* shape).
- **Wrong work:** a fitting runtime under another title head is never chosen; another author's book of the
  same name is never chosen.
- **Unknown author:** both a candidate with no author and a folder with no author hold, with the candidates
  listed.
- **Presentation:** each edition row carries its runtime and marks the fit; the older editions list carries
  it too; a resolved pin says Audiobind chose it to fit.
- Plus `test_an_unknown_file_length_never_searches` — an unknown file length is not a contradiction.

## Gates, run by Hermes on this tree

| gate | result |
|---|---|
| `python3 -m unittest discover -s tests` | `Ran 3444 tests in 548.590s` · **OK** (3,427 before this pass + 17) |
| `python3 -m tests.matchbench` | **GATE: PASS** · 0 decision change(s) · 0 regression(s) · 439 searches (baseline 439) |
| `VERIFY_PORT=8153 python3 docs/verify-page.py` | **FAILURES: none** |
| `ruff check` on the four touched files + the new test | **301 findings on five files**, base's four files give **301** — the new 301-line test file adds none |

## Known limits, stated rather than papered over

- **A folder with no author in its name does not resolve itself.** A file named *"World War Z - An Oral
  History of the Zombie War"* is read by the scanner as author "World War Z", which fails both the head and
  the author agreement. It holds and lists `B00BIKAVHS` (12.15 h, marked fitting) for one click — which is
  exactly what the owner did by hand on 2026-12-03.
- **A file whose length matches no listed edition** (*Private Dublin*: 7.43 h file, catalogue knows 12.00 h)
  must stay held. "Closest runtime" always has an answer, including when the right edition is not in the
  catalogue, so it is deliberately not used.
- **Operator pins are read-only** here: the list appears, the pin does not move. A wrong ASIN the owner typed
  is still the owner's to change.
- **Box sets and multi-part rips are untouched** (out of scope in the brief).

# Discover books by author or narrator (from your library)

Owner request, 2026-12-28: on the Discover books tab, a dropdown of the authors and narrators
that are in the library, so one pick shows every book by that author or read by that narrator;
plus a narrator search field. Audible's catalog already accepts a `narrator` filter
(`catalog.query(narrator=...)`, used by the For you recommendations), so no new upstream
endpoint is needed.

## What the page does

- The search form gains a third box: Title or keywords | Author (optional) | Narrator
  (optional) | Search.
- Above the form, **From your library**: one `<select>` with two groups, Authors and
  Narrators. Every name is followed by its book count, the list is sorted by count (then
  name), and repeated spellings of a name are merged keeping the spelling used most. Picking
  one clears the other boxes, fills its own field and runs the search at once.
- The dropdown only offers names of books that have a title in the state DB (the same rows
  the For you page reads). Non-people narrators ("full cast", "various", ...) are left out.
- URL: `/discover?title=&author=&narrator=`. Reload, Back and Forward keep all three.

## A person search is a browse, not a relevance hit

With no title typed (author only, narrator only, or both), the catalog's relevance order
interleaves editions and translations. Measured against api.audible.com on 2026-12-28:
Brandon Sanderson has 208 catalog matches (english 55, spanish 49, french 27, german 25,
portuguese 1); the catalog's author filter is fuzzy (157 of 158 fetched rows credited him).

So a person browse:

1. asks the catalog sorted by **release date, oldest first**;
2. walks **pages 0..4** (5 pages, 50 each; the catalog's `page` is 0-indexed - verified:
   page=0 returns the earliest rows, page=1 skips them) and stops at a short page or once
   `total_results` is reached;
3. keeps only rows where the chosen person is actually credited (`util.sim >= NAME_MATCH`,
   the same rule the recommendations use);
4. drops rows whose language is known and not among the library's own languages (so an
   English library does not list the Spanish and German editions of every book) - **unless
   that would leave nothing**, in which case every row is kept;
5. dedupes by ASIN and remembers the rows in `catalog_seen` as any search does.

The page still groups a series into its ordered buckets; everything else stays in
release-date order under "More results". When the catalog's total is larger than what 5
pages returned, the heading says so rather than pretending the list is complete.

A search *with* a title is unchanged: one relevance query, up to 50 rows, the series
ordering as today; the narrator is simply passed along as another filter.

## Copy

- Intro: "Search the Audible catalog by title, author or narrator."
- Heading with a title: as today, with `read by "Name"` when a narrator is given.
- Heading, person browse: `N books by "Name"`, `N books read by "Name"`, or
  `N books by "A", read by "N"`, plus a muted note `oldest first` (and
  `, first N of M catalog matches` when the 5-page cap cut the list).
- Empty state: `Nothing in the Audible catalog for books by "Name".`
- Empty query message: "Type a title, an author or a narrator, then press Search."

## Known limits

- The catalog returns at most 50 rows per page; 5 pages is 250 rows. A narrator with more
  than that (a live probe showed 391 catalog matches for one) is shown as the first 250.
- Audible's author/narrator filters are fuzzy, so the credit filter is what makes the list
  honest; a spelling variant below `NAME_MATCH` is dropped rather than shown.
- The catalog's `total_results` counts editions and translations, so `N` shown and `M`
  catalog matches are different numbers on purpose.

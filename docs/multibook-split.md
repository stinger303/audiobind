# Splitting a multi-book folder into its books

Design, 2027-01-01. Owner request: downloads that are whole series, where each book has
several files. Audiobookshelf imported such a folder as one big book, and splitting it by
hand in a file explorer is the pain this removes. Packs come both ways: one flat folder
holding every book's files, and the normal per-book subfolder layout.

## Decision

When a folder's own files clearly make up several books, scan splits it into one unit per
book automatically. When the evidence is not clean, the folder stays one unit as today and
its Review card gains a `Split into books…` button that shows the detected books for the
owner to confirm.

Files never move. The library mount is read-only, so each detected book is a unit that owns
a slice of the folder's files - the same virtual ownership part-buckets already use.

## Why

- Today one folder that directly holds audio is one unit (`audiobind/units.py:360` `group()`,
  fed by `discover_units()` at `units.py:492`). A flat series folder becomes one giant book.
- The only existing multi-book signal is `looks_like_collection()` (`units.py:1154`): every
  file at least `COLLECTION_FILE_HOURS` (8 h) long, and no more than 20 files, or a
  collection-shaped folder name. That catches one-file-per-book packs and box-set names, and
  holds them with advice to split by hand (`advice.py:499-501`). It does not catch books
  spread over chapter files.

## Design

### 1. Detector - `split_groups(files) -> list[list[file]]`

Runs per folder only when the folder has 2+ audio files and was not already grouped from
part-marked siblings. Signals, cheapest first:

1. Embedded tags, one `probe_tags` read per file (`ingest.py:199` `embedded_names()` already
   wraps it): group by album, falling back to a title tag shared by 2+ files.
2. Filename runs: strip track/chapter markers (`01`, `ch03`, `CD1-05`), group by the
   remaining normalized prefix.

Fail-closed acceptance - a split exists only when all of these hold:
- at least 2 groups, each of at least 1 file;
- every audio file in the folder is assigned to exactly one group;
- no unreadable/failed-to-probe audio is present in the folder;
- each group's name yields a non-empty title guess.

Otherwise return none and the folder behaves exactly as today.

### 2. Units

Each group becomes a `BookUnit` keyed `<rel_dir>//#book:<slug>` with `BUCKET_SEPARATOR`
(`units.py:41`). `slug` is the normalized group name, so repeated scans make the same key.
The unit's `Part` list holds only its files, ordered by track number then name. `name` and
`title_guess` come from the group name. `bucket_present()` (`units.py:729`) learns the
`book:` bucket so a gone group is detected like any part bucket.

### 3. Pipeline

Nothing downstream changes. Matching, grading, the runtime gate, Review, encoding and
publication run per unit. A wrong group mismatches or fails the runtime check and lands in
Review, never as a quietly published wrong book.

### 4. The Review button

A Review/held unit whose folder still offers `split_groups()` (ambiguous or refused) shows
`Split into books…` next to the existing actions. It opens a preview: each detected group
with its file count and duration, editable title, checkboxes. Confirm stores the chosen
split in unit state; the next scan emits the units. The confirmation runs through the
existing action endpoint; it writes no media.

### 5. Guards

- Delete on a split book removes its row only. `web.current_source_ownership`
  (`web.py:13350`) already refuses a folder that holds several units, and that stays.
- Any unreadable file in the folder cancels the automatic split (fail closed).
- A collection-named folder that still fails detection keeps today's advice, gaining the
  button as the second option in the same sentence.

## Rejected

- **Physical split into per-book subfolders.** `/library` and `/ingest` are read-only mounts.
- **Button-only, no automatic split.** Same UI work, but every pack needs a click.
- **Runtime-only detection.** Runtimes alone cannot find book boundaries inside a folder.

## Known limits

- Packs with no useful tags and random filenames do not split; they stay one folder in
  Review with the existing advice.
- A pack where one file straddles a book boundary cannot be split without transcoding, and
  is not attempted.
- Folders already grouped through part markers (`Disc 1`, `Part 2` siblings) are untouched.

## Effort

One build pass: `units.py` detector and key handling, the `book:` bucket in
`bucket_present()`, the Review button plus preview endpoint in `web.py`, and tests. No schema
migration; keys are strings.

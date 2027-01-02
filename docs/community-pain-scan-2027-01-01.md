# Community pain scan — 2027-01-01

What audiobook-library owners actually struggle with, read from the communities, and which
gaps that leaves for Audiobind. Research only; nothing here is a commitment.

## Method and evidence

- 1,674 unique Reddit posts pulled from the PullPush archive: r/audiobooks (1,203) and
  r/audiobookshelf (471), over 40 keyword queries covering the library-management ground.
- The Audiobookshelf GitHub enhancement backlog: 700 issues (open + closed) ranked by
  reactions.
- Keyword counts over titles + selftext (post, not unique-user counts): metadata/tags 485,
  chapters 457, organize/naming/structure 344, cover art 284, merge/convert to m4b 128,
  split/unpack 67, duplicates 52, missing/unseen files 34, series order 22.

## What the pain looks like

1. **Pre-import cleanup is the tax.** The most-upvoted tool posts are all cleaners:
   Ultimate Audiobooks (92 points), achew (81), Shelfarr (64), AI library manager (39).
   A thread titled "Does anyone else spend more time cleaning audiobook files than importing
   them into Audiobookshelf?" (55 comments) lists the exact stack: MP3 folders that should be
   one book, M4B files with no usable chapters, covers that vanish in some players, missing
   series/book number, empty narrator, chapter names like "Track 01".
2. **Chapters are unreliable where the catalogue cannot help.** achew and ABChapterize both
   exist because ABS chapter lookup "doesn't always work, especially for titles without an
   ASIN". Users resort to local Whisper ASR to find spoken "Chapter 12".
3. **Metadata lives only in the server.** "Mourn with me" (2,157 tagged books, ABS database
   drive died, no backup) and several threads ask for a portable library that rebuilds from
   disk alone. ABS itself cannot write metadata back to its media reliably.
4. **Organisation never stops.** 3,000-title libraries, nested sub-series cluttering the
   series list, standard and dramatized editions merging into one series, "Book 04 - Title"
   folder names becoming titles.
5. **Duplicates are invisible.** ABS has no duplicate view (24-reaction open request); users
   find out by scrolling. Alternate editions of the same book count as duplicates too.
6. **Files ABS never sees.** Libby/OverDrive rips, odd naming, and drift after a rescan top
   the "missing files" complaints.

## Gaps worth building (not covered by Audiobind today)

Ranked by evidence strength, fit to Audiobind, and cost.

### 1. ABS rebuild audit — is every published book self-describing? (effort S)

Audiobind already writes the m4b tags, `cover.jpg` and `metadata.json`. Check every
published output for completeness: all three present, tags readable, metadata.json parses
and carries title/author/series/sequence/narrator/ASIN, cover is real image bytes. Output a
report: "these N books would come back wrong (or not at all) if the Audiobookshelf database
were lost". Covers the single largest emotional pain (theme 3) and is pure read-only code
over data already in state. Natural CLI command plus a Settings panel.

### 2. Duplicate and edition-twin report over the output library (effort S)

Group published rows by ASIN, by normalised title+author, and by identical cover bytes
(`coveraudit` already computes duplicate cover md5 groups). For each group: which copy is
best (bitrate, runtime, chapters, complete), what to do with the rest. ABS cannot do this;
52 posts mention duplicates and his own library has had three copies of one title.

### 3. Chapter plausibility audit and repair queue (effort M)

Flag published books whose chapters are weak: chapter count equals source file count (the
generic fallback), chapter names are "Track 01"/"Chapter 1" style, or planned chapters
disagree with runtime beyond the known 0.85–1.20 window. One list, one explanation per
book, and later a repair entry (cue/txt import, re-plan from an embedded chapter table).
This is the top theme (457 posts) and Audiobind already records `chapters_from`.

### 4. Edition-twin series collision audit (effort S)

A plain run and a dramatized/abridged run of the same series both publish into
`Author/Series/…`, so ABS shows one mixed series. Detect published pairs where the same
series name carries two editions and propose an edition-suffixed series folder (or a clear
marker in the title). Directly answers the "standard vs Dramatized adaptions" and
"nested series" threads and ABS issue "Detect and Merge Duplicate Series Entries".

### 5. Ebook companion pairing (effort M)

When a matching `.epub` exists beside a source (or in a configured ebook root), copy it
into the published book folder so Audiobookshelf shows audiobook + ebook together. ABS
cannot combine an ebook folder and an audiobook folder into one library (20-reaction
enhancement).

### 6. Local-index rescue for untagged packs (effort L)

Folders like `CD01T01.mpg` or Libby rips with meaningless names cannot be matched by name.
Identify them by measured file durations and counts against the local recording index
already proven in matching work (323,788 recordings). Expensive, high value for the
"legacy library" crowd.

## Considered and rejected for now

- **ASR chapter detection** (spoken "Chapter 12" via local Whisper): proven demand (achew,
  ABChapterize) but adds a heavy dependency and long CPU work; revisit only if chapter
  audits show many books the catalogue cannot help.
- **Library conform/rename tool** (Shelfarr's niche): Audiobind's own output is already
  canonical; renamed-inside-ABS drift is what the existing drift command covers.

## Already covered — not on the list

Merge MP3 → m4b, Author/Series/N - Title layout, series gap shelf, cover audit CLI,
library drift CLI, wishlist already-in-library guard, numeric-ish matching with runtime
gate.

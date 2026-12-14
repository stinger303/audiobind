# Audiobind: development

[← Back to the README](../README.md)

## Development

```bash
python -m unittest discover -s tests -v
python -m tests.matchbench          # the match-test programme's scoreboard and gate
docker build -t audiobind:dev .
```

Any change that can move a match must pass the match-test programme: see
[match-testing.md](match-testing.md).

## Folder naming

A bare volume folder such as `Author/Series/Book 3` uses the parent as title and series,
with the author inferred from the grandparent. A marker followed by ` - ` leaves the
title on the right, and semicolon folders can supply the author, series, marker and
title explicitly. If the folder only supplies a marker, the reader can use an audio
file stem, with its leading volume marker removed.

## Notes on correctness

* **`+use_metadata_tags` must never be added to the ffmpeg command.** It makes the MP4 muxer drop
  the attached cover art while still exiting 0. `encode.py` verifies the output has a stream with
  `attached_pic=1` before publishing, precisely because of this.
* **Audnex chapters are camelCase** (`lengthMs`, `startOffsetMs`). Reading `length_ms` yields zero
  for every chapter and silently falls back to per-file chapters.
* **Chapter timings are only trusted when they fit.** Audnex timings are scaled onto the real
  duration only if `local / catalog` is within 0.85-1.20; otherwise per-file chapters are used,
  because the catalog entry is for a different edition.
* **The output is checked against a measured total, never a guessed one.** A source file ffprobe
  could not read has no length, so `ChapterPlan.total` is `None` and `encode` refuses the book
  before ffmpeg runs, naming the file. Summing it as 0 s would make the check blame the merge
  ("files were dropped") for a file that was never measured.
* **Audiobookshelf rewrites `metadata.json`** when it scans the new book. Losing our extra
  `duration` key is the app adopting the book, not a failed write. Publication checks existing
  audio and companions before encoding. Verified audio for the edition allows publication to
  refresh a regular `metadata.json` or `cover.jpg` even if another tool changed it.

* **Schema upgrades serialize writers.** Column inspection, additive migrations, backfills
  and the field-lock bootstrap marker commit in one SQLite write transaction.

* **Publication is journaled in the SQLite manifest.** A durable attempt precedes staging in the
  book folder. Once staging has finished, the attempt records the verified file identities and
  the converted row before any destination is renamed. Startup checks every pending attempt
  before discovery. A complete set is recorded and the intent is retired in one SQLite transaction.
  An incomplete set is rolled back using the original files and the attempt is retired after restore.
  A missing backup is detected before rollback changes any files. If recovery cannot finish,
  the intent is quarantined with a reason and the scan continues. Successful replacements keep
  their backups beside the book. For cross-filesystem placement the journal records the
  destination-side copy's identity before rename. Recovery moves copies from a partial
  publication aside and logs where they went. A scratch cleanup failure is logged separately.

* **Media writers share claims in the state directory.** Each book has a kernel file lock,
  and encodes also claim the destination folder so two keys that resolve to the same folder
  cannot publish concurrently. Delete takes the book and destination claims through its state
  commit. Layout work needs the exclusive layout claim. The shared publication journal is
  serialized during settlement and file placement. Every encode cleans only its own scratch
  directory. A hard-killed attempt can leave scratch files for an operator to remove.

The scan resolves source audio before each media reader uses it. The resolved path must
stay within the unit's library or ingest root. Internal links work, and an escaping link
puts the book in review.

Catalogue responses are checked before caching and again when read from cache. A
malformed product invalidates its response so matching cannot choose from an incomplete
candidate list. During a scan the affected book goes to review with the field that failed
validation, and the scan continues.

HTTP JSON and form requests have a 10-second body receipt deadline. The server closes
the connection after sending a plain-text 408 when receipt takes longer. The JSON and
form size caps still apply.

The cover endpoint applies the catalog download byte budget to local cover reads.

The status page looks up queued paths and statuses once for its rail and filter counts.
The table loads details and alternate editions only for rows shown after filtering,
sorting and applying the row limit. The series shelf still derives library-wide
series membership from stored match metadata.

## Web assets

The stylesheet and the page scripts are not inlined. `web.py` registers each one at import time
(`_register_asset`) and serves it at `/assets/<name>.<hash>.<css|js>`, where `<hash>` is the first 16 hex
characters of the SHA-256 of the served bytes, so a changed byte is a new URL and nothing is maintained
by hand. Those responses carry `Cache-Control: public, max-age=31536000, immutable` and
`Vary: Accept-Encoding`, and are reachable without signing in (the login page needs its stylesheet). An
unknown or stale hash is a 404. The gzip form of an asset is made once, on first use, and stored with it.
Dynamic HTML is still compressed per request; every response that can be compressed carries `Vary`,
plain or not. A page keeps only its per-request data inline (`window.AB_*`). A new page script or
stylesheet needs a `_register_asset` line next to the others, after its constant is final.

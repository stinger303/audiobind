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

Shared multipart buckets have state keys of the form `parent//#bucket`. The redundant
slash distinguishes them from literal filesystem paths. A literal path containing `#`
uses a `././` prefix, and the bucket identity includes both its grouping key and its
part-marker-stripped base when they differ. Discovery never allocates numeric suffixes
according to walk order. An existing ambiguous `parent#bucket` row or dismissal is kept
for owner review; scans log the conflicting old and new keys and skip those candidates
until ownership is resolved.

## Notes on correctness

* **`+use_metadata_tags` must never be added to the ffmpeg command.** It makes the MP4 muxer drop
  the attached cover art while still exiting 0. `encode.py` verifies the output has a stream with
  `attached_pic=1` before publishing, precisely because of this.
* **The plain MP4 muxer drops tags it has no atom for, and still exits 0.** Publisher and ASIN were
  lost that way. `mp4tags.write_tags` adds them after the encode as the freeform atoms
  `----:com.apple.iTunes:PUBLISHER` and `----:com.apple.iTunes:ASIN`, plus `©pub`, which ffprobe does
  not read. Growing `moov` shifts every `stco`/`co64` chunk offset behind it. `encode.tag_m4b` then
  refuses the output unless ffprobe reads back every tag in `M4B_TAGS` that the book has. Narrator
  and series are carried as composer and grouping.
* **Audnex chapters are camelCase** (`lengthMs`, `startOffsetMs`). Reading `length_ms` yields zero
  for every chapter and silently falls back to per-file chapters.
* **Chapter timings are only trusted when they fit.** Audnex timings are scaled onto the real
  duration only if `local / catalog` is within 0.85-1.20; otherwise per-file chapters are used,
  because the catalog entry is for a different edition.
* **Embedded chapter plans fill untagged files.** When at least two usable embedded markers
  qualify the source plan, each file without usable markers gets a chapter spanning its measured
  duration and named after the file. The threshold counts embedded markers only.
* **MP3 chapter tables must cover every chapter.** Each ID3 CTOC has a one-byte child count.
  For more than 255 chapters, ordered nested CTOC frames keep every chapter reachable from the
  single ordered top-level table.
* **The output is checked against a measured total, never a guessed one.** A source file ffprobe
  could not read has no length, so `ChapterPlan.total` is `None` and `encode` refuses the book
  before ffmpeg runs, naming the file. Summing it as 0 s would make the check blame the merge
  ("files were dropped") for a file that was never measured. A nonzero ffprobe exit counts as
  "could not read", even when it printed valid JSON: `probe.py` parses output only from exit 0.
* **The output's side of that check is its audio, never its container.** A chapter track can
  carry the container to the planned length while the audio stops short. `encode` takes the audio
  stream's own positive, finite duration. Without one it sums the audio's packet durations
  (`probe.audio_packet_seconds`). If neither gives a length, the output is refused. Treating a
  missing reading as 0 s would let a short book pass, because 0 s against 8 s is inside the 10 s
  slack.
* **Audiobookshelf rewrites `metadata.json`** when it scans the new book. Losing our extra
  `duration` key is the app adopting the book, not a failed write. Publication checks existing
  audio and companions before encoding. Verified audio for the edition allows publication to
  refresh a regular `metadata.json` or `cover.jpg` even if another tool changed it.
* **One cover per attempt, and never a stale one.** The cover is fetched once per attempt
  (`encode.Artwork`) and every format uses that result, so an M4B + MP3 run embeds the same art in
  both or in neither. When existing audio is replaced and no cover was found, the `cover.jpg`
  already in the folder is backed up to `.bak-<timestamp>` and not put back, because it may belong
  to another edition. The exception is a cover Audiobind provably wrote for this same edition in
  this folder, which stays. An interrupted publication restores the backed-up cover with the rest.

* **Schema upgrades serialize writers.** Column inspection, additive migrations, backfills
  and the field-lock bootstrap marker commit in one SQLite write transaction.

* **Publication is journaled in the SQLite manifest.** A durable attempt precedes staging in the
  book folder. Once staging has finished, the attempt records the verified file identities and
  the converted row before any destination is renamed. Startup checks every pending attempt
  before discovery. A complete set is recorded and the intent is retired in one SQLite transaction.
  An incomplete set is rolled back using the original files and the attempt is retired after restore.
  A destination whose backup is missing and whose file changed cannot be proven. Rollback still
  restores every other backup that matches its recorded identity, then quarantines the intent
  with a reason naming only the unresolved paths. If recovery cannot finish for any other reason,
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

That check covers only the file it is given. ffmpeg and ffprobe therefore open source media
with `-protocol_whitelist file,pipe` and with `-format_whitelist` limited to the audio
containers in `probe.MEDIA_DEMUXERS`. Without the format whitelist, a playlist demuxer such as
concat or HLS can open further local files. An `01.mp3` that is really a playlist is refused
and reads as unmeasured. The join's concat list is the one playlist allowed. Each of its
entries gets an `option format_whitelist` line that removes concat again, which needs
ffmpeg 5.0 or later. A demuxer added to that list must not open secondary files.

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
plain or not. A page keeps only its per-request data inline, as `<script type="application/json"
id="ab-data">` (see `_data_json`); the shared script turns each `AB_*` key into `window.AB_*`. A new page
script or stylesheet needs a `_register_asset` line next to the others, after its constant is final.

Covers are not assets. A catalogue cover (`/cover?asin=`) is `private, max-age=86400`, and its file
belongs to that ASIN. A published cover (`/cover?path=`) is the `cover.jpg` beside the book. A
reconversion replaces that file under the same URL, so the answer is `private, no-cache` with an `ETag`
built from the resolved file's path, mtime (ns) and size. The browser asks again on every load, and an
unchanged file gets a bodiless `304` with no `Content-Length`.

## Content-Security-Policy

Every response carries `web.SECURITY_HEADERS_CSP`: `default-src 'self'; script-src 'self'; script-src-attr
'none'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; object-src
'none'; base-uri 'none'; form-action 'self'`. There is no `'unsafe-inline'` and no `'unsafe-eval'`; if a page
breaks under it, fix the page, not the policy. What that means when you write markup:

* **No `on*=` attributes, no `style=` attributes, no executable inline `<script>` or `<style>`.** A page
  test (`tests/test_audit_p5_csp.py`) parses every rendered page kind and fails on any of them.
* **Handlers are `data-on-<event>="fn(args)"`** (`click`, `change`, `input`, `keydown`, `submit`, `error`),
  run by the delegated listener in `DELEGATE_SCRIPT` (part of the shared nav asset). `this` is the element
  that carries the attribute, `event` the event; the other arguments are literals (`'text'`, `12`, `true`,
  `false`, `null`, `this.value`). The text is parsed, not evaluated, and only `ab[A-Z]*`, `act`, `dry`,
  `stop_now`, `unitDelete` and `unitRedownload` can be called, so a name outside that set needs the
  `AB_ACTION_NAME` pattern widened on purpose. The function must be a top-level `function` declaration in a
  script the page loads (a `const` is not reachable by name). A `data-stop-click` attribute ends the walk up
  the ancestors at that element (it replaces `event.stopPropagation()`); `data-prevent-submit` cancels the
  browser's own submit before the handler runs (it replaces `...; return false`).
* **A width is a class**: `ab-w0`..`ab-w100` for a percentage bar, `ab-cw-*` for a column (see
  `_col_class`). Script may still set `el.style.width`; the policy allows CSSOM, not the attribute.
* **Per-request data is JSON**, never code: `_data_json` escapes `<`, `>` and `&`.
* `img-src` is `'self'` because covers come from `/cover?...`; the `data:` in the policy is not used by any
  page today.

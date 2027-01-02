# Published-book rebuild audit

Design, 2027-01-01. Owner approved idea #1 of the community pain scan
(`docs/community-pain-scan-2027-01-01.md`).

## Decision

A read-only report that checks every published book on disk can rebuild itself without
Audiobookshelf's database: m4b present and tagged, `cover.jpg` a real image, `metadata.json`
present, parseable and carrying the fields ABS needs. Counts per problem kind, the offending
books listed, nothing written.

## Why

Audiobookshelf keeps its library metadata in its own database. When that database is lost
(the "Mourn with me" thread: 2,157 tagged books gone), what comes back depends entirely on
what is on disk. Audiobind already writes the three self-describing artefacts; nothing
verifies them after the fact. One of the loudest community pains, smallest build.

## What it checks (per published unit from state)

1. `metadata.json` exists in the book's output folder.
2. It parses as a JSON object and carries: non-empty `title`, non-empty `authors` list,
   non-empty `asin`, a `chapters` list with at least one entry. `duration` is not required:
   Audiobookshelf rewrites `metadata.json` on its own scans and drops it (measured on the
   live library, 2027-01-02: 553 of 555 files had no `duration`).
3. `cover.jpg` exists and reads as an image with usable dimensions (reuse the cover-audit
   dimension reader; a missing or unreadable cover is one problem kind).
4. The `.m4b` exists and `probe_tags` reports a non-empty `title` and `artist` tag.

Problem kinds (fixed vocabulary, stable for --json and tests):
`metadata_missing`, `metadata_unreadable`, `metadata_incomplete`, `cover_missing`,
`cover_unreadable`, `m4b_missing`, `m4b_untagged`.

An output whose folder or file is gone is `m4b_missing` (drift owns the missing-output
report; this one just says the book cannot rebuild).

## Surfaces

- **CLI**: `audiobind library rebuild [--json]`, next to `library drift` and `library adopt`.
  Under `library` the preflight is skipped as today (read-only report).
- **API**: `GET /api/library/rebuild` returns the same JSON as `--json`. Read-only, any
  signed-in user, like the other library GETs.
- **Settings → Library**: a "Rebuild audit" section with a Check button that calls the route
  and lists the counts and the offending paths. Copy in plain English, no jargon.

## Boundaries

- Reads only; no repair action in this pass. A later pass can add "rewrite missing sidecars"
  behind an explicit click.
- Only books recorded in state; orphan folders on disk are drift's job.
- One `probe_tags` per book (ffprobe); no audio decoding, no hashing.

## Effort

One build pass: new module, CLI subcommand, one GET route, one Settings section, tests and
the page gate.

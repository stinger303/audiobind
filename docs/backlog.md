# Audiobind Backlog

Ideas folded in from a side-by-side test of **Listenarr** (grabber) and
**Chaptarr** (Readarr-fork library manager) installed on Tower
2026-11-08. Items are research, not commitments — pull them into a version
scope one at a time.

## Community pain scan — 2027-01-01

From the Reddit/GitHub review in docs/community-pain-scan-2027-01-01.md (1,674 posts,
700 Audiobookshelf enhancement issues). Ranked, none built yet:

1. **ABS rebuild audit** — is every published book self-describing on disk? (S)
2. **Duplicate and edition-twin report** over the output library. (S)
3. **Chapter plausibility audit and repair queue.** (M)
4. **Edition-twin series collision audit** — plain vs dramatized in one series folder. (S)
5. **Ebook companion pairing** — copy a matching epub beside the published m4b. (M)
6. **Local-index rescue for untagged packs** — identify CD01T01 / Libby rips by runtime. (L)

Rejected for now: ASR chapter detection, library-wide conform/rename tool. Already
covered: m4b merge, canonical layout, series gaps, cover audit CLI, drift CLI, wishlist
already-in-library guard.

## 0.21.0 — account-protection budgets (SHIPPED in 0.21.0-dev1)

1. **Snatch-slot / wedge budgeting** — SHIPPED in 0.21.0-dev1. The watcher
   budgets freeleech credits (`WEDGE_MAX_PER_CYCLE`, `WEDGE_MAX_PER_DAY`,
   `WEDGE_RESERVE`) from a ledger on the wishlist table, and holds a cycle at
   `WATCH_MAX_UNSATISFIED` unsatisfied snatches (progress or ratio below 1,
   read from one qBittorrent request). Fails closed when qBittorrent cannot be
   read. **Deliberately not built:** reading the site's live wedge count. There
   is no documented endpoint, and guessing one would bring back the site
   coupling the `TRACKER_*` work removed, so the reserve is a rolling floor on
   the ledger (`spent today >= per-day cap - reserve`), not a balance check.
   (No entry for this was in the backlog before the build; it is recorded here.)

## 0.20.0 candidates — noted 2026-11-15 (from a first install on a fresh box)

1. **Acquisition settings in the GUI** — lands 0.20.0. `TRACKER_URL`,
   `TRACKER_SEARCH_PATH`, `TRACKER_SEARCH_BODY`, `TRACKER_DOWNLOAD_PATH`,
   `TRACKER_COOKIE_NAME`, `TRACKER_SESSION`, `QBIT_URL`, `QBIT_USER` and
   `QBIT_PASS` are env-only, so Settings > Watcher tells the user to restart
   the container — the hardest configuration in the app is the only one that
   needs a container edit. Add them to `SETTING_KEYS`, applied live via
   `set_effective()` with no restart. The session cookie and the qBittorrent
   password are write-only: render "set"/unset plus Clear, never echo the
   value. Add a Test button that performs one search and reports the answer.

2. **Generic download client** — lands 0.20.0. The watcher only speaks
   qBittorrent's WebUI API (`/api/v2/auth/login`, `/api/v2/torrents/add`,
   `/api/v2/torrents/info`), so relabelling the setting "BitTorrent client"
   would lie to anyone running Transmission or Deluge. Add a client adapter
   seam (qBittorrent first, adapters after) rather than pretending the label
   is generic. The ingest folder already accepts any client's output — that
   stays the documented generic path.

## v0.13 candidates (from Chaptarr / Listenarr) — decided 2026-11-08

1. **Chapter preservation on M4B conversion** (Chaptarr) — SHIPPED in v0.13.0.
   Sources with embedded chapter tags keep them end-to-end (offset-accumulated
   across parts, titles preserved). Priority over Audible chapter data for
   single-part m4b/mp3 sources; Audnex wins for multi-part and other
   containers; per-file fallback unchanged.

2. **Narrator-aware metadata** (Chaptarr) — SHIPPED in v0.13.0 (scoped).
   The narrator tag and the metadata editor field already existed; what was
   missing was surfacing: the detail panel now shows "Narrated by …" and the
   editor's narrator box pre-fills from the match. The filing layout stays
   Author/Title, so there is no narrator naming token — not worth restructuring
   existing libraries for.

3. **Multi-edition as first-class data** (Chaptarr) — SHIPPED in v0.13.0
   (scoped). The top runners-up from the matching search are persisted per
   unit; the detail panel lists them as "Other editions seen" with one-click
   "Use this edition" ASIN pins (the existing lock flow). A full edition
   model with per-edition history remains out of scope.

4. **Named quality profiles** (both) — SHIPPED in v0.13.0. Settings page gains
   a Balanced / High / Source-match select that presets the auto-convert tier
   and bitrate floor client-side, flipping to Custom when those fields are
   edited. Container preference not included — output is always m4b.

5. **Metadata consensus before confidence scoring** (Chaptarr) — DEFERRED.
   No second audiobook-grade metadata provider exists; Open Library
   cross-checks would increase false review flags, not reduce them. Revisit
   if a second provider is added.

## Decisions 2026-11-09 (owner)

- **Item 1 (multi-region fallback): REJECTED** — owner saw the mockup, "don't like
  the multi-region at all". Move to explicitly-not-pulled.
- **Item 2 ("Why this match?"): APPROVED** — owner wants it live. Mockup
  `/opt/data/audiobind-designs/mock-2-why-this-match.html` is the acceptance bar
  (real scores rendered from the live matcher on The Power of Habit).
- **Item 3 (series shelf + gaps): APPROVED with revised placement** — two surfaces:
  (a) a new rail tab directly under Library (working title "Series"), and
  (b) a hook inside the book detail panel — a "See what you're missing" row that
  jumps into that book's series. Gap-detection behavior as described: the shelf
  reads the library's series/sequence data and asks Audible for the full series
  list, then shows owned vs missing with covers, runtimes and ASINs.
  Placement mockup `/opt/data/audiobind-designs/mock-3b-series-placement.html`
  APPROVED by owner 2026-11-09 ("looks great") — build cleared.

## Explicitly not pulled (owner decisions)

- **Multi-region Audible fallback search** (owner, 2026-11-09): rejected after
  seeing the mockup — not the direction he wants. Not revisiting without a new ask.
- **Grabber features** (indexers, download clients, monitoring): Audiobind is
  a ripper/converter, not a download manager — that's Listenarr/Chaptarr's
  job, already running alongside.
- **Discord notifications** (Listenarr): deferred by decision in v0.12.0.
- **PostgreSQL backend** (Chaptarr): overkill at our library scale.

## Candidate tooling (not a feature — decision logged)

- **Paper MCP** (paper.design/docs/mcp) — noted 2026-11-09. Design canvas whose
  files are HTML/CSS; an MCP server lets a coding tool read frames and turn them
  into code. NOT adopted for 0.15.x: the
  existing mockup loop (self-contained HTML built from real data in
  audiobind-designs, browser-rendered, owner approves pixels) is cheaper and
  proven, and the real UI is Python-embedded strings in web.py, which no design
  tool ports automatically. Reconsider for the next major UI redesign or any
  new project with a marketing/landing page. Setup path if adopted: Paper
  app on the owner's Windows laptop, plus a stdio MCP config for the container's
  build runner pointing at the desktop CLI.

## UX sequence (decided 2026-11-09, owner approved)

From the UX research digest (/opt/data/audiobind-designs/ux-research-2026-11.md).
Order fixed by owner: sequence below, then re-look at the remainder. Every step:
mockup -> owner pixel approval -> build -> verify -> banked deploy;
rollback = prior image tag on the host (kept outside the repo; it is host-specific); each feature one commit.

1. **Release "queue hygiene":** P2 auto-lock on human-confirmed fields (S) +
   P5/P6 table semantics kit (tabular-nums, em-dash cells, relative-time
   cutoffs, one labeled status dot per row) + anti-pattern fixes that ride
   along: visible kebab menu replaces hover-only row actions; minimum text
   sizes become a verification gate. Anti-patterns are acceptance criteria, not
   separate items.
2. **Release 2:** P3 per-field match/apply in review (M) — designed to live in
   the detail panel (no new modals).
3. **Release 3:** P1 persisted filter/sort URL state + P10 saved smart filters
   as rail items (M).
4. **Release 4 (re-evaluate):** P4 remap rules from corrections (L) — needs
   release 2's field-level correction records. Owner re-look happens after 3.
Remaining research patterns (P7 frozen header, P8 LQIP covers, P9 audit log,
P11 decimal sequencing, P12 raw-data escape hatch) revisit after release 3.

## Candidate direction: Amazon/ASIN + review UX — noted 2026-11-09

Owner asked for "pick an ASIN from Amazon as well as Audible" and general
improvements. Reality check first: Amazon has no free product API (PA-API
needs an Associates account with qualifying sales; scraping breaks constantly),
but Amazon audiobook listings usually carry the SAME ASIN as the Audible
edition, and the catalog stack already covers the gap for free. These are the
shaped versions of the idea:

1. **Multi-region Audible fallback search** — lands candidate v0.15.x. Today
   search and ASIN lookup use one effective region, so titles sold only in
   other stores (UK/DE/AU/CA editions, foreign-language editions) come back
   "no match". api.audible.com and Audnex both accept a marketplace/region
   param: on a miss, fan out to the other stores, badge each candidate row
   with its region, and pin across regions. Covers most of what "search
   Amazon" would give, with zero new dependencies.

2. **"Why this match?" score panel** — the owner reviews ambiguous matches
   personally; today the review shows candidates but not WHY one won. Show
   the score components per candidate: title similarity, author similarity,
   runtime delta vs source duration, series/sequence agreement. Turns gut-feel
   approval into informed approval.

3. **Not-on-Audible ASIN pinning** — the literal ask, shaped honestly: allow
   pinning an ASIN that has NO Audnex record (Amazon-only listing, withdrawn
   title). Take title/author from folder name + the manual metadata editor,
   reuse the existing Amazon image-URL fallback for cover, skip chapter
   lookup with a visible "no chapter data found" state instead of failing.

4. **Chapter timeline editor** — when Audnex chapters disagree with the
   source there is only an automatic fallback. A small editor in the detail
   panel (shift/merge/split boundaries, rename, apply-on-encode) fixes bad
   disc breaks by hand. Largest of the batch; scope it as its own version.

5. **Already-in-library guard at match time** — warn when the winning
   candidate's ASIN (or title+author after normalization) matches a book
   already published, before the encode wastes an hour on a duplicate rip.

6. **Delete undo / trash** — Delete is real rm today. A 5-minute undo window
   (or move-to-trash folder on the same share) would have saved the
   sibling-delete scare fixed in 0.14.4 from ever mattering.

7. **Review-queue keyboard flow** — j/k to move, 1..9 to pick a candidate,
   enter to approve. The owner hand-reviews matches; the queue is exactly the
   screen where keyboard speed compounds.

8. **ntfy completion notifications** — self-hosted push on book published /
   review waiting / failure. Discord was explicitly deferred by decision; ntfy
   is a separate, self-hosted channel and needs its own owner decision.

9. **Series shelf grouping** — optional shelf mode grouping published books by
   series with sequence badges, reading the series data the matcher already
   persists.

## Tracker acquisition pipeline + wishlist/discovery — planned 2026-11-10 (owner approved)

Phase plan agreed with owner. Trigger stays human (a tracker bookmark or a
wishlist click); everything after the trigger is automatic. Ratio safety is
the tracker's server-side "require freeleech" preference (owner configured 2026-11-10:
Require mode, size-above 1 MiB, auto-apply left empty) — never rely on
client-side freeleech application (Prowlarr regression history). Prowlarr is
deliberately NOT part of this: bookmarks RSS feeds qBittorrent natively, and
the wishlist watcher talks to the tracker's official API directly.

### Phase 1 — ingest plumbing (Audiobind v0.16 "ingest")

- New read-only watched root: mount `/mnt/user/cache_plex/torrents` :ro as
  `/ingest` (qBittorrent has no library mount and cannot write the media
  tree; converting in place from a read-only mount keeps seeding intact by
  construction). Env `INGEST_DIR`, off by default when unset.
- Daemon treats each direct child directory of /ingest as a candidate unit —
  same unit model and matcher as the library; publish to OUTPUT_ROOT as
  today. Never write to /ingest (it is :ro anyway).
- UI: ingest rows on the table page (torrent name, match confidence,
  convert/skip actions, source dir shown in the detail panel); unmatched
  ingest rows land on the needs-attention shelf. Statuses carry a distinct
  source marker so library rows and ingest rows never blur.
- Runtime controls per standing rule: pause/dry-run already gate the whole
  loop; no ingest-specific switch without an owner ask.
- Deploy includes container recreate with the new mount + template
  kept in step; owner approves the recreate.

### Phase 1 acceptance test (before trusting the chain)

Bookmark one audiobook -> freeleech auto-applies -> RSS -> qBittorrent auto-
download -> appears as ingest row -> converts -> published. Verify on the tracker
stats that zero download bytes counted (the require-freeleech feature is marked
in-development by the tracker itself; a blocked download is the expected failure
mode, a ratio hit is the bug).

### Phase 2 — discovery: search + recommendations (Audiobind)

1. **Search button** — queries the Audible catalog API we already use
   (multi-region per backlog item 1); results page with a "Add to wishlist" button
   that adds to the wishlist.
2. **Recommendations from the owned library** — local computation over
   persisted metadata (ASIN, authors, narrators, series, genres):
   more-by-this-author, same-narrator, same-genre. Candidates come from
   Audible catalog lookups, deduped against the library (already-in-library
   guard reused). Owner picks from suggestions; nothing auto-added.
3. **Series completion** — extends the series feature: "10 of 20 owned"
   shows the missing sequels individually or a "want them all" action; both
   add to the wishlist.

### Phase 3 — wishlist watcher (separate component, builds nothing fragile)

- Wishlist page in Audiobind: the "books to get" list, each row showing
  status (wanted / found on the tracker / bookmarked / downloaded+published).
- Watcher loop: for each wanted title, search the tracker's official API through the
  VPN (join `network: container:gluetun`, same netns pattern as
  qBittorrent/firefox — tracker sessions are IP-locked), auto-bookmark the best
  edition, and stop there: the Phase 1 conveyor (bookmark -> RSS ->
  download -> convert) does the rest. Research step first: confirm the tracker
  API supports bookmarking and what rate limits apply; if it does not,
  watcher degrades to a "found on the tracker — click to bookmark" list, still
  useful.
- A downloaded wishlist row resolves automatically when the book appears in
  the published library (ASIN match).

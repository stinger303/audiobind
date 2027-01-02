# Changelog

All notable changes to this project are documented here. This project follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

> Entries before 0.19.0-dev7 describe the acquisition client as a specific private tracker and
> name its settings by their current `TRACKER_*` names. The client was generalized then, and the
> older setting names remain accepted as deprecated aliases.

## [Unreleased]

- **0.26.19-dev14** — Rebuild audit no longer marks a book incomplete when `metadata.json` has no `duration`. Audiobookshelf drops that field on its own scans (553 of 555 files on the live library), which made the report flag nearly every book.
- **0.26.19-dev13** — Check that every published book could rebuild without Audiobookshelf's database: `audiobind library rebuild`, or **Check library files** in Settings → Library. It only reads.
- **0.26.19-dev12** — Retry a missing cover from the book window without reapplying the edition.
- Keep the active book field and its hint above the phone keyboard.
- **0.26.19-dev11** — Find settings across tabs by name or familiar words such as cookie and backup.
- When a filtered Library search finds nothing, search all books with the same words.

- **0.26.19-dev10** — Re-check failed matches after a scan. Review the titles first, follow progress,
  and see which books changed or still need a match. This check never converts files.

- Step through filtered Library books with Previous and Next, keeping your place after a decision.

- **Several books in one folder (0.26.19-dev9)** — a flat folder whose files make up several books
  (shared album or title tags, or file-name runs) is split into one book each, with no file moved.
  A Review folder that did not split by itself gets **Split into books…**, which previews the
  books and stores the split when confirmed.
- Compare editions before switching. See locked values and optionally fill missing metadata.
- Flag a complete change of authors beside the edition button and in the comparison.
- The book window asks before discarding unfinished Match edits.
- Book saves warn when another window changed the saved values. Reload them or keep your draft and save again.
- **Wishlist releases (0.26.19-dev7)** — Reject or unblock individual releases per book.
  Re-queue remembers rejections, including downloads held for a pinned edition runtime mismatch.

- **Delete recovery (0.26.19-dev6)** — Restore deleted source and converted files from
  Settings → Trash for seven days by default. Choose 0–90 days for new deletes. Zero keeps
  immediate permanent deletion. Restore refuses occupied destinations.

- **Restoring backups (0.26.19-dev5)** — Settings can validate and stage a snapshot for the next
  start. Cancel within seven days before restart. Audiobind saves the previous database first
  and reports the outcome in Settings.

- **Backups** in Settings → Library saves and verifies daily state snapshots, keeps the newest seven
  by default, and shows the last result. Choose **Snapshot now** to make a manual copy.

- **Needs your review** shows every book in each group, including groups with more than 12 books.
- The library keeps your scroll position after Convert and Delete, in the list's own scroll area.
- A book's other volumes in the same series no longer count as a rival for the match margin, so a clean in-series match no longer parks at Medium for review.
- Convert, Choose the exact Audible edition, Use this edition and Remove from library close the book's panel at once instead of keeping it on screen until the work finishes.

## [0.26.18] - 2026-12-31

**Discover books by author or narrator, an optional second tracker source, and a wide batch of matching, download and safety fixes.**

### Discover books by author or narrator

- A **From your library** dropdown above the Discover search form lists every author and narrator in
  your library, each with its book count, most books first. Picking one shows all their books at once.
- The search form has a **Narrator** box, and a search with no title (an author, a narrator, or both)
  is a browse: that person's books oldest first, up to five catalog pages, only rows that really
  credit them, and only editions in your library's language.
- The search job, the API and the page URL all carry the narrator (`?title=&author=&narrator=`).
- Each result row shows the book's two broadest genres after the ASIN, with the full genre list on hover.

### A second tracker source

- Settings > Watcher now offers an optional second source, off by default, with an origin-bound API
  key and a one-search connection test. Automatic searches and downloads are unchanged.

### Matching

- Audio tags shaped "Book Title - Author" now match on the author's name alone, and co-author lists
  compare per name, so a right book is no longer held at Low confidence over its author string. A
  "Title: Series, Book N" title tag is read as a second title reading.
- A numbered series folder keeps its position and is compared with the catalog's.
- A single installment is never matched as the complete audiobook.
- A download pin moves only to another edition of the same work, rechecked against its record.

### Downloads, conversions and delete safety

- A torrent added during a scan waits for completion before it is converted, and an unfinished
  torrent stays deferred after its wishlist row is removed or re-queued.
- A replacement's download name never pairs with the copy it replaces, and a Replace approval is
  bound to the destination identities it was given for, so a same-size, same-mtime swap is not replaced.
- A pause or shutdown saved mid-cycle stops the next tracker download before it is sent; a Stop that
  kills ffmpeg stays recorded on its attempt through a Resume.
- An output is verified against its measured audio, never a missing reading; a ready row is decided
  only when every requested format is on disk; a cover is fetched once per attempt and a stale cover
  is retired on replace.
- The whole .torrent is parsed before handoff, an add with no hash to confirm is uncertain, a
  malformed client listing raises an error instead of reading as empty, and unsatisfied snatches are
  counted across every category.
- Start-up cleanup deletes only attempt directories Audiobind provably created; recovery restores
  every verified backup before quarantining the rest.

### Settings and API hardening

- Each download-client password and the reset secret are bound to the saved container address, and
  secret bindings are computed inside the settings write's own transaction.
- An unhandled public path answers 404, never the library page; icon dispatch uses the auth check's
  normalized path.
- A delete is confirmed only by JSON true, and a metadata save with missing, unknown-only or
  non-text fields is refused.
- A queued ASIN choice is held until its pin is saved, and a library search past 32 words is
  refused with a message instead of an SQLite error.
- A wizard's loopback save and client verdict apply only to the settings it tested; Save and test
  saves only its own tile plus the settings the test needs.

### Interface and setup fixes

- The ASIN box shows the saved pin and names the last matched edition when it differs; Convert is
  off while a pasted ASIN is unapplied, and a book with no Audible entry is told it needs an ASIN.
- A re-check banner names the book's actual hold reason; a cut-down hold note names the download
  client, the files that stay and Re-queue; a full credit window says when the next credit frees up.
- The Watcher header reads the Watching tile's hold; an idle poll while paused keeps Scan and
  Re-match all disabled; dry-run books count as planned, not converted.
- The setup guide offers Finish tracker setup until the wishlist exists; the session Test says when
  the session could not be checked.
- A downloaded row whose book failed to convert says so and links to the book; opening a book reads
  its own wishlist job and reuses the series shelf per revision; the synopsis is measured again when
  Overview is shown.
- The Discover book dialog stacks cover over title on phones; the first-run mount table says `:ro`
  protects the source but Delete can still remove the converted copy.

## [0.26.17] - 2026-12-27

**Safer credential handling, faster pages, and stricter matching and library checks.**

### Safer credential handling

- `/api/abs/test` is owner-only, so an API credential can no longer turn it into an internal-network probe.
- Hardcover and Audiobookshelf token clients no longer pick up a proxy from the environment, and the
  Audiobookshelf token is bound to its saved address.
- Audiobookshelf response bodies are capped at 2 MiB, and an Audiobookshelf address carrying a login,
  query or fragment is refused.
- The catalogue index download takes only https and skips prereleases, and an interrupted index
  installation is finished from its journal.

### Faster pages

- Static assets (CSS and JS) are recognised before the credentials read, so every asset request no
  longer takes the shared database lock.
- Cover thumbnails scale at most two at a time, niced, and the thumbnail cache prunes once per 100.
- `GET /api/discover/search` runs in the bounded search-job pool instead of a free thread.

### Matching and library correctness

- Series positions are compared only when both sides state one, a series walk cut short by a failed
  page counts as incomplete, and a pick Audnex contradicts is held at LOW when no corroborated rival
  takes its place.
- A grouped unit's own part folders are resolved and weighed, and conflicting ASINs are held.
- A book whose disc or entry cannot be listed, or whose parts skip a number, is held.
- Authors can be recovered from library paths.
- A queued "Use this ASIN" choice is saved on the request thread, and an abandoned owner pin keeps its
  hold across the embedded-tag retry.
- Ingest groups part folders within each download only, and a lone named part set guesses from its
  part stem rather than its wrapper.
- A legacy delete refuses a folder holding another unit's audio.
- Conversions exit on the recorded outcome rather than the match tier, and ffprobe output is trusted
  only from exit 0.
- A mistyped boolean or AUTO_CONVERT value is rejected at startup, an unreadable library root fails
  the scan instead of reporting an empty library, and formula-leading text cells in audit.csv are
  neutralised.
- The IP updater requires an explicit Success from dynamicSeedbox.php and rounds its wait up to whole
  minutes.
- A series cache refresh commits in one transaction, and catalog_seen expires on read so a fresher
  series listing wins.

### Small UI fixes

- An open window makes the page behind it inert, and row action menu items show the accent focus ring.
- Signing in returns to the page the user was sent from.
- A manual action that lands on the waiting list names the place in line.
- The Audiobookshelf "could not reach" message names the VPN only when a tunnel is in this namespace.

## [0.26.16] - 2026-12-23

### A pre-order is coming soon, not missing

Once a series listing knows a volume's release date, an unowned, unmarked numbered volume that is not
out yet sits under **Coming soon** instead of counting as missing. The series card shows how many are
on their way (`2 coming`) and when they arrive (`Coming soon: #7 14 Jan 2027 · #9 3 Mar 2027`), the
missing panel lists them with their release date and without **Add to wishlist**, and Discover's book
window says when a volume releases instead of offering to request it. They are counted separately, so
a complete series is not told it is missing a book that does not exist yet. Cached listings from
before this release keep behaving as they did until they refresh; an explicit ASIN lookup is never
blocked.

### Covers load at the size they are shown

The Series and Library pages downloaded the full cover file - up to a megabyte each, 132 MB for one
Series page - for tiles 30 to 45 px wide. `/cover` now accepts a width (`w=96`, `w=192`, `w=400`),
makes the downscaled JPEG with ffmpeg once, caches it in the config folder and serves it with an ETag;
an unknown width or a failed scale serves the original exactly as before. Series and Discover tiles
ask for 96 px, the book window for 192, library tiles for 400, and the Series page is under 1 MB.

### The owner's past decisions become a release check

`python3 -m tests.matchbench replay --db <copy of the state DB>` takes every unit that has an
`asin_override`, runs it through the current matcher offline against the frozen catalog (the pin is
not given to the matcher), and prints only the decisions that moved: `wrong_auto` (it would now
convert a different ASIN unseen), `ambiguous` (it would hold or review) and `unknown` (the frozen
cache cannot answer). It exits 1 only on `wrong_auto`. Test tooling only: the matcher, the gate and
the baseline are unchanged. See `docs/match-testing.md`.

### Conversion and publication

- Publisher and ASIN are written as MP4 atoms and the m4b tags are verified before publication.
- Parts merge in ordinal order, keep non-Latin letters in grouping keys and volume numbers in
  multipart title guesses, and normalise same-codec parts whose sample rate or channels differ; every
  ID3 chapter is in the ordered table of contents.
- Only audio demuxers are allowed on source media, so a playlist - or a file that is really an ffconcat
  script - cannot open audio outside the library root.
- Stop is honoured through conversion and publication, and an obsolete Stop handler can no longer pause
  over a newer Resume.
- Preflight rejects nested library and output roots; `MAX_RUNTIME_DELTA` must be a finite fraction in
  `(0, 1]`; the startup writability probe is safe; a CLI scan or convert restores saved settings and run
  controls first.
- A publication quarantine can be released from the book's Files tab, with a confirmation.
- Removing a watch-folder book whose converted copy goes with it says DELETE PERMANENTLY, and the
  delete confirmation is bound to the revision and file list the dialog showed.
- Credential forms are submitted as POST, so a password can no longer land in a URL; a saved client
  URL no longer drops its own login when an `@` appears in the path.
- An impossibly large page number no longer crashes the library; a manual action finds its book
  without walking the whole library; idle library searches refresh without losing what was typed.

### Wishlist and the tracker

- An incomplete wishlist torrent waits for completion before being handed on; a download the client
  refused is held for review once its credit was spent; a handoff whose info hash cannot be tracked is
  held as a review error instead of sitting as "downloading" for ever; torrents gone from the client
  are marked as errors; unfinished download pins stay retryable.
- Each credit spent in a cycle counts toward the daily cap and reserve, uncertain spends are counted,
  and ambiguous handoffs wait for an explicit Retry.
- A torrent tagged Abridged, Summary or Box Set no longer passes the wrong-product gate; a torrent
  whose series field names another volume is rejected; malformed answer lists from the tracker and
  from qBittorrent are rejected instead of trusted; the preview is re-checked before a download; the
  tracker session is bound to the origin it was saved for.

### Setup, guide and smaller fixes

- The Audiobookshelf connection test reports success only for a real library list, so a reverse
  proxy's login page is no longer "Connected, but no libraries".
- Edition wording: editions are chosen and kept; "locked" stays for metadata field locks.
- The Done screen shows the connection test results; the guide keeps edits made while its tracker Save
  or Reset is pending; Re-download says a watcher is needed and links Settings > Watcher; the wishlist
  shows cycle progress and outcome.
- The guide documents all four book-window tabs and sends edition decisions to Match; book recovery
  advice names the buttons on the screen; a narrator hold explains itself as a narrator/edition
  question.
- Published covers revalidate (ETag and 304) instead of a 24 h copy, so a reconversion shows its new
  art immediately.
- The navigation script declares `AB_DOWN` on every page; the Settings Account fragment is owner-only;
  metadata and its locks save in one transaction under the book's claim; a tracker preset reset
  behaves like a Save; a change before the library page's first poll is pending, not the baseline.

## [0.26.15] - 2026-12-20

### Deluge 2.2 says which version it is

The download client connection test and the watcher now ask Deluge 2.2 for its version
with the method it actually has (`daemon.get_version`); before, Save and test stopped at
"Deluge refused daemon.info: Unknown method". Deluge versions that only offer
`daemon.info` still work.

## [0.26.14] - 2026-12-19

### Read a book before you ask for it

Clicking a title or a cover in Discover books opens a window with the book's summary, its authors,
narrator, series and sequence, runtime, year, publisher and genres, plus **Add to wishlist** (or a
note that you already own it). It is fetched when you open it, so a page load asks for nothing, and
Escape, Close or a click outside returns you to the result you came from.

Books the catalogue was seen for before this build have no description stored; their window says so
instead of showing an empty panel, and the next search fills it in.

### Series covers stop leaving holes

Every cover tile is drawn on a placeholder - a neutral surface with the title's initials - so an
image that is still loading, or one that does not exist, is no longer the page background. The
Series page also starts loading covers about a screenful before they scroll into view, so fast
scrolling meets images already on their way.

A cover that is not on disk no longer holds the page: the request answers immediately, the
placeholder shows, and the missing cover is downloaded on the app's one background worker, so the
next visit has it. Before, those requests went to the catalogue while you waited - 32 of the 216
covers on a real library were doing exactly that.

### A finished download no longer waits for the timer

When a torrent reaches 100% the watcher asks for the next scan immediately, instead of the book
sitting in the ingest folder until the 30-minute interval came round. Only the transition asks:
a torrent that is already complete on a later cycle requests nothing, so there is no scan storm,
and a request during a pass leaves exactly one more pending. A watcher dry run changes no scan
behaviour.

A plain request no longer clears a pending Re-match all: the force flag is now OR-ed, so a
download finishing between the click and the daemon reading it cannot quietly downgrade the
re-audit to an ordinary pass.

### The two scan buttons say what they do

The plain button is now **Scan for new books** - it re-reads the folders and audits books that
have no verdict yet, and does not re-audit converted ones. **Re-match all...** keeps its confirm
dialog and stays the deliberate, slow re-audit of every book. While a pass runs the button shows
its counter (`Scanning 3 / 13...`) instead of an open-ended "Scanning...", and when a pass ends a
toast reports how long it took and what it found, e.g. "Scan finished in 12 s - 2 new books".

### Discover books by category

Discover books has a row of category chips above the search box: Sci-Fi, Fantasy, Mystery,
Thriller, Romance, Horror, Non-fiction and Kids & Teens. Tapping one lists catalogue books in
that category. The filter reads the catalogue's own genre names, not a keyword guess, so a book
counts as Sci-Fi because Audible files it under Science Fiction - never because the phrase
appears in its description. A category runs through the same bounded search job as a typed
query (one catalogue request, the same politeness cap, a repeat tap joins the run already going),
books you own or already want are left out, and Previous/Next and Retry keep the category.

Genres are carried from the catalogue onto the page row for this; before, they were parsed and
dropped.

### "Run a cycle now" is now "Download wishlist"

The Watcher's button says what it does, and the same button now sits in the top bar of Discover
books and the Wishlist, so a cycle can be started from the page you are already on. It posts the
same action as Settings, is disabled while a cycle runs or the watcher is paused, and its tooltip
says one cycle still obeys your download caps and pacing.

### Library controls line up

The Preview library conversions switch no longer sits about eleven pixels above Scan for changes
and Re-match all: its help note made that flex box taller, and the row was centring it. The row
now aligns to the top, so all three controls share a baseline, and the note still hangs below.

### Smaller fixes

A layout move across devices now inventories the source folder and the promoted copy before it removes the source: if a file landed in it after the copy finished, the move is rolled back with a log line instead of deleting the file. A source folder whose entries all have their counterpart in the copy is still removed as before.

Saving settings commits the whole batch in one transaction, so a page load or status poll cannot read half a save - a new tracker address paired with the old session. A rejected batch no longer leaves part of itself stored.

### Audit fixes

A read-only audit of the app produced 30 findings; 29 of them are fixed in this build (the
thirtieth, requiring owner proof before the first account exists, was declined by the owner).
The suite went from 4,015 to 4,333 tests.

### Nothing gets deleted before its replacement exists

`Re-download` used to delete the converted file first and rely on a second browser request to
queue a new one: closing the tab left no book and no job. It is now one server-side request that
writes the durable replacement job and deletes nothing. The current copy keeps playing until the
swap is confirmed, and then the old file is kept as a `.bak-` copy. The row says what state the
replacement is in.

### The switches mean what they say

`dry_run` and `watcher_dry_run` require an explicit JSON boolean; a missing value no longer
toggles (a replayed POST could turn real downloads back on) and `"false"` no longer reads as
true. Pause, resume and both switches are saved before they are applied, under one lock, so a
failed write can no longer leave the running mode different from the stored one.

### Account and request handling

Credential changes carry the version they were verified against and return 409 when it moved, so
a delayed request cannot overwrite a newer password reset. CSRF compares one complete browser
origin (scheme, host, effective port). `Transfer-Encoding`, repeated `Content-Length` and
malformed lengths are rejected before any handler runs. Owner-specific responses are
`private, no-store`; covers are no longer publicly cacheable.

### Scoped API credentials

Named credentials with `read` or `write` scope, PBKDF2-hashed, shown once, revocable
immediately, 20 max, with a Settings panel. The documented password-as-bearer flow still works
and logs a deprecation warning (one per client per ten minutes).

### Page loading

Styles and scripts are served as fingerprinted `/assets/` URLs with immutable caching and are
compressed once per build, so ~138 KB of CSS and JS no longer rides inside every page. The
Content-Security-Policy now enforces `script-src 'self'` with no inline handlers, styles or
scripts. The library page selects, searches, sorts and limits in SQLite instead of reading every
row in Python, and reads locks, pins, overrides and replacement jobs only for the visible books.
Book details are fetched when a book is opened rather than shipped for up to 400 hidden panels;
Settings sends the panel that was asked for; Discover returns its shell and runs the search on a
coalesced worker; the status poll waits for the previous answer, pauses while hidden and backs
off; the delete warning is built when Delete is opened, not on every render.

### Small screens and honest states

The delete dialog is capped to the viewport with a scrolling warning and wrapping actions.
Removing a wishlist row that carries a custom search title or a failure record asks first. The
library pages through every book with Previous/Next, URL-backed filters and a series filter built
from the whole set. A page that has stopped hearing from Audiobind says so after three failed
polls and offers Retry. Wishlist rows reflow at phone widths with 44 px targets, the heading
carries a total and per-status counts with a real empty state, and the search-title editor shows
its 300-character limit, checks length before sending and returns focus.

## [0.26.13] - 2026-12-13

### The health light means something again

A container installed with the template's `--cap-drop=ALL` showed red while the application ran fine. The
probe ran as root, and a root without `DAC_OVERRIDE` cannot open the `0600` state database, so the check
reported a failure that was not there. Both the image and the compose file now run the check as the app
user, which owns the database. Nothing was loosened: no capability added, no file permission changed.

### Your sites, as files — with one built in

**The last step of the setup guide can fill the tracker fields for you.** A definition is a small JSON
file holding one site's tracker address, search path, request body and category names — never your
session value, VIP status, proxy or addresses. Audiobind ships one for MyAnonamouse, so a fresh install
offers **Fill from MyAnonamouse** with nothing to place first.

**Your own definitions sit beside it.** Put a file in `tracker-definitions` inside the config folder and
it is offered in the same list; if it has the same name as a shipped one, yours is used and the page says
so — that is how you correct a stale endpoint without rebuilding the image. A file that cannot be read,
or that carries a personal field, is named with its reason and never hides the others.

Nothing is applied until you press a button, a button never appears when it would overwrite something you
already saved, and the fill goes through the same checks the single preset file already used.

## [0.26.12] - 2026-12-13

**A fresh install now leads you somewhere.** The empty Library page is a short checklist — your
library folder, your output folder, the first scan — and each red row names the Unraid field that
fixes it, so **Scan now** appears only once both folders are ready. One click from that page opens
the setup guide, which begins with a new **Your folders** step that checks the same two folders
before asking how books arrive.

**"Ingest" is the watch folder in every sentence a person reads** — the guide, the settings, the
status messages, the container log and the Unraid template's fields — and a new install mounts it at
/watch. The old /ingest path still works, so an installed container keeps running unchanged. The
one-time setup code is gone: the first account is a username and a password. The guide's buttons
now give up after 20 seconds and say what happened, instead of sitting on "saving..." for ever.

### Sign-in

- **The one-time setup code is gone.** Creating the first account no longer asks for a code, the
  container log no longer prints one, and the setup page is just a username and a password. Nothing
  replaces it. A container that still has `AUDIOBIND_SETUP_CODE` set simply ignores it, and an old
  `setup_code` row in the database is left alone and never read.
- **What that means:** the setup page is open to the first peer that reaches a fresh install, so
  create the account before you expose the UI outside your LAN. The page disappears once the account
  exists. An install that already has its account is not affected.

### Set up downloading

- **The folder checks show their path.** Each tick reads as a name, the folder and the verdict, so a
  ready library and a ready output folder are values you can see, not a sentence you have to parse.
- **"Ingest" is now the watch folder**, everywhere a person reads a word: the guide, the settings, the
  status messages, the container log and the Unraid template's fields. The `INGEST_DIR` variable is
  unchanged, so no installed container has to be reconfigured.
- **Step 3 no longer warns about a session you do not have.** With no tracker configured it says there is
  nothing to compare yet, and the advice about pinning the address appears only once a tracker is set.
- **Step 2 warns before letting a client with no login through**, instead of failing at the last step for
  a reason that reads as the tracker's fault. It warns once, then continues if you press again.

- **Step 4 offers your tracker preset.** If a preset file is in the appdata folder, the guide names it and
  fills the tracker fields from it on request, so you paste only your session cookie. A file that would
  replace a value you already saved is reported instead of applied, and nothing is ever applied by
  loading the page.
- **The watch folder is mounted at /watch on a new install.** The old /ingest path still works, so a
  container that already maps it there keeps running unchanged; nothing has to be re-mapped.
- **The guide's buttons no longer hang.** Every request in the guide gives up after 20 seconds and says
  so, the button that started it is disabled until it answers, and a timeout, a network error and an
  HTTP error each get their own plain sentence. Before this, a request that never answered left the row
  reading "saving..." for ever. The same fix covers the "Fetch books too?" card's dismiss.

### First run

- **A fresh install now says what is wrong, and what to do about it.** The empty Library page is a
  short checklist instead of two buttons that did nothing at that point: your library folder, your
  output folder, and the first scan. A red row carries the exact Unraid click path to the field that
  fixes it, and **Scan now** appears only once both folders are ready.
- **The setup guide is one click from a fresh install**, through **Set up downloading** on that page,
  and it opens on a new **Your folders** step that checks the same two folders before asking how books
  arrive. The guide's first bubble reads **Start**, not "0".
- The Library page no longer repeats itself: while the checklist shows, the red settings strip and
  the grey "set up downloading in Settings" line are gone, since the checklist says both better.
- The output-folder check is remembered for a minute instead of writing a test file on every page
  load, and pressing **Check** on Settings > Library now updates what the empty page shows straight
  away.
- Following **Back to the Library** from the guide keeps the checklist (a status filter no longer hides
  it on a library with no books).

## [0.26.11] - 2026-12-12

**You can now pick the edition, and Audiobind stops handing you the abridged one.** Audible publishes
an abridgement as a separate series listing — The Camel Club and The Camel Club (abridged) are two
listings, sequence 4 being 11.6 h in the first and 6.0 h in the second — so a series card showed a
phantom abridged title, and adding a book asked no question at all about which version you wanted.

A series card is now one card per series: a trailing "(abridged)", "(unabridged)" or "[abridged]" is
stripped when listings are grouped, and the existing ranking still prefers the fuller edition for each
sequence number. An edition you own that is a cut-down reading is marked "abridged copy" on its tile,
so owning the wrong version is visible instead of silent.

Each series card carries a three-way control — Unabridged (default), Abridged, Any — saved with the
existing per-series overrides and honoured per sequence number. When the preference is Unabridged, the
wishlist and add path refuses an ASIN whose edition is the short one and names the full edition's ASIN
instead of a bare verdict.

Short is decided by runtime, relative to the longest entry at that number, never by the label alone:
the complete World War Z edition carries an abridged label itself, and Divine Justice is titled
identically in both versions (358 min against 693).

## [0.26.10] - 2026-12-11

**A read-only audit of 15 findings is fixed.** Three of them were the kind that make the page lie:
the delete confirmation said "what was kept, and why" and the reload wiped it half a second later
(F04/F05); "wait for the book to move" threw and reloaded immediately, so it never waited (F03); and
the delete modal's Cancel went on deleting the book (F15). Also fixed: the state DB is created 0600
instead of world-readable while it holds the tracker cookie and client passwords (F02); the
Audiobookshelf URL and token saved in Settings are now actually used, which is what the tile always
claimed (F01); a refused or unreachable re-download keeps the delete outcome and says what happened
(F11); the setup code needs 8–64 characters (F08); every open library tab no longer polls
`/api/state` twice, every 2 s and every 5 s (F12); a library page no longer resolves the output path
of every converted book to render 400 rows (F13); and a non-JSON refusal reads "Audiobind is busy"
instead of "check the container is running" (F14).

Kept as designed: the username cookie survives sign-out when "Keep me signed in" was ticked
(F09 — documented and covered by a test), and `/config` stays readable over SMB (F02, second half).

**Also in this release: the UI is noticeably quicker — one connection instead of one per request, and
compressed pages (PERF-HTTP11).** The web server answered HTTP/1.0 with `Connection: close`, so every page,
every cover and every poll opened a fresh connection — a series page alone asked for 201 of them, and a
browser only allows six at a time, so a tab click waited behind the cover fetches. It now speaks HTTP/1.1 and
reuses the connection: the same page-load takes 6 connections. Text pages are gzipped (the series page goes
from 171 KB to 26 KB, the units list from 45 KB to 2.3 KB); covers, torrents and anything over 5 MB are
never compressed. Server render time was never the problem — a page renders in 8-11 ms.

**A torrent you snatched before is downloaded again instead of dead-ending (0.26.10-dev13,
WATCHER-RE-SNATCH).** When the only match on the tracker was one your account had snatched before and your
download client no longer has it, the row ended NOT FOUND — "only match(es) already snatched but not in
qBittorrent" — and Retry could not help. It is downloaded again now. If the book is already in your library
nothing is downloaded, and the credit budget still applies.

**Discover search reads a series in order, and one click wants the whole series (0.26.10-dev12,
DIS-COVER-SERIES).** A search for a series came back in Audible's relevance order — #1 of one sub-series,
then #2 of another, then #21 of the first — and each book had to be wishlisted one at a time. Results are
now grouped per series listing, in reading order, with a header that says how many you already own and a
button that puts every missing book of that group on your wishlist in one action (books you own or already
want are left out; nothing downloads from that button, and the wishlist budget still gates every download).

Audible splits these sagas into separate listings — a search for one series returned four of them, each
numbering from 1 — so a "part" in the series name decides the group's place, and a one-book part still gets
its own section instead of being buried. A search shows up to 50 results, the catalog's own page size.

**An owned cover in a series card opens that book in your library (0.26.10-dev11, AB-SERIES-TILE-LINK).**
The covers in a series card were inert: you could see the book you own and clicking it did nothing. Each
one is now a link that lands on the Library with that row scrolled into view and lit up for a moment, then
opened as a book window — including when a status filter or the search box would have hidden the row, which
is cleared first. A tile for a book you "have this" without a rip, and a missing tile, stay inert.

**A download is never adopted as the abridged edition (0.26.10-dev10, AB-EDITION-GUARD).** A wishlist
download whose rip turned out to be the abridged reading was re-pinned onto the abridged product and
published: its shorter length fit that edition, and nothing asked what kind of edition it was. The pin
now stays on the book that was requested and the row is held with a note naming both editions, both
lengths and the file's, ending "Delete the file and Retry to fetch the full reading".

Abridgement is decided by **length**, not by Audible's `format_type`: the abridged and full readings of a
book are titled identically (measured: both "Divine Justice", 5.97h and 11.55h), the search never
requests that field, and the one edition that must keep resolving — *World War Z: The Complete Edition* —
is labelled `abridged` in Audible's own data. An edition at least as long as the pin is never refused, so
that resolve is unchanged. The label is still read when a source supplies it, and the note says which
signal fired, so it never claims a label that is not there.

**A book you converted anyway no longer says it was not converted (0.26.10-dev9, AB-STALE-NOTE).** A
book graded LOW (its length disagrees with the catalog, its folder holds several books, and so on)
carries a note ending "graded LOW, not converted automatically". After **Convert anyway** the book was
converted, but its row kept that note word for word. It now ends "graded LOW, converted because you
asked", and every other reason in the note is still shown. A book that was not converted, including
one where Convert anyway failed, was held or hit an output collision, keeps the note it had.

**Five fixes from the 2026-12-07 audit (0.26.10-dev7, AUDIT-TOP5).**

- *The library page no longer re-reads the whole library for every book it lists.* Books without
  a saved list of their source files used to cost two full walks of the library each, on every
  render, and the page re-renders itself whenever anything changes. A page now reads the library
  once. Deleting a book still checks the folder fresh, exactly as before.
- *A conversion stopped by a restart no longer leaves its scratch folder behind.* `docker stop`
  now stops the running ffmpeg and lets the conversion clean up before exiting, instead of being
  ignored until docker kills the app. Scratch folders left by a hard kill (out of memory, power
  cut) are removed the next time Audiobind starts; one still in use by a running conversion, in
  this container or a command-line run beside it, is never touched.
- *Audiobookshelf is asked to scan once the new book is actually in its folder.* The request used
  to go out mid-swap, while the old files had been moved aside and the new ones were not yet in
  place, and it held up other publications while it waited for ABS to answer.
- *The Audiobookshelf API token is never sent to another server.* If ABS, or a proxy in front of
  it, redirects to a different address, Audiobind now refuses to follow and reports "Audiobookshelf
  answered 302." instead of passing the token on. Redirects within the same address still work.
- *Running behind a reverse proxy without `TRUSTED_PROXY` is now visible.* Every visitor then
  shares the proxy's sign-in lockout, so five wrong passwords from anyone lock everyone out. The
  log now says so once per proxy address, naming `TRUSTED_PROXY` and `TRUSTED_PROXY_IPS`, and the
  "doesn't answer to" page mentions both settings for anyone reaching Audiobind through a proxy.

**A finished download is not "missing" until the scan has actually looked (0.26.10-dev8,
WAITING-NOT-MISSING).** The watcher adopts a complete torrent only when a book exists for it, which is
right - but it ran before ingest had seen the files, so every download that finished between two
30-minute scans was parked as *not found* with "delete that torrent and press Retry" (live
2026-12-07: Private Dublin). A complete torrent whose folder is still in the ingest folder and was
never dismissed is now *downloaded - the next scan converts them*. Only a dismissed or missing folder
keeps the delete-the-torrent note.

**A Recheck that starts an encode says so at once (0.26.10-dev8, CONVERTING-IS-VISIBLE).** The row
sat on *Review* until the file was published, so a Recheck looked like it did nothing for the whole
encode. The page now marks the encoding book's row *Converting* from the same `/api/state` poll that
drives the Now-encoding card. It is read, never written: a stored mirror would survive a crash and
claim the book was still encoding.

**A book with no measured length no longer takes the whole page down (0.26.10-dev7,
NO-HOURS-NO-CRASH).** Two ingests that were interrupted mid-audit had no match and therefore no
hours; the book window formatted `{hr:.2f}` on that `None` and every request to the library returned
500 - the app was unreachable until the row was fixed. A row whose length is unknown now says
*length not measured yet*.

**An automatic reload no longer throws you back to the top of the page (0.26.10-dev6,
KEEP-YOUR-PLACE).** Two live complaints, one cause: the page reloads itself when a scan or the
background series refresh moves the revision, and every reload started at the top. "Show the 1
missing" landed on the right panel and left a few seconds later; Add to wishlist jumped the reader to
the top mid-list. The reload now saves the scroll position and any open panel, and puts both back;
it also refuses to fire at all while a book window is open or a box has focus. The one script every
page loads (`NAV_SCRIPT`) carries it, so the library, series and discover pages all behave the same.

**The author's series annotation is not part of the author (0.26.10-dev5, AB-AUTHOR-ANNOTATION).**
The watcher sends `"Michael J. Sullivan (Riyria Chronicles)"` so the tracker can separate series; the
catalogue answers `"Michael J. Sullivan"`. Whole-string similarity scored a perfect author 0.667,
which alone held a certain match (ASIN pinned, exact title, same narrator, 11.88 h vs 11.89 h,
unabridged) at MEDIUM - the reason *The Rose and the Thorn* had to be converted by hand. A trailing
parenthetical is now dropped on both sides before comparing.

**A dramatization that hides behind a plain name is caught by its narrator line (0.26.10-dev4,
AB-GA-ADOPT).** The tracker lists *The Rose and the Thorn* twice under one identical name - one
"Narrated by: GraphicAudio" (9 h 28 m, Dramatization/Full Cast), one "Narrated by: Tim Gerard
Reynolds" (11 h 53 m, Unabridged). Every gate passed both, because the name is the same. The
narrator line is now read with the same adaptation vocabulary, so a plain row refuses the
dramatization and takes the plain reading. A row that asks for the dramatization still gets it.

**The edition a download's own folder names is read before it is adopted (0.26.10-dev4,
AB-GA-ADOPT).** 0.26.10-dev3 taught the search that `[GA]` means GraphicAudio, but a torrent can hide
it: *The Rose and the Thorn* is published under that plain name and unpacks to
`02 The Rose and the Thorn [GA]`. After the adoption guard refused it, deleting the torrent and
pressing Retry would have fetched the same dramatization again. Adoption now reads the download's own
folder name (and the name recorded on the row) and refuses an adaptation the wishlist title does not
ask for, saying so: *no plain reading is on offer for this search*. A row that does ask for the
dramatization still adopts it.

**A complete torrent with no book behind it is not a download (0.26.10-dev3, AB-GA-ADOPT).** Adoption
read only qBittorrent's progress, so a book the owner had deleted (its ingest folder dismissed while
the torrent kept seeding) was reported *downloaded* on the next search: nothing was fetched, no book
appeared, and every later cycle adopted the same torrent again. A complete adoption now needs a book
Audiobind still holds for that download's folder name; when there is none the row is parked as
*not found* with the remedy in its note (*delete that torrent, then press Retry*). A download still in
flight, and a client that reports no name, behave exactly as before.

**"[GA]" is a GraphicAudio production, and no longer looks like the plain reading (0.26.10-dev3,
AB-GA-ADOPT).** The scene's abbreviation was not in the adaptation vocabulary, so *The Rose and the
Thorn [GA]* passed every gate as the ordinary edition - and because that torrent was still seeding,
the watcher **adopted** it and marked the row *downloaded* while nothing was fetched and no book
entered the library. Bracketed `[GA]` / `(GA)` now reads as *a GraphicAudio production*; a bare "GA"
still does not (two letters of ordinary prose, never a marker on their own). A row for the plain
reading now refuses the dramatization by name instead of adopting it.

**The tracker will not fetch an abridged reading (0.26.10-dev2, WISHLIST-UNABRIDGED).** A search
result whose name says *Abridged* was already refused, but a stated runtime was only weighed when the
TITLE fell short of the bar - so a well-titled abridged rip won at the strongest rank with its own
length printed and ignored. `tracker.select_candidate` now weighs the runtime the tracker states on
EVERY candidate: outside `max_runtime_delta` of the row's own hours is another edition and is
rejected, named both numbers. A name that says *Unabridged* now outranks a silent one, and silence is
never held against a release - most rips say nothing. What no search can see is a rip that neither
says nor states its length: that one is still caught after the download by the length check, which
holds the book for a decision.

**One encode, one line (0.26.10-dev1, AB-DOUBLE-STATUS).** A scan encodes eligible books inline, so while one
was encoding the page showed the same book twice: the *Now encoding* card at 74.8% and the amber scan line at
*Encoding End Game - 76%…*. They disagreed because the status poll returned on the scanning branch before it
refreshed the card, so the card held the percent the page was built with while the scan line kept counting.
`tick()` now refreshes the card from `/api/state` first, scan or not (the bar, percent, title and speed/ETA move
out into `abQBar`), and `abScanUI` keeps to the pass counter while the card names the book (`running`). One
book, one progress figure; the scan line answers "where is the pass", the card answers "what is encoding".

## [0.26.9] - 2026-12-06

**The duplicate-delete toast tells the truth (0.26.9-dev2, AB-CLAIM-RACE-PROD-2).** The library page's delete
modal (`abModalConfirm`) built its message from `source_removed`, `source_kept` and `output`. The duplicate answer
from 0.26.9-dev1 carries none of them, so a second click toasted "Removed from Audiobind. There was no source to
remove. There was no converted copy to remove." The modal now handles the duplicate first: `already: "deleting"`
toasts *This book is already being deleted in another tab.* and `already: "gone"` toasts *This book was already
deleted.* The button is re-enabled with its label restored, and the page reloads as an ordinary delete does. Also
restores two lines in `web.py` whose spacing 0.26.9-dev1 changed for no reason (`ingest_row = ...`, `planned = ...`).

**A duplicate delete succeeds instead of erroring (0.26.9-dev1, AB-CLAIM-RACE-PROD).** `/api/unit` sends a
delete's response while the book's writer claim is still open and releases the `begin_delete` claim only after
the response is on the wire. So a second delete of the same book sent straight after the first was answered
`409 this book is already being deleted` if it arrived while the first was unwinding, or `404 That book is no
longer here` if it arrived after. Both requests asked for the same thing, and the book is gone. Now: the in-flight
case answers `200 {"ok": true, "already": "deleting"}`, recognised by the new `control.DELETE_IN_FLIGHT`, which
`begin_delete` returns with the same wording as before. A delete of a book that is not in the database answers
`200 {"ok": true, "already": "gone"}`, both at the first read and at the re-read under the publication lock. A
duplicate has no side effect of its own: nothing is moved, removed or logged, and the first request still reports
the real outcome. **Unchanged:** an encoding, queued or auditing book is still refused with 409 and the same
wording. Every non-delete action keeps its 404 *no longer here*. An ordinary delete keeps its body shape and gains
no `already` key. The claim release, the writer lock and the `ExitStack` order are untouched. **Behaviour change:**
a client that read a delete's 404 as "already gone" now gets 200 with `already: "gone"`.

## [0.26.8] - 2026-12-05

**A Test of a cookie that is not saved records nothing (0.26.8-dev5, AB-SESSION-PROOF-3).** Every Test used to
store its outcome whatever cookie it sent, so a typed cookie the tracker rejected turned the card to *rejected*
while the saved cookie was fine, and a typed cookie that worked turned it to *signed in* though the saved one was
never exercised. `wizard.test_tracker` now compares the typed value with the effective `tracker_session`, byte for
byte (whitespace counts), in the same call and storing nothing. A different value is an unsaved cookie: the Test
sends it and answers `unsaved: true` (passed or failed) but skips `record_session_outcome`, so the stored verdict
cannot move. A blank field or the identical value is the saved cookie and records `ok` / `rejected` as before. The
message says *That cookie works, but it is not the one saved - press Save to use it*, or, on a failure, adds that
the cookie is not the one saved so the app's session is unaffected. **Behaviour change:** with no saved cookie at
all, a typed one is also "not the saved one" (`unsaved` is now true, nothing is recorded). The tile, Connection
row and heading are untouched; `matching.py` is untouched.

**The cookie fingerprint is gone; the proof stays (0.26.8-dev4, AB-SESSION-PROOF-2).** The stored fingerprint added
in dev3 could disagree with the cookie in use right after a passing Test on the saved cookie, so the card read *this
cookie works, but it is not the one saved* for a cookie that was. Deleted: `watcher.session_fingerprint`, the
`session_fp` write, the `session` argument of `record_session_outcome`, the `unsaved` session state and its tile and
Connection sentences, and `verdict_earned_on_new_value`. A stored verdict is `ok` or `rejected` again; a leftover
`session_fp` on an old record is ignored and gone at the next write. *Works, but not saved* is now answered inside
the Test request: `wizard.test_tracker` returns `unsaved` (a typed cookie that passed and differs from the saved one;
nothing stored) and Settings shows it in the Test's feedback line only. The post-Test card redraw and the
save-forgets-only-on-change rule are unchanged. **Behaviour change:** Test-then-Save of a different cookie now
forgets the verdict (card: not checked yet) instead of keeping it. This supersedes part (2) of dev3 below.
`matching.py` is untouched.

**A passing Test survives Save, and the card shows it (0.26.8-dev3, AB-SESSION-PROOF).** Settings > Watcher said
*Signed in* under Test while the Session block stayed *Needs a look*. (1) **Save no longer erases a proof it did not
invalidate:** a save or reset forgets the stored session verdict only when a tracker setting's *effective* value
changed (`watcher.tracker_values_changed`, before and after the write), and keeps a verdict earned on exactly the
cookie being saved; the backoff reset is unchanged. A different cookie, a reset that changes the value, and Clear
still return it to unknown. (2) **A Test proves the value it tested:** the outcome now carries a salted 64-bit
fingerprint of that cookie (never the value or its length), forgotten with the verdict. A pass on a cookie that is
not the saved one is amber, *this cookie works, but it is not the one saved - press Save to use it*; no
fingerprint (a real cycle, an older database) reads as before; a rejection is always a rejection. The settings-page
Test now records its outcome. (3) **The card redraws when a Test returns:** `GET /api/watcher` carries
`session_card`; after Test (and Test tracker) the Session tile, its heading and the Connection row are redrawn in
place, on a pass and on a failure. A real search records its verdict as before; `matching.py` is untouched.

**The right entry for a series number, and honest owned counts (0.26.8-dev2, AB-SERIES-SLOT).** The Series tab named
a dramatised part as the missing *Light Bringer* and showed *owned 2 of 2* beside *1 MISSING*. (1) **Fullest entry:**
at one number the shelf keeps the entry you own, else the greatest runtime, else `format_type` unabridged, else the
earlier arrival (`series.prefer_entry`); it used to keep whichever arrived first. (2) **A part is not a book:** a
title with an `N of M` mark, Dramatized Adaptation, Full Cast, Graphic Audio, Audio Drama or Radio Drama goes to the
not-numbered entries and is never counted missing; "Abridged" is deliberately not a signal and `format_type` is never
a filter. (3) **Owned counts entries:** for a card with a known listing, `owned` is the distinct numbers you hold,
the set "missing" is computed against; the row count is kept as `books` and still decides which series get a card.
(4) **The index vetoes, never votes:** with Enhanced matching on, a missing slot more than 5% away from every index
recording at that series position is *uncertain* (out of the want list and Want all, a quiet line under the card);
an ASIN among the work's recordings is *confirmed*; no position or no runtime says nothing. Read through
`catalog_index.lookup`, memoised, never the network. Nothing is auto-wishlisted; `matching.py` is untouched.

**A local recording index as evidence (0.26.8-dev1, AB-INDEX-RETRIEVAL).** The matcher asks Audible's search box
for one recording and sometimes the answer is not in the 10-25 rows that come back. With **Enhanced matching** on
(Settings > Library, `INDEX_ENABLED`, **off by default**) Audiobind reads a community, CC0 recording index (the
`meta.sqlite.gz` of Kodestar/audiosilo-meta: about 570 MB to download, 2.2 GB unpacked, rebuilt daily) from disk and,
for a book the ordinary match did not settle, stores up to 5 candidates on the detail as `match.index_candidates`
and shows **one line** in the Match tab: the best candidate, its length, its narrator(s) and the word *unverified*.
(1) **Fetch:** the newest asset is found through the index's own releases API (or `INDEX_URL`, a releases list or the
`.gz` itself), downloaded to a `.part`, **sha256-verified before anything else**, unpacked to a `.tmp` and renamed in;
one previous *compressed* copy is kept for rollback; an asset over 2 GB is refused with one log line. It checks at most
once per `INDEX_MAX_AGE_DAYS` (1-30, default 1), only between scans, and never while a book is converting or the
manual queue is not empty. **Update index now** does one refresh with visible progress and the same rules.
(2) **Lookup:** the file is opened read-only behind a lock; four rungs, stopping at the first that yields candidates:
embedded ASIN/ISBN, title + author, title, series + position. A recording is the **pair** `(work_id, recording_id)`
(the id alone is a narrator/year slug shared across works), and `runtime_min` is **minutes**, never compared with
seconds or the chapters' milliseconds. (3) **Unavailable, not an error:** a missing, unreadable, corrupt or
wrong-schema file means no candidates and one log line, remembered for a while; the owner never sees an exception.
**It cannot change a grade, confidence, action, note, output path or queue state.** It is asked only for a unit the
matcher did not resolve confidently (never one publishing at HIGH, never a pinned one), after the action is chosen,
and its result is written to one new detail key that nothing reads but the Match tab. With the setting off nothing is
downloaded, no file or folder is created, and the line never appears. A test pins the detail of a review-at-LOW unit
byte for byte, index on and off. Match bench: GATE PASS, 0 decision changes.

## [0.26.7] - 2026-12-04

**The file's narrator is evidence (0.26.7-dev33, AB-NARRATOR-MATCH).** Three books were published at HIGH as a
same-title recording that was not the owner's (*Silverfin*, *Homer - Odyssey*, *Alive in a Dead World*). The app
already read the narrator from a "(Read by X)" name and listed every candidate's narrators, and it compared
neither. (1) **Evidence:** the file side is `unit.narrator_guess`. Only when that is empty, and only for a
searched unit about to publish at HIGH whose pick lists a narrator, the pipeline makes **one** `probe_tags` call
on the first file (through the source-root check, cached by path for the life of the process). It accepts the
`narrator` tag, or a `composer` / `comment` that says "read by" / "narrated by", and never a bare composer or
artist. (2) **Comparison:** casefold, strip diacritics, drop "read by", split on `;` `&` `,` " and ", drop
punctuation; two names agree on surname and first initial. "Full Cast", "Various" and the like name nobody.
(3) **Disagreement blocks HIGH:** the unit is held at LOW with the note *"this file is read by X, and B0… is read
by Y. Is this the right recording?"* and `detail.match.narrator_conflict` = `{file, source, asin, catalog}`.
**Convert anyway** still works. (4) **Agreement only breaks ties:** among recordings of the same work, the one read
by the file's narrator is ranked first, but only when it already clears every gate the first-ranked one clears
(title floor, knockoff, edition/volume/collection, production, language, author, runtime). Its score is not
touched; the note names both narrators. (5) **Absence changes nothing:** a file that names no narrator, or a pick
that lists none, gets the same decision, confidence, note and detail as dev32. A test asserts the dev32 detail
byte for byte. Owner pins and download pins are never checked. Match bench: GATE PASS, 0 decision changes.

**The wishlist says what the book's unit says (0.26.7-dev31, AB-WISHLIST-HELD).** A **downloaded** row said
"downloaded - waiting for the converted book" for ever in three live cases: its book was `held`, its book was in
`review`, or its book converted under another ASIN after a re-pin (*World War Z* `B002V8DH36`, converted as
`B00BIKAVHS`: the re-pin changed both pairing keys, ASIN and title, at once). (1) When a row becomes **downloaded**
the download's on-disk name (the first path part under qBittorrent's save folder, from the same request that reads
progress) is stored on it, in a new `wishlist.download_name` column; other clients record none. (2) `resolve_library`
pairs a **downloaded** row in this order: library unit by ASIN; the unit `ingest:<name>` (or every unit under
`ingest:<name>/`) - a key a re-pin never changes; `held`/`review` unit by ASIN; library unit by title and first
author; `held`/`review` unit by them. (3) A unit in the library takes the row off as before; a `held` unit puts
"held - needs your decision" and the unit's own note on the row, a `review` unit "in review - needs your decision";
any other state leaves the row untouched. No wishlist status was added and `WISHLIST_TRANSITIONS` is unchanged. Rows
in other statuses, and a downloaded row with no name and no held/review book (every row from before this version
that is not waiting on you), pair exactly as before. `resolve_library` stays network-free.

**A series book is matched when its catalog title is not the folder's title (0.26.7-dev30, AB-MATCH-L23).**
`Mark Arrows/12 Miles Below/Book 1 - The Frozen Realm` is listed as "12 Miles Below" (title 0.20), so the title floor
threw it out and the wrong book *The Frozen River* was picked. The 0.60 title floor is now the publish gate for title
evidence only: a candidate under it - or one ranked below an above-floor pick the folder contradicts (another
language, an author under 0.85, another catalog series or position) - is published when its catalog series name,
its catalog position, its author and its language all agree with the folder at once (`Author/Series/Book N -
Title`). Runtime is checked last and only vetoes (`max_runtime_delta`); it never promotes. No single signal promotes,
and an author inferred from the series does not count. A promoted match is always graded LOW and carries the note
"published on series evidence ... catalog series 'X' Book N matches your folder, author, language, runtime". On the
LibraForge benchmark (3,612 books, frozen candidate pool): exact listings 2,789 -> 2,914, wrong book 108 -> 91,
nothing chosen 288 -> 178, no correct book lost, published HIGH unchanged (2,076, 3 wrong). The same 128 decisions
come out with every runtime nudged 2-6%. No threshold and no RUNTIME-RANK code changed.

**A runtime nobody has no longer vetoes a book that has its author and title (0.26.7-dev29, RUNTIME-UNKNOWN).**
Live, rung 1 sent `Missing James Patterson` and the right torrent was in the list, yet the decision was `None`:
dev28's alias rule refused it because the torrent lists no runtime (the tracker's search has no runtime field, so
`Torrent.hours` is 0.0 for most results - an alias match was permanently impossible) and because the row's own 6.5 h
was not evidence (the catalogue has no runtime for it; the book runs 18:43). (1) A wishlist row records where its
`hours` came from, `hours_source`: `catalog` (a search result or series listing), `user` (a number the API caller
typed) or `unknown`. Rows that existed before are `unknown`; the watcher asks the catalogue about such a row before
searching it and marks it `catalog` only when the catalogue gives the same runtime (within 1%). The wishlist row's
runtime line and the API say which. (2) A runtime that is unknown on either side - the torrent lists none, or the
row's hours are not `catalog`/`user` - is no evidence: it cannot pass a gate and it cannot fail one. An alias is
then decided on the exact author plus the title when the alias segment itself scores `TITLE_MATCH`, and is recorded
`medium` with `runtime unknown - check the edition`. A title below the bar is still not lifted by an unknown
runtime (that needs a known one to corroborate). (3) A runtime known on both sides and outside `max_runtime_delta`
still refuses, is not adopted, and the note names both numbers. (4) A medium pick never borrows the alias's 1.00:
the note gives the alias score, the whole name's own score and the segment, it is ranked on the name's own score,
and it sorts below a title that stands alone and below one with a runtime. No threshold (`TITLE_MATCH`,
`TITLE_FLOOR`, `RUNTIME_DELTA`) changed. A fixture that gave a row `hours` with no source now says `catalog`,
and the dev28 tests that pinned "an unknown runtime is a near miss" pin the new contract instead.

**The author is searched inside the text, and a title that hides behind "aka" must corroborate (0.26.7-dev28, SEARCH-AUTHOR-ALIAS).**
Live, the wishlist row `Missing` (James Patterson) sent `tor[text]=Missing` with `tor[author]=James Patterson` and the
tracker, which does not AND its fields, returned other people's "Missing"; the wanted torrent, `Missing aka Private
Sydney` by Kathryn Fox and James Patterson, was not in the list. (1) Rung 1 is now the text `<title> <author>` with
the author still in `tor[author]`; rung 2 (title only) and rung 3 (author + first three title words) are unchanged,
except that a short title's rung 3 is no longer sent (it was rung 2 again with the author field set). A row with no
author sends exactly what it did. (2) `tracker.title_match` scores the wishlist title against the whole torrent name
and against each alternate title in it (`aka`, `a.k.a.`, `a.k.a`, `also known as`, a bracketed `(formerly ...)`)
and keeps the best; `title_score` is its score. (3) A title that clears the bar only through such a segment is
accepted only when the author matches exactly and the row's runtime is known and the torrent's is within
`max_runtime_delta`; otherwise it is a recorded near miss naming the alias and what is missing, never a download or
an adoption. This is stricter than dev27, which took either half of an `aka` name on the title alone. (4) The match
bench lists every moved baseline row (old pick -> new pick) and prints the count of new wrong picks. No threshold
(`TITLE_MATCH`, `TITLE_FLOOR`, `RUNTIME_DELTA`) changed.

**One refused query no longer ends the watcher cycle, and the query text is cleaned first (0.26.7-dev27, QUERY-SAFE).**
A manual cycle searched one row and stopped: for `Light Bringer (1 of 3) [Dramatized Adaptation]` the tracker answered
HTTP 200 with `Your search is only <stopword>. This is not supported.`, which became a `TrackerError` with a 60 s
backoff, so the nine rows behind it were never searched. (1) That answer - recognised only when the error body names
the search - is now `TrackerQueryRefused`: no backoff, that rung is a miss, the next rung and the next row go on, and
the row is counted as `refused` in the cycle summary (watcher page and log line) with the tracker's reason in its note.
A 401/403, a route change, a backoff, an unreachable tracker and any other bad answer abort exactly as before.
(2) `query_ladder` builds every rung from `tracker.query_title`: bracketed or parenthesised tags, a leading or
trailing edition marker (`Unabridged`, `Dramatized Adaptation`, `Special Edition`...) and digits-only words are
dropped (a title that is only a number, such as `1984`, is kept); a text that is only stopwords is never sent, and a
title the cleaning left under two real words is searched only with its author. A title with nothing to remove is
unchanged, so a plain title's rungs are byte-identical. (3) A title with no usable query sends no request and records
a miss ("no usable query"). Known cost: a title that ends in a number (`Fahrenheit 451`) is now searched without it,
with its author; the acceptance rule still compares the full title. No setting, no threshold and no timer changed.

**A parked wishlist row tries again by itself (0.26.7-dev26, AUTO-RETRY).** A row that missed three searches was
parked as `not_found` and never looked at again, because the watcher reads `wanted` rows only: one night's cycles
read `0 searched` while 11 rows sat parked for nine hours. Each cycle, before it reads the due list, the watcher
now puts a `not_found` or `error` row whose `checked_at` is older than `AUTO_RETRY_S` (24 h, one constant, no
setting) back to `wanted` with `misses = 0` and the note `auto-retry (checked again after 24h)`. At most
`AUTO_RETRY_MAX` (5) rows move per cycle, oldest check first; the cycle summary counts them (`auto_retried`, shown
on the watcher page and in the cycle log line) and each row logs one INFO line. A dry-run cycle reports
`would_auto_retry` and writes nothing; a row that changed between the read and the write
(`wishlist_set_status(..., expect=...)`) and any `downloading`, `downloaded` or `in_library` row is left alone.
The search ladder, the acceptance rule, `MISS_LIMIT` and the tracker client are unchanged. Note: an `error` row
left by an uncertain download handoff ("review before retrying: a freeleech credit may have been spent") is
re-queued like any other; the wedge budget still bounds what a re-search can spend.

**The watcher asks up to three questions per row, and a runtime-corroborated title is accepted (0.26.7-dev25, SEARCH-STRATEGY).**
(1) A wishlist row now carries the catalogue's author for its ASIN on every add path, and a repair fills rows
stored without one (an author is never invented; an outage leaves the row as it was). (2) One query per row ended
a row for the cycle on a single miss. `tracker.query_ladder` builds up to three: the search title and first
author (as before); the title alone with no author key; the first author and the first three title words. The
first one `select_candidate` accepts wins, a query repeating an earlier one is skipped (no author: two; a title
of three words or fewer: no third), every query goes through the same limiter and backoff, and a `TrackerError` on
any of them surfaces exactly as before. A row that misses on all of them stays `wanted` with one note naming the
queries. (3) A title scoring 0.78-0.89 is accepted only when the row has an author that the torrent credits at 0.90,
the torrent's runtime is known and within `max_runtime_delta` of the row's, and it then passes `wrong_product`, the
audio check and the membership check; the note names the evidence. `TITLE_MATCH`, `AUTHOR_MATCH` and the runtime
tolerance are unchanged and 0.90 is still sufficient alone. The tracker's search answer has no documented runtime
field, so `Torrent.hours` is read from `runtime` / `duration` / `playtime` / `length` when present and is unknown
otherwise (unknown never corroborates). Nine existing tests that scripted exactly one tracker answer per missed row
now script the second query's answer too; `test_wishlist` stopped calling the real catalogue.

**A torrent the account already snatched now satisfies its wishlist row (0.26.7-dev24, ADOPT-SNATCHED).**
The watcher skipped any tracker result flagged as snatched and, when that left nothing, wrote
`not found on the tracker: only match(es) already snatched (1) - skipped` and left the row `wanted` —
although the book was complete in qBittorrent and in ingest (live, 2026-12-01: *The Butcher's
Masquerade*, "I re-downloaded my wishlist but they still say wanted"). `select_candidate` gained
`adopt_snatched=False`; the watcher passes it as `True`. When no un-snatched candidate is left, the best
snatched one that cleared every existing gate (title ≥ 0.90, author, audio, not another product, not an
unavailable membership tier) is returned with `torrent.snatched` set, and the watcher **adds nothing**:
it reads the `.torrent` through the ordinary download endpoint (no freeleech parameter, no credit) only
to learn its info hash, then asks the client. Complete → the row becomes `downloaded` with that hash;
below the download threshold → `downloading` with that hash; a hash the client does not know → the normal
not-found note, no hash invented. One log line per row (`... already downloaded - adopted its existing
hash`), an `adopted` / `would_adopt` count in every cycle summary, the cycle log line and the Watcher
status line. A dry run records a note and downloads nothing. A wrong product or a title below 0.90 is
never adopted, rows already `downloading`/`downloaded` are not searched or touched, and there is no new
setting, status or threshold. Also aligns `pyproject.toml` with `__init__.py`: the dev23 bump had left
the two files disagreeing (`tests/test_version.py` failed).

**Dead queue rows retire, and a bare folder with an exact title converts (0.26.7-dev23, QUEUE-RECONCILE).**
Ten rows were waiting for a human; six of them described source folders that no longer exist. A scan now
compares every non-converted unit with its source: a unit whose library source is gone, and for which no
output was written, becomes `gone` — a recoverable status that keeps the row, its reason and its history,
drops out of the review/held queue, and returns to its previous status if the source reappears. Two
consecutive scans must agree before a row is retired, and a running job or a written output blocks it.
`ingest:` rows are excluded on purpose: their sources are transient downloads. Separately, a **library**
folder that names the exact catalogue title, whose runtime is inside tolerance, with exactly one
candidate above the title floor and an author supplied by the catalogue, now grades HIGH and converts
instead of parking in Review at LOW. The old rule still holds everywhere else: a runtime conflict, a
series-inferred author, a second candidate above the floor, a foreign edition, a collection, an
`ingest:` source and a single-file unit all stay LOW. Matching scores, the title floor, the language rule
and every threshold are unchanged.

**The container-token strip also runs on ingest names (0.26.7-dev22, TITLE-FMT-2).**
TITLE-FMT stripped a trailing `m4b`-style token only from library names, but the owner's World War Z
book is an ingest unit, whose `World War Z m4b` kept the token (`clean_torrent_name` does not remove
it). `strip_format_token` now runs once at the end of `_guess` for both paths, so an ingest folder
`World War Z m4b` at 12.21 h matches the 12.15 h Complete Edition. `clean_torrent_name`, author
parsing (`alt_author_guess` / `alt_title_guess`), the title floor, the runtime ranking and every
threshold are unchanged.

**A container token on a folder name no longer ends up in the title (0.26.7-dev21, TITLE-FMT).**
A library folder named `World War Z m4b` was searched as "World War Z m4b", which kept the
deployed matcher on the 5.98 h plain recording instead of the 12.15 h Complete Edition. The title
read from a library folder or file name now drops a trailing `m4b m4a mp3 aac flac ogg opus wav
aiff alac` (bare, bracketed or parenthesised, or dot-attached). Only the last word goes, and only
when something is left. Ingest names, author parsing, the title floor, the runtime ranking and
every threshold are unchanged.

**Catalogue title heads can clear the title floor (FLOOR-EDITION).**
A whole folder title that scores at least 0.85 against the head before a colon or spaced dash
can admit the candidate. With World War Z (12.21 h), the live plain-title query now selects
the 12.15 h Complete Edition (B00BIKAVHS, LOW) instead of the 5.98 h B002V8DH36 (LOW).
The Complete Edition's floor score rose from 0.512 to 1.000. The floor cutoff is still 0.60,
and the grade and runtime rules are unchanged. On the full frozen bench, correct picks
rose from 133 to 135, and the real corpus had zero wrong would-be publications on both trees.
The live source replay already found the Complete Edition via embedded tags on both trees
when unpinned. The saved download pin still holds on runtime.

**Candidates are ranked on runtime agreement, not on title alone (0.26.7-dev19, RUNTIME-RANK).**
A candidate whose runtime is further from your files than the wrong-edition tolerance now ranks
below a genuine title match whose runtime is not: its title clears the title floor, its author
match is no worse, and it is no translation of an English listing. Runtime separates sibling
recordings; it never stands in for a title. When the search lists no runtime, up to five
candidates' runtimes are read from the product detail (memoised, so a warm cache costs nothing;
nothing at all when your files' length is unknown). Grades do not move: the runtime gate still
reads the search's runtime for the pick. When the files' length decided the order, the match panel
says so in one line ("ranked first on length: 10:05 matches your 10:00 files ...").

Measured on World War Z (Max Brooks, files 12.21 h), live catalogue, 2026-12-01: **no change** —
before and after both pick B002V8DH36 (5.98 h, LOW, margin 0.113); after costs one extra Audnex
request. Two reasons, both in docs/known-issues.md: the live search does list runtimes today, and
the 12.15 h Complete Edition's title floor score is 0.512, under 0.60, so ranking it first would
have the unchanged floor gate reject the whole match. On the match bench: The Sentinel moves from
wrong to right (owner label 059333972X), Private Moscow from one wrong pick to another (still LOW),
no regressions. `matchbench refresh` can reach the network again (41 Audnex answers frozen).

**Queued conversions wait their turn instead of being refused (QUEUE-DEPTH).** With two manual
actions already running, a third Convert, Retry, Re-check or Choose the exact Audible edition used to
fail with "another action is already running - try again when it finishes", because there was no
waiting list at all. Now it is accepted (`{"ok": true, "queued": true, "position": N}`) and starts on
its own when a slot frees, first come, first served. One drainer thread starts them; concurrency
still defaults to 2, so a CPU-only box never runs more encodes at once than before. The list holds
100 books by default; past that the refusal names the size and where to raise it.
A waiting book keeps every protection a running one has: a second request for it gets the same
per-book refusal, it cannot be deleted while it waits, and a delete or audit claim always wins over
its start.

Both limits are on Settings > Library > Scanning: **Books converting at once** (1-6, default 2) and
**Waiting list size** (0-500, default 100). They apply the moment you save - raising the first starts
waiting books at once, lowering it starts nothing new until the running ones are under it - and
`MANUAL_WORKERS` is now only the startup default. A value outside the range is pulled back in, and
the save says which value was stored instead of doing it silently.

The waiting list is visible: the queue strip on the library page gives each waiting book a row
saying where it stands ("Waiting to convert · 2 ahead", "next in line" for the first). A started
action that is still checking its book reads "Getting ready to convert" instead of "Waiting". The
state endpoint carries `waiting` (unit, action, 1-based position) and `manual_limits`, and the
page's change signature includes the waiting list, so the page reloads when the order moves and
not only when the counts change.

**Audiobookshelf is told the moment a book is published.**

Settings > Library now has a fourth tile for Audiobookshelf: its address and an API token, with a
Test button that names the libraries it found. Once both are saved, every publish asks ABS to scan,
so a new file appears at once instead of waiting for its schedule. The token is a secret: it is
never written into a page, and the box only ever says whether one is set.

It is optional and best-effort. With no address and no token nothing changes, ABS being down or
refusing the token never fails a conversion, and every failure is a sentence in the log rather than
an exception in the pipeline.

**Re-download replaces the book.** The button in the book window deletes the book's files through
the same audited delete path as Delete (the modal names them first) and then puts the book back on
the download queue for a fresh copy. A book with no ASIN gets a disabled button and the reason,
instead of a search that cannot run.

**One dry-run control.** The duplicate pill in the page header is gone.

**A failed Audiobookshelf test says what to try.** Audiobind shares the VPN container's
network namespace, whose firewall blocks the LAN: a service on this same NAS is reachable at
`http://172.17.0.1:<port>`, not its LAN address. The tile's hint carries that example and the
failure message names it, instead of leaving you to guess at addresses.

**Replace and convert, for a file Audiobind cannot prove it wrote.** A book whose output path
already holds an m4b is refused rather than overwritten when the row records neither a size nor a file
manifest - the guard that stops Audiobind destroying a file it did not make. That refusal was a dead end
for the 100-book library carried over from older versions, two rows of which record nothing. The book
window now offers **Replace and convert** on exactly those rows: the existing files are renamed beside
themselves (`.bak-<stamp>`, never deleted up front), the collision is judged again, and a fresh encode
runs. If a new file lands the backups stay for you to remove; if nothing lands they are renamed back
under their own names, so a book is never left with only a backup. The staging happens in the pipeline,
where the destinations are actually known - a review row records no output path.

**Replace and convert never moves your file first.** Two earlier attempts renamed the blocking file
aside before encoding and put it back if the encode failed - which is fine until the process is killed
rather than failing: the VPN guard recreates Gluetun, this container shares its netns, and the encode
stops with the book sitting under a `.bak-` name. The approval no longer touches the filesystem. It
clears the ownership refusal and lets publication do what it already does safely - back the old file
up to `.bak-<stamp>` and swap the new one in under a sealed, recoverable plan. A quarantined folder is
never approved away.

**Replace and convert actually replaces.** The flag reached the audit and the conversion function but
not the call between them, so the action staged nothing and reported the same collision - the failure
looked identical to the bug it was meant to fix. Every hop is now covered by a test that reads the CALL,
not just the signatures.

**A button that says "queued" now says what happened.** Retry now, Convert anyway and Re-check
answer immediately and do their work on a background thread, so a refusal that lands two seconds later
used to vanish: the button said "queued", the page reloaded after 700ms, and the book was simply back in
review with no stated reason. The page now waits for that book's state to actually move, says what
happened - "review - Output collision: ..." - and reloads only then. Bounded at 15 seconds, and a daemon
that cannot be reached still reloads rather than hanging.

**A book waiting on a decision opens on the decision.** A book in review or held now opens its
window on **Match** instead of Overview - it is in that state because its match needs you, and the
evidence is the answer to "why is this here". The Match tab is red for those books, with a dot after
the label, so the reason for the flag is visible in the tab strip. A converted or ready book still
opens on Overview.

**Every error now ends with something to do.** The daemon-down failure is one sentence that says
to check the container and reload, used by every button that can hit it. Handler messages that named
a state and stopped there now name the next step: a book that is missing says to reload, a session
that ended says to sign in, an ASIN that will not parse says to copy one from the Audible page. The
rule is enforced by `tests/test_error_remedies.py`, which requires every served error to be either
actionable or explicitly listed as an internal protocol refusal.

**`docs/known-issues.md`.** The traps this work hit are written down with the rule that
stops a repeat: the VPN firewall and the docker-bridge address, setting validators above the
settings table, the five places a new setting must be registered, the two files a version
bump touches, and why the modal carries re-download intent on the button rather than a
global. `tests/test_docs_links.py` keeps it linked from the README and its links real.


**A book whose match looks wrong can be downloaded again.**

**Re-download**, in the book window next to the other actions, puts the book back on the download
queue so the watcher searches the tracker for a fresh copy. Nothing in your library is touched: the
new copy arrives as its own source folder and the file you already have stays until you delete it.
A book with no ASIN is refused with the reason, because there is nothing to search for yet. A book
already on the wishlist is re-queued rather than duplicated.

**One dry-run control, not two.** The header carried a compact dry-run pill twenty pixels above the
labelled "Preview library conversions" switch that does the same thing. The pill is gone; the named
switch with its explanation stays with the other controls.


**A failed conversion says why, where you are already looking.**

The advice told people to "Open View conversion error" to see what happened, and no screen ever
showed it: the message was recorded in `units.note` and only surfaced inside the Match tab's
evidence list. A failed or stopped book now opens with **What Audiobind recorded** at the top of
Overview, the message in monospace so a path reads as a path, and a line saying Retry now runs it
again. The advice names that instead of a view that does not exist.


### The library reads better, and a book opens on what the book is

**Bigger type throughout.** 129 of the app's 190 font-size declarations sat at 11-12.5px, below the
range that dashboard and interaction-heavy UI guidance recommends (12-20px, with a 14-20px body).
Every size moved up about 11%: body 13.5 to 15px, labels 11 to 12px, table cells 11.5 to 12.5px.
Reading text (the book synopsis) is 16.5px over 1.65 in a 64-character column.

**Five covers across, on every view.** The grid used auto-fill with a 150px floor, so a 1600px
window put eight across and truncated titles. It is five at a desktop width now, stepping to four
and three as the window narrows, and a wider window grows the covers instead of adding a column.

**The book window opens on the Overview, not the match.** Overview answers "what is this book?" with
the catalogue summary and description; Match is its own tab and keeps the evidence, the confidence
meter, the editions list, the metadata editor and the ASIN box. The details rail carries identifiers
and numbers only - the match verdict moved to the tab.

**The synopsis is readable.** The older of Audible's two blurb fields is used consistently, the text
is split at sentence boundaries, clamped to about six lines with a Show more, and it never repeats
its own lede.

**Smaller fixes.** "Needs your review" in the rail wraps without touching its pill's edge; the health
pill says "checked 2s ago", not "checked in 2s ago".


**A book Audiobind already published is not a stranger on the next re-check.**

After a **Re-check all**, 26 books the app had already published came back as
`Output collision: … already exists, but Audiobind cannot verify that it belongs to this book and edition`.
Measured on the live library: 25 of the 26 were provably the app's own output — the row records the
file it wrote (path, size, ASIN) and on disk the size still matched, with the same ASIN.

### Fixed

- **AB-OWN-OUTPUT** Ownership of an existing output file no longer depends only on the per-file manifest.
  When a row was written before manifests existed and its recorded ASIN is the one just matched, the
  file is treated as ours when its name matches the recorded path and its size is within 2 % (or 2 MB)
  of the recorded size. A changed size, a different ASIN, a different file name, a tampered manifest
  row, or a row with no recorded size all still stop for a person.
  Known limit: on a book under about 100 MB the 2 MB floor is looser than 2 %, so a size change that
  small would be accepted; real audiobooks are far above it.
- **AB-OWN-OUTPUT** A book proven already on disk is recorded **`converted`**, not `ready`, and says
  `already in your library - Audiobind made this file`. `ready` means "waiting to be published"; these
  books are done, and leaving them in `ready` kept them in that filter and re-audited on every scan.
  The log line reads `already in your library: <path>`.

## [0.26.6] - 2026-11-29

**A book Audiobind downloaded is a book Audiobind does not doubt.**

The app searched the catalogue for a wishlist book, picked an edition and fetched it - then matched the files
that arrived from their folder name alone, and reported that it was not sure the book was the book it had
chosen. Measured on the live library: of 13 wishlist downloads, **11 were sitting in review or held**, two of
them at HIGH confidence.

### Added

- **PROVENANCE** An arriving ingest folder is pinned to the ASIN the app downloaded into it. The link is the
  torrent's own `content_path` read from the download client (one request per scan, none when nothing is
  downloading), so the pin names the exact folder, not a name guess. A pinned book is published on that pin
  rather than re-graded for lack of title or author evidence, because the evidence is the app's own action.
  Two wishlist rows claiming one folder is a conflict: the unit is held and both ASINs are named. A download
  client that is down or unconfigured produces no claims and changes nothing else.
- **PROVENANCE** A download pin the catalogue cannot answer for is retried next scan instead of being held as
  "gone"; only a well-formed "no such ASIN" is treated as a delisting.
- **PROVENANCE** The Match column says `Downloaded by Audiobind` for a pin the app set, and keeps
  `(you set it)` for one you set.

**A folder called "Book 3" now reads as the third book of its series, not a book named Book 3.**

Measured against the public matching benchmark (4,044 books, 3,612 with a confirmed listing): of 300 sampled
books the matcher found nothing for 29%, and tracing its own searches showed why - for `Extra26/Magus Reborn/Book 3`
it searched for a title of *Book 3* by an author of *Magus Reborn*, the series used as the author. 20% of that
corpus (820 of 4,039 folders) is named that way.

### Fixed

- **FOLDER-READER** A folder named only by its volume (`Book 3`, `Vol. 12`, `Part 1`) is read from its surroundings:
  the parent folder is the title and the series, the grandparent is the author, and the volume number stays
  available to the matcher as the series position. Semicolon layouts (`Author; Series; Book 06; Title`) are split
  into their fields, and a leading volume marker (`Vol. 1 - Dungeon Diving`) no longer turns the title into the
  author. Every other folder shape reads exactly as it did.
- **No search can be sent for a bare volume label.** If a folder and its files name nothing but a marker, the
  reader falls back to the parent folder rather than searching for "Book 3".

### Tests

- 2,908 tests, all passing. New `tests/test_units_naming.py` covers 13 marker shapes (each failing before the
  change) plus four unchanged controls, including the ambiguous "Past Tense - Lee Child" orientation swap.

## [0.26.5] - 2026-11-28

**A folder that holds several books is never published as one of them.**

Measured on the live library: `/library/The Lincoln Lawyer Collection` graded **HIGH** on *The Brass Verdict* -
one book out of a collection folder, offered as if the folder were that book.

### Fixed

- **MATCH-COLLECTION** A folder whose name states it holds several books (collection, box set, omnibus, series,
  or an explicit count such as "14 books" / "books 1-18") can no longer be graded HIGH on a single member. It is
  held for review, labelled as a collection, and the note names the book it would have picked.
- **MATCH-COLLECTION** A catalogue product that really is the collection may still match normally; the knockoff
  and adaptation rules are unchanged.
- **MATCH-COLLECTION** A collection folder with no candidate keeps its honest "no catalog match" refusal rather
  than becoming a low-confidence pick.

### Known limitation

- A folder that carries a series word but names a single book ("Series Name - Book Title") is held at LOW for a
  person to confirm. It is one extra review item, not a wrong publish.

## [0.26.4] - 2026-11-28

**Matching stops publishing a wrong recording, and stops losing books it could have matched.**

Found by measuring the matcher against the live library (28 books, read-only): four books crashed on a
malformed catalogue product, six matched a recording whose runtime was outside tolerance, and 12 matched on
title alone yet were graded publishable.

### Fixed

- **MATCH-HOLES** A catalogue product that fails validation is dropped with one line naming the ASIN and the
  field; the rest of the search continues. Previously one bad product aborted the search and the book could
  never match.
- **MATCH-HOLES** Runtime now gates the grade. A candidate whose runtime is outside `max_runtime_delta`, or
  whose runtime cannot be compared, is capped at LOW with a note giving both figures - it never publishes and
  never auto-converts. Measured before this change: *13 Hours* graded HIGH at an 82% difference,
  *World War Z* MEDIUM at 104%.
- **MATCH-HOLES** A match with no author evidence - title only, or an author inferred from the matched series -
  is capped at LOW and sent to review. The grade no longer depends on an author the matcher supplied itself.

### Changed

- The bench fixtures and records now carry the expected pick's runtime, so they test the grading rules instead
  of a missing field; 91 previously "accepted" decision changes were rejected on review and only explained
  ones were kept (`GATE: PASS`, 0 decision changes).

## [0.26.3] - 2026-11-28

**The library audit panel is gone. The app keeps the library correct on its own.**

### Removed

- **REMOVE-AUDIT** The `Drift` and `Covers` cards are no longer on the Library page, and the two JSON reports
  they called are gone with them. The app is not an audit tool: it resolves and records what it can see without
  asking anyone to act on a count.
- **REMOVE-AUDIT** Their stylesheet, the script that filled the cards, and the page-verifier checks that looked
  for them are removed too.

### Kept

- The silent self-correction behind them: a row whose output moved is still resolved, and a folder the app can
  see is still recorded (`OUTPUT_FALLBACK_ROOTS`). Both reports remain available from the command line
  (`audiobind library drift`, `audiobind covers audit`).

### Tests

- The two route cases now assert the routes answer `404`, so the panel cannot come back unnoticed.

## [0.26.2] - 2026-11-28

**The audit stops guessing where an old output folder is, and asks.**

### Fixed

- **ADOPT-ROOTS** Looking for a book published under an earlier output folder now searches only the folders
  you name in `OUTPUT_FALLBACK_ROOTS` (comma-separated, empty by default, which disables it). The previous
  behaviour searched whatever shared a parent with the output folder - inside the container that is the
  container's root, so a scan could walk unrelated system folders, and one unreadable path aborted the whole
  step with a warning.
- **ADOPT-ROOTS** An unreadable folder is skipped instead of aborting the run, and at most one line per run
  says how many were skipped and which one to look at.
- **ADOPT-ROOTS** A book found under two named folders is left alone rather than given to the first one.

### Added

- `OUTPUT_FALLBACK_ROOTS` documented in the configuration guide: it is how a book published to a folder this
  install no longer writes to gets its location recorded, instead of being reported as missing.

## [0.26.1] - 2026-11-28

**The library audit now describes what is on disk, and corrects its own records instead of asking you to.**

### Fixed

- **SELF-CORRECT** Each published book records the output folder it was written to. Changing that folder no
  longer makes every earlier book look missing: a stored path is resolved against the folder it was actually
  published to, and books found in an older output folder are reported as information, with that folder,
  rather than as a problem.
- **SELF-CORRECT** A converted book whose source folder was removed is no longer counted as drift - that is
  the normal end state after a successful conversion. A book whose source *and* output are gone still is.
- **SELF-CORRECT** The Drift and Covers groups disappear when every count in them is zero, and a row whose
  published file cannot be found anywhere says so in its own detail panel.
- **ADOPT-LEGACY** On the next scan the app looks for books published under an earlier output folder, records
  where each one actually is, and the count goes quiet. It moves no files, changes no status, and refuses to
  guess when the same file appears in more than one folder. `audiobind library adopt` runs the same step by hand.

## [0.26.0] - 2026-11-28

**Nothing destructive happens on trust.** Fourteen defects found by a two-pass audit and closed, two of
them able to remove a book you did not delete. Delete now proves what it is about to touch, publication
survives a crash, and one run can no longer stomp another.

### Added

- **AD-1** Report missing library sources, missing published outputs, and source directories without a row.
- **AD-1** Bound the orphan walk, skip ignored directories and symlinks, and flag incomplete results.
- **AD-1** Expose library drift through a CLI command and read-only JSON endpoint.
- **AD-1** Audit published cover dimensions and flag identical art across different ASINs.
- **AD-1** Expose the cover audit through a CLI command and read-only JSON endpoint.
- **AD-1** Show linked Drift and Covers counts in Library and Needs your review.
- **AD-1** Document how to interpret and investigate drift and cover findings.

### Fixed

- **QBT-TRUNC** The download client reads a large torrent list whole: a library big enough to push it past
  64 KiB no longer comes back as "something unreadable", which had stopped every freeleech credit for a day.
  The read ceiling is now 8 MiB (the same as the tracker transport), and a body over it is reported as cut
  off, with the size, instead of as unparseable.
- **AB-COOKIE-1** Settings Test explains when the tracker returns an HTTP 200 sign-in page.
- **AB-COOKIE-2b** A long session value containing `:` or `=` is never split as a `name=value` paste; only a
  short left side can be a cookie name.
- **AB-COOKIE-2** Settings removes cookie names, wrapping quotes and quote escapes from pasted session values.
- **AB-COOKIE-3** A malformed state setting is skipped with a warning so other settings and ingest can load.
- **AB-COOKIE-4** Settings and the docs explain how to create the MAM session for the tracker-facing IP.
- **A rejected tracker session now says so, and is retried within minutes.** When the tracker's session
  cookie expired, every search came back `HTTP 403: you are not signed in` and the Watcher showed only
  `the tracker answered HTTP 403; backing off 1800s` while the wait doubled. A 401 or 403 that names the
  sign-in is now its own error (`TrackerAuthError`): it says the cookie was rejected and to paste a fresh one
  in Settings > Watcher, and it waits a fixed 180 s however many times it repeats. Other failures (5xx, 429,
  timeouts) back off exactly as before. (AB-AUTH-1)
- **Settings > Watcher has a Test button beside the session cookie.** It sends the value you typed, once,
  without saving it, and answers in plain words: `Signed in. The search answered with N results.`, the
  rejection with what to do, or `The tracker did not answer: ... This is not a sign-in problem.` A success
  clears the tracker's waiting time. (AB-AUTH-2)
- **Saving the tracker settings clears the tracker's waiting time.** A fixed cookie used to be followed by up
  to 30 minutes of silence that read as "still broken". A save that touches a tracker setting, or a Test
  that succeeds, resets the backoff; a failed Test and an unrelated setting do not. (AB-AUTH-4)
- **The Watcher's Connection row says what real requests showed.** It used to show the address the tracker
  sees, which reads like a sign-in result and is not one. Connection now reads the stored outcome of the last
  real tracker request - `signed in`, `session rejected - paste a fresh cookie in Settings > Watcher`, or
  `not checked yet - no tracker request has succeeded since startup` (also after a 5xx or timeout, which
  say nothing about the session). The address moved to its own **Address seen** row. No new request is
  made; setup step 3 gets one matching session line. (AB-AUTH-3)
- **A session value that cannot be a cookie is refused.** A 5-character paste was saved, overrode the
  container's value and broke the watcher. Settings > Watcher now refuses a session under 24 characters
  (saying how many it got and that nothing was saved), for Save and for Test alike. (AB-AUTH-5)
- **Reset to container value on a tracker setting clears the tracker's waiting time,** as Save does.
  (AB-AUTH-6)
- **A saved or reset tracker setting also clears the stored session verdict.** Pasting a fresh cookie and
  pressing Save used to leave the Watcher still saying the session was rejected until the next cycle, so a
  fix that had worked looked like it had not. Saving a tracker setting, or resetting it to the container's
  value, now puts the verdict back to `not checked yet` - never to `signed in`, because the tracker has not
  answered yet. `1e4b0db`
- **A failed Test answers instead of dropping the connection.** An exception raised while building the
  tracker client escaped the test handler, so the page received a closed connection and no explanation.
  The handler now always answers: 502, the exception's type name, and "Nothing was changed." - never a
  setting's value, a session or a URL. The page verifier's own fixtures were brought up to date with it,
  its sample session having been too short for the new rule and its no-tracker-client stub predating the
  Test route. `0fa1b00`
- **A book whose cover art is the first track is copied, not re-encoded.** The probe read the codec, sample
  rate and channel count from the file's *first track* while it measured the duration from the first
  **audio** track. When an `.m4b` carries its cover first, the file looked like an image with no audio, so
  a book that only needed a stream copy was run through the encoder instead — silently losing a generation.
  Codec and layout now come from the same audio track the duration does, through one shared helper.
  `8d48b3d`
- **The Filter books box now searches the whole library, not just the 400 rows on screen.** Typing filtered
  the rows already drawn, and pressing Enter did nothing, so a book past the row limit could not be found
  from the page at all — the only escape route the notice offered was an API address that did not accept a
  search. The box is a real search form now: typing still filters what you see, and Enter searches
  everything. The notice says so in words instead of pointing at an API. `eb4321d`
- **One test no longer leaves the app paused for the next one.** The operator-stop test fired a timer that
  called stop, and that call ends by pausing; when it finished after the test's own cleanup, the pause
  survived and the next test in the run inherited it. The test now waits for the timer before restoring the
  state. Test-only change, no product code. `380f628`
- **Delete believes the row, not the disk, so a replaced book is safe.** A folder whose contents changed
  after it was audited used to hand Delete the *new* files while the old row still described the old book.
  Delete now checks the recorded source list and file identities first and refuses with "re-check the book"
  instead of removing something it cannot prove. `9e850d5` `b8b936e`
- **A file that arrives during a delete is no longer swept up.** The purge used to be a recursive remove of
  the staged folder; it now removes only the entries it verified, and prunes empty folders. `69e2281`
- **Output Delete cannot prove is kept, not deleted.** Rows from before the ownership record no longer
  claim any file that happens to share the name; the app lists the exact paths and asks separately. `86446bb`
- **A delete holds its claim from start to finish.** The claim used to be released before the row was
  removed, so an ingest book could be picked up again mid-purge; removal and dismissal now commit together. `9a9b844`
- **An interrupted publication recovers instead of stranding files.** The intent, the backup paths and the
  expected identities are written before anything moves, and startup finishes a complete publication or
  restores the previous one. An attempt that cannot be reconciled is quarantined with a plain reason and a
  dismiss action, instead of stopping every future scan. `6c1486c` `8294202`
- **An existing file is only reused when it proves it belongs to this book and edition.** A different
  edition, or someone else's file at the same path, now goes to Review with a readable reason. A sidecar
  another tool rewrote is refreshed rather than treated as a stranger. `c595857` `c7b14fb`
- **One writer at a time, across processes.** The converter, the CLI, manual actions, Delete and layout
  moves now share a per-book claim (a kernel-held file lock), each attempt gets its own scratch, and the
  claim is held until the state is committed. `e61d636`
- **Layout moves are journaled before they happen and can be undone.** Cross-filesystem copies stage at
  the destination, and a restart finishes or reverses an interrupted move. Apply is bound to the preview
  you saw: if the plan changed, it refuses and asks for a fresh preview instead of moving unseen books. `8beaedc` `a549155`
- **The tracker proxy can no longer be bypassed by the environment.** A configured proxy is used on every
  tracker, probe and updater request, a proxy failure raises instead of going direct, and one settings
  snapshot is honoured for the whole cycle so the route cannot change between the check and the request. `208f585` `d851e6a`
- **Updater recovery traffic is contained and reported honestly.** A pinned address that drifts can no
  longer produce a credentialed read on an unverified route, and the watcher no longer logs "no request was
  sent" when one was. `a86f272`
- **Delete tells you what it actually did.** The confirmation describes the plan for that book, and the
  result reports the row, the source and the output independently instead of claiming a removal that did
  not happen. `a7c39ec`
- **Delete takes the files, not just the row.** A book audited before the inventory was recorded used to
  refuse and ask for a re-check; it now deletes the folder you were shown. The dialog names it and counts
  what goes ("everything in Author/Book: 3 files, 420 MB"), so the confirmation is about the real contents
  rather than a remembered list. Files that arrive mid-delete are still left alone, and a folder the app
  cannot read or cannot reach is still refused.
- **The status line stopped conflating "alive" with "scanned".** The header shows the service check-in and
  the last finished scan separately, so a paused daemon no longer looks freshly scanned. `a995878`

**The app stops making you guess.** The audit's UI and copy work lands on top: every exception row now
names its next step, the tablet no longer loses the match, and a dozen sentences say what the control
actually does.

### Changed

- **Each exception row carries one labelled action** — *View conversion error*, *Compare runtimes*,
  *Check Audible match* — which opens the book's details at the evidence. Edition choice stays inside
  the panel.
- **Match is visible at every width.** Between 641 and 820 px the confidence had been hidden outright;
  it now sits under the book on its own line, the way the phone layout already did it.
- **All six Library filters fit on a phone**, and the header is compacted so the first book is not
  pushed off the first screen.
- **The missing ingest folder is reported in the main pane**, with the mounting instructions behind a
  disclosure instead of buried in the sidebar.
- **The two previews are named for their scope** — *Preview library conversions* and *Preview tracker
  downloads* — with a line each saying what they do not protect.
- **Connection tests say they save**: the buttons read *Save and test* and the text says the values are
  kept even when the test fails.
- **The Watcher's daily controls sit with its status**; request-body and endpoint detail moved into a
  disclosure.
- **The reset names what it resets** and describes the real container fallback, next to the general
  settings rather than the Watcher block.
- **Copy that was wrong or vague is fixed**: failed conversions no longer blame damaged audio; the
  match-only filter is *Check matches*; the edition action is *Choose the exact Audible edition*;
  combined output says it writes one M4B and one MP3 side by side; a disabled Watcher leads with the
  remedy; the version moved out of the working header; the Converted view gives its empty Why column to
  Match; the Audible store selector names its stores; the Account tab lost the conversion notice; the
  wizard ends on *Done*.
- **A fast Series refresh no longer leaves a permanently pending card**, and its actions wrap on a phone.

### Fixed

- **An interrupted tracker handoff is reconciled, not retried blindly** — the intent is journaled before
  the external call, so a restart cannot double-download or undercount a spent credit.
- **Media reads stay inside the source roots**; a link that leaves them is refused and the book goes to
  review instead of being encoded from somewhere else.
- **qBittorrent and catalogue requests refuse cross-origin redirects** like the tracker already did.
- **One malformed catalogue product no longer ends a scan**: it is dropped at the cache boundary and the
  affected book goes to review while the pass continues.
- **Schema changes run in one write transaction**, so two processes cannot race the same `ALTER TABLE`.
- **Cross-filesystem publication records the destination before scratch cleanup**, and a failed cleanup
  is reported as its own line instead of a publication failure.
- **Request bodies have an absolute receipt deadline** (408 when exceeded), published cover reads are
  capped at the catalogue byte budget, and a filtered page hydrates detail only for the rows it renders.
- **The `JOBS` setting is gone** from the template, Compose example, docs and parser — nothing ever read
  it; conversion is a single encoder.

## [0.25.5] - 2026-11-21

**The wrong-book paths close.** Four defects that could let a different book, edition or volume win the
match, plus one crash the widened property grid found the same night.

### Fixed

- A folder that names a production (`(Full Cast)`, GraphicAudio, dramatized) is no longer matched to a plain
  edition at **HIGH**. Only one direction of that comparison was guarded; both now cap at MEDIUM, so a
  silent wrong conversion becomes your click. `1c8de0e`
- A catalogue lookup that **fails** is no longer read as "this book does not exist". Corroboration has three
  states now — corroborated, contradicted, unknown — and only a contradiction can remove a rival or widen a
  margin. A near-titled work with an Audnex record could previously beat the exact book without one at
  margin 0.992. `759cd81`
- An ASIN in the filename is **evidence, not an override**: it may raise a candidate's score but never sets
  it to 1.0, never jumps it ahead of stronger title/author evidence, and must clear the same title gate as
  everyone else. `4117832`
- The tracker no longer accepts a summary, another volume or a box set for a wishlist row: a `[Summary]`,
  `(Book 1)` or `(Box Set)` result is rejected with a readable reason instead of being downloaded. `db2106a`
- A whitespace-only title no longer crashes the catalogue query builder (`IndexError` out of
  `search_queries`). Unreachable from the folder parser, reachable from a unit whose guesses were set
  directly. `a07e0cb`

### Changed

- Benchmark baseline accepted for five asin-hint rows with the owner's sign-off (`7974d70`). One action moves
  — `asin_hint_known_to_audnex` from hold to review, a right pick whose margin came from unknown rivals being
  filtered out. `asin_hint_self_corroboration` now picks the right book and leaves the known-gap list.

### Tests

2,625 → 2,659. New: `tests/test_match_0306.py` (four findings, fail-before recorded) and
`tests/test_match_blank_title.py`.

## [0.25.4] - 2026-11-21

**Two fixes found by walking the released build.**

### Fixed
- **A part set groups again when its last part is the biggest** (`454f7e6`). CORE-05b refused any set whose
  final part was longer than the others; real sets carry the extras there (measured: 42 / 36 / 42 / **80** MB),
  so those books split into one row per part, each querying the catalogue with the title "Part 2". Only the
  non-final parts are compared now; a genuinely uneven set still splits.
- **The setup guide is reachable after you are configured** (`d7315a9`): Settings → Watcher carries a
  **View the setup guide** link whether or not the watcher is set up. Before, the Library card was dismissed
  for good and the Watcher button only appeared while unconfigured, so the guide had no entry point at all.

## [0.25.3] - 2026-11-21

**A complete "Set up downloading" guide, and a series name you can trust.** Plus the fixes an audit batch,
a cross-model review and a matcher case produced: nothing changes a match decision.

### Added
- **The guide's last two steps** — step 3 *The address the tracker sees* (the address your requests leave
  from, probed the way the watcher already probes it, with a **Check again** button and a plain sentence when
  it doesn't match the address a session was made for) and step 4 *Your tracker* (the coordinates it needs,
  with a **Test** button that makes exactly one search and says what came back). The end state summarises
  what is set up and what happens next.
- **Four adversarial matcher cases** pinning what the matcher does when a folder's ASIN names another work:
  the name's book is picked at most LOW, the inverse inputs never reach HIGH and never write, the known gap
  stays pinned, and an exact decoy subtitle never rescues a wrong candidate.

### Changed
- **One series name, everywhere.** The detail, the Match column, the series shelf and the re-filer all read
  the same recorded value, taken from Audnex `seriesPrimary` — the source the file is tagged from — so the
  panel can no longer describe a different series than the file carries (`7eb2bfb`). Overrides still win and
  are applied on read, so clearing one hands the value straight back.

### Fixed
- **The panel explains an ASIN-hint conflict** instead of reporting a bare `tie`: "The ASIN in your folder
  name, B000000000 (Dune), belongs to a different book than the suggested match (Dune Messiah)."
- **An error about the output mount is no longer recorded as a source failure** (`25f2e7c`): the scan guard
  decides from the paths the error carries, so a converted row is never flipped to failed by a disk hiccup
  in the output tree — that case ends the pass, as it did before.
- **The delete message tells the truth** (`4667b0c`): when Audiobind's own copy was removed and other files
  were left beside it, it no longer says the converted copy stayed; a loose book is no longer called a folder.
- **A book Audiobind cannot measure is held, not failed** (`ab8bf7a`): it comes back on the next scan once the
  file is readable, instead of quietly dropping out of the lists.
- **Advice matches the note**: a refusal reads "Couldn't measure a file", a killed encoder leads with server
  memory, and only a genuinely unknown failure still says "Encoder error" (`401d918`).
- **The end state's problem list reads as a sentence again** at every width — the fix links were being
  squeezed into their own column (`d89267b`).
- **Signalled encode, silent settings, crash-proof scans and a hit that lies about a deletion** — the batch
  behind `0426d3e..4945ad7`, including traceback logging for a failed book, `/api/unit` matched as a path
  segment rather than a prefix, and unreachable-file totals that are unknown rather than short.

### Tests
- 2,514 → **2,620**. New coverage for both wizard steps, the series-source resolution (12 cases), the four
  adversarial matcher cases, the delete-answer contract, and the ASIN-hint sentence — plus two isolation fixes
  for tests that leaked state into the run.

## [0.25.2] - 2026-11-21

**The "Set up downloading" guide's first half, plus two fixes that matter more: the wrong series volume
can no longer convert itself, and the audio settings finally do what they say.** Five commits:
`8b18bb6`, `8876188`, `d35880c`, `ba2da53`, `b44700c`.

### Added
- **`/setup/downloading`** — a five-step guide (`How books arrive · Download client · The address the
  tracker sees · Your tracker · Done`), server-rendered like every other page, with the current step kept
  across a container restart. Nothing runs by itself; every step waits for you.
- **Two ways in.** A one-time card on the Library page ("Your library is being scanned. Do you also want
  Audiobind to fetch books for you?") that can be dismissed for good, and a **Set up downloading** button
  on the Watcher tab whenever the watcher is not configured.
- **Step 1: how books arrive.** Library only / my own downloader or copy files in / a private tracker
  through a download client — with the ingest folder's real status (mounted, readable, not the library or
  output folder, N folders seen) and the exact Unraid click path when it is missing. Anyone who picks the
  first two options never sees a tracker setting.
- **Step 2: the download client.** Client, URL, user, password, category. The URL is pre-filled from the
  address your browser used to reach Audiobind, and the Test button reports what it actually found in
  plain language, including which address answered when it has to retry the shared-network one.

### Changed
- **`AUDIO_CHANNELS` and `SAMPLE_RATE` are caps, not targets** (`d35880c`). A book already at or below
  the cap keeps its lossless copy — mono stays mono, 22050 Hz stays 22050 Hz. Only a source above a cap is
  re-encoded, to downmix or resample down, so a book is never upmixed or resampled up on the way through.

### Fixed
- **A catalog hit from another volume of the series can no longer convert itself** (`8b18bb6`). When the
  folder names its position ("Book 15") and the best match is a different volume, that candidate is vetoed,
  ranked below every other, and held at LOW confidence for you to decide.
- **`AUDIO_CHANNELS` and `SAMPLE_RATE` were silently ignored for a single AAC `.m4b`/`.m4a`** (`8876188`).
  The fast path copied the audio stream, and `-ac`/`-ar` do nothing beside a stream copy, so a stereo book
  with `AUDIO_CHANNELS=1` stayed stereo and a 48 kHz book stayed 48 kHz, exit 0, no warning. The choice now
  reads the shape ffprobe reported, and the book's notes say why it was re-encoded instead of copied.
- **A re-encode no longer upmixes or raises a rate** (`ba2da53`). It writes `min(source, cap)` on each axis:
  a mono 48 kHz book comes out mono at 44100, not stereo. Applies to the m4b and mp3 paths, multi-file
  merges and the mixed-codec join.
- The ingest status is computed once and reused by the wizard, the Library page and Settings, so the three
  cannot disagree about whether ingest is on.

### Docs
- **`AGENTS.md`** (`b44700c`) — the working contract (commands, definition of done,
  hard stops) now lives in the repo instead of inside each dispatch brief, so every harness a build runs
  under reads the same rules.

### Tests
- 2,199 → **2,514** (315 new), including every step-1 branch, a hostile Host header in the URL pre-fill,
  Back keeping the arrival choice, progress surviving a reload, the guide being unreachable when signed out,
  and real audit → encode → ffprobe runs for both the copy and the re-encode shapes.

## [0.25.1] - 2026-11-20

**Everything a two-pass first-time-setup audit found, plus the checks that make setup verifiable.** The
audit walked the product as someone installing the container who knows nothing about trackers, ffmpeg or
VPN namespaces. The docs, the Community Applications template and the Settings page no longer contradict
each other; the app now checks what it used to merely describe; and three shipped defaults that hurt new
installs are gone. No change to the file layout on disk, the CLI or any setting name.

### Added
- **Check IP.** A button on the Watcher tab reports the address the tracker would see right now, and what
  the guard would decide if it were armed. It contacts no tracker, says so plainly if the lookup itself
  failed, and offers the value to copy — that address is what a tracker session has to be created for.
- **A tracker preset file.** If `/config/tracker-preset.json` exists, the Watcher tab offers to fill the
  tracker fields from it: it names the preset, lists the fields it will change and asks first. It writes
  the same settings the tab saves and is never read at startup. The file may carry fillable field values, a
  category list, or both — a file with neither is refused with the reason. `docs/tracker-preset.example.json`
  shows the shape.
- **The qBittorrent test answers the folder question.** It lists the categories qBittorrent knows, the save
  path of the configured one, and whether that path matches the ingest folder Audiobind sees — or exactly
  what it could not tell.

### Changed
- **The Community Applications template ships a 15% runtime tolerance.** It shipped 25% while the code and
  every doc used 15%, and `docs/configuration.md` explains that at 25% a wrong edition converts silently —
  so a fresh CA install converted editions the project had already decided not to trust. Existing installs
  keep their stored value: set **Max runtime delta** to 0.15 by hand.
- **The qBittorrent URL defaults to empty** instead of `http://localhost:8083`, which cannot work on the
  template's own bridge network (localhost is Audiobind itself). An empty value now reads as *not
  configured yet* — the watcher is off with a reason — while a malformed address still fails loudly. A
  docker-run install that relied on the old default must set `QBIT_URL` once; template installs always had
  the field.
- **The template's host port defaults to 8686**, the number the VPN docs already use, because 8080 is the
  port qBittorrent tends to hold.
- **Test tracker runs a real search** with a title you can edit, and reports what came back ("Found 12
  results; first: …") instead of searching for a nonsense string and calling zero results a success. One
  request, same as before; the session value never comes back in the response.
- **Search category is a dropdown when the tracker's list is known.** The value is the tracker's own
  category id, dropped into `{{category}}`; no universal list exists, so Audiobind does not invent one. If
  the preset file lists categories the field becomes a select showing `Audiobooks (13)` and saves the bare
  `13`. A saved value that is not in the list stays selected — loading a preset must never silently change
  what the watcher searches.
- **The membership setting reads "VIP / Premium member"**, since trackers call the top tier one or the
  other, and its hint names both.
- **Ingest says when it is half-configured**: a mounted folder with no `Ingest dir`, or the reverse, names
  the half that is missing and the Unraid field to set, instead of quietly leaving ingest off.
- The egress allowlist moved from the Advanced tab to the Watcher tab, next to the guard status that
  referred to it, and the Allowed-IP updater moved below the connection fields.
- If the tracker is MyAnonamouse the session hint says where that site issues the value, instead of
  telling you to find a cookie in your browser.

### Fixed
- **The template no longer calls required tracker fields "Optional"**, and every tracker and download-client
  field says it can be filled in later under Settings > Watcher. Tracker URL warns that a pasted bookmark
  stops the container from starting.
- **The install steps no longer assume a cloned repo**: one `wget` line into Unraid's terminal instead of
  `cp templates/audiobind.xml` from a folder the user does not have.
- **The VPN proxy example uses the server's IP**, not a container name — a name does not resolve on Unraid's
  default bridge, and a dead proxy fails closed.
- **The port clash is documented**: sharing the VPN container's network collides with qBittorrent's 8080, so
  `WEB_PORT` is explained and the template has the field.
- The Allowed-IP updater's "off" text no longer claims the watcher refuses to run; with no guard armed it
  runs.
- The library mount no longer reads read-only in one place and read-write in another, "typed confirmation"
  became "a confirmation dialog" (that is what the UI does), the README's MEDIUM row and the region list
  match the code, and the template points at the VPN document that exists.
- The folder chain is explained once, as one folder with three names, so the path qBittorrent writes to is
  not confused with the `/ingest` Audiobind sees.
- The first-visit 403 no longer advises the change that locks the IP out; an empty library says it may be
  the mount rather than a filter; the Watcher tab says when the Wishlist tab appears; and Settings shows
  the ingest line the Library page already had.

### Tests
- 2,023 → **2,199** (176 new), including one assertion per promise above, a preset file that cannot carry
  someone's session, and the template parsed as XML.

## [0.25.0] - 2026-11-18

**Twenty commits from four audit passes — two over the interface, two over the code — with no change
to the file layout on disk, the CLI or any setting name.** The wishlist can no longer fetch a second
torrent because you fixed a typo in a search title; a disk that stops answering ffprobe now fails the
book instead of converting it with the chapters missing; and the status poll that every open tab runs
every few seconds is about fifty times cheaper.

### Added
- **Re-queue.** A wishlist row that is `downloading`, `downloaded` or `in_library` now has a
  **Re-queue** button (`POST /api/wishlist/requeue`). It asks first, names the book, and says plainly
  that the torrent already in the client is not removed — this is the deliberate way back to
  searching, now that editing a title no longer does it by accident. A status that cannot be
  re-queued is a 409, an unknown ASIN a 404, a malformed one a 400.
- **An unsaved-settings guard.** Leaving Settings with changed values asks before discarding them.
- **Expired sessions go to sign-in.** Every page, instead of rendering against a session that has
  already lapsed and failing somewhere less obvious.

### Changed
- **Saving a search title no longer re-queues the book.** Only `wanted`, `not_found` and `error` rows
  go back to `wanted`; `downloading`, `downloaded` and `in_library` keep their status, note, misses and
  `checked_at`. This closes the path where retitling a book mid-download grabbed a second torrent and
  orphaned the first, and where retitling a finished book downloaded it again. `wishlist_requeue` is
  the explicit equivalent, and it is the only thing that bypasses `WISHLIST_TRANSITIONS`.
- Wishlist buttons name their book, and re-queuing or removing a book that is already downloading
  asks first. Convert anyway, Re-match all and Reset ask too.
- The settings modal traps focus, every control is labelled, and focus is visible on the sliders, the
  filter box and the rail links.
- Phone text boxes are 16px so iOS does not zoom on focus; placeholder text is readable.

### Fixed
- **A non-object `detail` no longer 500s the status page.** `[]`, `null` or `5` in that column used to
  raise in `detail_panel` and take the whole page with it.
- **An ffprobe timeout on a source file fails the book.** It used to read as "no chapters", so the
  output check passed against the shortened list and the m4b was written permanently without them.
  A file that genuinely has no chapter atoms still converts.
- An ffprobe timeout is logged rather than silently reading as "no chapters" or "no streams".
- Swallowed wishlist and cover failures during a page render leave a debug traceback.
- No backoff sleep after the final catalog attempt.

### Performance
- `/api/state` poll: **24.4 → 0.5 ms** at 3,000 rows, from covering indexes on `units(updated_at)` and
  `units(status, hours, out_mb)`. `counts()` 26 → 0.12 ms, `rev()` 24.7 → 0.12 ms,
  `library_totals()` 24 → 0.35 ms.
- Status page render: **152 → 96 ms**, from reading overrides and detail once per render instead of
  per row.
- `library_stats` and the library totals sum in SQLite instead of loading every unit.
- `rail_counts` looks up the queued books instead of scanning every row, and `/api/units` skips blobs.
- `set_effective` reads all settings in one query: 44 → 1 lock hold per page and per poll.
- `norm()` is cached (bounded) and its regexes are precompiled.
- The tally and sharer scans read only the columns they use, not every row's `detail` blob.
- Cost: a single unit re-save 90 → 200 µs and the database grows ~1.3%. A full 5,000-book re-save
  pays ~0.55 s once; the poll pays it back on the next tick.

### Tests
- 1,951 → **2,016** (65 new), with a regression test for each fixed bug above.

## [0.24.0] - 2026-11-18

**A fresh install now works from the LAN without editing a field first.** With `ALLOWED_HOSTS` unset,
the web UI used to answer only to `localhost`, so a new container was a 403 from every other machine
until you found a template field you had no reason to know about. The rebinding guard needs a
hostname to defend against, and a literal IP cannot be rebound, so an unset `ALLOWED_HOSTS` now also
accepts a literal private address. Setting `ALLOWED_HOSTS` still restricts the UI to exactly the
names you list.

### Changed
- With `ALLOWED_HOSTS` unset, the Host guard also accepts a literal local/private IP: `127.0.0.0/8`,
  `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `169.254.0.0/16`, `100.64.0.0/10` (CGNAT/Tailscale),
  and `::1`, `fc00::/7`, `fe80::/10` and IPv4-mapped private addresses. Hostnames and public IPs are
  still refused. With `ALLOWED_HOSTS` set nothing is implicit: exactly the listed names pass.
- The start-up line, the template, the README, the docs and `docker-compose.yml` describe this.

### Fixed
- A fresh install no longer answers 403 to `http://<LAN IP>:8080` from another machine.

## [0.23.0] - 2026-11-17

**Two additions that both default to off, and a navigation bug fixed.** The Library item in the rail
now opens the library instead of the review list, and the CA template tracks `:latest` so Unraid offers
the update like any other app.

### Added
- **Allowed-IP updater (parity feature 3).** The tracker only accepts downloads from a registered IP;
  when the VPN hands you a new one, the wishlist used to die quietly. Settings > Watcher now has
  **Allowed-IP updater**: `off` / `notify` / `auto`. It reads the IP the tracker itself sees
  (`json/jsonIp.php`), compares it with the pinned address, and in `auto` registers the new one
  (`json/dynamicSeedbox.php`), at most once an hour, never when the egress is your home IP. It needs
  **Preferences → Security → "Allow session to set dynamic seedbox IP"** on the tracker session.
  Its success check is the update call's own answer: re-reading `jsonIp.php` only proves the IP did not
  move, and the docs say so.
- **Hardcover as an evidence source (parity feature 4).** `HARDCOVER_TOKEN` plus `HARDCOVER_EVIDENCE`
  on Settings > Library, with a Test connection. When on, a book's detail panel gains one line — what
  Hardcover says about series membership and position, and whether that agrees with the catalogue.
  **It does not grade anything**: `grade()` emits only a tier, so there is no sub-tier confidence to
  nudge, and no corpus row can be proved against data the bench does not have.

### Fixed
- **Library opened the wrong view.** The rail's Library item pointed at `/`, which renders the review
  list whenever anything needs attention, so Library and Needs your review were the same page and the
  library itself was only reachable from a chip. Library now goes to `/?status=all`, and both items
  carry the active state and `aria-current` that match the view actually rendered.
- **Unraid never offered an update.** `templates/audiobind.xml` pinned an exact version, and a pinned
  tag never changes digest, so the Docker tab had nothing to offer even after a release. The template
  now tracks `:latest`, which CI republishes on every release; `docs/PUBLISHING.md` explains the change
  and the evidence for it.
- A `href="https://hardcover.app"` in the settings page tripped the no-CDN gate; it is plain text now.

## [0.22.0] - 2026-11-17

**Audiobind talks to four download clients instead of one, and the same page now works on a phone, a
tablet and a desktop.** Existing installs see no change: qBittorrent is still the default, and its
requests, messages and layout are what they were. Nothing in the matcher moved.

### Added
- **Four download clients behind one contract.** `clients/base.py` writes down what the watcher
  already relied on (login, add, progress, incomplete count, snatch state, version) and says which
  calls are mandatory and what each must do on failure. qBittorrent moved behind it unchanged;
  Deluge (web UI JSON-RPC), Transmission (RPC) and rTorrent (SCGI or an `/RPC2` mount) are new.
  Select with `DOWNLOAD_CLIENT`, default `qbittorrent`. A client that cannot be reached degrades to
  "client unavailable" and the cycle ends; it never raises into the scan loop.
- **Settings → Watcher → Download client**: the chosen client's fields, its label, and a **Test
  connection** button that logs in, asks for the version and logs out. Passwords are never shown again
  once saved, and the new ones are in `SECRET_SETTING_KEYS` like the qBittorrent password.
- **`docs/PARITY-ROLLBACK.md` and `scripts/revert-parity.py`**: every parity feature lands as one
  commit run behind an off-by-default setting, so a rollback is either the setting (seconds) or a
  revert of that run (with the tree left untouched if it conflicts).
- The Deluge, Transmission and rTorrent adapters are **tested against simulated clients only**, never
  a real one. Run **Test connection** before relying on one.

### Changed
- **One layout for every screen.** Below 1080 px the navigation rail becomes a hamburger drawer (same
  items, same counts, Escape or the scrim closes it, focus returns to the button). Below 640 px the
  top strip stacks, the stats wrap to two rows, the filter chips scroll inside their own row, the WHY
  cell moves under the book title, MATCH gets its own labelled line, and an expanded row is full
  width instead of a narrow text column. Desktop is unchanged.
- The watcher's log lines and row notes name the selected client. With the default they read exactly
  as before.

### Fixed
- **No navigation at all on a phone.** `@media(max-width:1080px)` hid `.ab-rail` and put nothing in its
  place, so Settings, Discover, Series and the wishlist were unreachable on a phone.
- **The page scrolled sideways on a phone.** The stats strip, the library bar and the filter row
  forced a 626 px content width into a 390 px screen; nothing overflows its container now.
- The book title and the MATCH tier are no longer truncated to a sliver in a narrow column.

## [0.22.0-dev4] - 2026-11-16

**Two matcher faults the owner's label review exposed, fixed as far as they can be without new
retrieval.** A catalogue answer with no runtime is no longer treated as agreeing with the files, and
the runtime tolerance drops from 25% to 15% so a US/UK edition gap is held for a person instead of
written into the library. Corpus `would_convert_wrong` goes 1 → 0 and TRUSTED pick accuracy is
unchanged at 30/40 (75.0%). The *right* edition of *The Hard Way* still cannot be found — the US
search never returns the UK release — and that is now a registered known defect, not a silent one.

*(The unknown-runtime fix shipped as commit `ab8a66f`, labelled dev3, without a version bump; both
changes are released as 0.22.0-dev4.)*

### Changed
- **`MAX_RUNTIME_DELTA` 0.25 → 0.15.** At 25% the one guard against a wrong edition passed an 18% gap
  silently: `Jack Reacher Series/10 The Hard Way` was converted to the Dick Hill US edition (14.23h)
  when the files are the Jeff Harding UK release (11.83h). Eight rows move from convert to hold,
  `would_convert_wrong` 1 → 0. The cost is five one-time holds: four Reacher rows that are Dick Hill
  rips shortened by 16–21%, and the *Power of Habit* m4b the owner pinned.
- **An unknown catalogue runtime is not agreement.** `runtime_ok` returns False when the catalogue
  runtime is 0, so the book is held. A lone candidate with no runtime used to grade HIGH (margin
  1.000) and convert with the runtime guard disabled — `is_knockoff` only flags a zero-runtime
  product when a real edition sits beside it.
- **Label evidence got its own tolerance** (`LABEL_RUNTIME_TOLERANCE`, 35%). The decision tolerance
  answers "may this be written unseen?"; a label answers "is this edition plausible at all?". A rip
  17% shorter than its catalogue edition is still the right book, so tightening the decision no
  longer invalidates six owner-plausible labels.

### Added
- Adversarial case `unknown_runtime_lone_candidate`: a folder whose only catalog answer has no runtime,
  which grades HIGH and must still be held.
- A `decision` expectation for adversarial cases — some defects change whether the app writes, not
  how sure it is, and the tier alone cannot express that.
- `known_defects.csv`: *The Hard Way*, with its verified cause (retrieval, not grading).

### Docs
- `docs/match-testing.md`: the runtime-unknown rule, the label-versus-decision tolerance split, and
  what a held row now means.
- `docs/configuration.md`, `README.md`: the new default and why 15%.

## [0.22.0-dev2] - 2026-11-16

**The match bench, round 2: independent ground truth, the decision that actually converts, and
thresholds that cannot move unnoticed.** No app behaviour changed. The bench now separates what a
person stands behind from the matcher's own past answers, models what the pipeline would write into
the library, and fails closed on a stale baseline or a missing catalog response.
See [docs/match-testing.md](docs/match-testing.md).

### Added
- **Label provenance (stage L).** `labels.csv` has one line per corpus row with a `label_source`:
  `owner`, `pin`, `db-approved`, `db-auto`, `inferred` (was `review`) or `out-of-scope` (with the
  reason). DB-sourced lines must agree with the state DB. Every line carries its evidence tuple:
  files' runtime vs the label's, delta, folder author/title vs the catalog's, the narrator, and a
  verdict. The evidence is recomputed on every run, and a stale column fails the gate
  (`labels --write` rewrites only those columns).
- **Contradiction check.** A label fails the gate when the label's runtime is outside the
  configured tolerance, the folder names an author the label does not resemble, at most half the
  label's title words are in the folder name, or one ASIN labels two different books. An `inferred`
  label must also be corroborated: within 5 % on runtime, or mirroring a trusted label on the same
  files. It may override a DB label only when the DB label's own evidence contradicts it.
- **Provenance split.** The scoreboard quotes pick accuracy over the trusted sources (owner + pin +
  db-approved) and reports db-auto and inferred separately, as what they are.
- **Decision stage (stage F).** For every row, what the pipeline would do (`convert`, `remux`,
  `hold`, `review`) via `pipeline.Audit.runtime_matches` and `choose_action` with the configured
  tolerance and auto-convert tiers. `would_convert_wrong` must be 0. Also reported:
  `would_hold_wrong`, wrong picks the runtime check held, unseen writes the labels cannot grade,
  rows with an unknown runtime (which `runtime_ok` passes silently; an unseen write with an unknown
  runtime fails the gate), the medium-tier what-if, and F's reach (rows whose pool holds a wrong
  candidate inside the tolerance). The baseline records each row's decision.
- **`mutate`** moves each gate constant down and up (17 constants: `TITLE_FLOOR`, `SUBTITLE_GATE`,
  `MIN_HIGH_WINDOW_COVERAGE`, `LANGUAGE_PENALTY`, all seven of grade()'s inline gates through a
  verified mirror, `EMBEDDED_SCORE_EDGE`, `PIN_GIVE_UP_AFTER`, the runtime tolerance through the
  settings path, `ARBITRATE_BELOW`, both corroboration constants). It prints flipped rows and the
  deltas, classifies each constant (load-bearing / slack / one-sided / NO EFFECT), and records the
  profile in `mutations.csv`. `mutate --check` diffs against it. About 50 s; a pre-release check,
  not part of the CI gate.

### Changed
- **Fail closed.** A baseline whose rows or columns disagree with the run fails as STALE instead of
  comparing the intersection. A catalog lookup missing from the frozen cache is a bench error on
  the row that caused it (verdict `error`, tier `ERR`), never a quiet NONE. A changed label is
  reported as a label change, not as a matcher regression.

### Found, not fixed (the owner decides)
- **Round-1 labels withdrawn:** *Private Dublin* (12.0h vs 7.43h files, -38 %, contradicts),
  *Make Me* (-17 %, not corroborated), *Unlocked* (its ASIN is in no frozen response). With the
  six round-1 unlabelled rows they are out of scope with their numbers: 9 rows, 0 unlabelled.
- **Trusted accuracy is 27/29 (93.1 %).** The two misses are owner pins the matcher never finds
  (*Private: #1 Suspect*, *The Guilty*). The 95 % headline of round 1 included the matcher's own
  past answers.
- **63 of 73 unseen writes are graded only by db-auto labels.** Eight db-auto rows (six of them
  Reacher) convert at -6 to -21 % runtime; five Reacher rows sit at -16 to -21 %, the signature of another
  narration. The 25 % tolerance cannot
  tell, and nothing independent says whether they are right.
- **Mutation:** `EMBEDDED_SCORE_EDGE`, `PIN_GIVE_UP_AFTER` and `ARBITRATE_BELOW` have no effect on
  the corpus or the adversarial cases. No single grade-gate move produces a wrong write: the runtime
  tolerance, not the grade, stops wrong picks on this corpus.
- `runtime_ok` returns True when the catalog runtime is 0, so such a book would convert unchecked
  (no current row does; the bench now fails on one).

## [0.22.0-dev1] - 2026-11-16

**A permanent test programme for the matcher.** No app behaviour changed: this release builds the
instrument, not the fix. `python -m tests.matchbench` replays the owner's whole 123-row library and 42
adversarial cases through the real matcher, offline, against the frozen catalog, and prints a
scoreboard with five stages: corpus admitted, retrieval recall, pick accuracy, grade safety, and
explanation. The suite enforces its gate: a wrong answer at HIGH outside the known-defects list, a
recall or pick regression, an explanation that contradicts its grade, or any per-row decision change
not accepted with a written reason fails the build. See [docs/match-testing.md](docs/match-testing.md).

### Added
- `tests/matchbench/`: corpus (imported from the state DB, ingest rows included, so all 123 rows are
  graded instead of 91), labels with provenance (owner, pin, review, db-approved, db-auto), the
  adversarial suite with its catalog model, known defects, and the accepted baseline.
- Pinned rows are matched without their pin and scored against it: 13 of 15 owner pins are found.
- `refresh` (fill cache gaps, additions only), `drift` (re-fetch everything live, report what would
  move), `import`, `accept`, `calibrate`.
- `tests/test_matchbench.py`: the gate, plus tests of the instrument itself. Deliberately broken
  matchers (dropped query variants, a reckless grade, a reversed tie-break) must each be caught;
  output must be identical under different hash seeds.
- CI prints the scoreboard as its own step.

### Found, not fixed (the owner decides)
- **Wrong at MEDIUM:** *World War Z* gets the 5.98h abridged edition, though the 12.15h Complete
  Edition matches the files. *The Sentinel* gets a 6.05h edition; the 10.65h one matches. Cause:
  by contract, the files' runtime never feeds the pick.
- **Wrong at LOW:** *Private Moscow* gets *Private Monaco*. *King and Maxwell* gets half of a split
  edition. *Jack Reacher's Rules* gets the omnibus that contains it.
- **Retrieval misses on owner pins:** *Private: #1 Suspect* ("No 1") and *The Guilty* ("The Guilty
  Will Robie, Book 4" finds nothing).
- **Right but graded LOW (ties):** *Red Rising* ties its "(Part 1 of 2)" dramatization. *The Subtle Art…*
  ties a Gujarati edition tagged English. A study guide ties the real book. Two narrations tie.
- **Foreign libraries:** a German folder picks the English translation over the exact German title,
  because the language penalty applies whatever language the library is in.
- **Torrent noise:** "Chapterized" is stripped for searching but not for scoring.
- **An ASIN in the name is ignored** when Audnex has no record, even if the search itself returned
  that ASIN.

### Catalog cache
- 111 additions, 0 modifications (300 responses). Two frozen Audnex `None` answers were confirmed 404s.


## [0.21.0] - 2026-11-16

Five audit batches, one release. Each batch was its own pass with a green suite, and the matcher
changes were verified against the real 123-book library rather than argued about.

**The database stops losing things.** A re-save no longer wipes a book's match evidence, a pinned
book's cover is found again, and the database runs in WAL mode. Backups change with it: `-wal`/`-shm`
now sit beside the file while the app runs, so copying `audiobind.db` alone is not a complete backup —
stop the app first, or use `sqlite3 audiobind.db ".backup copy.db"`.

**An encode can no longer leave a half-written book.** Publishing is atomic across filesystems,
ffmpeg's stderr goes to a file so a full pipe can never block an encode, the duration check now catches
a dropped 15-minute file in a ten-hour book (it used to allow twelve minutes of drift), and zero-length
chapters are dropped in every tier.

**The pipeline stops redoing work.** A published file is honoured whatever the row's status, the work
directory keeps its name across restarts, a LOW folder match is re-checked against the audio's own tags,
and a failed second format rolls the first back out of the library.

**The matcher stops trusting a single candidate.** A window-only match can no longer reach MEDIUM,
coverage now measures the candidate it gates, a dead ASIN pin gives up after three checks, and an
adaptation nobody asked for loses to the plain edition of the same book — which put four Riyria books
back on their real editions at HIGH.

Plus the audit's tail: a non-object catalogue answer is a failed lookup instead of a crash, a GET on a
POST-only route answers 405 with `Allow`, an unknown `/api` path answers a JSON 404, and the app reports
the version it was actually built as.

The batch-by-batch detail follows.


### [0.21.0-dev14] - 2026-11-16

Support modules and the web layer: two fixes, two containment/regression proofs. The rest of the
audit entries for these modules were already handled or did not hold up.

### Fixed
- **A catalog answer that isn't a JSON object no longer crashes the lookup.** When Audible or
  Audnex answered with a bare list or string, `search`, `book`, `chapters` and `product_images`
  called `.get` on it and raised. `_get_json` now treats any non-object body as a failed lookup.
  It is not cached and not retried. The Discover queries still report it as "could not reach the
  catalog", not as "nothing found".
- **A GET on a POST-only route is now 405 with `Allow: POST`.** Before, only `/logout` and the
  connection tests did this. A GET on `/api/account`, `/api/unit`, `/api/settings`,
  `/api/control`, `/api/library/abs-layout` and the wishlist actions rendered the page shell
  instead. One table (`POST_ONLY_ROUTES`) now covers them all.
- **An unknown `/api/...` path now answers a JSON 404**, not the HTML page.

### Tests
- The "Needs you" runtime group sentence is pinned at 35 % and 40 %, not only 25 %. The sentence
  already showed your configured tolerance. The new pin catches a reworded advice sentence that
  would silently stop the swap.
- `/cover?path=` containment is proven over HTTP. Traversal, absolute paths, NUL bytes and a
  `cover.jpg` symlinked out of the output tree all get a 404 and never serve the file. The path is
  only ever a key into the state DB.

### [0.21.0-dev13] - 2026-11-16

Picking the right edition when an adaptation is in the running, gated on the same regression run.

### Fixed
- **A plain edition beats an adaptation you didn't ask for.** 0.21.0-dev12 stopped the GraphicAudio
  dramatization from auto-converting, but it still won the pick. When the catalog also returned the
  plain edition, the two tied (same score, title 1.0). The tie went to the dramatization, and the
  tie drove the margin to 0. An adaptation the folder doesn't ask for is now handled the way a
  knockoff is: it never ranks above the plain edition of the same book, even when its "Book 1"
  subtitle out-scores the plain "Volume 1". It also never counts as that edition's rival for the
  margin, so the plain edition can reach HIGH. The reverse also holds: a folder that names an
  adaptation (`[Dramatized Adaptation]`, `GraphicAudio`, `Full Cast`, ...) gets the adaptation over
  the plain edition. An adaptation found with no plain edition beside it is still offered, still
  capped at MEDIUM.
- **"Title - Series, Book N" folders find the bare title.** A trailing ` - <Series>, Book N` tail
  (also ` - <Series> - Book N`, ` — <Series> Book N`, Volume / Vol.) is now dropped as an extra
  title reading. This is what finds the plain *Rise of Empire* for a folder whose misspelt author
  ("Micheal") finds nothing.
- Regression run (`docs/match-after-tiebreak.csv` against `docs/match-after-adaptations.csv`): four
  rows changed, all Riyria.
  - *Rise of Empire*: B09P49F6J7 MEDIUM → B0081IIZ6Y HIGH (margin 0.978 → 0.572).
  - *Theft of Swords*: B09PQ951KX MEDIUM → B007KSJKI8 HIGH (margin 0.022 → 0.519).
  - *Heir of Novron*: B09P4BYYX5 LOW → B008UCYCSQ HIGH (margin 0.058 → 0.269).
  - *The Crown Tower*: B00DZ0G088 LOW → HIGH, same ASIN (its dramatization had tied it; margin
    0 → 0.378).

  Tiers: HIGH 69, MEDIUM 9, LOW 6, NONE 7.

### [0.21.0-dev12] - 2026-11-16

Audiobook adaptations, gated on the same regression run.

### Fixed
- **An adaptation the folder didn't ask for is never HIGH.** Three Riyria Revelations folders,
  originally converted from the plain Tim Gerard Reynolds editions, now matched the GraphicAudio
  dramatizations. *Rise of Empire* did so at HIGH. Its catalog search returned the dramatization
  alone (the folder misspells the author "Micheal", so the author search finds nothing), which
  gave it a margin of 0.978. A catalog hit whose title or subtitle says *Dramatized Adaptation*,
  *GraphicAudio*, *Graphic Audio*, *Full Cast* or *Audio Drama* is now capped at MEDIUM, as a
  foreign-language hit is. The exception is when the folder name, the scanner's title reading or
  the embedded-tag title carries any of those markers. With the default `AUTO_CONVERT=high`, such
  a hit waits for your click instead of converting unseen. It is not dropped to LOW, because title
  and author do match. The panel note reads "catalog hit is a Dramatized Adaptation and your folder
  does not say so", and the match evidence stores the phrase (`unasked_adaptation`). An ASIN you
  pin is never affected.
- Regression run (`docs/match-after-adaptations.csv` against `docs/match-after.csv`): one row
  changed. *Rise of Empire - Riyria Revelations, Book 2* went from HIGH to MEDIUM on B09P49F6J7
  (title 1.000, author 0.944, margin 0.978). No ASIN changed. Tiers: HIGH 65, MEDIUM 11, LOW 8,
  NONE 7.

### Measured, not changed
- **A title reading without the " - Series, Book N" tail.** Searched live, the bare titles do
  return the plain editions. But each then ties its dramatization exactly (both score 1.0, both
  Audnex-corroborated). The tie-break keeps the dramatization, and the tie brings the margin to 0.
  All three books went to LOW on the dramatization and none switched to the plain edition, so the
  reading was not kept. The fetched responses stay in `docs/match-catalog-cache.json`.
- **Theft of Swords and Heir of Novron already retrieve the plain edition.** It loses on score:
  the dramatization's subtitle "Riyria Revelations, Book 1" matches the folder's "- Book 1" better
  than the plain edition's "Volume 1". Those two stay at MEDIUM (margin 0.022) and LOW.

### [0.21.0-dev11] - 2026-11-16

Matching, gated on a before/after regression run over the real library.

### Added
- **Match regression harness.** `docs/match-regression.py` grades every library row of a state
  database with the matcher, against a frozen catalog (`docs/match-catalog-cache.json`), so two runs
  see the same Audible data and the diff measures the code. Ingest rows and keyed part-bucket rows
  can't be rebuilt from the database alone; they are skipped and each one is listed. The baseline
  from 0.21.0-dev10 is `docs/match-baseline.csv`, and this release's run is `docs/match-after.csv`
  (91 books graded, 32 skipped). Before: HIGH 66, MEDIUM 11, LOW 7, NONE 7. After: HIGH 66,
  MEDIUM 10, LOW 8, NONE 7. No book changed ASIN. One changed tier, listed under Fixed.
- **Matching fixtures** (`tests/test_match_fixtures.py`), written before the fixes: Dune vs Dune
  Messiah, summarized and study-guide knockoffs, a German edition, a box set named for its series, a
  series echo, an author-less folder. Cases that still fail are listed in `KNOWN_GAPS`, and the test
  checks that they still fail. A fix has to promote its case out of that list.

### Fixed
- **A window-only match is never MEDIUM.** HIGH already refused a catalog title that is only one run
  of words from the folder name (under 60% of it). Both MEDIUM branches allowed it, and MEDIUM is
  one setting away from converting automatically. Such a match is now LOW. A foreign-language hit can
  still reach MEDIUM, its cap. In the library, *Heir of Novron - Riyira Revelations Book 03* moves
  from MEDIUM to LOW on the Dramatized Adaptation (B09P4BYYX5). That title covers 3 of the folder
  name's 6 words, and its subtitle supplied the rest of the score.
- **A dead ASIN pin gives up after 3 checks in a row.** An ASIN you set that has no catalog data
  used to hold the book in review with the same message on every re-check, forever. Now, on the
  third check in a row with no catalog data, the book is matched normally and graded normally. It
  gets a note that the pin was set aside, and it is never converted automatically: you asked for one
  edition, and the search may have found another. **Convert anyway** still works. The pin is still
  tried first on every check, and the count goes back to zero when the pin works again, when you set
  an ASIN (the same one again counts), or when you unlock it. The count is stored in the database
  (new `units.pin_failures` column), so it survives a restart, and a re-check never resets it.
- **Window coverage measures the same candidates as the score it describes.** It used to read the
  subtitle even when the title floor score did not, because the title alone was under
  `SUBTITLE_GATE`. This had no effect today, because `TITLE_FLOOR` and `SUBTITLE_GATE` are both 0.60.
  The two no longer have to stay equal.

### Measured, not changed
- **The title/author blend.** `t_sim` (weighted Dice) and `a_sim` (SequenceMatcher with containment)
  are on different scales. Across the 791 scored candidates with an author, `a_sim` is bimodal (330
  are exactly 1.0, the 10th percentile is 0), while `t_sim` is spread out (mean 0.47, sd 0.29).
  Four recalibrations changed no book's tier or pick: author scored with `title_sim`, 0.70/0.30,
  0.75/0.25, and z-scoring `a_sim` onto `t_sim`'s distribution. The blend only ranks candidates and
  sets the margin, and `grade()` gates each score on its own. The blend stays at 0.60/0.40.

### [0.21.0-dev10] - 2026-11-16

Pipeline flow.

### Fixed
- **A LOW folder match is re-checked against the audio files' own tags.** An ingest folder name is a
  release name and can match the wrong book at LOW. The embedded-tag retry only ran when the folder
  matched nothing, so that wrong match stood. It now runs on LOW too. The tags' match replaces the
  folder's only when it grades higher, or at the same tier scores at least 0.10 better. Otherwise the
  folder match stays, and a different book the tags pointed to is named in a note. "matched on the
  audio file's embedded tags" now appears only when the tags' match was actually used.
- **A crashed encode's work folder is found and removed.** The folder was named from Python's
  `hash()`, which changes with every process, so after a restart the same book got a new folder and
  the old one stayed in `WORK_DIR` forever. The name is now a stable SHA-1 prefix of the book's key,
  and the folder is emptied before each encode, so a crashed run's partial file can never be taken
  for new output. Folders left by older versions are not removed automatically; once no encode is
  running, anything in `WORK_DIR` can be deleted.
- **A published file is never encoded twice or forgotten.** Two cases still encoded a duplicate into
  the current layout. One: a `ready` row (its file was already published) whose file sits under an
  older layout. Two: a converted book that a re-check moved to review or held. That re-check also
  cleared the row's output path while the file stayed on disk. Now any row whose recorded file still
  exists is left unencoded, a re-check keeps the output path, and such a row is recorded `ready`
  ("already published") when it would otherwise convert. A `converted` row is still left exactly as
  it was. **Convert anyway** still re-encodes.
- **M4B + MP3 publishes both files or neither.** Both formats already encoded before either was
  published. But if the mp3's publish failed (say, the disk filled during a cross-filesystem copy),
  the m4b stayed in the library, and the next scan took it as already published, so the mp3 was never
  made. A failed publish now removes the files, `cover.jpg` and empty folders that this attempt
  created. Nothing that was there before is removed.

### [0.21.0-dev9] - 2026-11-16

Encode correctness.

### Fixed
- **A finished book reaches the library whole or not at all.** Publishing moved the encode with
  `shutil.move`, which across filesystems is a copy and a delete: a copy that died (disk full, I/O
  error) left a truncated m4b at the library path. A cross-filesystem publish now copies to a
  temporary file in the destination folder, fsyncs it and renames it into place; any failure removes
  the temporary file and leaves the old file (if any) untouched. `cover.jpg` is written the same way,
  and only once the audio is in place. On one filesystem it is still a single rename.
- **A chatty ffmpeg can no longer hang an encode.** ffmpeg's stderr went to a pipe drained by a
  thread; if that reader stalled, the 64 KB pipe filled and ffmpeg blocked forever. stderr now goes to
  `ffmpeg-stderr.log` in the work folder and its tail is read after ffmpeg exits, so the failure
  message still carries the reason. The drain thread is gone. Stop still stops.
- **No zero-length chapters.** An Audnex chapter with `lengthMs` 0 (or two chapters on one offset), a
  source file that measured 0 s in per-file mode, or an embedded chapter tag past the end of its file
  each produced a chapter with `start == end`. Such chapters are now dropped; the chapter before
  still runs to where the next one starts.

### Changed
- **The dropped-file check is tighter.** The merged output must match the summed source durations
  within 30 s or 0.2% (72 s on a ten-hour book). The old allowance was 2 minutes or 2% (12 minutes
  on ten hours), wide enough to pass an encode that had lost a whole 15-minute file.

### [0.21.0-dev8] - 2026-11-16

Data safety in the state database.

### Fixed
- **A re-save no longer wipes a book's detail.** Saving a row with an empty `detail` used to replace
  the stored one, so any caller that built a fresh row lost the match evidence, the catalog cover URL
  and the re-check banner flag without a word. An empty `detail` now means "not supplied" and the
  stored blob is kept; clearing it on purpose is `State.clear_detail(path)`. No code path cleared it
  that way today. `alternates` is left as it was: its only writer is the matcher, which always stores
  a JSON list (`[]` when there are none), never an empty string.
- **A pinned book's cover is found again.** `detail_for_asin` only looked at the matched ASIN, so a
  book pinned with an ASIN override but never matched had no detail, and the cover proxy had no image
  URL for it. It now looks at the matched or pinned ASIN, as `has_asin` already did.

### Changed
- **The database runs in WAL mode** (`synchronous=NORMAL`, 30 s busy timeout). Reads and writes no
  longer block each other inside SQLite, so the app's lock is held for less time. An existing database
  converts by itself on first start and stays converted. **Backups:** `audiobind.db-wal` and
  `audiobind.db-shm` now sit next to `audiobind.db`. While the app is running, recent writes may live
  only in the `-wal` file, so copying `audiobind.db` alone is not a complete backup. Stop the app first
  (SQLite then folds the `-wal` back in), or take a live copy with `sqlite3 audiobind.db ".backup copy.db"`.

## [Unreleased]

- The ASIN link opens the right Audible page again — the old address form stopped working.
- The Settings number-field unit labels read correctly now ("1 credit", "1 book", not "1 credits").
- A non-English listing no longer skips the title, author and margin checks: it has to clear them like any other, and is then capped at MEDIUM — so a weak foreign hit grades LOW instead of MEDIUM.
- The "why this match" panel names the grade it was given and the margin behind it, and the big number reads "title-only score" when your folder names no author.
- A runner-up with the same score but a different author is no longer called "another edition" — the caption says to check which one you have.
- A title that only contains another one no longer scores as a near match: "Dune" inside "Dune Messiah" and "Blue Moon" inside "Once in a Blue Moon" used to score 0.85 on that alone. Containment now counts by the share of words covered, and only when the shorter side has two words or more.
- Titles are compared word by word now, not as plain strings: a leading "The" / "A" / "An" does not count against a match ("Midnight Line" is "The Midnight Line"), small words like "of" count less than real ones, and a typo still scores ("Steeleart" vs "Steelheart").
- A subtitle can no longer earn the title credit by itself. It only counts once the catalog title does, so a "…Hunting Lee Child's Jack Reacher" subtitle never makes a stranger's book a match for "Lee Child". A catalog title with an "aka" in it is scored by each of its names too, so "Count to Ten" matches "Count to Ten aka Private Delhi".
- The catalog search asks for the cleaned-up title as well as the name on the folder. Audible's title search is strict, so "Private 20 - Private Dublin" found nothing and the pick came from an author-only search. The search now also asks for "Private Dublin", the title without rip noise ("chapterized", "64kbps", "read by …"), and title plus author. When every title search comes back empty it makes one looser keyword search. "Private 18 Private Rome" becomes "Private Rome" too.
- Folder and file names are read more carefully: "13 Hours" and "3 Body Problem" keep their number, a loose library file loses its ".m4b" in the title, "(Read by Jeff Hays)" is taken as the narrator rather than the author, and "Dungeon Crawler Carl - 04 - The Gate of the Feral Gods" is read as series, number and title, not as an author called "Dungeon Crawler Carl".
- When both sides of "Past Tense - Lee Child" look like a name, the catalog decides which one is the author: both readings are searched and the one that finds the better book wins (a tie keeps the folder's order). The swapped reading is only searched when the folder's own reading finds nothing convincing (best score under 0.90), so a confident match never pays for a second set of searches.
- A catalog title with a narrator or edition tag no longer hides the book: "Lock In (Narrated by Wil Wheaton)" matches a folder named "Lock In" (the tag is ignored on the catalog side, as it already was on the folder side).
- An ASIN in brackets in a downloaded torrent's name ("In Too Deep [B0CLGF5CFH]") is no longer thrown away with the other tags. It is looked up and, if its title matches, added as a candidate. It is graded like every other candidate and never pinned.

### Added
- **The watcher budgets the account instead of only obeying the site's moment-to-moment answers.** A
  freeleech wedge is never refunded and a tracker account has a limited number of unsatisfied
  snatches, so four new live settings (Settings > Watcher, no restart; `0` = no limit, and for the
  reserve, none): `WEDGE_MAX_PER_CYCLE` (default 1), `WEDGE_MAX_PER_DAY` (default 3), `WEDGE_RESERVE`
  (default 1) and `WATCH_MAX_UNSATISFIED` (default 0). The operator sets them; nothing is inferred.
- **A wedge ledger.** Two additive columns on the wishlist table record each credit the watcher
  spends and when. The per-day cap and the reserve are counted from that ledger only - the site's own
  wedge count is deliberately not read, since no documented endpoint exists to read it.
- **Unsatisfied snatches are counted from qBittorrent.** One read of the category per cycle: a torrent
  the watcher added that is below 100% or below a 1.0 ratio is unsatisfied; one qBittorrent no longer
  has is not. At `WATCH_MAX_UNSATISFIED` the cycle holds like the incomplete-download guard does,
  independently of it.
- **The watcher panel says where the wedges stand**, e.g. "Wedges: 1 spent in the last 24 hours, 2 left
  of today's allowance, 1 kept in reserve." With no freeleech parameter it says no credits are ever spent.

### UI quick wins
Calm the page, one primary per view; no new features and no layout changes.
- **Easier to read.** The dimmest label colour is lighter, the Review dots no longer pulse, and the Held
  dot is amber like the rest of the app.
- **Problem rows are one line.** The reason under a book is cut to a single line with the full sentence
  in its tooltip, and the shelf starts collapsed unless you opened it this session.
- **The rail only shouts when there is something to see.** Review, Held and Failed turn amber only when
  their count is above 0; the Series count is no longer amber.
- **Fewer buttons that do nothing.** Pause after this book and Stop now appear only while a book is
  encoding (Resume still shows when paused). Dry run is neutral until it is on.
- **One primary per view.** Scan, Retry now and Get this are secondary; Convert anyway is the one amber
  action for a held book. "Scan now" is now **Scan for changes** and "Re-check all" is **Re-match all...**.
- **Library page is titled "Library"**; the rail already carries the name.
- **No more empty boxes.** The Held glyph and the lock chips no longer use characters some fonts lack
  ("Locked by you" / "Unlocked" in plain text).
- An opened detail panel scrolls clear of the sticky header, and the encode strip's speed, ETA and
  book title now update live.
- Removed `docs/deploy-0.20.0.sh`, which tripped the repo's own no-addresses guard (still in history).

### Needs your review
One list for everything that is waiting on you, instead of the same books twice.
- **The Needs-Attention shelf is gone.** The library now opens on **Needs your review** whenever something is
  waiting: the problem books, grouped by reason (Failed, Held, Stopped, Review), with the reason
  explained once per group instead of once per row. When nothing needs you, it opens on All with one
  all-clear line.
- **A short reason per row.** A new **Why** column says what is wrong in a few words ("Damaged files",
  "Runtime 73% long", "Not on Audible", "Low match") plus the numbers behind it, instead of a paragraph
  under the title. The full sentence is still in the row's tooltip and in the detail panel.
- **Match is easier to read.** For books that need you it shows the confidence word next to its meter;
  for books already converted it shows the series position.
- **The age is a relative age**, never a date ("7d", "4h"), and it lives in the row's tooltip and the
  detail panel now that the column is gone.
- **One way in.** The rail has one triage entry, Needs your review, instead of a separate Review / Held /
  Failed block, and the chips read Needs your review / Review / Held / Converted / All.
- **The view names itself.** The page heading and the tab title read **Needs your review · 27**, so it is
  obvious which view you are in - **Library** for All, and the status name for a single filter.
- **Length and Waiting are gone from the table.** Length repeated the runtimes the Why column already
  shows for a held or review book, and Waiting's coloured dot repeated the group heading. The age is
  still there when you hover a row ("Held · 7d") and in the detail panel.
- **The table is Book · Why · Match**, and the Book column now takes the space the dropped columns
  freed, so long titles are no longer cut off while a wide column sits empty.
- Fixed: a held book with damaged source files was told "that gap usually means a different edition".
  It now leads with the real cause, e.g. "One of your 18 source files can't be read, which probably
  explains why your files run 1.38 hours when Audible lists 7.72 for this edition (82% shorter)."
- Fixed: a long status label could squeeze the age out of the row. The label truncates now, never the age.
- Fixed: paths in the rail footer wrap at a slash instead of mid-word.

### The watcher settings live in the app
- **No container edit needed.** The tracker URL, session cookie, cookie name, search path, body, method,
  encoding and category, download path and parameter, freeleech parameter, user agent, VIP, the
  qBittorrent URL, user, password and category, and the downloads-in-progress limit are all editable on
  the Watcher tab, saved in the app's own database.
- **You can see where each value comes from.** A value saved in the app wins over the container's
  environment, each field says which of the two it is using ("set here" / "from the container"), and
  **Reset to container value** puts it back.
- **Test qBittorrent** and **Test tracker** check the values you just typed and say what went wrong in
  plain words, instead of leaving you to find out from an empty cycle.
- **Secrets stay out of the page.** The session cookie and the qBittorrent password are never shown back:
  the box only says whether one is set, and saving with it empty keeps what is already there.
- Fixed: the tracker client used to be built once and kept forever, so a new session cookie or URL never
  took effect. It is rebuilt when those settings change.
- Settings that only make sense for an unusual setup (`TRACKER_PROXY`, `TRACKER_HOME_IP`) stay in the
  container and are listed on the Advanced tab, so it is clear where they live.

### Settings has tabs
- The page was one long column; it is now **Library**, **Watcher**, **Account** and **Advanced**, with one
  save button, and the tab you are on survives a refresh (`/settings?tab=watcher`).

### Changed
- **The budget fails closed.** If qBittorrent cannot be read, no credit is spent that cycle; books that
  are already free still go through. A torrent that is already free never consults the budget. A row a
  budget refuses is left wanted with the reason in its note, and the cycle log gains "N skipped for the
  wedge budget" when there are any. A dry run reports what it would have spent and never writes the ledger.
- A cycle now makes one read-only qBittorrent request even when there is nothing to send.

## [0.20.0] - 2026-11-15

First-run polish from a real fresh install.

### Changed
- **The deprecated access token no longer greets a new user.** The template's `AUTH_TOKEN` field moves
  behind the Advanced toggle and its description now leads with the upgrade case: an install that
  still signs in with a token keeps working, and a new install leaves it empty and creates its
  account on the setup page. The variable, its masking and the sign-in behaviour are unchanged.
- **Audio channels default to 2 (stereo), not 1.** Defaulting to mono silently discarded the source
  channel layout, which contradicted "a richer source keeps its own bitrate". `AUDIO_CHANNELS` (the
  config default, the template, `docker-compose.yml` and `docs/configuration.md`) now defaults to
  `2`; `AUDIO_CHANNELS=1` still wins when set, and still halves the file size.
- **The Unraid template is pinned to the release tag** (`ghcr.io/stinger303/audiobind:0.19.0`, not
  `:latest`). Unraid reuses a matching local tag instead of pulling, so an install made once kept an
  old build on every reinstall. `docs/PUBLISHING.md` now has a release step that bumps the
  template's tag and `<Changes>`.
- **The Series shelf shows a series you own one book of.** The shelf used to need two of your books;
  it now gates on the Audible catalog: a series whose listing has two or more numbered entries gets
  a card whatever you hold, so the series you own one book of and did not know was a series
  appears. A series the catalog lists with exactly one entry is a one-off and gets no "1 of 1
  owned" card. Until a listing is fetched the card says "fetching series size" and never guesses
  a total. When the catalog has no listing, or cannot be reached, only a series you hold two or
  more books of stays. Series with two or more of your books sort before single-book ones.
  Every series you hold now queues a catalog lookup (at most one a day each).
- **A book row looks and acts expandable.** The row has a pointer cursor and a chevron that turns
  to point down when its details are open. It is reachable by keyboard (`tabindex`, `role="button"`,
  `aria-expanded`); Enter and Space toggle it. The kebab menu, buttons and links in the row still
  do only their own job.

## [0.19.0] - 2026-11-15

The first public release since 0.18.0: a first-run checklist, Audiobookshelf folder names with a
previewed migration, honest delete semantics for torrent-sourced books, and the fixes from the 0.19
release audit.

### Changed
- **Sign-in lockout also has a global budget, and counts IPv6 per /64.** On top of the unchanged 5
  failures per address in 10 minutes, at most 30 failed sign-ins from all addresses together are
  allowed in that window, and an IPv6 client is counted by its /64 (an IPv4-mapped address as its
  IPv4 address). A successful sign-in clears that client's failures from both budgets.
- **Upgrade notes for the folder layout.** `docs/install.md` and `docs/configuration.md` now say that
  converted books stay in their old folders after upgrading, that **Match Audiobookshelf layout**
  should run before any Re-check all / Retry / Convert anyway on converted books, and that
  Audiobookshelf may treat a renamed folder as new and lose listening progress.
- **New conversions follow the Audiobookshelf folder convention.** `Author/Series/Book/` or
  `Author/Book/`. Every author is now in the author folder, joined with ` & ` (only the first was
  used before). A series book is always filed under its series folder: `<seq> - <title>` with a
  sequence, plain `<title>` without one (a series book with no sequence used to fall back to
  `Author/Title/`, which Audiobookshelf reads as a standalone). The sequence is no longer zero
  padded (`3 - Title`, not `03 - Title`). File names, path sanitising and the `OUTPUT_ROOT`
  containment check are unchanged; no narrator braces or ASIN brackets are added (the tags carry
  them). Existing books are not moved by a scan.
- **Delete works on ingest books; the torrent keeps seeding.** Delete on a torrent-sourced book
  used to be refused outright, even though the converted `.m4b`/`.mp3` in the output folder is
  Audiobind's own file. It now opens the normal confirm modal ("Remove from Audiobind?", button
  **Remove from library**), removes only the converted copy (same `OUTPUT_ROOT` guard and
  missing-file handling as a library delete) and forgets the row. `/ingest` is never touched:
  `POST /api/unit` answers `source_kept: true` with the reason "the files are a torrent that is
  still seeding in qBittorrent", plus `dismissed: true`. Confirmation is still required, and a
  library delete is unchanged.

### Added
- **Settings > Library: Match Audiobookshelf layout.** Moves books converted under the old naming
  into the new layout, on request only. **Preview** (`POST /api/library/abs-layout`
  `{"dry_run": true}`) returns every planned move and every skipped book with its reason, and writes
  nothing. **Apply** (`{"dry_run": false, "confirm": true}`, behind the confirm modal) moves each
  book folder (a same-filesystem rename, else `shutil.move`), renames just the file when only the
  file name differs, updates the row's output, removes folders left empty, and records every
  from/to in `STATE_DIR/abs-layout-<UTC timestamp>.json`. Never overwrites: skipped when the
  target exists, the source is missing or outside `OUTPUT_ROOT`, another row shares the folder, or
  the folder holds another book's audio. One failure is reported and the run carries on; refused
  while a book is encoding. The card warns that Audiobookshelf may treat a renamed folder as a new
  book and lose its listening progress.
- **Removed ingest books stay removed.** A new `dismissed` table remembers the state key of each
  ingest book you removed, and the scan skips it before it is checked, prefetched or converted, so
  the still-seeding torrent is not converted all over again. A dismissal is forgotten once its
  folder (or single file) is gone from the ingest folder, so the same torrent re-added later
  converts as new. Pruning only happens while the ingest folder is enabled and reachable: an
  unmounted or disabled ingest folder never forgets a dismissal.

### Fixed
- **Delete only removes an output folder Audiobind wrote.** A book whose output path already existed
  is stored `ready` (already published) with that file as its output, and Delete used to remove the
  whole folder anyway. The output is now removed only for a `converted` row, and only when the path
  recorded with the conversion matches the row's output. Any other row is forgotten and its folder
  left alone: `output: "kept"`, `output_kept_reason: "that folder was not created by Audiobind"`. The
  `OUTPUT_ROOT` and shared-folder guards are unchanged.
- **A failed output removal is a failed delete.** When the converted copy could not be removed,
  Delete still forgot the book and answered `ok: true`. It now keeps the row (an ingest book is not
  dismissed), answers 500 with `ok: false` and the reason, and the toast shows it.
- **Re-check no longer re-encodes a converted book into the new layout.** A re-check (Re-check all,
  Retry, a per-book Re-check) only tested whether the book's NEW path existed, so after the
  0.19.0-dev14 layout change every series or multi-author book was encoded again: hours of CPU, a
  duplicate copy and an orphaned old folder. A `converted` row whose file still exists is now left
  untouched, with the log line `already converted at <old path> - run Match Audiobookshelf layout to
  move it`. **Convert anyway** still re-encodes; it is the only action that does (`reencode`, a flag
  separate from the scan's force).
- **The title score is whole-string again; a window of the folder name is no longer an exact
  match.** This replaces the best-window `title_sim` above, which gave 1.0 to any catalog title
  equal to one run of the folder name's words: `Dune Messiah` picked `Dune` at HIGH when only Dune was
  returned, and tied the right book at 1.0 when both were. `title_sim` is now the best whole-string
  score over a few readings of the folder title: as is; without `[...]`, `{...}` and `(...)` groups;
  without a leading `NN - ` / `NN. `; and `<X> NN - <Y>` reduced to `<Y>` when X and Y are alike.
  `Dungeon Crawler Carl 01 - Dungeon Crawler Carl` still scores 1.0 and grades HIGH; `Dune Messiah`
  against only `Dune` is MEDIUM, and beats `Dune` at HIGH when both are returned. Equal scores are
  broken by the raw title, then the runtime. The best-window measure is kept only for the title
  floor, and a pick that only reached the floor through a window covering under 60% of the title is
  never HIGH. The `Private` no-match cases are still refused.
- **A removed book stays removed during a scan or a queued action.** Deleting an ingest book while a
  scan was running, or while a Retry was queued for it, re-created the row and could convert the
  torrent again: the dismissal was only checked when the scan listed its books. The pipeline now
  skips a dismissed book on entry, again before converting (also after waiting for the encoder) and
  before writing its row. Delete is refused (409) while the book is waiting for a manual action. A
  deliberate Retry, Use this ASIN, Re-check or Convert anyway on a removed ingest book brings it back.
- **The healthcheck stays green while paused or during one long encode.** The heartbeat was only
  written between books, so a paused daemon or a single multi-hour encode read as stalled. It is now
  also written on every paused tick and, at most every 30 seconds, from the encode's progress.
- **Match Audiobookshelf layout hardening.** The target folder is checked against `OUTPUT_ROOT` again
  after it is resolved (a symlinked author folder could point outside it); a file-only rename is
  skipped when another book is filed in the same folder, like a folder move; the undo journal
  records each renamed file as it is renamed, so a later failure no longer loses the earlier ones;
  and the target is worked out from the book's own `metadata.json` (title, authors, series,
  sequence) where present, falling back to the row, so a migration files the book where a fresh
  conversion would.
- **Cover cache pruning is cheaper.** A prune asked the database once per kept cover whether a library
  book used it, all under the global State lock, and ran after every downloaded cover. The library's
  ASINs are now read once per prune (two queries), a download prunes at most every 25 new covers or
  10 minutes, and `units(asin)` / `units(asin_override)` are indexed.
- **Docs: Delete asks for confirmation in a dialog, not a typed word.** The README promised a typed
  confirmation; the modal has one **Delete permanently** button. The docs now say so.
- **The title score uses the same best-window measure as the title floor.** `title_sim` is now
  `floor_sim` (best run of the folder title's words against the catalog title or title + subtitle)
  instead of a whole-string comparison, so folder baggage around a correct title no longer drags it
  down: `Dungeon Crawler Carl 01 - Dungeon Crawler Carl` scored 0.85 against "Dungeon Crawler Carl",
  graded MEDIUM and went to Review; it now scores 1.0 and grades HIGH. The floor, the HIGH/MEDIUM/LOW
  thresholds and the knockoff, Audnex and runtime rules are unchanged, and the folders that must stay
  no match (`Private`, `Private London`, `Private: #1 Suspect`) are still refused.
- **The scan line says what is encoding.** A scan encodes eligible books inline and one encode can
  take a quarter of an hour, so `Scanning 37/41...` sat frozen and read as a hang. While a book is
  encoding the line now names it and shows its progress (`Encoding The Gate of the Feral Gods -
  43%...`); `Scanning n/m...` is only shown when nothing is encoding. The label is built server-side
  (`scan_label` in `/api/state`).

## [0.19.0-dev11] - 2026-11-15

The last three findings of the dev4 security audit.

### Security
- **Catalog and image reads are capped at 8 MB** (`catalog.MAX_BODY`, like the tracker client). An
  oversized answer is refused as a failure, not read into memory.
- **The cover cache is pruned** whenever a cover is written: covers whose ASIN is no longer in the
  library, a catalog-seen result, a series listing or the wishlist are removed, and the cache is held
  to 2000 covers (oldest unprotected first). A library book's cover is never removed.
- **`_attr` escapes `'`** as `&#x27;`. The CSP now also sets `object-src 'none'`, `base-uri 'none'`
  and `form-action 'self'` next to `frame-ancestors`. There is deliberately **no `script-src`**: the
  page is built on an inline script and inline `onclick=` handlers, so a `script-src` without
  `'unsafe-inline'` breaks every button and one with it protects nothing.

### Fixed
- `_start_manual` returned `None` on one refusal path; it now returns `""` like the others.

## [0.19.0-dev10] - 2026-11-15

A default User-Agent, and a 400 that says what to do.

### Changed
- **`TRACKER_USER_AGENT` now defaults to `audiobind/<version>`.** dev5 sent no User-Agent unless the
  variable was set, but a tracker can answer a request with none by HTTP 400 (proven live: no UA -> 400,
  any UA -> results), so a fresh install failed every search. An install that never set the variable
  now sends `audiobind/<version>`. A set value is still sent verbatim. The literal `none` (any case,
  spaces ignored) sends no User-Agent at all, so the anonymity option remains. urllib's own
  `Python-urllib` agent is still never sent, and the egress probe is unchanged.
- **An HTTP 400 with no User-Agent says so**, for search and download: "the tracker answered HTTP 400.
  Some trackers refuse requests with no User-Agent - set TRACKER_USER_AGENT". With a User-Agent the
  message is unchanged.

## [0.19.0-dev9] - 2026-11-14

The search document can be sent form-encoded, not only as JSON.

### Added
- **`TRACKER_SEARCH_ENCODING`** (`json` default, or `form`). `json` is unchanged. `form` sends the
  template as `application/x-www-form-urlencoded` `key=value` pairs: a list repeats its key, a nested
  object becomes `key[sub]`, booleans are `true` / `false`, numbers their decimal form, `null` is
  dropped, and the empty-value rule still omits a key that comes out empty. An unknown value stops
  startup with a message naming the variable.

## [0.19.0-dev8] - 2026-11-14

Finishes the rename: the search request and the qBittorrent category are settings now, nothing in the
code speaks one site's dialect. Plus two ideas adopted from a comparable tool.

### Changed
- **`TRACKER_SEARCH_BODY` replaces the built-in search request.** A JSON object with `{{title}}`,
  `{{author}}` and `{{category}}` placeholders (the category from `TRACKER_SEARCH_CATEGORY`), no
  default: the watcher stays off until it is set, and Settings > Watcher names it. Values are
  substituted into the parsed JSON, so quotes in a title cannot break the document. An object
  member or list item that is only placeholders and comes out empty (no author, no category) is left
  out. `POST` sends the document as a JSON body, `GET` as query parameters. The fixed
  English-language filter, sort order and page size are gone from the client; a site that needs them
  puts them in its template. `TRACKER_SEARCH_CATEGORY_PARAM` is removed (the template carries the key).
- **`QBIT_CATEGORY`** (default `audiobooks`) is the qBittorrent category torrents are added to; it
  replaces the hardcoded category and is shown on Settings > Watcher. Set it to your existing category.
- Example torrent names in the backlog, tests and verify page are neutral.

### Added
- **`WATCH_MAX_INCOMPLETE`** (default 10, `0` = off): a cycle that finds that many torrents of the
  qBittorrent category still below 99.9 % searches and adds nothing and logs one line. The
  `downloaded` flip and the library match are never held; a qBittorrent error while counting is
  logged once and the cycle carries on as before.
- **Format preference:** between candidates that already qualify, an m4b/m4a source is picked over an
  mp3. Series match, title score and the freeleech preference all rank above it.

## [0.19.0-dev7] - 2026-11-14

The acquisition client no longer knows which site it talks to. The site's URL, endpoints, session
cookie and category / freeleech parameters are settings you fill in; nothing in the code, the UI,
the logs or the new docs names a site.

### Changed
- **The client module is now `audiobind/tracker.py`** (no compatibility import). The client, error
  and backoff classes are `TrackerClient`, `TrackerError` and `TrackerBackoff`, and the freeleech
  decision is `freeleech_decision()`. The URL guard (`authorized_url()`) still refuses
  anything but the two configured endpoints, now compared against the configured values.
- **New settings, all optional and empty by default:** `TRACKER_URL`, `TRACKER_SEARCH_PATH`,
  `TRACKER_SEARCH_METHOD` (`POST` or `GET`), `TRACKER_SEARCH_CATEGORY`,
  `TRACKER_SEARCH_CATEGORY_PARAM`, `TRACKER_DOWNLOAD_PATH`, `TRACKER_DOWNLOAD_PARAM` (default
  `tid`), `TRACKER_FREELEECH_PARAM` (empty: never sent), `TRACKER_COOKIE_NAME`, `TRACKER_SESSION`,
  `TRACKER_VIP`, `TRACKER_PROXY`, `TRACKER_USER_AGENT`, `TRACKER_HOME_IP` and
  `TRACKER_EXPECTED_EGRESS_IP`. The watcher is on only when the URL, both paths, the cookie name
  and the session are set; otherwise it is off and Settings > Watcher names what is missing. A
  malformed URL, path, method or name stops startup with a message naming the variable.
- **Search results are read through one alias table** (title / name, author_info / authors,
  numfiles / files, filetype / format, free / freeleech, personal freeleech as a boolean or a
  datetime, and so on). Anything unrecognised is simply absent, never an error.
- **Wording:** the watcher, the Wishlist notes, the egress notices ("the tracker would see ..."),
  settings hints and log lines say "the tracker" and "a freeleech credit"; the membership setting
  is labelled "Premium member".
- The wishlist table's torrent-id column is now `tracker_tid`; existing rows are copied over on
  the first start (the old column is left in place).

### Upgrading
- **Set the endpoints.** The search path, download path, cookie name and category have no old
  variable to inherit from, so an existing install's watcher stays off ("not set: ...") until they
  are configured. The log and Settings > Watcher say which.
- **Renamed variables keep working** while the new name is empty, with one startup log line each
  (never the value): the six variables that existed before are accepted under their old names and
  report `<old> is deprecated, use <new>`. When both are set the new one wins.

## [0.19.0-dev6] - 2026-11-14

Documentation and repository polish for the public launch. No behaviour change.

### Documentation
- **README:** new "What you get" list and "Requirements" block after the intro; the wishlist
  lifecycle is described as it works (wanted, downloading, downloaded, then the row is removed once
  the converted book is in the library; not found and error rows stay until Retry or Remove);
  `/healthz` documented as the public liveness endpoint; a "Behind a reverse proxy" section for
  `TRUSTED_PROXY` + `TRUSTED_PROXY_IPS` with the dev5 migration; the Docker examples use `:latest`
  instead of the long-outdated `0.15.1` tag; "never deletes your sources" now says what is true
  (conversion never touches them, only the explicit Delete does).
- **Screenshots** retaken from the redesigned UI: library (`docs/screenshot.png`, same name for the
  Community Applications template), wishlist and Discover books. The two November 2 screenshots
  that nothing referenced are gone.
- **Template, CA profile and forum post:** removed the stale "AAC 64 kbps" and "input is mounted
  read-only" claims.

### Repository
- New `SECURITY.md` and a bug report issue form.
- Removed two unreferenced icons from other projects and the host-specific Unraid deploy scripts
  and template snapshot under `docs/`.

## [0.19.0-dev5] - 2026-11-14

Security-fix build from the 0.19.0-dev4 audit. Docker users: if you set `TRUSTED_PROXY=true`,
**also set `TRUSTED_PROXY_IPS`** (see Security) or your proxy's forwarded headers stop being
honoured.

### Security
- **Tracker requests no longer send a Python User-Agent.** urllib's default `User-agent:
  Python-urllib/x` was going out on every search and download, contradicting the documented
  behaviour. No User-Agent is sent unless `TRACKER_USER_AGENT` is set, then exactly that one. The
  same fix applies to the egress probe.
- **The environment's `HTTP(S)_PROXY` is no longer consulted** by the tracker client or the egress
  probe. Without `TRACKER_PROXY` the request goes direct; with it, only through that proxy.
- **A residential IP address and a LAN layout were removed from the repository**: tests now use
  documentation addresses, and the host-specific deploy/rollback scripts and the stored
  container-args file are gone (a test keeps the address out). `docs/PUBLISHING.md` describes the
  release steps generically.
- **Forwarded headers are only trusted from listed proxies.** New `TRUSTED_PROXY_IPS`
  (comma-separated IPs/CIDRs). `X-Forwarded-For`, `-Host` and `-Proto` are honoured only when
  `TRUSTED_PROXY=true` **and** the connecting peer is in that list; `TRUSTED_PROXY=true` alone no
  longer trusts anyone. **Migration:** add your reverse proxy's address, for example
  `TRUSTED_PROXY_IPS=172.18.0.0/16`.
- **The failed-sign-in limit holds under parallel requests.** Each attempt is counted before the
  password is checked and cleared on success, and the password hashing is bounded to a couple of
  concurrent runs. This covers the sign-in form, Bearer requests and Settings > Account.
- **Concurrent connections are capped** (`MAX_CONNECTIONS`, default 64; extra connections get a
  503), and request headers must arrive within 10 seconds in total.
- **The manual-action cap works again**: a manual action released its slot twice.
- **Sign out is POST-only** and goes through the same origin check as other POSTs.
- **The session cookie gets `Secure`** when the request arrived over https through a trusted proxy
  (`X-Forwarded-Proto: https`).
- **Legacy `AUTH_TOKEN` sessions end when the token changes**, restarts included.
- **The container refuses `PUID=0` / `PGID=0`** unless `ALLOW_ROOT=1` is set.
- **Control characters in a title or override** can no longer break publishing or put a line
  break in a folder name.
- **The template and compose file no longer say an empty `AUTH_TOKEN` means no sign-in.** With it
  empty the first visit opens the account setup page, which anyone who can reach the port can
  complete until someone does: finish setup right after the first start.

### Fixed
- **A blocked egress guard no longer skips local bookkeeping.** The qBittorrent progress step
  (`downloading` to `downloaded`) now runs before the guard and regardless of its verdict; it
  makes no tracker request.
- **`/healthz` is reachable without a session** once an account exists, for uptime monitors. It
  only ever answers `ok` or `stale`. Nothing else became public.
- **An audiobook with more than 255 chapters** no longer gets a malformed MP3 chapter list: the
  table of contents lists the first 255.

### Tests
- The User-Agent and proxy tests assert what goes over a real local socket. Added: slot release
  through the manual path, concurrent failed sign-ins, the connection cap and header deadline,
  trusted-proxy peers, sign out, the `Secure` flag, token-bound sessions, `/healthz`, the
  entrypoint's root refusal, the 300-chapter table of contents, control characters in names, the
  guard-blocked bookkeeping, and a check that the residential address never returns.

## [0.19.0-dev4] - 2026-11-14

### Fixed
- **The title floor compares against the best contiguous run of words, not the whole name.** A
  long, typo'd folder such as `Steeleart Reckoners Brandon Sanderson` scored 0.38 against the
  right book (*Steelheart*) and would have been refused; its best window `Steeleart` scores 0.95.
  The floor (still 0.60) now takes the maximum `sim` over every run of consecutive
  whitespace-separated words of the wanted title (the whole string is one of them). The held note
  quotes that window score. The wrong matches stay refused; HIGH/MEDIUM/LOW thresholds, knockoff
  rules, the Audnex tie-break and the runtime check are untouched; existing rows are not rewritten.

### Tests
- Steelheart regression, the three Patterson cases and `Partials` still refused, single-word
  titles unchanged, the note quotes the window score.

## [0.19.0-dev3] - 2026-11-14

### Fixed
- **A catalog hit with an unrelated title is no match, not a LOW match.** `Private`,
  `Private London` and `Private: #1 Suspect` had been adopted as *Step on a Crack*, *The Country
  Road Murders* and *Judge Stone*. If the best candidate's title similarity (the matcher's own
  `sim`) is below 0.60, the unit is now no match and goes to `held` with a note such as
  `no catalog match: closest was 'Step on a Crack' (title 0.18, needs 0.60)`. Candidates at or
  above the floor grade exactly as before (thresholds, knockoffs, Audnex tie-break and runtime
  check untouched). Library and ingest units share the rule. Existing rows are not rewritten;
  only new scans change.
- **A finished torrent no longer reads DOWNLOADING.** Each watcher cycle asks qBittorrent
  (one read-only `GET /api/v2/torrents/info`) for the progress of every `downloading` row's
  torrent; at 100% the row becomes `downloaded` ("downloaded - waiting for the converted book").
  `downloaded` is never searched again, still counts on the Wishlist badge and in "N books
  wanted", shows a DOWNLOADED badge, keeps Remove and has no Retry. The row is still deleted when
  the converted book lands. A qBittorrent failure is logged once and leaves the rows alone.

### Tests
- No-match cases for the three real books plus the two must-still-match cases; progress 1.0 / 0.4
  / no hash / qBittorrent error; `wishlist_due`, badge count and page render for `downloaded`.
  Not verified here: a live qBittorrent.

## [0.19.0-dev2] - 2026-11-14

### Fixed
- **MP3 argv put `-map 0:a:0` before the cover `-i`.** ffmpeg binds an output option that precedes
  a later input to that input and refuses ("cannot be applied to input url"). The mp3 command
  now lists every input first, then the maps. The m4b argv is unchanged.

### Changed
- The CTOC flags byte (0x03, top-level + ordered) is now documented in `id3.py`.

### Tests
- New structural test: no `-map` may appear before the last `-i`, for mp3 with and without a
  cover and for m4b. Not yet verified: a real ffmpeg run of the mp3 path.

## [0.19.0-dev1] - 2026-11-14

### Added
- **Output format: M4B, MP3 or both.** A new Settings choice (`OUTPUT_FORMAT`, default `M4B`, so
  existing installs change nothing). `MP3` publishes one `.mp3` per book (not one per chapter)
  encoded with libmp3lame at the same bitrate rules and channel settings, with the usual
  tags and the cover as an APIC frame. `M4B + MP3` publishes both in the same book folder, the
  m4b first; the unit's output is the m4b.
- **MP3 chapters.** ffmpeg silently drops chapters when it writes an mp3, so Audiobind now
  writes them itself (`audiobind/id3.py`): CHAP frames, one per chapter, plus a CTOC frame are
  appended to the ID3v2.3 tag ffmpeg wrote, every existing frame kept byte for byte. A file with
  no tag gets a fresh v2.3 tag; a v2.4, unsynchronised or extended-header tag is replaced by a
  fresh one rather than corrupted. ffprobe-based players (Audiobookshelf, Plex) read these
  chapters; Apple's Music/iTunes does not.
- Verification runs for mp3 as for m4b: an mp3 audio stream, duration within the usual tolerance,
  the chapter count, and the cover. A failing file is never published.

### Behaviour
- With `M4B + MP3`, both files are encoded and verified in the work directory first and published
  only when both pass. If the second encode fails, the unit fails and nothing is published: the
  library never holds an m4b without the mp3 that was asked for, and the retry starts clean.
- The series shelf recognises an `.mp3` output path as well as `.m4b`.
- `docs/verify-page.py` and the unit tests cover the new setting and the tag writer without ffmpeg.

## [0.18.0] - 2026-11-14

The first public release since 0.15.1. It folds every banked build from `0.16.0-dev1`
through `0.18.0-dev12`; the per-build detail is kept as subsections below.

**Acquiring books.** The wishlist watcher talks to a private tracker: it searches the one
authorised search endpoint, downloads a book with a freeleech wedge only when the torrent is
not already free, and hands it to qBittorrent. Off unless `TRACKER_SESSION` is set. It refuses to run
unless the tracker would see your VPN address (a home-IP denylist and an optional expected-IP
allowlist), sends no User-Agent, and can be pointed through an HTTP proxy. How many books a
cycle takes, and how often it runs, are both editable in Settings > Watcher.

**The wishlist is a want-list.** Its own rail tab with a count, and a book that lands in your
library leaves the list instead of lingering. A row can carry its own search title, so a book
the tracker spells differently can be fetched without lowering the match bar for everything else.

**Discover books.** Search and recommendations on one screen, no chips: suggestions come from
the authors, narrators and genres you already own. Series cards say how much of a series you
have and can add every missing book in one click.

**Ingest.** A read-only folder of finished torrent downloads is converted, matched and filed
exactly like your library, with a fallback to the files' own tags when the folder name matches
nothing, torrent-name cleaning, and single-file torrents found. Audiobind never writes to it,
so the torrent keeps seeding.

**Matching.** Summaries, study guides and review knockoffs are recognised and never promoted
to HIGH, and Audnex settles close calls between near-identical candidates.

**Your own account.** First-run setup creates a username and password; sessions survive a
restart; "Keep me signed in for 30 days"; `audiobind reset-password` for a forgotten one.
`AUTH_TOKEN` still works on an install that has no account yet, and is deprecated.

**Logging.** A rotating log file, on by default at `/config/audiobind.log`.

### 0.18.0-dev12 (2026-11-14)

### Added
- **A wishlist row can carry its own search title.** The new **Edit title** action (next to Retry /
  Remove, on every row) opens an inline input pre-filled with the effective search title. The
  watcher searches `search_title or title`, and the 0.90 title score compares the override against
  the tracker result, so a book whose catalog title near-missed (`Missing` vs `The Missing`, 0.85) can
  be re-titled to the tracker title and land. The row keeps showing the catalog title and notes
  `searching for "..."` while an override is set.
- `POST /api/wishlist/title` with `{"asin", "title"}` (same auth and cross-site guard as the other
  wishlist endpoints) returns the row's public shape, now including `search_title`. A blank or
  whitespace-only title clears the override.

### Changed
- Saving or clearing a search title puts the row back to `wanted` with the note and miss count
  cleared, so the next cycle searches it immediately. The display title never changes.
- The state DB gains a nullable `wishlist.search_title` column through the usual add-column
  migration; an existing database upgrades in place and loses nothing.

### 0.18.0-dev11 (2026-11-14)

### Added
- **The watcher schedule is editable in Settings > Watcher.** "Check the wishlist every" (10-1440
  minutes) and "Books per cycle" (1-20) sit above Run a cycle now, with the usual "custom (was N
  from env)" mark. `WATCH_INTERVAL_MIN` and `WATCH_MAX_PER_CYCLE` remain the defaults and are
  shown when nothing is saved. A saved value applies from the next cycle, no restart: every cycle
  reads the effective value. With the tracker unconfigured the Watcher block, and so both fields, stays
  absent.

### Changed
- The politeness clamp stays the enforcement: a saved value past a bound (0 or 99 books, 1 minute)
  is pulled back to the bound (1 / 20 / 10) and that is what is stored, never the raw number. The
  field bounds equal the clamp bounds and are not widened by an unusual env value.
- Saving either field reloads the page so the Watcher status line ("every N min, at most M books
  per cycle") shows what the next cycle will do.

### 0.18.0-dev10 (2026-11-14)

### Added
- **Wishlist is its own rail tab**, directly below Discover books, at `/wishlist`, with the
  wishlist count badge. With the tracker unconfigured there is no Wishlist item and `/wishlist` shows the
  library page. `/discover/wishlist` still works as an alias.

### Changed
- **Discover is renamed "Discover books"** (rail, page title and heading; the route stays
  `/discover`) and is one screen: the search form on top, the recommended books below it. A search
  shows its results on the same page in place of the recommendations; clearing the query brings
  them back. The "Search", "For you" and "Wishlist" chips are gone (`/discover/for-you` shows the
  same page).
- **A wishlist book that reaches the library leaves the list.** The library match now deletes the
  row (one log line per removal) instead of marking it `in_library`; rows that do not match
  (`wanted`, `not_found`, `error`) are never touched, and the removal is idempotent. Leftover
  `in_library` rows from earlier versions are cleaned up the same way.

### 0.18.0-dev9 (2026-11-14)

### Added
- **"Keep me signed in for 30 days"** on the sign-in form (unticked by default, for that
  browser only). Ticked, the session and its cookie `Max-Age` are 30 days (2592000); unticked is
  the usual 7 days. The lifetime is per session (`Sessions.create(version, ttl=...)`).
- **Remembered username:** a successful sign-in sets an `ab_user` cookie (`Path=/`, 30 days,
  `HttpOnly`, `SameSite=Strict`) that pre-fills the username field. It never authenticates
  anything, and signing out leaves it.

### Changed
- **Sessions survive a restart.** They are now kept in a `sessions` table in the state DB
  (a SHA-256 of the session id, its expiry and the credential version - never the id itself),
  loaded at startup, with expired rows pruned and the 256-session cap kept (oldest dropped).
  A password or username change still ends every other session, and a session from before a
  change stays invalid.

### 0.18.0-dev8 (2026-11-14)

### Changed
- **The main-page Dry run no longer silences the tracker watcher.** One switch used to do two
  unrelated jobs: stop the library pipeline writing files, and make the watcher search without
  downloading. They are now two switches. The main-page **Dry run** button only previews the
  library scan. The watcher has its own **Dry run** in Settings > Watcher (searches and reports,
  never downloads), kept across restarts, and the two can be on or off in any combination.
- New `WATCH_DRY_RUN` environment variable (default `false`). Like `DRY_RUN`, `true` always starts
  that switch on whatever was saved; the UI can turn it off afterwards. Startup logs one line per
  switch. `POST /api/control` accepts `{"action": "watcher_dry_run", "value": true|false}`;
  `dry_run` keeps meaning the library only.
- `GET /api/watcher` and the watcher's cycle summary report `watcher_dry_run` instead of `dry_run`.
- **Upgrading:** if you relied on the main-page Dry run to keep the watcher from downloading,
  turn on the watcher's Dry run (or set `WATCH_DRY_RUN=true`).

### 0.18.0-dev7 (2026-11-14)

### Added
- **A log file that survives a container recreate.** `LOG_FILE` (default
  `<STATE_DIR>/audiobind.log`; empty string = off) gets a rotating file log, 5 MB x 3 backups,
  UTF-8, same format and level as the console. stdout is unchanged. A file that cannot be opened
  costs one console warning and nothing else. Every CLI subcommand goes through the same setup.
- README: "Bring your own downloader".

### Changed
- **A non-tracker install no longer shows tracker surfaces.** Without `TRACKER_SESSION`: no Wishlist tab (and
  `/discover/wishlist` lands on Search), no wishlist count in the rail, no Get this / Want /
  Want all missing buttons (Discover and Series), and Settings > Watcher is one short block
  explaining that the tracker is optional and which variables turn it on. The rail says that files in
  the ingest folder are converted whether or not the tracker is configured.

### 0.18.0-dev6 (2026-11-14)

### Fixed
- **A successful qBittorrent 5.x login is no longer reported as a failure.** 5.x answers 204 and
  names its session cookie after the WebUI port (`QBT_SID_8083`), not `SID`, so the check failed
  and the watcher refused to download. Either name is now accepted (a non-empty value is still
  required; no cookie or `Fails.` is still a failure).
- **`DRY_RUN=true` now always starts dry.** The saved switch used to override it, so a container
  started with `DRY_RUN=true` could still run a live cycle. The environment is now a floor: with
  `DRY_RUN=true` the watcher starts dry whatever was saved (the UI switch can turn it off
  afterwards, and that choice persists). One startup line says which source won.

### 0.18.0-dev5 (2026-11-14)

### Added
- **`TRACKER_VIP`** and **Settings > Watcher > "VIP member"** (No / Yes, default No, saved in the
  database, effective on the next cycle). The tracker marks some torrents VIP-only (`vip=1` in the search
  results); only a VIP member can download them. VIP status cannot be read from the API
  (`vip_expire` is `0` even for a VIP account), so it is a setting.

### Fixed
- **A non-VIP install no longer tries to download VIP-only torrents.** They are skipped, and when
  nothing else qualifies the book's note reads "only match(es) need VIP membership (N) -
  skipped". With VIP on, they are normal candidates; they are VIP freeleech, so the wedge decision
  is unchanged (no wedge spent). `tracker.select_candidate` gained `vip: bool = False`. Still one
  request per book.

### 0.18.0-dev4 (2026-11-14)

### Fixed
- **The wishlist watcher searched the wrong tracker category and found nothing.** It sent
  `tor[cat][]=14`, but `tor[cat][]` takes a leaf category id and the tracker answers "Nothing returned"
  for 14 on every query, so books that are plainly on the tracker were reported "not found". It now
  searches the audiobook main category (`tor[main_cat][]=13`). Still one request per book.

### 0.18.0-dev3 (2026-11-14)

### Added
- **`TRACKER_EXPECTED_EGRESS_IP`**: an optional allowlist for the egress guard. When set, the tracker must
  see exactly this address (your VPN's exit IP) or the cycle is refused with **zero tracker
  requests**, because a tracker session is tied to one IP. Empty = off (the default); a value that
  is not an IPv4/IPv6 address stops startup with a message naming the variable.
- **Settings > Watcher, "Only reach the tracker from one IP"**: the same value as a text setting, saved
  in the database and effective on the next cycle with no restart. The environment value is the
  default until something is saved; blank turns the check off; an invalid address is refused
  with a clear message and not stored. "Reset to defaults" hands back the environment value.
- Guard order: (1) the home IP, when it matches: blocked with the home-connection reason;
  (2) expected set and different: blocked, "the tracker would see X, but this installation only allows
  Y"; (3) expected set and equal: ok; (4) nothing armed: off; unverifiable: unknown (fail
  closed). The probe now runs when either check is armed.
- `GET /api/watcher` gains `egress_expected`, and `egress_reason` says which rule produced the
  verdict. Settings > Watcher shows the address the tracker sees, the expected one, the verdict, and
  what to change when blocked.

### Changed
- The blocked notice on Settings and the Wishlist bar now quotes the guard's reason rather than
  always saying "home connection", since a block can come from either check.

### 0.18.0-dev2 (2026-11-14)

### Added
- **`TRACKER_PROXY`**: `http://host:port` or `https://host:port` (an HTTP CONNECT tunnel for
  the tracker's https). Search and download share one proxied opener. **Fail-closed:** a failing
  proxied request is an error and is never retried or sent directly. A malformed value stops
  startup with a message naming `TRACKER_PROXY`. SOCKS is not supported (standard library only).
- **Egress guard, `TRACKER_HOME_IP`**: at the start of every watcher cycle (dry run included),
  before any tracker request, the IP the tracker would see is looked up (`ipinfo.io`, then `api.ipify.org`,
  through `TRACKER_PROXY` if set). Equal to the home IP: the cycle is refused. Lookup failed:
  refused too (fail closed). Either way **zero tracker requests**. Empty = off, no lookup at all.
  `GET /api/watcher` gains `egress_ip`, `egress_checked_at`, `egress_guard` and
  `egress_reason`; Settings > Watcher shows what the tracker sees, when it was checked and the guard,
  with a notice when blocked, and the Wishlist bar says the watcher is stopped because the
  connection is not the VPN.
- **README "Running the tracker through a VPN"**: share a VPN container's network namespace (any VPN
  container, not just Gluetun), an HTTP proxy, and the tripwire, with a way to verify it.
  `docker-compose.yml` gains a commented-out VPN example and the Community Applications
  template gains the watcher, proxy, guard, qBittorrent and ingest settings.
- `docs/live-args.json` and `docs/rollback.sh` now describe a container in a VPN network
  namespace (`network_mode`, no published ports); the rollback refuses to run while that
  container is not running.

### Changed
- **No fingerprint.** Tracker requests no longer carry `User-Agent: audiobind/<version>`; no
  User-Agent override is sent unless `TRACKER_USER_AGENT` is set, which is used verbatim.
- `TRACKER_HOME_IP` that is not an IP address stops startup, naming the variable.

### 0.18.0-dev1 (2026-11-14)

### Added
- **The wishlist watcher (a private tracker).** Off unless `TRACKER_SESSION` is set; with it unset no
  thread starts and nothing touches the network. With `TRACKER_SESSION` and the qBittorrent WebUI
  login (`QBIT_USER` / `QBIT_PASS`, at `QBIT_URL`, default `http://localhost:8083`) a
  background thread works through the wishlist every `WATCH_INTERVAL_MIN` minutes (default
  60, 10-1440): up to `WATCH_MAX_PER_CYCLE` wanted books (default 5, 1-20), never-checked
  first and oldest first, then the least recently checked. Each is searched on the tracker's Torrent
  Search JSON API (audiobooks, English). A match needs a title similarity of 0.90 or more, a
  matching author when the book has one, audio files and not already snatched; files
  present, the exact series and sequence, and an already-free torrent are preferred. The
  torrent is downloaded through the tracker's Download Torrent API and handed to qBittorrent
  (the configured category), and the book becomes **downloading**.
- **Freeleech wedges are spent only when needed.** A torrent that is already free, VIP
  freeleech or a personal freeleech is downloaded without `&fl`; any other is downloaded
  with it. Exactly one decision per torrent, written into the book's note.
- **Wishlist states:** wanted, downloading, in library, not found and error, moved only along
  a fixed set of transitions. A book with no good match stays wanted with a "not found on
  the tracker (checked ...)" note and is searched again later; after 3 misses in a row it becomes
  not found. Nothing below the threshold is ever forced. **Retry** puts a not-found or failed
  book back to wanted.
- **Books resolve on their own.** After every scan (watcher on or off), a wishlist book whose
  ASIN, or title and first author, matches a converted book becomes **in library**.
- **Wishlist tab:** a state chip, when the book was last checked, the watcher's note, and
  Retry / Remove on each row, plus a line saying whether the watcher is off, disabled,
  paused or on (with its next cycle and a dry-run warning).
- **Settings > Watcher:** status (enabled, off, disabled, paused, dry run), schedule,
  qBittorrent host, last and next cycle, last error and any tracker backoff. **Run a cycle now**
  runs one cycle in the background; **Pause watcher** is kept across restarts, like the
  conversion pause. Missing qBittorrent credentials show a warning here and in the log;
  the watcher stays disabled instead of failing.
- `GET /api/watcher`, `POST /api/watcher` (`run`, `pause`, `resume`) and
  `POST /api/wishlist/retry`. `/api/wishlist` rows now include `note`, `checked_at`,
  `updated_at`, `tracker_tid` and `torrent_hash`.

### Safety
- The watcher calls only the two tracker endpoints the tracker authorizes for automation, checks every
  URL before sending it, never parses HTML and never follows a redirect.
- One tracker request at a time, at least 3 s apart. Any non-200, an unreachable host or an
  answer that is not what the endpoint documents starts a backoff (60 s, doubling to
  30 minutes; a longer `Retry-After` is honoured) and ends the cycle. The backoff survives
  a restart, and a restart never fires a cycle at once.
- qBittorrent is logged into before anything is downloaded, so a qBittorrent that is down
  never costs a wedge. A failed download or a qBittorrent refusal marks the book error and is
  never retried on its own (wedges are not refunded); a Retry searches again first.
- Dry run applies: the watcher searches and notes what it would download, and downloads
  nothing.
- `TRACKER_SESSION` and `QBIT_PASS` are never shown in a page, the API, the log or a `repr()`.

### Changed
- The Discover tab's Wishlist list shows the state chips above instead of the bare status.

### 0.17.0-dev1 (2026-11-13)

### Added
- **A wishlist.** A new `wishlist` table in the state DB stores ASIN, title, authors, when
  it was added and status `wanted`. Adding a book that is already there changes nothing.
  `GET /api/wishlist` lists it, `POST /api/wishlist` adds a book and
  `POST /api/wishlist/remove` takes one off. Books go on it only when you click. Nothing
  is downloaded, and no tracker is contacted. A later version picks books up from here.
- **Discover tab, Search.** A new rail item between Series and Settings searches the
  Audible catalog by title, with an optional author. Each result shows its cover, authors,
  narrators, runtime, series and release year. A book already in your library is marked
  **In your library**: same ASIN, same title and first author, or marked "I have this".
  Knockoffs carry their badge. **Get this** adds a book to the wishlist. Searches go one
  request at a time through the catalog's usual pacing, and only the US store
  (`api.audible.com`) is searched. Searching several regions is not in this build.
  `GET /api/discover/search` returns the same results as JSON.
- **Discover tab, For you.** Suggestions based on what you own: more by your top 5
  authors, books read by your top 3 narrators, and your top 2 genres (from the
  `metadata.json` beside each published book). Books you own or already want are left
  out, and so are knockoffs, other languages and second editions. A result only counts
  when the seed author or narrator is really credited on it. Suggestions are stored with
  the time they were fetched. Opening the page reads the stored list and never queries
  the catalog. A refresh runs in the background when nothing is stored yet, when the list
  is more than 7 days old, or when you press **Refresh**. One refresh makes at most 10
  catalog requests. If none of them reach the catalog, the last good list is kept.
  `GET` / `POST /api/discover/recommendations` give the stored list and start a refresh.
- **Series completion.** Each series card shows "owned X of Y" and says the total comes
  from the Audible catalog, with when it was checked. The missing list (title, sequence,
  runtime) has a **Want** button on each book. **Want all missing** adds every missing book
  in the series in one click and one transaction, skipping any already wanted. It uses
  the server's current missing list, so a book you got after the page loaded isn't added.
  `POST /api/wishlist` with `series` and `"missing": "all"` does the same.

### Changed
- On the Series page, **Want** is now the main button on missing books. **Copy Audible
  link** is still beside it.
- `/api/series` now says where each series total comes from (`source`: `catalog`,
  `pending`, `not_found` or `unreachable`). It also includes `last_error`.

### Fixed
- **A series with no total now says why.** Before, a series card said "fetching series
  size…" even when the catalog had answered that no such series exists, or couldn't be
  reached. Now the card shows **total unknown** and the reason: still fetching, Audible
  has no listing, or the catalog couldn't be reached and will be tried again. The detail
  panel's series block says the same.

### 0.16.0-dev4 (2026-11-13)

### Added
- **Knockoffs are recognised.** A catalog entry counts as a knockoff, not an edition, when
  its title or subtitle says summarized, summary, study guide or workbook, or starts with
  `[Review]` or `Review:`. An entry with no runtime also counts when another candidate in
  the same search has a real one. The case of the words does not matter.
- **Audnex settles close calls.** When another candidate scores within 0.10 of the best,
  Audiobind asks Audnex about the best and up to three of those close rivals. A candidate
  Audnex agrees with (same title and author, runtime within 5%) beats one it does not
  agree with. A rival Audnex does not back can no longer narrow the margin of a pick it
  does back. When nothing is that close, nothing is looked up, so a book with no Audnex
  record grades exactly as before. Some ASINs have no Audnex record in a region.
- **Knockoff badge in the detail panel.** Knockoffs still show among the other candidates,
  with a Knockoff badge and the reason: a summary, review or catalog stub never counts
  against the pick. "Use this edition" still works on them. When Audnex backed the pick,
  its card says "Audnex agrees".

### Changed
- **A best match that is itself a knockoff grades LOW.** It is still matched and shown,
  but a person decides. LOW goes to review under every auto-convert setting, "medium"
  included. To keep a summary edition you really want, pin its ASIN or use it from the
  other candidates.

### Fixed
- **A knockoff no longer costs the real edition its HIGH grade.** The margin a pick needs
  (0.05 for HIGH) is now measured against the best real candidate of a different work.
  Knockoffs are left out. With no real runner-up the pick is decisive. *The Butcher's
  Masquerade* (Matt Dinniman) was an exact match: score 1.0, runtime 23.57 hrs against
  23.55. It was parked at MEDIUM behind "[Review] The Butcher's Masquerade (Matt
  Dinniman) Summarized." Now it grades HIGH and converts on its own.

### 0.16.0-dev3 (2026-11-12)

### Added
- **Ingest falls back to the files' own tags.** If an ingest book's name matches nothing
  in the catalog (confidence NONE), Audiobind reads the embedded tags of its first audio
  file and searches again. The title comes from `title`, or from `album` first when there
  are several files. The author comes from `album_artist`, `artist` or `composer`. This is
  one read-only ffprobe. If the second search finds something, its match is used, and the
  usual grading and auto-convert tiers still apply. The detail records which names won
  (`name_source`: `folder` or `embedded`). The "why this match" panel and the row note
  say when the tags were used. Library books, ingest books whose name already matched,
  and books with a pinned ASIN never read tags.

### Changed
- **Torrent names are cleaned before an ingest book is matched.** Tags in square
  brackets or braces are dropped with their contents (`[CA]`, `[tracker v5]`,
  `{ASIN:...}`). So are Unabridged and Abridged, a leading sequence number (`01 `,
  `03. `, `Book 2 - `, `Book 1: `), and extra spaces. Numbers that are the title stay:
  `1984` and `2001 A Space Odyssey` survive. The author is still read the way it was.
  Only ingest books are cleaned. Library folders are parsed exactly as before. The state
  key and the path on disk keep the raw torrent name.

### Fixed
- **Single-file torrents are found.** A torrent of one audio file lands as a bare file in
  `INGEST_DIR`, for example `The Guilty Will Robie, Book 4 (Unabridged).m4b`. These were
  never discovered, because only folders counted. Now every audio file directly in the
  ingest root is a book of its own (m4b, m4a, mp3, flac, ogg, opus, wav and the other
  audio types the library already knows; the extension's case does not matter). It is
  keyed on the file name and its title is the file name without the extension. It goes
  through the same match, convert and publish steps. Hidden and IGNORE-listed files are
  skipped. Two files side by side are two books, never grouped. The file itself is only
  read.
- **`01 Convergence [CA]` was searched as "Convergence CA"** and matched nothing. It is
  now searched as "Convergence" (see Changed).

### 0.16.0-dev2 (2026-11-11)

### Added
- **Your own account: username and password.** The first time you open Audiobind it
  asks you to create one: a username (1-64 characters) and a password (at least 8, typed
  twice). Creating it signs you in. There is only one account. Once it exists the setup
  page redirects to the library and a second setup is refused. Until it exists, every
  page goes to the setup page. Only the setup page, the icon and `/healthz` answer.
- **Sign-in asks for both fields.** A wrong username and a wrong password get the same
  message ("That username or password is not right."), and the server does the same work
  for either, so a guess never learns which half was wrong. Five failed sign-ins from one
  IP still lock that IP out for 10 minutes. Sessions still last 7 days.
- **Settings → Account:** change the password (current password, new, confirm) or the
  username (current password required). The browser you do it from stays signed in.
  Every other browser is signed out. Wrong current passwords count towards the same
  lockout.
- **`audiobind reset-password`** for a forgotten password:
  `docker exec -it audiobind audiobind reset-password`. It asks for the username (Enter
  keeps the current one) and a new password twice, hidden. It replaces the account, or
  creates it on a fresh database, and signs every browser out, even ones signed in to a
  daemon that is already running. `--username NAME` skips the username question. Without
  a terminal it refuses unless `--username` is given, and then it reads the password
  from stdin. There is deliberately no reset link on the web page.
- Scripts can send the account password as `Authorization: Bearer <password>`. A
  password that was already accepted is remembered (in memory, until it changes), so a
  polling script does not cost a full password check on every request.

### Changed
- **`AUTH_TOKEN` is deprecated, but existing installs are not locked out.** While it is
  set and no account exists, the setup page is skipped. You sign in with any username
  (for example `admin`) and the token as the password, and `Bearer <token>` keeps
  working. Settings → Account offers to create the account, confirmed with the token. As
  soon as an account exists it takes precedence: the token no longer signs in, and
  sessions that signed in with it end.
- The password is stored as a salted PBKDF2-SHA256 hash (600,000 rounds, a fresh 16-byte
  salt every time it is set) in a new `credentials` table in the state database. The
  table is created automatically. Passwords, hashes and Bearer values are never logged
  or returned by the API.
- The lockout message now reads "Too many failed sign-ins" instead of "Too many wrong
  tokens". A wrong Bearer is logged as "wrong API credentials".

### Fixed
- An install without `AUTH_TOKEN` no longer serves the library, the controls and Delete
  to anyone who can reach the port. It asks for an account first.

### 0.16.0-dev1 (2026-11-10)

### Added
- **Ingest - convert finished torrent downloads.** A new setting, `INGEST_DIR`, points
  Audiobind at a folder of finished downloads (mount it read-only, for example as
  `/ingest`). Each folder directly inside it is treated as one book. It is matched,
  converted and filed into your output library exactly like a book from your library:
  the same confidence rules, the same runtime check, the same Review and Held decisions,
  the same dry run. Disc and part folders inside a download are combined into one book,
  the same as in your library. Loose files sitting in the folder itself and hidden
  folders are ignored. Audiobind only ever reads this folder. It never writes, moves or
  deletes anything there, so the torrent keeps seeding. Leave `INGEST_DIR` empty (the
  default) and nothing changes.
- Books from the ingest folder show a **⇣ ingest** badge, in the same table with the
  same columns as your library books. Type "ingest" in the search box to see only them.
  One that needs a decision lands on the Needs attention shelf with the usual reason and
  buttons. Its details show the folder it came from, for example
  `/ingest/Andy Weir - Project Hail Mary [tracker]`.
- `/api/units` now says where each book came from (`"source": "library"` or
  `"ingest"`). `/api/state` adds `ingest_dir` and `ingest_enabled`.

### Changed
- **Delete won't touch a download.** Delete on an ingest book is refused with "delete is
  for library sources; remove the torrent in qBittorrent". The files belong to a torrent
  that is still seeding. Nothing is deleted, not even the published copy. Library books
  delete exactly as before.
- If `INGEST_DIR` is set but the folder doesn't exist when Audiobind starts, a warning
  is logged and ingest stays off until the next restart. Your library keeps converting.
  The same happens if the folder is, or sits inside, your output or library folder.
- If a download is removed between scans, its row stays as it was. If it is removed
  while Audiobind is reading it, that one book is skipped and the rest of the scan
  carries on.
- The database gains a `source` column. It is added automatically the first time this
  version starts, and every existing book is marked as a library book.

### Fixed
- Nothing in this build. With `INGEST_DIR` unset, Audiobind behaves exactly as
  0.15.0-dev4 did.
## [0.15.1] - 2026-11-11

Every recommendation from the v0.15.0 security review is in: 1 high, 5 medium, 10 low
and 3 info findings.

### Before you upgrade - action needed
- **Set `ALLOWED_HOSTS`, or the web UI only answers on the server itself.** Add the
  address you type into the browser, for example
  `ALLOWED_HOSTS=localhost,127.0.0.1,192.168.1.10,tower,tower.local` (ports don't
  matter). Until it's set, the log says so on start-up and other machines get a short
  "Host is not allowed" page. Unraid: the template has a new **Allowed hosts** field.

### Security
- **Websites you visit can no longer reach Audiobind through DNS rebinding.** Every
  request, page or API, GET or POST, must be addressed to a name in `ALLOWED_HOSTS`;
  anything else gets a 403. Before, a hostile page could point its own domain at your
  server's LAN address, read your library and press Delete on every book.
  `X-Forwarded-Host` is only believed with the new `TRUSTED_PROXY=true`, for a
  reverse proxy you run yourself.
- **Optional sign-in.** Set `AUTH_TOKEN` and the web UI asks for it once per browser
  (the session lasts 7 days; there's a "sign out" link in the side rail). Scripts send
  `Authorization: Bearer <token>` to `/api/...`. Five wrong tokens from one address
  lock it out for 10 minutes. Leave it unset to keep today's open behaviour.
- **Delete never takes another book's converted copy.** When a second rip of a book
  ended up "already published", both rows point at the same output folder, and
  deleting the duplicate used to remove the good book. Now the source goes as normal,
  the output stays, and you're told "output kept: also used by 1 other book(s)".
- **Delete re-checks every folder right before it removes it.** If a folder (or one of
  its parents) was swapped for a link after Delete checked it, it stops, removes
  nothing more, and keeps the book in the list.
- **Manual actions can't be piled up.** Retry now, Convert anyway and Use this ASIN now
  refuse a book that is already encoding or waiting, like Re-check already did. At
  most two run at once (`MANUAL_WORKERS`); a third click gets "another action is
  already running".
- **ffmpeg only opens local files.** Every ffmpeg and ffprobe run is limited to files
  and pipes, so a booby-trapped download (a playlist renamed `.mp3`, say) can't make
  it fetch anything from the network.
- **Odd file names are held, not merged.** A book whose file or folder name contains a
  line break or NUL byte is now **Held** with "unsafe file name: ..." and the advice to
  rename it. Such a name could have slipped extra instructions into the merge list.
  Convert anyway doesn't override this one.
- **Tags can't break out of their line.** Titles, authors and other tag values have
  line breaks and other control characters turned into spaces, and `#` escaped, so a
  value can no longer add tags or chapters of its own to the m4b.
- **The container runs locked down.** The compose file, the Docker run example and the
  Unraid template now use a read-only root filesystem (with `/tmp` in memory), drop
  every Linux capability except the three needed to switch to `PUID`/`PGID`, and set
  `no-new-privileges`. Your library mount is unchanged; a commented `:ro` line shows the
  safer option and notes that it stops Delete from removing sources.
- **The image build is pinned and patched weekly.** Every GitHub Action is pinned to an
  exact commit, CI runs with read-only permissions except where a job publishes, the
  base image is pinned by digest, and `:latest` is rebuilt every week from scratch so
  ffmpeg and Debian security fixes arrive without waiting for a release.
- **Hardening headers on every response**: the UI can't be framed by another site
  (no clickjacking), and browsers won't guess content types.

### Fixed
- **A malformed or oversized request gets a clean error.** Bodies over 64 KB (or with a
  negative length) get 413, and a JSON body that isn't an object gets 400, instead of a
  traceback in the log and a dropped connection. A client that stalls is cut off after
  15 seconds.
- **Opening a page never calls Audible.** The Series page, the library page and
  `/api/series` read what's stored. Stale series lists are fetched by the background
  daemon after each scan, or when the Series page asks with a POST as it opens.
- **Very long titles no longer fail after the encode.** Each folder and file name is
  capped at 200 bytes, cut on a whole character, so long non-English titles fit the
  file system's limit.
- **Error messages don't show internal paths.** A failed delete tells you the kind of
  error (`EACCES`, `EIO`, ...) and points to the log, which keeps the full detail.
- A library folder literally named `ingest:...` is listed as `./ingest:...`, so it
  can't be mistaken for an internal key.
- `docs/retire-sources.sh` keeps its scratch files in a private temporary folder,
  stops on errors, always resumes the daemon when it exits, and accepts
  `AUDIOBIND_TOKEN` when sign-in is on.

## [0.15.0] - 2026-11-10

### Fixed
- The library table no longer runs past the right edge of the page: the Match column
  now takes whatever room is left (and shortens with "..." earlier, full text on
  hover), cell padding is tighter, and the actions column has a small fixed width, so
  the kebab menus are never cut off, down to a 1280px-wide window.
- On the Series page, clicking a series name now jumps to its missing list, the same
  as "Show the N missing". The name is a real link: keyboard focusable, underlined on
  hover.

### Added
- **Series - see what you're missing.** A new **Series** tab sits under Library in the
  side rail. Its amber number is how many books are missing from your series. The page
  shows a card for every series where you have two or more books, for example "Jack
  Reacher - Lee Child - 18 of 31 owned - 13 MISSING". Each card has a strip of your
  covers in series order, and dashed amber tiles for the numbers you don't have. Below
  the cards, each series lists what's missing: "Missing from Jack Reacher - 13 books",
  with the cover, title, length and ASIN of each one. Every missing book has two
  buttons. **I have this** is for a book you own without a rip: it stops counting as
  missing, and you can undo it. **Copy Audible link** copies the book's Audible page so
  you can go and get it.
- Only numbered books count. Unnumbered novellas, "between the numbers" entries like
  #23.6, and box sets are left out of the missing count. They're tucked behind a "Show
  the not-numbered entries" toggle.
- The full series list comes from Audible, at most once a day per series. It's fetched
  in the background, so opening a page never waits on Audible. If Audible can't be
  reached, or doesn't know the series, the card shows just how many books you have and
  "fetching series size…". It never guesses a total.
- **In every book's details**, a book in one of those series now gets a "See what
  you're missing" block. It says where you are ("Jack Reacher - you're 18 of 31") and
  what's next ("13 books missing from this series, starting with #19 Personal"), with a
  mini cover strip. The button takes you to that series' card on the Series page and
  briefly highlights it.
- The series a book belongs to now comes from your metadata overrides first. After that
  it comes from the catalog match, then from where the book was filed in your output
  library (`Author/Series/14 - Title`), and finally from the source folder name. Books
  recorded before this version start carrying the catalog series on their next
  re-check. Until then, the output path and folder name fill in.
- `/api/series` returns the same information as JSON.
- Covers for books you don't have yet load through the app's own cover proxy, like every
  other cover. `/cover?asin=` now also fetches an ASIN that appears in a series list
  Audible returned. Nothing else changes: https only, Amazon/Audible image hosts only, and
  a failed cover still isn't retried for six hours. Any other ASIN still gets nothing.
- **"Why this match?" - see the evidence, not just the score.** A book's detail panel
  now shows why the app picked its Audible match: the match card with its score, then
  four bars - how closely the title and author agree with your folder, how far your
  files' runtime is from the catalog's (green-blue inside your runtime tolerance, amber
  outside it, with both lengths and the tolerance spelled out), and the catalog language
  (amber with the -15% penalty when it isn't English). Below that, every runner-up the
  search scored is listed with its score and a plain reason it lost - "a different book
  by the same author", "Right title, wrong language", "your files are 65% shorter, over
  the 25% tolerance" - and its own Use this edition button. Nothing about how books are
  matched or graded has changed; the panel only shows numbers the matcher already worked
  out. Books recorded before this version keep the old panel until their next re-check
  (Retry now, or the next scan that looks at them).
- **Metadata you edit now locks (0.15.0-dev3).** Saving a title, author, narrator, series
  or series index in a book's Metadata box locks that field. So does setting an ASIN with
  Use this ASIN, Edit ASIN or Use this edition. A locked field shows a green
  "🔒 Locked by you" chip. Rescans, Re-check all, the new per-book re-check and re-rips
  never overwrite it. One click on the chip unlocks it, and the field follows Audible's
  catalog again. Unlocking the ASIN clears the ASIN you set, so the next re-check matches
  the book on its own. Emptying a box and saving also unlocks that field. Locks are kept
  in the database, so they survive restarts, rescans and upgrades. Any correction you
  typed before this version starts out locked.
- **Every row has a visible ⋮ menu.** It has Open details, Edit ASIN, **Re-check against
  Audible** and Delete…. Re-check against Audible is new: it is Re-check all for a single
  book. It asks Audible about that book again and refreshes the match, the other editions
  and the confidence. It keeps an ASIN you set, and auto-convert rules still apply. The
  menu opens with a click or the keyboard (Enter, Space or ↓, then the arrow keys). It
  closes on Escape or a click anywhere else. Delete… still asks for confirmation first.
  Edit ASIN works as before. It's also available to scripts as `POST /api/unit` with
  `{"action": "recheck"}`.

### Changed
- **The library table says what it means (queue hygiene, 0.15.0-dev3).** Each row's
  status is now one labeled dot, never color alone: Converted (green), Held (blue),
  Review (amber), Failed (red). The word sits beside the dot, followed by how long ago:
  "Converted 2d ago", "Held 5h ago", "Review waiting 3h". Only Review pulses; finished
  states hold still. Ages read like "5h ago" for the first 7 days, then show the date
  (for example "Oct 28").
- The Tier column is now **Match**. It reads "Jack Reacher #14 · High Confidence", or
  "Current ASIN · Low Confidence" for a book whose ASIN you set. Confidence is always
  spelled out (High / Medium / Low Confidence). Runtime is now **Length** and reads
  "13.18 h". Numbers line up in tabular figures, and no length, match or status ever wraps
  onto a second line. The Status and Match columns are a little wider so each one fits on
  a single line. The table has the same columns as before.
- An unknown value (no author, no length, no match, never scanned) now shows "—" instead
  of a blank or "-".
- Column headers are real buttons, so you can sort with the keyboard. Only the active
  column shows an arrow.
- The hover-only Retry now / Convert anyway / Edit ASIN strip on table rows is gone; the
  ⋮ menu replaces it. Retry now and Convert anyway stay on the Needs attention cards and
  in each book's details. Hovering a row still highlights it.
- Plainer wording, and "locked" now means only a field you locked. "Pinned by you" in the
  match evidence is now "you picked this edition". The toast now says "setting ASIN … -
  re-checking…". A dead ASIN now reads "The ASIN you set (…) is not in Audible's catalog".
  Collection advice now says "set it to one exact Audible entry".

### Fixed

The book currently encoding no longer lingers in the review/held/failed lists - only the ones waiting in the queue do.

### Fixed
- The library table no longer runs past the right edge of the page: the Match column
  now takes whatever room is left (and shortens with "..." earlier, full text on
  hover), cell padding is tighter, and the actions column has a small fixed width, so
  the kebab menus are never cut off, down to a 1280px-wide window.
- On the Series page, clicking a series name now jumps to its missing list, the same
  as "Show the N missing". The name is a real link: keyboard focusable, underlined on
  hover.

### Added
- **Series - see what you're missing.** A new **Series** tab sits under Library in the
  side rail. Its amber number is how many books are missing from your series. The page
  shows a card for every series where you have two or more books, for example "Jack
  Reacher - Lee Child - 18 of 31 owned - 13 MISSING". Each card has a strip of your
  covers in series order, and dashed amber tiles for the numbers you don't have. Below
  the cards, each series lists what's missing: "Missing from Jack Reacher - 13 books",
  with the cover, title, length and ASIN of each one. Every missing book has two
  buttons. **I have this** is for a book you own without a rip: it stops counting as
  missing, and you can undo it. **Copy Audible link** copies the book's Audible page so
  you can go and get it.
- Only numbered books count. Unnumbered novellas, "between the numbers" entries like
  #23.6, and box sets are left out of the missing count. They're tucked behind a "Show
  the not-numbered entries" toggle.
- The full series list comes from Audible, at most once a day per series. It's fetched
  in the background, so opening a page never waits on Audible. If Audible can't be
  reached, or doesn't know the series, the card shows just how many books you have and
  "fetching series size…". It never guesses a total.
- **In every book's details**, a book in one of those series now gets a "See what
  you're missing" block. It says where you are ("Jack Reacher - you're 18 of 31") and
  what's next ("13 books missing from this series, starting with #19 Personal"), with a
  mini cover strip. The button takes you to that series' card on the Series page and
  briefly highlights it.
- The series a book belongs to now comes from your metadata overrides first. After that
  it comes from the catalog match, then from where the book was filed in your output
  library (`Author/Series/14 - Title`), and finally from the source folder name. Books
  recorded before this version start carrying the catalog series on their next
  re-check. Until then, the output path and folder name fill in.
- `/api/series` returns the same information as JSON.
- Covers for books you don't have yet load through the app's own cover proxy, like every
  other cover. `/cover?asin=` now also fetches an ASIN that appears in a series list
  Audible returned. Nothing else changes: https only, Amazon/Audible image hosts only, and
  a failed cover still isn't retried for six hours. Any other ASIN still gets nothing.
- **"Why this match?" - see the evidence, not just the score.** A book's detail panel
  now shows why the app picked its Audible match: the match card with its score, then
  four bars - how closely the title and author agree with your folder, how far your
  files' runtime is from the catalog's (green-blue inside your runtime tolerance, amber
  outside it, with both lengths and the tolerance spelled out), and the catalog language
  (amber with the -15% penalty when it isn't English). Below that, every runner-up the
  search scored is listed with its score and a plain reason it lost - "a different book
  by the same author", "Right title, wrong language", "your files are 65% shorter, over
  the 25% tolerance" - and its own Use this edition button. Nothing about how books are
  matched or graded has changed; the panel only shows numbers the matcher already worked
  out. Books recorded before this version keep the old panel until their next re-check
  (Retry now, or the next scan that looks at them).
- **Metadata you edit now locks (0.15.0-dev3).** Saving a title, author, narrator, series
  or series index in a book's Metadata box locks that field. So does setting an ASIN with
  Use this ASIN, Edit ASIN or Use this edition. A locked field shows a green
  "🔒 Locked by you" chip. Rescans, Re-check all, the new per-book re-check and re-rips
  never overwrite it. One click on the chip unlocks it, and the field follows Audible's
  catalog again. Unlocking the ASIN clears the ASIN you set, so the next re-check matches
  the book on its own. Emptying a box and saving also unlocks that field. Locks are kept
  in the database, so they survive restarts, rescans and upgrades. Any correction you
  typed before this version starts out locked.
- **Every row has a visible ⋮ menu.** It has Open details, Edit ASIN, **Re-check against
  Audible** and Delete…. Re-check against Audible is new: it is Re-check all for a single
  book. It asks Audible about that book again and refreshes the match, the other editions
  and the confidence. It keeps an ASIN you set, and auto-convert rules still apply. The
  menu opens with a click or the keyboard (Enter, Space or ↓, then the arrow keys). It
  closes on Escape or a click anywhere else. Delete… still asks for confirmation first.
  Edit ASIN works as before. It's also available to scripts as `POST /api/unit` with
  `{"action": "recheck"}`.

### Changed
- **The library table says what it means (queue hygiene, 0.15.0-dev3).** Each row's
  status is now one labeled dot, never color alone: Converted (green), Held (blue),
  Review (amber), Failed (red). The word sits beside the dot, followed by how long ago:
  "Converted 2d ago", "Held 5h ago", "Review waiting 3h". Only Review pulses; finished
  states hold still. Ages read like "5h ago" for the first 7 days, then show the date
  (for example "Oct 28").
- The Tier column is now **Match**. It reads "Jack Reacher #14 · High Confidence", or
  "Current ASIN · Low Confidence" for a book whose ASIN you set. Confidence is always
  spelled out (High / Medium / Low Confidence). Runtime is now **Length** and reads
  "13.18 h". Numbers line up in tabular figures, and no length, match or status ever wraps
  onto a second line. The Status and Match columns are a little wider so each one fits on
  a single line. The table has the same columns as before.
- An unknown value (no author, no length, no match, never scanned) now shows "—" instead
  of a blank or "-".
- Column headers are real buttons, so you can sort with the keyboard. Only the active
  column shows an arrow.
- The hover-only Retry now / Convert anyway / Edit ASIN strip on table rows is gone; the
  ⋮ menu replaces it. Retry now and Convert anyway stay on the Needs attention cards and
  in each book's details. Hovering a row still highlights it.
- Plainer wording, and "locked" now means only a field you locked. "Pinned by you" in the
  match evidence is now "you picked this edition". The toast now says "setting ASIN … -
  re-checking…". A dead ASIN now reads "The ASIN you set (…) is not in Audible's catalog".
  Collection advice now says "set it to one exact Audible entry".

### Fixed

The book currently encoding no longer lingers in the review/held/failed lists - only the ones waiting in the queue do.

## [0.14.4] - 2026-11-09

Every finding from the v0.14.3 code audit is fixed: 4 high, 3 medium, 11 low and
the 3 style notes.

### Security
- **Cross-site requests are refused.** Every POST must be `Content-Type:
  application/json` (415 otherwise). When the browser sends an `Origin` or
  `Referer`, it must name this server's own host (or `X-Forwarded-Host`
  behind a proxy), or the request gets a 403. Another website can no longer
  press Delete, Stop or Save settings for you. curl and scripts that send
  neither header keep working.
- **The series index can't steer output outside `OUTPUT_ROOT`.** The sequence
  goes through `safe_name` like every other path component, and `m4b_path`
  checks that the resolved path stays inside the output root.
- **ASINs are validated and quoted.** Use this ASIN accepts only real ASIN
  shapes (8-14 letters and digits). Every ASIN placed in an Audnex, Audible or
  Amazon URL is percent-quoted.
- **Cover downloads are allow-listed.** Only https URLs on Amazon/Audible image
  hosts are fetched, including after redirects, so `file://` and arbitrary
  hosts are refused. `/cover?asin=` only fetches, and only leaves `.miss`
  markers, for ASINs that a book in your library is matched or pinned to.

### Fixed
- **One brace no longer blanks the library page.** The detail panel ran
  `str.format()` over text that already held user data, so a folder named
  `Dune {Unabridged}`, a title override like `Book {1}` or an ffmpeg error
  with braces crashed the whole page. It's now built with f-strings.
- **Books sharing a parent folder no longer collide, and Delete can't take
  their siblings.** Part sets that share a parent (`Author/Foo Part 1..2`,
  `Author/Bar Part 1..2`) used to both be keyed `Author`, overwriting each
  other's row, ASIN pin and overrides. Delete then removed the entire
  `Author` folder. Each now gets its own key (`Author#foo`) and guesses its
  title from its own name. Delete removes only what the book owns: its folder,
  or its part folders. It refuses if another book's audio would go with them,
  and never touches a folder it can't match to the book (for example a
  pre-0.14.4 `Author` row).
- **Manual actions always leave the queue.** Retry now, Use this ASIN and
  Convert anyway used to stay "Waiting to convert", hidden from every list
  until a restart, whenever the result wasn't an encode: still in review,
  held, dry run, already published or an error. The queue is now cleared
  however the action ends.
- **Chapters follow the play order.** Chapter timelines walked the files sorted
  by name (`Track 1, 10, 2`) while the audio was joined in natural order
  (`1, 2, 10`), so titles and boundaries were wrong. Both now use the concat
  order.
- **The settings page shows your real environment.** The defaults are read
  from the live config, not a hardcoded copy, so `MAX_RUNTIME_DELTA=0.40`
  shows 40%. Reset returns the tier in the select's casing, so the select is
  never left blank. `SCAN_INTERVAL_MIN` can be any value from 1 up, and an
  unusual env bitrate, region or tolerance is offered as a choice. Save had
  also been posting nothing at all, because it read the value off each
  setting's wrapper `<div>`. It now reads the real control and posts only the
  fields you changed.
- Audnex chapters start at `startOffsetMs` when Audnex provides it, so an
  intro or a gap no longer shifts every chapter after it.
- A dead ASIN pin says "so nothing was matched" (no search runs any more).
- Delete errors are always valid JSON. A permission error is reported
  separately from a read-only mount, and a source that was only partly deleted
  is reported as such: the row and the output are kept instead of claiming the
  source was kept.
- The re-check banner's flag is cleared atomically, so a re-check that lands
  at the same moment is no longer overwritten.
- Convert anyway in dry run records a dry run, not "already published".
- The output is re-checked after taking the encoder lock, so a manual action
  and the daemon can't both encode the same book. An already-published
  "ready" book keeps its output path and isn't re-matched on every scan.
- `?q=` searches and `/cover?path=` are decoded once, not twice, so paths
  and searches containing `%` work.
- Edit ASIN on a shelf card works when the book isn't in the table (another
  status filter, past the row limit, or hidden by the search box): the page
  reloads on a view that has the book, with its panel open.
- "ffmpeg failed:" always carries ffmpeg's error text, because the stderr
  reader is joined before its text is read.

### Changed
- `unitAction` and `rowAction` are merged into one `abUnitAction(btn,
  action)`. A refused action now shows its error instead of reloading
  silently.
- Each conversion builds its chapter plan once, from the durations the audit
  already probed, and hands it to `encode()`. Source files are no longer
  ffprobed again for a second plan.
- `UnitState.overrides` is gone. Operator overrides are owned by
  `set_overrides()`/`get_overrides()`, and `save()` never writes that column.

## [0.14.3] - 2026-11-08

### Changed
- **The Audible match block shows the author.** "Author: Michael J. Sullivan"
  sits right under the matched title, next to the narrator line that 0.13
  added.

## [0.14.2] - 2026-11-08

### Changed
- **Delete means permanently deleted.** The owner's call: the library mounts
  read-write again (README, docker-compose, CA template), so Delete removes
  the source folder *and* the published output, exactly as the dialog says.
  The read-only graceful mode stays: mount the library :ro and Delete adapts
  - it removes the published output, keeps the source folder, and says so in
  the dialog and toast. Both behaviors are covered by tests.
- The code audit found and fixed the bugs in 0.14.0/0.14.1 first; the only
  writes to the source library remain the explicit Delete path.

## [0.14.1] - 2026-11-08

### Fixed
- **Delete works on a read-only library — and tells the truth.** The hard
  delete was built when the library was mounted read-write; on the
  recommended read-only mount it errored with "source removal failed:
  Read-only file system". Now a delete always removes the published output
  and forgets the book; when the library is read-only it says so plainly in
  the dialog and the toast: the source folder stays on disk and the book
  reappears on the next scan unless the folder is removed from the share.
  Other source-removal failures (permissions, disk errors) still fail loudly.
  Regression test covers the read-only path.

## [0.14.0] - 2026-11-08

### Added
- **The conversion queue is visible.** Every Convert anyway / Retry now /
  Use this ASIN click joins a real queue. Queued books leave the Review/Held/
  Failed lists and the sidebar counts (they were sitting there doing nothing),
  and a "Waiting to convert" strip shows what's next plus how many are in
  line; the Now-encoding strip adds "N waiting in queue". If the container
  restarts, the queue empties and the books reappear in their lists.
- **A full code audit landed** (four parallel deepseek-v4-pro reviews over all
  5,186 lines plus the test suite). The bugs below came out of it; the audit
  also confirmed the test suite is genuine and mapped its gaps.

### Fixed
- **Books without a cover no longer produce a broken ffmpeg command.** The
  tags/chapters input index was hardcoded to 2, but without a cover the
  metadata file is input 1 - every no-cover book lost its tags and failed the
  pre-publish verification. The index is now computed, and the muxer is told
  to ignore any chapters riding on the concat input so they cannot double the
  chapter list.
- **The Auto-convert tier setting actually works now.** The settings page
  saves HIGH/MEDIUM/OFF in uppercase and the tier lookup used lowercase keys,
  so every override fell back to HIGH - setting Medium or Off in the UI did
  nothing (and Off silently behaved as High). Regression tests cover it.
- **A dead ASIN pin can no longer convert a different edition.** When a
  pinned ASIN has no catalog data (or the catalog hiccups), the book now goes
  to review instead of falling through to a fresh search that might
  auto-convert something else.
- **Non-English matches are capped at MEDIUM.** The language penalty applied
  only to the ranking score; grading read the raw similarity, so a
  foreign-language edition with an exact title/author match graded HIGH and
  auto-converted.
- **The MEDIUM grading path now needs a margin.** A match tied with a
  different work (margin 0) no longer converts when the tier is Medium.
- **The review panel's "why" text names the real tier** instead of always
  saying "Auto-convert is set to High", including an explicit message when
  auto-convert is off.
- **A re-check banner shows once.** The re-open flag is consumed the first
  time the page displays it, so the panel stops popping open on every refresh
  afterwards.
- **A non-numeric MAX_RUNTIME_DELTA env value no longer crashes startup.**

## [0.13.4] - 2026-11-08

### Fixed
- **A re-check of an already-converted book can no longer downgrade it.**
  `convert_unit` returns "nothing written" both for a dry run and for "the
  output already exists", and the recorder treated both as `ready` - wiping
  the row's output path and chapters. Found live: Re-check all hit one
  converted book whose m4b already existed and flipped it to "ready" with a
  wrong dry-run note. Now the recorder distinguishes the two cases: a dry run
  is still `ready`, and an already-published book with an existing converted
  row is left untouched (its row keeps the output path, chapter count and
  detail). A book with no previous row gets an explicit
  "already published - the output file exists" note instead of a phantom
  dry-run message.

## [0.13.3] - 2026-11-08

### Added
- **"Scan finished" toast.** A pass can end faster than the page's first status
  poll, so even the spinner can be missed. When a page loads within ~20 seconds
  of a scan pass ending, it now toasts the outcome: "Scan finished - 98
  checked, 0 converted, 0 held, 0 failed". Quiet passes are now provably
  quiet instead of invisible.

## [0.13.2] - 2026-11-08

### Added
- **Re-check all.** A new button next to Scan now re-audits every book against
  Audible, including ones that already have a verdict. This is what fills in
  the "Other editions seen" panel for a whole existing library in one pass
  (and refreshes chapter data along the way). Books still follow the
  auto-convert rules - only a HIGH-confidence match converts. The scan
  progress indicator covers the pass; expect it to take a while (98 books =
  98 catalog lookups).

### Fixed
- **The scan indicator explains quiet passes.** A plain Scan now skips books
  that already have a verdict and can finish in under two seconds - faster
  than the first status poll, so the indicator was invisible. The controls
  row now explains what Scan now covers in its tooltip, and Re-check all is
  the button for a full pass.

## [0.13.1] - 2026-11-08

### Added
- **Scan progress is visible.** Pressing Scan now shows a spinning
  "Scanning n/m…" indicator in the controls row, and the Scan button disables
  and relabels itself for the duration. The page stops auto-refreshing while a
  scan pass runs (it used to reload on every change, fighting the scan), then
  refreshes once when the pass ends so the fresh results appear. A page loaded
  mid-scan shows the indicator immediately.

### Changed
- **Removed the "auto: high" tag** from next to the version badge. The tier
  belongs in Settings, where it is explained; the header just showed a code
  fragment nobody asked for.

## [0.13.0] - 2026-11-08

Four ideas from the Chaptarr / Listenarr comparison landed. The fifth
(metadata consensus) is deferred - see the backlog for why.

### Added
- **Chapters survive the merge when the sources have them.** The m4b builder
  now reads the chapter tags inside the source files themselves and uses them
  for the merged book's chapter list, keeping the publisher's own titles
  ("Chapter One" beats "01 - Part_01.mp3"). Across a multi-disc rip the
  markers stack onto one continuous timeline so disc two's chapter one starts
  where disc one ended. The rules, in order: source tags win for single-part
  m4b/mp3 sources; for multi-part merges or odd containers the Audible
  chapter data is preferred (per-file tags can repeat or drift at part
  boundaries); with no tags anywhere and no usable Audible data, it falls
  back to one chapter per file as before. The log line now says which won -
  `chapters: 31 from source-embedded (31 chapters)`, audnex, or per-file.
- **Other editions are one click away.** While matching, the top runners-up
  from the Audible search (usually other editions of the same book - unabridged
  vs abridged, different narrators) are now saved with the book. A new "Other
  editions seen" section in the book's detail panel lists them with a
  "Use this edition" button that locks the match to that ASIN and re-checks
  the book, reusing the existing pin flow.
- **Named quality profiles on the settings page.** A select at the top
  presets the two conversion settings: Balanced (HIGH tier, 128k floor),
  High (HIGH tier, 256k floor) and Source-match (HIGH tier, 64k floor, which
  keeps the source bitrate as-is). Editing either setting afterwards flips
  the profile to Custom so it is visible when the settings stopped being a
  preset. All six existing settings behave exactly as before.
- **Narrator now surfaces in the UI.** The detail panel's "The Audible match"
  block shows "Narrated by …" when the catalog knows the narrator, and the
  metadata editor's narrator box pre-fills its suggestion from the match
  (the narrator tag in the m4b and the editor field itself existed already -
  this closes the loop from match to editor).

### Fixed
- **The settings page's Save button works again.** The page's JavaScript was
  being served with doubled braces from a templating artifact, which made the
  whole script a syntax error - Save, Reset and toast feedback silently did
  nothing (the underlying POST handler was fine; the buttons just couldn't
  call it). The script is now plain JavaScript and parses.

## [0.12.5] - 2026-11-08

### Changed
- **The ASIN row speaks plain English.** "Pin an exact ASIN:" is now "Lock this
  book to one exact Audible entry:", the hint explains what locking actually does
  (every future scan checks this book against this exact entry instead of
  guessing), and the Edit ASIN / Use this ASIN tooltips say "lock" instead of
  "pin".
- **The README now tells the truth about source safety.** The beta disclaimer
  explains the real mechanics: the source library is only ever read, converted
  books are written to the separate output library, and the hard delete is the
  one destructive path. (A stale note claimed converted sources were moved to a
  trash folder - that behavior never shipped, and the README no longer claims it.)

## [0.12.4] - 2026-11-08

### Changed
- **The detail panel layout matches the approved mockup.** The cover now sits
  beside the explanation instead of below the buttons; "Why it's waiting for
  you" and "Your options" stack in one column next to it; Convert anyway is the
  filled amber primary and Retry now the ghost button; the ASIN pin row carries
  a "Pin an exact ASIN:" label, the current ASIN pre-filled, and the hint line
  underneath. Delete moves to its own row at the very bottom, away from the
  action buttons.
- All detail section headers (including Your source files / What you'll get /
  The Audible match) render in the amber accent, and the big cover grew to
  190px, as in the mockup.

## [0.12.3] - 2026-11-08

### Changed
- **The review panel speaks plain English.** "Why it is review / What to do /
  Before / After / Decision" are now "Why it's waiting for you / Your options /
  Your source files / What you'll get / The Audible match", with status-specific
  headers everywhere ("Why it failed", "Why it's paused", ...). The field copy
  reads like sentences: "32 audio files in 1 part", "31.79 hours of audio",
  "Audio format not detected in the files". The match block names the book and
  links the ASIN to Audible, and a LOW/MEDIUM/HIGH confidence meter sits under
  the explanation.
- **Every advice string was rewritten** in the approved plain-English voice
  (converted, ready/dry-run, interrupted, failed, held, unreadable sources,
  no-match, collection, low confidence, medium-confidence fallback, dead pinned
  ASIN, never-scanned).
- **Book action buttons now live inside the detail panel** - Convert anyway /
  Retry now / the ASIN pin row sit right under "Your options" instead of only
  on hover at the end of the table.

### Added
- **Manual re-checks that still need a decision re-open their panel.** Retry
  now and Use this ASIN run a manual re-check; if it still ends below your
  auto-convert level (or held/failed), the detail is flagged, the page reloads
  and the panel re-opens by itself with an amber banner saying what the
  re-check found and what to do next. If the re-check passes, the book simply
  starts converting and the panel stays closed.

### Fixed
- **A same-status re-check used to go unnoticed.** The page only reloaded when
  book counts changed, so a Retry now that ended in the same status refreshed
  nothing while a panel was open. The page now watches a change signature that
  moves on every row write.
- **Detail panels no longer persist across refreshes.** Every panel starts
  closed on page load; the only panels that open by themselves are the ones a
  manual re-check asked to re-open.

## [0.12.2] - 2026-11-08

### Changed
- **Both "Audiobind" names are links home.** The sidebar brand and the page
  title now take you back to the main library view from anywhere (Settings
  included) - they used to be dead text.
- The lone "auto: high" indicator that floated at the far right of the header
  now sits with the version badge instead of hanging by itself.

## [0.12.1] - 2026-11-08

### Fixed
- **Column sorting works again - on every column.** A shadowed variable in the
  row renderer replaced each book's five sort attributes with a literal `{}`,
  so clicking any column header (not just Status and Tier) silently sorted
  nothing. The reason-line block was overwriting the sort-attribute string with
  the parsed detail blob; it now uses its own variable. Regression test asserts
  every rendered row carries all five sort keys, with and without a reason line.

### Added
- **What the tiers mean, in Settings.** The Auto-convert tier dropdown now
  explains HIGH (strong title+author match with a clear margin - safe to
  auto-convert), MEDIUM (good match, weaker evidence), LOW (held for review -
  fix with Edit ASIN), and COLLECTION/NONE (never auto-converted).

## [0.12.0] - 2026-11-08

### Added
- **Settings page** at `/settings` with six controls: auto-convert tier, output quality floor,
  wrong-edition tolerance, scan interval, CPU priority (nice), and catalog region. Values are
  persisted in the database and override environment defaults. The daemon wakes early when the scan
  interval is lowered and every consumer reads the effective value.
- **Settings link** in the left rail (gear icon, below Library).
- **`/api/settings` endpoint** with server-side validation; `/api/state` now includes an effective
  `settings` object and uses the effective `auto_convert` for the top-bar indicator.
- **README installation section** with Unraid (manual template), `docker run`, and Docker Compose
  paths, plus a first-run paragraph.

### Changed
- **Row counter removed** from the toolbar next to the search box — the static "N books" / "N of M
  shown" label, the `.ab-shown` CSS, and the JS that updated it are gone. The empty-state message
  is unchanged.

## [0.11.8] - 2026-11-08

### Fixed
- **The expanded detail panel no longer forces the page sideways.** The detail
  row inherited the books table's no-wrap cell rule, so the Why/What text, the
  Before/After blocks and the metadata hint could not wrap and pushed the table
  wider than the screen. The detail row now wraps text normally; the compact
  book rows keep their no-wrap cells.

## [0.11.7] - 2026-11-08

### Fixed
- **The hover action buttons no longer clip at the screen edge.** The three
  row buttons (Retry now / Convert anyway / Edit ASIN) were wider than the
  actions cell at typical viewports, and the cell's hidden-overflow clipped
  them mid-word. They now wrap to a second line inside the cell when space is
  tight, with tighter padding so all three fit on one line at 1080p.

## [0.11.6] - 2026-11-08

### Fixed
- **The table can no longer grow past its columns.** The books table now uses
  `table-layout: fixed`, so long titles can never push the STATUS/TIER/RUNTIME
  columns (and the hover actions) off-screen again - the max-width cap alone did
  not hold under auto layout. The BOOK column is capped at `min(560px, 30vw)`
  with the title truncating on ellipsis, and the freed width flows into the
  actions column where the hover buttons sit, right of Last Scan like the
  mockup. The hover overlay is clipped inside its cell, so no width produces a
  horizontal scrollbar.

## [0.11.5] - 2026-11-08

### Fixed
- Rail footer now wraps long host paths inside the sidebar (overflow-wrap:anywhere, 10.5px).
- BOOK column constrained to 38%/520px; title and author truncate with ellipsis.
- Hover action buttons anchored inside a fixed-width last column (170px), no longer cause horizontal scroll.

### Changed
- Delete confirmation is now a shared modal overlay instead of an inline strip.
- Row-hover "Use this ASIN" renamed to "Edit ASIN"; clicking it opens the detail panel and focuses the ASIN input (shelf cards too). Panel button unchanged.

## [0.11.4] - 2026-11-08

### Fixed
- The rail footer still said the library was "(read-only)" after 0.11.3 made it
  read-write for the delete feature. The stale note is gone.

## [0.11.3] - 2026-11-08

### Added
- **A plain-English reason line under the title for problem rows.** Held, review
  and failed units now show the "why" text from their advice explanation directly
  in the books table (amber for held/review, red for failed), so you can see what
  is wrong without expanding the detail panel.
- **Delete a book — permanently.** A Delete button in the detail panel's action
  row opens a warning dialog ("This permanently deletes the book's source folder
  and its published files. This cannot be undone."); deleting requires clicking
  the red "Delete permanently" button. The deletion removes the book's source
  folder under the library and its published output folder under the output
  library, then drops the book from the state database. It refuses while the
  book is encoding and on any path that would escape the library or output
  roots. (The library mount must be read-write for the source deletion.)
- **Hover tooltips on every control.** Scan now, Pause, Stop, Resume, Dry run and
  the per-book actions each explain what they do before you click.
- **Host paths in the rail footer.** Optional `HOST_LIBRARY` / `HOST_OUTPUT`
  environment variables are shown when set, so the footer names the real Unraid
  folders instead of the container's `/library` and `/output`. The stale
  "(read-only)" note was removed - the library is mounted read-write since the
  delete feature exists.

### Changed
- **The books table is more compact.** The permanent action-buttons column is
  gone — Retry now / Convert anyway / Use this ASIN now appear on row hover as a
  compact overlay with a solid background, matching the approved mockup. The
  column no longer reserves ~350px of width, so the table fits at 1080p without
  horizontal scrolling.
- **The Dry run button sits with the other controls** (Scan now / Pause / Stop)
  instead of alone at the right edge of the control row.

### Fixed
- No fixes in this release.

### Added
- **The rail footer shows the real host paths.** The container only ever knows `/library` and
  `/output` - meaningless names on a NAS. Two optional environment variables, `HOST_LIBRARY`
  and `HOST_OUTPUT`, are now displayed in the rail footer when set (the Unraid template ships
  them with the actual share paths); without them the container paths are shown as before.

## [0.11.1] - 2026-11-08

### Added
- **Every manual action now answers.** Retry now / Convert anyway / Use this ASIN show a toast
  ("pinning B013ILGDHQ - re-checking…") immediately, and the button itself flips to "working…" —
  previously a click was followed by silence until the next render.
- **A pinned ASIN that Audible will not serve is explained, not swallowed.** Some ASINs are
  ghost catalog entries: the API returns `REGION_UNAVAILABLE` (checked across five regions) and
  no metadata at all. When a pin falls back to the search result, the book's Why/What panel now
  says so in plain English and notes that the pin stays saved.

### Fixed
- **The sticky table header stopped one column short.** The Book header cell carried the
  `ab-bookcell` class, which also styles the body's title cell as `display:flex` - the same
  class-collision family as the old `.bar` bug, and it broke the sticky bar's layout so it did
  not span the full width. The header cell now has no cell class and the rule is scoped to
  `td.ab-bookcell`.
- The rail's Review glyph was the invalid entity `&flag;` (rendered as literal "&flag;" text)
  and Library used the nonexistent `&boxur;`; both are real unicode glyphs now.
- The rail footer's paths are labelled (`library /library (read-only)`, `output → /output`)
  instead of two bare paths.

## [0.11.0] - 2026-11-08

### Added
- **Left sidebar rail** with live unit counts for Library, Review, Held, and Failed. Clicking
  an attention item sets the corresponding status filter; "Library" clears all filters.
- **Needs-attention shelf**: collapsible card strip showing held/review/failed units (failed
  first, capped at 12 with "+N more"), each with cover, explanation, and quick-action buttons
  (Retry now, Convert anyway, Use this ASIN). Collapsed state persists in localStorage.
- **Pinned now-encoding strip** showing live title, percent, speed, and ETA with Pause/Stop.
  Hidden entirely when no encode is running — no empty stub.
- **Hover row actions** on problem rows (held/review/failed) in the table: Retry now, Convert
  anyway, and Use this ASIN appear on row hover without needing to open the detail panel.

### Changed
- **Full page redesign** matching the approved dark-theme mockup: left sidebar + main content
  layout, CSS custom properties, Inter/JetBrains Mono approximated with offline-safe system
  font stacks (no Google Fonts — the container works without internet).
- Stats display replaced with a slim monospaced stats line (hours, GB, progress with mini bar).
- Filter chips restyled as rounded pills matching the mockup's toolbar.
- Status pills and tier badges redesigned with coloured dots and soft backgrounds.
- Detail panel restyled with darker background and tighter spacing; metadata editor unchanged.
- Search box and controls row restyled to match the new design vocabulary.

### Fixed
- All existing API endpoints, polling behaviour, sessionStorage persistence, and dry-run toggle
  preserved unchanged. Page polls every 2s with the same busy-guard rules (open panels, focused
  search, interactive elements prevent reload).

## [0.10.1] - 2026-11-07

### Fixed
- **Most book covers showed a placeholder.** The ASIN-derived Amazon URL pattern resolves for
  only some ASINs; the rest return a 43-byte 1x1 tracking pixel with HTTP 200, which the
  download correctly rejected but then remembered as a six-hour miss. `/cover` now asks the
  Audible catalog for the real `product_images` URL for the ASIN first (the lookup is
  memoised with the same 15-minute cache as every other catalog call, so repeats are free),
  and falls back to the pattern only when the catalog has nothing. Books whose match data
  already carries an image URL still use it without any lookup. Miss markers from the
  pattern-URL era were cleared so every cover gets a fresh attempt on first view.

## [0.10.0] - 2026-11-07

### Added
- **Search and column sort in the books table.** A live search box filters on title, author and
  path (case-insensitive; every whitespace-separated term must match), and the column headers
  sort on title, status, confidence tier, runtime and last scan, with the direction toggling on
  re-click and an arrow marking the active column. Search composes with the existing status
  chips. The rules are not JS-only: `web.search_matches()` and `web.sort_value()`/
  `web.sort_units()` run the same logic server-side, and the chosen column and direction are
  stored in the state database, so a restart restores them.
- **Cover art in the table (48px) and the detail panel (150px).** Covers come from the
  `cover.jpg` already published next to a finished m4b, or from the catalog image URL now
  persisted with the match data (`Product.image`); books matched before 0.10.0 fall back to the
  Amazon URL derived from their ASIN. Everything is served by `/cover`, which fetches an image
  at most once into `STATE_DIR/cover-cache` and serves it from disk forever after, so the page
  still renders with the network down. A failed fetch leaves a six-hour `.miss` marker so a dead
  cover is not re-requested on every poll, and a miss falls back to a neutral placeholder. Only
  an ASIN-shaped string can become a cache filename, and a published cover must resolve inside
  `OUTPUT_ROOT`.
- **A metadata editor in the detail panel.** Title, author(s), narrator(s), series and series
  index can be corrected per book and are stored as overrides in the units table, beside the
  ASIN override they follow; `save()` leaves the column alone, so a correction survives later
  rescans. The overrides are written into the catalog payload before anything reads it, so the
  m4b tags, `metadata.json` and the author/title filing layout all agree. Corrected fields are
  marked *custom* in the panel and the book carries a badge in the table. An empty box means "no
  override" rather than "blank this field", so clearing a box hands the field back to the
  catalog; the catalog value is shown as the box's placeholder. Saving is one request with
  inline feedback - no page reload, and no library scan.
- **A catalog lookahead during the encode.** While a book encodes, one background thread does
  the next eligible book's catalog search and chapter fetch, so the main loop does not wait on
  the network when it gets there. Successful catalog responses are memoised by URL (15 minute
  TTL, bounded at 256 entries; failures are never cached), which is where the pipeline already
  looks. Exactly one lookahead runs at a time, the thread only reads `State` through the shared
  `RLock` and writes nothing, and any failure is logged and forgotten - the normal path simply
  fetches again.
- **Stats cards on the dashboard**: total hours of audio converted, total GB written to the
  output tree, and a library progress bar (converted vs total discovered units) in the existing
  card style. The numbers are computed from the state database on each render - output sizes are
  recorded at publish time, so nothing scans the output tree - and the same block is served on
  `/api/state` as `stats`.

### Changed
- The page no longer reloads while a detail panel is open or while the search box is focused or
  non-empty, so a refresh cannot interrupt reading or typing; open rows persist in
  `sessionStorage`. Table columns have fixed widths so no header truncates.
- The stylesheet and the script moved out of the `PAGE` format template into their own
  constants. CSS and JS braces no longer have to be doubled, which is what produced the template
  bugs in the 0.9.x line. Every class added in 0.10.0 is `ab-` prefixed and a test enforces it.
- The test suite covers the new work: the search filter, the sort comparator, override
  application in tag and `metadata.json` writing, cover caching with the network down, prefetch
  thread safety under concurrent `State` access, and the stats computation. `docs/verify-page.py`
  additionally boots the real server and checks the served HTML and inline JS.

### Fixed
- **The test suite collected nothing outside the container.** `tests/` was not a package, so
  `python3 -m unittest discover` silently ran zero tests on Python 3.12+, where namespace-package
  discovery was removed. With `tests/__init__.py` in place the documented command collects the
  whole suite - 185 tests at this release.
- **Total GB written was understated by about 2.4%.** The stats block divided megabytes by 1024,
  but `out_mb` is recorded as bytes/1e6, so a GB here is 1000 MB; 2560 MB read as 2.50 GB
  instead of 2.56 GB.
- The library progress bar reused the live encode bar's `.ptrack` class. It now has its own
  `.ab-statbar`/`.ab-statfill`, so restyling the encode bar cannot deform a stat card - the same
  class collision that once crushed the toolbar.
- A second catalog lookahead could start while the first was still being spawned: the guard read
  `Thread.is_alive()`, which is still false between construction and `start()`. The busy flag is
  now set inside the lock before the thread starts.
- `State.last_run()` read the database without taking the shared lock. Harmless while only the
  daemon and the web handlers existed; a background prefetch thread makes it a real race.
- The two tests that serve real HTTP endpoints bound fixed ports (8096/8098) and could fail with
  `OSError: [Errno 98] Address already in use` when a listener from a previous run lingered. They
  now ask the kernel for a free ephemeral port.

## [0.9.3] - 2026-11-01

### Added
- The status page now declares a favicon and theme colour, so the browser tab shows the Audiobind
  icon instead of a blank page glyph. The icon is served from the container at `/favicon.svg`, and
  the image carries `icon.svg` so it works without internet access.

## [0.9.2] - 2026-11-01

### Fixed
- **The daemon could wedge and stop converting anything.** The daemon thread, the web handlers and
  the manual Retry/Convert actions all shared one SQLite connection with no lock and implicit
  transactions, which surfaced as `sqlite3.OperationalError: cannot start a transaction within a
  transaction` and left 21 books sitting in `ready` forever. Writes are now serialised behind an
  `RLock`, the connection runs in autocommit with a 30 s busy timeout, and there is a test that
  hammers it from four threads.
- Only one book is encoded at a time: a manual action now waits for the daemon's current book
  instead of running a second ffmpeg alongside it.

## [0.9.1] - 2026-11-01

### Fixed
- Books recorded before 0.9.0 keep their runtime comparison in the note rather than the detail
  blob, so their "why it is held" explanation only showed half the story. Both numbers are now
  recovered from the note.

## [0.9.0] - 2026-11-01

### Added
- **"Why it is held / in review" and "What to do"** at the top of every book panel, in plain
  English. A held book now shows both runtimes and the percentage difference and explains that it
  is usually a different edition or missing parts; a review book names the actual reason (no
  catalog match, weak match, unreadable source files, looks like several books) and the specific
  next step - Retry, paste an ASIN, Convert anyway, or split the folder.
- The catalog comparison (matched title, ASIN, runtime) is stored with each book, so the
  explanation survives restarts and does not depend on re-querying Audible.

## [0.8.1] - 2026-11-01

### Fixed
- An expanded book panel closed itself after a few seconds: the page refreshed on a fixed 10 second
  timer. Open panels are now remembered in `sessionStorage` and restored after any refresh, and the
  page only reloads when the status counts actually change.

## [0.8.0] - 2026-11-01

### Added
- **Per-book actions**, so `review` is no longer a dead end. Expand a row and you get:
  - **Retry now** - re-audit and convert under the normal rules (useful after you fix a source file
    or change `AUTO_CONVERT`).
  - **Convert anyway** - the operator override: ignore the confidence tier, the runtime hold and
    the damaged-source hold. The output is still verified before it is published.
  - **Use this ASIN** - pin the book to a specific Audible entry when the automatic match picked
    the wrong edition; the override is stored and used on every later scan.
- `POST /api/unit {"path": ..., "action": "retry" | "force" | "set_asin", "asin": ...}`.

### Fixed
- Rows recorded before 0.7.0 showed no size in the detail panel even though the columns held it.

## [0.7.0] - 2026-11-01

### Added
- **Filter chips by status** (`all`, `converted`, `ready`, `review`, `held`, `failed`,
  `interrupted`) with live counts, so the books waiting for review are reachable instead of being
  buried below the fold.
- `/api/units?status=ready` returns the filtered list as JSON for scripting.
- The detail panel now shows the full source path, not just its size and codec.

### Fixed
- The table silently showed only the newest 40 rows even when there were far more books. It now
  lists every matching unit (capped at 400 with an explicit note), sorted by title when filtered.

## [0.6.1] - 2026-11-01

### Fixed
- The row expander used a Unicode triangle that renders as a tofu box in the default UI font;
  it is now a plain `+` / `-`.
- Rows recorded before 0.6.0 say "codec not recorded" instead of inventing `0 MB / unknown codec`.

## [0.6.0] - 2026-11-01

### Added
- **Before/after detail on every row.** Click a book in the activity table to expand a panel
  showing what it was (parts, files, size, runtime, codec/channels), what it became (file, size,
  runtime, chapters and where they came from, full path) and the decision (match confidence, ASIN,
  notes). Stored as JSON on the unit, so it survives restarts.

### Fixed
- **A book that is already an AAC `.m4b`/`.m4a` is no longer re-encoded.** It is remuxed
  (`-c:a copy`), so chapters, tags and cover are rewritten while the audio samples are untouched.
  Anything not AAC (e.g. ALAC, or mp3 that only pretends to be m4b) still converts normally.

### Changed
- **Default bitrate is now 128 kbps** (was 64), and it acts as a *floor*: a source richer than the
  floor keeps its own bitrate (a 256 kbps mp3 stays 256 kbps), anything below is lifted to it, and
  the result is capped at 320 kbps.

## [0.5.3] - 2026-11-01

### Fixed
- A book with unreadable source files is now held for review **before** encoding, instead of
  spending minutes producing a short file that then fails verification (`1984` hit this: 168 files,
  one unreadable, output came out at 5.2 h against 9.7 h of sources).
- When the merged output is shorter than its sources, the error now says so in hours and quotes
  the first ffmpeg complaint, instead of a bare pair of second counts.

## [0.5.2] - 2026-11-01

### Fixed
- `last scan` now updates at the start of a pass as well as after each book, so it reads fresh
  while a long scan is still running instead of showing the previous run's age.

## [0.5.1] - 2026-11-01

### Fixed
- The control bar collapsed into colored slivers: the new progress track used the class `bar`,
  which is already the class of the toolbar container, so `height:8px; overflow:hidden` clipped
  every button. The track is now `.ptrack` and the toolbar is `.toolbar`.
- `last scan` no longer shows a stale time during a long pass - the heartbeat is updated after
  every book, not only when the whole scan ends.

## [0.5.0] - 2026-11-01

### Added
- **Progress bar for the book being encoded.** ffmpeg runs with `-progress pipe:1` and the
  percentage, realtime speed, elapsed time and ETA are published on the status page, refreshed
  every 2 seconds without reloading the page. The same values are in `/api/state` under
  `progress` for scripting.

### Fixed
- `render()` shadowed its `state` argument while building the progress text, which would have
  broken the activity table.

## [0.4.0] - 2026-11-01

### Added
- **Stop now** button. Unlike pause (finish this book, start nothing new), stop aborts the running
  ffmpeg immediately. Stopping is safe by construction: the encode writes into the work directory
  and only moves into the library after verification, so an aborted conversion leaves the partial
  file in the work directory, which is deleted. The book is marked `interrupted` and retried on the
  next scan from scratch (nothing is resumed, so a half-written file can never be published).
- The page names the book currently converting, so pause-vs-stop is an informed choice.

### Changed
- The activity table's `hours` column is now `runtime` - it is the on-disk running time of the
  source files, used to prove a multi-part set is complete.

## [0.3.0] - 2026-11-01

### Added
- **Dry-run toggle on the status page.** `DRY_RUN` no longer requires editing the container; the
  button switches between deciding-only and writing, and the choice survives a restart. The
  environment variable remains the default for a fresh install.
- The button turns amber when dry run is on (clicking it arms real writes) and red when writing.

### Changed
- `pipeline` reads the effective dry-run state from the run controls rather than the environment.

## [0.2.0] - 2026-11-01

### Added
- **Controls on the status page**: `Scan now`, `Pause after this book` and `Resume`. Pausing stops
  the daemon before it starts another book (the one in flight finishes), and the paused state is
  remembered across container restarts.
- `POST /api/control` with `{"action": "scan" | "pause" | "resume"}` for scripting.
- The page shows a running/paused pill and refreshes itself every 10 seconds.

## [0.1.4] - 2026-11-01

### Added
- Every release tag now publishes a GitHub Release whose body is this changelog section,
  generated by `scripts/release_notes.py` in the build workflow.
- New application icon: a tetra-teal spined book with a waveform across the cover, verified
  legible at 32 px.

## [0.1.3] - 2026-11-01

### Fixed
- Dry runs no longer record books as `converted`. They get their own `ready` status, shown as a
  separate card on the status page, so a dry-run pass cannot be mistaken for real output.

## [0.1.2] - 2026-11-01

### Fixed
- `audiobind health` prints "no scan recorded yet" instead of the nonsensical "infs" before the
  first scan completes.

## [0.1.1] - 2026-11-01

### Fixed
- `audiobind version` and `audiobind health` no longer fail when no volumes are mounted. The
  output-path write check now runs only for the commands that actually write (`audit`, `scan`,
  `convert`, `daemon`), which is what a container healthcheck needs.

## [0.1.0] - 2026-11-01

First public release.

### Added
- Book *unit* discovery: sibling `Part N` / `Disc N` folders (including CamelCase names such as
  `StoneColdUnabridgedPart2`) are grouped into one book, and a bare `Disc1` keys on its parent so
  a 9-disc set does not become nine one-hour books.
- Catalog verification against the public Audible search API plus Audnex: title, author, narrator,
  series, ASIN, genres, description, cover.
- Confidence grading (`HIGH` / `MEDIUM` / `LOW` / `COLLECTION` / `NONE`) with the match margin
  measured against the best *different* work, so duplicate editions do not count as ambiguity.
- Completeness proof: summed runtime is compared with the catalog runtime; a set that is short is
  reported, never silently merged.
- Merge and convert to a single m4b (`ffmpeg` concat, AAC 64 kbps mono by default) with Audnex
  chapter marks scaled onto the real timeline, embedded cover art and a full tag set.
- Publishing to `Author/Title/Title.m4b` or `Author/Series/NN - Title/`, with `cover.jpg` and an
  Audiobookshelf-compatible `metadata.json`.
- SQLite manifest so re-runs are idempotent, plus a status page and JSON API on port 8080.
- Unraid template, GitHub Actions image build to GHCR, and unit tests for parsing and grading.

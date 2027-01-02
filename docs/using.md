# Audiobind: using it

[← Back to the README](../README.md)

## Reviewing a list

Use **Retry cover** under a missing cover in Overview. If there is no ASIN, choose an edition in Match first.
On phones, the book window scrolls to keep the field and its hint above the keyboard.

Open a book in the Library table or grid. **Previous** and **Next** follow the filtered order across pages.
After a decision, press **Next** to continue where you left off. Close the window to return to the last book.

After a scan, **Re-check failed matches** lists books with an error or no candidate. Confirm the list
to check just those books. Audiobind skips books changed since the list loaded and shows why.
Even a new HIGH match waits for your decision. This check never converts files.

## Multipart books

Discovery can group siblings with matching names and distinct part numbers such as
`Part 1` and `Part 2`. The largest part can be up to six times the size of the smallest,
including the final part. This bound allows uneven rips and splits sets with a wider
spread. If part sizes are unavailable, discovery uses the names alone. Volume numbers
identify separate books. When multipart books share a parent folder, their guessed
titles retain the volume numbers (for example, `Saga Vol 1` and `Saga Vol 2`).

If a part folder, or a file in one, cannot be read during the scan (a permission problem or a
dropped mount, for example), the book it belongs to is held as **Disc or part missing**. The note
names what could not be read, and the readable tracks are still listed. **Convert** does not
override this hold. Fix the share, then press **Check match**. A part set whose numbers skip one,
such as `Disc 1` and `Disc 3`, or that starts above 1, is held with the same reason. If the book
really has nothing missing, press **Convert**.

## Several books in one folder

A download that holds a whole series as one flat folder of files is split into its books without
moving anything. When a folder matched no single book, Audiobind reads each file's album tag (then
a title tag shared by several files, then the file name once its track or chapter number is taken
off) and, if every file falls into exactly one group of two or more books, stores that split and
drops the folder's own row. The next scan shows one book per group, each keeping its files where
they are. Any file it cannot read, a group with no usable name, or a folder of part or disc
subfolders keeps the folder as one book held for review, as before. When that happens, open the
folder's Review card and press **Split into books…** to see the books found, with their file counts
and lengths. Rename a book or untick one, then confirm. The button writes no media; it only stores
the split.

## Settings tiles

Use **Find a setting…** to search every tab. Try cookie, backup, egress or bitrate. Use the arrow keys
to select a result and Enter to open it, or click the result. Escape clears the search.

The Settings page has five tabs (**Library**, **Watcher**, **Account**, **Advanced**, **Trash**) and their
`?tab=` links. Inside a tab, settings are grouped into numbered tiles, and the numbering starts at 1 on each
tab. Each tile shows a dot and a word: green **Ready**, amber **Needs a look** (set, but a check failed or
something needs attention) or red **Not set**. The line under the name says what the current state means
for you. Tiles stay on the page and dim once they are ready. Open a tile to edit its fields there. Each
tile has its own **Save**, which saves only that tile's fields. A **Save and test** button saves the same
fields first, plus only what its test cannot run without, and the line above the button names it: the
tracker's **Save and test tracker** also saves the Session tile's cookie name and value, which the search
sends. Hardcover's **Save and test** and **Update index now** save only their own settings. Edits on other
tiles and tabs stay unsaved, and the test's answer keeps the save's note (for example *unsaved changes
remain*) in brackets after it. A tile whose value is set in the container
has a **Check** button instead. **Save settings** at the bottom still saves every change on every tab.
Edits made while a save is in progress stay unsaved until the next Save. This also applies to **Reset**
and to the setup guide's tracker step. Automatic page reloads after saving are skipped while unsaved
edits remain.

**Settings → Library → Backups** shows the last successful snapshot and how much space the copies use.
Audiobind saves the state database daily in `STATE_DIR/backups` (normally `/config/backups`) and keeps
seven verified copies by default. Choose **Snapshot now** to save a copy immediately, even if daily
snapshots are off. Copies include pins, wishlist entries and saved passwords, and exclude audio.
Keep a separate, protected copy on another device in case the drive fails.

### Restoring a backup

In **Settings → Library → Backups**, choose **Restore** beside a snapshot and confirm. You can
**Cancel staged restore** before restarting. The request expires after seven days. Restart the
Audiobind container in Unraid, then return to **Backups** to see the result. Audiobind saves
the current database first as `backups/audiobind.db.pre-restore-<timestamp>`. These safety
copies stay outside daily rotation. Restoring also rolls back saved passwords and settings.

| Tab | Tiles |
|---|---|
| **Trash** | Set retention, restore deleted files or permanently remove an entry |
| **Library** | **1 Output folder**: the Output path and the converted-book count. **Check** writes one hidden test file into the output folder and deletes it. It never touches books, and it refuses to run if the output folder overlaps the library, or cannot be compared with it (a folder path that cannot be resolved). **2 Publishing rules**: quality profile, output format, quality floor and the Audiobookshelf naming layout (Preview / Apply). **3 Scanning**: scan interval, CPU priority, **Books converting at once** (1-6, default 2) and **Waiting list size** (0-500, default 100) - both apply on Save, no restart; a value outside the range is pulled back in and the save says so - and the library **Dry run** switch. **Optional** (collapsed): auto-convert tier, wrong-edition tolerance, Hardcover evidence, **Enhanced matching** (a local community recording index: one *unverified* line in the Match tab for a book the match could not settle; off by default, never changes a grade) and Reset |
| **Watcher** | A short status header first: the watcher's state, **Download wishlist**, **Pause watcher**, **Preview tracker downloads** and the setup guide (**Set up downloading** while it is not set up; its step 4 offers the same tracker preset as the preset box below). Then **1 Tracker**: the preset box, tracker URL, search path, request body, method, encoding and category, the download path and parameters, User-Agent, and **Save and test tracker**. **2 Session**: why Audiobind needs its own session, the cookie name and value, and **Test**. **3 Download client**: which client, its address, login and category (or label), and **Save and test**. Audiobind has no save-path setting: the client's category decides where downloads go. **4 Watching**: VIP / Premium, how often it looks, books per cycle and the download and freeleech limits (the cadence fields appear once the tracker and session are set). **Optional** (collapsed): the container-only `TRACKER_PROXY` / `TRACKER_HOME_IP` note, the guard and address-seen rows, the allowed IP with **Check IP**, and the allowed-IP updater. Each status row sits in the tile it is about. With `ACQUISITION_HIDDEN` set in the code, the tab shows one line instead: *Acquisition source — hidden in this review build.* |
| **Account** | Change password and username, **API credentials** (a list of each credential's label, scope, created and last-used time with a **Revoke** button that asks first, and a form to make a new one: it is shown once), and sign out, in one card. These forms are not numbered. See [API credentials](install.md#api-credentials) |
| **Advanced** | One **Optional** group with the Audible store |

In the setup guide, step 4 (**Your tracker**) offers a list headed **Choose your site**. One definition ships with
the app: **MyAnonamouse**. Its button, **Fill from MyAnonamouse**, fills the empty tracker boxes (address, cookie
name, search path, request, method, encoding and category, download path and parameters, freeleech parameter)
through the same route Settings > Watcher uses, and never replaces what you already saved. Your session value is
never in it: you paste that yourself. A definition is a JSON file with a label and the fields to fill, never your
session, VIP, proxy or an address, and a file that carries one is refused and listed with a message saying why,
with no button. A file of your own in the definitions folder, `/config/tracker-definitions/` (the
`tracker-definitions` folder inside the state directory), is offered alongside the shipped one, and takes its
place if it has the same file name (`myanonamouse.json`); the step says which file it is using. That is also how
to correct an endpoint that has changed, without rebuilding the image. With the single
`/config/tracker-preset.json`, a preset holding the same as a definition is offered once, in the list.

Switching tabs does not reload the page. Values you have typed on another tab are kept, and no check runs
again. A bookmark or a refresh opens the tab named in `?tab=`. A link to a tile, such as
`/settings?tab=library#ab-tile-output`, opens that tile.

If the output folder or the publishing rules need attention, the Library page shows one line about it with
a link to the tile in Settings. The page header also has a compact **Dry run** switch, which works the same
way as **Preview library conversions**.

## Controls in the web UI

The status page lists 400 books at a time (the database picks and orders those 400, so a library of
thousands opens as fast as one of hundreds; books that tie on the chosen sort come in title order, then newest
first, then by path, so a refresh never reshuffles them). Below the list, **Previous** and **Next** move
between pages and the line between them says which books you are looking at ("Showing 401-800 of 1,234").
One filter bar above the list holds every filter: search, **Status** (each status with its count),
**Source** (library or watch folder), **Series**, **Sort**, and one **Clear**. Status, search, source, series
and the page number are all in the address (`/?status=all&series=Dune&page=2`), so a page can be bookmarked,
reloaded, and come back to with the Back button; Previous and Next keep every filter you set. **Series**
lists every series in the books the other filters leave, not only the ones on this page. Typing in the search
box narrows the books on the page; pressing Enter searches the whole library within the chosen status.
A book matches when every search word is in its title, author or folder. A search can have up to 32
words; a longer one (a pasted paragraph, say) is not run, and the list says how many words it had.
Background refreshes wait while an input has focus or a book window, menu or dialog is open. Once you
leave the input or close the window, the results update with your search words still in the box.
Picking a status, source or series loads that view from its first page, and so does changing the sort.

The list has three views, switched with the Grid / List / Table control beside the filter bar: **Grid**
(covers, title, author, status), **List** (one dense line per book, with series and match) and
**Table** (the columns, a small cover and the sortable headers). All three show the same books. The
browser remembers your choice; `?view=grid|list|table` in the address picks one for that page. A book
without a fetched cover shows a tile with its initials.

Clicking a book (or Enter on a focused row) opens its window: cover, status, match and the actions
**Check match**, **Convert**, **Use this ASIN** and **Delete**, then four tabs and a details rail
(ASIN, match percentage and its reason, duration, narrator, series, average bitrate, source path):

- **Overview** - what the book is: its synopsis and series, and what Audiobind recorded when a
  conversion failed or was interrupted.
- **Match** - how it was matched, and where you change that: the match evidence and the runtime
  comparison, the ASIN box, the other editions with **Use this edition**, and the **Metadata**
  overrides. Decide which edition to use here. A pasted ASIN takes effect only when you press
  **Choose the exact Audible edition**: **Convert** always uses the edition already saved. While
  the box holds an ASIN you haven't applied, **Convert** is turned off. Its confirmation names
  the edition it will use (ASIN, title and narrator). The box shows the edition you chose, even
  before its re-check has run; when that differs from the edition last matched, the last match is
  named beside it as **Last matched edition**. After **Convert**, **Re-check** or **Retry now** the
  page reloads to show the result. The reload waits while a **Metadata** box differs from what was
  last saved, or while the ASIN box has changed since you pressed the button. It goes ahead once you
  save, put the value back, or discard your edits.
  If you close with unfinished edits, choose **Keep editing** or **Discard changes**. Closing never applies an ASIN.
  If another window changed the book, **Reload saved values** fetches the latest edits.
  **Keep my draft** preserves your edits for you to review and save again.
- **Files** - your source files and what the conversion made (or will make), and the
  **Publication quarantine** section when one applies.
- **History** - what Audiobind keeps about the book: its status and since when, the last message,
  and what you pinned or locked.

A book in **Review** or **Held** opens on **Match**, which is marked in red; any other book opens on
**Overview**. After **Check match** or **Choose the exact Audible edition**, a book that still needs you
reopens with a *Re-checked* line that names why it is still waiting - for example *a disc or part is
still missing* or *still not a runtime match*. For a book in Review or Held that line sits above the
explanation on **Match**; for a failed book it sits beside the recorded error on **Overview**. Escape,
the close button or a click outside closes it and
returns you to the row. The same four actions sit in each row's **⋮** menu, which appears when you
hover over or tab to the row.

The window also has **Re-download**, which asks your tracker for a fresh copy of a book with an
ASIN. It deletes nothing: the job goes on the **Wishlist** for the watcher, and your current copy stays
until the new one has converted. Your current copy never counts as the fresh one, even when the new
download has the same folder name. If the fresh copy lands on your current copy's own entry, the job
stays **downloaded** until you settle it. Re-download needs downloading set up first. Without a configured
watcher the button is off, and the window links to **Settings > Watcher**. Audiobind refuses the
request instead of queuing a job that nothing would fetch.

**Needs your review** shows every book in each status group. Use the search box to narrow the list.
When a status, source or series filter leaves no matches, choose **Search all books for…** to keep
your words, view and sort while removing those filters. Back returns to the filtered page.
After Convert or Delete, the page returns to your scroll position.

**Needs your review** checks saved source paths at startup and on every scan, including
**Check for missing sources** on the queue page. After two consecutive checks find the source
missing, or one check finds it missing at startup, a row with no output on disk moves to
**Source gone**. The count stays visible until you click **Clear them**. The original reason
is still available under **Source gone**, and a source that returns gets its previous status
back. Watch folder entries with work in progress are checked once that work is idle.

A folder with only a title can grade High when its normalized title matches exactly, its
runtime is within tolerance, and the only catalog candidate above the title floor lists an
author. Language, production and collection safeguards still apply. Use **Check match** to
apply the rule to a book already waiting in Review.

A folder laid out as `Author/Series/Book N - Title` can be matched to a catalog entry whose title
scores below the title floor (the catalog calls the book "12 Miles Below" and the folder calls it "The
Frozen Realm"). This happens only when the entry's catalog series name and position, its author and
its language all agree with the folder, and its runtime is not outside the tolerance. Such a match is
always graded Low and waits for you; its note says which series, book number, author, language and
runtime agreed. Runtime alone never picks a book.

The other direction holds too. When the folder names a series and the catalog lists the match only
in other series, the match is graded Low however well its title and author agree. Its note names
both series. Every series the catalog lists for the book counts. Words like *Collection*, *Novel*
or *Series* are ignored, and so is the author's name, so "The Lincoln Lawyer Collection - Michael
Connelly" agrees with "A Lincoln Lawyer Novel". A catalog entry with no series contradicts nothing.

A numbered book inside a series folder names its volume: `Author/Realm/02 - The Kingdom` and
`Realm - 02 - The Kingdom` are Book 2 of Realm, even though the number is not part of the title
searched. If the catalog lists the match in the same series at another position, the match is graded
Low and its note names both book numbers. Only that series' number counts: a catalog position in
some other series, or none at all, contradicts nothing.

Some books are sold in installments, such as "The Kingdom (1 of 3)" or "Part 2 of 4". An installment
is never filed as the complete book. When the folder names the whole work, a whole-book candidate is
ranked above the installment. If the installment is still the match, it is graded Low and its note
says it is a single installment. A folder that names the same installment, "The Kingdom (1 of 3)",
is not held. The series shelf uses the same rule to list such a title as a part, not a numbered book.

When two candidates score close together, both are checked against Audnex, the second catalog source.
If Audnex has a record for the leading candidate and it gives a different title, author or runtime,
the leader gives way to a close rival that Audnex does back. If there is no such rival, the leader
stays the suggestion but is graded Low, and its note says Audnex disagrees. A missing Audnex record
is not a disagreement and changes nothing.

The narrator counts when both sides name one. Your side is the name's `(Read by X)` / `(Narrated by X)`.
If the name says nothing, it is the first file's `narrator` tag, or a `composer` / `comment` tag that
says "read by X". A bare composer or artist tag is never taken as the narrator. When a match would
convert at High and the catalog entry is read by someone else, the book is held instead, with the note
*this file is read by X, and B0… is read by Y. Is this the right recording?* Its reason reads
**Different narrator** with both names, never a runtime gap. Pick the right edition from the panel, or
press **Convert**. When two recordings of the same book both pass every other
check, the one read by your narrator is ranked first. The note says so, and the grade is still earned
on title, author and runtime. A narrator match never raises a grade. If either side names no narrator,
nothing changes.

A book graded Low says why, and the reason ends *graded LOW, not converted automatically*. When you
press **Convert** and the book is converted, that ending becomes *graded LOW, converted because
you asked*. The reason itself (the runtime gap, the collection, the series evidence) stays on the row.

**Convert** skips the checks, not the catalog entry. A book Audible returned nothing for (**Not on
Audible**) has nothing to label it with, so pressing **Convert** leaves it in Review and the log says
*Convert needs an Audible entry*. Find the book on Audible, paste its ASIN with **Use this ASIN** and press
**Choose the exact Audible edition**,
or leave it in Review. The folder name alone is never used as the book's metadata.

The status page is also the control panel:

| Button | What it does |
|---|---|
| **Scan for new books** | skips the interval and starts a pass now. It re-reads the folders and checks the books that have no decision yet - new arrivals and ones still waiting. Books already converted, held, failed or in review are not re-checked, so a pass over a settled library is short. While it runs the button reads `Scanning 3 / 13…` (books looked at / books found), and when it ends a message says how long it took and what it found, for example *Scan finished in 12 s - 2 new books, nothing converted* (*nothing new* when it found none). A pass that stops with an error says so instead: a *Scan failed: …* message with the reason, and *Last scan failed 3m ago: …* beside the scan age at the top of the page, for example *the library folder /library cannot be listed (No such file or directory) - check that it is mounted and readable*. The line stays until a pass finishes. With **Dry run** on, books the pass would have written are counted apart and never as converted: *3 new books, nothing converted, 3 planned (dry run - nothing written)* |
| **Re-match all…** | the deliberate, slow re-audit: checks every book against Audible again, including ones already decided, and refreshes the match, the Other editions list and the chapters. It asks you to confirm first. Converted books are left alone, and a book that now passes your auto-convert rules starts converting |
| **Pause after this book** | finishes the book in flight, then stops before starting another |
| **Stop now** | aborts the conversion, including during source checks, output verification and preparation for publication. If publication has already started swapping files into place, that swap is finished safely. Resume to retry the stopped book |
| **Resume** | continues, and scans immediately. While paused, **Scan for new books** and **Re-match all…** stay disabled beside the note *Paused - press Resume to scan or re-match.* |
| **Preview library conversions** | switches between deciding-only and writing. Persisted, so a restart keeps your choice; `DRY_RUN=true` always starts dry, whatever was saved (the switch can turn it off afterwards), while `DRY_RUN=false` leaves the saved choice in charge |

Both toggles survive container restarts. Scripted equivalent (these change things, so the credential needs the
**write** scope; a **read** credential gets a 403 and nothing changes):

```bash
AUTH="Authorization: Bearer $AUDIOBIND_API_KEY"   # a write credential, see install.md#api-credentials
curl -X POST -H "$AUTH" -H 'Content-Type: application/json' -d '{"action":"pause"}'    localhost:8080/api/control
curl -X POST -H "$AUTH" -H 'Content-Type: application/json' -d '{"action":"resume"}'   localhost:8080/api/control
curl -X POST -H "$AUTH" -H 'Content-Type: application/json' -d '{"action":"scan"}'     localhost:8080/api/control
curl -X POST -H "$AUTH" -H 'Content-Type: application/json' -d '{"action":"dry_run","value":false}' localhost:8080/api/control
```

`dry_run` and `watcher_dry_run` need `"value"` to be a JSON `true` or `false`; a missing, null, string or
numeric value gets a 400 and changes nothing (there is no toggle). A request with a `Transfer-Encoding`
header, a `Content-Length` that is not a plain non-negative integer, or two `Content-Length` headers that
disagree, gets a 400 and the connection is closed.

Every POST must be sent as `Content-Type: application/json` (anything else gets a 415).
A POST made with your browser session has to say where it came from: its `Origin` (or, without
one, `Referer`) must be this server's own origin - the same scheme, host and port. Behind a
trusted reverse proxy that origin is built from `X-Forwarded-Host` (its first value only) and
`X-Forwarded-Proto`, so the proxy has to send `X-Forwarded-Proto: https` when the browser uses
https. Anything else, including a session POST with neither header, gets a 403. That stops
another website you visit from pressing these buttons for you. Scripts that send a Bearer
credential, like the `curl` lines above, need neither header
(see [Signing in](install.md#signing-in)). Keep the port on your LAN all the same.

When an ASIN in a watch folder book's name belongs to a different book from the suggested match,
the book’s window names both titles.

Before adding a format or using Convert, Audiobind checks the existing destination against
the file identities recorded for this book and edition. An output collision sends the book to
Review and leaves the existing files in place. This can happen with older records that lack file
identities, when an existing format came from another edition, or when a companion file that
would be replaced has changed. Inspect the named file and resolve the collision before retrying.

### Library and cover reports (command line)

The web app keeps the library correct on its own and shows no audit panel. Two command-line reports
are available for a closer look: `audiobind library drift` and `audiobind covers audit`. Both only
read files and the manifest. They never delete, move, rename, convert, publish, or fetch anything.

- **Missing sources** lists saved units whose source path is gone. The manifest keeps review history
  even when a file is renamed, moved, or deleted outside Audiobind. Check the old path and its mount
  before acting on the row. If a book moved, **Scan for new books** can discover it at its new path.
  A converted book whose source folder you removed afterwards is not listed while its published
  file is still there. That is the normal end state. It is listed again if the published file goes
  too. A book made of part folders that shares its folder with another book (`Shelf/Alpha Part 1`
  and `Shelf/Beta Part 1` side by side) is listed once all of its own part folders are gone, even
  though the shared folder is still there. One part left is enough to keep it off the list, and so
  is a shared folder that cannot be read.
- **Missing outputs** lists recorded publications whose output file is gone, including outputs still
  recorded after a recheck. Each row is checked against the output folder it was published to
  first, then today's. A row is listed only when the file is in neither. Check that the output
  volume is mounted and whether the file was moved or a publish was interrupted. Use the normal
  review controls if you decide to convert again. The book's own panel says the same: "The
  published file is no longer in the output folder". Its status and history are left as they are.
- **Older output folder** (`elsewhere_outputs` in JSON) lists books that are still published, but in
  an output folder this install no longer writes to. It happens when the output folder was changed
  after they were converted. This is not a fault. Each entry names the folder the file was found in.
  Move the books if you want them in the new folder; otherwise there is nothing to do.
- **Orphans** lists source directories with no row keyed to that directory. This can include author
  folders and multipart subfolders. Check whether the directory holds a new book or is just part of
  the library's layout. Hidden directories, configured ignore names, and directory symlinks are
  skipped. The default walk checks up to 5,000 directories. An incomplete walk sets `truncated` in
  JSON.

The **Covers** report checks the published `cover.jpg` sidecar for each recorded publication.
It counts missing art, unreadable JPEG or PNG headers, art under 500 pixels on either side,
and art outside the 0.9–1.1 width-to-height range. Duplicate groups identify identical files
shared by units with different known ASINs. Check the edition and the published art before
deciding what to correct. A duplicate alone does not establish that the match is wrong.

The **Rebuild audit** (`audiobind library rebuild`, or **Check library files** under Settings →
Library) checks that each published book could rebuild itself if Audiobookshelf's database were
lost. Each book needs its `.m4b` with a title and artist tag, a `cover.jpg` that reads as an
image, and a `metadata.json` that parses and carries a title, an author, an ASIN, chapters and a
duration. It counts each problem (`metadata_missing`, `metadata_unreadable`, `metadata_incomplete`,
`cover_missing`, `cover_unreadable`, `m4b_missing`, `m4b_untagged`) and lists the books at risk,
with `--json` or `GET /api/library/rebuild` giving the same report. It runs `ffprobe` once per
book and changes nothing; the command exits 0 either way. Only books the manifest records are
checked, so folders on disk that Audiobind never published are not listed.

```bash
audiobind library drift
audiobind library drift --json --limit 10000
audiobind library adopt
audiobind covers audit --json
audiobind library rebuild --json
```

Books recorded before Audiobind stored each book's output folder are checked once against the
folders on disk. A book whose file is under today's output folder, or under exactly one of the
older folders named in [`OUTPUT_FALLBACK_ROOTS`](configuration.md#older-output-folders), has that
folder recorded. Its file is then found there, and an older folder is listed under **Older output
folder** rather than as missing. No other folder is looked in: with `OUTPUT_FALLBACK_ROOTS` empty,
a book published to a folder this install no longer writes stays a missing output. This runs at the
start of every scan and before `library drift` reports. `library adopt` runs it on demand and prints
what it recorded. No file is moved. A file found in two of those folders, or in none, is left as a
missing output.

### Series

The **Series** tab (`/series`) lists every series you have a book of that Audible lists with two or more books, whether you own one or all of them.
Each one is checked against the Audible series order and shows what you're missing. The
amber number on the tab is the total missing across every series whose size Audible
reported. **I have this** marks a book you own without a rip, so it stops counting as
missing. **Copy Audible link** copies the book's Audible page address. Series lists are
fetched in the background, at most once a day per series. `/api/series` returns the same
data as JSON.

When Audible has more than one series with the same name, the list uses the one most of your
search results (and especially your own books) belong to. Another listing's books are added only
when it is clearly the same series: it shares a book with the chosen listing, or its name is the
same apart from an edition tag such as "(Abridged)". Two authors' unrelated series that happen to
share a name are never merged.

Unreleased volumes appear under **Coming soon**. They don’t count as missing, and
**Want all missing** skips them. If you still don’t own one on its release date, it becomes missing.

**Covers.** Every cover tile on the Series page, and every row on Discover books and the Wishlist, sits on
a placeholder (a neutral surface with a small book drawn on it), so a cover that is slow or missing is a
quiet tile, never a hole in the page. The Series page starts loading its images about a screenful before
they scroll into view, so a quick scroll finds them already on the way. A cover request is answered from
disk only: when a book has no `cover.jpg` and no cached cover, `/cover` answers 404 at once (the
placeholder stays) and Audiobind downloads that cover in the background, once per book, on the same worker
that refreshes series lists. The next time the page loads, the cover is there. Only books in your library, in
a fetched series list, or in results a Discover page showed are ever fetched.

Use the **Edition** control on a series card to choose **Unabridged** (the default),
**Abridged**, or **Any**. Abridged uses a shorter reading when the cached listing has one.
Under Unabridged, an owned cut-down reading gets an **abridged copy** pill with both runtimes.
Adding a cached cut-down edition to the wishlist under Unabridged returns the ASIN of the full
reading. **Want all missing** uses the editions shown in the missing list.

A book is shelved under the series its converted file is tagged with: the one Audnex lists for
it, or yours if you set a series in the book's panel. The panel and the Match column show the
same name, so they never disagree with the file. When Audnex lists no series for a book, the
series from the Audible search is shown instead, and the panel says so. The file is then
tagged without a series unless you set one.

Each card shows "owned X of Y" and notes that the total comes from the Audible catalog, with
when it was checked. While Audiobind looks up the series, the card says **Checking…**. If Audible has no
listing, it says **Unlisted on Audible**. If the lookup fails, the card tells you what to check. A lookup
that fails partway through a long listing counts as failed: the card keeps the last complete listing (and
says the last check failed) and Audiobind tries again sooner, rather than showing the books it got so far as
the whole series. In the missing
list, **Add to wishlist** puts one book on your wishlist. **Want all missing** adds every missing book in
the series in one click. Books already on the wishlist are skipped, and nothing is downloaded.
Want all uses the server's current missing list, so a book you got after the page loaded isn't
added.

**Which entry fills a number.** If a recording runs for less than 75% of the longest known runtime,
the card uses the longest recording under Unabridged or Any. Otherwise, it prefers a recording you
own, then the longest, then the unabridged label as a tie-break, then the first listed. A title that
is a part of a book (`(1 of 3)`) or a separate production (Dramatized Adaptation, Full Cast, Graphic
Audio, Audio Drama, Radio Drama) goes under the not-numbered entries and never counts as missing.
"Owned X of Y" counts distinct numbers you hold, so two
rows of one book count once. With **Enhanced matching** on, a missing number whose length is more than 5% away
from every recording the local index has for that series position is marked uncertain: it leaves the missing list
and **Want all**, and a line under the card says *check which edition: index says Xh*. The index never adds a
book, and says nothing about a position it does not have or one with no length.

```bash
curl -X POST -H "$AUTH" -H 'Content-Type: application/json' \
     -d '{"series":"jack-reacher","missing":"all"}' localhost:8080/api/wishlist
```

### Discover and the wishlist

**Discover books** (`/discover`) is one screen: a search box on top and, below it, the
recommended books. Searching shows the results on the same page in place of the
recommendations; clearing the query brings the recommendations back. The search form takes a
title, with an optional author and an optional narrator. Each result shows its cover, authors, narrators, runtime,
series and release year.

**From your library**, above the form, lists every author and narrator of the books in your library, each with
its book count, most books first. Picking one fills that box and runs the search at once. A search with no
title (an author, a narrator, or both) is a browse rather than one relevance query: it lists that person's books
oldest first, up to five catalog pages (250 rows), only rows that really credit that person, and only editions in
your library's languages (unless that would leave nothing). A series still shows as its own block, and the
heading says when the catalog counts more matches than are shown. See
[Discover by author or narrator](discover-by-person.md) for the details.
Books already in your library are marked **In your library**: same ASIN, same title and
author, or marked "I have this" on the Series page. **Add to wishlist** puts a book on your
wishlist. That's all it does: nothing is downloaded, and no tracker is contacted. The
[wishlist watcher](acquisition.md#the-wishlist-watcher-private-tracker) picks books up from there when it is
on.

**Click a book to read about it.** A result's title or cover opens a window with the book's cover, title and
subtitle, authors, narrators, series and number, length in hours, year, publisher, genres and its description.
The window has the same **Add to wishlist** as the row (or **In your library** / **On your wishlist** when that
is true), so you can decide without leaving the page; adding from the window marks the row behind it too.
**Escape** or **Close** (or a click outside the window) shuts it and puts focus back on what you clicked. The
page asks for a book only when you open it, and the window says *Loading…* until the answer arrives. The
text comes from what the search or the suggestions already fetched (`catalog_seen`), so opening a book never
asks Audible again; a book this server has not shown you answers "Search for it again, then open it". Books
that were stored before descriptions were kept show *The catalog gave no description for this book* until a
new search shows them again.

A search shows up to 50 results (the catalog's largest page) and, when it finds a series, reads in series
order. Each series string the catalog gives (*Frontiers Saga*, *Frontiers Saga, Part 2: Rogue Castes*, ...)
gets its own section when it has at least two results, one of them numbered, or when it is one part of a
saga whose other parts are also in the results (*Frontiers Saga - Part 4: Leviathan* with one book still
gets a section after Part 3). A section shows its name, how many of those results you own ("1 of 16 in
your library"), and the books by number (unnumbered ones last, by title). Sections run in part order (a
series with no "Part N" is part 1), then by name. Everything else (books outside a series, an unrelated
series with one result) follows under **More results** in the catalog's own order, so a search across
authors is not reshuffled.
With the watcher on, a section with books you neither own nor want has **Add all K missing to
wishlist**: one click puts those K books on the wishlist, and still downloads nothing. The server adds
only books a search on this server showed (it reads its own record of each, not the page), skips any you
own or already want, and adds the rest in one step. At most 60 per click.

```bash
curl -X POST -H "$AUTH" -H 'Content-Type: application/json' \
     -d '{"asins":["B00CBXCSZY","B00DC3XD60"]}' localhost:8080/api/discover/want-series
# {"ok": true, "added": [...], "already": [...], "owned": [...], "unknown": [...], "count": 12}
```

Under the search box, a row of **category chips** (Sci-Fi, Fantasy, Mystery, Thriller, Romance, Horror,
Non-fiction, Kids & Teens) browses the catalog by category. Tapping one (the page address becomes
`/discover?genre=sci-fi`, so Back and a bookmark work) runs one catalog request for that category and lists
the books whose own genres, as the catalog gives them, name it. Books you own or already want are left out,
summaries and other knockoffs are marked as in a search, and the **Add to wishlist** button is the same.
A category shows what one catalog page of keyword hits for it contains, not the whole shelf, and
the broad "Science Fiction & Fantasy" parent does not count on its own (Fantasy books carry it too). A
page load never queries the catalog, and tapping the same chip again joins the request already running.
If the catalog cannot be reached, or sends no genre data, the page says so with **Retry**; it does not
show an empty category. The chips need JavaScript, and a `?genre=` address without it shows the chips and
a note to turn it on. An unknown category in the address is ignored.

The **Wishlist** tab (`/wishlist`, right below Discover books in the rail, watcher only) lists it with
each book's state and when it was last checked; **Retry** and **Remove** act on one book. The number
on the Wishlist tab is the wishlist size. Opening `/wishlist` before the tracker settings are complete
shows **Wishlist not set up yet**: it names the tracker boxes still empty and links to the setup guide's
step 4 (**Finish tracker setup**).

![The Wishlist tab: each wanted book with its state, the last check and Retry / Remove](screenshot-wishlist.png)

A wishlist row moves through these states: **wanted** → **downloading** (sent to qBittorrent) →
**downloaded** (the torrent finished; the book is waiting to be converted). A **downloading** row whose
torrent is no longer in qBittorrent on two watcher cycles in a row turns **error**, with a note saying
the torrent is gone from the client. A send qBittorrent took without any info hash turns **error**
straight away, with a note that its progress cannot be followed; it is not auto-retried. The moment a
row turns
**downloaded** the watcher asks for the next scan pass, so the book is picked up within moments rather
than at the next interval (a pass already running is followed by exactly one more; a watcher dry run or
a paused watcher asks for nothing). The row is **removed**
when the converted book appears in your library (a want-list holds nothing you already have). A book
that is in your library already is taken off the list the same way, whatever its state. **not
found** and **error** rows stay until you press **Retry** or **Remove**.

A **downloaded** row is paired with its book by ASIN, then by the download's own folder or file name
(recorded when the torrent finishes in qBittorrent), then by title and author. The name keeps the pair
together when you pin the book to another edition, so a converted book leaves the list even under a
different ASIN. When the paired book waits on you, the row says so instead of "waiting for the
converted book": **held - needs your decision** or **in review - needs your decision**, with the
book's own note on the second line. The row stays **downloaded**; decide on the book and the row
follows. Rows downloaded before 0.26.7-dev31 have no name recorded and pair by ASIN and title only.
When the download's own book failed to convert, the row says **conversion failed - open the book to
try again**, with the reason underneath and a link to that book. A failed book is never retried by a
scan, so use **Check match** or **Convert** in its window. Once the book is converting again, the row
goes back to "waiting for the converted book". Only the book the download itself became can mark the row
failed. An older failed copy found by ASIN or title does not.

A downloaded book is pinned to the ASIN Audiobind fetched. When the files turn out to be another
edition of the same book (the file is 13.9h and the pinned edition is the 6.0h abridgement), Audiobind
searches the catalogue once for the other editions. It moves the pin to one of them by itself only when
**all** of these agree: the edition's title (the part before a colon or " - ") is your folder's; your
folder names an author and the edition lists that author; it is the **same book** as the pinned one,
not just under the same title start (*The Expanse: Caliban's War* is not an edition of *The Expanse:
Leviathan Wakes*: after the shared start the titles must agree or one only describes an edition, such
as "The Complete Edition", and a series position, if both list one, must match); and it is the **only**
edition of that book whose runtime is within the wrong-edition tolerance of your files. The catalogue
record of that edition is checked again - same book, author, series position and language, and not a
cut-down reading - before the pin moves. The note then names the edition it
replaced, both lengths and the file's, and the book converts as usual. Otherwise the book is held as
before, and its panel lists the other editions, each with its runtime against your files. The ones that
fit are marked, and each has **Use this edition**. A runtime that fits is never enough by itself: an edition
with another title or author is never chosen. A pin you set yourself is never moved, but it lists the editions
the same way when your files disagree with it.

**Use this edition** opens a comparison of the saved match and the proposed edition. Only differences
are listed, with locked values grouped under **Kept**. **Fill blanks** saves and locks missing editable
fields from the proposed edition. Clear it to leave those fields under catalog control. **Apply edition**
keeps the selected ASIN and re-checks the book. **Cancel** leaves everything unchanged.
A red **Author changes** line appears when both editions list authors and none overlap. You can still
apply the edition. The warning does not affect the match score or grade.

When two or more wishlist downloads land in the same folder, nothing is pinned. The book is held with
the reason **Downloads share a folder**, and its panel names each competing title and ASIN. The open
question is which book the folder holds, not its runtime. Check which book the files are, paste its
ASIN and press **Choose the exact Audible edition**. A re-check that finds the folder still claimed
says *still claimed by more than one download* and names the titles again.

The pin is never moved onto a cut-down reading of the book it names. That means an edition shorter than
three quarters of the pinned edition's runtime, or one the catalogue labels abridged that is not longer
than the pin. The book is held instead, and the note gives both lengths and both ASINs. Its Wishlist row
stays **downloaded** and shows the same note, so it offers **Re-queue**, not **Retry**. To fetch the
full reading, first remove the torrent and its files in your download client (qBittorrent unless you chose
another). Removing the book in Audiobind keeps the files in the watch folder and the torrent seeding.
Then press **Re-queue** on the Wishlist row. Without that first step, Re-queue can send a second copy
beside the cut-down one.

Open **Releases seen** on a Wishlist row to review up to 12 results from its last non-empty
search. **Reject** skips that release for this book (ASIN) on future searches, including after
**Re-queue**. A download held because its runtime disagrees with the pinned edition is rejected
automatically when Audiobind can tie the files to the download and knows its tracker ID or hash.
Other holds still need your decision. **Unblock** makes the release eligible again under the usual
matching rules. Older rejections stay available even when the next search returns different results.
Neither action removes files or torrents from the download client or changes your credit history.

Each row's runtime line says where the number came from: **catalog** (Audible's listing), **user** (a number
you gave through the API) or **unknown** (nobody can say - rows from before Audiobind recorded this stay
unknown until the catalogue gives the same number). An unknown runtime is never used to accept or refuse a
torrent, so a book with its author and title is not held back by a number that may be wrong; the watcher's
note says `medium` and `runtime unknown - check the edition` when it took a torrent that way.

**Edit title** gives a book its own *search title*. The watcher searches the tracker for that title
instead of the catalog one, and the match has to clear the same 0.90 title score against it. Use
it when a book comes back *not found* with a note like `closest was 'The Missing' (0.85, needs
0.90)`: the catalog calls it `Missing`, the tracker calls it `The Missing`, so type the tracker's title. Saving
puts the book back to *wanted* with its note and miss count cleared, so the next cycle searches
it at once; the row keeps its catalog title and shows `searching for "..."` while an override is
set. Saving a blank title clears the override. Search uses
one catalog request at a time, with the same pacing as matching, and only the US store
(`api.audible.com`).

**Sessions expire.** If the tracker rejects your session, create a fresh one. On **MAM → Preferences
→ Security**, create a session bound to the address the tracker sees (the VPN egress address if
Audiobind reaches the tracker through a VPN). Enable **"Allow session to set dynamic seedbox IP"**.
Use the value MAM gives you and leave the browser cookies `mbsc` and `uid` in the browser.
Paste the session value into **Settings > Watcher > Session cookie value** and press **Test**. Test sends the
value you typed, once, without saving it; when it says *Signed in* the watcher's waiting time is cleared and
the next cycle runs normally. When the tracker cannot be reached, asks Audiobind to slow down (HTTP 429),
has a problem of its own (5xx) or answers any other error, Test says what happened, that the session could
not be checked, and what to do before pressing Test again - such an answer says nothing about the cookie
either way. Press **Save settings** to keep the value. A value under 24
characters is refused (a session cookie is one long value, usually a few hundred characters), so a
half-copied paste is never saved. The Watcher's **Connection** row shows what the last real tracker request
or Test showed - signed in, session rejected, or not checked yet - and never what the tracker sees of your address,
which has its own **Address seen** row. A Test updates the Session block when it returns, with no reload, from what the last request showed. A
pasted value that is not byte-identical to the one saved (a stray space counts) is a Test of a cookie the
app is not using: its own line says *That cookie works, but it is not the one saved - press Save to use it*
(or, if it failed, that it is not the one saved), and it records nothing, so the block cannot move because of
it. Only a Test of the saved value - a blank field, or the same text - records a verdict. Both use the
watcher's client and respect its backoff, so a Test sends nothing while that wait is in force. Saving the
same value again, or a setting that is not the tracker's, never erases a verdict; a different cookie (even one you just tested), a new value in any
other tracker field, a reset to the container value that changes it, a tracker preset that changes a field, or
**Clear** does, and the block then reads *not checked yet* until the next real request or Test.

```bash
curl -H "$AUTH" 'localhost:8080/api/discover/search?title=project+hail+mary&author=weir'
# that one answer waits on the same bounded search workers the page uses (it joins an identical search
# already running): 502 the catalog failed, 503 too many searches are waiting, 504 it took over 45 s
# the page itself runs a search as a job: the first call starts it (an identical search already running is
# joined, not repeated) and answers {"id", "state": running|done|error|timeout, ...}; poll with ?id=, and
# "html" arrives with state "done". Add &retry=1 to start a failed or timed-out search again.
curl -H "$AUTH" 'localhost:8080/api/discover/job?title=project+hail+mary&author=weir'
curl -H "$AUTH" 'localhost:8080/api/discover/job?id=<id from the first call>'
# a category instead of a search: ?genre=sci-fi|fantasy|mystery|thriller|romance|horror|non-fiction|kids-teens
# (an unknown name is a 400); it starts, joins and polls exactly like a search
curl -H "$AUTH" 'localhost:8080/api/discover/job?genre=sci-fi'
# one book's window, as a finished HTML fragment: {"asin", "html"}. It reads what a search or the suggestions
# already stored and never asks Audible; an ASIN this server has not shown is a 404 {"error": ...}.
# &origin=for_you files an Add to wishlist from the window under For you (anything else is Search)
curl -H "$AUTH" 'localhost:8080/api/discover/book?asin=B08G9PRS1K'
curl -H "$AUTH" localhost:8080/api/wishlist
curl -X POST -H "$AUTH" -H 'Content-Type: application/json' -d '{"asin":"B08G9PRS1K"}' localhost:8080/api/wishlist
curl -X POST -H "$AUTH" -H 'Content-Type: application/json' -d '{"asin":"B08G9PRS1K"}' localhost:8080/api/wishlist/remove
```

Adding an ASIN that's already on the list changes nothing. If Audiobind has never shown an
ASIN (in a search, a suggestion or a series), send `"title"` (and `"authors"`) with it.

The recommendations on Discover books suggest books based on what you already own. They have
three sections: more by your top 5 authors, books read by your top 3 narrators, and your top 2
genres. Genres come from the `metadata.json` written beside each published book. Books you own
or already want are left out, and so are summaries and other knockoffs. Suggestions are stored,
so opening the page doesn't query the catalog. A refresh runs when nothing is stored yet, when
the stored suggestions are more than 7 days old, or when you press **Refresh**. One refresh
makes at most 10 catalog requests (one per author, narrator and genre). Nothing goes on the
wishlist until you press **Add to wishlist**.

![Discover books: the search box with the stored suggestions under it](screenshot-discover.png)

```bash
curl -H "$AUTH" localhost:8080/api/discover/recommendations          # stored result only
curl -X POST -H "$AUTH" -H 'Content-Type: application/json' \
     -d '{"action":"refresh","force":true}' localhost:8080/api/discover/recommendations
```

## CLI

```bash
docker exec audiobind audiobind audit              # report only, writes /config/audit.csv
docker exec audiobind audiobind scan               # one pass, convert what is safe
docker exec audiobind audiobind convert --unit "Michael Lewis- Moneyball"
docker exec audiobind audiobind daemon             # the default: scan forever
docker exec audiobind audiobind health             # exit 0 while the daemon is alive
docker exec -it audiobind audiobind reset-password # forgot the password: set a new one
```

`convert` exits based on what actually happened to the book, not on how confident the match was.
Its last line names the outcome:

| exit | meaning |
|---|---|
| 0 | the book is in the library (converted now, or already published) |
| 1 | nothing was published: the encode or publication failed, or the book was stopped, busy, still downloading or removed |
| 3 | dry run: the files that would be written are logged, nothing is written |
| 4 | held, or waiting for review: you decide on the Review page before anything is published |

Exit 2 is reserved for a usage error.

In `audit.csv`, any text cell that starts with `=`, `+`, `-`, `@` or a tab or line break gets a
leading `'`. The same applies if the character only follows leading spaces. This stops a hostile
folder name or catalogue title from running as a formula when you open the report in a spreadsheet.
Number cells are written unchanged.

`audit`, `scan` and `convert` use your saved Settings (Auto-convert, bitrate, runtime tolerance and
the rest), not only the environment defaults. `scan` and `convert` also honour the saved Dry run
switch (and `DRY_RUN=true`), so with Dry run on they decide and log what they would write but
publish nothing. While scanning is paused, `scan` stops before the first book.

The library header shows when the service last checked in and when a scan last finished.
The service can keep checking in while scanning is paused. The watch folder's availability is shown in the sidebar.

## Deleting a book

By default, **DELETE BOOK** moves the source files and converted output that Audiobind can
remove to Trash for seven days. Open **Settings → Trash**, find the title and deletion date,
choose **Restore** and confirm. Audiobind puts the files back in their original locations.
If a destination is occupied, move the conflicting file or folder first. The next scan picks
up the restored source. Restore does not start a scan or recreate the old database record.

Set **Trash retention** to 1–90 days and save to change the window for new deletions.
Existing entries keep their original expiry dates. After expiry Audiobind clears the files
automatically. **Delete permanently** in Trash clears an entry immediately. Setting retention
to **0** turns off Trash and brings back **DELETE PERMANENTLY** for new deletes.
Interrupted entries cannot be restored from Settings. Check the log and the original paths
before clearing them.

The confirmation describes what happens to the book in Audiobind, its source files and its converted copy.
Afterward, the message reports what actually happened to each. A read-only source stays in your library.

Delete checks the source paths, file sizes and modification times recorded during the book's audit.
If the source changed or the row predates that record, re-check the book before deleting it.
Delete removes symbolic links in the book folder without following them. It accepts a linked
parent inside the library and refuses paths that escape the library. Special entries such as
named pipes stay in place and are listed after the other source files are deleted.
A delete that detects a late arrival during staging restores the staged files and keeps the row.
If a file it moved aside cannot be put back, the delete stops and keeps the book and its converted
copy. The message names each path still under its hidden `.<name>.audiobind-delete-…` name.
Restarting Audiobind puts these back once the cause (a permission, a new file at the old name) is fixed.

The confirmation covers the book as the window showed it. Another tab might replace or re-convert
the book while the window is open, or its source or output files might change. In that case
confirming deletes nothing. The window shows what Delete would remove now and asks
you to confirm again.

While a delete runs, the window cannot be closed, because closing it would not stop the delete.
If Audiobind has not answered after 45 seconds, the window reads **Delete outcome unknown**: some,
all or none of the files may be gone. **Close** works again, and the other button is **Check
status**, never a second delete. It reports the book deleted (and reloads the page), still being
deleted, or still here; only a book still here is offered the confirmation again, with what a
delete would remove now.

If Audiobind cannot verify the published files of an older row, it lists the exact paths before
deleting anything and asks once more: **Delete book and these files**, **Delete book, keep these
files**, or **Stop - delete nothing** (Escape and clicking outside the window also stop). Removing a
watch folder row keeps its torrent
seeding and dismisses the row so scans skip it. Its source files in the watch folder are never
touched, and the confirmation names that folder. If the row has a converted copy Audiobind will
delete, the window asks **Delete the converted copy?** and the button reads **DELETE BOOK** with Trash on and **DELETE PERMANENTLY** with it off.
Only a row with nothing to delete from disk gets **Remove from library**.

## Dismissing a publication quarantine

An interrupted publication that Audiobind cannot recover adds a note to the book, and the book's
**Files** tab shows a **Publication quarantine** section with the reason. First inspect the
published files, backups and staged files, then choose **Dismiss publication quarantine** there and
confirm. Dismissing the quarantine leaves them all on disk and allows book operations to resume,
subject to the usual file ownership checks. A delete refused because another book's quarantine
holds the output folder names that book. The same release is available to scripts as the
authenticated `POST /api/unit` action `dismiss_publication_quarantine` with the book's `path` and
`"confirm": true`.

In the review queue, open a book to see why it is waiting. It opens on the **Match** tab: the Audible
match, the runtime comparison and the other editions. Choose another edition or edit overrides there.
A failed conversion's error is on the **Overview** tab.

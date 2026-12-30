# Known issues and traps

[← Back to the README](../README.md)

Things that have gone wrong here, what caused them, and the rule that stops a repeat. Two kinds of
entry: **fixed**, where the cause is worth keeping so the next change doesn't undo it, and **standing**,
where nothing is broken but the obvious approach will not work.

Read the standing ones before touching the area they name.

## A series book whose catalog title is not the folder's title was never matched

**Fixed (0.26.7-dev30, AB-MATCH-L23).** `Mark Arrows/12 Miles Below/Book 1 - The Frozen Realm` is listed as
"12 Miles Below" (title 0.20), so the floor rejected it and the wrong book *The Frozen River* won. **Rule:** the
title floor is the publish gate for *title* evidence only. `_series_promotion` publishes a candidate below it (or
over an above-floor pick the folder contradicts) only when catalog series name, explicit position, author and
language all agree with the folder; runtime is checked last and can only veto. Never let one signal promote on its
own, and never make runtime a promotion key: the LibraForge bench injects each book's real runtime, so a runtime
rule looks perfect there and proves nothing. A promotion is always LOW.

## An unknown runtime vetoed a book that had its author and title

**Fixed (0.26.7-dev29).** dev28 refused `Missing aka Private Sydney` (right author, exact alias) because the
tracker's search lists no runtime (`Torrent.hours` is 0.0) and the row's 6.5 h came from nowhere (the real book is
18:43). **Rule:** a runtime is evidence only when both sides are known - a torrent's `hours > 0` and a row's
`hours_source` of `catalog` or `user`; unknown on either side neither passes nor fails a gate, and an alias is then
taken on the exact author plus the title, recorded `medium` ("runtime unknown - check the edition"). Known on both
sides and outside the tolerance still refuses. Never read `row["hours"]` directly - go through `tracker.row_hours`.

## A book the tracker titles "X aka Y" was buried behind the wrong books

**Fixed (0.26.7-dev28).** `Missing` by James Patterson sent `tor[text]=Missing` + `tor[author]=James Patterson`; the
tracker does not AND its fields, so it answered with other authors' "Missing" and the wanted `Missing aka Private
Sydney` was not in the list. **Rule:** rung 1 puts the author in the search text; a title that matches only an alias
segment (`aka`, `a.k.a.`, `also known as`, `(formerly ...)`) is a near miss unless the author is exact and the
runtime is known and within tolerance. (dev29 relaxed this: an unknown runtime is now medium, a known
disagreement still refuses - see the entry above.)

## One refused query ended the whole watcher cycle

**Fixed (0.26.7-dev27).** The tracker answers HTTP 200 with a JSON `error` ("Your search is only <stopword>. This
is not supported.") for a query text it will not take; that became a plain `TrackerError` with a 60 s backoff, so
`run_cycle` stopped after one row (live: `1 searched`, nine rows unread) and the bracket tags in
`Light Bringer (1 of 3) [Dramatized Adaptation]` were what caused it. **Rule:** only an error body that names the
search is `TrackerQueryRefused` (no backoff, the row's miss); every other bad answer keeps its backoff and abort,
and query text is built only through `tracker.query_title` - never send a tag, a number-only word or a lone stopword.

## A parked wishlist row was never searched again

**Fixed (0.26.7-dev26).** `wishlist_due()` selects `wanted` only, so a row parked as `not_found` (or `error`)
sat unseen until a click; one night's cycles read `0 searched` with 11 rows parked for nine hours. The watcher
now re-queues a parked row 24 h after its last check, at most 5 per cycle. **Rule:** the re-queue lives in one
place, `Watcher._auto_retry`, and must stay out of dry runs and off any row that is no longer parked.

## Candidate ranking used to be runtime-blind

**Fixed in 0.26.7-dev19 (RUNTIME-RANK), with a standing remainder.** The rank key saw scores and
titles only; the files' runtime could hold a pick at LOW but never move it, so a bare-title abridged
recording outranked the full one. Now a candidate whose runtime conflicts with the files (outside
`max_runtime_delta`) ranks below a genuine title match whose runtime does not (`_rank_runtime`).
The rules that keep it narrow, each learned from the frozen bench:

- The promoter must clear `TITLE_FLOOR` on `title_sim` **and** on `floor_sim`. Otherwise the
  promoted pick fails the unchanged floor gate and the match becomes "no catalog match".
- The promoter's runtime must be known and agree, and it must not be a knockoff. An unknown runtime
  is no agreement: with every known runtime in conflict, a zero-runtime "Workbook" used to win.
- No unwanted production (an unasked Dramatized Adaptation) over a wanted one; _rank_productions
  already says so, and the runtime tier must not undo it.
- Author no worse than the demoted candidate's, and no language penalty the demoted one lacks:
  translations with a length that happens to fit used to jump the English listing (World War Z,
  Moneyball).
- A lifted candidate slots directly under whatever ranked above the conflict candidate, ties
  included (Moneyball: two editions tie at 1.0 and the right one must stay first).
- Product-detail runtimes are ranking evidence only. They are never written to the Product, so
  the runtime gate and the grade read exactly what they read before.

**World War Z edition selection.** With the 12.21 h source and the plain title query, the
12.15 h Complete Edition (B00BIKAVHS) now clears the title floor. Its floor score went from
0.512 to 1.000, and it replaces the 5.98 h B002V8DH36 in review. The folder title must score
at least 0.85 against the whole catalogue head before a colon or spaced dash. The main floor
is still 0.60. The original title score, window coverage and runtime tolerance still govern
confidence. `grade()` caps a suggestion at LOW when the folder supplies no author.

In the full frozen bench, correct picks grew from 133 to 135. Both changes were World War Z
at LOW, one library row and one adversarial case. The real corpus had zero wrong would-be
publications on both trees. The synthetic regional-edition known gap still reproduced on both.

The 66-unit live replay had no pick, grade or review changes. The live watch folder copy already
matched B00BIKAVHS on both trees when replayed without pins because its embedded tags name
the Complete Edition and Max Brooks. Its saved download pin points to B002V8DH36. A pinned audit still holds it on runtime. The fix affects catalogue
searches for the plain title and leaves saved pins in place.

## A format token in a folder name used to poison the title

**Fixed in 0.26.7-dev21 (TITLE-FMT) for library names and 0.26.7-dev22 (TITLE-FMT-2) for watch folder
names.** A folder named `World War Z m4b` was searched as "World War Z m4b", so the head-aware
title floor never saw a clean title and the 5.98 h plain recording won over the 12.15 h Complete
Edition. dev21 stripped the token on the library path only, and the owner's book is a watch folder
unit, so it kept the token. `units.strip_format_token` now runs once at the end of `_guess` on both
paths and drops a trailing `m4b m4a mp3 aac flac ogg opus wav aiff alac`; its docstring holds the rule. Still open: a token on the *author* side of `Title - Author m4b` goes
to the author guess, and `clean()` still removes `mp3` from anywhere in a name ("MP3: The Story"
reads ": The Story"). Both predate this fix and are outside it.

## Audiobookshelf cannot be reached from the container

**Standing.** The container shares the VPN's network namespace. That namespace's firewall drops
traffic to the LAN, so an address like `http://192.168.5.2:13378` times out even though the host
answers it. A service published by another container on the same NAS is reachable at the host's
docker bridge instead: `http://172.17.0.1:<port>`.

Measured: from inside the Audiobind container, `192.168.5.2:13378` timed out and
`172.17.0.1:13378` answered `200` with Audiobookshelf's `/status`.

A machine that is not this NAS cannot be reached this way at all. That needs Gluetun's outbound
rules opened deliberately — the firewall is on for a reason, and a scan trigger is not a good enough
reason on its own.

## Every error must ship a next step

**Rule, enforced by `tests/test_error_remedies.py`.** An operator sees a message and has to know what
to do next; a message that only reports what broke is a dead end. Two buckets, and every message has
to be in one deliberately:

- **Actionable** - it contains the next step: press, check, reload, sign in, paste, retry, cancel. The
  handler messages, the tile hints and the failure copy all live here.
- **Internal** - a protocol refusal a correct page never sends (`bad request`, `unknown action`,
  `bad Content-Length`), listed by exact string in the test. If one of these ever appears on screen,
  that is a bug in the page, not a wording problem.

A new message that is in neither bucket fails the suite. That is the point: it forces the decision at
the moment the message is written instead of shipping "not found" and letting the operator guess.

Where this bit: "Could not reach Audiobookshelf." was accurate, actionable-looking, and useless. The
browser, meanwhile, showed raw handler strings (`not found`, `that book is not on your wishlist`) that
name a state and nothing else.

Also covered: the one failure almost every button shares - the daemon being down - is a single
`AB_DOWN` sentence in the page script ending with "Check the Audiobind container is running, then
reload this page." Fifteen call sites use it; a sixteenth that writes its own bare "could not reach
the daemon" drops the next step for that button only, and the test fails on it.

## A Test button that only says "could not reach"

**Fixed.** The failure message above named no alternative, so the only thing to try was to keep
guessing at addresses. It now names the docker-bridge form and says the LAN is blocked, and the
tile's hint carries a worked example (`http://172.17.0.1:13378`).

**audiobind-F06:** that VPN sentence was then told to everyone, so a typo'd host, a stopped ABS or a
wrong port on a plain install got a confident, wrong diagnosis. Every failure now says "Check the
address and port, and that Audiobookshelf is running."; the VPN sentence is added only when a tun or
WireGuard interface (link type 65534 in `/sys/class/net`) is in the container's own namespace, which
is what `network_mode: "service:gluetun"` gives it. `TRACKER_PROXY` (option B) leaves no such
interface. The name is not used: the kernel's IPIP device `tunl0` exists without any VPN.

**Rule:** when a check can fail for an environmental reason, the message says what to try instead.
"Could not reach" is not a diagnosis.

## A new Audiobookshelf address got the old token

**Fixed (2026-12-24-support-3).** Test refused to send the saved token to an address you had only
typed, but Save took the address alone (a blank token box keeps the stored token), so the next
publish sent the old bearer token to the new host. The token is now bound to the address it was saved
with (scheme, host, port and path), like the tracker session is to its origin: while Settings points
at another address the token is withheld and the scan reports "not set up" until the token is typed
again. Moving back to the original address uses it again. One scan also reads the address and token
once, so a Save mid-scan never posts one server's library ids with another's token.

**Rule:** a secret is only ever sent to the address it was saved with. A new secret that pairs with an
address goes in `config._SECRET_BINDINGS`, not in a check of its own.

## A write credential could redirect the download-client password

**Fixed (2026-12-26-web-2).** A `write` API credential may save settings and run the connection tests.
Saving `qbit_url` alone (a blank password box keeps the stored password) and pressing Test made
`make_qbit()` pair the new address with the saved password, and `login()` posted it there. The four
download-client passwords (`qbit_pass`, `deluge_pass`, `transmission_pass`, `rtorrent_pass`) are now in
`config._SECRET_BINDINGS`, each bound to its own client address. A password whose address moved is
withheld: nothing is sent and the test says to type it again. The watcher reads the address and
password from one settings snapshot. The setup guide's loopback save moves the binding with it
(`session_binding_write(..., follow=)`), and only when the password was deliverable before.

## Two saves at once could pair a new secret with an old binding

**Fixed (2026-12-26-web-3).** A save computed the secret bindings from the published settings before
it took the database lock. An address-only save could bind the old session (one never bound, such as
the container's), and then commit after another save had stored a new session for the original host.
The stored binding then named the old session, and a fingerprint that disagreed let the new session
through to the changed host. Every settings write now goes through `config.save_settings()`. It reads
the settings and bindings, computes the rows and writes them inside one `State.meta_transaction()` (the
lock and a `BEGIN IMMEDIATE`). A secret whose fingerprint disagrees with its binding is withheld, and a
write that does not carry it never rebinds it. That includes a container value changed after it was
bound: it is withheld until it is typed again or its setting is reset to the container value.

**Rule:** a value computed from stored rows is written in the transaction that read them.

## A reset could bind the container's password to another server

**Fixed (2026-12-28-web-1).** A `write` credential could save its own `qbit_url`, then reset `qbit_pass`
to the container value. The reset restored `QBIT_PASS` and bound it to the address saved at that moment,
so Test sent the container's password there. The same applied to the tracker session, the
Audiobookshelf token and the other client passwords. A reset now binds the restored secret to the
container's own address (`QBIT_URL`, `TRACKER_URL`, `ABS_URL`, ...). While the saved address differs it
is withheld, and it is sent again once the address is moved back or reset. If the container sets no
address for it, the secret is withheld wherever an address is saved, until it is typed again.

**Rule:** a secret restored from the container belongs to the container's address.

## The conversion error had no screen

**Fixed.** The advice text said "View conversion error" and no such view existed. The message was
always in `units.note`, but it only appeared inside the Match tab's evidence list — invisible to
anyone who had a reason to look for it.

**Rule:** before writing copy that points at a screen, open that screen. On Overview, a book whose
status is `failed` or `interrupted` now shows a "What Audiobind recorded" block with `unit.note`
escaped into it — but only when there is a note, so a healthy library shows nothing.

## Two controls for one state

**Fixed.** The library page had a compact dry-run pill in the header *and* the labelled
"Preview library conversions" switch with the other controls. Two controls for one boolean invite a
click on the one that isn't wired to the state you think.

**Rule:** one control per state. The test asserts the page contains exactly one dry-run entry point,
so a second one fails CI rather than shipping.

## Manual conversions were refused, not queued

**Fixed in 0.26.7-dev19 (QUEUE-DEPTH).** Manual actions used to be refused rather than queued. With
`MANUAL_WORKERS` (2) actions running, the next Convert / Retry got HTTP 429 "another action is already
running - try again when it finishes": `MANUAL_SLOTS` was a bare semaphore, and `CONTROL._queue`
only marked a book as claimed. Nothing ever waited for a slot. Now `web.MANUAL_QUEUE` holds a FIFO
waiting list (Settings > Library > Scanning, "Waiting list size", default 100) and one drainer thread
starts each action when a slot frees.

**Rule:** change the concurrency limit with `MANUAL_QUEUE.configure()` and never re-create a
semaphore. Re-creating one while actions run lets the old permits and the new ones overlap, which
breaks the CPU limit the setting exists for. A waiting book has to stay in `CONTROL._queue` the
whole time it waits, because that membership is what makes delete and audit refuse it.

**Accepted: a restart drops the waiting list.** The waiting list and its `CONTROL._queue` claims are
process memory only. A restart or a container recreate forgets every request that was accepted but
not yet started, with no message. Nothing is lost on disk: those books were never touched, so they
are still listed in the library as unconverted, and the person presses Convert / Retry again. We are
leaving this as it is. Persisting the list would mean replaying requests whose pages and choices may
be stale by the time the service comes back. The one exception is **Use this ASIN** (audiobind-F01).
The chosen ASIN and its lock are saved when the request is queued, not when it starts. The owner's
edition choice therefore survives a restart, a failed start, or a delete that claims the book first.
Only the re-check itself is dropped. The next audit of that book, such as a Check match, uses the
saved pin. That waiting entry is held (`MANUAL_QUEUE.admit(..., hold=True)`) until the pin is saved
under the book's writer, and only then may it start (2026-12-28-web-2). Before, a slot opening at that
moment could run and finish the action first. The late save then undid a newer ASIN chosen in another
tab, or put back a book that tab had deleted.

**Accepted: two settings saves racing can leave a stale live limit.** Each save and each reset ends
in `apply_manual_limits()`, which reads the effective "Books converting at once" and "Waiting list
size" and passes them to `MANUAL_QUEUE.configure()`. If two saves overlap, the one that read first
can configure last, and then the live limit does not match the stored setting. The page and the
database show the right value, and the next save or the next start puts it in force. We are leaving
this as it is because only one person edits the settings, and a lock around save-and-apply is not
worth the extra coupling.

## Setting validators must be defined above the settings table

**Fixed.** A new `abs_url` validator raised `NameError: name '_abs_url' is not defined` at import:
the settings table is a module-level literal that evaluates its validators when the module loads, so
a helper defined below it does not exist yet.

**Rule:** a new setting's validator, defaults and key registration go *above* the settings table.

## New settings need four places, not one

**Fixed.** Adding `abs_url`/`abs_token` was not finished by adding the fields to the page. The pair
also had to be registered in `SETTING_KEYS` (nothing saved without it), `SETTING_MAP` (the field
would not find its column), `SETTING_TYPES` (no type coercion, so the value could arrive as the
wrong type) and `setting_env()` (the tile would render blank and "Test" would report "add an address"
with the address visibly filled in).

**Rule:** the five places are `SETTING_KEYS`, `SETTING_MAP`, `SETTING_TYPES`, `setting_env` and the
page. A test that only checks the box renders will pass while three of the five are missing.

## The page verifier fails on "Address already in use"

**Standing.** `docs/verify-page.py` starts a real web server. If anything still holds its port — an
earlier verifier that was interrupted, or a background job — the run dies with `OSError: [Errno 98]`
before checking anything.

**Rule:** give each run its own port: `VERIFY_PORT=8123 python3 docs/verify-page.py`. A bind error is
not a page failure; do not read it as one.

## A version bump is two files

**Fixed.** A merge resolved `audiobind/__init__.py` and left `pyproject.toml` behind, so the suite
failed on `test_pyproject_version_matches_init`. One dev build, one version string, in two places.

**Rule:** bump both, in the same commit, and let `tests/test_version.py` be the check.

## Git stages `.worktrees/`

**Fixed.** A `git add -A` swept dozens of worktree files into a commit.

**Standing:** `.worktrees/` is in `.gitignore`. Keep it there, and prefer naming paths over `-A`
when a worktree is live.

## JavaScript tests extract one function and run it in node

**Fixed.** Re-download needed the delete modal to know a queue step follows the delete. The first
attempt used a module-level flag (`let abRedownloadAfter`), and the delete-toast tests — which lift
`abModalConfirm` out of the page and run it standalone — died with `ReferenceError: abRedownloadAfter
is not defined`. Reading an undeclared identifier is a hard error in node, not `undefined`.

**Rule:** a function that the tests run in isolation may only touch what the harness provides. Carry
per-click intent on the element (`data-redownload` on the button), not in a global.

## Re-download never deletes first

**Fixed (P3-replace).** Re-download used to delete the converted book and then rely on a second browser
request to queue the fresh copy. A closed tab, a refused second request or a tracker with no copy left the
owner with neither the book nor a job. It is now one server-side action: the durable wishlist row is
written first, linked to the book (`wishlist.replaces`), and nothing is removed.

- The current copy stays in the library and the output until a fresh copy has downloaded, converted and the
  owner presses **Replace and convert** on it. That path moves the old file to a `.bak-` copy beside it and
  swaps the new one in only once the new encode is verified, so the book is not absent from the output
  folder while the replacement is fetched and encoded.
- The book's row and window say where the job is (queued, downloading, downloaded, not found, failed) and
  always that the current copy is kept. The line is read from the wishlist row on every render.
- `watcher.resolve_library` used to drop any wishlist row whose ASIN was already converted - which is the
  job itself, the moment a re-download of an owned book was queued. A row with `replaces` set is now paired
  against every library unit except the one it replaces.
- Not settled here: once the fresh copy has replaced the file, the old library row still exists (its source
  folder is still in the library) beside the new one. Delete the old row when you are happy; Delete keeps
  an output another row also points at.

**Rule:** never remove a book's files in the same step that asks for its replacement. The request that
queues the job must be complete on its own; whatever finishes it must not need the page.

## A published file Audiobind cannot prove it wrote

**Standing, by design.** Before writing to an output path that already holds files, the pipeline proves
ownership: the row's recorded ASIN matching the planned edition, and either a per-file manifest
(`ids`) or the recorded size (`mb`) still agreeing with what is on disk. A row that records neither is
refused with `Output collision: ... Audiobind cannot verify that it belongs to this book and edition`,
and nothing is overwritten, because the alternative is destroying a file Audiobind did not make.

Rows carried over from older versions can lack both. Measured on the owner's library: 108 rows hold
`output` as a plain path, 94 of them still record `out_mb`, and two recorded neither size nor manifest -
those two are the ones that hit the refusal.

The escape hatch is **Replace and convert**, offered only on rows whose note is that refusal. It renames
the existing files beside themselves (`.bak-<stamp>`, the convention Convert anyway already uses) and
judges the collision again before encoding. If a new file lands, the `.bak-` copies stay as a safety net
for the operator to remove; if nothing lands, they are renamed back under their own names, so a book is
never left with only a backup.

**Never move a file out of the way before the replacement exists.** Renaming the blocking file to
`.bak-` before the encode is not safe on this host: Gluetun is recreated by a user script on the Tower
(`gluetun-netns-guard`), Audiobind shares that network namespace, and the encode is killed with it -
leaving the book with only a `.bak-` copy and no audio under its own name. The approval now clears the
ownership refusal and lets publication back the old file up and swap the new one in at once, under the
sealed plan that already recovers from an interrupted publish.

**The approval covers the files the operator saw, not whatever is there at publication.** It records
each destination's identity (type, inode, size, mtime) when it is given. If any of them is replaced,
rewritten or newly created during the encode, publication refuses with
`Output collision: <name> already exists, but it changed after Replace was approved` and backs nothing
up; the row returns to review for a new decision (2026-12-29-core-5).

**Stage inside the pipeline, never in the request handler.** The first attempt staged from the row's
`output` field, which is empty for a book that never published - so the action silently staged nothing
and the same collision came back. The pipeline computes the destinations (`library.m4b_path`, or a saved
anchor), so that is the only place that knows which files are in the way. The audit carries the moved
pairs (`audit.replaced`) and `run_manual` settles them once the run ends.

The measured case that exposed this: an old Re-download deleted the row that recorded Audiobind's own
output, and the fresh download then collided with an orphaned file nothing could prove a claim to.
Re-download no longer deletes, so that row is still there when the fresh copy arrives.

**Rule:** never "fix" a collision refusal by loosening the ownership proof. Add a way for the operator to
say "yes, replace it" instead, and make the destructive half of it reversible until the new file exists.

## Audiobookshelf rewrites `metadata.json` on its own scans

**Standing.** After the first publish, Audiobookshelf can rewrite the `metadata.json` Audiobind
wrote. Treat Audiobookshelf as the metadata owner from that point on. A later publish to the same
folder can also be refused as a collision.

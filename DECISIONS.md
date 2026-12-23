# DECISIONS

Append-only log of choices that had an alternative and a reason. Newest first.
**Rule:** never edit history. To change a past call, add a new entry that supersedes it and name the one it replaced.

**Belongs here:** a safety posture, a build process, a support boundary, an approach rejected on evidence.
**Does not belong here:** individual fixes and version bumps — those go in CHANGELOG.md with their commit SHAs.

---

## 2026-12-23 · An unreleased volume is "coming soon", not missing (AB-COMING-SOON)

- **Decision:** a numbered slot that is unowned and unmarked and whose Audible `release_date` is a full `YYYY-MM-DD` strictly after today's local date is shown as *coming soon*: counted in its own group, excluded from missing, from Want all missing and from Discover "Add all missing". A mark still beats a date; a slot without a full date is treated as released (old cached listings keep today's behaviour). An explicit ASIN add is never blocked. Classification lives in `series.compute()` under the stored listing — no extra request.
- **Why:** Audible's series listing returns pre-orders as ordinary numbered products with a placeholder runtime (captured 2026-12-23, keywords "Dungeon Crawler Carl": 5 products dated 2027-01-12 … 2027-08-17, each with a runtime; `series.pick_series` puts "The Chronicles of St Mary's" #15 there at 2027-08-17). Today such a slot is counted missing and can be put on the wishlist, where the watcher spends a search per cycle on a book that cannot exist yet.
- **Rejected:** dropping future volumes from the listing (loses COMPLETE honesty and "what's next"); filtering inside `pick_series` (the split depends on today's date, a view fact, not a listing fact); refusing explicit ASIN adds (overreach against the owner's own click); building the calendar/notifications in the same pass (depends on this data, a later design).
- **Known limit:** dates are US release dates compared against the local date, so the split can be one day early or late at the boundary. Time-zone correctness is not engineered around.

## 2026-12-08 · The owner chooses an edition per series (AB-EDITION-SELECT)

- **Decision:** store the edition choice per series, with Unabridged as the default. Judge abridgement by runtime against the slot's own longest entry. The listing name and `format_type` do not establish whether a recording is cut down.
- **Why:** the plain and abridged Camel Club listings include different lengths of the same book. Audible also labels the complete World War Z as abridged. Keeping both editions in the cache lets the shelf apply the preference at view time, with no catalog fetch when it changes.
- **Rejected:** filtering the catalog by `format_type` and re-fetching the series on every toggle.

## 2026-12-08 · Abridgement is decided by length, not by Audible's format_type (AB-EDITION-GUARD-B)

- **Decision:** a download pin is never moved onto an edition whose runtime is below `matching.SHORT_EDITION_FRACTION` (0.75) of the pin's, unless the pin is itself abridged. Both runtimes have to be known for this, and the boundary is exclusive. Such an edition is a cut-down reading of the pinned book, whatever it is called. An "abridged" label (`format_type`, or a marker in the title) still refuses, but only when the length does not contradict it: an edition at least as long as the pin cannot be a cut-down reading of it. The refusal records `signal: length | label`, and the held note says "cut-down reading" with both numbers on a length signal. It says "abridged" only when a label exists.
- **Why:** measured against the live Audible API on 2026-12-08: `B002V0Q7SG` "Divine Justice" is format_type abridged at 358 min (5.97 h). `B002V8KKTK` "Divine Justice" is format_type unabridged at 693 min (11.55 h). `B00BIKAVHS` "World War Z: The Complete Edition" is format_type **abridged** at 729 min (12.15 h). The abridged Divine Justice has the same title as the unabridged one, and only `format_type` tells them apart. `catalog.search` never requests that field, so every live candidate arrives unlabelled and AB-EDITION-GUARD never fired on the case it was written for. Length needs no new field and cannot be mislabelled: 5.97 against 11.55 is 0.517.
- **Rejected:** filtering on `format_type`. Audible labels World War Z: The Complete Edition, which must keep resolving, as abridged, so trusting the label would refuse it. Also rejected: adding `product_attrs` to `catalog.search`'s response groups. That changes every search URL, forces a full match-bench re-record, and would switch on the label that breaks World War Z. `Product.format_type` stays parsed as the tie-break when a source does supply it.
- **Known limit:** an abridgement longer than 0.75 of the full reading, with no label, still resolves. A pin with no known runtime is never refused on length alone.

## 2026-12-05 · A duplicate delete is answered as done; the claim release is not reordered (AB-CLAIM-RACE-PROD)

- **Decision:** `/api/unit` answers a delete of a book whose delete is already in flight with `200 {"ok": true, "already": "deleting"}`. It answers a delete of a book that is not in the database with `200 {"ok": true, "already": "gone"}`. `control.DELETE_IN_FLIGHT` names the in-flight case, and its wording is unchanged. Every other refusal (encoding, queued, auditing) stays a 409. Every non-delete action keeps its 404.
- **Why:** a delete is idempotent in effect. The handler writes its response before the `unit_writer` / `ExitStack` close and before the `finally` releases the claim, so a client that fires the same delete again straight away lands in that window (409) or just after it (404). In both cases the book is gone, which is what was asked for. Neither is an error the owner can act on.
- **Rejected:** moving the claim release (or the writer lock / `ExitStack` exit) ahead of the response. That changes production locking, the order that keeps a delete's book and output claims around the purge and state write, to fix wording. Idempotency is the smaller change and gives the client the same outcome. Also rejected: making the duplicate wait, sleep or retry until the first finishes. That ties a request thread to another request's lifetime for no gain.
- **Known limit:** the delete dialog's toast reads an `already` answer as an ordinary success with no source and no converted copy ("There was no source to remove…"). The UI was out of scope for this pass.

## 2026-12-03 · A narrator agreement may only break a tie, a narrator conflict holds HIGH, and silence changes nothing (AB-NARRATOR-MATCH)

- **Decision:** the narrator is compared only when both sides name one. The file side is the name's "(Read by X)". Failing that, it is one cached `probe_tags` on the first file, accepting `narrator`, or `composer` / `comment` only when it says "read by" / "narrated by". The catalogue side is `products[].narrators`. Agreement may rank one recording of a work above another recording of the **same** work, and only when it already clears every gate the first-ranked one clears. Disagreement takes HIGH away: the unit is held at LOW with a question naming both narrators and `narrator_conflict` on the detail. If either side names nobody, the decision, confidence, note and detail are byte-identical to dev32.
- **Why agreement only breaks ties:** this is dev29's rule, that runtime is a veto and not a key, applied to the narrator. Both are evidence about the *recording*, not the *work*. A narrator who reads many books agrees with every one of them, just as a length that fits many books does. Letting either select would let a well-read narrator or a common length pick another book. So agreement orders candidates that title, author and runtime have already admitted, and never moves a unit into HIGH or past the title, runtime, language, production or edition gates. Disagreement is the useful direction, because it rejects: the same work read by someone else is the Silverfin / Odyssey / Alive-in-a-Dead-World class.
- **Why a bare `composer` tag is rejected:** m4b rips routinely put the author or a composer in `composer` (and `artist`). Read as a narrator, that value would contradict every correct candidate, and a wrong blocker is worse than no blocker: it turns a right HIGH into a hold on false evidence. `composer` / `comment` count only when the value itself says "read by" / "narrated by". `artist` never counts.
- **Rejected:** auto-picking by narrator alone, i.e. choosing the candidate read by the file's narrator whatever its title or runtime score. A narrator reads many books, so agreement identifies a performer, not a work. Also rejected: failing the unit on conflict. The files are fine and the owner has a decision to make, not an error to read, so the unit is held with the question, keeps its match and alternates, and **Convert anyway** remains. Also rejected: probing tags during candidate scoring. That would be an ffprobe per unit on every scan for evidence that matters only when a HIGH pick is about to publish, so the probe runs only there, once per unit, behind a cache.
- **Known limit:** the frozen bench pool carries no narrator evidence on candidates. Its one narrator case (`adv:narrator_edition_named_in_folder`, Lock In) names the narrator only inside the catalogue title, so it stays a known gap and the bench cannot measure this rule; the unit tests carry it. Owner pins and download pins are not checked: the owner chose the first, and PROVENANCE's rule for the second is that the app does not doubt a book it fetched.

## 2026-12-03 · A download pin moves to another edition only on three agreements, never on runtime alone (AB-EDITION-RESOLVE)

- **Decision:** a download pin whose known runtime contradicts the files searches once for the other editions of its work. It is re-pinned to one only when **all three** agree: the candidate's normalised title head is the folder's; the author is known on both sides and equal; and it is the **only** edition of that work within `max_runtime_delta` of the files, with no edition's runtime unknown. Anything less holds as before, with the editions listed with their runtimes. The re-pin stays the app's pin (`pin_source = download`). The owner's own pin is never moved.
- **Why all three:** each one alone admits a known wrong answer. Title head alone admits another author's book of the same name. Author alone admits that author's other books. A unique runtime fit alone is the weakest of the three, because the match bench injects runtimes, so agreement on length proves nothing about the work (#25's line). Two fits mean the files cannot tell the editions apart, and that is the owner's call (standing rule 1).
- **Why runtime may never promote:** length is the evidence that *rejects* an edition (dev29: a known mismatch always vetoes). It is never evidence that *selects* a work. A candidate is chosen because title and author already say "same work" and length then leaves exactly one edition standing.
- **Rejected:** auto-picking the closest runtime. "Closest" always has an answer, including when the right edition is not in the catalogue at all (Private Dublin: a 7.43 h file, a catalogue that only knows 12.00 h), so it would convert a wrong edition unseen. Also rejected: widening `max_runtime_delta` so the pinned edition "agrees". That would admit the −38% / +73% / +133% rows, which are abridgements and omnibuses, not sibling recordings, and it would loosen the gate for every searched match too.
- **Known limit:** a file named "World War Z - An Oral History of the Zombie War" with no author is read by the scanner as author "World War Z". That fails both the head and the author agreement, so it holds and lists `B00BIKAVHS` (12.15 h, marked as fitting) for one click. It does not resolve itself.

## 2026-12-03 · A wishlist row reports its book's state in its note, not in a new status (AB-WISHLIST-HELD)

- **Decision:** a `downloaded` wishlist row whose book is `held` or in `review` keeps the status `downloaded`; only its note changes, to "held - needs your decision" / "in review - needs your decision" plus the unit's own note. The row is paired with its unit by ASIN, then by the download's on-disk name (`wishlist.download_name`, recorded when qBittorrent reports the torrent finished, matched to the unit key `ingest:<name>`), then by title and first author. A unit in any other state leaves the row untouched.
- **Why:** the unit already owns the decision; the wishlist only needs to stop claiming the book is on its way. The name link is needed because re-pinning a held book, the very action the hold asks for, changes both the ASIN and the title, which orphaned the row (World War Z `B002V8DH36` → `B00BIKAVHS`). The unit key never changes on a re-pin.
- **Rejected:** a `waiting_for_decision` wishlist status. It would need a `WISHLIST_TRANSITIONS` change (`downloaded` → `in_library` is the only exit today), and every new exit from `downloaded` is a road back to `wanted`, which re-downloads a book whose files are already on disk and possibly mid-conversion. Also rejected: fetching the download name from qBittorrent inside `resolve_library`. That function runs every cycle and is documented "No network, idempotent".

## 2026-11-29 · A book the app fetched is not a book the app doubts

- **Decision:** an ingest folder that a wishlist torrent wrote into is pinned to the ASIN the app downloaded
  into it (`units.pin_source = "download"`), and that pin publishes the book without re-grading it for title
  or author evidence. Only a contradiction stops it — a runtime that does not match the edition, or unreadable
  audio — and the note then names both numbers. Measured before the fix: 13 wishlist downloads, 11 stuck in
  review or held, two of them at HIGH.
- **Why:** the app searched for a book, chose an edition, fetched it, and then reported that it was not sure
  the book was the book it had chosen. The match is evidence the app cannot have about anything else, and
  asking the owner to re-confirm his own request teaches him to ignore the question.
- **Rejected:** loosening the title floor for everything. Generosity belongs where the app already acted;
  a folder it did not fetch keeps every strict gate.

## 2026-11-29 · The bench runs in dry run; converting is the owner's word

- **Decision:** during testing the bench container keeps `dry_run` on, so a scan records what it *would* do
  and writes no media. A converting pass is run only when the owner asks for one — including from the
  orchestrator, who may audit read-only and must not convert to make a result look finished.
- **Why:** a manual re-check pass converted six wishlist books on the live bench without being asked. The
  app would have converted them on its own schedule, which is not the point: the work happened on live data
  the owner had not authorised, and the honest answer had to be "that was me, not the app".
- **Consequence:** a dry-run reading taken from a fresh `docker exec` is the *default*, not the daemon's live
  state — each exec is a new process. The daemon's own startup line (`dry run: on (saved switch)`) is the
  evidence that counts.

---

## 2026-11-28 · The app corrects its own records; it does not report an audit

- **Decision:** the Library page carries no library audit. The `Drift` and `Covers` cards and the two JSON reports behind them are removed; the behaviour they described stays, silently. A row whose output moved is still resolved, a folder the app can see is still recorded, and both reports remain available as owner tooling on the command line.
- **Why:** the owner asked for the panel to go, twice, in these words: an audit count he cannot act on teaches him to ignore the page, and "the app should always be correct" rather than tell him it is not. The panel was first answered with better counts, which was the wrong reading of the request — an audit surface is a promise that the operator will act, and this app's promise is that it acts instead. `19f48c8` `5d5d49a` `1874072`
- **Replaced:** the 0.26.0–0.26.2 line of work that kept the cards, made their counts honest, and adopted legacy output folders visibly.
- **Evidence of the removal:** both routes answer `404` under test, so the panel cannot return unnoticed.

## 2026-11-26 · Health is not one number: prove the sign-in, not the exit IP

- **Decision:** the Watcher's **Connection** row reports the stored outcome of *real* tracker requests — `signed in`, `session rejected`, or `not checked yet` — and never the egress address, which moved to its own **Address seen** row. Getting this without a new request was deliberate: the alternative (fetch the tracker's front page and look for a login form) was rejected on two grounds — the hard stop against tracker calls beyond the authorized endpoints, and the standing promise that the app never parses the tracker's HTML.
- **Why:** the app read `jsonIp.php` to check its route, and that endpoint answers **without authentication**. So on the morning of 2026-11-26 an expired session took four hours to notice: the VPN was genuinely healthy, the sign-in was genuinely dead, and the page showed the first as if it were the second. An unverified claim of health is worse than an honest blank, so an outcome that says nothing about the session (5xx, timeout, route change) clears to `not checked yet` rather than leaving an old verdict standing. `1fe5f21` `1e4b0db` `b7ee31a`
- **Replaced:** `Connection` = "the tracker sees <IP>", and a silent 30-minute backoff on a refusal that waiting could never cure. An auth refusal now waits a fixed 180 s. `d5d5a17` `8a70337`
- **Support boundary:** a user must be able to fix this from the page, without SSH. Hence a **Test** beside the session field that sends one search without saving, and a shape rule that refuses a value too short to be a cookie (24 characters) — a 5-character paste was accepted silently, overrode the container's value and broke the watcher. `490aa78` `a710e7c` `0fa1b00`
- **Copy decision:** the refusal names the cause and the fix ("the session has expired or was replaced by a sign-in elsewhere; paste a fresh cookie value in Settings > Watcher"). A status sentence that states a symptom but no remedy is a defect.

## 2026-11-22 · Nothing destructive happens on trust (0.26.0 safety release)

- **Decision:** every irreversible action must *prove* what it is about to touch before it acts. Delete refuses when the folder's contents no longer match the audited row ("re-check the book") instead of removing something it cannot prove. Publication writes intent + backup paths + expected identities **before** moving anything, and startup finishes or restores an interrupted run; an unreconcilable attempt is quarantined with a plain reason and a dismiss action, not a permanent scan stop.
- **Why:** fourteen audit findings, two of which could remove a book the user never deleted. A wrong deletion is the only failure class this app cannot apologize for.
- **Replaced:** delete-believes-the-row, recursive purge of the staged folder, and publication that stranded files on crash.
- **Related:** one writer at a time across processes via a kernel-held per-book lock; layout moves journaled and **bound to the preview the user saw** — if the plan changed, apply refuses and asks for a fresh preview. `9e850d5` `b8b936e` `6c1486c` `8294202` `e61d636` `8beaedc`
- **Copy decision:** the permanence is stated before the button, and the button says `DELETE PERMANENTLY` (P0-13). Wording that softens an irreversible action is a safety defect, not a style choice. `f05a7ca`

## 2026-11-22 · An unknown value is not a poisoned value

- **Decision:** a product with no runtime is treated as *unknown* and routed to Review, not as bad data to be rejected.
- **Why:** conflating "we could not determine this" with "this is wrong" silently discards good books. Unknown must be visible, not decisive. `4d65e75`

## 2026-11-21 · Python 3.10 support is proven with a real interpreter, not a linter

- **Decision:** keep `requires-python >= 3.10`, and prove it by building CPython 3.10 from source and importing the app under it. The ruff gate with its accepted baseline is now part of `AGENTS.md`'s definition of done.
- **Why:** a backslash inside an f-string expression was a `SyntaxError` on 3.10 while every gate was green at that commit — the suite ran on a newer interpreter, so the declared floor was never exercised.
- **Rejected:** dropping 3.10, or trusting `ruff`'s syntax pass as proof. `0bfb74c` `650dd62` `6b48b71`

## 2026-11-21 · A second build lane, in a worktree, behind the same gates

- **Decision:** A second builder CLI works the overflow lane next to the primary builder. Every build runs in a worktree on `pass/<id>`, never the primary checkout. Merge back with `--ff-only` only after the report is read.
- **Why:** The primary builder's quota is the bottleneck, and the worktree is the only isolation boundary available — there is no unprivileged user namespace on this host, so the overflow builder runs without a sandbox and the checkout itself must be the wall.
- **Standing consequence:** a builder self-report is not proof. Gates get run by the orchestrator, on either lane.

## 2026-11-21 · Two stages by default: plan, then build

- **Decision:** a read-only plan naming, per fix, the test that proves it — then a build authorized only after that plan is approved. Plan approval is not build approval; build is not push.
- **Why:** "the suite is green" has twice been true of broken code here. Naming the proving test before writing the fix is what caught it.

---

## Standing rules

1. **Never auto-fix an ambiguous matching case.** Surface it for the owner; a wrong-edition match is his call, not the agent's.
2. **One commit per fix, finding ID in the message.** A quota wall must not lose work.
3. **A brief carries captured numbers, never paraphrases.** Every number in a brief comes from `capture_live_case.py` or it does not go in.

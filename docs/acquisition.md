# Audiobind: acquisition

[← Back to the README](../README.md)

## Bring your own downloader

Audiobind is a library fixer first. Any tool that writes **completed** audiobook files into the
watch folder works: qBittorrent, SABnzbd, Readarr, a manual copy, a synced folder. Mount that
folder and point `INGEST_DIR` at it:

```bash
  -v /mnt/user/downloads/audiobooks:/ingest:ro \
  -e INGEST_DIR=/ingest
```

The watch folder needs **both halves**: the mount and `INGEST_DIR`. With only one of them, the watch
folder stays off, and the watch folder line in the sidebar (and one log line at start) says which half is missing. On Unraid both are
under Docker tab → Audiobind → Edit → Show more settings: "Ingest path" is the mount, "Ingest dir" is
`INGEST_DIR` (set it to `/ingest`).

Each folder or audio file directly in the watch folder is one download and becomes a book of its
own. Disc or part folders inside one download (`Book/CD1`, `Book/CD2`) are joined into one book;
separate downloads are never joined, even when their names read `Dune Part 1` and `Dune Part 2`.

Files must be complete before they land in the folder (move them in when finished, or use the
downloader's "completed" folder). For wishlist torrents whose paths qBittorrent reports, Audiobind
defers incomplete downloads until the client reports 100% completion, then discovers their files
again. Known incomplete paths remain deferred if the client is unavailable. A torrent keeps being
watched after its wishlist row is removed (another copy reached the library, or you removed it) or
re-queued, until the client reports it complete. A torrent the wishlist sends while a scan is
running is asked about before its folder is checked, so it waits too; one that finished in the
meantime is listed again before conversion. Wishlist acquisition
(below) is optional.

## Second source

The second source is off by default. In **Settings > Watcher > Tracker**, turn on **Second source**
and save to show its fields. **Test** saves those fields and sends one audiobook search for *Dune*
by Frank Herbert through the tracker proxy and outgoing IP checks. The watcher still uses only the
original tracker. Automatic searches and downloads from the second source are unavailable.

## The wishlist watcher (private tracker)

Optional, and off by default. Audiobind does not know which site it talks to: you tell it the
site's URL, the path of its JSON search endpoint, the path of its torrent download endpoint and
the JSON document its search expects, and the name and value of its session cookie. Until all six are set (and `QBIT_USER` / `QBIT_PASS`
for the qBittorrent WebUI) the watcher is off: no thread, no network, and Settings > Watcher
names what is still missing.

### The guided setup ("Set up downloading")

Instead of filling the Watcher tab field by field, you can use the guide at `/setup/downloading`.
When you're signed in, choose **View the setup guide** on Settings > Watcher to resume where you left off.
You can also open the guide from the one-time "Fetch books too?" card at the top of the Watcher tab (the
Library page carries one line pointing to it), or from the **Set up downloading** button that takes the
card's place on the Watcher tab, before the watcher is configured, once you have answered it. It saves into the very same settings the
Watcher tab saves, through the same checks, and remembers where you were across a container
restart.

0. **Your folders** (the step list at the top calls it **Start**): the guide opens here on a new install. It checks the library folder (Audiobind can
   see it and read it) and the output folder (Audiobind saves a small test file in it and removes it
   again, at most once a minute, and not at all while the folder is missing; pressing **Check** in
   Settings always tests, and the Library page then shows that answer), the same two checks the Library page shows on a fresh install before any book is found. A
   problem comes with the Unraid click path that fixes it. **Next** is always available. Older steps keep
   their numbers, so an old bookmark such as `?step=4` still opens **Your tracker**.
1. **How books arrive**: only your library, your own downloader (the watch folder), or a
   private tracker through a download client. Only the last one goes on to steps 2-4.
2. **Download client**: which client, its address and sign-in, and the category. **Save and test** saves
   your changes even if the test fails. It checks the sign-in and category without adding torrents.
3. **The address the tracker sees**: a tracker session is bound to the address it was created
   from. The step shows the address Audiobind's tracker requests leave from (through
   `TRACKER_PROXY` when set) and when it was last checked. When "Only reach the tracker from one
   IP" (`TRACKER_EXPECTED_EGRESS_IP`) is set it says whether the two match, and what happens when
   they do not: Audiobind blocks tracker requests. If you intend to use the address shown, set
   **Only reach the tracker from one IP** in **Settings > Watcher > Optional** to that address and
   save. Return to the guide and use a session created for that address in step 4 before testing.
   **Check again** asks the same address lookup the egress guard uses, once; it never contacts the
   tracker. Showing the page sends nothing, and a failed lookup never blocks **Continue**.
4. **Your tracker** asks for the site's address, the session value, the cookie name, and the search
   settings (path, request, method, encoding, category, download path). When a tracker preset file is saved
   as `/config/tracker-preset.json`, this step names it by its own `label` above the boxes and offers one button
   that fills them, the same preset Settings > Watcher offers, which never carries your session value, VIP,
   proxy or addresses and never replaces something you already saved. One definition, MyAnonamouse, ships with
   the app and is offered under **Choose your site** with no file to place (a file of your own in
   `/config/tracker-definitions/` is offered alongside it, or takes its place if it has the same name), and
   your session value is never in it. Every box stays editable by hand.
   On **MAM → Preferences →
   Security**, create a session bound to the address the tracker sees (the VPN egress address if
   Audiobind reaches the tracker through a VPN). Enable **"Allow session to set dynamic seedbox IP"**
   and paste the value MAM gives you. The browser cookies `mbsc` and `uid` are not the session value.
   **Save and test** saves your changes even if the test fails. It sends exactly **one** search
   with your configured request through the watcher's own client (so its spacing and backoff apply, and a backoff in
   force means nothing is sent) and behind the egress guard. It answers in plain words, such as
   "12 results, first: ..."; never the cookie, the address or the site's raw answer. The download
   parameter, freeleech parameter, User-Agent and VIP keep their values; the Watcher tab has them.

**Continue** on step 4 opens **Done**. This screen shows what is set up and what happens next.
If anything is missing, it links to the step where you can fix it. The tracker and download-client lines
also say what their last connection test showed: passed (with when), failed (a rejected session cookie, or
a client sign-in that did not work), or not run since the settings were saved. Each failed or missing test
links back to the step whose **Save and test** repeats it. The screen sends nothing itself; it reads the
stored results (Settings > Watcher's **Test** for the download client counts too). **What happens now**
appears only once both tests have passed; until then the screen says **Not confirmed yet**. It also
follows the watcher's own holds, the same ones the Watching tile shows. A paused watcher gets **Paused**,
and tracker download preview gets **Preview only**: books are searched for and reported, but nothing goes
to the client. When the IP guard is on (a home or session address is set), the address has to be known. If
the last check could not find it, the screen says **Not fetching yet**, because the watcher stops every
round. If it was never checked, the screen says **Not confirmed yet** and links to step 3. Changing the
client's address, sign-in or type forgets its old test result. Until every tracker box in step 4 is filled
in there is no wishlist yet, so the screen's main button reads **Finish tracker setup** and goes back to step
4; once they are in, it reads **Open your wishlist**.

| Variable | Default | Meaning |
|---|---|---|
| `TRACKER_URL` | *(unset)* | **Required.** Base URL, e.g. `https://tracker.example`. No path, query or login; a malformed value stops startup |
| `TRACKER_SEARCH_PATH` | *(unset)* | **Required.** Path of the JSON search endpoint |
| `TRACKER_SEARCH_METHOD` | `POST` | `POST` or `GET` |
| `TRACKER_SEARCH_ENCODING` | `json` | `json` or `form`: how a `POST` sends the search body (see below) |
| `TRACKER_SEARCH_BODY` | *(unset)* | **Required, no default.** The search request as a JSON object with `{{title}}`, `{{author}}` and `{{category}}` placeholders (see below) |
| `TRACKER_SEARCH_CATEGORY` | *(unset)* | The value `{{category}}` stands for, if the site needs one |
| `TRACKER_DOWNLOAD_PATH` | *(unset)* | **Required.** Path of the torrent download endpoint |
| `TRACKER_DOWNLOAD_PARAM` | `tid` | Query parameter carrying the torrent id |
| `TRACKER_FREELEECH_PARAM` | *(unset)* | Query parameter that spends a freeleech credit, e.g. `fl`. Empty = never sent |
| `TRACKER_COOKIE_NAME` | *(unset)* | **Required.** The session cookie's name |
| `TRACKER_SESSION` | *(unset)* | **Required.** The session value issued by the tracker. See the MAM instructions in step 4 above. The UI, API and logs keep it hidden. The session is tied to the tracker URL's origin (scheme, host and port) it was given for: a preset, Save or reset that points `TRACKER_URL` at another origin stops sending it, and the field reads *not set* until you paste a session for the new site |

`TRACKER_SEARCH_BODY` is the document sent to the search endpoint, for example
`{"q": "{{title}} {{author}}"}`. `{{title}}` and `{{author}}` are replaced with the wanted book's
title and first author, `{{category}}` with `TRACKER_SEARCH_CATEGORY`. Values are JSON-escaped, so a
quote in a title cannot break the document. **Empty-value rule:** an object member or list item whose
value is nothing but placeholders and comes out empty (a book without an author, an unset category) is
left out of the document; a string that mixes text and placeholders is trimmed. With `POST` and
`TRACKER_SEARCH_ENCODING=json` (the default) the document is sent as a JSON body. With
`TRACKER_SEARCH_ENCODING=form` it is sent as `application/x-www-form-urlencoded` fields, as is a
`GET` (as query parameters): a string is sent as-is, a list repeats its key once per item, a nested
object becomes `key[sub]`, booleans are `true` / `false`, numbers their decimal form and `null` is
dropped. Keys are not re-encoded beyond normal urlencoding, so `tor[text]` is sent as `tor%5Btext%5D`.
A form example (a fictional site):

```
TRACKER_SEARCH_ENCODING=form
TRACKER_SEARCH_BODY={"tor[text]": "{{title}}", "tor[author]": "{{author}}", "tor[searchIn]": "torrents", "tor[browse_lang][]": ["english"], "perpage": 25}
```

sends `tor%5Btext%5D=Dune&tor%5Bauthor%5D=Frank+Herbert&tor%5BsearchIn%5D=torrents&tor%5Bbrowse_lang%5D%5B%5D=english&perpage=25`
(a book without an author sends no `tor[author]` at all). Anything else the site needs - a page size, a
language filter, a sort order - goes into your template as a literal member.

The six settings that existed before this naming (session, membership, proxy, user agent and the two
IP guards) still work under their old variable names when the new name is empty (one deprecation line in the log
at startup, never the value); the new name wins when both are set. The paths, cookie name, search body and
category have no old name - set them.

**Tracker preset file.** If your tracker publishes an API preset, save it as
`/config/tracker-preset.json` (see `docs/tracker-preset.example.json`): Settings > Watcher then offers
"Fill the tracker fields from preset file", names the preset by the file's own `label`, lists the fields
it will fill and asks before it replaces anything already set. The file is only read to draw that button
and when you press it; it never changes how Audiobind runs, it cannot carry your session cookie, proxy,
IP settings or membership, and a file with any bad value saves nothing. An optional `"categories"` object
maps the tracker's own search-category values to readable names; with it, Settings > Watcher > **Search
category** becomes a dropdown (it saves the bare value, and a saved value that is not in the list stays
as its own option), and without it the field is plain text. `"settings"` may be left empty (or out) when the
file only lists categories: you get the dropdown and no fill button, and nothing is saved from it.

**Checking your setup** (Settings > Watcher). Connection tests save your changes even if the test fails.
**Check IP** shows the address the tracker would see from here and what the egress guard would
decide. You can copy the address. The check works with the guard off or armed,
and it never contacts the tracker. **Save and test tracker** runs one real search for the title in the box (it starts
as a common one) and reports `Found N results; first: <title> — <author>`, or says the site answered but
found nothing, which points at the search body and category. **Save and test** in the Download client tile also lists the categories
qBittorrent has, shows where your category saves, and checks that against the folder Audiobind watches;
it only reads, and it says what it could not tell rather than guessing.

**Account budgets** (all in **Settings > Watcher**, applied from the next cycle; `0` = no limit, and for
the reserve, none). A freeleech credit is never refunded, so the watcher budgets the account:

| Setting | Variable | Default | Range | Meaning |
|---|---|---|---|---|
| Freeleech credits per cycle | `WEDGE_MAX_PER_CYCLE` | `1` | 0-10 | Most credits one cycle may spend |
| Freeleech credits per day | `WEDGE_MAX_PER_DAY` | `3` | 0-50 | Most credits spent in any rolling 24 hours (not a midnight reset) |
| Freeleech credits kept in reserve | `WEDGE_RESERVE` | `1` | 0-50 | Keep this many of today's allowance unspent, in case you want them |
| Unsatisfied snatches allowed | `WATCH_MAX_UNSATISFIED` | `0` | 0-500 | A cycle adds nothing while this many torrents the watcher added are below 100% or below a 1.0 ratio |

The numbers come from one read-only qBittorrent request per cycle plus ledgers of credits spent and
torrents added or adopted by the watcher; the tracker is never asked. A torrent continues to count
while it is unsatisfied even after its book is converted, removed from the wishlist, or re-queued.
It also counts in any category: the request lists every torrent in the client, so a snatch added
before the category setting changed, or adopted from another category, still holds the limit. Only
the incomplete-download limit (`WATCH_MAX_INCOMPLETE`) looks at the configured category alone.
Existing wishlist hashes are imported when the database opens. The site's own wedge count is not read,
so the reserve is enforced against the ledger: the watcher stops spending once the last 24 hours reach
the daily cap minus the reserve. The wishlist bar shows how many credits can be spent now; when none
can, it shows when the oldest spend leaves the window ("next credit in 3h 12m (14:05)"), and a refused
book's note gives the same time. A reserve at or above the daily cap means no credit is ever spent,
and the bar says so. **If qBittorrent cannot be read, no credit is spent that cycle** (books that are already
free still go through, and a torrent that is already free never touches the budget). This includes a
successful HTTP response whose JSON is not a torrent list. A refused book stays wanted with the
reason in its note. A torrent qBittorrent no longer has counts as satisfied. A dry run says what it
would have spent and never writes the ledger.

With the settings in place, a background thread works through the wishlist every
`WATCH_INTERVAL_MIN` minutes (the interval and the books-per-cycle cap are editable in
**Settings > Watcher**; the env vars are the defaults, and a saved value applies from the next
cycle with no restart):

1. Books already in your library (a converted book with the same ASIN, or the same title and
   author) are removed from the wishlist - this also runs after every scan, watcher or not. A
   **downloaded** row is also paired with the book its download became in the watch folder, by the download's name
   (recorded from qBittorrent when the torrent finishes; other clients record none), so a book you
   re-pinned to another edition still leaves the list. When the book a **downloaded** row pairs with
   (by ASIN, download name, or title and author) is **held** or in **review**, the row's note says so
   and carries the book's note; the row's state does not change. A downloaded book whose files are
   another edition than the one fetched is re-pinned to the one edition of the same title and author
   that fits the files, or held with the editions listed (see *Using*, "Discover and the wishlist").
   If the app stops after pinning a new download but before recording the audit or conversion,
   the next ordinary scan retries the book with its saved pin.
2. Up to `WATCH_MAX_PER_CYCLE` **wanted** books - never-checked first, oldest first, then the
   least recently checked - are searched on the tracker's JSON search endpoint. Before any
   search, if `WATCH_MAX_INCOMPLETE` (default 10) torrents in your qBittorrent category are still
   downloading, the cycle holds: nothing is searched or added, and one line says so. `0` turns this
   off. It never delays the **downloaded** flip or the library match.
   A row is searched with up to three queries, stopping at the first that yields a match: (1) its
   search title followed by its first author as the search text, with the author in the author field
   too (the tracker does not AND its fields, so an author only in the author field buries the right book
   behind that author's other titles); (2) the title alone, no author (for an author the tracker spells
   differently); (3) the first author and the first three title words (for a title the tracker words
   differently). A query that would repeat an earlier one is skipped - and so is a third rung that is just
   the whole short title again - so a row with no author sends two. Each is an ordinary request through the
   same spacing and backoff.
   Before ranking or adopting a previously snatched torrent, the watcher skips releases rejected
   for this ASIN by tracker ID or available info hash. A hash first learned from the downloaded
   torrent is checked again before adding it to the client. A credit already spent still counts.
   The last non-empty search supplies up to 12 entries for **Releases seen**, including misses.
   The query text is cleaned first (`tracker.query_title`): bracketed or parenthesised tags
   (`[Dramatized Adaptation]`, `(Unabridged)`, `(1 of 3)`, `(M4B)`), a leading or trailing edition marker and
   digits-only words are dropped, so the tracker is never asked for `Light Bringer (1 of 3)`. A text that is
   only stopwords (`of`, `the`, `a`...) is never sent, and a title the cleaning left with under two real
   words is searched with its author only. A title with nothing usable sends no request and is a miss with
   the note "no usable query". If the tracker itself refuses a query text ("Your search is only ..."), that
   is the row's miss (counted as `refused` in the cycle line, the reason in the row's note) and the cycle goes
   on to the next row; a rejected session, a backoff or an unreachable tracker still ends the cycle.
   A torrent name that carries a second title - `X aka Y`, `a.k.a.`, `also known as`, a bracketed
   `(formerly Y)` - is scored against each title and keeps the best. A title that clears the bar only through
   that second name is not taken on its word: it needs the author to match exactly. Then the runtime decides:
   known on both sides and within the runtime tolerance, it is accepted with the runtime as evidence; known on
   both and outside it, it is a near miss naming both numbers ("closest was ... matches only its alias 'Y'")
   and is never downloaded or adopted; unknown on either side (the tracker's search usually lists none, and a
   wishlist row's hours count only when they came from the catalogue or from you) it is accepted on the exact
   author and the alias title alone, recorded **medium** with "runtime unknown - check the edition", and
   ranked below a title that stands alone or has a runtime.
3. No good match (title similarity 0.90+, an author match, audio files, not already snatched):
   the book stays **wanted** with a "not found on the tracker (checked ...)" note and is searched
   again later; after 3 misses in a row it becomes **not found**. **Retry** searches it again at once; left
   alone it is put back to **wanted** by itself once its last check is 24 hours old (see "Auto-retry" below). A poor
   match is never forced - with one exception: a title of 0.78-0.89 is taken when it is corroborated, that is
   when the row has an author and the torrent credits one at 0.90, the torrent states a runtime and it
   is within `MAX_RUNTIME_DELTA` of the row's runtime, and it passes every other check. The note then
   names the evidence (`title 0.78 + author exact + runtime 12.1h vs 12.2h`). Without all three it is
   still "closest was ...". (Most trackers' search answers carry no runtime, so this applies only where
   the answer has a `runtime` / `duration` / `playtime` / `length` field.) A row every query missed gets
   one note naming the queries (`3 queries (1. ...; 2. ...; 3. ...): closest was ...`). A result whose
   title matches but which is another product is
   **rejected** outright, and the note names it and why: a summary / synopsis / study guide, a box
   set, an abridgment or an adaptation (full cast, GraphicAudio) the wishlist title does not name -
   or the reverse - or another volume (`(Book 1)` for a book that is number 2 in its series). The
   torrent's own series field counts too: when it lists the row's series with a single position that
   differs from the row's sequence (and no entry for that series agrees), the result is rejected, not
   just ranked lower. A range or list of positions there is not read as a conflict.
4. A match: the torrent is downloaded through the download endpoint and handed to
   qBittorrent (category `QBIT_CATEGORY`, default `audiobooks`, whose save path is your watch folder). It is
   downloaded **without** a freeleech credit when it is already free, freeleech for your account
   or a personal freeleech, and **with** one (`TRACKER_FREELEECH_PARAM`) otherwise - the decision
   is written in the book's note. The book becomes **downloading**, then **downloaded** once the
   torrent finishes in qBittorrent, and its row is removed once Audiobind has converted it and the
   book is in your library. The flip to **downloaded** also asks the scan loop for the next pass (the
   same request as **Scan for new books**; it coalesces, and it is not made in a watcher dry run), so the
   book does not wait out `SCAN_INTERVAL_MIN`. A **downloading** book whose torrent qBittorrent no
   longer lists (removed from the client) on two cycles in a row becomes **error**, and its note names
   the torrent hash and both checks; **Retry** searches for it again. A torrent qBittorrent took
   without any info hash (none in its answer, none readable from the `.torrent`) cannot be followed:
   the book becomes **error** at once with a note saying so, held for you - auto-retry never takes it,
   because the torrent is most likely still downloading; it turns **in library** when the book lands.
   A cycle that cannot reach qBittorrent changes nothing.
5. The only match is one your account **already snatched**: its `.torrent` is read for the info hash
   and qBittorrent is asked about it. Still in qBittorrent (complete, downloading or paused): the row
   follows that torrent and nothing is added. **No longer in qBittorrent** (reset, pruned, replaced):
   a past snatch is no reason to refuse. If the book is in your library the row is marked in the
   library and nothing is downloaded; otherwise it is **downloaded again** exactly as in step 4 -
   same freeleech decision, same credit budget - and the note reads "you snatched #<id> before and
   it is no longer in qBittorrent, so it was downloaded again".

The watcher only ever calls the two configured endpoints, never parses HTML and never follows a
redirect. It sends one request at a time, at least 3 s apart, and after any error it backs off
(60 s, doubling to 30 minutes) and ends the cycle. A failed download or a qBittorrent refusal
marks the book **error** and is never retried on its own - a credit is not refunded - so you
decide with **Retry**. qBittorrent is logged into before anything is downloaded, so a
qBittorrent that is down never costs a credit.

**Membership-restricted torrents.** Some torrents can only be downloaded by a higher membership
tier, and the API cannot tell the watcher whether your account has it, so it is a setting:
`TRACKER_VIP` (Settings > Watcher > **VIP / Premium member**, default **No**). With No, such a torrent
is skipped and the book's note says so; with Yes it is an ordinary candidate.

The watcher has its own **Preview tracker downloads** switch (Settings > Watcher, or `WATCH_DRY_RUN`), separate from the
library preview on the main page: it searches and notes what it *would* download, and downloads
nothing. Clicking the switch saves the change immediately and confirms whether tracker download preview is on or off.
Turning preview on during a cycle prevents further tracker downloads, including downloads waiting for
the tracker's request spacing. A download already in progress can finish. A cycle started in preview
stays in preview until it ends.
Settings > **Watcher** shows its status (last and next cycle, last error, backoff),
**Download wishlist** and **Pause watcher** (kept across restarts; a pause, or a shutdown, saved while a
cycle is searching or waiting out the tracker's spacing is checked again just before each download leaves,
so the download is not sent, no credit is spent, the book stays wanted and the cycle ends there); these, and **Preview tracker downloads**, appear once the tracker settings are complete. The **Download wishlist** button also sits in the top bar of Discover books and the Wishlist, where it posts the same one-cycle action. It stays busy while the cycle runs,
shows the result (including refusals or errors), and refreshes the Wishlist's statuses and notes when the
cycle ends. The last cycle's result remains above the wishlist. Tracker sessions are often locked to
an IP address: create the session for the IP the container reaches the tracker from. Below the Watcher status,
open the tiles **1 Tracker**, **2 Session**, **3 Download client** and **4 Watching** to edit those fields or
test them. Each tile has its own **Save**; the guard, Check IP and the allowed-IP updater are under **Optional**.

```bash
curl -H "$AUTH" localhost:8080/api/watcher                            # status, never a secret
curl -X POST -H "$AUTH" -H 'Content-Type: application/json' -d '{"action":"run"}' localhost:8080/api/watcher
curl -X POST -H "$AUTH" -H 'Content-Type: application/json' -d '{"asin":"B08G9PRS1K"}' localhost:8080/api/wishlist/retry
curl -X POST -H "$AUTH" -H 'Content-Type: application/json' -d '{"asin":"B08G9PRS1K","title":"The Missing"}' localhost:8080/api/wishlist/title   # blank title clears it
```

## Running the watcher through a VPN

**What this covers:** Audiobind's own visits to the tracker (searches and `.torrent` files). The
download itself is qBittorrent's; route qBittorrent through your VPN separately.

A tracker often ties your session to an IP address, and many people want every request to it
to leave through a VPN and never from the home connection. Audiobind helps in three ways. They
stack, so use one, two or all three:

1. **Share a VPN container's network namespace** (recommended).
2. **Send tracker traffic through an HTTP proxy** (`TRACKER_PROXY`).
3. **Arm the tripwire** (`TRACKER_HOME_IP` and/or `TRACKER_EXPECTED_EGRESS_IP`): a check that refuses to talk to the tracker from your home IP, or from anywhere but the VPN address you name.

Audiobind sends a `User-Agent` of `audiobind/<version>` to the tracker by default. Set
`TRACKER_USER_AGENT` to send your own text as-is, or to the literal `none` to send no User-Agent at all.
Some trackers refuse a request with no User-Agent (HTTP 400), so only use `none` if yours accepts it.
The request otherwise carries only your session cookie and what the endpoint needs.

If you have never used a VPN container: it is a container that holds your VPN connection
(WireGuard or OpenVPN) and routes its own traffic through it. Other containers can then be
attached to it so *their* traffic goes through the VPN too. The examples below use Gluetun
(which supports 60+ providers), but the idea is identical for any of them.

### 1. Share the VPN container's network namespace (recommended)

A container started with `--network container:<vpn-container>` lives *inside* the VPN
container's network stack. It has no network of its own, so the kernel itself sends everything
through the VPN: there is no second route and no fallback. If the VPN drops, Audiobind simply
has no internet, it does not quietly use your home connection. DNS also follows the VPN
container, so lookups do not leak to your ISP. (This is why a plain proxy without DNS handling
is weaker: the proxy hides the traffic, but a name lookup made outside it can still go out the
home connection.)

Because Audiobind no longer has its own network, **publish its web port on the VPN container**,
not on Audiobind: remove Audiobind's `-p` and add `-p 8686:8080` to the VPN container (host
port 8686 here, pick any). If qBittorrent in that VPN container already uses 8080, see
**Port clash** under "Things to know" below.

```bash
# 1. the VPN container first (Gluetun with WireGuard; see the Gluetun wiki for your provider)
docker run -d --name gluetun --restart unless-stopped \
  --cap-add NET_ADMIN --device /dev/net/tun \
  -e VPN_SERVICE_PROVIDER=mullvad -e VPN_TYPE=wireguard \
  -e WIREGUARD_PRIVATE_KEY=... -e WIREGUARD_ADDRESSES=10.64.0.2/32 \
  -p 8686:8080 \
  qmcgaw/gluetun

# 2. Audiobind inside its network: NO -p here
docker run -d --name audiobind --restart unless-stopped \
  --network container:gluetun \
  -e TRACKER_URL=... -e TRACKER_SESSION=... -e QBIT_USER=admin -e QBIT_PASS=... \
  -e ALLOWED_HOSTS=localhost,127.0.0.1,192.168.1.10 \
  -v /path/to/audiobooks:/library:rw -v /path/to/audiobooks-fixed:/output \
  -v /path/to/appdata/audiobind:/config \
  ghcr.io/stinger303/audiobind:latest
```

Add your server's address (the one in `-p`, e.g. `192.168.1.10`) to `ALLOWED_HOSTS`, as usual.

The same pattern works with any VPN container that gives you a tunnel inside a container:
`linuxserver/wireguard`, `wg-easy`, `tailscale` (as a sidecar, with an exit node set),
`openvpn-client`, and Gluetun itself. Swap the container name in `--network container:<name>`
and publish the port on *that* container.

Things to know:

- **qBittorrent in the same namespace.** If qBittorrent also runs in the VPN container's
  network, it is reached at `127.0.0.1`, so set `QBIT_URL=http://127.0.0.1:<its port>` (use
  qBittorrent's own WebUI port). Its LAN address will time out, because the VPN container's
  firewall blocks it. In every other setup, `QBIT_URL` is the address you open qBittorrent's
  WebUI with, for example `http://192.168.1.10:8080`.
- **Port clash.** If another app in the VPN container (often qBittorrent) already uses 8080, add
  `WEB_PORT=8686` to Audiobind and publish `-p 8686:8686` on the VPN container. Audiobind's WebUI
  link on the Docker tab then stops working; open `http://<server IP>:8686`.
- **Start order matters.** The VPN container must be running before Audiobind starts, and
  Audiobind must be recreated if the VPN container is recreated (a container attached by name
  keeps pointing at the old network). In Compose use `depends_on: [gluetun]`; on Unraid put the
  VPN container above Audiobind in the autostart order (drag to reorder on the Docker tab) and
  give it a short wait.
- **Verify it.** Easiest: Settings > Watcher > **Check IP**. From a terminal (the image has no `wget`
  or `curl`, so use Python):

  ```bash
  docker exec audiobind python3 -c "import urllib.request;print(urllib.request.urlopen('https://ipinfo.io/ip').read().decode())"
  ```

  It must print the VPN's exit address, **not** your home IP. If it prints your home IP, stop
  and fix the setup before you set `TRACKER_SESSION`.

### 2. An HTTP proxy (`TRACKER_PROXY`)

If your VPN container offers an HTTP proxy (Gluetun: `HTTPPROXY=on`, port 8888), or you have
any HTTP CONNECT proxy, point Audiobind at it. The web UI stays on your LAN as it is today.

```bash
# on the VPN container: -e HTTPPROXY=on -p 8888:8888   (publish 8888 so Audiobind can reach it)
docker run -d --name audiobind ... -p 8686:8080 \
  -e TRACKER_PROXY=http://<server IP>:8888 \
  ghcr.io/stinger303/audiobind:latest
```

Use the server's IP address (for example `http://192.168.1.10:8888`). A container name like
`gluetun` only works when both containers are on the same custom Docker network; on Unraid's
default bridge network, use the server's IP.

`TRACKER_PROXY` takes `http://host:port` or `https://host:port`; a value that is not one of those
stops Audiobind from starting, with a message naming `TRACKER_PROXY`. On Unraid: Docker tab →
Audiobind → Edit → Show more settings → "Tracker proxy" → Apply (restarts the container). Every tracker search and download
goes through it, as do the address probe and allowed-IP updater. Environment bypass rules
(`NO_PROXY` and `no_proxy`) do not apply. It is **fail-closed**: if the proxy is down or refuses, the request fails and
the watcher backs off. Audiobind never retries without the proxy and never falls back to a
direct connection.

**SOCKS5 is not supported.** Audiobind uses only the Python standard library, which has no SOCKS
client. Most VPN containers offer an HTTP proxy too, but the namespace approach above is
preferred: it covers DNS and has no "proxy forgot to be used" failure mode.

### 3. Arm the tripwire (`TRACKER_HOME_IP`, `TRACKER_EXPECTED_EGRESS_IP`)

There are two checks, and you can use either or both:

- **"Never my home IP"** (a denylist, `TRACKER_HOME_IP`): refuses to run when the tracker would see your home address.
- **"Only this IP"** (an allowlist, `TRACKER_EXPECTED_EGRESS_IP`): refuses to run unless the tracker would see exactly the address you name, normally your VPN's exit IP.

The allowlist is the stronger one: the denylist only catches the one address you listed, while the allowlist also catches a VPN that reconnected on a different exit address, a proxy that changed, or any other surprise. A tracker session is often tied to one IP, so pinning the address turns a silent session break into a loud refusal. The allowlist can be set as the environment variable or in **Settings > Watcher** ("Only reach the tracker from one IP"); the setting takes effect on the next cycle, with no restart, and leaving it empty skips the check.

Each cycle and tracker test uses the same saved route for the address check and tracker requests.
If the routing settings change during the check, start a new cycle or test to verify the new route.

Both are optional. With neither set, Audiobind makes no lookup at all. If both are set, a home-IP match is reported with the home reason first; any other address that is not the expected one is reported as "the tracker would see X, but this installation only allows Y".

To arm the denylist, set `TRACKER_HOME_IP` to your home connection's public IP address (what your ISP gave you;
search "what is my IP" from a device on your LAN). On Unraid: Docker tab → Audiobind → Edit →
Show more settings → "Home IP (guard)" → Apply (restarts the container):

```bash
-e TRACKER_HOME_IP=203.0.113.7
```

At the start of every watcher cycle, before anything is sent to the tracker, Audiobind asks
`ipinfo.io` (and `api.ipify.org` as a backup) what public address it is connecting from, going
through `TRACKER_PROXY` if you set one. That is one small HTTPS request per cycle, with no cookie
and nothing about you in it.

- Same as your home IP, or (when `TRACKER_EXPECTED_EGRESS_IP` is set) not the expected address: the cycle is **refused**, nothing is sent to the tracker, and Settings >
  Watcher says so in red.
- Different from the home IP, and equal to the expected one when that is set (the VPN's address): the cycle runs and the log says `tracker egress: <ip>`.
- Cannot be checked (both lookups fail): treated like a refusal. It **fails closed**, because
  "I could not tell" is not "it is safe".

It is the belt-and-braces check for the day a container gets recreated without the VPN, or an
update drops a setting. Settings > Watcher shows what the tracker sees, when it was last checked, and
whether the guard is armed. The same values are in `GET /api/watcher` (`egress_ip`,
`egress_checked_at`, `egress_guard`, `egress_reason`, `egress_home_ip`, `egress_expected`).

### When the egress IP drifts (`IP_UPDATER`)

A VPN that reconnects on a new exit address trips the allowlist, and the wishlist stops until the
tracker account and `TRACKER_EXPECTED_EGRESS_IP` both name the new address. `IP_UPDATER` (default
`off`) helps you notice and catch up. Choose it on Settings > Watcher > **Allowed-IP updater**
(a value saved there wins over the container's `IP_UPDATER`). It acts **after** the guard and never changes its verdict:
a drifted cycle is still refused.

- `notify`: when the guard sees a new address, the log says so once (WARNING, `allowed-IP updater:`),
  and Settings > Watcher shows **Allowed-IP updater**, **Allowed IP** (the pin, whether it is in step,
  and why) and **Last updated** (when, old -> new).
- **Use the current IP** (only while `IP_UPDATER` is not `off`). First change the allowed IP on the
  tracker's website by hand, then press this. Audiobind checks the egress IP again and sets "Only
  reach the tracker from one IP" to that address. It refuses when the check fails, when the address
  is `TRACKER_HOME_IP`, when nothing has drifted or no IP is pinned, and when the last change was under
  an hour ago. The change is logged at INFO (`old -> new` and the reason). Scripted:
  `curl -X POST -H "$AUTH" -H 'Content-Type: application/json' -d '{"action":"use_current_ip"}' localhost:8080/api/watcher`.
  With a MyAnonamouse session, the button sets the dynamic seedbox IP on MAM, checks that MAM now
  sees it, and only then re-pins ([details](ip-updater.md)).
- `auto`: on MyAnonamouse, with "Allow session to set dynamic seedbox IP" enabled for the session,
  Audiobind sets the new IP on MAM (`dynamicSeedbox.php`). It then confirms it with `jsonIp.php`,
  re-pins, and logs `old -> new` at INFO. This happens at most once an hour, never from the home IP,
  and only with `TRACKER_HOME_IP` set. On any other tracker, or without a session, `auto` behaves like
  `notify` and says so ([details](ip-updater.md)).

With `notify` or `auto`, `GET /api/watcher` also carries `ip_updater` (`mode`, `can_write`,
`decision`, `reason`, `last_updated_at`, `last_old`, `last_new`, `last_result`). With `off`, the key is absent.

The watcher records a handoff before requesting the torrent and saves its info hash and
destination before adding it to the download client. After an interruption, the watcher
checks the saved hash in that client on startup or before its next cycle. A confirmed torrent resumes as
downloading. An uncertain handoff shows an error for owner review before using Retry,
since another tracker request could consume a second credit. Uncertain means the credit download
was interrupted, or failed after the request left Audiobind (a timeout, an error answer, a body that
is not a torrent), or the download client refused the add and could not say whether it has the torrent.
The credit it asked for is counted as spent in the wedge ledger, and auto-retry (below) never takes
such a row: only Retry or re-queue puts it back. The same hold applies when the credit download
succeeded and the download client then definitely refused the torrent: the credit is spent, so the row
waits for Retry. A credit download refused before any request was sent, and a failed download or
refused add that asked for no credit, spend nothing and stay eligible for auto-retry.

### Auto-retry

A row parked as **not found** or **error** is not looked at again until someone presses Retry, so a new
search strategy, a corrected author or a fresh torrent on the tracker could never reach it. Each cycle, before
it reads the rows to search, the watcher puts a parked row whose last check is older than `AUTO_RETRY_S`
(24 hours, fixed in `watcher.py`, not a setting) back to **wanted** with 0 misses and the note
`auto-retry (checked again after 24h)`. At most `AUTO_RETRY_MAX` (5) rows move per cycle, the longest-parked
first, and the rest wait for the next cycle; the cycle line counts them (`auto-retried`) and each row gets one
INFO log line. A dry run changes nothing and reports `would auto-retry N`. A row that changed since the
watcher read it, or that is downloading, downloaded or in the library, is never touched, and neither is
an error row an uncertain tracker handoff parked for owner review (above).

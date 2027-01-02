# Audiobind: configuration

[← Back to the README](../README.md)

## Configuration

The true/false variables (`DRY_RUN`, `WATCH_DRY_RUN`, `WEB_ENABLED`, `TRUSTED_PROXY`, `TRACKER_VIP`)
take `true` or `false`, or `1`/`0`, `yes`/`no`, `on`/`off`, in any case. Empty means the default.
Any other value, such as `DRY_RUN=treu`, stops the start with an error that names the variable. A
typo is never read as `false`.

| Variable | Default | Description |
|---|---|---|
| `LIBRARY_ROOT` | `/library` | Source library (writable so Delete can fully remove a book). Startup refuses a path that is missing, is not a directory, or that the container user cannot list. A scan whose root becomes unlistable later fails with the path in the log instead of reporting an empty library, and each subfolder it cannot list is logged as a warning |
| `OUTPUT_ROOT` | `/output` | Where finished books go. Must be a separate folder from `LIBRARY_ROOT`, and neither one may sit inside the other (symlinks are followed); startup refuses either layout so a scan never picks up published books as new sources |
| `OUTPUT_FALLBACK_ROOTS` | *(empty)* | Comma-separated output folders this install **no longer writes to**, for books published there before. See [Older output folders](#older-output-folders) |
| `STATE_DIR` | `/config` | SQLite manifest + `audit.csv`. The manifest (`audiobind.db` and its `-wal`/`-shm`) holds the saved tracker session, client passwords and API tokens, so it is kept owner-only (0600) whatever `UMASK` says |
| `BACKUP_ENABLED` | `on` | Set to `off` to stop daily state snapshots. Manual snapshots remain available. |
| `TRASH_RETENTION_DAYS` | `7` | Days to keep newly deleted files (0–90). **Settings → Trash** overrides this value. Zero makes new deletes permanent. |
| `TRASH_DIR` | `<STATE_DIR>/trash` | Persistent, writable directory for deleted audio. Paths inside the source or output library fall back to the default. Allow enough space for both copies of each book. Moving across mounts requires a copy before removal. |
| `BACKUP_KEEP` | `7` | Keep the newest 1–30 snapshots in `STATE_DIR/backups`. Older copies are removed only after a new copy passes verification. |
| `LOG_FILE` | `<STATE_DIR>/audiobind.log` | Rotating log file (5 MB x 3 backups) written alongside stdout, so it survives a container recreate. Set to an empty string to turn the file log off. An unwritable path logs one warning and carries on with stdout only |
| `AUTO_CONVERT` | `high` | `high`, `medium` or `off`, in any case. Any other value (`of`, `none`) is a startup error naming the variable, never a quiet fallback to `high` |
| `SCAN_INTERVAL_MIN` | `30` | Poll interval |
| `OUTPUT_FORMAT` | `M4B` | `M4B`, `MP3` or `M4B + MP3`: what each book is published as (also in Settings). See [Output format](#output-format) |
| `AUDIO_BITRATE` | `128k` | Minimum AAC bitrate. A source that is already richer keeps its own bitrate (256k mp3 stays 256k); everything is capped at 320k |
| `AUDIO_CHANNELS` | `2` | 1 = mono, 2 = stereo. A cap for an AAC `.m4b`/`.m4a`: one with this many channels or fewer is copied without re-encoding and keeps its own layout (a mono book stays mono at `2`); one with more is re-encoded and downmixed, and the book's notes say why. A book that is re-encoded for any reason (mp3, a multi-file merge, the mp3 output, a rate above `SAMPLE_RATE`) is written with the lower of its own channel count and this one: a mono book stays mono, a stereo one is downmixed only when this is `1`. For several files the source's figure is the lowest any file has, so no part is ever upmixed. Mono halves the file size |
| `SAMPLE_RATE` | `44100` | Output sample rate, a cap in the same way: an AAC `.m4b`/`.m4a` at or below it is copied and keeps its own rate (a 22050 Hz book stays 22050 Hz); one above it is re-encoded and resampled down. A book that is re-encoded for any reason is written at the lower of its own rate and this one (the lowest of any file for several files), never resampled up; a rate the encoder cannot write (such as 37800 Hz) steps down to the next one it can. A source whose rate or channel count ffprobe does not report is re-encoded at this cap. An AAC source whose channel count or rate ffprobe does not report is re-encoded, not copied |
| `NICE` | `10` | ffmpeg CPU priority |
| `MANUAL_WORKERS` | `2` | Manual actions (Check match, Convert, Choose the exact Audible edition, Replace and convert) allowed at once; more wait their turn on a first-come, first-served waiting list (100 books by default). The startup default only: a value saved on the Settings page wins |
| `MAX_RUNTIME_DELTA` | `0.15` | Hold when runtime differs by more than this fraction. 15% because a US/UK edition pair of the same book commonly differs by 16–21%: at 25% the wrong edition converted silently. Must be a finite number above 0 and at most 1.0; anything else (`inf`, `nan`, `0`, `1.5`, text) is not used: the default 0.15 applies and the startup log says so |
| `REGION` | `us` | Audible store in Settings: United States (`us`), United Kingdom (`uk`), Canada (`ca`), Australia (`au`) or Germany (`de`). Matching, Discover, series and cover searches use that store's catalogue, the same store Audnex metadata comes from |
| `DRY_RUN` | `false` | Decide and log, write nothing. `true` always starts dry; the UI switch can turn it off afterwards |
| `WATCH_DRY_RUN` | `false` | The [watcher's](acquisition.md#the-wishlist-watcher-private-tracker) own dry run, separate from `DRY_RUN`: search the tracker and note what it would download, never download. `true` always starts the watcher dry; **Preview tracker downloads** in Settings > Watcher can turn it off afterwards |
| `WEB_ENABLED` | `true` | Status page |
| `WEB_PORT` | `8080` | Status page port |
| `ALLOWED_HOSTS` | unset | Comma-separated host names / IPs the web UI answers to (ports are ignored). **Unset** (the default), it answers to this machine and to literal private LAN IPs (`127/8`, `10/8`, `172.16/12`, `192.168/16`, `169.254/16`, `100.64/10`, `::1`, `fc00::/7`, `fe80::/10`) but not to hostnames or public IPs. **Set**, it answers to exactly the names you list, e.g. `192.168.1.10,tower,tower.local`, and any other `Host` gets a 403; nothing is implicit, so keep `localhost,127.0.0.1` in the list for scripts on the server itself. This blocks DNS-rebinding attacks from websites you visit (a literal IP cannot be rebound) |
| `TRUSTED_PROXY` | `false` | `true` only behind your own reverse proxy: `X-Forwarded-Host` / `-For` / `-Proto` are then believed, **but only from the peers listed in `TRUSTED_PROXY_IPS`** (since 0.19.0-dev5 `TRUSTED_PROXY=true` alone trusts nobody). `X-Forwarded-Host` is checked against `ALLOWED_HOSTS` instead of `Host`; `X-Forwarded-Proto: https` adds `Secure` to the session cookie |
| `TRUSTED_PROXY_IPS` | *(empty)* | Comma-separated IPs / CIDRs of your reverse proxy, e.g. `172.18.0.0/16`. Forwarded headers from any other peer are ignored, and the log says so once per peer address (behind an untrusted proxy every client shares the proxy's sign-in lockout). **Migrating:** if you set `TRUSTED_PROXY=true` before, add this too or the proxy's headers stop being honoured |
| `MAX_CONNECTIONS` | `64` | Concurrent web connections served at once; more get a `503` and are closed. Request headers must arrive within 10 s. The UI speaks HTTP/1.1 keep-alive, so a browser tab holds up to six connections and reuses them; one left idle for 10 s is closed and its slot comes back |
| `ALLOW_ROOT` | *(unset)* | The entrypoint refuses `PUID=0` / `PGID=0` unless this is `1` |
| `AUTH_TOKEN` | *(unset)* | **Deprecated - use the account instead (see [Signing in](install.md#signing-in)).** A shared password for the web UI and API. It only applies while no account exists: you sign in with any username and the token as the password (session cookie, 7 days, `HttpOnly`, `SameSite=Strict`), and scripts send `Authorization: Bearer <token>` to `/api/...` (deprecated like the token itself: once an account exists, use an [API credential](install.md#api-credentials)). Five failed sign-ins from one IP lock it out for 10 minutes. While it is set, the first-run setup page is skipped. Once an account exists, the token no longer signs in |
| `NOTIFY_URL` | | Optional webhook for a per-scan summary |
| `INGEST_DIR` | *(unset)* | **Sets the watch folder**: the folder Audiobind watches for finished downloads and converts like library books (`/ingest` when mounted at the template's "Ingest path"). It is only read, never written. Unset = no watch folder. It must not overlap the library or output folder |
| `TRACKER_*` | *(unset)* | **The [wishlist watcher's](acquisition.md#the-wishlist-watcher-private-tracker) settings** - the site's URL, paths and cookie, the proxy, the egress guard. All are listed with their defaults in that section. Unset = the watcher is off: no thread, no network |
| `ABT_ENABLED` | `false` | Show the second source in Settings > Watcher. Saved settings override these environment defaults. |
| `ABT_URL` | `https://usefultrash.net` | HTTP(S) origin only, with an optional port. Changing the origin withholds the saved key. |
| `ABT_APIKEY` | *(unset)* | Secret torrent pass for this account. Leave the field blank to keep it, or use Clear to remove it. |
| `ABT_DOWNLOAD_PATH` | `/download.php` | Reserved download template. It accepts `{id}` and `{apikey}` and adds no parameters. Never put a literal key in this visible field. |
| `IP_UPDATER` | `off` | The [allowed-IP updater](acquisition.md#when-the-egress-ip-drifts-ip_updater): `off`, `notify` or `auto`. **Settable on the page:** Settings > Watcher > Allowed-IP updater; a value saved there wins, and this variable is still honoured as the default until you do (Reset to container value goes back to it). `off` is the behaviour before it existed: no extra request, no extra log line; the page shows only the select and a line saying the updater is off. `notify` logs a drift away from `TRACKER_EXPECTED_EGRESS_IP` once per new address, shows it on Settings > Watcher and offers **Use the current IP**. `notify` is read-only: it never calls the update endpoint. `auto` on MyAnonamouse sets the session's dynamic seedbox IP (`dynamicSeedbox.php`), confirms it with `jsonIp.php`, then re-pins. It needs "Allow session to set dynamic seedbox IP" enabled for the session and `TRACKER_HOME_IP` set, and changes the IP at most once an hour. On other trackers, or without a session, `auto` acts like `notify` ([details](ip-updater.md)). Any other value here is a startup error; the page only offers the three |
| `WATCH_INTERVAL_MIN` | `60` | Minutes between watcher cycles (10-1440) |
| `WATCH_MAX_PER_CYCLE` | `5` | Wishlist books one watcher cycle searches at most (1-20) |
| `WATCH_MAX_INCOMPLETE` | `10` | A cycle adds no torrent while this many in `QBIT_CATEGORY` are still below 99.9 % (`0` = no limit) |
| `QBIT_URL` | *(unset)* | The address you open qBittorrent's WebUI with, e.g. `http://192.168.1.10:8080`. Only if Audiobind shares a VPN container's network with qBittorrent: `http://127.0.0.1:<its port>` |
| `QBIT_CATEGORY` | `audiobooks` | The qBittorrent category torrents are added to; its save path is your watch folder |
| `QBIT_USER` / `QBIT_PASS` | *(unset)* | qBittorrent WebUI login. Without them the watcher stays disabled (a warning in the log and on Settings) |
| `DOWNLOAD_CLIENT` | `qbittorrent` | Which client the watcher hands torrents to: `qbittorrent`, `deluge`, `transmission` or `rtorrent`. The default is exactly the behaviour before this setting existed; any other value is a startup error. `QBIT_CATEGORY` is used by every client (Deluge: Label-plugin label, lower-cased; Transmission: label; rTorrent: `custom1`, the ruTorrent label). See [Download clients](#download-clients) |
| `DELUGE_URL` / `DELUGE_PASS` | *(unset)* | Deluge web UI, e.g. `http://deluge:8112`, and its password (the web UI has no user name). Read only when `DOWNLOAD_CLIENT=deluge`; both are needed |
| `TRANSMISSION_URL` | *(unset)* | Transmission RPC, e.g. `http://transmission:9091/transmission/rpc` (a bare `http://host:9091` gets that path added). Read only when `DOWNLOAD_CLIENT=transmission` |
| `TRANSMISSION_USER` / `TRANSMISSION_PASS` | *(unset)* | Optional RPC login, only if Transmission asks for one |
| `RTORRENT_URL` | *(unset)* | `scgi://host:port` (rTorrent's `network.scgi.open_port`) or `http(s)://host/RPC2` (an XML-RPC mount behind a web server). Read only when `DOWNLOAD_CLIENT=rtorrent` |
| `RTORRENT_USER` / `RTORRENT_PASS` | *(unset)* | Optional basic-auth login for an `http(s)` `/RPC2` mount. SCGI has none |
| `HARDCOVER_EVIDENCE` | `off` | [Hardcover evidence](#hardcover-evidence-settings--library): `on` or `off`. **Settable on the page:** Settings > Library > Hardcover evidence. Needs `HARDCOVER_TOKEN` too; either missing = off. Off is exactly the behaviour before it existed: no request, no cache file, no extra line in any panel. Any other value is a startup error |
| `HARDCOVER_TOKEN` | *(unset)* | Your [Hardcover](https://hardcover.app) API token (hardcover.app > Settings > Hardcover API; a leading `Bearer ` is dropped). A secret: settable on Settings > Library, never shown again once saved, never in a page, a JSON answer or a log |
| `INDEX_ENABLED` | `off` | [Enhanced matching](#enhanced-matching-settings--library): `on` or `off`. **Settable on the page:** Settings > Library > Enhanced matching. Off is exactly the behaviour before it existed: nothing is downloaded, no file or folder is created, no line in any panel. Any other value is a startup error |
| `INDEX_URL` | *(blank)* | Where the index comes from. Blank = the index's own releases list on GitHub (Kodestar/audiosilo-meta). A releases-list address, or the address of a `meta.sqlite.gz` itself (its checksum is read from the same address plus `.sha256`); `https://` only (a saved `http://` address makes every refresh fail), no login in it. Prereleases and drafts in a releases list are skipped. The checksum comes from the same release as the asset, so it guards against a broken download, not against whoever controls that release |
| `INDEX_MAX_AGE_DAYS` | `1` | How often to look for a newer index, 1-30 days (a number outside it is pulled back in and the save says so). Never while a book is converting or the manual queue is not empty |
| `PUID` / `PGID` | `99` / `100` | Ownership of written files |

At startup Audiobind checks that the library root exists and resolves to a different directory from
the output root before creating its directories. It checks output writability by exclusively creating
a randomly named temporary file in the output directory, writing to it and removing it.

## Hardcover evidence (Settings > Library)

Hardcover is a community book database. With `HARDCOVER_EVIDENCE=on` and a token, each book, once it
is matched against the Audible catalogue and graded, is looked up there - by ASIN first (an edition
that lists it), then by title + author - and the book's detail panel gets one line: what Hardcover
lists for the series, the position in it and the year, and whether that **agrees** or **disagrees**
with the catalogue.

It is **evidence only.** It never changes a score, a margin, a grade, or whether a book converts or
is held; it is asked after all of those are decided. When the two sources disagree, the line says
so and the catalogue still decides - look at the book yourself.

What it can and cannot say:

* **Series and position** are its strength, and the useful cross-check.
* **Year:** for an ASIN hit it is the edition's own year. For a title hit it is the book's *first*
  publication year, which is legitimately earlier than an audiobook's release, so an earlier year is
  not called a disagreement; only a first publication *after* the audiobook is.
* **Runtime and narrator:** Hardcover's audiobook editions sometimes carry a length and narrators,
  but coverage is thin and community-entered. They are not compared.

Answers are cached in `STATE_DIR/hardcover-cache.json` (found: 14 days, not found: 2 days); a failed
lookup (bad token, rate limited, unreachable) is never cached, shows as "Hardcover could not be
asked" in the panel and is retried on the next scan. Requests are spaced 1.1 s apart (Hardcover asks
API clients to stay under 60 a minute). **Save and test** saves what you typed, then makes one
request with the token; it works even while the toggle is off.

Hardcover and Audiobookshelf requests carry a token, so they never use a proxy from the environment
(`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`): they always connect directly, and a redirect to another
host, scheme or port is refused instead of followed.

## Enhanced matching (Settings > Library)

A local copy of a community recording index (CC0, rebuilt daily). **Evidence only:** for a book the
ordinary match could not settle with confidence, the book's **Match** tab gets one line naming the index's
best candidate, its length and narrator(s), marked *unverified*. It never changes a grade, a confidence,
what converts, a note, an output path or the queue, and it is never asked about a book that is already
publishing at HIGH or one you pinned.

* **Off by default.** While off, nothing is downloaded and no file or folder is created.
* **Size.** About 570 MB to download and 2.2 GB on disk in `STATE_DIR/index/`, plus one previous compressed
  copy (about 570 MB) kept for rollback. A download above 2 GB is refused.
* **When.** At most once per **Check for a newer index every** (default 1 day), between scans, and never while
  a book is converting or the manual queue is not empty. **Update index now** does one refresh on demand
  under the same rules and shows its progress (downloading, unpacking, installing) and its outcome
  (downloaded N MB, already current, or failed with the reason).
* **Safe to fail.** The download is verified against its published sha256 before anything else; a mismatch
  keeps the old copy. A missing, damaged or wrong-version file means no candidates and one log line; the
  next update fetches a damaged file again even when its release is still the newest, and keeps the rollback
  copy as it was.
  Installing (and rolling back) is journaled in `index/install.json`: if the container stops part-way, the
  next update or rollback finishes the installation first, so the live file, the rollback copy and the
  checksums recorded for them always describe the same releases.

## Download clients

The wishlist watcher hands each torrent it fetches to one download client. qBittorrent is the
default and nothing changes for it. To use another, set `DOWNLOAD_CLIENT` and that client's
settings in the container, or choose it under **Settings > Watcher > Download client**. That
section shows the chosen client's fields, its label, and a **Save and test** button, which saves
what you typed, logs in, asks for the version and logs out. A value saved on the page wins over the
container's. The passwords are never shown again once saved.

Each password is tied to the address it was saved with (scheme, host, port and path; `scgi://host:port`
for rTorrent). Change a client's address without typing its password again and the saved password is
**not sent** to the new address: the field reads "not set" and the test says to type the password again.
Moving back to the original address uses it again. The setup guide's own loopback retry
(`127.0.0.1:<same port>`) keeps the password, because Audiobind chose that address itself.

| Client | Address | Needs |
|---|---|---|
| qBittorrent | `QBIT_URL` | `QBIT_USER`, `QBIT_PASS`; the category's save path is the watch folder |
| Deluge 2.x | `DELUGE_URL` (web UI) | `DELUGE_PASS`; the **Label** plugin enabled (the test refuses without it); the label's move-completed folder (or download location) is the watch folder |
| Transmission 3.0+ | `TRANSMISSION_URL` (RPC) | Login only if set in Transmission; this host in its RPC whitelist. Transmission does not move a download by label, so its download folder must be the watch folder |
| rTorrent 0.9 | `RTORRENT_URL` (`scgi://` or `http(s)://.../RPC2`) | Nothing for SCGI, which has **no authentication**: expose that port only to trusted containers |

Every client behaves the same way for the watcher. The login comes before any tracker download, so
a client that is down never costs a freeleech credit. A duplicate or invalid torrent is a refusal,
and that row shows the error. A client that cannot be reached leaves the cycle with "... is not
available", never with a crash. The Deluge, Transmission and rTorrent adapters are tested against
simulated clients only, not real ones. Run **Save and test** before you rely on one.

The Library settings show a short explanation next to each control. Open **Match tiers and
player compatibility** below the controls for more about automatic matching and chapter support.

## Output format

Every book is one file. By default that is an `.m4b`. Set `OUTPUT_FORMAT` (or Settings > Output
format) to `MP3` for one `.mp3` per book with the chapters, tags and cover embedded, or to
`M4B + MP3` writes one M4B and one MP3 into the same folder (the M4B is the archival copy and the main
file). A book is published only after every file has been verified; if the second encode of
`M4B + MP3` fails, nothing is published and the book is retried.

Player note: MP3 chapter marks are ID3 CHAP frames. ffprobe-based players (Audiobookshelf,
Plex) read them; Apple's Music/iTunes does not, so use the m4b there.

### Older output folders

`OUTPUT_FALLBACK_ROOTS` names the folders books were published to before `OUTPUT_ROOT` pointed where
it does now, for example after moving the library to another share. Books recorded before Audiobind
stored each book's output folder are looked for there (see
[Library and cover reports](using.md#library-and-cover-reports-command-line)), so a book that is still in its
old folder is found there and listed under **Older output folder** in `audiobind library drift` instead of as
missing.

- Format: comma-separated absolute paths, tried in the order given; blank entries are ignored, e.g.
  `OUTPUT_FALLBACK_ROOTS=/old-output,/archive/audiobooks`.
- Each entry must be a path **the container can see**: mount the old share into the container
  (read-only is enough) and list the container path, not the host path. A folder on the host that is
  not mounted cannot be found.
- An entry that does not exist, is not a directory, is not absolute or cannot be read is not used, and
  the startup log has one line naming it and why. Audiobind still starts.
- Only the book's own stored path is checked under each folder: nothing is listed, searched or walked,
  and no folder that is not configured is ever looked in or recorded. A file found under two of these
  folders, or under a folder that cannot be read, leaves the book as a missing output. A path that
  could not be read is counted in one log line per scan.
- Empty (the default) turns adoption from older folders off. A book whose file is under today's
  `OUTPUT_ROOT` still has that folder recorded.
- No file is moved, renamed or deleted; only the folder a book was found in is recorded.

## Folder layout

Books are filed under `OUTPUT_ROOT` the way Audiobookshelf expects:

| Book | Folder |
|---|---|
| standalone | `Author/Title/Title.m4b` |
| in a series, with a sequence | `Author/Series/3 - Title/Title.m4b` |
| in a series, no sequence | `Author/Series/Title/Title.m4b` |
| several authors | `Terry Pratchett & Neil Gaiman/Good Omens/Good Omens.m4b` |

Every author is in the folder name, joined with ` & `; a book with none is filed under
`Unknown`. The sequence is used as the catalog (or your override) gives it - `1`, `12`, `2.5` -
with no zero padding. Narrator, ASIN, series and sequence are all in the file's tags, so the
folder names carry no `{narrator}` braces or `[ASIN]` brackets. Characters that cannot be in a
file name are replaced, and nothing in the metadata can place a file outside `OUTPUT_ROOT`.

### Match Audiobookshelf layout (Settings > Library)

Books converted before 0.19.0-dev14 keep their old folders (for example `Author/Series/03 - Title/`,
only the first author, or a series book without a sequence filed as `Author/Title/`). New
conversions never move them. **Settings > Library > Match Audiobookshelf layout** moves them on
request:

- **Preview** lists every move (old -> new) and every book it will leave alone, with the reason.
  Nothing is written.
- **Apply** asks for confirmation, then moves each book's folder (or, when only the file name is
  wrong, renames the file) and points the book's row at the new file.

> This moves and renames folders inside /output. Audiobookshelf may treat a renamed folder as a
> new book and lose its listening progress.

Each target is worked out from the book's own `metadata.json` (title, authors, series and
sequence), so it lands where a fresh conversion would put it; anything missing there comes from
the metadata stored with the book's row. A book is skipped, never overwritten, when its new folder
already exists, the new path would leave `OUTPUT_ROOT` (a symlinked folder is resolved first), its
published file is missing or outside `OUTPUT_ROOT`, another Audiobind book is filed in the same
folder (for a file rename too), or the folder also holds audio that belongs to other books. Folders left empty by a move are removed. A failure on one book is
reported and the run carries on after restoring that book's original paths. The journal records
the intended folder and file moves before touching media. On restart, Audiobind records completed
moves and restores incomplete moves. Cross-filesystem moves finish their copy in a temporary
destination folder before making it visible at the final path. The old folder is removed only when
the copy holds everything in it: if a file arrived in (or changed in) the old folder while it was
being copied, the old folder stays as it is, the copy is removed, the book is reported as not moved
and the log names the folder and the file. A fresh preview offers the move again. The finished journal is saved as
`STATE_DIR/abs-layout-<UTC time>.json` with each move's status and paths for manual undo.
The action needs exclusive access to media writes. A scan only reconciles interrupted moves.

Apply requires the plan identity from Preview. If the library changes before Apply, run a fresh
preview. For scripts, `dry_run` defaults to true. Read `plan_id` from the preview response and
submit it with the confirmation:

```bash
curl -X POST -H "$AUTH" -H 'Content-Type: application/json' -d '{"dry_run":true}' localhost:8080/api/library/abs-layout
curl -X POST -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"dry_run":false,"confirm":true,"plan_id":"<plan_id from Preview>"}' localhost:8080/api/library/abs-layout
```

### Upgrading from a release before 0.19.0-dev14

- **Converted books stay where they are.** Upgrading moves nothing: books converted before
  0.19.0-dev14 keep their old folders until you run **Match Audiobookshelf layout**.
- **Run Match Audiobookshelf layout first** - Preview, then Apply - **before** any **Re-match all…**
  or **Check match** on converted books. Since 0.19.0-dev15 a re-check leaves a converted book whose file
  still exists alone and logs `already converted at <old path> - run Match Audiobookshelf layout to
  move it`, but **Convert** really does encode the book again into the new layout, leaving
  a second copy and the old folder behind.
- **Audiobookshelf may lose listening progress.** It may treat a renamed or moved folder as a new
  book. Note where you are in books you are listening to, or let Audiobookshelf rescan and check
  before you delete anything there.

qBittorrent WebUI and catalogue requests accept redirects within the original scheme,
host and port. A redirect that changes the origin fails and records the reason in the log.

If the watch folder is missing, Library and Settings name the folder and show the mount steps under
**How to mount this folder**.

The Library settings reset returns conversion, scanning, Audible store and Watcher schedules,
limits and guard to the values from the container environment.

# Audiobind: installation and first run

[← Back to the README](../README.md)

## Installation

### Unraid (Community Applications)

Audiobind is pending publication in Community Applications. Until it is listed:

1. Paste this one line into Unraid's terminal to download the template:
   ```bash
   wget -O /boot/config/plugins/dockerMan/templates-user/audiobind.xml https://raw.githubusercontent.com/stinger303/audiobind/main/templates/audiobind.xml
   ```
2. Click **Docker** > **Add Container** and select **audiobind** from the template dropdown.
3. Fill in the paths for your library, output directory and appdata (the Library path's description explains Read/Write vs Read Only), then click **Apply**.

The template sets `PUID=99 PGID=100`, runs the container hardened (`--read-only --tmpfs /tmp
--cap-drop ALL --cap-add CHOWN --cap-add SETUID --cap-add SETGID
--security-opt no-new-privileges:true`) and publishes the web UI on host port 8686 (the
container listens on 8080; change the host port if another container already uses it). Set
**Allowed hosts** only if you want to restrict the UI to exactly the names you list; unset, it
answers on this machine and on private LAN IPs.

### Docker run

```bash
docker run -d \
  --name audiobind \
  --restart unless-stopped \
  -e PUID=99 \
  -e PGID=100 \
  -e AUDIO_BITRATE=128k \
  -e AUTO_CONVERT=high \
  -e SCAN_INTERVAL_MIN=30 \
  -e REGION=us \
  -e DRY_RUN=false \
  -e ALLOWED_HOSTS=localhost,127.0.0.1,192.168.1.10,tower.local \
  --read-only --tmpfs /tmp \
  --cap-drop ALL --cap-add CHOWN --cap-add SETUID --cap-add SETGID \
  --security-opt no-new-privileges:true \
  -v /path/to/audiobooks:/library:rw \
  -v /path/to/audiobooks-fixed:/output \
  -v /path/to/appdata/audiobind:/config \
  -p 8080:8080 \
  ghcr.io/stinger303/audiobind:latest
```

First time? The [First run](#first-run) checklist below covers the mounts, ALLOWED_HOSTS and the account.

### Docker Compose

```yaml
services:
  audiobind:
    image: ghcr.io/stinger303/audiobind:latest
    restart: unless-stopped
    environment:
      - PUID=99
      - PGID=100
      - AUDIO_BITRATE=128k
      - AUTO_CONVERT=high
      - SCAN_INTERVAL_MIN=30
      - REGION=us
      - DRY_RUN=false
      - ALLOWED_HOSTS=localhost,127.0.0.1,192.168.1.10,tower.local
    read_only: true
    tmpfs:
      - /tmp
    cap_drop: [ALL]
    cap_add: [CHOWN, SETUID, SETGID]
    security_opt:
      - no-new-privileges:true
    volumes:
      - /path/to/audiobooks:/library:rw
      # - /path/to/audiobooks:/library:ro   # safer, but Delete can then no longer remove sources
      - /path/to/audiobooks-fixed:/output
      - /path/to/appdata/audiobind:/config
    ports:
      - "8080:8080"
```

### Hardening

The examples above run the container with a read-only root filesystem (`/tmp` is a
tmpfs; the app itself only writes to `/config`, `/output` and - for Delete -
`/library`), every Linux capability dropped except the three the entrypoint needs
to hand the files to `PUID`/`PGID` (`CHOWN`, `SETUID`, `SETGID`; the app runs
without any), and `no-new-privileges`. Audiobind feeds media from your library to
ffmpeg, and those files may come from anywhere, so these limits keep a malicious
file's reach small. `:latest` is rebuilt every week (no build cache) so it picks up
ffmpeg and base-image security patches. Version tags stay exactly as released: pin
one for reproducible installs and move to the next release for patches.

The image's health check runs `audiobind health` as the app user (`gosu audiobind`), because a root
probe under `--cap-drop=ALL` has lost `DAC_OVERRIDE` and cannot read the `0600` database.

**Library mount: your call.** Mounting `/library` read-only (`:ro`) means Audiobind
can never change or delete your sources, at the cost of Delete no longer removing
the source folder (it still removes the output and forgets the book). Writable
(`:rw`) lets Delete remove sources too.

### Behind a reverse proxy

Only if you put Audiobind behind your own reverse proxy (for TLS, say), set both:

```bash
-e TRUSTED_PROXY=true \
-e TRUSTED_PROXY_IPS=172.18.0.0/16      # the proxy's address(es) as Audiobind sees them
```

`X-Forwarded-Host`, `-For` and `-Proto` are then believed, but **only from the peers listed in
`TRUSTED_PROXY_IPS`** (IPs or CIDRs); a forwarded header from any other peer is ignored. Since
0.19.0-dev5, `TRUSTED_PROXY=true` on its own trusts nobody. **If you already had
`TRUSTED_PROXY=true`, add `TRUSTED_PROXY_IPS` when you upgrade**, or your proxy's headers stop being
honoured (the plain `Host` header is checked against `ALLOWED_HOSTS` instead, and the session cookie
does not get `Secure` over https). Without a proxy, leave both unset. Audiobind is meant for your LAN: do
not expose it to the internet without a reverse proxy and TLS (see [SECURITY.md](../SECURITY.md)).

### First run

A new install needs three mounts and an account before it does anything
useful. Acquisition also needs the tracker settings, but that part is optional. In order:

1. **Mount three folders.** The container runs read-only with `--tmpfs /tmp` and writes
   only to these:

   | Mount      | What it is for                            | Without it                         |
   |------------|-------------------------------------------|------------------------------------|
   | `/library` | Your audiobooks. Mount it read-write.     | Nothing to scan. `:ro` protects the source, but **Delete** can still permanently remove the converted copy from `/output`. |
   | `/output`  | Converted `.m4b`/`.mp3` files land here.  | Nowhere to write a conversion.     |
   | `/config`  | SQLite state DB, the account, `audit.csv`. | Nowhere to keep state or the account. |

2. **`ALLOWED_HOSTS` (optional).** Unset, the UI answers on this machine and on private LAN
   IPs (like `192.168.1.10`), but not on hostnames. Once you set it, only exactly the names
   you list are answered and any other `Host` gets a 403 (that is the host list, not a
   crash), which blocks DNS-rebinding attacks. Ports are ignored. To restrict it, list the
   IP and hostname you browse from, and keep `localhost,127.0.0.1` for scripts on the server:
   `-e ALLOWED_HOSTS=localhost,127.0.0.1,192.168.1.10,tower,tower.local`

3. **Start the container and create the account.** Open the web UI (on Unraid, the container's
   WebUI link, which uses host port 8686 unless you changed it; with `docker run`,
   `http://<host>:8080`). The first
   visit opens the setup page: a username (1-64 characters) and a password (at least 8
   characters, typed twice). There is exactly one account; once it exists the setup page is gone
   for good, and every page and API call needs you signed in. Forgot the password later? See
   [Signing in](#signing-in) (`docker exec -it audiobind audiobind reset-password`).

4. **Wait for the first scan, then review.** The first scan starts as soon as the container
   starts; the Library page shows "Scanning n / m…". After that it scans every
   `SCAN_INTERVAL_MIN` minutes. Review and held books need attention in the sidebar. You decide
   what to convert.

Smoke test: `curl -fsS http://<host>:8080/healthz` should print `ok`. It is the one public
endpoint, so it needs no sign-in.

**Optional: acquisition.** The wishlist watcher needs the `TRACKER_*` settings complete plus
qBittorrent, and stays off unless they are. Without them Audiobind is library-only (scan,
match, convert, file) and everything else works. See
[The wishlist watcher (private tracker)](acquisition.md#the-wishlist-watcher-private-tracker) and
[Bring your own downloader](acquisition.md#bring-your-own-downloader).

See the [CHANGELOG](../CHANGELOG.md) for what changed in each release.

### Signing in

On the first start nobody has an account yet, so the first visit opens a setup page. That page
is open to the first peer that reaches a fresh install: there is no setup code or other check
before the account is created, so whoever gets there first claims it. Create the account before you
expose the UI outside your LAN. Once the account exists the setup page is gone and every page and
API call needs you signed in. (Older versions asked for a one-time setup code from the container
log. That is gone, and an `AUDIOBIND_SETUP_CODE` left in a container's settings is ignored.)

`/healthz` is the one public endpoint, with or without an account: it needs no sign-in, so an
uptime monitor can poll it, and it only ever answers `ok` (200) or `stale` (503; the scan loop has
not checked in for longer than about 2.5 scan intervals plus five minutes). Every other page and
API call needs the account.

* **Browser:** username and password on the sign-in page. A session lasts 7 days
  (`HttpOnly`, `SameSite=Strict` cookie). Tick **Keep me signed in for 30 days** to make that
  browser's session last 30 days instead (it is unticked by default; leave it off on a shared
  computer). Sessions are saved in the state database, so a restart or redeploy does not
  sign you out. Only a hash of each session id is stored. Changing the password or username
  still ends every other session. Five failed sign-ins from one IP lock that IP out
  for 10 minutes. A wrong username and a wrong password get the same answer.
* **Back to where you were:** opening a page while signed out (or after the session ended)
  sends you to `/login?next=<that page>`, and signing in returns you to it, query and all
  (`/settings?tab=watcher`, a filtered library view). Only a page on this server is followed;
  any other `next` (another site, `//host`, the sign-in pages, `/api/`) signs you in to `/`.
* **Remembered username:** after a successful sign-in with **Keep me signed in** ticked, the
  browser keeps a small `ab_user` cookie (30 days, `HttpOnly`, `SameSite=Strict`) that only
  pre-fills the username box; unticked, none is set. It is
  a convenience, never a credential: a request carrying just that cookie is still signed out.
  Signing out keeps it.
* **Scripts:** create an [API credential](#api-credentials) in **Settings → Account** and send it as a
  Bearer token: `curl -H "Authorization: Bearer $AUDIOBIND_API_KEY" localhost:8080/api/state`. Wrong
  credentials count towards the same lockout as wrong passwords.
* **Deprecated: the account password as a Bearer token.** Sending your password
  (`Authorization: Bearer <password>`) still works, with the owner's full powers, but it makes every
  script hold your password and it cannot be revoked on its own. Each time a client uses it Audiobind
  logs a warning (at most one per client address every ten minutes; the password is never in it). Move
  your scripts to an API credential; the password Bearer will be removed in a later release.
* **Spaces:** a new password cannot start or end with a space (or a tab): setup, Settings and
  `reset-password` refuse one that does, and the sign-in page and Bearer both ignore spaces at
  the start and end of what is typed or sent. Spaces inside the password are fine. An older
  password that does start or end with a space keeps working: what you type is tried exactly
  as typed first, then without the outer spaces, on the sign-in page, for Bearer and for the
  current-password check in Settings.
* **Change the password or username** in **Settings → Account**. Both need the current
  password. The browser you change it from stays signed in. Every other browser is
  signed out.
* The password is stored only as a salted PBKDF2-SHA256 hash (600,000 rounds) in the state
  database under `/config`. It is never logged.

**Forgot the password?** There is no reset link, on purpose. Reset it from a shell on the
server instead:

```bash
docker exec -it audiobind audiobind reset-password
```

It asks for a username (Enter keeps the current one) and the new password, typed twice and
hidden. Whatever account existed is replaced, and every browser is signed out. On a fresh
database it creates the account instead. `--username NAME` skips the username question.
Without a terminal (no `-it`) it refuses unless you pass `--username`, so a script can't
wipe your sign-in by accident. In that case the new password is read from the first line of
stdin: `printf '%s\n' "$NEW" | docker exec -i audiobind audiobind reset-password --username me`.

**Upgrading from `AUTH_TOKEN`:** existing installs keep working. While `AUTH_TOKEN` is set
and no account exists, the setup page is skipped. You sign in with any username (for example
`admin`) and the token as the password, and `Bearer <token>` still works for scripts. Create
the account in **Settings → Account** (it asks for the token to confirm) or with
`reset-password`. From then on the account is the only way in: `AUTH_TOKEN` stops working
and you can remove it.

### API credentials

For a script or monitor, make it its own credential instead of giving it your password. In
**Settings → Account → API credentials**, give it a label (what it is for), pick a scope and enter
your current password. The credential, which starts `abk_`, is shown **once**, in a box under the list:
copy it then, because Audiobind keeps only a salted PBKDF2-SHA256 hash of its secret (the same way as
the password) and can never show it again. Lose it and you revoke it and make another.

The list shows each credential's label, scope, when it was created and when it was last used
(updated at most once a minute), and a **Revoke** button. Revoking asks first, and takes effect on the
very next request: nothing is cached and nothing needs a restart. Revoking one never touches the others,
your password or your browser sessions, and changing your password does not revoke credentials. You can
have up to 20.

| Scope | What it can do |
|---|---|
| **read** | every `GET` under `/api/`: the library, state, series, wishlist, watcher status, search |
| **write** | everything `read` does, plus the actions that change the library, the controls (pause, resume, scan, sort, dry run) and the settings, including the wishlist, series and the connection tests (except the Audiobookshelf test, which takes an address from the request and so is the signed-in owner's only) |

Neither scope can change the account, list, make or revoke credentials, read the Settings → Account
panel (`/api/settings-panel?tab=account`: your username and the credential list), or reach anything else the
signed-in owner does: those answer **403** with a JSON `error`, and so does a `read` credential on any
`POST`. A route Audiobind has not classified is refused to credentials too. A wrong or revoked
credential gets **401**. Only the interactive session (and the deprecated password Bearer) is the
owner. A credential only works on `/api/` paths, never on the pages, and a credential can't be
created while you are still on the legacy `AUTH_TOKEN` (create the account first).

## Upgrading

**To 0.19.0-dev14 or later (Audiobookshelf folder layout).** New conversions are filed as
`Author/Series/<seq> - Title/` (all authors in the folder name). Books you already converted
**stay in their old folders** after the upgrade; nothing moves them on its own.

1. Open **Settings > Library > Match Audiobookshelf layout**, click **Preview** and read the list.
2. Click **Apply** to move them. Do this **before** any **Re-match all…** or **Check match** on converted
   books, and before any **Convert** (which encodes the book again into the new layout and
   leaves the old folder behind).
3. Audiobookshelf may treat a renamed folder as a new book and **lose its listening progress**.
   Check your in-progress books after it rescans.

Every move is journaled in `STATE_DIR/abs-layout-<UTC time>.json`; see
[configuration](configuration.md#match-audiobookshelf-layout-settings--library) for the details.

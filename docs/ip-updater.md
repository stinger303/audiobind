# The allowed-IP updater

[← Back to configuration](configuration.md)

Parity feature 3: when the egress IP drifts away from `TRACKER_EXPECTED_EGRESS_IP`, Audiobind can
update the tracker account's allowed (dynamic seedbox) IP itself. This works only on a tracker that
documents the endpoint pair below; the client matches those domains itself, so any other tracker is
unsupported and `auto` behaves like `notify`. It acts only when `IP_UPDATER=auto` is set or you
press **Use the current IP**.

## Prerequisite on the tracker

The session in `TRACKER_SESSION` must have
**Preferences → Security → "Allow session to set dynamic seedbox IP"** turned on. Without it, the
tracker refuses the update, and Audiobind reports `refused` with that hint.

## The two endpoints

Both are plain GETs that carry the session cookie. Neither has a request body.

| call | what Audiobind uses it for |
|---|---|
| `/json/jsonIp.php` | Reads the IP the **tracker itself sees** (`{"ip": "…"}`). Read-only. |
| `/json/dynamicSeedbox.php` | Sets the session's dynamic seedbox IP to the address the request comes from. |

Sources: the reference integrations that use this pair, one keeping a tunnel's address current and
one a search tool. They are only called when `TRACKER_URL` is on a domain the client recognises as
supporting them, so the session cookie never goes to another site. Requests go through
`TRACKER_PROXY` with an explicit proxy map, redirects are never followed, and the transport refuses
every other URL. This is separate from the tracker client: `tracker.py` still automates only search
and download.

## What `observed` is

`ipupdate.decide()` compares an **observed** IP with the pinned one. On a supported tracker with a
session configured, observed is the tracker's own `jsonIp.php` answer. Without one, it is the egress
probe's answer (ipinfo.io / ipify). The probe still runs first, as the egress guard. The tracker is
asked only once the probe-based decision already says "update": the probe answered, the address is
not the home IP, an IP is pinned, and the hourly limit allows it. Credentialed recovery also requires
a configured home IP so Audiobind can rule out the home connection. Every recovery call uses the same
route settings as the probe. If those settings change, recovery stops.

## What each mode does

* `off` (default): nothing new. No extra request, no log line, no page rows.
* `notify`: logs a drift once per new address and shows it on Settings > Watcher. It is
  **read-only**. With a supported session it reads `jsonIp.php` while a drift lasts, but it **never**
  calls `dynamicSeedbox.php`.
* `auto` with a supported session: when the guard has blocked a cycle because of a drift, Audiobind
  1. runs `decide()` on the tracker's answer;
  2. checks the guard again: `TRACKER_HOME_IP` must be set, and neither the probe's answer nor the
     tracker's may be that address;
  3. calls `dynamicSeedbox.php`;
  4. reads `jsonIp.php` again, and counts it as a success **only** if the tracker now sees the
     observed IP;
  5. re-pins `TRACKER_EXPECTED_EGRESS_IP` to that IP, logs `allowed IP old -> new` at INFO, and
     records the time for the hourly limit.

  The cycle that saw the drift still blocks searches and downloads. The log separately says
  whether recovery was attempted and how it ended. The next cycle runs against the new pin.
* `auto` without a session (or on another tracker) behaves like `notify` and says so.

### What `auto` will not do

* Write when the egress probe failed, when the probe or the tracker sees `TRACKER_HOME_IP`, or when
  `TRACKER_HOME_IP` is not set at all.
* Write more than once an hour. A failed attempt is not retried for an hour either.
* Trust `dynamicSeedbox.php`'s own "OK". If `jsonIp.php` disagrees afterwards, or does not answer,
  the attempt is a failure and the pin stays where it was.
* Change the egress guard's verdict, or contact the search or download endpoints.

### Failures

Failures are typed, logged at WARNING and shown in the result row on Settings > Watcher:

* `unavailable`: no answer, or a server error.
* `auth`: the session was rejected (expired or invalid, or a redirect to the login page).
* `refused`: the session may not set the IP (the Security toggle is off, or the last change was too
  recent).
* `error`: anything else, including the verify step disagreeing.

Messages are built from fixed text plus the tracker's short `msg`. The session value is never
included.

## Use the current IP

The button appears while `IP_UPDATER` is not `off`. With a supported session, it runs the same write,
verify and re-pin steps as `auto`, even in `notify` mode, because pressing it is your explicit
go-ahead. Without a session, change the allowed IP on the tracker's website first. The button then
only re-pins Audiobind's own allowlist and sends nothing to the tracker.

## Not verified live

The tracker's exact answer texts (`Invalid session`, `Incorrect session type`, `Last change too
recent`) map to `auth` / `refused`. That mapping comes from how the reference implementations read
them, and it is tested against a mocked transport only. A refusal worded differently falls through
to `error`, which still never counts as success.

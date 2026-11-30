# Known issues and traps

[← Back to the README](../README.md)

Things that have gone wrong here, what caused them, and the rule that stops a repeat. Two kinds of
entry: **fixed**, where the cause is worth keeping so the next change doesn't undo it, and **standing**,
where nothing is broken but the obvious approach will not work.

Read the standing ones before touching the area they name.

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

## A Test button that only says "could not reach"

**Fixed.** The failure message above named no alternative, so the only thing to try was to keep
guessing at addresses. It now names the docker-bridge form and says the LAN is blocked, and the
tile's hint carries a worked example (`http://172.17.0.1:13378`).

**Rule:** when a check can fail for an environmental reason, the message says what to try instead.
"Could not reach" is not a diagnosis.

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

## Re-download: the book leaves Audiobookshelf for a while

**Standing, by design.** Re-download deletes first and queues second, because two audio files in one
folder read to Audiobookshelf as one book with two tracks — worse than a gap. The consequences:

- The published path is deterministic and carries the ASIN, so the fresh copy lands on the same path.
  No duplicate item.
- Between the delete and the new publish there is a window — minutes to hours, since the encoder runs
  one book at a time — where Audiobookshelf has no copy.
- Audiobookshelf keys items by folder path but assigns a **new item ID** when a book is re-added, so
  that book's listening position and history reset. Features that hide the window do not fix this;
  only an in-place file replacement would, and that is a different feature.
- The post-publish scan is what makes the re-add prompt rather than eventual. It is best-effort:
  Audiobookshelf being down logs a line and never fails a conversion.

## Audiobookshelf rewrites `metadata.json` on its own scans

**Standing.** After the first publish, Audiobookshelf can rewrite the `metadata.json` Audiobind
wrote. Treat Audiobookshelf as the metadata owner from that point on. A later publish to the same
folder can also be refused as a collision.

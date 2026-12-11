# FIXES - audit 2026-12-09

Branch `fix/audit-20261209`, base `b0b2ef8`. One commit per finding; nothing pushed, tagged,
merged, bumped, built or deployed. No live instance, live config or library was touched.

| id | status | commit | what changed |
|---|---|---|---|
| F01 | fixed | 29ca152 | `absscan` reads `abs_url`/`abs_token` through `config.setting_effective` (Settings value, else env) in `configured`, `libraries`, `check`, `request_scan`; test saves both via POST /api/settings and asserts the scan calls the saved URL with the saved token |
| F02 | fixed | d25f739 | `State.__init__` pre-creates a missing `audiobind.db` with 0600 (SQLite gives `-wal`/`-shm` the same mode) and tightens an existing 0644 db/-wal/-shm to 0600 on open; `configuration.md` says so |
| F03 | fixed | e73edf9 | `abSettleUnit` reads `body.units` and polls new `GET /api/units?path=<key>` (one row, same `{count, units}` shape); verify-page and the suite run the real `abSettleUnit` in node against the server's JSON |
| F04 | fixed | 791b368 | NAV_SCRIPT `abModalOpen()` (modal shown, or `abHoldReload` set) is checked by `abPlaceLocked()` and `abBusy()`; `abModalConfirm` holds reloads until its own reload |
| F05 | fixed | dc521d5 | delete outcomes followed by a reload are saved as `sessionStorage.abFlash` and re-shown once by NAV_SCRIPT `abShowFlash`; `abToast` keeps >120-char messages up 15 s |
| F06 | fixed | 85a1b24 | `abModalConfirm` reads the trigger and re-download intent before the request, sets `abDeleteBusy` and disables Cancel; `abModalCancel` (Cancel/Escape/backdrop) does nothing while busy |
| F07 | fixed | 1d7b757 | `_handle_abs_test` returns when `_read_json()` is None - no second response, no outbound call |
| F08 | fixed | ca5fc14 | `_setup_code_override` requires 8-64 characters; a shorter value takes the existing invalid path (generated code + log.error, now "8-64"); `install.md` says why |
| F09 | fixed (part) + needs decision | 90be03d | `ab_user` is set only when "Keep me signed in" is ticked. Clearing it on sign-out is **not** done - see Needs decision |
| F10 | fixed | 2e49725 | `absscan.check` uses the saved token only when the typed address is the saved one (case of scheme/host and a trailing slash ignored); otherwise "Enter the token again to test a new address." and nothing is sent |
| F11 | fixed | 4ac5600 | a refused/unreachable re-download queue step keeps the delete outcome and says: open Discover, search for the title, press Add to wishlist on the edition with ASIN <asin>; closes the modal, no reload |
| F12 | fixed | 58291d6 | `watch()` and its 5 s interval are gone; `tick()` (2 s) passes its `/api/state` answer to `abWatchState(d)`, same reload rule |
| F13 | fixed | fb4fd6b | `output_counts` is built from `os.path.normpath`'d `PurePosixPath` parents of the stored strings, and the "another book uses it" lookup uses the same key - no `resolve()` for rows not shown |
| F14 | fixed | cc3d7eb | `abJson(r)`: a non-JSON answer becomes `{ok:false, error}` - "Audiobind is busy - try again in a few seconds." (503) or "Audiobind refused that (HTTP n)."; used by abControl, abUnitAction, set ASIN, set_meta, unlock, delete and re-download; AB_DOWN stays for network failures |
| F15 | fixed | 7273a2b | the `window.confirm` is replaced by the library modal with "Delete book and these files" / "Delete book, keep these files" (new `#ab-modal-keep`) / "Stop - delete nothing"; Cancel, Escape and the backdrop stop and send no second request; `using.md` updated |
| F06 F12 F14 F15 | cleanup | f168195 | wraps 11 test-file lines over 110 columns that 85a1b24, 58291d6, cc3d7eb and 7273a2b added (no behaviour change) |

Every fix has a test that fails on the code before it and passes after (checked by swapping the
pre-fix file back in and running the test module; output kept in the session log). JS fixes are
tested by running the page's own function source in node against stubbed DOM/fetch, as the repo's
existing B9/C2 delete-toast tests do.

## Needs decision

- **F09, sign-out keeps the username cookie.** The finding asks `_handle_logout` to also expire
  `ab_user`. `docs/install.md` ("Signing out keeps it."), the CHANGELOG ("signing out leaves it") and
  `tests/test_sessions_persist.py::test_logout_revokes_session_and_keeps_username_cookie` record
  keeping it as a deliberate choice, so changing it overrides a documented owner decision. Not done.
  If the owner wants it: add `auth.expired_username_cookie()` (`ab_user=; Path=/; Max-Age=0; HttpOnly;
  SameSite=Strict`), send it alongside `expired_cookie()` in `_handle_logout`, and flip that test
  and the two doc lines. What landed (no cookie when "Keep me signed in" is unticked) is the
  conservative half: an owner who ticks the box still gets the documented convenience.
- **F02, `chmod 700 "$STATE_DIR"` in `entrypoint.sh`.** Offered by the finding as an alternative
  or addition. Not done: `/config` also holds `audiobind.log`, `audit.csv`, caches and the ABS layout
  undo journals, and owners on Unraid may read those over SMB as another user. Making the whole
  directory owner-only is a posture change for the owner. The DB files themselves are now 0600.

## Deviations from the suggested fix

- **F03**: the `?path=` lookup was added to the existing `/api/units` route (same response shape)
  rather than a new route, so the client fix (`body.units`) and the cheaper poll are one change.
- **F11**: the finding suggested "Search <ASIN> in Discover". Discover's search (`discover.search`)
  queries the catalog by title and author, not by ASIN, so that instruction may find nothing. The
  message names the title to search, and the ASIN to pick the right edition.
- **F12**: the revision check now runs on every 2 s tick (not every 2nd/3rd). It costs no request,
  and a change is picked up within 2 s instead of 5.
- **F04**: the dead `dialog[open]` test in `abPlaceLocked` was kept (harmless; the finding allowed either).
- **F14**: `abLoadSynopsis` and `abSettleUnit` still use `r.json()`: neither reports a failure as
  AB_DOWN (the synopsis stays blank; the poll ends and reloads).

## Could not verify

- **ruff was not run.** It is not installed in this sandbox (`python3 -m ruff`: "No module named
  ruff"; no binary), and the task forbids adding a dependency. Stand-in, per commit, on an isolated
  copy: `compile()` of every `.py` (invalid-syntax count), and per changed file the count of lines
  over 110 columns, base `b0b2ef8` vs the commit. Those can show no new E501 or syntax errors. They
  cannot show I001/F401/B905/UP findings, so the baseline counts in AGENTS.md were not re-measured.
- **No browser.** Every UI change (F03-F06, F11, F12, F14, F15) was proven in node against the real
  function source with a stubbed DOM, and verify-page `node --check`s every served page. Nothing was
  clicked in a real browser, and focus/Tab behaviour of the new third modal button was not observed.
- **F02 on Tower**: the live DB's current mode was not checked (that would touch the live instance).
  On first start after deploy an existing 0644 DB is tightened only if the container's PUID owns it.
  Otherwise one warning is logged and the mode is left. `docs/inspect-db.py` and the CLI must run as
  the same uid (or root) to keep reading it - not verified on Tower.
- **F08**: an 8-character code the owner chooses can still be weaker than a generated one (e.g.
  `AAAAAAAA`); only length is enforced, as the finding asked.
- **F13**: two stored outputs that differ as text but resolve to the same folder (a symlink in the
  output path) are no longer counted together, so the delete wording could say "will be deleted"
  where it said "another book uses it". The delete handler re-checks ownership under the
  publication lock, so only the wording is affected.
- **matchbench** was not run: no change touches matching, tiering or unit selection.
- **E501 drift between commits.** The pre-commit long-line check skipped files that were still
  untracked, so 85a1b24 (F06) added 1 test line over 110 columns, and 58291d6, cc3d7eb and 7273a2b
  added 10 more in their new test files. Their gate blocks below show it (e.g. `0 -> 1`).
  f168195 wraps all 11, and its gate is the one that shows the branch back to the baseline (no
  E501 added in any file the branch touches).
- One process note: F03 and F14 were each amended once before their gate ran. F03 fixed a
  111-column line; F14 folded in a test-harness fix for `tests/test_fix_c2_delete_truth.py`, which
  was red at the first F14 commit. Only the amended shas above were gated; nothing was pushed.

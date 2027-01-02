"""Status page and controls: watch the daemon, pause it, make it scan now."""

from __future__ import annotations

import errno
import gzip
import hashlib
import ipaddress
import json
import logging
import os
import re
import socket
import sys
import threading
import time
import weakref
import zlib
from collections import Counter
from contextlib import ExitStack
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from . import __version__, absscan, matching
from . import abs_layout, backups, catalog, catalog_index
from . import ingest as ingest_mod
from . import auth as auth_mod
from . import discover as discover_mod
from . import drift, queue_reconcile, rebuildaudit, trash as trash_mod
from .units import BUCKET_SEPARATOR, split_groups, split_slug, split_unit_key
from . import hardcover as hardcover_mod
from . import ipupdate as ipupdate_mod
from . import overrides as overrides_mod
from . import overview as overview_mod
from . import preset as preset_mod
from . import series as series_mod
from . import watcher as watcher_mod
from . import wizard as wizard_mod
from .advice import (
    ATTENTION_STATUSES,
    GROUP_REASONS,
    GROUP_TITLES,
    download_conflict,
    explain,
    group_order,
    narrator_conflict,
    reason_numbers,
    short_reason,
)
from .config import (
    CONFIG,
    DOWNLOAD_CLIENTS,
    GENERAL_SETTING_KEYS,
    INDEX_SETTING_KEYS,
    IP_UPDATER_MODES,
    SECRET_SETTING_KEYS,
    SETTING_KEYS,
    SETTING_MAP,
    URL_SETTING_KEYS,
    WATCHER_REQUIRED,
    WATCHER_TEXT_CHECKS,
    effective_val,
    is_custom,
    normalise_session_paste,
    save_settings,
    set_effective,
    setting_bounds,
    FIXED_BOUNDS,
    watch_interval_min,
    watch_max_incomplete,
    watch_max_per_cycle,
    watch_max_unsatisfied,
    wedge_per_cycle,
    wedge_per_day,
    wedge_reserve,
    setting_choices,
    setting_effective,
    setting_env,
    setting_env_defaults,
    valid_ip_or_empty,
)
from .control import CONTROL, DELETE_IN_FLIGHT, ModeSaveError
from . import covers as covers_mod
from .covers import resolve as resolve_cover
from .covers import valid_asin
from . import pipeline as pipeline_mod
from .pipeline import process_unit
from .state import (
    LOCKABLE_FIELDS,
    MAX_SEARCH_TERMS,
    PIN_SOURCE_DOWNLOAD,
    SOURCE_INGEST,
    SOURCE_LIBRARY,
    WISHLIST_REQUEUEABLE,
    State,
    UnitState,
    WriterBusy,
    file_claim,
    key_source,
    output_folder_key,
)
from .util import loads_dict, norm_letters, redact_url

_log = logging.getLogger("audiobind").info
ICON_PATH = Path(__file__).resolve().parent.parent / "icon.svg"

STYLES = """
:root {
  --ab-bg:#08090a;
  --ab-panel:#0f1011;
  --ab-surface:#191a1b;
  --ab-surface2:#1c1d1f;
  --ab-input:#0d1013;
  --ab-border:rgba(255,255,255,.08);
  --ab-border-subtle:rgba(255,255,255,.05);
  --ab-border-strong:#26313f;
  --ab-text:#f7f8f8;
  --ab-text2:#d0d6e0;
  --ab-text3:#8a8f98;
  --ab-text4:#7d828b;
  --ab-accent:#5e6ad2;
  --ab-accent-bright:#7f8cf0;
  --ab-accent-soft:rgba(94,106,210,.14);
  --ab-accent-line:rgba(94,106,210,.35);
  --ab-green:#3fb950;
  --ab-green-text:#56d364;
  --ab-green-soft:rgba(63,185,80,.12);
  --ab-amber:#e3b341;
  --ab-amber-soft:rgba(227,179,65,.12);
  --ab-red:#f85149;
  --ab-red-soft:rgba(248,81,73,.12);
  --ab-blue:#4f9cf7;
  --ab-blue-soft:rgba(79,156,247,.12);
  --ab-accent-a08:rgba(94,106,210,.08);
  --ab-accent-a45:rgba(94,106,210,.45);
  --ab-amber-a25:rgba(227,179,65,.25);
  --ab-amber-a28:rgba(227,179,65,.28);
  --ab-amber-a30:rgba(227,179,65,.3);
  --ab-amber-a35:rgba(227,179,65,.35);
  --ab-amber-a40:rgba(227,179,65,.4);
  --ab-amber-a50:rgba(227,179,65,.5);
  --ab-amber-a55:rgba(227,179,65,.55);
  --ab-amber-a70:rgba(227,179,65,.7);
  --ab-blue-a35:rgba(79,156,247,.35);
  --ab-green-a22:rgba(63,185,80,.22);
  --ab-green-a25:rgba(63,185,80,.25);
  --ab-green-a28:rgba(63,185,80,.28);
  --ab-green-a35:rgba(63,185,80,.35);
  --ab-green-a70:rgba(63,185,80,.7);
  --ab-on-accent:#fff;
  --ab-on-amber:#1a1200;
  --ab-red-a28:rgba(248,81,73,.28);
  --ab-red-a30:rgba(248,81,73,.3);
  --ab-shade-50:rgba(0,0,0,.5);
  --ab-shade-55:rgba(0,0,0,.55);
  --ab-shade-60:rgba(0,0,0,.6);
  --ab-veil-02:rgba(255,255,255,.02);
  --ab-veil-025:rgba(255,255,255,.025);
  --ab-veil-04:rgba(255,255,255,.04);
  --ab-veil-05:rgba(255,255,255,.05);
  --ab-veil-06:rgba(255,255,255,.06);
  --ab-veil-07:rgba(255,255,255,.07);
  --ab-veil-08:rgba(255,255,255,.08);
  --ab-veil-10:rgba(255,255,255,.1);
  --ab-veil-12:rgba(255,255,255,.12);
  --ab-veil-14:rgba(255,255,255,.14);
  --ab-veil-16:rgba(255,255,255,.16);
  --ab-veil-20:rgba(255,255,255,.2);
  --ab-veil-25:rgba(255,255,255,.25);
  /* LIBRARY-REDESIGN: the cover tiles of books without a cover - the accent and the neutral ramp
     only, so a tile never reads as a status colour */
  --ab-tile-0:linear-gradient(135deg,var(--ab-accent) 0%,var(--ab-surface2) 100%);
  --ab-tile-1:linear-gradient(160deg,var(--ab-accent-bright) 0%,var(--ab-bg) 100%);
  --ab-tile-2:linear-gradient(200deg,var(--ab-accent) 0%,var(--ab-bg) 100%);
  --ab-tile-3:linear-gradient(135deg,var(--ab-border-strong) 0%,var(--ab-accent) 100%);
  --ab-tile-4:linear-gradient(45deg,var(--ab-surface2) 0%,var(--ab-accent-bright) 100%);
  --ab-tile-5:linear-gradient(90deg,var(--ab-bg) 0%,var(--ab-border-strong) 100%);
  --ab-sans:system-ui,-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;
  --ab-mono:ui-monospace,'Cascadia Code','Source Code Pro',Menlo,Consolas,'DejaVu Sans Mono',monospace;
  color-scheme:dark;
}
*{box-sizing:border-box;margin:0;padding:0}
html,body{height:100%}
body{
  font-family:var(--ab-sans);
  font-size:15px;line-height:1.5;
  background:var(--ab-bg);color:var(--ab-text);
  display:flex;overflow:hidden;
  -webkit-font-smoothing:antialiased;
}
::selection{background:var(--ab-accent-a45)}
::-webkit-scrollbar{width:10px;height:10px}
::-webkit-scrollbar-thumb{background:var(--ab-border-strong);border-radius:6px;border:2px solid var(--ab-bg)}
::-webkit-scrollbar-track{background:transparent}

.ab-rail{width:212px;flex:none;background:var(--ab-panel);
  border-right:1px solid var(--ab-border-subtle);
  display:flex;flex-direction:column;padding:12px 8px;}
.ab-rail-brand{display:flex;align-items:center;gap:8px;padding:8px 10px 16px;
  font-weight:600;font-size:15.5px;letter-spacing:-.2px;}
.ab-rail-brand a{color:inherit;text-decoration:none}
.ab-rail-brand a:hover{color:var(--ab-text2)}
.ab-rail-section{margin-top:6px;display:flex;flex-direction:column;gap:5px}
.ab-rail-label{font-size:11px;font-weight:500;color:var(--ab-text4);
  text-transform:uppercase;letter-spacing:.8px;padding:8px 10px 4px;}
/* min-height, not height: "Needs your review" wraps at the rail's 212px, and a fixed 34px box
   left the second line touching the pill's edge */
.ab-rail-item{display:flex;align-items:center;gap:9px;position:relative;
  padding:7px 10px;min-height:34px;line-height:1.3;color:var(--ab-text3);text-decoration:none;
  border-radius:6px;font-size:14.5px;font-weight:500;border:1px solid transparent;
  transition:background .12s,color .12s;}
.ab-rail-item > .ab-glyph,.ab-rail-item > .ab-count{flex:none}
.ab-rail-item:hover{background:var(--ab-veil-04);color:var(--ab-text2)}
.ab-rail-item:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:-2px;border-color:var(--ab-accent-bright)}
.ab-rail-item.ab-active{background:var(--ab-accent-soft);color:var(--ab-text)}
.ab-rail-item .ab-glyph{width:16px;text-align:center;color:var(--ab-text4);font-size:13px}
.ab-rail-item.ab-active .ab-glyph{color:var(--ab-accent-bright)}
.ab-rail-item .ab-count{margin-left:auto;font-family:var(--ab-mono);font-size:12px;
  color:var(--ab-text4);background:var(--ab-veil-04);
  border:1px solid var(--ab-border-subtle);border-radius:4px;
  padding:0 5px;min-width:20px;text-align:center;}
.ab-rail-item.ab-alert .ab-count{color:var(--ab-amber);border-color:var(--ab-amber-a25)}
.ab-rail-spacer{flex:1}
.ab-rail-foot{padding:10px;font-family:var(--ab-mono);font-size:11.5px;
  color:var(--ab-text4);line-height:1.7;overflow-wrap:anywhere;}
.ab-rail-foot b{color:var(--ab-text3);font-weight:500}

.ab-main{flex:1;min-width:0;display:flex;flex-direction:column;overflow-y:auto}

.ab-topbar{display:flex;align-items:center;gap:14px;
  padding:14px 24px 12px;border-bottom:1px solid var(--ab-border-subtle);flex:none;}
.ab-topbar h1{font-size:17.5px;font-weight:600;letter-spacing:-.2px}
.ab-status{display:inline-flex;align-items:center;gap:6px;
  font-size:13px;font-weight:500;color:var(--ab-text2);
  padding:3px 9px 3px 7px;border-radius:999px;
  background:var(--ab-green-soft);border:1px solid var(--ab-green-a28);}
.ab-status.ab-stale{background:var(--ab-amber-soft);border-color:var(--ab-amber-a28);color:var(--ab-amber)}
.ab-status.ab-stale .ab-dot{background:var(--ab-amber);box-shadow:0 0 6px var(--ab-amber-a70)}
.ab-status .ab-dot{width:6px;height:6px;border-radius:50%;
  background:var(--ab-green);box-shadow:0 0 6px var(--ab-green-a70)}
.ab-status small,.ab-scan-age{font-size:13px;font-weight:400;color:var(--ab-text3)}
.ab-scan-age.ab-scan-fail{color:var(--ab-red)}
.ab-topbar .ab-right{margin-left:auto;display:flex;align-items:center;gap:12px}

.ab-ingest-warning{margin:10px 24px;overflow-wrap:anywhere}
.ab-settings .ab-ingest-warning{margin-inline:0}
.ab-ingest-warning p{margin:0 0 4px}
.ab-ingest-warning summary{cursor:pointer}
.ab-controls{flex:none;display:flex;align-items:flex-start;gap:8px;padding:12px 24px 4px;}
.ab-controls .ab-spacer{flex:1}
.ab-preview-control{display:flex;flex-wrap:wrap;align-items:center;gap:4px 8px}
.ab-controls .ab-note{font-size:12.5px;color:var(--ab-text4)}
.ab-spin{width:12px;height:12px;flex:none;border:2px solid var(--ab-veil-25);
  border-top-color:var(--ab-amber);border-radius:50%;display:inline-block;
  animation:ab-rot .8s linear infinite;}
@keyframes ab-rot{to{transform:rotate(360deg)}}
#ab-scanlive{display:inline-flex;align-items:center;gap:7px;font-size:13px;color:var(--ab-amber);}
#ab-scanlive[hidden]{display:none;}
#ab-pausednote[hidden]{display:none}

button, .btn{display:inline-flex;align-items:center;gap:6px;position:relative;
  height:30px;padding:0 12px;background:var(--ab-veil-02);
  color:var(--ab-text2);border:1px solid var(--ab-veil-08);
  border-radius:6px;font:inherit;font-size:14px;font-weight:500;
  cursor:pointer;white-space:nowrap;
  transition:background .12s,border-color .12s,color .12s;}
button:hover, .btn:hover{background:var(--ab-veil-05);color:var(--ab-text)}
button:focus-visible, .btn:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:1px}
button.primary, .btn.primary{background:var(--ab-accent);border-color:transparent;color:var(--ab-on-accent)}
button.primary:hover, .btn.primary:hover{background:var(--ab-accent-bright)}
button.danger, .btn.danger{color:var(--ab-red)}
button.danger:hover, .btn.danger:hover{background:var(--ab-red-soft);border-color:var(--ab-red-a30)}
button:disabled, .btn:disabled{opacity:.38;cursor:not-allowed}
button:disabled:hover, .btn:disabled:hover{background:var(--ab-veil-02);color:var(--ab-text2)}
button.primary:disabled:hover, .btn.primary:disabled:hover{background:var(--ab-accent)}
button.warn{color:var(--ab-amber)}
button.warn:hover{background:var(--ab-amber-soft);border-color:var(--ab-amber-a30)}
button.dry.on{border-color:var(--ab-amber-a55);color:var(--ab-amber);background:var(--ab-amber-soft)}
button.dry .ab-switch{width:22px;height:12px;border-radius:6px;background:var(--ab-veil-14);position:relative;flex:none}
button.dry.on .ab-switch{background:var(--ab-amber-a40)}
button.dry .ab-switch::after{content:"";position:absolute;top:2px;left:2px;width:8px;height:8px;border-radius:50%;background:var(--ab-text3);transition:left .15s}
button.dry.on .ab-switch::after{background:var(--ab-amber)}
button.dry.on .ab-switch::after{left:12px}

.ab-queue{flex:none;margin:12px 24px 0;
  background:var(--ab-surface);border:1px solid var(--ab-border);
  border-radius:10px;padding:12px 16px;
  display:grid;grid-template-columns:1fr auto;gap:4px 16px;align-items:center;}
.ab-queue .ab-label{grid-column:1/-1;font-size:11px;font-weight:500;
  text-transform:uppercase;letter-spacing:.8px;color:var(--ab-text4);
  display:flex;align-items:center;gap:6px;}
.ab-queue .ab-pulse{width:6px;height:6px;border-radius:50%;
  background:var(--ab-accent-bright);animation:ab-pulse 1.6s ease-in-out infinite}
@keyframes ab-pulse{0%,100%{opacity:1}50%{opacity:.25}}
.ab-queue .ab-qtitle{font-size:15px;font-weight:600;letter-spacing:-.1px}
.ab-queue .ab-qmeta{display:flex;align-items:center;gap:14px;
  font-family:var(--ab-mono);font-size:12.5px;color:var(--ab-text3)}
.ab-queue .ab-qmeta b{color:var(--ab-text2);font-weight:500}
.ab-queue .ab-qact{display:flex;gap:8px}
.ab-queue .ab-qbarwrap{grid-column:1/-1;display:flex;align-items:center;gap:14px}
.ab-queue .ab-qbar{flex:1;height:6px;border-radius:4px;background:var(--ab-veil-06);overflow:hidden}
.ab-queue .ab-qbar i{display:block;height:100%;
  background:linear-gradient(90deg,var(--ab-accent),var(--ab-accent-bright));border-radius:4px}
.ab-queue .ab-qwait{grid-column:1/-1;list-style:none;margin:6px 0 0;padding:6px 0 0;
  border-top:1px solid var(--ab-border);display:flex;flex-direction:column;gap:3px}
.ab-queue .ab-qwait li{display:flex;justify-content:space-between;gap:16px;font-size:13px}
.ab-queue .ab-qwait-title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}
.ab-queue .ab-qwait-pos{flex:none;font-family:var(--ab-mono);font-size:12px;color:var(--ab-text3)}
.ab-queue .ab-qpct{font-family:var(--ab-mono);font-size:12.5px;
  color:var(--ab-accent-bright);font-weight:500;min-width:36px}

.ab-statsline{flex:none;display:flex;align-items:center;gap:0;
  padding:10px 24px 12px;border-bottom:1px solid var(--ab-border-subtle);
  font-family:var(--ab-mono);font-size:12.5px;color:var(--ab-text3);}
.ab-libstats{margin-left:18px}
.ab-libstats summary{cursor:pointer}
.ab-libprog{display:flex;align-items:center;gap:10px}
.ab-libprog .ab-libbar{width:120px;height:4px;border-radius:3px;
  background:var(--ab-veil-06);overflow:hidden}
.ab-libprog .ab-libbar i{display:block;height:100%;
  background:var(--ab-accent-bright);border-radius:3px}
.ab-libprog .ab-libnum{font-family:var(--ab-mono);font-size:12px;color:var(--ab-text2)}

/* LIBRARY-REDESIGN: one bordered filter row (search, status, source, series, sort, Clear) and the
   view switcher beside it */
.ab-toolbar{flex:none;display:flex;align-items:center;gap:12px;padding:14px 24px 10px;}
.ab-filterbar{flex:1;min-width:0;display:grid;align-items:center;gap:6px;padding:6px;
  grid-template-columns:minmax(180px,2fr) repeat(4,minmax(0,1fr)) auto;
  background:var(--ab-panel);border:1px solid var(--ab-border);border-radius:8px}
.ab-filterbar .ab-search{width:100%;min-width:0}
.ab-fsel{font:inherit;font-size:14px;height:30px;width:100%;min-width:0;padding:0 6px;
  background:var(--ab-veil-02);border:1px solid var(--ab-veil-08);border-radius:6px;color:var(--ab-text2)}
.ab-fsel:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:0;
  border-color:var(--ab-accent-bright)}
.ab-fsel option{background:var(--ab-surface2);color:var(--ab-text)}
.ab-viewswitch{flex:none;display:inline-flex;gap:2px;padding:2px;border:1px solid var(--ab-border);
  border-radius:8px;background:var(--ab-panel)}
.ab-viewswitch button{height:30px;padding:0 10px;border:none;border-radius:6px;background:none;
  color:var(--ab-text3)}
.ab-viewswitch button:hover{background:var(--ab-veil-05);color:var(--ab-text2)}
/* the chosen view carries .ab-von, a class rather than an ARIA attribute selector: this stylesheet is
   shared with the sign-in page, whose remember-me box must render with no pre-set state */
.ab-viewswitch button.ab-von{background:var(--ab-accent-soft);color:var(--ab-text)}
.ab-vicon{font-size:14.5px;line-height:1}
.ab-feedline{flex:none;padding:10px 24px 0;font-size:13px;color:var(--ab-text3)}
/* P8: the page has stopped hearing from Audiobind (see abStaleShow). Amber, persistent, never a toast. */
.ab-stale{flex:none;display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px;margin:10px 24px 0;
  padding:8px 12px;border:1px solid var(--ab-amber-a25);border-left:3px solid var(--ab-amber);
  border-radius:8px;background:var(--ab-amber-soft);font-size:13.5px;line-height:1.45;color:var(--ab-text2)}
.ab-stale[hidden]{display:none}
.ab-stale-text{flex:1 1 260px;min-width:0;overflow-wrap:anywhere}
.ab-feedline a{color:var(--ab-accent-bright)}
.chips{display:flex;gap:6px;flex-wrap:wrap}
.chip{display:inline-flex;align-items:center;gap:6px;position:relative;
  height:28px;padding:0 10px;background:transparent;color:var(--ab-text3);
  border:1px solid var(--ab-veil-08);border-radius:999px;
  font:inherit;font-size:13px;font-weight:500;cursor:pointer;
  transition:background .12s,color .12s,border-color .12s;text-decoration:none;}
.chip:hover{background:var(--ab-veil-04);color:var(--ab-text2)}
.chip:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:1px}
.chip .n{font-family:var(--ab-mono);font-size:12px;color:var(--ab-text4)}
.chip.on, .chip.active{background:var(--ab-veil-05);border-color:var(--ab-veil-16);color:var(--ab-text)}
.chip.on .n, .chip.active .n{color:var(--ab-text2)}

.ab-searchwrap{margin:0 0 0 auto;display:flex;align-items:center;gap:8px}
.ab-search{font:inherit;font-size:14px;height:30px;width:240px;min-width:0;
  padding:0 10px;background:var(--ab-veil-02);
  border:1px solid var(--ab-veil-08);border-radius:6px;
  color:var(--ab-text);transition:border-color .12s,background .12s;}
#ab-find{width:min(100%,32rem);margin-bottom:8px}
#ab-find-results a{display:block;padding:6px 10px;color:inherit;overflow-wrap:anywhere}
#ab-find-results a.on{background:var(--ab-veil-08);outline:1px solid var(--ab-accent-bright)}
.ab-search::placeholder{color:var(--ab-text4)}
.ab-search:focus{outline:2px solid var(--ab-accent-bright);outline-offset:0;border-color:var(--ab-accent-bright);background:var(--ab-veil-04)}
.ab-clear{font-size:13px;padding:0 10px;height:28px;}


.ab-tablewrap{flex:1;min-width:0;padding:0 24px 24px}
.ab-tbl{width:100%;border-collapse:collapse;table-layout:fixed}
.ab-tbl thead th{position:sticky;top:0;background:var(--ab-bg);z-index:2;cursor:pointer;user-select:none;white-space:nowrap;
  text-align:left;font-size:11.5px;font-weight:500;text-transform:uppercase;letter-spacing:.7px;
  color:var(--ab-text4);padding:6px 8px;border-bottom:1px solid var(--ab-border);}
.ab-tbl thead th:hover{color:var(--ab-text2)}
.ab-tbl thead th.ab-on{color:var(--ab-text2)}
.ab-tbl thead th button.ab-sortbtn{height:auto;padding:0;border:none;background:none;border-radius:3px;
  font:inherit;font-size:inherit;font-weight:inherit;text-transform:inherit;letter-spacing:inherit;
  color:inherit;gap:4px;cursor:pointer;}
.ab-tbl thead th button.ab-sortbtn:hover{background:none;color:var(--ab-text2)}
.ab-sortbtn .ab-arrow{color:var(--ab-accent-bright)}
.ab-tbl tbody td{padding:0 8px;overflow:hidden;border-bottom:1px solid var(--ab-border-subtle);vertical-align:middle;white-space:nowrap;}
.ab-tbl tbody tr{height:auto;min-height:44px;transition:background .1s}
.ab-tbl tbody tr:hover{background:var(--ab-veil-025)}
.ab-tbl tbody tr.urow{cursor:pointer}
.ab-tbl tbody tr.urow:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:-2px}
.ab-covcell{padding:0 6px 0 10px!important}
.ab-covwrap{position:relative;width:30px;height:30px;border-radius:6px;
  background:var(--ab-surface);border:1px solid var(--ab-veil-12);overflow:hidden;}
.ab-covwrap::after{content:"\\266B";position:absolute;inset:0;display:flex;
  align-items:center;justify-content:center;color:var(--ab-text4);font-size:13px;}
.ab-thumb{position:relative;z-index:1;display:block;width:100%;height:100%;
  object-fit:cover;background:var(--ab-surface);}
.ab-thumb.ab-gone{display:none}
td.ab-bookcell{display:flex;flex-direction:column;gap:1px;min-width:0;max-width:min(720px,100%)}
.ab-bookcell .ab-btitle{font-weight:500;font-size:14.5px;color:var(--ab-text);letter-spacing:-.1px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}
.ab-bookcell .ab-bauthor{font-size:12.5px;color:var(--ab-text3);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}

.pill{display:inline-flex;align-items:center;gap:6px;
  height:22px;padding:0 9px;border-radius:999px;
  font-size:12px;font-weight:500;border:1px solid transparent;}
.pill .pdot{width:5px;height:5px;border-radius:50%;flex:none}
.pill.converted, .pill.ok{color:var(--ab-green-text);background:var(--ab-green-soft);border-color:var(--ab-green-a25)}
.pill.converted .pdot, .pill.ok .pdot{background:var(--ab-green)}
.pill.encoding{color:var(--ab-accent-bright);background:var(--ab-accent-soft);border-color:var(--ab-accent-line)}
.pill.encoding .pdot{background:var(--ab-accent-bright)}
.pill.held{color:var(--ab-amber);background:var(--ab-amber-soft);border-color:var(--ab-amber-a28)}
.pill.held .pdot{background:var(--ab-amber)}
.pill.review, .pill.ready, .pill.interrupted{color:var(--ab-text2);background:var(--ab-veil-05);border-color:var(--ab-veil-12)}
.pill.review .pdot, .pill.ready .pdot, .pill.interrupted .pdot{background:var(--ab-text4)}
.pill.failed{color:var(--ab-red);background:var(--ab-red-soft);border-color:var(--ab-red-a28)}
.pill.failed .pdot{background:var(--ab-red)}

.ok{color:var(--ab-green-text)}.warn{color:var(--ab-amber)}.err{color:var(--ab-red)}.dim{color:var(--ab-text3)}

.ab-num{font-family:var(--ab-mono);font-size:12.5px;color:var(--ab-text2);
  font-variant-numeric:tabular-nums;white-space:nowrap}
.ab-scan{font-family:var(--ab-mono);font-size:12px;color:var(--ab-text4);
  font-variant-numeric:tabular-nums;white-space:nowrap}
.ab-dash{color:var(--ab-text4)}

/* one labeled status dot per row: color + word (+ age); only a moving state pulses */
.ab-st{display:inline-flex;align-items:center;gap:5px;max-width:100%;overflow:hidden;
  color:var(--ab-text2);font-size:13px;white-space:nowrap}
.ab-st-label{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ab-st-dot{width:8px;height:8px;border-radius:50%;flex:none;margin-right:7px;background:var(--ab-text4)}
.ab-st-ok .ab-st-dot{background:var(--ab-green)}
.ab-st-hold .ab-st-dot{background:var(--ab-amber)}
.ab-st-rev .ab-st-dot{background:var(--ab-amber)}
.ab-st-err .ab-st-dot{background:var(--ab-red)}
.ab-st-enc .ab-st-dot{background:var(--ab-accent-bright)}
.ab-st-moving .ab-st-dot{animation:ab-st-pulse 1.6s ease-in-out infinite}
@keyframes ab-st-pulse{0%,100%{opacity:1}50%{opacity:.45}}
.ab-st-age{flex:none;color:var(--ab-text4);font-size:11.5px;font-variant-numeric:tabular-nums}
.ab-match{min-width:0;font-size:13px;color:var(--ab-text2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ab-match-cur{color:var(--ab-blue)}
.ab-conf-high{color:var(--ab-green)}
.ab-conf-medium{color:var(--ab-text2)}
.ab-conf-low{color:var(--ab-amber)}
.ab-conf-none{color:var(--ab-text4)}
/* 0.21.0 "Needs you": the match readout, the one-line WHY cell, the group headers */
/* the word is content, the meter decoration: when Match is narrow the meter loses ticks
   first, the confidence word (and the separator before it) never truncates; only a converted
   row's series prefix may ellipsize */
.ab-match-in{display:flex;align-items:center;min-width:0;max-width:100%;overflow:hidden}
.ab-mmeter{display:inline-flex;flex:0 1 auto;overflow:hidden;min-width:0;gap:2px;margin-right:7px}
.ab-mmeter b{flex:none;width:9px;height:4px;border-radius:2px;background:var(--ab-veil-10)}
.ab-match-lead{flex:0 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ab-match-sep{flex:none;margin:0 5px}
.ab-match-word{flex:none;white-space:nowrap}
/* below 1360 px the Why column gives Match a little more room */
@media (max-width:1359px){.ab-tbl col.ab-col-why{width:min(300px,20vw)!important}}
.ab-mmeter b.ab-f{background:var(--ab-text2)}
.ab-why{display:flex;align-items:baseline;min-width:0;overflow:hidden;white-space:nowrap;font-size:13px}
.ab-why-l{flex:none;color:var(--ab-amber);font-weight:500}
.ab-why-sub{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
  color:var(--ab-text3);font-family:var(--ab-mono);font-size:12px;margin-left:8px}
.ab-tbl tbody tr.ab-group:hover{background:none}
.ab-tbl tbody tr.ab-group td{white-space:normal;padding:18px 8px 8px;border-bottom:none}
.ab-group-h{display:flex;align-items:center;gap:8px}
.ab-group-t{font-size:15px;font-weight:600;color:var(--ab-text)}
.ab-group-n{font-family:var(--ab-mono);font-size:12px;color:var(--ab-amber);
  background:var(--ab-amber-soft);border:1px solid var(--ab-amber-a28);border-radius:4px;padding:0 5px}
.ab-group-p{margin-top:4px;font-size:13px;color:var(--ab-text3);line-height:1.5;max-width:900px}
.ab-allclear{flex:none;padding:0 24px 8px;font-size:13px;color:var(--ab-text3)}
.chip.ab-alert .n{color:var(--ab-amber)}

.ab-actcol{padding:0 8px 0 0!important;width:48px;position:relative;overflow:visible!important;text-align:right}
.ab-kebabwrap{position:relative;display:inline-block;vertical-align:middle}
button.ab-kebab{width:28px;height:28px;padding:0;justify-content:center;border-radius:6px;
  border:1px solid var(--ab-border);background:var(--ab-surface);color:var(--ab-text3);
  font-size:15.5px;line-height:1}
button.ab-kebab:hover, button.ab-kebab[aria-expanded="true"]{color:var(--ab-text);
  border-color:var(--ab-veil-20);background:var(--ab-surface)}
.ab-menu{position:absolute;right:0;top:calc(100% + 4px);z-index:30;width:200px;padding:6px;
  background:var(--ab-surface2);border:1px solid var(--ab-border);border-radius:8px;
  box-shadow:0 8px 24px var(--ab-shade-50);text-align:left;display:flex;flex-direction:column;gap:1px}
.ab-menu[hidden]{display:none}
.ab-menu button{display:flex;width:100%;height:auto;padding:6px 8px;border:none;border-radius:5px;
  background:none;color:var(--ab-text2);font-size:14px;font-weight:400;text-align:left}
.ab-menu button:hover, .ab-menu button:focus-visible{background:var(--ab-veil-05);color:var(--ab-text)}
.ab-menu button:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:-2px}
.ab-menu button.ab-menu-danger{color:var(--ab-red)}
.ab-menu button.ab-menu-danger:hover, .ab-menu button.ab-menu-danger:focus-visible{background:var(--ab-red-soft)}

/* LIBRARY-REDESIGN covers: the fetched cover sits on a gradient tile with the initials; a cover that
   fails to load is hidden (abCoverFail) and the tile shows. Fixed 1:1 ratio, so nothing shifts. */
.ab-cov{position:relative;flex:none;width:34px;aspect-ratio:1/1;border-radius:6px;overflow:hidden;
  display:flex;align-items:center;justify-content:center;border:1px solid var(--ab-veil-12);
  background:var(--ab-tile-0);color:var(--ab-text);font-weight:600;letter-spacing:.02em;font-size:12px}
.ab-cov.ab-tile-1{background:var(--ab-tile-1)}
.ab-cov.ab-tile-2{background:var(--ab-tile-2)}
.ab-cov.ab-tile-3{background:var(--ab-tile-3)}
.ab-cov.ab-tile-4{background:var(--ab-tile-4)}
.ab-cov.ab-tile-5{background:var(--ab-tile-5)}
.ab-cov-ini{user-select:none;pointer-events:none}
.ab-cov-img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;display:block}
.ab-cov-img.ab-gone{display:none}
.ab-art{width:132px;flex:none;font-size:13px;overflow-wrap:anywhere}
.ab-art .ab-retry-cover{margin-top:6px;padding:4px;font-size:13px;height:auto;white-space:normal}
.ab-cov.ab-cov-big{width:132px;border-radius:8px;font-size:37px}
.ab-books[data-view="table"] .ab-covcell .ab-cov{width:34px;height:34px}
.ab-seriescell{font-size:13px;color:var(--ab-text3)}
.ab-statuscell .pill{white-space:nowrap}
/* row actions stay out of the reading path: the kebab shows on hover or keyboard focus only */
.ab-books .urow .ab-kebabwrap{opacity:0;transition:opacity .12s}
.ab-books .urow:hover .ab-kebabwrap,.ab-books .urow:focus-within .ab-kebabwrap{opacity:1}
@media (hover:none){.ab-books .urow .ab-kebabwrap{opacity:1}}
.ab-books .ab-tbl tbody tr[hidden]{display:none!important}
/* the table renderer has no series column (the list renderer shows it) */
.ab-books[data-view="table"] .ab-tbl tbody tr.urow>td.ab-seriescell{display:none}
/* grid renderer: cover, title, author, status */
.ab-books[data-view="grid"] .ab-tbl,.ab-books[data-view="list"] .ab-tbl{display:block;table-layout:auto}
.ab-books[data-view="grid"] .ab-tbl colgroup,.ab-books[data-view="grid"] .ab-tbl thead,
.ab-books[data-view="list"] .ab-tbl colgroup,.ab-books[data-view="list"] .ab-tbl thead{display:none}
.ab-books[data-view="grid"] .ab-tbl tbody{display:grid;gap:16px;padding-top:6px;
  grid-template-columns:repeat(5,minmax(0,1fr))}
/* five covers is the reading size: at 1440 a cell is 221 px and every title fits.
   A wider window makes the covers bigger instead of adding a sixth column -
   the old auto-fill floor of 150 px put eight across at 1600 px and truncated titles. */
@media(max-width:1279px){.ab-books[data-view="grid"] .ab-tbl tbody{grid-template-columns:repeat(4,minmax(0,1fr))}}
@media(max-width:999px){.ab-books[data-view="grid"] .ab-tbl tbody{grid-template-columns:repeat(3,minmax(0,1fr))}}
.ab-books[data-view="grid"] .ab-tbl tbody tr.urow{display:flex;flex-direction:column;position:relative;
  min-height:0;padding:8px;border-radius:10px;border:1px solid transparent}
.ab-books[data-view="grid"] .ab-tbl tbody tr.urow:hover{border-color:var(--ab-border);
  background:var(--ab-veil-025)}
.ab-books[data-view="grid"] .ab-tbl tbody tr.urow>td{display:block;padding:0;border:none;white-space:normal;
  min-width:0;max-width:none}
.ab-books[data-view="grid"] .ab-tbl tbody tr.urow>td.ab-covcell{padding:0!important}
.ab-books[data-view="grid"] .ab-tbl tbody tr.urow>td.ab-covcell .ab-cov{width:100%;font-size:33px;
  border-radius:8px}
.ab-books[data-view="grid"] .ab-tbl tbody tr.urow>td.ab-bookcell{display:flex;margin-top:8px}
.ab-books[data-view="grid"] .ab-tbl tbody tr.urow>td.ab-statuscell{margin-top:6px}
.ab-books[data-view="grid"] .ab-tbl tbody tr.urow>td.ab-seriescell,
.ab-books[data-view="grid"] .ab-tbl tbody tr.urow>td.ab-whycell,
.ab-books[data-view="grid"] .ab-tbl tbody tr.urow>td.ab-match{display:none}
.ab-books[data-view="grid"] .ab-tbl tbody tr.urow>td.ab-actcol{position:absolute;top:14px;right:14px;
  width:auto;padding:0!important}
.ab-books[data-view="grid"] .ab-tbl tbody tr.ab-group,
.ab-books[data-view="grid"] .ab-tbl tbody tr.ab-empty{display:block;grid-column:1/-1}
.ab-books[data-view="grid"] .ab-tbl tbody tr.ab-group>td,
.ab-books[data-view="grid"] .ab-tbl tbody tr.ab-empty>td{display:block;padding-left:0}
/* list renderer: one dense line - cover, title, author, series, status, match */
.ab-books[data-view="list"] .ab-tbl tbody{display:block}
.ab-books[data-view="list"] .ab-tbl tbody tr.urow{display:grid;align-items:center;gap:0 12px;min-height:40px;
  grid-template-columns:30px minmax(0,3fr) minmax(0,2fr) 104px minmax(0,150px) 32px;
  padding:4px 0 4px 8px;border-bottom:1px solid var(--ab-border-subtle)}
.ab-books[data-view="list"] .ab-tbl tbody tr.urow>td{display:block;padding:0;border:none;min-width:0;
  max-width:none}
.ab-books[data-view="list"] .ab-tbl tbody tr.urow>td.ab-covcell{padding:0!important}
.ab-books[data-view="list"] .ab-tbl tbody tr.urow>td.ab-covcell .ab-cov{width:30px;font-size:11px}
.ab-books[data-view="list"] .ab-tbl tbody tr.urow>td.ab-bookcell{display:flex;flex-direction:row;
  align-items:baseline;gap:8px;overflow:hidden}
.ab-books[data-view="list"] .ab-tbl tbody tr.urow>td.ab-bookcell .ab-btitle{flex:0 1 auto}
.ab-books[data-view="list"] .ab-tbl tbody tr.urow>td.ab-bookcell .ab-bauthor{flex:1 1 0}
.ab-books[data-view="list"] .ab-tbl tbody tr.urow>td.ab-seriescell{overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap}
.ab-books[data-view="list"] .ab-tbl tbody tr.urow>td.ab-whycell{display:none}
.ab-books[data-view="list"] .ab-tbl tbody tr.urow>td.ab-match::before{content:none}
.ab-books[data-view="list"] .ab-tbl tbody tr.urow>td.ab-actcol{width:auto;padding:0!important}
.ab-books[data-view="list"] .ab-tbl tbody tr.ab-group,
.ab-books[data-view="list"] .ab-tbl tbody tr.ab-empty{display:block}
.ab-books[data-view="list"] .ab-tbl tbody tr.ab-group>td,
.ab-books[data-view="list"] .ab-tbl tbody tr.ab-empty>td{display:block}
tr.urow{scroll-margin-top:40px}
tr.urow.ab-row-flash{outline:2px solid var(--ab-accent-bright);outline-offset:-2px;
  box-shadow:0 0 0 3px var(--ab-accent-line)}
/* LIBRARY-REDESIGN: the book window - one dialog over a scrim; the list behind never reflows */
.ab-bookwin{position:fixed;inset:0;z-index:90;display:flex;align-items:center;justify-content:center;
  padding:24px}
.ab-bookwin[hidden]{display:none}
.ab-draft{margin:auto;max-width:min(26rem,85vw);border:1px solid var(--ab-border);
  border-radius:12px;
  color:var(--ab-text);background:var(--ab-panel,Canvas);padding:20px;overflow-wrap:anywhere}
.ab-ed-choice{max-width:48%;min-width:0}
.ab-author-change{display:block;color:var(--ab-red);overflow-wrap:anywhere;font-size:14px;margin:4px 0}
.ab-compare{width:min(36rem,85vw);max-width:85vw;white-space:normal;text-align:left}
.ab-compare table{width:100%;table-layout:fixed;border-collapse:collapse}
.ab-compare td,.ab-compare th{padding:8px;overflow-wrap:anywhere;border-bottom:1px solid var(--ab-border)}
.ab-draft::backdrop{background:var(--ab-shade-60)}
.ab-draft button{margin:4px;padding:8px 12px;cursor:pointer}
.ab-bookwin-scrim{position:absolute;inset:0;background:var(--ab-shade-60)}
.ab-bookwin-dialog{position:relative;display:flex;flex-direction:column;width:min(1080px,100%);
  max-height:calc(100vh - 48px);background:var(--ab-panel);border:1px solid var(--ab-border);
  border-radius:12px;box-shadow:0 24px 64px var(--ab-shade-60);overflow:hidden}
button.ab-bookwin-close{position:absolute;top:12px;right:12px;z-index:3;width:32px;height:32px;padding:0;
  justify-content:center;font-size:20px;line-height:1}
#ab-steps{padding:12px 52px 4px 16px}
#ab-bookwin-body{flex:1;min-height:0;overflow:auto}
body.ab-book-on{overflow:hidden}
.dd{display:grid;grid-template-columns:minmax(0,1fr) 260px;gap:0 24px;padding:22px 24px 24px;
  grid-template-areas:"head head" "tabs rail" "panel rail"}
.ab-bw-head{grid-area:head;display:flex;gap:20px;align-items:flex-start;padding-right:40px;margin-bottom:16px}
.ab-bw-headmain{flex:1;min-width:0}
/* LIBRARY-REDESIGN: the Overview tab is reading text, so it sits at the comfortable end of the
   scale - 16.5px over 1.65 and capped at 64 characters, which is where a line stops being work.
   The panel itself is a multi-column grid, so these blocks have to span all of it. */
.ab-bw-panel > .ab-bw-syn,
.ab-bw-panel > .ab-series-shelf,
.ab-bw-panel > .ab-allclear{grid-column:1/-1}
.ab-bw-syn{margin:0 0 20px;max-width:64ch}
.ab-bw-syn-lede{margin:0 0 6px;font-size:16.5px;line-height:1.5;color:var(--ab-text);font-weight:500}
.ab-bw-syn-lede[hidden]{display:none}
.ab-bw-syn-head{margin:16px 0 8px;font-size:12px;font-weight:600;letter-spacing:.7px;
  text-transform:uppercase;color:var(--ab-text4)}
.ab-bw-syn-wrap{position:relative}
.ab-bw-syn-body p{margin:0 0 12px;font-size:15px;line-height:1.65;color:var(--ab-text2)}
.ab-bw-syn-body p:last-child{margin-bottom:0}
/* collapsed: about six lines, fading out so it reads as "there is more", not as cut text */
.ab-bw-syn-body.ab-clamped{max-height:11.5em;overflow:hidden}
.ab-bw-syn-body.ab-clamped::after{content:"";position:absolute;left:0;right:0;bottom:0;height:3.5em;
  background:linear-gradient(to bottom,transparent 0%,var(--ab-panel) 85%);pointer-events:none}
.ab-syn-more{margin-top:8px;height:28px;padding:0 10px;font-size:13px}
.ab-syn-more[hidden]{display:none}
.ab-syn-retry{height:28px;padding:0 10px;font-size:13px}
.ab-bw-syn-wait{margin:0;font-size:14px;color:var(--ab-text4);font-style:italic}
/* the recorded reason a conversion stopped, at the top of Overview */
.ab-bw-err{margin:0 0 18px;padding:12px 14px;border-radius:8px;max-width:64ch;
  border:1px solid var(--ab-red-a28);background:var(--ab-red-soft)}
.ab-bw-err-head{margin:0 0 6px;font-size:12px;font-weight:600;letter-spacing:.7px;
  text-transform:uppercase;color:var(--ab-red)}
.ab-bw-err-body{margin:0 0 8px;font-size:14px;line-height:1.55;color:var(--ab-text);
  font-family:ui-monospace,SFMono-Regular,Menlo,monospace;overflow-wrap:anywhere}
.ab-bw-err-hint{margin:0;font-size:13px;line-height:1.5;color:var(--ab-text3)}
.ab-bw-title{font-size:20px;font-weight:600;letter-spacing:-.2px;color:var(--ab-text);overflow-wrap:anywhere}
.ab-bw-author{margin:2px 0 0;font-size:14.5px;color:var(--ab-text3)}
.ab-bw-replace{margin:8px 0 0;font-size:13px;color:var(--ab-amber)}
.ab-repl{display:block;margin-top:3px;font-size:11px;color:var(--ab-text3);white-space:nowrap}
.ab-bw-pills{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;margin:10px 0 0}
.ab-bw-match{display:inline-flex;min-width:0;max-width:100%;font-size:13px;color:var(--ab-text2)}
.ab-bw-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:14px}
.ab-bw-actions .warn{background:var(--ab-amber);border-color:transparent;color:var(--ab-on-amber);
  font-weight:600}
.ab-bw-actions .warn:hover{background:var(--ab-amber);color:var(--ab-on-amber)}
.ab-bw-actions .ab-bw-delete{margin-left:auto}
.ab-bw-tabs{grid-area:tabs;display:flex;gap:2px;border-bottom:1px solid var(--ab-border)}
.ab-bw-tabs [role="tab"]{height:34px;border:none;border-bottom:2px solid transparent;border-radius:0;
  background:none;color:var(--ab-text3)}
.ab-bw-tabs [role="tab"]:hover{background:none;color:var(--ab-text2)}
/* a book waiting on a match decision: the Match tab carries the error colour and a dot */
.ab-bw-tabs [role="tab"].ab-tab-issue{color:var(--ab-red)}
.ab-bw-tabs [role="tab"].ab-tab-issue:hover{color:var(--ab-red)}
.ab-bw-tabs [role="tab"].ab-tab-issue::after{content:"";display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--ab-red);margin-left:7px;vertical-align:middle}
.ab-bw-tabs [role="tab"][aria-selected="true"]{color:var(--ab-text);
  border-bottom-color:var(--ab-accent-bright)}
/* selection must not paint over the flag: a selected problem tab keeps the error colour */
.ab-bw-tabs [role="tab"].ab-tab-issue[aria-selected="true"]{color:var(--ab-red);
  border-bottom-color:var(--ab-red)}
.ab-bw-panel{grid-area:panel;display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:22px;
  align-content:start;padding-top:16px;min-width:0}
.ab-bw-panel[hidden]{display:none}
.ab-bw-panel:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:2px}
.ab-bw-rail{grid-area:rail;min-width:0;border-left:1px solid var(--ab-border);padding-left:20px;
  font-size:14px}
.ab-bw-rail dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:8px 12px}
.ab-bw-rail dt{color:var(--ab-text4)}
.ab-bw-rail dd{margin:0;color:var(--ab-text2);overflow-wrap:anywhere}
.ab-bw-reason{display:block;color:var(--ab-amber);font-size:13px}
.ab-toprow{grid-column:1/-1;display:flex;gap:26px;align-items:flex-start;}
.ab-topcov{flex:none;}
.ab-topmain{flex:1;min-width:0;}
.explain{margin:0 0 14px;}
.explain h4{margin:0 0 6px;font-size:12px;letter-spacing:.6px;text-transform:uppercase;
  color:var(--ab-amber);font-weight:600;}
.explain p{margin:0;color:var(--ab-text2);}
.explain .todo{margin-top:12px;}
.explain .todo h4{color:var(--ab-amber);}
.ab-actrow{display:flex;gap:10px;flex-wrap:wrap;margin:0 0 14px;}
.ab-actrow button{height:36px;padding:0 18px;font-size:14.5px;border-radius:8px;}
.ab-actrow .warn{background:var(--ab-amber);border-color:transparent;
  color:var(--ab-on-amber);font-weight:600;}
.ab-actrow .warn:hover{background:var(--ab-amber);color:var(--ab-on-amber);}
.ab-pinrow{display:flex;gap:10px;align-items:center;flex-wrap:wrap;}
.ab-pinrow input{font:inherit;font-size:14.5px;padding:8px 12px;border-radius:8px;
  border:1px solid var(--ab-border-strong);background:var(--ab-input);color:var(--ab-text);width:240px;}
.ab-pinlab{font-size:14px;color:var(--ab-text3);}
.ab-pinhint{width:100%;font-size:13px;color:var(--ab-text3);}
.ab-pinmatched{font-size:13px;color:var(--ab-text3);}
.ab-meter{display:flex;gap:6px;margin:8px 0 2px;}
.ab-meter span{flex:0 0 92px;text-align:center;font-size:12px;font-weight:700;letter-spacing:.06em;border-radius:6px;padding:4px 0;}
.ab-meter .ab-off{background:var(--ab-surface2);color:var(--ab-text3);}
.ab-meter .ab-on{background:var(--ab-amber);color:var(--ab-on-amber);}
.ab-meterhint{font-size:13px;color:var(--ab-text3);}
.ab-rebanner{grid-column:1/-1;background:var(--ab-amber-soft);border:1px solid var(--ab-amber-a50);
  border-radius:10px;padding:12px 16px;font-size:15.5px;color:var(--ab-amber);margin-bottom:4px;}
.ab-rebanner b{color:var(--ab-amber);}
.ab-alink{color:var(--ab-blue);border-bottom:1px dotted var(--ab-border);text-decoration:none;}
.acts{grid-column:1/-1;display:flex;gap:8px;flex-wrap:wrap;align-items:center;
  border-top:1px solid var(--ab-border);padding-top:14px;}
.acts button{font-size:14px;padding:6px 12px;}
.acts input{font:inherit;font-size:14px;padding:6px 10px;border-radius:8px;
  border:1px solid var(--ab-border-strong);background:var(--ab-input);color:var(--ab-text);}
.dd h4{margin:0 0 8px;font-size:12px;letter-spacing:.6px;text-transform:uppercase;
  color:var(--ab-amber);font-weight:600;}
.dd ul{margin:0;padding-left:16px;}
.dd li{margin:3px 0;color:var(--ab-text2);}
.dd code{color:var(--ab-text2);}

.ab-covbigwrap{position:relative;width:190px;height:190px;border-radius:8px;
  background:var(--ab-surface);border:1px solid var(--ab-border);overflow:hidden;}
.ab-covbigwrap::after{content:"\\266B";position:absolute;inset:0;display:flex;
  align-items:center;justify-content:center;color:var(--ab-text4);font-size:52px;}
.ab-covbigwrap .ab-thumb{position:relative;z-index:1;display:block;width:100%;height:100%;object-fit:cover;background:var(--ab-surface);}
.ab-covpanel{display:flex;align-items:flex-start;}
.ab-editions{grid-column:1/-1;border-top:1px solid var(--ab-border);padding-top:14px;}
.ab-editions .ab-edition{display:flex;align-items:center;gap:12px;padding:6px 0;
  border-bottom:1px solid var(--ab-border-subtle);}
.ab-editions .ab-edition:last-of-type{border-bottom:none}
.ab-editions .ab-edmain{flex:1;min-width:0;display:flex;flex-direction:column;gap:1px;}
.ab-editions .ab-edmain b{font-size:14.5px;font-weight:500;color:var(--ab-text)}
.ab-editions .ab-edsub{font-size:12.5px;color:var(--ab-text3)}
.ab-editions button{height:28px;padding:0 12px;font-size:13px;border-radius:6px;flex:none}
.ab-ev{grid-column:1/-1;border-top:1px solid var(--ab-border);padding-top:14px;max-width:860px;}
/* the deep-link wrappers are grid children of .dd, so they must span it like the block they hold;
   without this the match evidence is squeezed into one 210px column */
.ab-detail-match{grid-column:1/-1;min-width:0;}
.ab-ev h4.ab-evh2{margin-top:18px;}
.ab-evwin{display:flex;gap:14px;align-items:center;background:var(--ab-surface);
  border:1px solid var(--ab-accent-a45);border-radius:8px;padding:12px 14px;}
.ab-evwin .ab-covwrap{width:56px;height:56px;flex:none;}
.ab-evmeta{flex:1;min-width:0;}
.ab-evt{font-size:15px;font-weight:600;color:var(--ab-text);}
.ab-eva{color:var(--ab-text2);font-size:14px;margin-top:2px;}
.ab-evm{color:var(--ab-text3);font-size:12.5px;margin-top:4px;font-family:var(--ab-mono);}
.ab-evscore{flex:none;text-align:right;}
.ab-evv{font-family:var(--ab-mono);font-size:22px;font-weight:600;color:var(--ab-green);}
.ab-evv.ab-mid{color:var(--ab-amber);}
.ab-evl{font-size:11px;letter-spacing:1px;color:var(--ab-text3);text-transform:uppercase;}
.ab-evbars{margin-top:14px;display:grid;grid-template-columns:1fr 1fr;gap:10px 22px;}
.ab-evbar{min-width:0;}
.ab-evlbl{display:flex;justify-content:space-between;font-size:13px;color:var(--ab-text2);margin-bottom:4px;}
.ab-evlbl em{font-style:normal;font-family:var(--ab-mono);color:var(--ab-text3);font-size:12.5px;}
.ab-evtrack{height:5px;border-radius:3px;background:var(--ab-veil-06);overflow:hidden;}
.ab-evtrack i{display:block;height:100%;border-radius:3px;background:var(--ab-green);}
.ab-evtrack i.ab-mid{background:var(--ab-amber);}
.ab-evtrack i.ab-bad{background:var(--ab-red);}
.ab-evtrack i.ab-acc{background:var(--ab-accent);}
.ab-evnote{font-size:12.5px;color:var(--ab-text4);margin-top:4px;}
.ab-evnote b{color:var(--ab-amber);font-weight:600;}
.ab-evrival{display:flex;gap:12px;align-items:center;background:var(--ab-surface2);
  border:1px solid var(--ab-border-subtle);border-radius:8px;padding:10px 12px;margin-top:8px;}
.ab-evrival .ab-evmeta b.ab-evrt{display:block;font-size:14px;font-weight:600;color:var(--ab-text2);
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.ab-evwhy{color:var(--ab-text3);font-size:12.5px;margin-top:2px;}
.ab-evwhy b{color:var(--ab-amber);font-weight:600;}
.ab-edfit{color:var(--ab-green);font-weight:600;}
.ab-evsc{font-family:var(--ab-mono);font-size:13px;color:var(--ab-text3);flex:none;}
.ab-evrival button{height:28px;padding:0 12px;font-size:13px;border-radius:6px;flex:none;}
.ab-ko{display:inline-block;margin-right:6px;padding:0 5px;border:1px solid currentColor;border-radius:4px;
  font-size:11px;font-weight:600;letter-spacing:.5px;text-transform:uppercase;color:var(--ab-amber);
  vertical-align:1px;}
@media (max-width:700px){.ab-evbars{grid-template-columns:1fr;}}
.ab-edit{grid-column:1/-1;border-top:1px solid var(--ab-border);padding-top:14px;}
.ab-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:10px 18px;}
.ab-field{display:flex;flex-direction:column;gap:4px;}
.ab-lab{font-size:12px;letter-spacing:.6px;text-transform:uppercase;color:var(--ab-text3);
  display:flex;align-items:center;gap:6px;}
.ab-in{font:inherit;font-size:14px;padding:7px 10px;border-radius:8px;
  border:1px solid var(--ab-border-strong);background:var(--ab-input);color:var(--ab-text);width:100%;box-sizing:border-box;}
.ab-in:focus{outline:2px solid var(--ab-accent-bright);outline-offset:0;border-color:var(--ab-accent-bright);}
.ab-in::placeholder{color:var(--ab-text4);font-style:italic;}
.ab-reset-general{justify-self:start;max-width:100%;white-space:normal;text-align:left}
.ab-editbar{display:flex;align-items:center;gap:10px;margin-top:12px;}
/* Settings tabs: the library's chip pills; the tab that is on is the indigo pill (the rail's active tint) */
.ab-tabs{margin:14px 0 4px}
.ab-tabs .chip.on{background:var(--ab-accent-soft);border-color:var(--ab-accent-a45);color:var(--ab-text)}
.ab-tabpanel[hidden], .ab-editbar[hidden]{display:none}
.ab-save{font-size:14px;padding:6px 12px;background:var(--ab-accent);border-color:var(--ab-accent);}
.ab-fb{font-size:14px;color:var(--ab-text3);}
.ab-fb.ab-good{color:var(--ab-green-text);}
.ab-fb.ab-bad{color:var(--ab-red);}
.ab-fb.ab-warn{color:var(--ab-amber);}
/* Settings > Watcher: the lines under a test (the folder check), the Check IP row, the preset box */
.ab-test-detail{font-size:14px;color:var(--ab-text3);margin:6px 0 10px;max-width:70ch}
.ab-test-detail p{margin:3px 0}
.ab-test-detail .ab-rule{color:var(--ab-text4)}
.ab-checkip-ip{display:flex;gap:8px;align-items:center;margin:6px 0}
.ab-checkip-ip input{max-width:22ch;font-family:var(--ab-mono, monospace)}
/* Settings > Watcher: where a value comes from - "from the container", or "set here" + a way back */
.ab-src{font-size:12px;font-weight:400;color:var(--ab-text4)}
.ab-src-here{color:var(--ab-text2)}
button.ab-src-reset{height:auto;padding:0;border:none;background:none;font-size:12px;font-weight:400;
  color:var(--ab-accent-bright)}
button.ab-src-reset:hover{background:none;color:var(--ab-text)}
.ab-src-clear{display:inline-flex;align-items:center;gap:5px}
.ab-custom{font-size:11px;font-weight:700;letter-spacing:.5px;text-transform:uppercase;
  color:var(--ab-accent-bright);background:var(--ab-accent-soft);border:1px solid var(--ab-accent-line);border-radius:999px;
  padding:1px 7px;margin-left:8px;vertical-align:1px;}
.ab-custom[hidden]{display:none;}
.ab-ingest-badge{font-size:11px;font-weight:700;letter-spacing:.4px;white-space:nowrap;
  color:var(--ab-blue);background:var(--ab-blue-soft);border:1px solid var(--ab-blue-a35);border-radius:999px;
  padding:1px 7px;margin-left:8px;vertical-align:1px;}
button.ab-lock{margin-left:auto;height:auto;flex:none;display:inline-flex;align-items:center;gap:6px;
  font:600 10.5px var(--ab-sans);letter-spacing:.4px;text-transform:none;
  padding:3px 9px;border-radius:10px;border:none;cursor:pointer;}
button.ab-lock.ab-lock-on{color:var(--ab-green);background:var(--ab-green-soft)}
button.ab-lock.ab-lock-on:hover{color:var(--ab-green);background:var(--ab-green-a22)}
button.ab-lock.ab-lock-off{color:var(--ab-text4);background:var(--ab-veil-04)}
button.ab-lock.ab-lock-off:hover{color:var(--ab-text3);background:var(--ab-veil-07)}
.ab-pinrow button.ab-lock{margin-left:0}
.ab-field.ab-locked .ab-in{border-color:var(--ab-green-a35)}
.ab-hint{color:var(--ab-text3);font-size:12.5px;margin:2px 0 10px;}
.ab-modal:not([hidden]){display:flex;position:fixed;inset:0;z-index:100;
  align-items:center;justify-content:center;}
.ab-modal-backdrop{position:absolute;inset:0;background:var(--ab-shade-60);}
.ab-modal-dialog{position:relative;background:var(--ab-surface);border:1px solid var(--ab-border);
  border-radius:10px;padding:24px;max-width:420px;width:90%;box-shadow:0 12px 40px var(--ab-shade-50);
  /* P8: never taller than the visible viewport (dvh follows the phone's collapsing toolbar; vh is the
     fallback). The title and the actions stay put and the warning between them scrolls, so a long path
     list or browser zoom cannot push the choices off screen. */
  box-sizing:border-box;display:flex;flex-direction:column;
  max-height:calc(100vh - 24px);max-height:calc(100dvh - 24px);}
.ab-modal-dialog h3{font-size:17.5px;font-weight:600;color:var(--ab-text);margin:0 0 12px;flex:none;
  overflow-wrap:anywhere;}
.ab-modal-dialog p{font-size:14.5px;color:var(--ab-text2);margin:0 0 20px;line-height:1.5;
  flex:0 1 auto;min-height:0;overflow-y:auto;overflow-wrap:anywhere;overscroll-behavior:contain;}
.ab-modal-actions{display:flex;flex-wrap:wrap;gap:8px;justify-content:flex-end;flex:none;}
.ab-modal-actions .btn{max-width:100%;height:auto;min-height:30px;padding-top:5px;padding-bottom:5px;
  white-space:normal;overflow-wrap:anywhere;text-align:center;justify-content:center;}
.ab-split-list{flex:0 1 auto;min-height:0;overflow-y:auto;margin:0 0 16px;padding:0;list-style:none;}
.ab-split-list li{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:6px 0;
  border-bottom:1px solid var(--ab-border);}
.ab-split-list input[type=text]{flex:1 1 200px;min-width:0;}
.ab-split-meta{color:var(--ab-text3);font-size:12.5px;}
.ab-modal-dialog.ab-split-dialog{max-width:560px;}
.ab-progsub{font-size:13px;color:var(--ab-text3);text-transform:none;letter-spacing:0;}
.ab-statbar{height:8px;border-radius:99px;background:var(--ab-surface);overflow:hidden;}
.ab-statfill{display:block;height:100%;border-radius:99px;background:var(--ab-accent);}
.ab-empty td{color:var(--ab-text3);padding:14px 10px;}
.ab-hintbox{background:var(--ab-surface);border:1px solid var(--ab-border);
  border-radius:8px;padding:12px 16px;margin-bottom:20px;
  font-size:14px;color:var(--ab-text3);line-height:1.5;}
.ab-hintbox b{color:var(--ab-text2);font-weight:500;}
.ab-setting{display:flex;flex-direction:column;gap:6px;padding:12px 0;
  border-bottom:1px solid var(--ab-border-subtle);}
.ab-setting:last-of-type{border-bottom:none}
.ab-setting-label{display:flex;align-items:center;gap:8px;font-size:14.5px;font-weight:500;color:var(--ab-text)}
.ab-setting-hint{font-size:12.5px;color:var(--ab-text3);line-height:1.4;margin-bottom:2px}
.ab-ipupd-modes{margin:2px 0 6px;padding-left:18px}
.ab-range-wrap{display:flex;align-items:center;gap:10px}
.ab-range-val{font-family:var(--ab-mono);font-size:13px;color:var(--ab-text2);min-width:24px;text-align:right}
input[type=range]{-webkit-appearance:none;appearance:none;height:6px;
  background:var(--ab-veil-08);border-radius:3px;outline:none;flex:1;max-width:300px}
input[type=range]:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:4px}
input[type=range]::-webkit-slider-thumb{-webkit-appearance:none;width:16px;height:16px;
  border-radius:50%;background:var(--ab-accent-bright);cursor:pointer;border:none}
input[type=range]::-moz-range-thumb{width:16px;height:16px;
  border-radius:50%;background:var(--ab-accent-bright);cursor:pointer;border:none}
select.ab-in{font:inherit;font-size:14px;padding:7px 10px;border-radius:8px;
  border:1px solid var(--ab-border-strong);background:var(--ab-input);color:var(--ab-text);max-width:200px}
select.ab-in:focus{outline:2px solid var(--ab-accent-bright);outline-offset:0;border-color:var(--ab-accent-bright)}
input[type=number].ab-in{max-width:100px}
.ab-acct{margin-top:28px;padding-top:4px;border-top:1px solid var(--ab-border)}
.ab-acct-head{font-size:16.5px;font-weight:600;margin:14px 0 4px}
.ab-acct-who{font-size:14px;color:var(--ab-text3);margin-bottom:6px}
.ab-acct-who b{color:var(--ab-text2);font-weight:500}
.ab-acct-form{display:flex;flex-direction:column;gap:8px;padding:14px 0;
  border-bottom:1px solid var(--ab-border-subtle)}
.ab-acct-form:last-of-type{border-bottom:none}
.ab-acct-title{font-size:14.5px;font-weight:500;color:var(--ab-text)}
.ab-acct-lbl{display:flex;flex-direction:column;gap:4px;font-size:12.5px;color:var(--ab-text3)}
.ab-acct-lbl .ab-in{max-width:300px}
.ab-acct-row{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-top:2px}
.ab-keys{list-style:none;margin:6px 0 0;padding:0}
.ab-key{display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px;padding:8px 0;
  border-top:1px solid var(--ab-border-subtle);font-size:13.5px;color:var(--ab-text2)}
.ab-key-name{font-weight:500;color:var(--ab-text);flex:1 1 180px;overflow-wrap:anywhere}
.ab-key-meta{color:var(--ab-text3);font-size:12.5px}
.ab-key-new{margin:8px 0;padding:10px 12px;border:1px solid var(--ab-border-strong);border-radius:8px}
.ab-key-new .ab-in{max-width:none;width:100%;font-family:var(--ab-mono, monospace)}
.ab-abs-panel{margin-top:12px}
.ab-abs-line{font-size:13px;color:var(--ab-text2);padding:4px 0;border-top:1px solid var(--ab-border);overflow-wrap:anywhere}
.ab-abs-line code{font-size:12.5px}
.ab-abs-why{display:block;color:var(--ab-text4);font-size:12.5px}
.ab-abs-bad .ab-abs-why{color:var(--ab-red)}
.ab-pager{display:flex;align-items:center;justify-content:center;flex-wrap:wrap;gap:8px 14px;
  padding:12px 24px 20px;flex:none;font-size:13px;color:var(--ab-text3);}
.ab-pager a.btn{text-decoration:none}
.ab-pager .ab-pager-off{opacity:.45;cursor:default}
.ab-pager-range{font-variant-numeric:tabular-nums;text-align:center}
#ab-toast{position:fixed;right:18px;bottom:18px;z-index:110;max-width:420px;
  background:var(--ab-surface2);border:1px solid var(--ab-amber-a40);border-radius:8px;
  padding:10px 14px;font-size:14px;color:var(--ab-amber);
  opacity:0;transform:translateY(6px);pointer-events:none;
  transition:opacity .15s,transform .15s;}
#ab-toast.on{opacity:1;transform:none}

.ab-series-wrap{padding:18px 24px 24px;display:flex;flex-direction:column;gap:18px}
.ab-series-intro{font-size:14px;color:var(--ab-text3);max-width:1180px;line-height:1.5}
.ab-series-shelf{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:14px;max-width:1180px}
.ab-series-card{background:var(--ab-panel);border:1px solid var(--ab-border);border-radius:10px;
  padding:14px 16px;transition:border-color .3s,box-shadow .3s;scroll-margin:24px}
.ab-series-card.ab-series-flash{border-color:var(--ab-accent-bright);box-shadow:0 0 0 3px var(--ab-accent-line)}
.ab-series-name{font-size:15.5px;font-weight:600;letter-spacing:-.1px;color:var(--ab-text)}
a.ab-series-name{display:block;text-decoration:none;cursor:pointer;border-radius:3px}
a.ab-series-name:hover{color:var(--ab-accent-bright);text-decoration:underline}
a.ab-series-name:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:2px}
.ab-series-sub{color:var(--ab-text3);font-size:12.5px;margin-top:2px}
.ab-series-coming{background:var(--ab-surface2);padding:2px 8px;border-radius:4px}
.ab-series-count{display:flex;flex-wrap:wrap;align-items:baseline;gap:8px;margin:10px 0 12px}
.ab-series-count b{font-family:var(--ab-mono);font-size:20px;font-weight:600;color:var(--ab-text)}
.ab-series-of{color:var(--ab-text4);font-size:13px}
.ab-series-missing{color:var(--ab-amber);background:var(--ab-amber-soft);font-size:11.5px;font-weight:600;
  letter-spacing:.6px;padding:2px 8px;border-radius:4px}
.ab-series-complete{color:var(--ab-green);background:var(--ab-green-soft);font-size:11.5px;font-weight:600;
  letter-spacing:.6px;padding:2px 8px;border-radius:4px}
.ab-series-preference{display:flex;align-items:center;gap:8px;margin:8px 0;font-size:13px}
.ab-series-preference select{color:var(--ab-text);background:var(--ab-surface2);
  border:1px solid var(--ab-border);border-radius:4px;padding:3px 6px}
.ab-series-strip{display:flex;flex-wrap:wrap;gap:5px}
.ab-series-tile{width:34px;height:51px;border-radius:3px;overflow:hidden;position:relative;
  background:var(--ab-surface2);flex:none}
a.ab-series-tile{text-decoration:none;color:inherit;cursor:pointer}
a.ab-series-tile:hover{box-shadow:0 0 0 2px var(--ab-accent-bright)}
a.ab-series-tile:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:2px}
.ab-series-edition{display:flex;flex-direction:column;align-items:center;gap:3px}
.ab-series-edition .ab-series-pill{font-size:10px;white-space:nowrap}
.ab-series-tile img{width:100%;height:100%;object-fit:cover;display:block}
.ab-series-tile img.ab-gone, .ab-series-row img.ab-gone{visibility:hidden}
.ab-series-n{position:absolute;left:0;right:0;bottom:0;font-family:var(--ab-mono);font-size:9.5px;
  color:var(--ab-text);background:var(--ab-shade-55);text-align:center;padding:1px 0}
/* A cover is never a hole: every container that holds a catalogue cover carries .ab-cover-ph - a neutral
   surface with a drawn book on it. The image sits above it and covers it once loaded; a cover that 404s is
   hidden (abCoverFail adds .ab-gone) and the placeholder is what stays. */
.ab-cover-ph{position:relative;display:block;overflow:hidden;background:var(--ab-border-strong)}
.ab-cover-ph::before{content:"";position:absolute;left:50%;top:50%;width:34%;height:44%;box-sizing:border-box;
  transform:translate(-50%,-50%);border:2px solid var(--ab-text3);border-left-width:5px;
  border-radius:2px 3px 3px 2px;opacity:.7}
.ab-cover-ph img{position:relative;z-index:1;display:block;width:100%;height:100%;object-fit:cover;
  background:none}
.ab-cover-ph .ab-series-n{z-index:2}
.ab-disc-cov{width:30px;height:45px;border-radius:3px;flex:none}
.ab-series-cov{width:30px;height:45px;border-radius:3px;flex:none}
.ab-series-tile.ab-series-gap{border:1px dashed var(--ab-amber-a50);background:var(--ab-amber-soft);
  display:flex;align-items:center;justify-content:center}
.ab-series-qn{font-family:var(--ab-mono);font-size:10.5px;color:var(--ab-amber)}
.ab-series-foot{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-top:12px}
.ab-series-link{color:var(--ab-accent-bright);font-size:13px;font-weight:600;text-decoration:none}
.ab-series-link:hover{text-decoration:underline}
.ab-series-dim{color:var(--ab-text4);font-size:12px;font-weight:600}
.ab-series-panel{max-width:1180px;background:var(--ab-panel);border:1px solid var(--ab-border);
  border-radius:10px;padding:16px 18px;scroll-margin:24px}
.ab-series-panel h3{font-size:13px;font-weight:600;letter-spacing:.4px;text-transform:uppercase;
  color:var(--ab-text3);margin:0 0 10px}
.ab-series-row{display:flex;gap:12px;align-items:center;padding:8px 10px;border-radius:8px}
.ab-series-row:nth-child(even){background:var(--ab-surface2)}
.ab-series-seq{font-family:var(--ab-mono);font-size:13px;color:var(--ab-text3);width:34px;flex:none;text-align:right}
.ab-series-meta{flex:1;min-width:0}
.ab-series-t{font-size:14.5px;font-weight:600;letter-spacing:-.1px;color:var(--ab-text)}
.ab-series-m{color:var(--ab-text4);font-size:12px;font-family:var(--ab-mono);margin-top:2px}
.ab-series-pill{font-size:11px;font-weight:600;letter-spacing:.5px;color:var(--ab-amber);
  background:var(--ab-amber-soft);padding:2px 8px;border-radius:4px;flex:none}
.ab-series-pill.ab-series-have{color:var(--ab-green);background:var(--ab-green-soft)}
.ab-series-pill.ab-series-wanted{color:var(--ab-accent-bright);background:var(--ab-accent-soft)}
.ab-series-src{color:var(--ab-text4);font-size:12px;margin:-6px 0 10px}
.ab-series-bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;font-size:12.5px;color:var(--ab-text4);
  margin:0 0 8px}
.ab-series-bar .ab-spacer{flex:1}
.ab-series-bar button{height:28px;padding:0 12px;font-size:12.5px;font-weight:600}
.ab-series-row button{height:28px;padding:0 11px;font-size:12.5px;font-weight:600;flex:none}
.ab-series-kpi{display:flex;gap:18px;flex-wrap:wrap;margin:14px 0 4px}
.ab-series-kpi b{font-family:var(--ab-mono);font-size:17.5px;color:var(--ab-amber)}
.ab-series-kpi span{display:block;font-size:11.5px;letter-spacing:.8px;text-transform:uppercase;
  color:var(--ab-text4);margin-top:2px}
.ab-series-extra{margin-top:10px}
.ab-series-extra summary{cursor:pointer;font-size:12.5px;color:var(--ab-text4);padding:4px 0}
.ab-series-extra summary:hover{color:var(--ab-text2)}
.ab-series-extra .ab-series-row{opacity:.6}
.ab-series-marks{margin-top:12px;font-size:12.5px;color:var(--ab-text4);display:flex;flex-wrap:wrap;
  align-items:center;gap:6px 10px}
.ab-series-marks button{height:22px;padding:0 8px;font-size:12px}
.ab-series-empty{background:var(--ab-surface);border:1px solid var(--ab-border);border-radius:10px;
  padding:16px 18px;font-size:14px;color:var(--ab-text3);max-width:1180px}
.ab-series-hook{grid-column:1/-1;background:var(--ab-surface);border:1px solid var(--ab-accent-a45);
  border-radius:8px;padding:12px 14px;display:flex;gap:14px;align-items:center;flex-wrap:wrap}
.ab-series-hooktxt{flex:1;min-width:200px}
.ab-series-hookname{font-size:14.5px;font-weight:600;color:var(--ab-text)}
.ab-series-hooksub{color:var(--ab-text3);font-size:12.5px;margin-top:2px}
.ab-series-hook .ab-series-strip{max-width:420px}
.ab-series-hook .ab-series-tile{width:30px;height:45px}
.ab-series-hook .ab-series-n{font-size:9px}
.ab-series-hook .ab-series-qn{font-size:10px}
.ab-series-hook .btn{flex:none;text-decoration:none}

.ab-disc-wrap{padding:14px 24px 24px;display:flex;flex-direction:column;gap:14px;max-width:1180px}
.ab-out-gone{color:var(--ab-amber)}
.ab-wiz-open[hidden]{display:none}
.ab-wizcard{flex:none;margin:10px 0;background:var(--ab-surface);border:1px solid var(--ab-accent-a45);
  border-radius:10px;padding:12px 16px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;
  gap:10px 16px;font-size:14px;color:var(--ab-text3);line-height:1.5}
.ab-wizcard-text{flex:1 1 280px;min-width:0}
.ab-wizcard-text b{color:var(--ab-text);font-weight:600}
.ab-wizcard .ab-acct-row{flex-wrap:wrap;margin-top:0}
.ab-wizcard a.btn,.ab-wiz-open a.btn{text-decoration:none}
.ab-wiz-open{flex-wrap:wrap;margin:6px 0 10px}
.ab-wiz-open .ab-acct-who{margin-bottom:0;flex:1 1 220px}
.ab-setup-guide a{color:var(--ab-accent-bright);overflow-wrap:anywhere}
.ab-wiz-form{display:flex;flex-direction:column;gap:10px}
.ab-wiz-choices{border:0;margin:0;padding:0;display:flex;flex-direction:column;gap:8px;min-width:0}
.ab-wiz-choices legend{padding:0;margin-bottom:6px}
.ab-wiz-choice{display:flex;gap:10px;align-items:flex-start;padding:12px 14px;border:1px solid var(--ab-border);
  border-radius:8px;background:var(--ab-surface);cursor:pointer;font-size:14.5px;color:var(--ab-text);min-width:0}
.ab-wiz-choice:hover{border-color:var(--ab-accent-a45)}
.ab-wiz-choice:focus-within{outline:2px solid var(--ab-accent-bright);outline-offset:1px}
.ab-wiz-choice input{margin:3px 0 0;flex:none;width:16px;height:16px;accent-color:var(--ab-accent-bright)}
.ab-wiz-choice b{font-weight:500;display:block;overflow-wrap:anywhere}
.ab-wiz-sub{display:block;font-size:12.5px;color:var(--ab-text3);margin-top:2px;line-height:1.4}
.ab-wiz-outcome{display:flex;flex-direction:column;gap:12px;min-width:0}
.ab-wiz-outcome:focus{outline:2px solid var(--ab-accent-bright);outline-offset:4px;border-radius:6px}
.ab-wiz-outcome:empty{display:none}
.ab-wiz-checks{list-style:none;margin:8px 0 4px;padding:0;display:flex;flex-direction:column;gap:5px}
.ab-wiz-checks li{display:block;position:relative;padding-left:22px;overflow-wrap:anywhere}
.ab-wiz-checks li.ab-good .ab-wiz-glyph{color:var(--ab-green-text)}
.ab-wiz-checks li.ab-bad .ab-wiz-glyph{color:var(--ab-red)}
.ab-wiz-checks li.ab-warn .ab-wiz-glyph{color:var(--ab-amber)}
.ab-wiz-checks li.ab-info .ab-wiz-glyph{color:var(--ab-text3)}
.ab-wiz-glyph{position:absolute;left:0;top:0;width:14px;text-align:center}
.ab-fact{margin:0;display:flex;flex-wrap:wrap;gap:2px 12px;align-items:baseline;min-width:0}
.ab-fact dd{margin:0;min-width:0}
.ab-fact-label{flex:none;min-width:6.5em;font-weight:600;color:var(--ab-text)}
.ab-fact-where{flex:0 1 auto}
.ab-fact-verdict{flex:1 1 16em}
.ab-fact-none{color:var(--ab-text3);font-style:italic}
.ab-wiz-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.ab-wiz-fix{margin:6px 0 2px}
.ab-first{flex:none;margin:10px 0;background:var(--ab-surface);border:1px solid var(--ab-accent-a45);
  border-radius:10px;padding:14px 16px;font-size:14px;color:var(--ab-text3);line-height:1.5;min-width:0}
.ab-first-title{font-size:16px;font-weight:600;margin:0 0 4px;color:var(--ab-text)}
.ab-first-lead{margin:0 0 6px}
.ab-first code{overflow-wrap:anywhere;word-break:break-all}
.ab-first-checks{margin:8px 0 10px}
.ab-wiz-word{color:var(--ab-text);font-weight:600}
.ab-first-fix{display:block;margin-top:2px;color:var(--ab-text2)}
.ab-first-fix b{color:var(--ab-text);font-weight:600}
.ab-first-foot{display:flex;flex-wrap:wrap;align-items:flex-start;gap:10px 14px;min-width:0}
.ab-first-foot .ab-wiz-open{margin:0;flex:1 1 260px;min-width:0}
.ab-first-foot>.btn{flex:none}
.ab-wiz-fix b{color:var(--ab-text)}
.ab-wiz code{overflow-wrap:anywhere}
.ab-wiz .ab-in{width:100%;max-width:420px;box-sizing:border-box}
.ab-wiz select.ab-in{width:auto;max-width:100%}
.ab-wiz .ab-setting[hidden]{display:none}
.ab-wiz .ab-fb,.ab-wiz .ab-test-detail{overflow-wrap:anywhere;min-width:0}
.ab-wiz .ab-test-detail:focus{outline:2px solid var(--ab-accent-bright);outline-offset:2px}
.ab-wiz .ab-src-clear{display:flex;align-items:center;gap:6px;font-size:13px;color:var(--ab-text3)}
.ab-wiz .ab-src-clear[hidden]{display:none}
.ab-wiz{max-width:720px;display:flex;flex-direction:column;gap:14px;min-width:0}
.ab-wiz-steps{display:flex;flex-wrap:wrap;gap:6px;list-style:none;margin:0;padding:0;font-size:14px}
.ab-wiz-steps li{display:flex;align-items:center;gap:6px;padding:4px 10px;border:1px solid var(--ab-border);
  border-radius:99px;color:var(--ab-text3);min-width:0}
.ab-wiz-steps li.ab-on{border-color:var(--ab-accent-a45);background:var(--ab-accent-soft);
  color:var(--ab-text)}
.ab-wiz-steps li.ab-later{color:var(--ab-text4)}
.ab-wiz-steps a{color:var(--ab-text2);text-decoration:none;display:flex;align-items:center;gap:6px;border-radius:4px}
.ab-wiz-steps a:hover{color:var(--ab-accent-bright);text-decoration:underline}
.ab-wiz-steps a:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:2px}
.ab-wiz-n{font-family:var(--ab-mono);font-size:12.5px}
.ab-wiz-title{font-size:16.5px;font-weight:600;margin:4px 0 0;color:var(--ab-text);overflow-wrap:anywhere}
.ab-wiz .ab-hintbox{margin-bottom:0}
.ab-wiz .ab-acct-row{flex-wrap:wrap}
.ab-wiz a.btn{text-decoration:none}
.ab-wiz-ip{font-family:var(--ab-mono);overflow-wrap:anywhere;word-break:break-all}
.ab-wiz-when{margin:4px 0 0;font-size:13px;color:var(--ab-text3)}
.ab-wiz-addr{min-width:0;overflow-wrap:anywhere}
.ab-wiz-group{border:1px solid var(--ab-border);border-radius:8px;margin:0;padding:10px 12px 12px;min-width:0;
  display:flex;flex-direction:column;gap:10px}
.ab-wiz-group legend{padding:0 4px;font-size:14px;color:var(--ab-text2)}
.ab-wiz-next{margin:6px 0 4px;padding-left:20px;display:flex;flex-direction:column;gap:4px}
.ab-wiz textarea.ab-in{max-width:100%;resize:vertical}
.ab-disc-intro{font-size:14px;color:var(--ab-text3);line-height:1.5}
.ab-disc-intro b{color:var(--ab-text2);font-weight:500}
.ab-disc-form{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.ab-disc-form .ab-search{width:280px}
.ab-disc-form .ab-search.ab-disc-author,.ab-disc-form .ab-search.ab-disc-narrator{width:220px}
.ab-disc-people{display:flex;gap:6px 10px;align-items:center;flex-wrap:wrap;font-size:14px;
  color:var(--ab-text3)}
.ab-disc-people .ab-disc-person{min-width:0;max-width:100%}
.ab-disc-panel{background:var(--ab-panel);border:1px solid var(--ab-border);border-radius:10px;padding:14px 16px}
.ab-disc-panel h3{font-size:13px;font-weight:600;letter-spacing:.4px;text-transform:uppercase;
  color:var(--ab-text3);margin:0 0 8px;display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.ab-disc-panel h3:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:3px;
  border-radius:4px}
.ab-disc-panel h3 .ab-wl-total{font-size:12.5px;font-weight:400;letter-spacing:0;text-transform:none;
  color:var(--ab-text3)}
.ab-disc-empty:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:3px;border-radius:4px}
.ab-disc-panel h3 .ab-disc-why{font-size:12.5px;font-weight:400;letter-spacing:0;text-transform:none;color:var(--ab-text4)}
.ab-disc-panel h4{font-size:14px;font-weight:600;color:var(--ab-text2);margin:12px 0 4px}
.ab-disc-panel h4 span{font-weight:400;color:var(--ab-text4);font-size:12.5px;margin-left:6px}
.ab-disc-shead{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:12px 0 4px}
.ab-disc-shead h4{margin:0}
.ab-disc-shead button{height:28px;padding:0 11px;font-size:12.5px;font-weight:600;flex:none}
.ab-disc-row{display:flex;gap:12px;align-items:center;padding:7px 10px;border-radius:8px}
.ab-disc-row:nth-child(even){background:var(--ab-surface2)}
.ab-disc-row img.ab-gone{visibility:hidden}
.ab-disc-meta{flex:1;min-width:0}
.ab-releases{white-space:normal;overflow-wrap:anywhere;margin-top:.5em}
.ab-releases summary{cursor:pointer}
.ab-releases li{margin-block:.5em}
.ab-disc-t{font-size:14.5px;font-weight:600;letter-spacing:-.1px;color:var(--ab-text);
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ab-disc-a{font-size:12.5px;color:var(--ab-text3);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ab-disc-m{color:var(--ab-text4);font-size:12px;font-family:var(--ab-mono);margin-top:1px}
.ab-disc-seq{font-family:var(--ab-mono);font-size:13px;color:var(--ab-text3);width:34px;flex:none;text-align:right}
/* a result's title and cover open the book's window (the Discover book dialog, #ab-disc-book) */
.ab-disc-link{color:inherit;text-decoration:none}
.ab-disc-link:hover{text-decoration:underline}
.ab-disc-link:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:2px;border-radius:3px}
.ab-disc-cov[data-on-click]{cursor:pointer}
.ab-bkm:not([hidden]){display:flex;position:fixed;inset:0;z-index:100;align-items:center;
  justify-content:center;padding:20px;box-sizing:border-box;background:var(--ab-shade-60)}
.ab-bkm-box{position:relative;background:var(--ab-surface);border:1px solid var(--ab-border);
  border-radius:12px;box-shadow:0 12px 40px var(--ab-shade-50);box-sizing:border-box;width:min(680px,100%);
  max-height:calc(100vh - 40px);max-height:calc(100dvh - 40px);overflow-y:auto;overscroll-behavior:contain;
  padding:22px 24px}
.ab-bkm-x{position:absolute;top:14px;right:14px}
.ab-bkm-wait{margin:8px 0;font-size:14px;color:var(--ab-text3)}
.ab-bkm-err{margin:8px 40px 8px 0;font-size:14px;color:var(--ab-red)}
.ab-bk-head{display:flex;gap:16px;align-items:flex-start;margin-right:64px}
.ab-bk-cov{width:96px;height:96px;border-radius:6px;flex:none}
.ab-bk-cov img.ab-gone{visibility:hidden}
.ab-bk-top{min-width:0}
.ab-bk-title{font-size:19px;font-weight:600;letter-spacing:-.2px;color:var(--ab-text);margin:0 0 4px;
  overflow-wrap:anywhere}
.ab-bk-sub{font-size:14px;color:var(--ab-text3);margin-bottom:8px;overflow-wrap:anywhere}
.ab-bk-act{margin-top:8px;min-height:28px}
.ab-bk-facts{display:grid;grid-template-columns:max-content 1fr;gap:4px 14px;margin:16px 0 0;font-size:13.5px}
.ab-bk-facts dt{color:var(--ab-text4)}
.ab-bk-facts dd{margin:0;color:var(--ab-text2);overflow-wrap:anywhere}
.ab-bk-sum{margin-top:16px;font-size:14.5px;line-height:1.55;color:var(--ab-text2)}
.ab-bk-sum p{margin:0 0 10px}
.ab-bk-none{color:var(--ab-text3)}
.ab-disc-pill{font-size:11px;font-weight:600;letter-spacing:.5px;padding:2px 8px;border-radius:4px;flex:none;
  color:var(--ab-text3);background:var(--ab-veil-05)}
.ab-disc-pill.ab-disc-have{color:var(--ab-green);background:var(--ab-green-soft)}
.ab-disc-pill.ab-disc-want{color:var(--ab-accent-bright);background:var(--ab-accent-soft)}
.ab-disc-row button{height:28px;padding:0 11px;font-size:12.5px;font-weight:600;flex:none}
.ab-disc-empty{font-size:14px;color:var(--ab-text3);padding:6px 0}
.ab-disc-state{font-size:14px;color:var(--ab-text3);margin:10px 0 6px}
.ab-disc-state:empty{display:none}
.ab-disc-retry{margin-left:8px}
.ab-disc-genres{display:flex;flex-wrap:wrap;gap:8px}
.ab-disc-genre{height:32px;padding:0 14px;border-radius:16px;border:1px solid var(--ab-border);
  background:var(--ab-panel);color:var(--ab-text2);font:inherit;font-size:13px;font-weight:500;cursor:pointer;
  transition:background .12s,border-color .12s}
.ab-disc-genre:hover{background:var(--ab-surface2);border-color:var(--ab-accent-bright)}
.ab-disc-genre:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:2px}
.ab-disc-genre.on{background:var(--ab-accent-soft);border-color:var(--ab-accent-bright);
  color:var(--ab-accent-bright);font-weight:600}
.ab-disc-stale{opacity:.5;transition:opacity .15s}
.ab-disc-empty.ab-disc-err{color:var(--ab-amber)}
.ab-disc-bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;font-size:12.5px;color:var(--ab-text4)}
.ab-disc-bar b{color:var(--ab-text2);font-weight:500}
.ab-disc-bar .ab-spacer{flex:1}
.ab-disc-bar a{color:var(--ab-accent-bright);text-decoration:none}
.ab-disc-pill.ab-wl-downloading{color:var(--ab-accent-bright);background:var(--ab-accent-soft)}
.ab-disc-pill.ab-wl-downloaded{color:var(--ab-accent-bright);background:var(--ab-accent-soft)}
.ab-disc-pill.ab-wl-in_library{color:var(--ab-green);background:var(--ab-green-soft)}
.ab-disc-pill.ab-wl-not_found{color:var(--ab-amber);background:var(--ab-amber-soft)}
.ab-disc-pill.ab-wl-error{color:var(--ab-red);background:var(--ab-red-soft)}
.ab-wl-note{font-size:12px;color:var(--ab-text3);margin-top:2px;line-height:1.4;overflow-wrap:anywhere}
.ab-wl-note.ab-wl-bad{color:var(--ab-amber)}
.ab-wl-acts{display:flex;gap:6px;flex:none}
.ab-wl-search{font-size:12.5px;color:var(--ab-text2);margin-top:2px;overflow-wrap:anywhere}
.ab-wl-edit{display:flex;gap:6px;align-items:center;margin-top:6px;flex-wrap:wrap}
.ab-wl-edit input{flex:1 1 260px;min-width:160px}
.ab-wl-hint,.ab-wl-err{flex:1 1 100%;margin:0;font-size:12.5px;line-height:1.4;overflow-wrap:anywhere}
.ab-wl-err{color:var(--ab-red)}
.ab-wl-err[hidden]{display:none}
.ab-wl-edit input[aria-invalid="true"]{border-color:var(--ab-red)}
.ab-watch-grid{display:grid;grid-template-columns:max-content 1fr;gap:6px 16px;margin:12px 0;font-size:14px}
.ab-watch-grid dt{color:var(--ab-text3)}
.ab-watch-grid dd{margin:0;color:var(--ab-text2);overflow-wrap:anywhere}
.ab-watch-warn{border-color:var(--ab-amber-a35);background:var(--ab-amber-soft);color:var(--ab-amber);margin:10px 0}
.ab-watch-warn b{color:var(--ab-amber)}
.ab-watch-actions{flex-wrap:wrap}
.ab-watch-setup{margin:12px 0;border:1px solid var(--ab-border-subtle);border-radius:6px;padding:10px}
.ab-watch-setup summary{cursor:pointer;font-weight:600}

/* the hamburger and the drawer scrim exist on every page but only show at <=1080 px; on desktop
   the button is display:none and the scrim carries [hidden], so neither takes any room */
.ab-navbtn{display:none}
.ab-scrim{position:fixed;inset:0;z-index:65;background:var(--ab-shade-55)}
.ab-scrim[hidden]{display:none}

/* <=1080 px: the rail leaves the layout and becomes an off-canvas drawer opened by the hamburger */
@media(max-width:1080px){
  .ab-navbtn{display:inline-flex;flex:none;width:32px;height:32px;padding:0;justify-content:center}
  .ab-navbars,.ab-navbars::before,.ab-navbars::after{display:block;width:16px;height:2px;border-radius:1px;
    background:currentColor;position:relative}
  .ab-navbars::before,.ab-navbars::after{content:"";position:absolute;left:0}
  .ab-navbars::before{top:-5px}
  .ab-navbars::after{top:5px}
  .ab-rail{position:fixed;top:0;bottom:0;left:0;z-index:70;width:min(280px,85vw);overflow-y:auto;
    transform:translateX(-100%);visibility:hidden;box-shadow:none;
    transition:transform .2s ease,visibility 0s linear .2s}
  body.ab-nav-open .ab-rail{transform:none;visibility:visible;box-shadow:8px 0 32px var(--ab-shade-50);
    transition:transform .2s ease}
}
@media(max-width:820px){
  /* no row may grow past the screen: everything that sat on one line may now wrap */
  .ab-controls{flex-wrap:wrap}
  .ab-statsline{flex-wrap:wrap;row-gap:8px}
  .ab-toolbar{flex-wrap:wrap}
  .chip{white-space:nowrap;flex:none}
  .ab-filterbar{flex-basis:100%;grid-template-columns:repeat(3,minmax(0,1fr))}
  .ab-filterbar .ab-search{grid-column:1/-1}
  /* the book window: one column, the details rail under the tabs */
  .dd{grid-template-columns:minmax(0,1fr);grid-template-areas:"head" "tabs" "panel" "rail"}
  .ab-bw-rail{border-left:none;padding-left:0;border-top:1px solid var(--ab-border);padding-top:14px;
    margin-top:18px}
  .ab-books[data-view="list"] .ab-tbl tbody tr.urow{grid-template-columns:30px minmax(0,1fr) 96px 32px}
  .ab-books[data-view="list"] .ab-tbl tbody tr.urow>td.ab-seriescell,
  .ab-books[data-view="list"] .ab-tbl tbody tr.urow>td.ab-match{display:none}
}
/* <=640 px: the phone layout */
@media(max-width:640px){
  /* iOS Safari zooms the whole page when a text box under 16px takes focus, and does not zoom back */
  input:not([type=checkbox]):not([type=radio]):not([type=range]), select, textarea{font-size:17.5px}
  /* top strip: hamburger + title on one line, health pill and version stacked under it */
  .ab-topbar{display:grid;grid-template-columns:auto minmax(0,1fr);align-items:center;gap:8px 10px;
    padding:12px 12px 10px}
  .ab-topbar>*:not(.ab-navbtn):not(h1){grid-column:1/-1;justify-self:start;max-width:100%}
  .ab-topbar h1{min-width:0;overflow-wrap:anywhere}
  .ab-topbar .ab-right:empty{display:none}
  .ab-status{white-space:nowrap}
  .ab-controls{padding:10px 12px 4px;row-gap:8px}
  .ab-controls .ab-note{white-space:normal}
  .ab-queue{margin:10px 12px 0;grid-template-columns:minmax(0,1fr)}
  .ab-queue .ab-qtitle{overflow-wrap:anywhere}
  .ab-queue .ab-qmeta{flex-wrap:wrap;gap:4px 14px}
  .ab-statsline{display:grid;grid-template-columns:minmax(0,1fr) auto;padding:10px 12px 12px}
  .ab-libprog{min-width:0}
  .ab-libprog .ab-libbar{flex:1;width:auto;min-width:0}
  .ab-libprog .ab-libnum{flex:none;white-space:nowrap}
  /* filters: the filter bar, then the view switcher under it */
  .ab-toolbar{flex-direction:column;align-items:stretch;gap:10px;padding:12px 12px 8px}
  .ab-toolbar{min-width:0;max-width:100%;box-sizing:border-box}
  /* the row scrolls inside its own box: without min-width:0 the flex item grows to its content
     (502 px at 390) and the whole .ab-main scrolls sideways instead */
  .chips{flex-wrap:nowrap;overflow-x:auto;-webkit-overflow-scrolling:touch;scrollbar-width:none;
    padding:3px;flex:none;width:100%;min-width:0;max-width:100%;box-sizing:border-box}
  .chips::-webkit-scrollbar{display:none}
  .ab-main:has(.ab-filterbar) .ab-topbar{display:flex;flex-wrap:wrap;gap:4px 8px;padding:8px 12px}
  .ab-main:has(.ab-filterbar) .ab-topbar h1{flex:1 1 calc(100% - 40px)}
  .ab-viewswitch{align-self:flex-end}
  .ab-searchwrap{margin:0;width:100%}
  .ab-search{flex:1;min-width:0;width:auto}
  .ab-clear{flex:none}
  .ab-allclear,.ab-feedline{padding:0 12px 8px}
  .ab-pager{padding:8px 12px 16px}
  .ab-stale{margin:8px 12px 0}
  .ab-bookwin{padding:12px}
  .ab-bookwin-dialog{max-height:calc(100vh - 24px)}
  .ab-bw-head{flex-wrap:wrap;gap:14px}
  .ab-art{width:88px}
  .ab-bw-head .ab-cov.ab-cov-big{width:88px;font-size:26px}
  .ab-bw-actions .ab-bw-delete{margin-left:0}
  /* P8, wishlist rows (the only .ab-disc-row with data-status). The cover, the pill and the actions do not
     shrink, so a long title was squeezed to nothing and clipped to one line, and a failed row lost its
     identity. Here the title takes the line beside the cover and may use two; the pill and the action
     group each get a line of their own under it (the 40 px indent is the cover and its gap); and the
     28 px buttons become 44 px tall, which is what a thumb needs. */
  .ab-disc-wrap{padding:12px 12px 20px}
  .ab-disc-panel{padding:10px}
  .ab-disc-row[data-status]{flex-wrap:wrap;align-items:flex-start;gap:6px 10px;padding:10px 6px}
  .ab-disc-row[data-status] .ab-disc-meta{flex:1 1 calc(100% - 40px)}
  .ab-disc-row[data-status] .ab-disc-t{white-space:normal;overflow-wrap:anywhere;display:-webkit-box;
    -webkit-box-orient:vertical;-webkit-line-clamp:2;line-clamp:2}
  .ab-disc-row[data-status] .ab-disc-a{white-space:normal;overflow-wrap:anywhere}
  .ab-disc-row[data-status] .ab-disc-m{overflow-wrap:anywhere}
  .ab-disc-row[data-status] .ab-disc-pill{margin-left:40px}
  .ab-disc-row[data-status] .ab-wl-acts{flex:1 1 calc(100% - 40px);margin-left:40px;flex-wrap:wrap;gap:8px}
  .ab-disc-row[data-status] button{height:auto;min-height:44px;padding:0 14px;font-size:14px}
  .ab-disc-genre{height:auto;min-height:44px;padding:0 16px;font-size:14px;border-radius:22px}
  /* ux-14, the Discover book dialog (#ab-disc-book). Beside the 96 px cover and inside the 64 px kept
     clear for Close, the title and its action had 54 px at 320 and broke into fragments. Here the cover
     keeps the top line - the only line Close sits on - and the title, subtitle and action take the whole
     width under it; the action button may wrap rather than run past the box. */
  .ab-bk-head{flex-direction:column;gap:12px;margin-right:0}
  .ab-bk-top{align-self:stretch}
  .ab-bk-act .btn{max-width:100%;white-space:normal;height:auto;min-height:30px}
}
/* <=480 px (a 400 px phone): the filter bar is two columns, the view switcher an icon strip, the book
   window the whole screen */
@media(max-width:480px){
  /* the confirm dialog: tighter padding, and the actions one under another at full width */
  .ab-modal-dialog{padding:16px;width:calc(100% - 24px)}
  .ab-modal-actions{flex-direction:column;align-items:stretch}
  .ab-modal-actions .btn{width:100%;min-height:40px}
  .ab-toolbar{flex-wrap:nowrap}
  .ab-viewswitch{flex:none;align-self:stretch;justify-content:center}
  .ab-filterbar{grid-template-columns:1fr 1fr}
  .ab-filterbar .ab-search{grid-column:1/-1}
  .ab-disc-people .ab-disc-person{flex:1 1 100%}
  .ab-viewswitch .ab-vlab{display:none}
  .ab-viewswitch button{padding:0 12px}
  .ab-bookwin{padding:0}
  .ab-bookwin-dialog{inset:0;width:100%;height:100%;max-width:none;max-height:none;border-radius:0;
    position:fixed;border:none}
  .dd{padding:16px 14px 20px}
  .ab-books[data-view="grid"] .ab-tbl tbody{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
}
/* Library rows through 820 px */
@media(max-width:820px){
  /* table: no WHY column - the table becomes blocks and each row a grid; the WHY cell moves
     under the title (the same cell, not a copy) */
  .ab-tablewrap{padding:0 8px 16px}
  .ab-tbl,.ab-tbl tbody{display:block;width:100%}
  .ab-tbl colgroup,.ab-tbl col.ab-col-why{display:none}
  .ab-tbl thead{display:block;position:sticky;top:0;z-index:2;background:var(--ab-bg)}
  .ab-tbl thead tr{display:flex}
  .ab-tbl thead th{position:static;display:none}
  .ab-tbl thead th[data-column]{display:block}
  .ab-tbl thead th[data-column="title"]{flex:1;padding-left:66px}
  .ab-tbl tr[hidden]{display:none!important}
  .ab-tbl tbody tr.urow{display:grid;grid-template-columns:58px minmax(0,1fr) 44px;
    grid-template-rows:auto auto auto;align-items:center}
  .ab-tbl tbody tr.urow>td{display:block;min-width:0;border-bottom:none}
  .ab-tbl tbody tr.urow{border-bottom:1px solid var(--ab-border-subtle)}
  .ab-tbl tbody tr.urow>td.ab-covcell{grid-column:1;grid-row:1/span 2;padding:0 4px 0 10px!important}
  .ab-tbl tbody tr.urow>td.ab-bookcell{grid-column:2;grid-row:1;display:flex;max-width:none;padding-top:8px}
  .ab-tbl tbody tr.urow>td.ab-whycell{grid-column:2;grid-row:2;padding-bottom:8px}
  .ab-tbl tbody tr.urow>td.ab-whycell:empty{padding:0 0 8px}
  /* MATCH moves (it was auto-placed into the 58 px cover column and cut to "Mediu"): its own
     labelled line under the WHY cell, spanning book + actions */
  .ab-tbl tbody tr.urow>td.ab-match{grid-column:2/-1;grid-row:3;display:flex;align-items:baseline;
    gap:6px;padding:0 10px 8px 8px;margin-top:-4px;overflow:hidden}
  .ab-tbl tbody tr.urow>td.ab-statuscell + td.ab-match{grid-row:2;margin-top:0}
  /* the status pill: its own line under the match (LIBRARY-REDESIGN: status is a column) */
  .ab-tbl tbody tr.urow>td.ab-statuscell{grid-column:2/-1;grid-row:4;padding:0 10px 8px 8px}
  /* the list renderer places its cells itself */
  .ab-books[data-view="list"] .ab-tbl tbody tr.urow>td{grid-column:auto;grid-row:auto;padding-top:0}
  .ab-tbl tbody tr.urow>td.ab-match::before{content:"Match";flex:none;font-size:12px;
    text-transform:uppercase;letter-spacing:.04em;color:var(--ab-text3)}
  .ab-tbl tbody tr.urow>td.ab-match:empty{display:none}
  .ab-tbl tbody tr.urow>td.ab-match .ab-match-in{flex:0 1 auto;min-width:0}
  .ab-tbl tbody tr.urow>td.ab-actcol{grid-column:3;grid-row:1/span 2;width:auto}
  .ab-bookcell .ab-btitle{white-space:normal;overflow-wrap:anywhere;display:-webkit-box;
    -webkit-box-orient:vertical;-webkit-line-clamp:2}
  .ab-tbl .ab-why{flex-wrap:wrap;white-space:normal;column-gap:8px}
  .ab-tbl .ab-why .ab-why-sub{margin-left:0;white-space:normal;overflow-wrap:anywhere}
  .ab-tbl tbody tr.ab-group,
  .ab-tbl tbody tr.ab-empty{display:block}
  .ab-tbl tbody tr.ab-group>td,
  .ab-tbl tbody tr.ab-empty>td{display:block;width:100%}
}
/* The book window on phones */
@media(max-width:640px){
  .ab-series-row{flex-wrap:wrap}
  .ab-series-meta{flex:1 1 calc(100% - 104px);overflow-wrap:anywhere}
  /* one column: header, tabs, the open tab, the details rail */
  .dd{display:block;padding:14px 12px 16px;overflow-wrap:anywhere}
  .dd>*+*{margin-top:14px}
  .ab-bw-panel{display:block}
  .ab-bw-panel>*+*{margin-top:18px}
  .ab-toprow{display:block}
  .ab-toprow::after{content:"";display:table;clear:both}
  .ab-topcov{float:left;margin:0 10px 6px 0}
  .ab-topcov .ab-covbigwrap{width:88px;height:88px}
  .ab-topcov .ab-covbigwrap::after{font-size:26px}
  .ab-topmain{display:block}
  .ab-actrow{clear:both;flex-direction:column;align-items:stretch}
  .ab-actrow button{width:100%;justify-content:center}
  .ab-pinrow{flex-direction:column;align-items:stretch}
  .ab-pinrow input{width:100%}
  .ab-pinrow button{width:100%;justify-content:center}
  .ab-pinrow button.ab-lock{width:auto;align-self:flex-start}
  .ab-meter span{flex:1 1 0;min-width:0}
  .ab-evwin,.ab-evrival{flex-wrap:wrap}
  .ab-evmeta{flex:1 1 160px}
  .acts .btn.danger{margin-left:0!important}
}
@media(prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
"""

# <=1080 px the rail is an off-canvas drawer; the hamburger in the top strip opens it. Every page
# carries this. Above 1080 px the rail is the plain sidebar and none of this does anything.
# P5: the page carries no inline handler and no executable inline script, so the Content-Security-Policy
# can say script-src 'self'. What an onclick="abNav(false)" used to do, data-on-click="abNav(false)" still
# says: this script reads the attribute at the moment of the event, walking from the target up through its
# ancestors the way a bubbling event does. It is not eval: the text is parsed by hand into a function name
# and literal arguments (this, event, this.value, 'text', 12, true, false, null), and only an app-owned name
# may be called.
DELEGATE_SCRIPT = r"""
// ---- delegated handlers (P5) ------------------------------------------------------------------
// data-on-click / -change / -input / -keydown / -submit / -error = "fn(arg, ...)"
// data-stop-click        = stop the walk here (what event.stopPropagation() did on this element)
// data-prevent-submit    = cancel the browser's own submit (what "...; return false" did)
// A submit handler that returns false cancels the submit (what an inline "return fn(this)" did). Only submit:
// an inline click handler's return value was ignored unless it said return.
const AB_ACTION_NAME = /^(?:ab[A-Z][A-Za-z0-9_]*|act|dry|stop_now|unitDelete|unitRedownload)$/;
const AB_CALL_TEXT = /^\s*([A-Za-z_$][A-Za-z0-9_$]*)\s*\(([\s\S]*)\)\s*;?\s*$/;
// the only bare words an argument may be; anything else (an expression, a second statement) is not a call
const AB_WORD = /^(?:this|event|this\.value|true|false|null|undefined|-?[0-9]+(?:\.[0-9]+)?)$/;
const AB_DELEGATED = ['click', 'change', 'input', 'keydown', 'submit'];
const abCallCache = new Map();
// The element whose data-on-* attribute is running right now: what currentTarget was for an inline handler.
let abCurrentTarget = null;
function abSplitArgs(text) {
  const out = [];
  const n = text.length;
  let i = 0;
  while (i < n) {
    while (i < n && /\s/.test(text[i])) i++;
    if (i >= n) break;
    const q = text[i];
    if (q === "'" || q === '"') {
      let val = '';
      i++;
      while (i < n && text[i] !== q) {
        if (text[i] === '\\' && i + 1 < n) i++;
        val += text[i++];
      }
      if (i >= n) return null;
      i++;
      out.push({s: val});
    } else {
      let j = i;
      while (j < n && text[j] !== ',') j++;
      const word = text.slice(i, j).trim();
      if (!AB_WORD.test(word)) return null;
      out.push({w: word});
      i = j;
    }
    while (i < n && /\s/.test(text[i])) i++;
    if (i < n) {
      if (text[i] !== ',') return null;
      i++;
    }
  }
  return out;
}
function abParseCall(text) {
  if (abCallCache.has(text)) return abCallCache.get(text);
  let call = null;
  const m = AB_CALL_TEXT.exec(text);
  if (m && AB_ACTION_NAME.test(m[1])) {
    const args = abSplitArgs(m[2]);
    if (args) call = {name: m[1], args: args};
  }
  abCallCache.set(text, call);
  return call;
}
function abArgValue(a, el, ev) {
  if ('s' in a) return a.s;
  switch (a.w) {
    case 'this': return el;
    case 'event': return ev;
    case 'this.value': return el.value;
    case 'true': return true;
    case 'false': return false;
    case 'null': return null;
    case 'undefined': return undefined;
  }
  return Number(a.w);
}
// a read-only box that selects its text when clicked
function abSelectSelf(el) {
  if (el && el.select) el.select();
}
function abReport(err) {
  if (window.reportError) window.reportError(err);
  else setTimeout(function () { throw err; });
}
function abDelegate(ev) {
  const attr = 'data-on-' + ev.type;
  const stopAttr = 'data-stop-' + ev.type;
  let el = ev.target;
  if (el && el.nodeType !== 1) el = el.parentElement;
  for (; el && el.getAttribute; el = el.parentElement) {
    const text = el.getAttribute(attr);
    // a disabled control never gets its own click, so neither does something drawn inside it
    if (text !== null && !el.disabled) {
      const call = abParseCall(text);
      const fn = call && window[call.name];
      if (typeof fn !== 'function') {
        abReport(new Error('no such handler: ' + text));
      } else {
        if (el.hasAttribute('data-prevent-' + ev.type)) ev.preventDefault();
        const before = abCurrentTarget;
        abCurrentTarget = el;
        try {
          const result = fn.apply(window, call.args.map(function (a) { return abArgValue(a, el, ev); }));
          if (result === false && ev.type === 'submit') ev.preventDefault();
        } catch (err) {
          abReport(err);
        } finally {
          abCurrentTarget = before;
        }
      }
    }
    // an error event does not bubble: only the element it happened on
    if (ev.type === 'error' || el.hasAttribute(stopAttr)) break;
  }
}
AB_DELEGATED.forEach(function (type) { document.addEventListener(type, abDelegate); });
// error does not bubble, so it is caught on the way down
document.addEventListener('error', abDelegate, true);
// A cover that failed before this deferred script ran has already fired (and lost) its error event
document.querySelectorAll('img[data-on-error]').forEach(function (img) {
  if (img.complete && img.naturalWidth === 0 && img.getAttribute('src')) {
    abDelegate({type: 'error', target: img});
  }
});
// Per-request values the page sends as <script type="application/json" id="ab-data">: not executable, so the
// policy has no quarrel with it. Each AB_* key becomes the window.AB_* the page code reads.
(function () {
  const el = document.getElementById('ab-data');
  if (!el) return;
  let data = {};
  try { data = JSON.parse(el.textContent || '{}'); } catch (e) { return; }
  Object.keys(data).forEach(function (k) { if (/^AB_[A-Z_]+$/.test(k)) window[k] = data[k]; });
})();
"""

NAV_SCRIPT = """
// KEEP YOUR PLACE: every page re-renders when a scan or the background series refresh moves the
// revision, and a bare reload threw the reader back to the top - mid-panel after "Show the N
// missing", mid-list after Add to wishlist (2026-12-06). Save where you are, put it back after.
// Lives in NAV_SCRIPT because every page loads that one script.
// F04: the delete / layout-move confirmation is <div id="ab-modal" hidden>, not a <dialog>, and its
// focus sits on a button, so neither test below saw it. abHoldReload is set by a confirmed action and
// holds every background reload off until that action has done its own.
let abHoldReload = false;
const SEARCH_KEY = 'audiobind_query';
function abModalOpen() {
  const modal = document.getElementById('ab-modal');
  return abHoldReload || !!(modal && !modal.hidden);
}
// F12: aria-modal only asks a screen reader to stay in the dialog, and the Tab handlers below only see a
// Tab pressed inside the page - Tab back from the address bar, a screen reader's browse mode or find-in-page
// still reached the page behind the permanent-delete confirm. While a window is open, everything outside it
// is made inert: walking up from the window to <body>, every sibling at each level. The Discover book window
// and the wishlist confirm sit INSIDE <main>, so inerting <main> alone would disable them too. Topmost first:
// the confirm (#ab-modal) can open over the book window. Every open and close calls this, and a close calls
// it BEFORE handing focus back, because focus() on an inert element does nothing.
const AB_MODAL_IDS = ['ab-split', 'ab-modal', 'ab-disc-book', 'ab-bookwin'];
let abInerted = [];
function abInertSync() {
  abInerted.forEach(el => { el.inert = false; });
  abInerted = [];
  const top = AB_MODAL_IDS.map(id => document.getElementById(id)).find(el => el && !el.hidden);
  for (let el = top; el && el.parentElement && el !== document.body; el = el.parentElement) {
    Array.from(el.parentElement.children || []).forEach(sib => {
      // the toast stays live: "deleting permanently..." is said while the confirm is still open
      if (sib === el || sib.inert || sib.tagName === 'SCRIPT' || sib.id === 'ab-toast') return;
      sib.inert = true;
      abInerted.push(sib);
    });
  }
}
function abPlaceLocked() {
  const el = document.activeElement;
  return abModalOpen() || !!document.querySelector('dialog[open]') ||
    !!(el && /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));
}
// the library page scrolls inside <main class="ab-main">, not the window: window.scrollY is
// always 0 there, so the place has to come from that element's own scrollTop
function abScrollBox() {
  return document.querySelector('main.ab-main');
}
function abKeepPlace() {
  const box = document.getElementById('ab-search');
  const scroller = abScrollBox();
  try {
    sessionStorage.setItem('abPlace', JSON.stringify({
      y: Math.round((scroller ? scroller.scrollTop : window.scrollY) || 0),
      open: Array.from(document.querySelectorAll('details[open][id]')).map(d => d.id),
      query: box ? box.value : undefined
    }));
  } catch (e) {}
}
function abReloadKeepPlace() {
  if (abPlaceLocked()) return;  // a window is open or a box has focus: never yank it away
  abKeepPlace();
  location.reload();
}
// P7: the one status poller. A setInterval fires whether or not the last request came back, in a tab
// nobody is looking at, against a server that may be down. This one schedules the NEXT poll only after
// the previous one has settled, does nothing while the tab is hidden, and spaces polls out while nothing
// is happening: run() resolves 'active' (something is running or changed) or 'idle', and rejects when the
// poll failed. Each idle answer doubles the wait and so does each failure, from `base` up to `ceiling`
// (30 s); an active answer goes back to `base`; coming back to the tab polls at once.
//
// P8: a frozen bar looks like a stuck job when the connection is what died. Three failed polls in a row put
// a persistent notice on the page - when it last heard from Audiobind, and Retry - and the first answer that
// arrives clears it. The notice never says the job failed: from here nobody knows.
const AB_STALE_AFTER = 3;
let abStaleTimer = 0;
function abStaleEl() {
  let el = document.getElementById('ab-stale');
  if (el) return el;
  el = document.createElement('div');
  el.id = 'ab-stale';
  el.className = 'ab-stale';
  el.setAttribute('role', 'status');
  el.hidden = true;
  const text = document.createElement('span');
  text.className = 'ab-stale-text';
  const retry = document.createElement('button');
  retry.type = 'button';
  retry.className = 'btn';
  el.append(text, retry);
  const main = document.querySelector('main') || document.body;
  const head = main.querySelector('header');
  if (head && head.parentNode === main) head.after(el); else main.prepend(el);
  return el;
}
function abAgo(ms) {
  const minutes = Math.round(Math.max(0, ms) / 60000);
  if (minutes < 1) return 'less than a minute ago';
  if (minutes < 60) return minutes + (minutes === 1 ? ' minute ago' : ' minutes ago');
  const hours = Math.round(minutes / 60);
  return hours + (hours === 1 ? ' hour ago' : ' hours ago');
}
// what: "Progress" / "Suggestions"; since: ms timestamp of the last answer that arrived; retry: asks again
function abStaleShow(what, since, retry) {
  const el = abStaleEl();
  const text = el.querySelector('.ab-stale-text');
  const button = el.querySelector('button');
  const paint = () => {
    text.textContent = what + ' is not updating. Last updated ' + abAgo(Date.now() - since) +
      '. The connection to Audiobind may have dropped \\u2013 a job in progress is not necessarily stuck.';
    text.title = 'Last answer at ' + new Date(since).toLocaleTimeString();
  };
  button.textContent = 'Retry';
  button.disabled = false;
  button.onclick = () => { button.disabled = true; button.textContent = 'Retrying\\u2026'; retry(); };
  el.hidden = false;
  // the age keeps counting while the notice is up: one timer, re-armed by itself, gone when it is cleared
  clearTimeout(abStaleTimer);
  const again = () => { paint(); abStaleTimer = setTimeout(again, 15000); };
  again();
}
function abStaleClear() {
  clearTimeout(abStaleTimer);
  abStaleTimer = 0;
  const el = document.getElementById('ab-stale');
  if (el) el.hidden = true;
}
function abPollStart(run, base, ceiling) {
  const top = ceiling || 30000;
  let timer = null, running = false, quiet = 0, fails = 0, lost = 0;
  let lastOk = Date.now();  // the page was built from the server's answer a moment ago
  const arm = ms => {
    if (timer) clearTimeout(timer);
    timer = document.hidden ? null : setTimeout(go, ms);
  };
  function go() {
    timer = null;
    if (running || document.hidden) return;
    running = true;
    Promise.resolve().then(run).then(
      outcome => {
        fails = 0; lost = 0; lastOk = Date.now();
        quiet = outcome === 'idle' ? quiet + 1 : 0;
        abStaleClear();
      },
      () => {
        fails += 1; lost += 1;
        if (lost >= AB_STALE_AFTER) abStaleShow('Progress', lastOk, () => go());
      }
    ).then(() => {
      running = false;
      arm(Math.min(top, base * Math.pow(2, fails || quiet)));
    });
  }
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { if (timer) clearTimeout(timer); timer = null; return; }
    quiet = 0;
    fails = 0;
    if (!running) { if (timer) clearTimeout(timer); go(); }
  });
  arm(base);
  return {poll: go};
}
function abRestorePlace() {
  let place = null;
  try { place = JSON.parse(sessionStorage.getItem('abPlace') || 'null'); } catch (e) { place = null; }
  if (!place) return;
  try { sessionStorage.removeItem('abPlace'); } catch (e) {}
  const box = document.getElementById('ab-search');
  if (box && typeof place.query === 'string') {
    box.value = place.query;
    try { sessionStorage.setItem(SEARCH_KEY, box.value); } catch (e) {}
  }
  (place.open || []).forEach(id => { const d = document.getElementById(id); if (d) d.open = true; });
  if (!place.y) return;  // top of the page is where it already is: nothing to put back
  const scroller = abScrollBox();
  if (scroller) {
    scroller.scrollTop = place.y;
    requestAnimationFrame(() => { scroller.scrollTop = place.y; });  // covers late-arriving covers
    return;
  }
  if ('scrollRestoration' in history) history.scrollRestoration = 'manual';
  window.scrollTo(0, place.y);
  requestAnimationFrame(() => window.scrollTo(0, place.y));  // covers late-arriving covers
}
document.addEventListener('DOMContentLoaded', abRestorePlace);
// F05: an outcome a reload follows (a delete's "what was kept, and why") was shown for 500 ms and
// lost; the action saves it as abFlash and the next page shows it again
function abShowFlash() {
  let text = '';
  try { text = sessionStorage.getItem('abFlash') || ''; sessionStorage.removeItem('abFlash'); } catch (e) {}
  if (text && typeof abToast === 'function') abToast(text);
}
document.addEventListener('DOMContentLoaded', abShowFlash);

// The daemon being unreachable is the one failure almost every button shares, so it is a
// single sentence that ends with the next step. A toast that says only what broke leaves the
// operator reloading an app that is genuinely down.
// ux-7: it lived in the Library script only, so a failed Want / Retry / Remove on the Series and
// Discover pages threw a ReferenceError inside its .catch - the button stayed disabled and no
// toast explained why. Every page loads NAV_SCRIPT, so the sentence is declared here, once.
const AB_DOWN = 'Could not reach the daemon. Check the Audiobind container is running, then reload this page.';

// A session that ends while a page is open makes every API call answer 401 "Your session has ended. Sign in again to continue.".
// Most buttons would toast that bare phrase (a few already redirect); one wrapper sends them all to the
// sign-in page instead, so the next step is on screen rather than a status line to decode.
(function () {
  const native = window.fetch;
  if (!native) return;
  window.fetch = function () {
    return native.apply(this, arguments).then(function (r) {
      if (r.status === 401 && !window.abSignedOut) { window.abSignedOut = true; location.href = '/login'; }
      return r;
    });
  };
})();
// A request that cannot hang. The Set up downloading guide and the dismiss on the Watcher card send every call
// through abFetchTimed: a connection that never answers ends in a rejection after AB_FETCH_TIMEOUT_MS, so
// the button comes back and the page says so, instead of reading "saving..." for ever. It goes through the
// wrapper above, so a 401 still sends the person to sign in. Resolves {ok, status, body} for ANY answer the
// server gives (body is {} when it was not JSON); rejects with abKind 'timeout' or 'network' when none came.
// The timer covers the body too and is cleared in a finally, whatever happened.
const AB_FETCH_TIMEOUT_MS = 20000;
function abFetchTimed(url, payload) {
  const ctl = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; ctl.abort(); }, AB_FETCH_TIMEOUT_MS);
  return fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'},
                     body: JSON.stringify(payload), signal: ctl.signal})
    .then(r => r.json().then(b => b, () => { if (timedOut) throw new Error('aborted'); return null; })
      .then(b => ({ok: r.ok && !!b && b.ok !== false, status: r.status, body: b || {}})))
    .catch(() => {
      const err = new Error(timedOut ? 'timeout' : 'network');
      err.abKind = timedOut ? 'timeout' : 'network';
      throw err;
    })
    .finally(() => clearTimeout(timer));
}
// What to say when abFetchTimed gave up with no answer. A timeout does NOT say the change failed, and does
// not say it worked: the server may have stored it.
function abFetchProblem(err) {
  if (err && err.abKind === 'timeout') {
    return 'No answer from Audiobind after 20 seconds. If you changed something, it may or may not have ' +
      'been saved: check again before pressing this a second time.';
  }
  return 'Could not reach Audiobind: the connection failed before an answer came back. Check that it is ' +
    'running, then try again.';
}
// What to say when the server did answer, but with an error: its own words when it gave some.
function abHttpProblem(res) {
  return (res.body && res.body.error) ||
    ('Audiobind answered with an error (HTTP ' + res.status + ') and gave no reason.');
}
// Switch a button, and the others in its form, off while a request is in flight and back on afterwards.
function abBusy(btn, on) {
  if (!btn) return;
  (btn.form ? Array.from(btn.form.querySelectorAll('button')) : [btn]).forEach(b => { b.disabled = on; });
}
// Go to a page after a saved answer. When only the #fragment differs the browser does not load anything, so
// the label would read "saving..." for ever: load it ourselves.
function abGo(url) {
  const same = url.split('#')[0] === location.pathname + location.search;
  location.href = url;
  if (same) location.reload();
}
const abNavMq = window.matchMedia('(max-width:1080px)');
function abNavParts() {
  return {rail: document.querySelector('.ab-rail'), btn: document.querySelector('.ab-navbtn'),
          scrim: document.querySelector('.ab-scrim')};
}
function abNav(open) {
  const p = abNavParts();
  if (!p.rail || !p.btn) return;
  const was = document.body.classList.contains('ab-nav-open');
  open = !!open && abNavMq.matches;
  document.body.classList.toggle('ab-nav-open', open);
  p.btn.setAttribute('aria-expanded', open ? 'true' : 'false');
  if (abNavMq.matches) p.rail.setAttribute('aria-hidden', open ? 'false' : 'true');
  if (p.scrim) p.scrim.hidden = !open;
  if (open) {
    const first = p.rail.querySelector('.ab-rail-item.ab-active') || p.rail.querySelector('a, button');
    if (first) setTimeout(() => first.focus(), 0);  // after visibility flips, so it is focusable
  } else if (was) {
    p.btn.focus();
  }
}
(function () {
  const p = abNavParts();
  if (!p.rail) return;
  p.rail.id = p.rail.id || 'ab-rail';
  function sync() {
    document.body.classList.remove('ab-nav-open');
    if (p.btn) p.btn.setAttribute('aria-expanded', 'false');
    if (p.scrim) p.scrim.hidden = true;
    if (abNavMq.matches) p.rail.setAttribute('aria-hidden', 'true');
    else p.rail.removeAttribute('aria-hidden');
  }
  sync();
  if (abNavMq.addEventListener) abNavMq.addEventListener('change', sync); else abNavMq.addListener(sync);
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && document.body.classList.contains('ab-nav-open')) { e.preventDefault(); abNav(false); }
  });
  // An open confirm dialog keeps Tab inside itself: focus must not wander onto the page behind it,
  // where a stray Enter would press a button the dialog is not asking about.
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Tab') return;
    const modal = document.getElementById('ab-modal');
    if (!modal || modal.hidden) return;
    const stops = [...modal.querySelectorAll('button:not([disabled])')];
    if (!stops.length) return;
    const at = stops.indexOf(document.activeElement);
    const next = e.shiftKey ? (at <= 0 ? stops.length - 1 : at - 1) : (at === stops.length - 1 ? 0 : at + 1);
    e.preventDefault();
    stops[next].focus();
  });
  p.rail.addEventListener('click', function (e) {
    if (e.target.closest && e.target.closest('a[href]') && document.body.classList.contains('ab-nav-open')) abNav(false);
  });
})();
"""
NAV_SCRIPT = DELEGATE_SCRIPT + NAV_SCRIPT

SCRIPT = """
// The button a top-bar click came from. The delegated data-on-click handlers call these synchronously, so
// the event in flight is still the click and abCurrentTarget is the element that carried the attribute
// (Safari does not focus a clicked button, so document.activeElement is not enough).
function abClickedButton() {
  const ev = window.event;
  const t = abCurrentTarget || (ev && (ev.currentTarget || ev.target));
  return (t && t.closest) ? t.closest('button') : null;
}
// Every top-bar control posts the same way: the clicked button says "working..." while the daemon
// answers, and a refusal or an unreachable daemon is said out loud and the button comes back -
// never a reload into a page that looks as if nothing was clicked.
function abControl(payload, delay, btn) {
  const html = btn ? btn.innerHTML : '';
  if (btn) { btn.disabled = true; btn.textContent = 'working\\u2026'; }
  const undo = () => { if (btn) { btn.disabled = false; btn.innerHTML = html; } };
  fetch('/api/control', {method:'POST', headers:{'Content-Type':'application/json'},
                        body: JSON.stringify(payload)})
    .then(r => {
      if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
      return abJson(r).then(res => ({ok: r.ok, res: res}));
    })
    .then(out => {
      if (!out.ok) { undo(); abToast(out.res.error || 'that did not work'); return; }
      setTimeout(() => location.reload(), delay);
    })
    .catch(err => {
      if (String(err && err.message) === 'signed out') return;
      undo();
      abToast(AB_DOWN + ' Nothing was changed.');
    });
}
function abFailedProgress(btn, current, total) {
  btn.textContent = 'Re-checking ' + current + ' of ' + total + '…';
}
function abFailedSummary(results) {
  const matched = results.filter(r => r.matched).length;
  const skipped = results.filter(r => r.reason).length;
  return 'Re-checked ' + results.length + ': ' + matched + ' now match, ' +
    (results.length - matched - skipped) + ' still no match, ' + skipped + ' skipped';
}
async function abFailed(btn) {
  const rows = JSON.parse(btn.dataset.rows);
  const titles = rows.slice(0,10).map(r => r.title);
  if (rows.length > 10) titles.push('and ' + (rows.length - 10) + ' more');
  if (!confirm(btn.textContent + '? No books will be converted.\\n\\n' + titles.join('\\n'))) return;
  const label = btn.textContent;
  window.abChecking = btn;
  // Wake an idle tab's existing poller so it won't wait up to 30 seconds for progress.
  abLibraryPoll.poll();
  btn.disabled = true;
  abFailedProgress(btn, 1, rows.length);
  try {
    const response = await fetch('/api/recheck-failed', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({rows:rows.map(({path,revision}) => ({path,revision}))})});
    const result = await response.json();
    if (!response.ok) { abToast(result.error); return; }
    const page = await fetch(location.href, {cache:'no-store'});
    const doc = new DOMParser().parseFromString(await page.text(), 'text/html');
    const data = JSON.parse(doc.getElementById('ab-data').textContent);
    for (const selector of ['#ab-body','#ab-f-status','#ab-f-series','#ab-failed-strip','.ab-statsline']) {
      const old = document.querySelector(selector), fresh = doc.querySelector(selector);
      if (old && fresh) old.replaceWith(fresh);
    }
    document.getElementById('ab-steps').dataset.list = doc.getElementById('ab-steps').dataset.list;
    const pager = document.querySelector('.ab-pager'), next = doc.querySelector('.ab-pager');
    if (pager) pager.remove();
    if (next) document.getElementById('ab-books').after(next);
    Object.assign(window, data);
    lastCounts = null;
    abApplyView();
    for (const count of doc.querySelectorAll('[id^="ab-rail-"].ab-count')) {
      const live = document.getElementById(count.id);
      if (live) live.textContent = count.textContent;
    }
    const skipped = result.results.filter(r => r.reason);
    if (skipped.length) {
      const details = document.createElement('details');
      const heading = document.createElement('summary');
      heading.textContent = skipped.length + ' skipped';
      details.append(heading);
      for (const row of skipped) {
        const line = document.createElement('p');
        line.textContent = row.path + ' — ' + row.reason;
        details.append(line);
      }
      document.getElementById('ab-failed-strip').append(details);
    }
    abToast(abFailedSummary(result.results));
  } catch (e) {
    abToast('Could not confirm the results. Refresh the Library before trying again.');
  } finally {
    window.abChecking = null;
    btn.disabled = false;
    btn.textContent = label;
  }
}
function act(action) {
  if (action === 'recheck' && !confirm(
      'Re-match every book against Audible?\\n\\n' +
      'This re-checks every book in the library, including ones already decided, and can take a while. ' +
      'Books that are already converted are left alone; a book that now passes your auto-convert rules ' +
      'starts converting.')) return;
  abControl({action: action}, 250, abClickedButton());
}
function stop_now() {
  if (!confirm('Stop the current conversion?\\n\\nThe partial file is discarded and the book is retried later. ' +
               'Conversions stay paused until you press Resume.')) return;
  abControl({action: 'stop'}, 500, abClickedButton());
}
function dry(on) {
  abControl({action: 'dry_run', value: on}, 250, abClickedButton());
}
// Retry now / Convert anyway / Choose the exact Audible edition, from a detail panel or a table row:
// each of those carries data-path, so the nearest one names the book
// A manual action answers at once and works on a thread, so a refusal that lands two seconds later
// used to vanish: the button said "queued", the page reloaded, and nothing ever named the reason.
// This waits for the book's state to actually move, says what happened, and only then reloads.
function abUnitOutcome(u) {
  const note = (u.note || '').trim();
  const first = note.split('. ')[0];
  if (u.status === 'converted') return 'Converted - it is in your library.';
  if (u.status === 'converting' || u.status === 'queued') return 'Converting now - this can take a while.';
  if (note) return u.status + ' - ' + first + (/[.!?]$/.test(first) ? '' : '.');
  return 'Finished: ' + u.status + '.';
}
function abSettleUnit(path, done) {
  let before = null;
  let ticks = 0;
  const started = Date.now();
  // F03: /api/units answers {count, units}; it never was a bare list, so .find threw every time
  const poll = () => fetch('/api/units?path=' + encodeURIComponent(path))
    .then(r => r.json())
    .then(body => {
      const u = ((body && body.units) || []).find(item => item.path === path);
      const key = u ? u.status + '|' + (u.note || '') : 'gone';
      if (before === null) { before = key; }
      else if (u && key !== before) { const said = abUnitOutcome(u); abToast(said); done(said); return; }
      if (Date.now() - started < 15000) setTimeout(poll, 700);
      else done();
    })
    .catch(() => done());
  setTimeout(poll, 500);
}
// 2026-12-26-web-8: a manual action reloads the page to show what it did, but only seconds later, once
// the book has moved. By then the owner may have closed this book's window, opened another and typed into
// it, or opened a delete confirmation, and a bare location.reload() threw that away along with the
// outcome. Call this as the action is sent; the function it returns is the reload. It saves the outcome
// as abFlash, so the reloaded page says it again, and waits while a window, menu, confirmation or box is
// in use - except the action's own: its window still open on the same book, or the box Enter was pressed
// in, unchanged.
// 2027-01-01-ux-1: the action's own window is not free just because the focus left its boxes. Type a new
// title after Convert, Tab to Save metadata, and the focus is on a button; the reload used to land there
// and wipe the edit. It now also waits while any metadata box in the open window differs from what was
// last saved (Save metadata moves that baseline), or the ASIN box was changed after the action started.
// Saving, putting the value back, or closing the window (which discards it) lets the reload go.
function abActionReloader() {
  const seq = abBookSeq;
  const box = document.activeElement;
  const typed = box && 'value' in box ? box.value : null;
  const winAt = abBookWin();
  const asinBox = winAt && typeof winAt.querySelector === 'function'
    ? winAt.querySelector('input[data-asin]') : null;
  const asinTyped = asinBox ? asinBox.value : null;
  const unsaved = () => {
    const win = abBookWin();
    if (!win || win.hidden || typeof win.querySelectorAll !== 'function') return false;
    if (typeof abBookChanges === 'function' && abBookChanges(win).length) return true;
    const edits = [...win.querySelectorAll('.ab-edit input.ab-in')];
    if (edits.some(i => String(i.value).trim() !== String(i.defaultValue || '').trim())) return true;
    const asin = win.querySelector('input[data-asin]');
    return !!(asin && asin === asinBox && asin.value !== asinTyped);
  };
  const held = () => {
    if (abBookOpen() && (abBookSeq !== seq || (winAt && winAt.walk))) return true;
    if (unsaved()) return true;
    if (abMenuOpen() || abModalOpen() || document.querySelector('dialog[open]')) return true;
    const el = document.activeElement;
    if (!el || !/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)) return false;
    return !(el === box && el.value === typed);
  };
  let fired = false;
  return outcome => {
    if (fired) return;
    fired = true;
    if (outcome) { try { sessionStorage.setItem('abFlash', outcome); } catch (e) {} }
    const go = () => {
      if (held()) { setTimeout(go, 1000); return; }
      abKeepPlace();
      location.reload();
    };
    go();
  };
}

// 2026-12-25-ux-5: only Choose the exact Audible edition saves the ASIN box; Convert sends the book
// path alone and encodes with the edition already saved. An ASIN typed or pasted but not yet applied
// is named here, and while one is pending Convert is off.
function abAsinPending(scope) {
  const input = scope && scope.querySelector ? scope.querySelector('input[data-asin]') : null;
  if (!input) return '';
  const typed = String(input.value || '').trim().toUpperCase();
  const saved = String(input.getAttribute('data-saved-asin') || '').trim().toUpperCase();
  return typed && typed !== saved ? typed : '';
}
function abAsinTyped(input) {
  const scope = input.closest('section.dd') || input.closest('[data-path]');
  if (!scope) return;
  const pending = abAsinPending(scope);
  scope.querySelectorAll('button[data-force]').forEach(b => {
    if (b.dataset.idleTitle === undefined) b.dataset.idleTitle = b.title;
    b.disabled = !!pending;
    b.title = pending
      ? 'Press Choose the exact Audible edition to apply ' + pending + ' first - Convert uses the ' +
        'edition already saved.'
      : b.dataset.idleTitle;
  });
}
// 2027-01-01-ux-2: an action inside a popup closes that popup at once. Convert / Choose the exact
// Audible edition / Remove from library / Re-download sit in the book's window (and the delete
// confirmation over it); the window stayed up for seconds while the request ran and the outcome was
// polled, which made every click look frozen. The toast says what is happening and the page reloads
// once the book has moved. Only the popup the button lives in closes: a row's menu action closes nothing.
function abCloseActionWindows(el) {
  const modal = document.getElementById('ab-modal');
  if (modal && !modal.hidden && el && el === abDeleteTrigger) {
    modal.hidden = true;
    if (typeof abInertSync === 'function') abInertSync();
  }
  const win = abBookWin();
  const own = el && el.closest ? el.closest('#ab-bookwin') : null;
  // A list review keeps the original neighbours available while the decision settles.
  if (win && !win.hidden && own && !win.walk) abCloseBook();
}
function abUnitAction(btn, action) {
  const el = btn.closest('[data-path]');
  if (!el) return;
  const body = {action: action, path: el.dataset.path};
  let note = 'queued - re-checking…';
  if (action === 'set_asin') {
    const input = el.querySelector('input[data-asin]');
    body.asin = (input && input.value || '').trim();
    if (!body.asin) {
      abToast('Paste the code for this edition on Audible, such as B005EHN61O.');
      if (input) input.focus();
      return;
    }
    note = 'setting ASIN ' + body.asin + ' - re-checking…';
  } else if (action === 'force') {
    // 2026-12-25-ux-5: Convert encodes with the edition already saved, never with the box
    const pending = abAsinPending(el);
    if (pending) {
      abToast('Press Choose the exact Audible edition to apply ' + pending + ' first. ' +
              'Convert uses the edition already saved, not the one in the box.');
      const choose = el.querySelector('.ab-pinrow button[data-enter]');
      if (choose) choose.focus();
      return;
    }
    const edition = ((btn && btn.dataset) || {}).edition || '';
    if (!confirm('Convert \\u201c' + abBookTitle(el.dataset.path) + '\\u201d anyway' +
                 (edition ? ' with the Audible edition ' + edition : '') + '?\\n\\n' +
                 'This skips the checks that flagged the book (such as confidence or runtime) and ' +
                 'starts encoding it. If it was already converted it is encoded again. ' +
                 'A book with no Audible entry is not converted - paste its ASIN first. ' +
                 'Encoding can take a long time.')) return;
    note = 'queued - converting…';
  } else if (action === 'replace') {
    const folder = (btn && btn.dataset.replaceFolder) || '';
    const inTheWay = (btn && btn.dataset.replaceFile) || 'the file already there';
    const where = folder ? ` in ${folder}` : '';
    if (!confirm(`Replace the file and convert again?

${inTheWay}${where} is replaced only once the new file is finished - until then it stays exactly where
it is. The old file is kept beside it as a .bak- copy; delete that once you are happy with the new one.

Nothing is deleted and nothing is moved before the encode, so a restart cannot leave the book without
its audio.`)) return;
    note = 'moving the existing file aside, then converting…';
  } else if (action === 'dismiss_publication_quarantine') {
    if (!confirm('Dismiss the publication quarantine for \\u201c' + abBookTitle(el.dataset.path) +
                 '\\u201d?\\n\\nDismissing leaves the published files, backups and staged files on disk ' +
                 'and lets book operations resume. Inspect them first.')) return;
    body.confirm = true;
    note = 'dismissing the publication quarantine…';
  } else if (action === 'recheck') {
    note = 're-checking against Audible…';
  } else if (action === 'redownload') {
    note = 'asking the tracker for a fresh copy…';
  }
  const label = btn.textContent;
  const edit = action === 'set_asin' && typeof abBookEdit === 'function' && abBookEdit(btn, body);
  const reload = abActionReloader();  // 2026-12-26-web-8: never over another book's edits
  if (!edit && typeof abCloseActionWindows === 'function') abCloseActionWindows(btn);
  btn.disabled = true;
  btn.textContent = 'working…';
  abToast(note);
  fetch('/api/unit', {method:'POST', headers:{'Content-Type':'application/json'},
                     body: JSON.stringify(body)})
    .then(r => abJson(r).then(res => ({ok: r.ok, res: res})))
    .then(out => {
      if (edit || !out.ok) {
        btn.disabled = false;
        btn.textContent = label;
      }
      if (edit) edit(out.res);
      if (!out.ok) {
        if (!out.res.changes) abToast(out.res.error || 'Please try again.');
        return;
      }
      if ((action === 'redownload' || action === 'dismiss_publication_quarantine') && out.res.message) {
        abToast(out.res.message);
      }
      if (action === 'redownload' || action === 'dismiss_publication_quarantine') {
        setTimeout(() => reload(out.res.message || ''), 1600);
        return;
      }
      // audiobind-F09: every slot is busy and the book is on the waiting list - say where it stands,
      // or the reload below lands on a page that never said it is waiting
      let waiting = '';
      if (out.res.queued) {
        const pos = Number(out.res.position) || 0;
        const where = out.res.waiting || (pos > 1 ? (pos - 1) + ' ahead' : 'next in line');
        waiting = 'Waiting to start - ' + where;
        abToast(waiting);
      }
      // wait for the book to actually move before reloading, so a refusal is not silent
      abSettleUnit(body.path, said => reload(said || waiting));
    })
    .catch(() => {
      abToast(AB_DOWN);
      btn.disabled = false;
      btn.textContent = label;
    });
}
// the title shown on the book's row, for confirmations that must name what they touch
function abBookTitle(path) {
  const row = abFindRow(path);
  const t = row && row.querySelector('.ab-btitle');
  const first = t && t.firstChild;
  return ((first && first.textContent) || path || 'this book').trim();
}
function unitDelete(btn) {
  abOpenDeleteModal(btn);
}
// AB-MULTIBOOK-SPLIT: Split into books... asks the server which books the folder holds (tags and file
// names, read only), shows them for the owner to rename or untick, and stores the split on Confirm.
// Nothing is moved or written: each book is a unit that owns some of the folder's files.
let abSplitTrigger = null;
function abSplitClose() {
  const box = document.getElementById("ab-split");
  if (box) box.remove();
  abHoldReload = false;
  if (typeof abInertSync === "function") abInertSync();
  if (abSplitTrigger && abSplitTrigger.focus) abSplitTrigger.focus();
}
function abSplitSend(body) {
  return fetch("/api/unit", {method: "POST", headers: {"Content-Type": "application/json"},
                             body: JSON.stringify(body)})
    .then(r => abJson(r).then(res => ({ok: r.ok, res: res})));
}
function abSplitBooks(btn) {
  const el = btn.closest("[data-path]");
  if (!el) return;
  abSplitTrigger = btn;
  btn.disabled = true;
  abToast("looking for the books in this folder…");
  abSplitSend({action: "split_preview", path: el.dataset.path})
    .then(out => {
      btn.disabled = false;
      if (!out.ok) { abToast(out.res.error || "that did not work"); return; }
      abSplitOpen(el.dataset.path, out.res);
    })
    .catch(() => { btn.disabled = false; abToast(AB_DOWN); });
}
function abSplitOpen(path, res) {
  abSplitClose();
  const groups = res.groups || [];
  const box = document.createElement("div");
  box.id = "ab-split";
  box.className = "ab-modal";
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-modal", "true");
  box.setAttribute("aria-labelledby", "ab-split-title");
  const back = document.createElement("div");
  back.className = "ab-modal-backdrop";
  back.addEventListener("click", abSplitClose);
  const card = document.createElement("div");
  card.className = "ab-modal-dialog ab-split-dialog";
  const title = document.createElement("h3");
  title.id = "ab-split-title";
  title.textContent = "Split into books";
  const note = document.createElement("p");
  note.textContent = groups.length
    ? "These books were found in the folder. Rename one or untick it. Nothing is moved or written: " +
      "each book keeps its files where they are."
    : (res.message || "No books were found in this folder.");
  const list = document.createElement("ul");
  list.className = "ab-split-list";
  const rows = groups.map(group => {
    const li = document.createElement("li");
    const tick = document.createElement("input");
    tick.type = "checkbox";
    tick.checked = true;
    tick.setAttribute("aria-label", "Include " + group.name);
    const name = document.createElement("input");
    name.type = "text";
    name.className = "ab-in";
    name.value = group.name;
    name.setAttribute("aria-label", "Title of the book");
    const meta = document.createElement("span");
    meta.className = "ab-split-meta";
    meta.textContent = group.count + (group.count === 1 ? " file" : " files") +
      (group.hours ? ", " + group.hours + " h" : "");
    meta.title = group.files.join(", ");
    li.append(tick, name, meta);
    list.appendChild(li);
    return {tick: tick, name: name, files: group.files};
  });
  const actions = document.createElement("div");
  actions.className = "ab-modal-actions";
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "btn";
  cancel.textContent = "Cancel";
  cancel.addEventListener("click", abSplitClose);
  const confirmBtn = document.createElement("button");
  confirmBtn.type = "button";
  confirmBtn.className = "btn warn";
  confirmBtn.textContent = "Split into books";
  confirmBtn.disabled = !groups.length;
  confirmBtn.addEventListener("click", () => {
    const chosen = rows.filter(r => r.tick.checked && r.name.value.trim())
      .map(r => ({name: r.name.value.trim(), files: r.files}));
    if (chosen.length < 2) { abToast("Pick at least two books to split this folder into."); return; }
    confirmBtn.disabled = true;
    confirmBtn.textContent = "working…";
    const reload = abActionReloader();
    abSplitSend({action: "split", path: path, groups: chosen})
      .then(out => {
        if (!out.ok) {
          abToast(out.res.error || "that did not work");
          confirmBtn.disabled = false;
          confirmBtn.textContent = "Split into books";
          return;
        }
        abSplitClose();
        abToast("Split into " + out.res.split + " books.");
        reload("Split into " + out.res.split + " books - they appear after the scan.");
      })
      .catch(() => {
        abToast(AB_DOWN);
        confirmBtn.disabled = false;
        confirmBtn.textContent = "Split into books";
      });
  });
  actions.append(cancel, confirmBtn);
  card.append(title, note, list, actions);
  box.append(back, card);
  box.addEventListener("keydown", e => { if (e.key === "Escape") abSplitClose(); });
  document.body.appendChild(box);
  abHoldReload = true;
  if (typeof abInertSync === "function") abInertSync();
  (rows.length ? rows[0].name : cancel).focus();
}
let abDeleteTrigger = null;
// P3-replace: Re-download deletes nothing. It is ONE request that writes the durable replacement job
// on the server (the wishlist row, linked to this book) and leaves the book, its source and its
// converted copy exactly where they are. It used to delete first and send a second request to queue
// the fresh copy, so a closed tab or a failed second request left no book and no job.
function unitRedownload(trigger) {
  const title = abBookTitle(trigger.dataset.path);
  if (!confirm('Ask the tracker for a fresh copy of \\u201c' + title + '\\u201d?\\n\\n' +
               'Nothing is deleted. Your current copy stays where it is and keeps playing. When the ' +
               'fresh copy has downloaded, its row offers to swap it in - only once the new file is ' +
               'finished, and the old one is kept as a .bak- copy.')) return;
  abUnitAction(trigger, 'redownload');
}
// P7: the warning is not in the page. It is fetched when Delete is opened, because building it reads the
// disk (mounts, the source folder, the output folder) and a page of books must not do that for every
// book nobody deletes. DELETE PERMANENTLY stays disabled until the answer arrives, and the server checks
// everything again when the delete is confirmed - this text authorises nothing.
// 2026-12-19-web-3: the answer carries the book's revision, and the confirm sends it back: the server
// deletes only a book still at that revision, so a replaced or re-converted book is asked about again
// (``note`` says why) instead of being deleted on a confirmation about what it was.
let abDeleteSeq = 0;
function abOpenDeleteModal(trigger, note) {
  abDeleteTrigger = trigger;
  const seq = ++abDeleteSeq;
  const ingest = trigger.dataset.source === 'ingest';
  const modal = document.getElementById('ab-modal');
  const warning = document.getElementById('ab-modal-warning');
  const titleEl = document.getElementById('ab-modal-title');
  // 2026-12-17-ux-5: a watch-folder book's converted copy is published audio, and deleting it is as
  // subject to the same retention as library audio. The server supplies the window and softens
  // to "Remove from library" only when the server answers that no file will be deleted.
  titleEl.textContent = ingest ? 'Delete the converted copy?' : 'Delete this book?';
  warning.textContent = 'Checking what this delete will remove\u2026';
  const confirmBtn = document.getElementById('ab-modal-confirm');
  confirmBtn.disabled = true;
  confirmBtn.textContent = 'DELETE PERMANENTLY';
  confirmBtn.dataset.deletes = '1';
  confirmBtn.dataset.revision = '';
  modal.hidden = false;
  if (typeof abInertSync === 'function') abInertSync();  // F12
  document.getElementById('ab-modal-cancel').focus();
  // an answer for a window that was closed, or reopened for another book, is not for this one
  const current = () =>
    seq === abDeleteSeq && !modal.hidden && abDeleteTrigger === trigger && !abLegacyChoice;
  const unchecked = 'File removal could not be checked. Cancel and open the book details.';
  fetch('/api/delete-preflight?path=' + encodeURIComponent(trigger.dataset.path || ''))
    .then(abJson)
    .then(result => {
      if (!current()) return;
      if (result && result.ok && result.deleting) {
        // 2027-01-01-ux-2: a delete of this book is still running on the server; Delete stays disabled
        warning.textContent =
          'This book is still being deleted. Close this window and check again in a moment.';
        return;
      }
      if (result && result.ok && result.summary && result.revision) {
        warning.textContent = result.summary;
        if (note) warning.textContent = note + ' ' + result.summary;
        confirmBtn.dataset.revision = result.revision;
        if (result.trash_days) confirmBtn.textContent = 'DELETE BOOK';
        if (ingest && result.deletes_files === false) {
          titleEl.textContent = 'Remove from Audiobind?';
          confirmBtn.textContent = 'Remove from library';
          confirmBtn.dataset.deletes = '0';
        }
        confirmBtn.disabled = false;
      } else {
        warning.textContent = (result && result.error) || unchecked;
      }
    })
    .catch(() => { if (current()) warning.textContent = unchecked; });
}

// F06: set from DELETE PERMANENTLY until the outcome: Cancel, Escape and the backdrop cannot back out
// of a delete the server is already doing, so they do nothing rather than pretend to
let abDeleteBusy = false;
// 2027-01-01-ux-2: F06 held the window shut for as long as the delete ran, and a server that stopped
// answering held it shut for ever, with every button disabled. Each delete request now waits this long;
// then the window says the outcome is unknown, lets the operator close it, and its button checks the
// book's status instead of deleting again. {trigger} while that is the state, else null.
const AB_DELETE_WAIT_MS = 45000;
let abDeleteUnknown = null;
// ``promise``, or after ``ms`` a rejection {abStalled: true} - and ``ctl`` (an AbortController) is aborted
function abDeadline(promise, ms, ctl) {
  let timer = 0;
  const stall = new Promise((_, reject) => {
    timer = setTimeout(() => { if (ctl) ctl.abort(); reject({abStalled: true}); }, ms);
  });
  return Promise.race([promise, stall]).finally(() => clearTimeout(timer));
}
// F15: while the modal asks about output files Audiobind cannot verify, this is the answer's
// resolver. Nothing has been deleted at that point, so Cancel, Escape and the backdrop all mean Stop.
let abLegacyChoice = null;
function abAskLegacy(paths) {
  const title = document.getElementById('ab-modal-title');
  const warning = document.getElementById('ab-modal-warning');
  const btn = document.getElementById('ab-modal-confirm');
  const keep = document.getElementById('ab-modal-keep');
  const cancel = document.getElementById('ab-modal-cancel');
  const was = {title: title.textContent, warning: warning.textContent, confirm: btn.textContent};
  title.textContent = 'Delete these files too?';
  warning.textContent = 'Audiobind cannot verify who wrote these files in the output folder. ' +
    'Nothing has been deleted yet.\\n\\n' + paths.join('\\n');
  if (warning.style) warning.style.whiteSpace = 'pre-line';
  btn.textContent = 'Delete book and these files';
  cancel.textContent = 'Stop - delete nothing';
  keep.hidden = false;
  keep.disabled = false;
  btn.disabled = false;
  cancel.disabled = false;
  cancel.focus();
  return new Promise(resolve => {
    abLegacyChoice = choice => {
      abLegacyChoice = null;
      title.textContent = was.title;
      warning.textContent = was.warning;
      if (warning.style) warning.style.whiteSpace = '';
      btn.textContent = was.confirm;
      cancel.textContent = 'Cancel';
      keep.hidden = true;
      keep.disabled = true;
      btn.disabled = true;
      cancel.disabled = true;
      resolve(choice);
    };
  });
}
function abLegacyKeep() {
  if (abLegacyChoice) abLegacyChoice('keep');
}
function abModalCancel() {
  if (abLegacyChoice) { abLegacyChoice('stop'); return; }
  if (abDeleteBusy) return;
  if (typeof abDeleteUnknown !== 'undefined' && abDeleteUnknown) abDeleteUnknownEnd();
  document.getElementById('ab-modal').hidden = true;
  if (typeof abInertSync === 'function') abInertSync();  // F12: before focus goes back
  if (abDeleteTrigger) abDeleteTrigger.focus();
}

function abModalConfirm() {
  if (abLegacyChoice) { abLegacyChoice('remove'); return; }  // F15: "Delete book and these files"
  // 2027-01-01-ux-2: after a delete that never answered, this button is "Check status", never a retry
  if (typeof abDeleteUnknown !== 'undefined' && abDeleteUnknown) { abDeleteCheckStatus(); return; }
  const path = abDeleteTrigger ? abDeleteTrigger.dataset.path : '';
  if (!path) return;
  const trigger = abDeleteTrigger;
  const btn = document.getElementById('ab-modal-confirm');
  // 2026-12-17-ux-5: "removing" only for a book whose delete removes no file; otherwise it is deleting
  const removeOnly = trigger.dataset.source === 'ingest' && btn.dataset.deletes === '0';
  const cancelBtn = document.getElementById('ab-modal-cancel');
  const label = btn.textContent;
  const revision = (btn.dataset && btn.dataset.revision) || '';
  const busy = on => {
    abDeleteBusy = on;
    abHoldReload = on;  // F04: no background reload until this delete has done its own
    if (cancelBtn) cancelBtn.disabled = on;
  };
  btn.disabled = true;
  busy(true);
  btn.textContent = removeOnly ? 'removing\u2026' : 'deleting\u2026';
  abToast(removeOnly ? 'removing from Audiobind\u2026' :
    label === 'DELETE BOOK' ? 'deleting book…' : 'deleting permanently\u2026');
  // 2027-01-01-ux-2: every request has a deadline. Giving up on the answer does not stop a delete the
  // server has started, so a stall is reported as "outcome unknown" (abDeleteStalled), not as a failure
  const wait = typeof AB_DELETE_WAIT_MS === 'number' ? AB_DELETE_WAIT_MS : 45000;
  const sendDelete = extra => {
    const ctl = typeof AbortController === 'function' ? new AbortController() : null;
    const asked = fetch('/api/unit', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({action:'delete', path: path, confirm: true, revision: revision, ...extra}),
      signal: ctl ? ctl.signal : undefined})
      .then(abJson);
    return typeof abDeadline === 'function' ? abDeadline(asked, wait, ctl) : asked;
  };
  // F05: an outcome a reload follows is saved too, so the next page shows it again (abShowFlash)
  const keep = text => { abToast(text); try { sessionStorage.setItem('abFlash', text); } catch (e) {} };
  sendDelete({})
    .then(result => {
      if (!result.legacy_output_paths) return result;
      // F15: three explicit answers in the app modal, not a browser confirm whose Cancel
      // went on deleting the book. Stop sends no second request: nothing was removed yet.
      return abAskLegacy(result.legacy_output_paths).then(choice => {
        if (choice === 'stop') return {stopped: true};
        btn.textContent = 'deleting…';
        return sendDelete({legacy_output: choice === 'remove' ? result.legacy_output_snapshot : 'keep'});
      });
    })
    .then(result => {
      if (result.stopped) {
        document.getElementById('ab-modal').hidden = true;
        if (typeof abInertSync === 'function') abInertSync();  // F12
        btn.disabled = false;
        btn.textContent = label;
        busy(false);
        if (trigger.focus) trigger.focus();
        abToast('Stopped - nothing was deleted.');
        return;
      }
      if (result.revision_changed) {
        // 2026-12-19-web-3: nothing was deleted; the window asks again about the book as it is now
        busy(false);
        abToast('Nothing was deleted - the book changed. Check it again.');
        abOpenDeleteModal(trigger, result.error);
        return;
      }
      if (!result.ok) {
        abToast(result.error || 'delete failed');
        btn.disabled = false;
        btn.textContent = label;
        busy(false);  // the modal is still open, and it holds the page on its own
        return;
      }
      if (result.already === 'deleting' || result.already === 'gone') {
        // AB-CLAIM-RACE-PROD-2: a duplicate delete is a finished job, not a second deletion
        keep(result.already === 'deleting'
          ? 'This book is already being deleted in another tab.'
          : 'This book was already deleted.');
        if (typeof abCloseActionWindows === 'function') abCloseActionWindows(trigger);  // 2027-01-01-ux-2
        btn.disabled = false;
        btn.textContent = label;
        setTimeout(() => { abKeepPlace(); location.reload(); }, 500);
        return;
      }
      const source = result.source_kind === 'file' ? 'source file' :
        result.source_kind === 'files' ? 'source files' : 'source folder';
      const messages = ['Removed from Audiobind.'];
      if (result.dismissed) {
        messages.push('The torrent is still seeding in qBittorrent.');
      } else if (result.source_removed) {
        messages.push('The ' + source + (source === 'source files' ? ' were' : ' was') + ' deleted.');
        if (result.source_kept_reason) messages.push(result.source_kept_reason + '.');
      } else if (result.source_kept) {
        messages.push('The ' + source + (source === 'source files' ? ' stay' : ' stays') +
          ' (' + result.source_kept_reason + '). The book may reappear on the next scan.');
      } else {
        messages.push('There was no source to remove.');
      }

      if (result.output === 'removed') {
        messages.push('The converted copy was deleted.');
        if (result.output_other_files_left) messages.push('Other files in the output folder stayed.');
      } else if (result.output === 'kept') {
        const reason = result.output_left && Object.keys(result.output_left).length
          ? 'Audiobind could not verify that it wrote the files still there' : result.output_kept_reason;
        messages.push('The output stays (' + reason + ').');
      } else {
        messages.push('There was no converted copy to remove.');
      }
      const outcome = messages.join(' ');
      keep(outcome);
      if (typeof abCloseActionWindows === 'function') abCloseActionWindows(trigger);  // 2027-01-01-ux-2
      setTimeout(() => { abKeepPlace(); location.reload(); }, 500);
    })
    .catch(err => {
      if (err && err.abStalled) {
        busy(false);  // Close works again; the open window still holds every background reload
        abDeleteStalled(trigger, Math.round(wait / 1000));
        return;
      }
      abToast(AB_DOWN);
      btn.disabled = false;
      btn.textContent = label;
      busy(false);
    });
}

// 2027-01-01-ux-2: the delete did not answer in time. Files may be gone, partly gone or untouched, so
// the window says so, Close works, and the only other button asks the server what is left.
function abDeleteStalled(trigger, seconds) {
  abDeleteUnknown = {trigger: trigger};
  const btn = document.getElementById('ab-modal-confirm');
  const cancel = document.getElementById('ab-modal-cancel');
  document.getElementById('ab-modal-title').textContent = 'Delete outcome unknown';
  document.getElementById('ab-modal-warning').textContent = 'The server has not answered for ' + seconds +
    ' seconds. Audiobind cannot tell whether any files were removed - all, some or none may be gone. ' +
    'Check the status before you try to delete again.';
  btn.textContent = 'Check status';
  btn.disabled = false;
  if (cancel) { cancel.textContent = 'Close'; cancel.disabled = false; }
  abToast('Delete outcome unknown - check the status before you try again.');
  if (btn.focus) btn.focus();
}
function abDeleteUnknownEnd() {
  abDeleteUnknown = null;
  const cancel = document.getElementById('ab-modal-cancel');
  if (cancel) cancel.textContent = 'Cancel';
}
// 2027-01-01-ux-2: the status check is the delete preflight. The book's row is removed last, so no row
// means the delete finished; a row under a delete claim means it is still running; a row with no claim
// means it did not finish, and only then is Delete offered again - on the disk as it is now.
function abDeleteCheckStatus() {
  const stalled = abDeleteUnknown;
  if (!stalled) return;
  const trigger = stalled.trigger;
  const btn = document.getElementById('ab-modal-confirm');
  const warning = document.getElementById('ab-modal-warning');
  const still = () => abDeleteUnknown === stalled && !document.getElementById('ab-modal').hidden;
  const again = text => {
    if (!still()) return;
    warning.textContent = text;
    btn.textContent = 'Check status';
    btn.disabled = false;
  };
  btn.disabled = true;
  btn.textContent = 'checking…';
  const ctl = typeof AbortController === 'function' ? new AbortController() : null;
  const asked = fetch('/api/delete-preflight?path=' + encodeURIComponent(trigger.dataset.path || ''),
                      {cache: 'no-store', signal: ctl ? ctl.signal : undefined})
    .then(r => r.status === 404 ? {gone: true} : abJson(r));
  abDeadline(asked, AB_DELETE_WAIT_MS, ctl)
    .then(result => {
      if (!still()) return;
      if (result && result.gone) {
        const text = 'This book was deleted - it is no longer in Audiobind.';
        abDeleteUnknownEnd();
        warning.textContent = text;  // the button stays disabled until the reload
        abToast(text);
        try { sessionStorage.setItem('abFlash', text); } catch (e) {}
        setTimeout(() => { abKeepPlace(); location.reload(); }, 500);
        return;
      }
      if (result && result.ok && result.deleting) {
        again('The server is still deleting this book. Wait a moment, then check again.');
        return;
      }
      if (result && result.ok && result.summary) {
        abDeleteUnknownEnd();
        abOpenDeleteModal(trigger, 'The last delete did not finish and this book is still here. ' +
          'Some files may already be gone - this is what a delete would remove now:');
        return;
      }
      again('The status could not be checked (' + ((result && result.error) || 'no answer') +
            '). Check again, or close this window and reload the page.');
    })
    .catch(() => {
      again('The status could not be checked - Audiobind did not answer. Check again, or close this ' +
            'window and reload the page.');
    });
}

window.addEventListener('keydown', function(e) {
  const modal = document.getElementById('ab-modal');
  if (e.key === 'Escape' && modal && !modal.hidden) abModalCancel();
});

// AB_DOWN, the shared connection-failure sentence, lives in NAV_SCRIPT (ux-7).
// F14: a refusal with no JSON body (503 at the connection cap, a Host refusal, a body timeout) comes
// from a running server, so it must not read as AB_DOWN - that sent the owner off to restart the
// container mid-encode. Every action that toasts AB_DOWN on a network failure reads its answer here.
function abJson(r) {
  const type = (r.headers && r.headers.get('Content-Type')) || '';
  if (type.indexOf('json') !== -1) return r.json();
  return Promise.resolve({ok: false, error: r.status === 503
    ? 'Audiobind is busy - try again in a few seconds.'
    : 'Audiobind refused that (HTTP ' + r.status + ').'});
}
function abToast(text) {
  const el = document.getElementById('ab-toast');
  if (!el) return;
  el.textContent = text;
  el.classList.add('on');
  clearTimeout(abToast.t);
  // F05: a long outcome (what a delete kept, and why) needs longer than 5 s to be read
  abToast.t = setTimeout(() => el.classList.remove('on'), String(text).length > 120 ? 15000 : 5000);
}
function abUseEdition(btn) {
  const dialog = btn.nextElementSibling;
  const fill = dialog.querySelector('input');
  if (fill) fill.checked = true;
  dialog.querySelector('[data-cancel]').onclick = () => dialog.close();
  const apply = dialog.querySelector('[data-apply]');
  if (apply) apply.onclick = () => {
    dialog.close();
    abApplyEdition(btn, !!fill && fill.checked);
  };
  dialog.showModal();
}
function abApplyEdition(btn, fillBlanks) {
  const panel = btn.closest('.dd');
  if (!panel) return;
  const path = panel.dataset.path;
  const asin = btn.dataset.asin;
  if (!path || !asin) return;
  const label = btn.textContent;
  const body = {action:'set_asin', path: path, asin: asin, fill_blanks: fillBlanks};
  const edit = typeof abBookEdit === 'function' && abBookEdit(btn, body);
  const reload = abActionReloader();  // 2026-12-26-web-8: never over another book's edits
  if (!edit && typeof abCloseActionWindows === 'function') abCloseActionWindows(btn);
  btn.disabled = true;
  btn.textContent = 'setting\\u2026';
  abToast('setting ASIN ' + asin + ' - re-checking\\u2026');
  fetch('/api/unit', {method:'POST', headers:{'Content-Type':'application/json'},
                     body: JSON.stringify(body)})
    .then(r => abJson(r).then(res => ({ok: r.ok, res: res})))
    .then(out => {
      if (edit || !out.ok) {
        btn.disabled = false;
        btn.textContent = label;
      }
      if (edit) edit(out.res);
      if (!out.ok) {
        if (!out.res.changes) abToast(out.res.error || 'Please try again.');
        return;
      }
      setTimeout(() => reload('Edition ' + asin + ' chosen - re-checking this book against it.'), 700);
    })
    .catch(() => {
      abToast(AB_DOWN);
      btn.disabled = false;
      btn.textContent = label;
    });
}
// ---- the book window (LIBRARY-REDESIGN): one dialog. P7: the page carries ONE empty dialog and no book
// detail at all. Opening a row asks GET /api/detail for that book's window (an HTML fragment the server
// builds from the row as it is now) and puts it in the dialog; a book nobody opens is never fetched, and a
// window is never older than the click that opened it.
let abBookReturn = null;
let abBookSeq = 0;
// Keep the keyboard clearance in the scroller until the viewport expands. Removing it
// on blur would clamp scrollTop and jump away from the last field.
function abKeepFieldVisible(event) {
  const viewport = window.visualViewport;
  const field = event.target;
  if (!viewport || !field.matches('#ab-bookwin-body input, #ab-bookwin-body textarea')) return;
  const body = field.closest('#ab-bookwin-body');
  function reveal() {
    const box = body.getBoundingClientRect();
    const top = Math.max(box.top, viewport.offsetTop) + 10;
    const edge = Math.min(box.bottom, viewport.offsetTop + viewport.height);
    const bottom = edge - 10;
    field.closest('section.dd').style.marginBottom = Math.max(0, box.bottom - edge) + 'px';
    const rect = field.getBoundingClientRect();
    const group = field.closest('.ab-field, .ab-pinrow') || field.parentElement;
    const hint = group.querySelector('[role="alert"], .ab-error, .ab-hint, .ab-pinhint');
    const end = Math.max(rect.bottom, hint ? hint.getBoundingClientRect().bottom : 0);
    if (rect.top < top) body.scrollTop += rect.top - top;
    else if (end > bottom) body.scrollTop += Math.min(end - bottom, rect.top - top);
  }
  viewport.addEventListener('resize', reveal);
  viewport.addEventListener('scroll', reveal);
  field.addEventListener('blur', function () {
    viewport.removeEventListener('resize', reveal);
    viewport.removeEventListener('scroll', reveal);
  }, {once:true});
  if (viewport.height < window.innerHeight) reveal();
}
document.addEventListener('focusin', abKeepFieldVisible);

function abBookWin() { return document.getElementById('ab-bookwin'); }
function abBookOpen() { const w = abBookWin(); return !!(w && !w.hidden); }
function abBookNote(body, text, retry) {
  body.textContent = '';
  const note = document.createElement('p');
  note.className = 'ab-bw-wait';
  note.setAttribute('role', 'status');
  note.textContent = text;
  if (retry) {
    const again = document.createElement('button');
    again.type = 'button';
    again.className = 'ab-syn-retry';
    again.textContent = 'Retry';
    again.onclick = retry;
    note.appendChild(document.createTextNode(' '));
    note.appendChild(again);
  }
  body.appendChild(note);
}
function abFocusOtherPage(url, path) {
  const list = JSON.parse(document.getElementById('ab-steps').dataset.list);
  const at = list.keys.findIndex(entry => entry[0] === path);
  if (at < 0) return;
  const page = Math.floor(at / list.size) + 1;
  if (page === list.page) return;
  url.searchParams.set('page', page);
  url.searchParams.set('focusBook', path);
  location.replace(url);
}
function abListStart(row, win) {
  const bar = document.getElementById('ab-steps');
  if (!bar) return;
  bar.hidden = true;
  win.walk = null;
  if (row.fromLink || !row.closest || !row.closest('#ab-body')) return;
  const filters = abFilters();
  const list = JSON.parse(bar.dataset.list);
  const here = [...document.querySelectorAll('#ab-body tr.urow')].filter(r => !r.hidden);
  const rows = [];
  const key = 'sort' + abSort.column.charAt(0).toUpperCase() + abSort.column.slice(1);
  // Pagination precedes client sorting and grouping. Repeat that order on each other page.
  for (let page = 1; page <= window.AB_PAGES; page++) {
    if (page === list.page) { rows.push(...here); continue; }
    const part = list.keys.slice((page-1)*list.size, page*list.size)
      .map(([path, status, title, value, author]) => ({page, dataset:{
        path, status, sortTitle:title, [key]:value, search:[title,author,path].join(' ')
      }})).filter(r => abRowMatches(r, filters));
    const group = r => list.groups.indexOf(r.dataset.status);
    part.sort((a,b) => group(a)-group(b) || abCompare(a,b,abSort.column,abSort.dir));
    rows.push(...part);
  }
  const at = rows.indexOf(row);
  if (at < 0) return;
  win.walk = {rows, at, label:list.label};
  abStepBar(win.walk);
}
function abStepBar(walk) {
  const bar = document.getElementById('ab-steps');
  bar.hidden = false;
  bar.firstElementChild.disabled = walk.at === 0;
  bar.lastElementChild.disabled = walk.at === walk.rows.length - 1;
  bar.querySelector('span').textContent = (walk.at+1) + ' of ' + walk.rows.length + ' in ' + walk.label;
}
function abStep(delta) {
  const win = abBookWin(), walk = win.walk;
  if (!walk || !walk.rows[walk.at + delta]) return;
  const move = () => {
    walk.delta = delta;
    walk.at += delta;
    abBookReturn = walk.rows[walk.at];
    abStepBar(walk);
    win.querySelector('.ab-bookwin-close').focus();
    abLoadBook(abBookReturn);
  };
  abCloseBook(true, false, move);
}
// Resolve the loaded section, or null when the dialog closed or loading failed.
function abOpenBook(row, ev, tab) {
  // a click on the kebab, a button or a link does its own job and must not also open the book
  const hit = ev && ev.target && ev.target.closest
    ? ev.target.closest('a,button,input,select,textarea') : null;
  if (hit && row.contains(hit)) return null;
  const win = abBookWin();
  const body = document.getElementById('ab-bookwin-body');
  if (!win || !body) return null;
  if (abBookOpen()) {
    abCloseBook(true);
    if (abBookOpen()) return null;
  }
  abBookReturn = row;
  if (typeof abListStart === 'function') abListStart(row, win);
  win.hidden = false;
  if (typeof abInertSync === 'function') abInertSync();  // F12
  document.body.classList.add('ab-book-on');
  const close = win.querySelector('.ab-bookwin-close');
  if (close) close.focus();
  return abLoadBook(row, tab);
}
function abLoadBook(row, tab) {
  const body = document.getElementById('ab-bookwin-body');
  const seq = ++abBookSeq;
  const current = () => seq === abBookSeq && abBookOpen();
  abBookNote(body, 'Loading this book…');
  return fetch('/api/detail?path=' + encodeURIComponent(row.dataset.path))
    .then(r => {
      if (r.status === 404) return {gone: true};
      if (r.ok === false) throw new Error('HTTP ' + r.status);
      return r.text().then(html => ({html: html}));
    })
    .then(got => {
      if (!current()) return null;
      if (got.gone) {
        const walk = abBookWin().walk;
        if (walk && walk.delta && walk.rows[walk.at + walk.delta]) {
          walk.rows.splice(walk.at, 1);
          if (walk.delta > 0) walk.at--;
          return abStep(walk.delta);
        }
        abBookNote(body, 'That book is no longer here - it may have been deleted in another tab. Reload the page.');
        return null;
      }
      body.innerHTML = got.html;
      const section = body.querySelector('section.dd');
      if (!section) { abBookNote(body, 'This book could not be shown.', () => abLoadBook(row, tab)); return null; }
      const title = section.querySelector('.ab-bw-title');
      if (title) title.id = 'ab-book-title';
      // a book in review or held opens on the tab that explains it (see NEEDS_MATCH_STATUSES)
      abBookTab(section, tab || section.dataset.openTab || 'overview', false);
      abLoadSynopsis(section);
      abAckRecheck(section);
      body.scrollTop = 0;
      return section;
    })
    .catch(() => {
      if (current()) {
        abBookNote(body, 'This book could not be loaded just now.', () => abLoadBook(row, tab));
      }
      return null;
    });
}
// The Overview tab's synopsis: one request per book, the first time its window opens.
// The catalogue record is normally already cached, so this is usually answered without a request
// to Audible - and a book with no record simply says so.
function abLoadSynopsis(section) {
  const box = section && section.querySelector('.ab-bw-syn');
  if (!box || box.dataset.loaded) return;
  box.dataset.loaded = '1';
  // P1-4: a failed lookup is not "no description". The loaded flag is cleared and a Retry button
  // shown, so a catalogue outage lasts as long as the outage and not until the next navigation.
  const failed = () => {
    box.dataset.loaded = '';
    const body = box.querySelector('.ab-bw-syn-body');
    if (!body) return;
    body.textContent = '';
    const note = document.createElement('p');
    note.className = 'ab-bw-syn-wait';
    note.textContent = 'The description could not be loaded right now. ';
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'ab-syn-retry';
    retry.textContent = 'Retry';
    retry.onclick = () => {
      body.textContent = '';
      const wait = document.createElement('p');
      wait.className = 'ab-bw-syn-wait';
      wait.textContent = 'Loading the description…';
      body.appendChild(wait);
      abLoadSynopsis(section);
    };
    note.appendChild(retry);
    body.appendChild(note);
  };
  fetch('/api/unit', {method:'POST', headers:{'Content-Type':'application/json'},
                     body: JSON.stringify({action:'describe', path: box.dataset.path})})
    .then(r => (r.ok ? r.json() : null))
    .then(d => {
      if (!d || typeof d !== 'object' || d.error || d.unavailable
          || typeof d.summary !== 'string' || !Array.isArray(d.paragraphs)) { failed(); return; }
      const lede = box.querySelector('.ab-bw-syn-lede');
      const body = box.querySelector('.ab-bw-syn-body');
      const summary = d.summary;
      const paragraphs = d.paragraphs;
      if (lede) { lede.textContent = summary; lede.hidden = !summary; }
      if (!body) return;
      body.textContent = '';
      if (!paragraphs.length) {
        if (!summary) {
          const wait = document.createElement('p');
          wait.className = 'ab-bw-syn-wait';
          wait.textContent = 'No description is recorded for this edition.';
          body.appendChild(wait);
        }
        return;
      }
      paragraphs.forEach(chunk => {
        const p = document.createElement('p');
        p.textContent = chunk;
        body.appendChild(p);
      });
      abSynMoreState(box);
    })
    .catch(failed);
}
// the clamp is only worth a button when it actually hides something
function abSynMoreState(box) {
  const body = box.querySelector('.ab-bw-syn-body');
  const more = box.querySelector('.ab-syn-more');
  if (!body || !more) return;
  // 2026-12-26-web-10: a synopsis that lands while Overview is hidden measures 0 x 0, so measure
  // again whenever its layout changes - the panel shown, the window resized, a late web font
  if (!box.abSynSeen && typeof ResizeObserver === 'function') {
    box.abSynSeen = new ResizeObserver(() => abSynMoreState(box));
    box.abSynSeen.observe(body);
  }
  if (!body.classList.contains('ab-clamped')) { more.hidden = true; return; }
  more.hidden = body.scrollHeight <= body.clientHeight + 4;
}
function abSynMore(btn) {
  const box = btn.closest('.ab-bw-syn');
  const body = box && box.querySelector('.ab-bw-syn-body');
  if (!body) return;
  const open = body.classList.toggle('ab-clamped') === false;
  btn.textContent = open ? 'Show less' : 'Show more';
  if (open) abSynMoreState(box);
}
function abBookPrompt(win, message, lines, primary, secondary, cancel) {
  const dialog = document.createElement('dialog');
  dialog.className = 'ab-draft';
  dialog.setAttribute('aria-label', message);
  const add = (tag, text) => {
    const node = document.createElement(tag);
    node.textContent = text;
    dialog.append(node);
    return node;
  };
  add('strong', message);
  lines.forEach(line => add('p', line));
  const finish = action => {
    dialog.close();
    dialog.remove();
    action();
  };
  const first = add('button', primary[0]);
  first.className = 'ab-save';
  first.onclick = () => finish(primary[1]);
  add('button', secondary[0]).onclick = () => finish(secondary[1]);
  dialog.oncancel = e => { e.preventDefault(); finish(cancel); };
  dialog.onclick = e => {
    if (e.target !== dialog) return;
    const r = dialog.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)
      finish(cancel);
  };
  win.append(dialog);
  dialog.showModal();
  first.focus();
}
function abBookBaseline(section, revision) {
  section.dataset.revision = JSON.stringify(revision);
  section.querySelectorAll('input[data-asin], input.ab-in').forEach(input => {
    const key = input.dataset.field || 'asin';
    const draft = input.value !== input.defaultValue;
    const value = input.value;
    input.defaultValue = revision[key];
    input.value = draft ? value : revision[key];
    if (key === 'asin') {
      input.dataset.savedAsin = revision.asin;
      abAsinTyped(input);
    }
  });
  abMarkLocks(section, revision.locked);
}
function abBookEdit(btn, body) {
  const section = btn.closest('section.dd');
  if (!section || !section.dataset.revision) return null;
  const loaded = section.dataset.revision;
  body.revision = JSON.parse(loaded);
  const box = section.querySelector('input[data-asin]');
  const typed = box && box.value;
  return result => {
    if (!section.isConnected || section.dataset.revision !== loaded || !result.revision) return;
    if (result.changes) {
      const lines = result.changes.map(change => {
        const key = change.field;
        const names = {asin: 'ASIN', locked: 'Locked fields', updated_at: 'Last saved'};
        const label = names[key] || key[0].toUpperCase() + key.slice(1).replace('_', ' ');
        const show = v => {
          if (key === 'updated_at' && v) return new Date(Number(v) * 1000).toLocaleString();
          return (Array.isArray(v) ? v.join(', ') : v) || '(empty)';
        };
        return label + ': ' + show(change.old) + ' → ' + show(change.new);
      });
      abBookPrompt(abBookWin(), 'This book changed in another window.', lines,
        ['Reload saved values', () => abLoadBook(section, 'match')],
        ['Keep my draft', () => abBookBaseline(section, result.revision)], () => btn.focus());
      return;
    }
    if (body.action === 'set_asin' && box && box.value === typed &&
        typed.trim().toUpperCase() === result.revision.asin) box.value = result.revision.asin;
    abBookBaseline(section, result.revision);
    if (body.action === 'set_asin' && !abBookWin().walk && !abBookChanges(section).length &&
        !document.querySelector('.ab-draft[open]')) abCloseBook();
  };
}
function abBookChanges(win) {
  const changes = [];
  win.querySelectorAll('input[data-asin], .ab-edit input.ab-in, button.ab-lock').forEach(el => {
    const key = el.dataset.field;
    const name = key === 'asin' ? 'ASIN' : key && (key[0].toUpperCase() + key.slice(1).replace('_', ' '));
    if (el.tagName === 'BUTTON') {
      if (el.disabled) changes.push([el, name + ' unlock pending']);
    } else if (el.value !== el.defaultValue) {
      changes.push([el, key ? name + ' changed' : 'ASIN box: ' + (el.value || 'empty') + ' not applied']);
    }
  });
  return changes;
}
function abCloseBook(keepFocus, discard, move) {
  const win = abBookWin();
  if (!win || win.hidden) return;
  const changes = !discard && win.querySelectorAll ? abBookChanges(win) : [];
  if (changes.length) {
    const field = changes[0][0];
    const keep = () => {
      abBookTab(field.closest('section.dd'), 'match', false);
      field.focus();
    };
    abBookPrompt(win, 'You have unsaved changes in this book.', changes.map(c => c[1]),
                 ['Keep editing', keep], ['Discard changes', () => abCloseBook(keepFocus, true, move)], keep);
    return;
  }
  const body = document.getElementById('ab-bookwin-body');
  if (move) return move();
  if (win.walk && !keepFocus && abBookReturn) win.lastVisited = abBookReturn.dataset.path;
  win.walk = null;
  abBookSeq += 1;  // an answer still on its way is for a window nobody is looking at
  body.textContent = '';
  win.hidden = true;
  if (typeof abInertSync === 'function') abInertSync();  // F12: before focus goes back
  document.body.classList.remove('ab-book-on');
  const back = abBookReturn;
  abBookReturn = null;
  if (!keepFocus && back && back.page) {
    const url = new URL(location.href);
    url.searchParams.set('page', back.page);
    url.searchParams.set('focusBook', back.dataset.path);
    location.href = url.toString();
    return;
  }
  if (!keepFocus && back && document.body.contains(back)) back.focus();
}
function abBookTab(section, name, focus) {
  if (!section) return;
  section.querySelectorAll('[role="tab"]').forEach(tab => {
    const on = tab.dataset.tab === name;
    tab.setAttribute('aria-selected', on ? 'true' : 'false');
    tab.tabIndex = on ? 0 : -1;
    const panel = document.getElementById(tab.getAttribute('aria-controls'));
    if (panel) panel.hidden = !on;
    // 2026-12-26-web-10: the synopsis is measured once its panel is on screen, not only on arrival
    const syn = on && panel && panel.querySelector('.ab-bw-syn');
    if (syn) abSynMoreState(syn);
    if (on && focus) tab.focus();
  });
}
function abTabClick(tab) { abBookTab(tab.closest('section.dd'), tab.dataset.tab, true); }
// tabs are one stop: the arrows, Home and End move between them (the WAI-ARIA tabs pattern)
function abTabKey(ev, tab) {
  const tabs = [...tab.closest('[role="tablist"]').querySelectorAll('[role="tab"]')];
  const at = tabs.indexOf(tab);
  let next = -1;
  if (ev.key === 'ArrowRight') next = (at + 1) % tabs.length;
  else if (ev.key === 'ArrowLeft') next = (at - 1 + tabs.length) % tabs.length;
  else if (ev.key === 'Home') next = 0;
  else if (ev.key === 'End') next = tabs.length - 1;
  if (next < 0) return;
  ev.preventDefault();
  abBookTab(tab.closest('section.dd'), tabs[next].dataset.tab, true);
}
// Tab and Shift+Tab stay inside the open book window (the delete confirm above it keeps its own trap)
function abBookTrap(e) {
  if (e.key !== 'Tab' || !abBookOpen() || document.querySelector('.ab-draft[open]')) return;
  const modal = document.getElementById('ab-modal');
  if (modal && !modal.hidden) return;
  const dialog = document.querySelector('.ab-bookwin-dialog');
  const stops = [...dialog.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), ' +
                                            'select:not([disabled]), textarea, [tabindex="0"]')]
    .filter(el => !el.closest('[hidden]') && el.getClientRects().length);
  if (!stops.length) { e.preventDefault(); return; }
  const first = stops[0], last = stops[stops.length - 1];
  if (!dialog.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
  else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
}
document.addEventListener('keydown', abBookTrap);
document.addEventListener('keydown', function (e) {
  // the delete confirm, when it is open on top, takes Escape for itself
  const above = document.getElementById('ab-modal');
  const free = !e.defaultPrevented && abBookOpen() && !(above && !above.hidden) &&
               !document.querySelector('.ab-draft[open]');
  if (e.key === 'Escape' && free) { e.preventDefault(); abCloseBook(); }
});
// the window's Use this ASIN: the Overview tab, its ASIN box focused
function abUseAsin(btn) {
  const section = btn.closest('section.dd');
  if (!section) return;
  // the ASIN box lives on the Match tab now, not Overview
  abBookTab(section, 'match', false);
  const input = section.querySelector('input[data-asin]');
  if (input) { input.scrollIntoView({block: 'center', behavior: 'smooth'}); input.focus(); }
}
// P2-4: a re-check notice is acknowledged when its book window is on screen - never by the page
// merely being built. Names the book and the revision this page showed.
function abAckRecheck(section) {
  const rev = section.dataset.reopenRev;
  if (!section.hasAttribute('data-reopen') || !rev) return;
  section.removeAttribute('data-reopen');
  const row = abFindRow(section.dataset.path);
  if (row) row.removeAttribute('data-reopen');  // the page does not open it again on its next load
  fetch('/api/recheck-ack', {method:'POST', headers:{'Content-Type':'application/json'},
                             body: JSON.stringify({path: section.dataset.path, rev: rev})}).catch(() => {});
}
function abFocusAsin(row) {
  const opened = abOpenBook(row, null, 'match');
  if (!opened) return false;
  opened.then(section => {
    const input = section && section.querySelector('input[data-asin]');
    if (input) {
      input.scrollIntoView({block: 'center', behavior: 'smooth'});
      input.focus();
    }
  });
  return true;
}
function abFindRow(path) {
  return [...document.querySelectorAll('tr.urow')].find(r => r.dataset.path === path) || null;
}
function abRevealRow(row) {
  if (!row.hidden) return;
  // hidden by the search box or past its group's first rows: show it
  if (row.dataset.group) {
    const head = document.querySelector('tr.ab-group[data-group="' + row.dataset.group + '"]');
    if (head) head.dataset.open = '1';
  }
  abResetFilters();
  try { sessionStorage.setItem(SEARCH_KEY, ''); } catch (e) {}
  abApplyView();
}
// ?book=<path> (an owned tile on the Series page): bring that row into view, light it up for a
// moment so the eye lands on it, then open its book window. No row (deleted, renamed): nothing.
function abOpenBookFromLink(path) {
  const row = path ? abFindRow(path) : null;
  if (!row) return false;
  abRevealRow(row);
  row.scrollIntoView({block: 'center', behavior: 'smooth'});
  row.classList.remove('ab-row-flash');
  void row.offsetWidth;
  row.classList.add('ab-row-flash');
  setTimeout(() => row.classList.remove('ab-row-flash'), 2400);
  row.fromLink = true;
  try { abOpenBook(row, null); } finally { delete row.fromLink; }
  return true;
}
function abEditAsin(btn) {
  const el = btn.closest('[data-path]');
  if (!el) return;
  const path = el.dataset.path;
  const row = abFindRow(path);
  if (row) abRevealRow(row);
  if (row && abFocusAsin(row)) return;
  // the table may not have this one (another status filter, past the row limit):
  // reload on a view that does, panel open
  try { sessionStorage.setItem(SEARCH_KEY, ''); } catch (e) {}
  location.href = '/?status=' + encodeURIComponent(el.dataset.status || '') +
    '&q=' + encodeURIComponent(path) + '&open=' + encodeURIComponent(path);
}
document.addEventListener('load', function (event) {
  const img = event.target;
  if (!img.matches || !img.matches('.ab-art img')) return;
  img.classList.remove('ab-gone');
  const action = img.closest('.ab-art').querySelector('.ab-cover-action');
  if (!img.dataset.manual) action.hidden = true;
}, true);

async function abRetryCover(btn) {
  if (btn.hasAttribute('aria-disabled')) return;
  const img = btn.closest('.ab-art').querySelector('img');
  const note = btn.nextElementSibling;
  btn.setAttribute('aria-disabled', 'true');
  img.dataset.manual = '1';
  img.loading = 'eager';
  note.textContent = 'Checking…';
  try {
    const response = await fetch('/api/cover/retry', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({asin:btn.dataset.cover})
    });
    const data = await response.json();
    if (!response.ok || !data.src) {
      note.textContent = data.error || 'Cover unavailable. Check the edition in Match.';
      btn.removeAttribute('aria-disabled');
      return;
    }
    img.src = data.src + '&retry=' + Date.now();
    await img.decode();
    img.classList.remove('ab-gone');
    btn.textContent = 'Cover updated';
    btn.removeAttribute('aria-label');
    note.textContent = '';
  } catch {
    note.textContent = 'Could not load the cover. Try again later.';
    btn.removeAttribute('aria-disabled');
  }
}
function abCoverFail(img) {
  const art = img.closest('.ab-art');
  if (art) {
    art.querySelector('.ab-cover-action').hidden = false;
    img.classList.add('ab-gone');
    if (img.dataset.manual) return;
  }
  // A new book's cover is downloaded in the background on its first request, so that request 404s
  // (covers.on_disk). Ask again a few times, widening the gap, instead of hiding the image at once.
  const tried = Number(img.dataset.covTry || 0);
  if (tried < 6 && img.isConnected) {
    img.dataset.covTry = String(tried + 1);
    if (!img.dataset.covSrc) img.dataset.covSrc = img.getAttribute('src') || '';
    const base = img.dataset.covSrc;
    setTimeout(function () {
      if (!img.isConnected || !base || img.dataset.manual) return;
      img.setAttribute('src', base + (base.indexOf('?') >= 0 ? '&' : '?') + 'r=' + (tried + 1));
    }, [600, 1200, 2000, 3000, 4000, 6000][tried] || 6000);
    return;
  }
  img.classList.add('ab-gone');
}
// Enter in one of these boxes presses its edition or metadata button;
// they are not in a <form>, so without this Enter did nothing at all
function abEnterClicks(ev, input) {
  if (ev.key !== 'Enter' || ev.isComposing) return;
  const scope = input.closest('.ab-pinrow, .ab-edit');
  const btn = scope && scope.querySelector('button[data-enter]');
  if (!btn || btn.disabled) return;
  ev.preventDefault();
  btn.click();
}
function abSaveMeta(btn) {
  const panel = btn.closest('.ab-edit');
  const path = panel.dataset.path;
  const feedback = panel.querySelector('.ab-fb');
  const fields = {};
  const sent = [];
  panel.querySelectorAll('input.ab-in').forEach(input => {
    fields[input.dataset.field] = input.value.trim();
    sent.push([input, fields[input.dataset.field], input.value]);
  });
  btn.disabled = true;
  feedback.className = 'ab-fb';
  feedback.textContent = 'saving...';
  const body = {action:'set_meta', path: path, fields: fields};
  const edit = typeof abBookEdit === 'function' && abBookEdit(btn, body);
  fetch('/api/unit', {method:'POST', headers:{'Content-Type':'application/json'},
                     body: JSON.stringify(body)})
    .then(r => abJson(r).then(body => ({ok: r.ok, body: body})))
    .then(res => {
      btn.disabled = false;
      if (!res.ok) {
        if (edit && res.body.changes) {
          feedback.textContent = '';
          edit(res.body);
          return;
        }
        feedback.className = 'ab-fb ab-bad';
        feedback.textContent = res.body.error || 'Could not save. Try again.';
        return;
      }
      // 2027-01-01-ux-1: what was sent is now the saved baseline; a box typed in since stays unsaved
      sent.forEach(([input, value, typed]) => {
        if (input.value === typed) input.value = value;
        input.defaultValue = value;
      });
      if (edit) edit(res.body);
      feedback.className = 'ab-fb ab-good';
      feedback.textContent = res.body.custom.length
        ? 'saved and locked - applied on the next conversion'
        : 'saved - all fields back to the catalog';
      abMarkLocks(panel.closest('.dd') || panel, res.body.locked || res.body.custom);
      setTimeout(() => { feedback.textContent = ''; feedback.className = 'ab-fb'; }, 6000);
    })
    .catch(() => {
      btn.disabled = false;
      feedback.className = 'ab-fb ab-bad';
      feedback.textContent = AB_DOWN;
    });
}
// the lock chips (editor fields and the ASIN row) and the row's lock badge follow the server
function abSetLockChip(chip, on) {
  chip.classList.toggle('ab-lock-on', on);
  chip.classList.toggle('ab-lock-off', !on);
  chip.textContent = on ? 'Locked by you' : 'Unlocked';
  const asin = chip.dataset.field === 'asin';
  chip.title = on
    ? 'A rescan, re-check or re-rip will never overwrite this. ' +
      (asin ? 'Click to unlock: the next re-check matches this book on its own.'
            : 'Click to unlock and hand it back to the catalog.')
    : (asin ? 'Matched automatically. Choose the exact Audible edition to keep that match.'
            : 'Follows the catalog. Edit and save it to lock it.');
  const field = chip.closest('.ab-field');
  if (field) field.classList.toggle('ab-locked', on);
}
function abMarkLocks(scope, locked) {
  scope.querySelectorAll('button.ab-lock').forEach(chip => {
    abSetLockChip(chip, locked.indexOf(chip.dataset.field) !== -1);
  });
  const path = scope.dataset.path;
  const row = abFindRow(path);
  const badge = row && row.querySelector('.ab-custom');
  if (badge) badge.hidden = locked.length === 0;
}
function abLockChip(chip) {
  const scope = chip.closest('.dd');
  if (!scope) return;
  const field = chip.dataset.field;
  if (!chip.classList.contains('ab-lock-on')) {
    // unlocked: editing is how a field gets locked, so take the operator to the box
    const input = field === 'asin'
      ? scope.querySelector('input[data-asin]')
      : scope.querySelector('input.ab-in[data-field="' + field + '"]');
    if (input) input.focus();
    return;
  }
  chip.disabled = true;
  const body = {action:'unlock', path: scope.dataset.path, field: field};
  const edit = typeof abBookEdit === 'function' && abBookEdit(chip, body);
  fetch('/api/unit', {method:'POST', headers:{'Content-Type':'application/json'},
                     body: JSON.stringify(body)})
    .then(r => abJson(r).then(body => ({ok: r.ok, body: body})))
    .then(res => {
      chip.disabled = false;
      if (edit) edit(res.body);
      if (!res.ok) {
        if (!res.body.changes) abToast(res.body.error || 'Could not unlock. Try again.');
        return;
      }
      if (!edit && field !== 'asin') {
        const input = scope.querySelector('input.ab-in[data-field="' + field + '"]');
        if (input) input.defaultValue = input.value = '';
      }
      abMarkLocks(scope, res.body.locked || []);
      abToast(field === 'asin'
        ? 'Unlocked - Re-check against Audible to match this book on its own again'
        : 'Unlocked - this field follows the catalog again');
    })
    .catch(() => { chip.disabled = false; abToast(AB_DOWN); });
}
// Open and close the row's action menu.
function abMenuOpen() { return document.querySelector('.ab-menu:not([hidden])'); }
function abMenuClose(restoreFocus) {
  const menu = abMenuOpen();
  if (!menu) return;
  menu.hidden = true;
  const kebab = menu.parentElement.querySelector('.ab-kebab');
  if (kebab) {
    kebab.setAttribute('aria-expanded', 'false');
    if (restoreFocus) kebab.focus();
  }
}
function abMenuToggle(kebab) {
  const menu = kebab.parentElement.querySelector('.ab-menu');
  if (!menu) return;
  const wasOpen = !menu.hidden;
  abMenuClose(false);
  if (wasOpen) return;
  menu.hidden = false;
  kebab.setAttribute('aria-expanded', 'true');
  const first = menu.querySelector('[role="menuitem"]');
  if (first) first.focus();
}
function abMenuPick(item) {
  const wrap = item.closest('.ab-kebabwrap');
  const kebab = wrap && wrap.querySelector('.ab-kebab');
  const row = item.closest('tr.urow');
  const act = item.dataset.act;
  abMenuClose(false);
  if (!row || !kebab) return;
  if (act === 'asin') {
    abEditAsin(row);
  } else if (act === 'recheck' || act === 'force') {
    abUnitAction(item, act);
  } else if (act === 'delete') {
    // the kebab is the trigger: Cancel returns focus to something that is still visible
    abOpenDeleteModal(kebab);
  }
}
document.addEventListener('click', function(e) {
  if (!e.target.closest || !e.target.closest('.ab-kebabwrap')) abMenuClose(false);
});
document.addEventListener('keydown', function(e) {
  const menu = abMenuOpen();
  if (!menu) {
    if (e.key === 'ArrowDown' && e.target.classList && e.target.classList.contains('ab-kebab')) {
      e.preventDefault();
      abMenuToggle(e.target);
    }
    return;
  }
  const items = [...menu.querySelectorAll('[role="menuitem"]')];
  const at = items.indexOf(document.activeElement);
  if (e.key === 'Escape') {
    e.preventDefault();
    abMenuClose(true);
  } else if (e.key === 'ArrowDown') {
    e.preventDefault();
    items[(at + 1) % items.length].focus();
  } else if (e.key === 'ArrowUp') {
    e.preventDefault();
    items[(at - 1 + items.length) % items.length].focus();
  } else if (e.key === 'Home') {
    e.preventDefault();
    items[0].focus();
  } else if (e.key === 'End') {
    e.preventDefault();
    items[items.length - 1].focus();
  } else if (e.key === 'Tab') {
    abMenuClose(false);
  }
});
// Enter (or Space) on a focused row opens its book window
function abRowKey(ev, row) {
  if (ev.target !== row || (ev.key !== 'Enter' && ev.key !== ' ')) return;
  ev.preventDefault();
  abOpenBook(row, null);
}
// ---- three views of one list (LIBRARY-REDESIGN): grid / list / table are CSS on #ab-books, the rows are
// the same rows. The chosen view is remembered in localStorage; ?view= in the address wins over it.
const AB_VIEW_KEY = 'audiobind_view';
const AB_VIEWS = ['grid', 'list', 'table'];
function abSetView(mode, remember) {
  if (AB_VIEWS.indexOf(mode) === -1) mode = AB_VIEWS[0];
  const books = document.getElementById('ab-books');
  if (books) books.dataset.view = mode;
  document.querySelectorAll('.ab-viewswitch [role="radio"]').forEach(b => {
    const on = b.dataset.view === mode;
    b.setAttribute('aria-checked', on ? 'true' : 'false');
    b.classList.toggle('ab-von', on);
    b.tabIndex = on ? 0 : -1;
  });
  if (!remember) return;
  try { localStorage.setItem(AB_VIEW_KEY, mode); } catch (e) {}
  try {
    const url = new URL(location.href);
    if (url.searchParams.has('view')) {
      url.searchParams.set('view', mode);
      history.replaceState(null, '', url);
    }
  } catch (e) {}
}
// the switcher is a radio group: the arrows move the choice
function abViewKey(ev, btn) {
  const at = AB_VIEWS.indexOf(btn.dataset.view);
  let next = -1;
  const n = AB_VIEWS.length;
  if (ev.key === 'ArrowRight' || ev.key === 'ArrowDown') next = (at + 1) % n;
  else if (ev.key === 'ArrowLeft' || ev.key === 'ArrowUp') next = (at - 1 + n) % n;
  if (next < 0) return;
  ev.preventDefault();
  abSetView(AB_VIEWS[next], true);
  const to = document.querySelector('.ab-viewswitch [data-view="' + AB_VIEWS[next] + '"]');
  if (to) to.focus();
}
(function () {
  let want = '';
  try {
    if (!new URLSearchParams(location.search).get('view')) want = localStorage.getItem(AB_VIEW_KEY) || '';
  } catch (e) {}
  if (want) abSetView(want, false);
})();
const AB_NUMERIC = {why: true, tier: true, status: true, runtime: true, scan: true, title: false};
let abSort = {column: window.AB_SORT_COLUMN || 'scan', dir: window.AB_SORT_DIR || 'desc'};
function abSearchBox() { return document.getElementById('ab-search'); }
// the filter bar as the rows read it: the words typed in the search box. Status, source and series are the
// server's (they are in the address and cover the whole library, not only the rows on this page).
function abFilters() {
  const box = abSearchBox();
  return {terms: ((box && box.value) || '').trim().toLowerCase().split(/\\s+/).filter(Boolean)};
}
function abResetFilters() {
  const box = abSearchBox();
  if (box) box.value = '';
}
function abRowMatches(row, f) {
  if (!f.terms.length) return true;
  const hay = (row.dataset.search || '').toLowerCase();
  return f.terms.every(t => hay.indexOf(t) !== -1);
}
function abCompare(a, b, column, dir) {
  const key = 'sort' + column.charAt(0).toUpperCase() + column.slice(1);
  let x = a.dataset[key], y = b.dataset[key];
  let result;
  if (AB_NUMERIC[column]) {
    result = (parseFloat(x) || 0) - (parseFloat(y) || 0);
  } else {
    result = String(x || '').localeCompare(String(y || ''));
  }
  if (result === 0) {
    result = String(a.dataset.sortTitle || '').localeCompare(String(b.dataset.sortTitle || ''));
    return result;
  }
  return dir === 'desc' ? -result : result;
}
function abApplyView() {
  const body = document.getElementById('ab-body');
  if (!body) return;
  abUpdateWiden();
  const f = abFilters();
  const rows = [...body.querySelectorAll('tr.urow')];
  let shown = 0;
  rows.forEach(row => {
    const hit = abRowMatches(row, f);
    row.hidden = !hit;
    if (hit) shown += 1;
  });
  rows.sort((p, q) => abCompare(p, q, abSort.column, abSort.dir));
  const heads = [...body.querySelectorAll('tr.ab-group')];
  if (heads.length) {
    // "Needs you": sort inside each group, keep the groups in their order
    heads.forEach(head => {
      const group = head.dataset.group;
      body.appendChild(head);
      let hits = 0;
      rows.forEach(row => {
        if (row.dataset.group !== group) return;
        if (!row.hidden) hits += 1;
        body.appendChild(row);
      });
      head.hidden = hits === 0;
    });
  } else {
    rows.forEach(row => body.appendChild(row));
  }
  const empty = document.getElementById('ab-empty');
  if (empty) { body.appendChild(empty); empty.hidden = shown !== 0 || rows.length === 0; }
  // the Sort control shows the order the rows are in, whichever control set it
  const pick = document.getElementById('ab-f-sort');
  if (pick) {
    const key = abSort.column + ':' + abSort.dir;
    if (![...pick.options].some(o => o.value === key)) {
      const opt = document.createElement('option');
      opt.value = key;
      opt.textContent = (AB_SORT_WORDS[abSort.column] || abSort.column) + ', ' +
        (abSort.dir === 'desc' ? 'descending' : 'ascending');
      pick.insertBefore(opt, pick.firstChild);
    }
    pick.value = key;
  }
  document.querySelectorAll('th.ab-sort').forEach(th => {
    const on = th.dataset.column === abSort.column;
    th.classList.toggle('ab-on', on);
    th.setAttribute('aria-sort', on ? (abSort.dir === 'desc' ? 'descending' : 'ascending') : 'none');
    // the arrow marks the active sort only
    const arrow = th.querySelector('.ab-arrow');
    if (arrow) arrow.textContent = on ? (abSort.dir === 'desc' ? '\\u25bc' : '\\u25b2') : '';
  });
}
const AB_SORT_WORDS = {title: 'Title', why: 'Why', status: 'Status', tier: 'Match', runtime: 'Length',
                       scan: 'Recently changed'};
function abSortSave() {
  abApplyView();
  const saved = fetch('/api/control', {method:'POST', headers:{'Content-Type':'application/json'},
                        body: JSON.stringify({action:'sort', column: abSort.column,
                                              direction: abSort.dir})}).catch(() => {});
  if (!(window.AB_PAGES > 1)) return;
  // the server chose this page's books by the old order: ask for the new order from its first page, with
  // the same filters (they are all in the address)
  saved.then(() => {
    const url = new URL(location.href);
    url.searchParams.delete('page');
    location.href = url.toString();
  });
}
function abSortBy(column) {
  if (abSort.column === column) {
    abSort.dir = abSort.dir === 'asc' ? 'desc' : 'asc';
  } else {
    abSort.column = column;
    abSort.dir = (column === 'scan' || column === 'runtime') ? 'desc' : 'asc';
  }
  abSortSave();
}
// the filter bar's Sort: the same order the table headers set
function abSortPick(sel) {
  const parts = String(sel.value || '').split(':');
  if (parts.length !== 2) return;
  abSort = {column: parts[0], dir: parts[1] === 'desc' ? 'desc' : 'asc'};
  abSortSave();
}
// the status filter is the server's view: picking one loads it (with the search words, if any)
function abStatusPick(sel) {
  try { sessionStorage.removeItem(SEARCH_KEY); } catch (e) {}
  if (sel.form) sel.form.submit();
}
function abWidenSearch() {
  const query = abSearchBox().value.trim();
  if (!query) return;
  const url = new URL(location.href);
  // Keep the original URL byte for byte, even when the search was only typed on this page.
  history.replaceState({...history.state, localQuery:abSearchBox().value}, '', location.href);
  for (const key of ['status','source','series','page']) url.searchParams.delete(key);
  url.searchParams.set('q', query);
  url.searchParams.set('view', document.getElementById('ab-books').dataset.view);
  // Replace a duplicate entry with a document navigation. Reloading after pushing the
  // wider URL leaves Back on the wider document in Chromium, with only its address changed.
  history.pushState(null, '', location.href);
  location.replace(url);
}
function abUpdateWiden() {
  const wider = document.getElementById('ab-widen');
  if (!wider) return;
  const query = abSearchBox().value.trim();
  document.getElementById('ab-scope-default').hidden = !!query;
  wider.hidden = !query;
  wider.querySelector('span').textContent = query;
  wider.querySelector('button').textContent = 'Search all books for “' + query + '”';
}
function abSearchChanged() {
  const box = abSearchBox();
  try { sessionStorage.setItem(SEARCH_KEY, (box && box.value) || ''); } catch (e) {}
  abApplyView();
}
// the one Clear: every filter back to its default (a server-side search or status view is left)
function abClearSearch() {
  try { sessionStorage.removeItem(SEARCH_KEY); } catch (e) {}
  if (window.AB_QUERY || window.AB_STATUS || window.AB_SERIES || window.AB_SOURCE || window.AB_PAGES > 1) {
    window.location.href = '/';
    return;
  }
  abResetFilters();
  const box = abSearchBox();
  if (box) box.focus();
  abSearchChanged();
}
document.addEventListener('DOMContentLoaded', () => {
  const box = abSearchBox();
  if (box) {
    if (!box.value) {
      try { box.value = sessionStorage.getItem(SEARCH_KEY) || ''; } catch (e) {}
    }
    if (history.state && history.state.localQuery) box.value = history.state.localQuery;
    document.getElementById('ab-books').addEventListener('click', ev => {
      if (ev.target.closest('#ab-widen button')) abWidenSearch();
    });
    box.addEventListener('input', abSearchChanged);
  }
  // each sortable header holds a real <button>: mouse, Enter and Space all land here
  document.querySelectorAll('th.ab-sort').forEach(th => {
    th.addEventListener('click', () => abSortBy(th.dataset.column));
  });
  abApplyView();
});
function abBusy() {
  if (abBookOpen()) return true;
  if (abMenuOpen()) return true;
  if (abModalOpen()) return true;  // F04: the delete confirmation, opened from the row's menu
  const el = document.activeElement;
  if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT')) return true;
  return false;
}
let abScanToastDone = false, abPassRun = 0;
function abScanSummary(lr) {
  // "Scan finished in 12 s - 2 new books, nothing converted": the run row's own counts
  const start = lr.started_at == null ? lr.finished_at : lr.started_at;
  const secs = Math.max(0, Math.round((lr.finished_at || 0) - (start || 0)));
  const took = secs < 60 ? secs + ' s' : Math.floor(secs / 60) + ' min ' + (secs % 60) + ' s';
  const found = lr.seen || 0, converted = lr.converted || 0;
  const parts = [found ? found + (found === 1 ? ' new book' : ' new books') : 'nothing new',
                 converted ? converted + ' converted' : 'nothing converted'];
  // a dry run plans books and writes nothing: never counted as converted (2026-12-25-ux-2)
  if (lr.planned) parts.push(lr.planned + ' planned (dry run - nothing written)');
  if (lr.held) parts.push(lr.held + ' held');
  if (lr.failed) parts.push(lr.failed + ' failed');
  return 'Scan finished in ' + took + ' - ' + parts.join(', ');
}
function abScanFinishedToast(d) {
  // called on every poll. A pass can end faster than the first poll, so a page also announces a
  // scan that finished moments before it loaded; a pass seen running is announced when its run row
  // is finished (the row closes just after the scanning flag drops, so that may take one more poll)
  const lr = d.last_run || {};
  // 2026-12-28-F03: a pass that ended with an error closes no run row, so it is announced from
  // scan_error instead - once, with its reason - and the header line beside the scan age says so
  const se = d.scan_error || null, errAt = se && se.at ? se.at : 0;
  const line = document.getElementById('ab-scan-fail');
  if (line && !errAt) { line.hidden = true; line.textContent = ''; }
  const seenAt = abScanFinishedToast.errAt;
  abScanFinishedToast.errAt = errAt;
  if (errAt && errAt !== seenAt && (seenAt !== undefined || Date.now() / 1000 - errAt <= 20)) {
    if (line) { line.textContent = 'Last scan failed just now: ' + se.reason; line.hidden = false; }
    abPassRun = 0;
    abScanToastDone = true;
    abToast('Scan failed: ' + se.reason);
    return;
  }
  if (d.scan && d.scan.scanning) {
    abScanToastDone = true;
    if (lr.id && !lr.finished_at) abPassRun = lr.id;
    return;
  }
  if (abPassRun) {
    if (lr.id === abPassRun && lr.finished_at) { abPassRun = 0; abToast(abScanSummary(lr)); }
    else if (lr.id !== abPassRun) abPassRun = 0;
    return;
  }
  if (abScanToastDone) return;
  abScanToastDone = true;
  if (!lr.finished_at) return;
  if (Date.now() / 1000 - lr.finished_at > 20) return;
  abToast(abScanSummary(lr));
}
function abScanUI(scan, label, running) {
  const live = document.getElementById('ab-scanlive');
  const btn = document.getElementById('ab-scanbtn');
  const re = document.getElementById('ab-recheckbtn');
  if (!live) return;
  live.hidden = false;
  const text = document.getElementById('ab-scanlive-text');
  // one encode, one line: a scan encodes inline, so the Now-encoding card already names the
  // book and counts its percent. While that card is on the page the scan line keeps to the
  // pass counter instead of naming the same book a second time at a disagreeing percent.
  const counter = 'Scanning ' + (scan.done || 0) + '/' + (scan.total || 0) + '\u2026';
  if (text) text.textContent = running ? counter : (label || counter);
  // the pass counter lives on the button; the line beside the row keeps the book's name while it encodes
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Scanning ' + (scan.done || 0) + ' / ' + (scan.total || 0) + '\u2026';
  }
  if (re) re.disabled = true;
}
function abScanIdle(paused) {
  // 2026-12-25-ux-10: paused, the loop drops a scan request (paused_tick clears it), so both
  // buttons stay disabled as the server renders them and the note points at Resume
  const live = document.getElementById('ab-scanlive');
  const btn = document.getElementById('ab-scanbtn');
  const re = document.getElementById('ab-recheckbtn');
  const note = document.getElementById('ab-pausednote');
  if (live) live.hidden = true;
  if (btn && btn.disabled) { btn.disabled = !!paused; btn.textContent = 'Scan for new books'; }
  if (re) re.disabled = !!paused;
  if (note) note.hidden = !paused;
}
function abAuthed(r) {
  if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
  // a refusal from a running server (503 at the connection cap) is a failed poll, not an empty answer
  if (r.ok === false) throw new Error('HTTP ' + r.status);
  return r.json();
}
function abDur(s) {
  s = Math.max(0, Math.floor(Number(s) || 0));
  if (s < 60) return s + 's';
  if (s < 3600) return Math.floor(s / 60) + 'm';
  const m = Math.floor((s % 3600) / 60);
  return Math.floor(s / 3600) + 'h ' + (m < 10 ? '0' : '') + m + 'm';
}
// the encode strip's speed / ETA / elapsed, rebuilt from /api/state with text nodes only
function abQMeta(prog) {
  const box = document.getElementById('ab-qprog');
  if (!box) return;
  const parts = [];
  const add = (bold, rest) => {
    const f = document.createDocumentFragment();
    if (bold) { const b = document.createElement('b'); b.textContent = bold; f.appendChild(b); }
    f.appendChild(document.createTextNode(rest));
    parts.push(f);
  };
  if (!prog || !Object.keys(prog).length) {
    add('', 'analysing - the bar appears once encoding starts');
  } else {
    if (prog.speed) add(prog.speed + 'x', ' realtime');
    if (prog.eta) add(abDur(prog.eta), ' left');
    if (prog.elapsed) add('', abDur(prog.elapsed) + ' elapsed');
  }
  box.textContent = '';
  parts.forEach((f, i) => {
    if (i) box.appendChild(document.createTextNode(' \u00b7 '));
    box.appendChild(f);
  });
}
// the encode strip's bar, percent, title and speed/ETA/elapsed, rebuilt from /api/state
function abQBar(d) {
  const bar = document.getElementById('ab-qfill');
  if (!bar) return;
  const p = (d.progress && d.progress.percent) || 0;
  bar.style.width = p.toFixed(1) + '%';
  const label = document.getElementById('ab-qpct');
  if (label) label.textContent = p.toFixed(1) + '%';
  abQMeta(d.progress);
  const qt = document.getElementById('ab-qtitle');
  const name = d.current_title || d.current_unit;
  if (qt && name && qt.textContent !== name) qt.textContent = name;
}
// CONVERTING-IS-VISIBLE: the row of the book being encoded says so at once. Read from /api/state
// (the same poll that drives the Now-encoding card), never written to the row: a mirror of a real
// status would survive a crash and lie about it. Live 2026-12-07: a Recheck that started a long
// encode left the row reading "Check matches", so the click looked like it did nothing.
let abEncodedPath = '';
function abMarkEncoding(d) {
  const path = (d && d.current_unit) || '';
  if (path === abEncodedPath) return;
  document.querySelectorAll('tr.urow.ab-converting').forEach(row => {
    row.classList.remove('ab-converting');
    const pill = row.querySelector('.ab-statuscell .pill');
    if (pill && row.dataset.prevStatus) pill.textContent = row.dataset.prevStatus;
    delete row.dataset.prevStatus;
  });
  abEncodedPath = path;
  if (!path) return;
  const row = [...document.querySelectorAll('tr.urow')].find(r => r.dataset.path === path);
  const pill = row && row.querySelector('.ab-statuscell .pill');
  if (!pill) return;
  row.dataset.prevStatus = pill.textContent;
  pill.textContent = 'Converting';
  row.classList.add('ab-converting');
}
// P7: the rail's two numbers, patched from the poll while a scan runs instead of reloading the page for
// them. The server computes them the way the page does (/api/state "rail").
function abPatchRail(rail) {
  if (!rail) return;
  const total = document.getElementById('ab-rail-total');
  const need = document.getElementById('ab-rail-attention');
  if (total) total.textContent = String(rail.total);
  if (need) {
    need.textContent = String(rail.attention);
    if (need.parentElement) need.parentElement.classList.toggle('ab-alert', rail.attention > 0);
  }
}
// One status poll. Resolves 'active' while something is running, scanning, waiting or has just moved,
// 'idle' when nothing is happening (the poller then waits longer); rejects when the answer did not come.
// A reload happens only when rows have to change: the books moved (rev / waiting list), or the encode
// card is on a page where nothing encodes any more. Progress, the scan line and the rail counts are
// patched in place.
function tick() {
  const ctl = typeof AbortController === 'function' ? new AbortController() : null;
  const cut = ctl ? setTimeout(() => ctl.abort(), 15000) : 0;  // a connection that never answers is a failure
  return fetch('/api/state', ctl ? {signal: ctl.signal} : undefined).then(abAuthed).then(d => {
    clearTimeout(cut);
    const strip = document.getElementById('ab-failed-strip');
    if (strip && !window.abChecking) {
      strip.hidden = !!(d.scan && d.scan.scanning);
      const button = strip.querySelector('button');
      if (button) button.disabled = !!d.paused;
    }
    if (window.abChecking) {
      const p = d.failed_progress;
      if (p) abFailedProgress(window.abChecking, p.current, p.total);
      return 'active';
    }
    const moved = abWatchState(d);
    abScanFinishedToast(d);
    abMarkEncoding(d);
    const scanning = !!(d.scan && d.scan.scanning);
    if (scanning) { abScanUI(d.scan, d.scan_label, d.running); abPatchRail(d.rail); }
    else abScanIdle(!!d.paused);
    const active = scanning || !!d.running || !!(d.waiting && d.waiting.length) || moved;
    const bar = document.getElementById('ab-qfill');
    if (!bar) return active ? 'active' : 'idle';
    // a scan encodes inline, so the card is driven by the same encode as the scan line: it
    // keeps counting during a scan instead of freezing at the percent the page was built with
    if (d.running) { abQBar(d); return 'active'; }
    if (!scanning && !moved && !abBusy()) abReloadKeepPlace();
    return 'active';
  }, err => { clearTimeout(cut); throw err; });
}
window.addEventListener('pagehide', () => {
  const win = abBookWin(), path = win && win.lastVisited;
  if (!path) return;
  try { sessionStorage.setItem('abLastBook', JSON.stringify([location.href, path])); } catch (e) {}
});
document.addEventListener('DOMContentLoaded', () => {
  // ?open=<path> (Use this ASIN for a book another view held) opens its window at the ASIN box;
  // otherwise a manual re-check that still needs a decision re-opens its book's window
  let want = '', book = '';
  try {
    const qs = new URLSearchParams(location.search);
    want = qs.get('open') || '';
    book = qs.get('book') || '';
  } catch (e) {}
  const url = new URL(location.href);
  if (url.searchParams.has('focusBook')) {
    const path = url.searchParams.get('focusBook');
    const target = abFindRow(path);
    url.searchParams.delete('focusBook');
    history.replaceState(null, '', url);
    if (target) { abRevealRow(target); target.focus(); }
    else abFocusOtherPage(url, path);
    return;
  }
  const row = want ? abFindRow(want) : null;
  if (row) { abFocusAsin(row); return; }
  // ?book= after ?open=, so Use this ASIN still wins over a stale book; dropped from the address
  // once read, so the page's own reloads do not reopen the window
  if (book) {
    try {
      const qs = new URLSearchParams(location.search);
      qs.delete('book');
      const rest = qs.toString();
      history.replaceState(null, '', location.pathname + (rest ? '?' + rest : '') + location.hash);
    } catch (e) {}
    if (abOpenBookFromLink(book)) return;
  }
  try {
    const saved = JSON.parse(sessionStorage.getItem('abLastBook') || 'null');
    sessionStorage.removeItem('abLastBook');
    if (saved && saved[0] === location.href) {
      const last = abFindRow(saved[1]);
      if (last && !last.hidden) { last.focus(); return; }
      abFocusOtherPage(url, saved[1]);
    }
  } catch (e) {}
  const back = document.querySelector('tr.urow[data-reopen]');
  if (back) abOpenBook(back, null);
});
const abLibraryPoll = abPollStart(tick, 2000);
let lastCounts = null;
// 2026-12-26-web-6: what the encode strip shows - whether a book encodes, which one, the queue and the
// waiting list - read the same way from the page's AB_CTL and from an /api/state answer
function abCtlSig(c) {
  return JSON.stringify([!!c.running, c.current_unit || '', (c.queue && c.queue.units) || [],
    (c.waiting || []).map(w => w.unit)]);
}
// F12: reads the /api/state answer tick() already fetched - it used to fetch its own every 5 s, so
// each open tab asked twice for the same snapshot, both times through the State lock
function abWatchState(d) {
  // rev moves even when a re-check ends in the same status, so a manual
  // Retry now / Choose the exact Audible edition always gets its fresh detail rendered
  const sig = JSON.stringify(d.counts) + '|' + d.running + '|' + (d.rev || '') + '|'
    + (d.scan && d.scan.scanning ? 'S' : '') + '|' + JSON.stringify(d.waiting || []);
  // ux-10: the first answer is the baseline only if it is what the page shows. When the server has moved
  // past the revision the page was built from (a conversion finished while the tab sat hidden, or before
  // the first poll with a book window open), that change is still pending: '' never equals a signature,
  // so every poll counts it as moved until the page has actually reloaded
  // 2026-12-26-web-6: and the encode strip the page drew (AB_CTL) has to be what the answer describes: a
  // queue entry that finished without moving the revision left a stale strip and its book hidden
  if (lastCounts === null) {
    const behind = !!(window.AB_REV && d.rev && d.rev !== window.AB_REV)
      || !!(window.AB_CTL && abCtlSig(window.AB_CTL) !== abCtlSig(d));
    lastCounts = behind ? '' : sig;
    if (!behind) return false;
  }
  const moved = sig !== lastCounts;
  if (moved && !abBusy() && !(d.scan && d.scan.scanning)) { abReloadKeepPlace(); }
  return moved;
}
"""

# ---------------------------------------------------------------------------- Settings page: numbered tiles
# Inserted as values (STYLES/SETTINGS_SCRIPT are never .format()ed), so the braces below are plain CSS/JS. The
# tile markup itself is built by render_tiles() with f-strings, never placed inside a page template.
OVERVIEW_STYLES = """
/* Numbered tiles (Settings tabs) and the Library page's one Settings line */
.ab-ov{flex:none;margin:12px 24px 0}
.ab-ov.ab-ov-settings{margin:12px 0 0;min-width:0}
.ab-ov-line{flex:none;margin:10px 24px 0;font-size:14px;color:var(--ab-text2);display:flex;flex-wrap:wrap;
  align-items:center;gap:4px 7px;overflow-wrap:anywhere}
.ab-ov-line .ab-ov-dot.ab-ov-red{background:var(--ab-red)}
.ab-ov-line .ab-ov-dot.ab-ov-amber{background:var(--ab-amber)}
.ab-ov-card{margin-top:12px;background:var(--ab-surface);border:1px solid var(--ab-border);border-radius:10px;
  padding:4px 12px 12px;min-width:0}
.ab-ov-hidden{margin:14px 0 0;font-size:14.5px;color:var(--ab-text3)}
.ab-ov-body .ab-setting{min-width:0}
.ab-ov-body .ab-in,.ab-ov-body textarea{max-width:100%;box-sizing:border-box}
.ab-ov-body .ab-acct{margin-top:10px}
.ab-ov-head{font-size:12px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;
  color:var(--ab-text3);margin:0 0 6px}
.ab-ov-tiles{list-style:none;margin:0;padding:0;display:grid;gap:6px}
.ab-ov-tile{background:var(--ab-surface);border:1px solid var(--ab-border);border-radius:10px;min-width:0}
.ab-ov-tile.ab-ov-done{opacity:.72}
.ab-ov-tile.ab-ov-done:hover,.ab-ov-tile.ab-ov-done:focus-within,
.ab-ov-tile.ab-ov-done:has(details[open]){opacity:1}
.ab-ov-tile summary{list-style:none;cursor:pointer;display:grid;grid-template-columns:auto minmax(0,1fr) auto;
  column-gap:10px;row-gap:2px;align-items:start;padding:10px 12px;min-height:44px;box-sizing:border-box}
.ab-ov-tile summary::-webkit-details-marker{display:none}
.ab-ov-tile summary:focus-visible{outline:2px solid var(--ab-accent-bright);outline-offset:-2px;
  border-radius:10px}
.ab-ov-n{grid-column:1;grid-row:1;align-self:start;width:22px;height:22px;border-radius:50%;
  display:inline-flex;align-items:center;justify-content:center;font-size:13px;font-weight:600;
  color:var(--ab-text2);
  background:var(--ab-surface2);border:1px solid var(--ab-border)}
.ab-ov-name{grid-column:2;grid-row:1;display:flex;align-items:center;gap:7px;min-height:22px;font-size:15px;
  font-weight:600;color:var(--ab-text)}
.ab-ov-sub{grid-column:2;grid-row:2;font-size:14px;color:var(--ab-text3);line-height:1.45;
  overflow-wrap:anywhere}
.ab-ov-chev{grid-column:3;grid-row:1;align-self:start;min-height:22px;display:inline-flex;align-items:center;
  font-size:13px;color:var(--ab-text3)}
.ab-ov-chev::after{content:"Open \\25BE"}
.ab-ov-tile details[open] .ab-ov-chev::after{content:"Close \\25B4"}
.ab-ov-dot{width:8px;height:8px;border-radius:50%;flex:none;background:var(--ab-text4)}
.ab-ov-green .ab-ov-dot{background:var(--ab-green)}
.ab-ov-amber .ab-ov-dot{background:var(--ab-amber)}
.ab-ov-red .ab-ov-dot{background:var(--ab-red)}
.ab-ov-word{font-size:12.5px;font-weight:500;color:var(--ab-text3)}
.ab-ov-amber .ab-ov-word{color:var(--ab-amber)}
.ab-ov-red .ab-ov-word{color:var(--ab-red)}
.ab-ov-body{padding:0 12px 12px 44px;font-size:14px;color:var(--ab-text2);line-height:1.55;
  overflow-wrap:anywhere}
.ab-ov-steps{margin:0 0 8px;padding-left:18px}
.ab-ov-steps li+li{margin-top:4px}
.ab-ov-why{color:var(--ab-text3)}
.ab-ov-field{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;margin:6px 0}
.ab-ov-field label{min-width:150px;color:var(--ab-text2)}
.ab-ov-field .ab-in{width:auto;max-width:100%;min-height:36px}
.ab-ov-row{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:8px}
.ab-ov-row .btn{min-height:36px}
.ab-ov-result{flex:1 1 220px;min-width:0}
.ab-ov-opt{margin-top:6px;background:var(--ab-surface);border:1px solid var(--ab-border);border-radius:10px}
.ab-ov-opt>summary{cursor:pointer;min-height:44px;box-sizing:border-box;display:flex;align-items:center;
  gap:8px;padding:10px 12px;font-size:14.5px;font-weight:600;color:var(--ab-text2)}
.ab-ov-opt>summary small{font-weight:400;color:var(--ab-text3)}
.ab-ov-opt .ab-ov-body{padding-left:12px}
@media(max-width:640px){
  .ab-ov{margin:10px 12px 0}
  .ab-ov.ab-ov-settings{margin:10px 0 0}
  .ab-ov-line{margin:10px 12px 0}
  .ab-ov-body{padding-left:12px}
  .ab-ov-field label{min-width:0;flex:1 1 100%}
  .ab-ov-row .btn{min-height:44px}
  .ab-ov-body select,.ab-ov-body input:not([type=checkbox]),.ab-ov-body textarea,.ab-ov-body .btn,
  .ab-ov-card .ab-in,.ab-ov-card .btn,.ab-ov-card .ab-save,.ab-ov-body .ab-src-reset{min-height:44px}
  .ab-ov-body select,.ab-ov-body input[type=text],.ab-ov-body input[type=password],
  .ab-ov-body input[type=number],.ab-ov-body textarea{width:100%}
  .ab-ov-body input[type=range]{flex:1 1 auto;min-width:0}
  .ab-ov-body details>summary{min-height:44px;display:flex;align-items:center}
}
"""

OVERVIEW_SCRIPT = """
// ---- Settings tiles: Check (one POST, the answer said in words)
function abOvCheck(btn, tile) {
  const out = document.getElementById('ab-ov-result-' + tile);
  btn.disabled = true;
  if (out) { out.className = 'ab-fb ab-ov-result'; out.textContent = 'checking\\u2026'; }
  fetch('/api/overview/check', {method:'POST', headers:{'Content-Type':'application/json'},
                                body: JSON.stringify({tile: tile})})
    .then(r => {
      if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
      return r.json().then(res => ({ok: r.ok, res: res}));
    })
    .then(out2 => {
      btn.disabled = false;
      if (!out) return;
      const good = out2.ok && out2.res.ok;
      out.className = 'ab-fb ab-ov-result ' + (good ? 'ab-good' : 'ab-bad');
      out.textContent = out2.res.message || out2.res.error || 'that did not work';
    })
    .catch(err => {
      btn.disabled = false;
      if (String(err && err.message) === 'signed out') return;
      if (!out) return;
      out.className = 'ab-fb ab-ov-result ab-bad';
      out.textContent = 'Could not reach Audiobind - nothing was tested.';
    });
}
// The keys of the settings inside one tile (boxId, may be ''), plus any named in extra
function abTileKeys(boxId, extra) {
  const box = boxId ? document.getElementById(boxId) : null;
  const only = new Set(box ? [...box.querySelectorAll('[data-setting]')].map(w => w.dataset.setting) : []);
  if (boxId === 'ab-tile-tracker-body') {
    for (const key of ['abt_url', 'abt_apikey', 'abt_download_path']) only.delete(key);
  }
  (extra || []).forEach(key => only.add(key));
  return only;
}
// A tile's own Save: the page's save, limited to the settings inside that tile (the rest stay as typed)
function abSaveTile(boxId) {
  return abSaveSettings(boxId + '-fb', false, abTileKeys(boxId));
}
// Scanning > Dry run: a state, flipped in place (no reload, so nothing typed elsewhere is lost)
function abTileDry(btn) {
  const on = btn.getAttribute('aria-pressed') !== 'true';
  const fb = document.getElementById('ab-scan-dry-fb');
  btn.disabled = true;
  fetch('/api/control', {method:'POST', headers:{'Content-Type':'application/json'},
                         body: JSON.stringify({action: 'dry_run', value: on})})
    .then(r => {
      if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
      return r.json().then(res => ({ok: r.ok, res: res}));
    })
    .then(out => {
      btn.disabled = false;
      if (!out.ok) {
        fb.className = 'ab-fb ab-ov-result ab-bad'; fb.textContent = out.res.error || 'not changed'; return;
      }
      btn.setAttribute('aria-pressed', String(on));
      btn.classList.toggle('on', on);
      fb.className = 'ab-fb ab-ov-result ab-good';
      fb.textContent = on ? 'dry run on: books are planned, nothing is written'
                          : 'dry run off: books are converted';
    })
    .catch(err => {
      btn.disabled = false;
      if (String(err && err.message) === 'signed out') return;
      fb.className = 'ab-fb ab-ov-result ab-bad';
      fb.textContent = 'Could not reach Audiobind - nothing was changed.';
    });
}
// ---- Settings tabs. P7: the page is sent with the panel that was asked for; the others are empty
// placeholders (data-lazy) fetched from /api/settings-panel the first time their tab is opened. A panel
// that has been opened stays mounted, so an unsaved edit in it survives switching tabs and nothing is
// fetched twice. The links stay plain links (?tab=), so a bookmark, a refresh, a new tab or no script at
// all still lands on the tab. Save only ever posts the fields that are on the page and differ from what
// the server last had, so a panel that is not mounted can never reset a saved value.
const abPanelLoads = {};
let abHintSeq = 0;
function abPanelMounted(panel) {
  if (typeof abNameSettings === 'function') abNameSettings(panel);
  if (typeof abInitProfile === 'function') abInitProfile();
  if (typeof abIndexResume === 'function') abIndexResume();
}
function abMountPanel(panel) {
  const name = panel.dataset.tab;
  if (!panel.hasAttribute('data-lazy')) return Promise.resolve(true);
  if (abPanelLoads[name]) return abPanelLoads[name];
  panel.setAttribute('aria-busy', 'true');
  const wait = document.createElement('p');
  wait.className = 'ab-hint';
  wait.textContent = 'Loading this section\u2026';
  panel.textContent = '';
  panel.appendChild(wait);
  const load = fetch('/api/settings-panel?tab=' + encodeURIComponent(name))
    .then(r => {
      if (r.ok === false) throw new Error('HTTP ' + r.status);
      return r.text();
    })
    .then(html => {
      panel.innerHTML = html;
      panel.removeAttribute('data-lazy');
      panel.removeAttribute('aria-busy');
      abPanelMounted(panel);
      return true;
    })
    .catch(() => {
      delete abPanelLoads[name];  // the next click on the tab asks again
      panel.removeAttribute('aria-busy');
      const bad = document.createElement('p');
      bad.className = 'ab-hint ab-bad';
      bad.appendChild(document.createTextNode('This section could not be loaded. Click its tab again, or '));
      const link = document.createElement('a');
      link.href = '/settings?tab=' + encodeURIComponent(name);
      link.textContent = 'open it on its own page';
      bad.appendChild(link);
      bad.appendChild(document.createTextNode('.'));
      panel.textContent = '';
      panel.appendChild(bad);
      return false;
    });
  abPanelLoads[name] = load;
  return load;
}
function abShowTab(name, push) {
  const panel = document.getElementById('ab-tab-' + name);
  if (!panel || !panel.classList.contains('ab-tabpanel')) return false;
  document.querySelectorAll('.ab-tabpanel').forEach(p => { p.hidden = p !== panel; });
  document.querySelectorAll('.ab-tabs a').forEach(a => {
    const on = a.getAttribute('href') === '/settings?tab=' + name;
    a.classList.toggle('on', on);
    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
  const bar = document.querySelector('#ab-settings-form > .ab-editbar');
  if (bar) bar.hidden = name === 'account';
  if (push) history.pushState({tab: name}, '', '/settings?tab=' + name);
  if (panel.hasAttribute('data-lazy')) abMountPanel(panel);
  return true;
}
document.addEventListener('click', ev => {
  const a = ev.target.closest ? ev.target.closest('.ab-tabs a') : null;
  if (!a || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
  const name = (new URL(a.href, location.href).searchParams.get('tab') || '').toLowerCase();
  if (name && abShowTab(name, true)) ev.preventDefault();
});
window.addEventListener('popstate', () => {
  const name = (new URLSearchParams(location.search).get('tab') || '').toLowerCase();
  if (!abShowTab(name, false)) abShowTab('library', false);
});
function abFindMatches(index, terms) {
  function score(row) {
    const label = row.path.split(' › ').pop().toLowerCase();
    return terms.reduce((sum, t) => sum + (label.includes(t) ? 2 : 0)
      + (row.aliases.split(' ').includes(t) ? 3 : 0), 0);
  }
  return index.filter(row => {
    const text = (row.path + ' ' + row.words + ' ' + row.aliases).toLowerCase();
    return terms.every(word => text.includes(word));
  }).sort((a,b) => score(b) - score(a)).slice(0, 8);
}
function abFindSettings() {
  const box = document.getElementById('ab-find');
  if (!box) return;
  const index = AB_SETTINGS_INDEX.filter(row => row.tab !== 'watcher' || box.dataset.watcher === '1');
  const list = document.getElementById('ab-find-results');
  let selected = 0;
  function clear() { box.value = ''; list.replaceChildren(); }
  box.addEventListener('input', () => {
    list.replaceChildren();
    selected = 0;
    const query = box.value.trim();
    if (!query) return;
    const terms = query.toLowerCase().split(/\\s+/);
    const matches = abFindMatches(index, terms);
    if (!matches.length) {
      list.textContent = 'No setting matches “' + query + '”. Try: cookie, backup, egress, bitrate.';
    }
    matches.forEach((row, i) => {
      const link = document.createElement('a');
      link.href = '/settings?tab=' + row.tab + '#ab-find-' + row.key;
      if (!i) link.className = 'on';
      const text = row.path.toLowerCase();
      for (let pos = 0; pos < text.length;) {
        const word = terms.find(t => text.startsWith(t, pos));
        const part = document.createElement(word ? 'strong' : 'span');
        let end = pos + (word ? word.length : 1);
        while (!word && end < text.length && !terms.some(t => text.startsWith(t, end))) end++;
        part.textContent = row.path.slice(pos, end);
        link.appendChild(part);
        pos = end;
      }
      link.addEventListener('click', ev => {
        if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey) return;
        ev.preventDefault();
        history.pushState({tab: row.tab}, '', link.href);
        clear();
        abShowTab(row.tab, false);
        abOpenHash();
      });
      list.appendChild(link);
    });
  });
  box.addEventListener('keydown', ev => {
    const links = list.children;
    if (ev.isComposing) return;
    if (ev.key === 'Escape') clear();
    else if (!links.length) return;
    else if (ev.key === 'Enter') links[selected].click();
    else if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {
      links[selected].className = '';
      selected = (selected + (ev.key === 'ArrowDown' ? 1 : -1) + links.length) % links.length;
      links[selected].className = 'on';
      links[selected].scrollIntoView({block:'nearest'});
    } else return;
    ev.preventDefault();
  });
}
document.addEventListener('DOMContentLoaded', abFindSettings);
function abFindTarget(key) {
  const tab = new URLSearchParams(location.search).get('tab') || 'library';
  const panel = document.getElementById('ab-tab-' + tab);
  if (!panel) return;
  const hash = location.hash;
  abMountPanel(panel).then(ok => {
    if (!ok || panel.hidden || hash !== location.hash) return;
    const target = panel.querySelector('[data-setting="' + key + '"], [data-acct="' + key + '"]')
      || (key === 'output_path' && panel.querySelector('#ab-ov-check-library'))
      || panel.querySelector(key === 'profile' ? '#ab-profile' : key === 'dry_run' ? '#ab-scan-dry'
        : '#ab-watch-later, [data-acct="create"]');
    if (!target) return;
    for (let parent = target; parent; parent = parent.parentElement) {
      if (parent.tagName === 'DETAILS') parent.open = true;
    }
    const control = target.querySelector(key === 'password' ? 'input[type=password]'
      : 'input:not([type=hidden]),select,textarea,button') || target;
    if (control === target && target.tagName === 'P') target.tabIndex = -1;
    control.focus({preventScroll:true});
    target.scrollIntoView({block:'center'});
  });
}
// An anchor (#ab-tile-output, #library, ...) that lands inside a closed tile or the Optional group opens it.
// An anchor into a panel that has not been fetched yet fetches the panels first, once, then looks again.
function abOpenHash(retried) {
  if (!location.hash) return;
  const found = /^#ab-find-([a-z_]+)$/.exec(location.hash);
  if (found) return abFindTarget(found[1]);
  let el = null;
  try { el = document.querySelector(location.hash); } catch (e) { return; }
  if (!el) {
    const lazy = Array.from(document.querySelectorAll('.ab-tabpanel[data-lazy]'));
    if (retried === true || !lazy.length) return;
    Promise.all(lazy.map(abMountPanel)).then(() => abOpenHash(true));
    return;
  }
  const panel = el.closest('.ab-tabpanel');
  if (panel && panel.hidden) abShowTab(panel.dataset.tab, false);
  const own = el.querySelector(':scope > details');
  if (own) own.open = true;
  for (let d = el.closest('details'); d; d = d.parentElement ? d.parentElement.closest('details') : null) {
    d.open = true;
  }
  el.scrollIntoView();
}
document.addEventListener('DOMContentLoaded', () => abOpenHash());
window.addEventListener('hashchange', () => abOpenHash());
"""

STYLES += OVERVIEW_STYLES

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Audiobind &middot; {view_heading}</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="apple-touch-icon" href="/favicon.svg">
<meta name="theme-color" content="#5e6ad2">
<link rel="stylesheet" href="{styles_href}">
<script src="{nav_src}" defer></script>
<script src="{page_src}" defer></script></head><body>
<aside class="ab-rail">
  <div class="ab-rail-brand"><a href="/?status=all" title="Back to the library">Audiobind</a></div>
  <div class="ab-rail-label">Workspace</div>
  <nav class="ab-rail-section" aria-label="Main">
    <a class="ab-rail-item{lib_active}" href="/?status=all"{lib_current}>
      <span class="ab-glyph">&#8962;</span> Library
      <span class="ab-count" id="ab-rail-total">{rail_total}</span></a>
    <a class="ab-rail-item{rail_attention_alert}{att_active}" href="/?status=attention"{att_current}>
      <span class="ab-glyph">&#9888;</span> Needs your review
      <span class="ab-count" id="ab-rail-attention">{rail_attention_count}</span></a>
    {series_item}
    {discover_item}
    <a class="ab-rail-item" href="/settings">
      <span class="ab-glyph">&#9881;</span> Settings
      </a>
  </nav>
  <div class="ab-rail-spacer"></div>
  <div class="ab-rail-foot">
    {signout}
    <div>Version v{version}</div>
  </div>
</aside>

<div class="ab-scrim" hidden data-on-click="abNav(false)"></div>
<main class="ab-main">
  <header class="ab-topbar">
    <button class="ab-navbtn btn" type="button" aria-label="Open navigation" aria-controls="ab-rail"
            aria-expanded="false" data-on-click="abNav(true)">
      <span class="ab-navbars" aria-hidden="true"></span></button>
    <h1>{view_heading}</h1>
    <span class="ab-status{health_stale}">
      <span class="ab-dot"></span>{health_text}<small>&middot; {service_check_in}</small>
    </span>
    <span class="ab-scan-age">{scan_freshness}</span>{scan_failed}
  </header>

{ingest_warning}
{queue_strip}
{overview}
{feed_line}
{first_run}

  <section class="ab-controls" aria-label="Controls">
    {scan_button}
    {recheck_button}
    {pause_button}
    {stop_button}
    {paused_note}
    <div class="ab-preview-control">{dry_button}{dry_note}</div>
    <span id="ab-scanlive" hidden><span class="ab-spin"></span><span id="ab-scanlive-text">Scanning&hellip;</span></span>
    <span class="ab-spacer"></span>
  </section>

  <section class="ab-statsline" aria-label="Library statistics">
    <div class="ab-libprog">
      <div class="ab-libbar" role="progressbar" aria-labelledby="ab-libnum" aria-valuenow="{stat_pct_width}"
           aria-valuemin="0" aria-valuemax="100"><i class="ab-w{stat_pct_class}"></i></div>
      <span class="ab-libnum" id="ab-libnum"><b>{stat_conv}</b> of {stat_total} converted</span>
    </div>
    <details class="ab-libstats">
      <summary>Stats</summary>
      <div>{stat_hours} hours converted</div>
      <div>{stat_gb} GB written</div>
    </details>
  </section>

  <section class="ab-toolbar" aria-label="Filters and view">
    <form id="ab-searchform" class="ab-filterbar" method="get" action="/" role="search">
      <input id="ab-search" class="ab-search" name="q" type="search" autocomplete="off" spellcheck="false"
             aria-label="Search books" placeholder="Search title, author or folder&hellip;" value="{query}">
      <select id="ab-f-status" class="ab-fsel" name="status" aria-label="Status"
              data-on-change="abStatusPick(this)">{status_options}</select>
      <select id="ab-f-source" class="ab-fsel" name="source" aria-label="Source"
              data-on-change="abStatusPick(this)">{source_options}</select>
      <select id="ab-f-series" class="ab-fsel" name="series" aria-label="Series"
              data-on-change="abStatusPick(this)">
        <option value="">All series</option>{series_options}</select>
      <select id="ab-f-sort" class="ab-fsel" aria-label="Sort"
              data-on-change="abSortPick(this)">{sort_options}</select>
      <button class="ab-clear btn" type="button" data-on-click="abClearSearch()">Clear</button>
    </form>
    <div class="ab-viewswitch" role="radiogroup" aria-label="View">{view_switch}</div>
  </section>

{allclear}
{queue_reconcile_control}
  <div class="ab-tablewrap ab-books" id="ab-books" data-view="{view_mode}">
    <table class="ab-tbl">
    <colgroup>{colgroup}<col class="ab-actcol"></colgroup>
    <thead><tr>{headers}<th class="ab-actcol"></th></tr></thead>
    <tbody id="ab-body">{rows}
    <tr id="ab-empty" class="ab-empty" hidden>
      <td colspan="{columns}">{empty_message}{empty_more}</td></tr>
    </tbody></table>
  </div>
{pager}
</main>
<div id="ab-toast" role="status" aria-live="polite"></div>

<div id="ab-bookwin" class="ab-bookwin" hidden>
  <div class="ab-bookwin-scrim" data-on-click="abCloseBook()"></div>
  <div class="ab-bookwin-dialog" role="dialog" aria-modal="true" aria-labelledby="ab-book-title">
    <button type="button" class="ab-bookwin-close" aria-label="Close book details" title="Close (Esc)"
            data-on-click="abCloseBook()">&times;</button>
    <div id="ab-steps" hidden data-list="{book_list}">
      <button class="btn" aria-label="Previous book in this list" data-on-click="abStep(-1)">Previous</button>
      <span aria-live="polite"></span>
      <button class="btn" aria-label="Next book in this list" data-on-click="abStep(1)">Next</button>
    </div>
    <div id="ab-bookwin-body"></div>
  </div>
</div>

<div id="ab-modal" class="ab-modal" hidden>
  <div class="ab-modal-backdrop" data-on-click="abModalCancel()"></div>
  <div class="ab-modal-dialog" role="dialog" aria-modal="true" aria-labelledby="ab-modal-title" aria-describedby="ab-modal-warning">
    <h3 id="ab-modal-title"></h3>
    <p id="ab-modal-warning"></p>
    <div class="ab-modal-actions">
      <button class="btn danger" id="ab-modal-confirm"
              data-on-click="abModalConfirm()">DELETE PERMANENTLY</button>
      <button class="btn" id="ab-modal-keep" data-on-click="abLegacyKeep()" hidden disabled>
        Delete book, keep these files</button>
      <button class="btn" id="ab-modal-cancel" data-on-click="abModalCancel()">Cancel</button>
    </div>
  </div>
</div>

<script type="application/json" id="ab-data">{page_data}</script>
</body></html>"""

SETTINGS_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Audiobind &middot; Settings</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="apple-touch-icon" href="/favicon.svg">
<meta name="theme-color" content="#5e6ad2">
<link rel="stylesheet" href="{styles_href}">
<script src="{nav_src}" defer></script>
<script src="{page_src}" defer></script></head><body>
<aside class="ab-rail">
  <div class="ab-rail-brand"><a href="/?status=all" title="Back to the library">Audiobind</a></div>
  <div class="ab-rail-label">Workspace</div>
  <nav class="ab-rail-section" aria-label="Main">
    <a class="ab-rail-item{lib_active}" href="/?status=all"{lib_current}>
      <span class="ab-glyph">&#8962;</span> Library
      <span class="ab-count">{rail_total}</span></a>
    <a class="ab-rail-item{rail_attention_alert}{att_active}" href="/?status=attention"{att_current}>
      <span class="ab-glyph">&#9888;</span> Needs your review
      <span class="ab-count">{rail_attention_count}</span></a>
    {series_item}
    {discover_item}
    <a class="ab-rail-item{set_active}" href="/settings">
      <span class="ab-glyph">&#9881;</span> Settings
      </a>
  </nav>
  <div class="ab-rail-spacer"></div>
  <div class="ab-rail-foot">
    <b>library</b> <span title="{library_attr}">{library}</span><br>
    <b>output</b> &rarr; <span title="{output_attr}">{output}</span>{ingest_line}{signout}
    <div>Version v{version}</div>
  </div>
</aside>
<div class="ab-scrim" hidden data-on-click="abNav(false)"></div>
<main class="ab-main">
  <header class="ab-topbar">
    <button class="ab-navbtn btn" type="button" aria-label="Open navigation" aria-controls="ab-rail"
            aria-expanded="false" data-on-click="abNav(true)">
      <span class="ab-navbars" aria-hidden="true"></span></button>
    <h1>Settings</h1>
    <div class="ab-right"></div>
  </header>
  <section class="ab-settings ab-settings-page">
    {ingest_warning}
    <input class="ab-search" id="ab-find" type="search" autocomplete="off"
           placeholder="Find a setting…" aria-label="Find a setting" aria-controls="ab-find-results"
           data-watcher="{find_watcher}">
    <div id="ab-find-results" aria-live="polite"></div>
    {settings_tabs}
    <form id="ab-settings-form" class="ab-settings-form" data-on-submit="abSaveSettings()"
          data-prevent-submit novalidate>
    {library_panel}
    {watcher_panel}
    {advanced_panel}
    {trash_panel}
    <div class="ab-editbar ab-editbar-tight"{savebar_hidden}>
      <button class="ab-save" type="submit">Save settings</button>
      <span class="ab-fb" id="ab-settings-fb" role="status"></span>
    </div>
    </form>
    {account_panel}
  </section>
</main>
<div id="ab-toast" role="status" aria-live="polite"></div>

<div id="ab-modal" class="ab-modal" hidden>
  <div class="ab-modal-backdrop" data-on-click="abModalCancel()"></div>
  <div class="ab-modal-dialog" role="dialog" aria-modal="true" aria-labelledby="ab-modal-title" aria-describedby="ab-modal-warning">
    <h3 id="ab-modal-title"></h3>
    <p id="ab-modal-warning"></p>
    <div class="ab-modal-actions">
      <button class="btn danger" id="ab-modal-confirm"
              data-on-click="abModalConfirm()">Move and rename</button>
      <button class="btn" id="ab-modal-cancel" data-on-click="abModalCancel()">Cancel</button>
    </div>
  </div>
</div>
</body></html>"""

LOGIN_STYLES = """body{align-items:center;justify-content:center;overflow:auto}
.ab-login{width:340px;max-width:calc(100vw - 32px);background:var(--ab-panel);
  border:1px solid var(--ab-border);border-radius:12px;padding:28px 24px}
.ab-login h1{font-size:19px;font-weight:600;margin-bottom:4px}
.ab-login p{color:var(--ab-text3);font-size:14px;margin-bottom:18px}
.ab-login label{display:block;color:var(--ab-text3);font-size:12.5px;margin-bottom:6px}
.ab-login .ab-in{width:100%;margin-bottom:14px}
.ab-login .ab-save{width:100%;justify-content:center}
.ab-login .ab-remember{display:flex;align-items:center;gap:8px;margin-bottom:2px;cursor:pointer}
.ab-login .ab-remember-hint{color:var(--ab-text3);font-size:12px;margin:0 0 14px 22px}
.ab-login .ab-err{color:var(--ab-red);font-size:14px;margin:-4px 0 12px}
"""

SETUP_STYLES = """body{align-items:center;justify-content:center;overflow:auto}
.ab-setup{width:380px;max-width:calc(100vw - 32px);background:var(--ab-panel);
  border:1px solid var(--ab-border);border-radius:12px;padding:28px 24px}
.ab-setup h1{font-size:19px;font-weight:600;margin-bottom:4px}
.ab-setup p{color:var(--ab-text3);font-size:14px;line-height:1.5;margin-bottom:18px}
.ab-setup label{display:block;color:var(--ab-text3);font-size:12.5px;margin-bottom:6px}
.ab-setup .ab-in{width:100%;margin-bottom:14px}
.ab-setup .ab-save{width:100%;justify-content:center}
.ab-setup .ab-setup-err{color:var(--ab-red);font-size:14px;margin:-4px 0 12px}
"""

LOGIN_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Audiobind &middot; Sign in</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<meta name="theme-color" content="#5e6ad2">
<link rel="stylesheet" href="{styles_href}">
<link rel="stylesheet" href="{extra_href}"></head><body>
<main class="ab-login">
  <h1>Audiobind</h1>
  <p>{login_hint}</p>
  <form method="post" action="/login">
    <label for="ab-username">Username</label>
    <input class="ab-in" id="ab-username" name="username" type="text" value="{login_username}"
           autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="64"
           autofocus required>
    <label for="ab-password">Password</label>
    <input class="ab-in" id="ab-password" name="password" type="password"
           autocomplete="current-password" required>
    <label class="ab-remember"><input type="checkbox" name="remember" value="1">
      Keep me signed in for 30 days</label>
    <div class="ab-remember-hint">For this browser only. Leave it off on a shared computer.</div>
    {login_next}{login_error}
    <button class="ab-save" type="submit">Sign in</button>
  </form>
</main>
</body></html>"""

SETUP_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Audiobind &#183; Create your account</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<meta name="theme-color" content="#5e6ad2">
<link rel="stylesheet" href="{styles_href}">
<link rel="stylesheet" href="{extra_href}"></head><body>
<main class="ab-setup">
  <h1>Welcome to Audiobind</h1>
  <p>Create the account that signs in to this server. There is only one account; you can
  change its username and password later in Settings.</p>
  <form method="post" action="/setup">
    <label for="ab-setup-username">Username</label>
    <input class="ab-in" id="ab-setup-username" name="username" type="text" value="{setup_username}"
           autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="64"
           autofocus required>
    <label for="ab-setup-password">Password (at least {setup_min} characters)</label>
    <input class="ab-in" id="ab-setup-password" name="password" type="password"
           autocomplete="new-password" minlength="{setup_min}" required>
    <label for="ab-setup-confirm">Confirm password</label>
    <input class="ab-in" id="ab-setup-confirm" name="confirm" type="password"
           autocomplete="new-password" minlength="{setup_min}" required>
    {setup_error}
    <button class="ab-save" type="submit">Create account</button>
  </form>
</main>
</body></html>"""


#: F10: pages a sign-in never returns to - the sign-in flow itself, and setup (over once signed in)
_NEXT_REFUSED = ("/login", "/logout", "/setup")


def safe_next(value: str | None) -> str:
    """F10: where a sign-in returns to. Only a local path (+ query) on this server; anything else is '/'.
    Refused: absolute and scheme-relative URLs ('//host', '/\\host'), any control, space or non-ASCII
    character (a browser drops tabs and newlines, which would turn '/\\t/host' into '//host', and a
    header cannot carry them), and the sign-in pages themselves, so the form never loops onto itself."""
    if not value or len(value) > 2048 or not value.startswith("/") or value.startswith("//"):
        return "/"
    if "\\" in value or any(not 0x20 < ord(ch) < 0x7F for ch in value):
        return "/"
    parts = urlsplit(value)
    if parts.scheme or parts.netloc or parts.path.startswith("/api/"):
        return "/"
    if parts.path.rstrip("/") in _NEXT_REFUSED:
        return "/"
    return value


def login_location(target: str) -> str:
    """F10: the sign-in URL for a signed-out request to ``target``.
    Plain '/login' when there is nowhere to return (the root page, or a target safe_next refuses)."""
    nxt = safe_next(target)
    return "/login" if nxt == "/" else "/login?" + urlencode({"next": nxt})


def render_login(
    error: str = "", username: str = "", legacy: bool = False, remembered: str = "", next_path: str = ""
) -> str:
    """``username`` (e.g. after a failed attempt) wins over ``remembered`` (the ab_user cookie).
    ``next_path`` (F10) rides in a hidden field when it is a safe local page other than '/'."""
    username = username or remembered
    err = f'<div class="ab-err" role="alert">{_html(error)}</div>' if error else ""
    nxt = safe_next(next_path)
    hidden = f'<input type="hidden" name="next" value="{_attr(nxt)}">\n    ' if nxt != "/" else ""
    hint = (
        "Sign in with any username and this server's access token (AUTH_TOKEN) as the password."
        if legacy
        else "Sign in to continue."
    )
    return LOGIN_PAGE.format(
        login_next=hidden,
        styles_href=STYLES_HREF, extra_href=LOGIN_STYLES_HREF, login_error=err, login_username=_attr(username), login_hint=_html(hint)
    )


def render_setup(error: str = "", username: str = "") -> str:
    err = f'<div class="ab-setup-err" role="alert">{_html(error)}</div>' if error else ""
    return SETUP_PAGE.format(
        styles_href=STYLES_HREF, extra_href=SETUP_STYLES_HREF, setup_error=err, setup_username=_attr(username), setup_min=auth_mod.PASSWORD_MIN
    )


def signout_html(state=None) -> str:
    """The rail's sign-out link - shown whenever signing in is in force."""
    if not CONFIG.auth_token and not (state is not None and state.has_credentials()):
        return ""
    return (
        '<br><form class="ab-signout" method="post" action="/logout">'
        '<button type="submit">sign out</button></form>'
    )


def render_account_section(state) -> str:
    """Settings > Account: change password / change username (both need the current
    password). Before an account exists - an install still signing in with AUTH_TOKEN -
    it offers to create one instead, confirmed with the token."""
    creds = state.get_credentials()
    min_len = auth_mod.PASSWORD_MIN
    if creds is None:
        if not CONFIG.auth_token:
            return ""
        return ACCOUNT_LEGACY_HTML.format(acct_min=min_len)
    return ACCOUNT_HTML.format(acct_user=_html(creds.username), acct_min=min_len)


ACCOUNT_HTML = """<section class="ab-acct" aria-labelledby="ab-acct-head">
  <h2 class="ab-acct-head" id="ab-acct-head">Account</h2>
  <div class="ab-acct-who">Signed in as <b id="ab-acct-user">{acct_user}</b>.
    Changing the password or username signs out every other browser; this one stays signed in.</div>
  <form class="ab-acct-form" method="post" action="/api/account" data-acct="password"
        data-on-submit="abAccountSubmit(this)">
    <span class="ab-acct-title">Change password</span>
    <label class="ab-acct-lbl">Current password
      <input class="ab-in" name="current" type="password" autocomplete="current-password" required></label>
    <label class="ab-acct-lbl">New password (at least {acct_min} characters)
      <input class="ab-in" name="new_password" type="password" autocomplete="new-password"
             minlength="{acct_min}" required></label>
    <label class="ab-acct-lbl">Confirm new password
      <input class="ab-in" name="confirm" type="password" autocomplete="new-password"
             minlength="{acct_min}" required></label>
    <div class="ab-acct-row"><button class="ab-save" type="submit">Change password</button>
      <span class="ab-fb" data-acct-fb role="status"></span></div>
  </form>
  <form class="ab-acct-form" method="post" action="/api/account" data-acct="username"
        data-on-submit="abAccountSubmit(this)">
    <span class="ab-acct-title">Change username</span>
    <label class="ab-acct-lbl">New username
      <input class="ab-in" name="username" type="text" autocomplete="username" autocapitalize="none"
             spellcheck="false" maxlength="64" required></label>
    <label class="ab-acct-lbl">Current password
      <input class="ab-in" name="current" type="password" autocomplete="current-password" required></label>
    <div class="ab-acct-row"><button class="ab-save" type="submit">Change username</button>
      <span class="ab-fb" data-acct-fb role="status"></span></div>
  </form>
  <div class="ab-setting-hint">Forgot the password? Run <code>audiobind reset-password</code>
    inside the container (<code>docker exec -it audiobind audiobind reset-password</code>).</div>
</section>"""

ACCOUNT_LEGACY_HTML = """<section class="ab-acct" aria-labelledby="ab-acct-head">
  <h2 class="ab-acct-head" id="ab-acct-head">Account</h2>
  <div class="ab-acct-who">You are signed in with the access token (AUTH_TOKEN), which is
    deprecated. Create an account to sign in with a username and password instead. Once it
    exists, AUTH_TOKEN stops working and every other browser is signed out.</div>
  <form class="ab-acct-form" method="post" action="/api/account" data-acct="create"
        data-on-submit="abAccountSubmit(this)">
    <span class="ab-acct-title">Create account</span>
    <label class="ab-acct-lbl">Username
      <input class="ab-in" name="username" type="text" autocomplete="username" autocapitalize="none"
             spellcheck="false" maxlength="64" required></label>
    <label class="ab-acct-lbl">Password (at least {acct_min} characters)
      <input class="ab-in" name="new_password" type="password" autocomplete="new-password"
             minlength="{acct_min}" required></label>
    <label class="ab-acct-lbl">Confirm password
      <input class="ab-in" name="confirm" type="password" autocomplete="new-password"
             minlength="{acct_min}" required></label>
    <label class="ab-acct-lbl">Current access token
      <input class="ab-in" name="current" type="password" autocomplete="current-password" required></label>
    <div class="ab-acct-row"><button class="ab-save" type="submit">Create account</button>
      <span class="ab-fb" data-acct-fb role="status"></span></div>
  </form>
</section>"""

API_KEY_SCOPE_WORDS = {
    "read": "Read: see the library and its state, change nothing",
    "write": "Write: read, and run actions and change library, control and settings",
}

API_KEYS_HTML = """<section class="ab-acct" aria-labelledby="ab-keys-head">
  <h2 class="ab-acct-head" id="ab-keys-head">API credentials</h2>
  <div class="ab-acct-who">For scripts and monitors. Each credential has its own label and scope, and you can
    revoke it on its own without touching your password. A script sends it as
    <code>Authorization: Bearer &hellip;</code>. A credential never manages the account or other
    credentials.</div>
  <div class="ab-key-new" id="ab-key-new" role="status" hidden>
    <b>Copy it now.</b> This is the only time the credential is shown. Reload the page to see it in the list.
    <input class="ab-in" id="ab-key-token" type="text" readonly spellcheck="false"
           aria-label="The new credential" data-on-click="abSelectSelf(this)">
  </div>
  <ul class="ab-keys" id="ab-keys">{rows}</ul>
  <form class="ab-acct-form" method="post" action="/api/credentials" data-on-submit="abKeyCreate(this)">
    <span class="ab-acct-title">New credential</span>
    <label class="ab-acct-lbl">Label (what it is for)
      <input class="ab-in" name="label" type="text" maxlength="{label_max}" autocomplete="off"
             required></label>
    <label class="ab-acct-lbl">Scope
      <select class="ab-in" name="scope">{scope_options}</select></label>
    <label class="ab-acct-lbl">Current password
      <input class="ab-in" name="current" type="password" autocomplete="current-password" required></label>
    <div class="ab-acct-row"><button class="ab-save" type="submit">Create credential</button>
      <span class="ab-fb" data-key-fb role="status"></span></div>
  </form>
</section>"""


def _api_key_row(key) -> str:
    def when(ts) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(ts)))

    used = f"last used {when(key.last_used_at)}" if key.last_used_at else "never used"
    name = _html(key.label)
    return (
        f'<li class="ab-key"><span class="ab-key-name">{name}</span>'
        f'<span class="ab-key-meta">{_html(key.scope)}</span>'
        f'<span class="ab-key-meta">created {_html(when(key.created_at))}</span>'
        f'<span class="ab-key-meta">{_html(used)}</span>'
        f'<span class="ab-key-meta"><code>{_html(auth_mod.API_KEY_PREFIX + key.key_id)}</code></span>'
        f'<button class="btn" type="button" data-key="{_attr(key.key_id)}" data-label="{_attr(key.label)}" '
        f'aria-label="Revoke {_attr(key.label)}" data-on-click="abKeyRevoke(this)">Revoke</button></li>'
    )


def render_api_keys_section(state) -> str:
    """Settings > Account: the API credentials (list, create, revoke). Only once an account exists:
    a credential is created with the account password, and the legacy AUTH_TOKEN has none."""
    if state.get_credentials() is None:
        return ""
    keys = state.list_api_keys()
    rows = "".join(_api_key_row(k) for k in keys) or (
        '<li class="ab-key"><span class="ab-key-meta">No credentials yet.</span></li>')
    options = "".join(
        f'<option value="{s}">{_html(API_KEY_SCOPE_WORDS[s])}</option>' for s in auth_mod.API_SCOPES)
    return API_KEYS_HTML.format(rows=rows, scope_options=options, label_max=auth_mod.LABEL_MAX)


ACCOUNT_SCRIPT = """
// ---- Settings > Account: each form posts JSON to /api/account; passwords never leave the form otherwise
function abAccountSubmit(form) {
  const fb = form.querySelector('[data-acct-fb]');
  const body = {action: form.dataset.acct};
  form.querySelectorAll('input').forEach(el => { body[el.name] = el.value; });
  fb.className = 'ab-fb';
  fb.textContent = 'saving...';
  const submit = form.querySelector('button[type=submit]');
  if (submit) submit.disabled = true;  // a second click must not send the password change twice
  fetch('/api/account', {method:'POST', headers:{'Content-Type':'application/json'},
                         body: JSON.stringify(body)})
    .then(r => {
      if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
      return r.json().then(res => ({ok: r.ok, res: res}));
    })
    .then(out => {
      if (!out.ok) {
        fb.className = 'ab-fb ab-bad';
        fb.textContent = out.res.error || 'could not save';
        return;
      }
      form.reset();
      if (form.dataset.acct === 'create') { location.reload(); return; }
      const who = document.getElementById('ab-acct-user');
      if (who && out.res.username) who.textContent = out.res.username;
      fb.className = 'ab-fb ab-good';
      fb.textContent = form.dataset.acct === 'username' ? 'username changed' : 'password changed';
      setTimeout(() => { fb.textContent = ''; fb.className = 'ab-fb'; }, 6000);
    })
    .catch(err => {
      if (String(err && err.message) === 'signed out') return;
      fb.className = 'ab-fb ab-bad';
      fb.textContent = 'could not reach the daemon';
    })
    .finally(() => { if (submit) submit.disabled = false; });
  return false;
}

// ---- Settings > Account > API credentials: create shows the token once; revoke asks first
function abKeyPost(path, body) {
  return fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)})
    .then(r => {
      if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
      return r.json().then(res => ({ok: r.ok, res: res}));
    });
}

function abKeyCreate(form) {
  const fb = form.querySelector('[data-key-fb]');
  const body = {};
  form.querySelectorAll('input, select').forEach(el => { body[el.name] = el.value; });
  fb.className = 'ab-fb';
  fb.textContent = 'creating...';
  const submit = form.querySelector('button[type=submit]');
  if (submit) submit.disabled = true;
  abKeyPost('/api/credentials', body)
    .then(out => {
      if (!out.ok) {
        fb.className = 'ab-fb ab-bad';
        fb.textContent = out.res.error || 'could not create it';
        return;
      }
      form.reset();
      const box = document.getElementById('ab-key-new');
      const field = document.getElementById('ab-key-token');
      field.value = out.res.token;
      box.hidden = false;
      field.select();
      fb.className = 'ab-fb ab-good';
      fb.textContent = 'created';
    })
    .catch(err => {
      if (String(err && err.message) === 'signed out') return;
      fb.className = 'ab-fb ab-bad';
      fb.textContent = 'could not reach the daemon';
    })
    .finally(() => { if (submit) submit.disabled = false; });
  return false;
}

function abKeyRevoke(btn) {
  const label = btn.dataset.label || 'this credential';
  if (!confirm('Revoke \\u201c' + label + '\\u201d?\\n\\nAnything using it stops working on its next ' +
               'request. This cannot be undone.')) return;
  btn.disabled = true;
  abKeyPost('/api/credentials/revoke', {id: btn.dataset.key})
    .then(out => {
      if (!out.ok) {
        btn.disabled = false;
        alert(out.res.error || 'could not revoke it');
        return;
      }
      location.reload();
    })
    .catch(err => {
      btn.disabled = false;
      if (String(err && err.message) !== 'signed out') alert('could not reach the daemon');
    });
}
"""


SETTINGS_SCRIPT = """
function abToastSettings(text) {
  const el = document.getElementById('ab-toast');
  if (!el) return;
  el.textContent = text;
  el.classList.add('on');
  clearTimeout(abToastSettings.t);
  abToastSettings.t = setTimeout(() => el.classList.remove('on'), 5000);
}

function abRangeShow(el) {
  const val = el.parentElement.querySelector('.ab-range-val');
  if (val) val.textContent = el.value;
}

function abUnitShow(el) {
  const wrap = el.closest('.ab-range-wrap');
  const unit = wrap && wrap.querySelector('[data-unit-one]');
  if (unit) unit.textContent = Number(el.value) === 1 && el.value.trim() !== '' ? unit.dataset.unitOne : unit.dataset.unitMany;
}

document.addEventListener('input', ev => {
  if (ev.target && ev.target.matches && ev.target.matches('input[type=number]')) abUnitShow(ev.target);
});

// each [data-setting] is a wrapper div; the value lives on the select/input inside it
function abSettingControl(wrap) {
  return wrap.querySelector('select, input, textarea');
}

function abSettingValue(el) {
  if (el.tagName === 'SELECT') return el.value;
  if (el.type === 'range' || el.type === 'number') return parseInt(el.value, 10);
  return el.value;
}

// Save: only what you changed (an untouched field keeps following the container). A secret's box
// is always empty - typing sends a new value, blank keeps the stored one, Clear removes it.
// fbId: where to report (default: the top bar). quiet: no "nothing changed", no reload (the
// connection tests save first). Resolves true when the values are saved (or nothing changed).
// only: a Set of keys to limit the save to (a tile's own Save); omitted, every changed field.
function abSaveSettings(fbId, quiet, only) {
  const fb = document.getElementById(fbId || 'ab-settings-fb');
  const settings = {};
  const clear = [];
  const submitted = {};
  document.querySelectorAll('[data-setting]').forEach(wrap => {
    const key = wrap.dataset.setting;
    if (only && !only.has(key)) return;  // a tile's own Save (abSaveTile): that tile's settings only
    const el = abSettingControl(wrap);
    if (!el) return;
    const box = wrap.querySelector('input[data-clear]');
    if (box && box.checked) { clear.push(key); submitted[key] = el.value; return; }
    if (String(el.value) === String(el.dataset.initial)) return;
    submitted[key] = el.value;
    settings[key] = abSettingValue(el);
  });
  if (Object.keys(settings).length === 0 && clear.length === 0) {
    if (!quiet) {
      fb.className = 'ab-fb';
      fb.textContent = 'nothing changed';
      setTimeout(() => { fb.textContent = ''; }, 4000);
    }
    return Promise.resolve(true);
  }
  fb.className = 'ab-fb';
  fb.textContent = 'saving...';
  return fetch('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'},
                                body: JSON.stringify({settings: settings, clear: clear})})
    .then(r => r.json().then(body => ({ok: r.ok, body: body})))
    .then(res => {
      if (!res.ok) {
        fb.className = 'ab-fb ab-bad';
        fb.textContent = res.body.error || 'could not save';
        return false;
      }
      fb.className = 'ab-fb ab-good';
      fb.textContent = 'saved';
      // QUEUE-DEPTH: a value pulled back into its bounds is said, and the box shows what was saved
      const clamped = res.body.clamped || {};
      const notes = Object.keys(clamped).map(k => clamped[k].message);
      if (notes.length) fb.textContent = 'saved - ' + notes.join('; ');
      let reload = clear.length > 0;
      document.querySelectorAll('[data-setting]').forEach(wrap => {
        const key = wrap.dataset.setting;
        const el = abSettingControl(wrap);
        if (!el || !Object.prototype.hasOwnProperty.call(submitted, key)) return;
        const secret = wrap.hasAttribute('data-secret');
        const clearing = clear.includes(key);
        const acknowledged = Object.prototype.hasOwnProperty.call(clamped, key)
          ? clamped[key].saved : settings[key];
        const saved = secret ? '' : String(acknowledged);
        // Only replace the submitted input. A newer edit must stay dirty against the saved value.
        if (el.value === submitted[key] && el.value !== saved) {
          el.value = saved;
          if (el.type === 'number') abUnitShow(el);
        }
        if (secret) {
          el.placeholder = clearing ? 'not set' : 'set - leave blank to keep it';
          if (clearing) {
            const box = wrap.querySelector('input[data-clear]');
            if (box) box.checked = false;
          }
        }
        el.dataset.initial = saved;
        if (wrap.hasAttribute('data-reload')) reload = true;
      });
      if (res.body.abt_key_set === false) {
        const keyBox = document.querySelector('[data-setting="abt_apikey"] input[type=password]');
        if (keyBox) keyBox.placeholder = 'not set';
      }
      if (abSettingsDirty()) fb.textContent += ' - unsaved changes remain';
      if (reload && !quiet) {
        // the Watcher status, the "set here" marks and any clamped value are rendered by the server
        setTimeout(() => { if (!abSettingsDirty()) location.reload(); }, 700);
      }
      document.querySelectorAll('[data-setting] .ab-custom').forEach(mark => {
        const key = mark.dataset.field;
        mark.hidden = res.body.custom.indexOf(key) === -1;
      });
      // a clamp note stays until the next save: it says a value other than the typed one is in force.
      // quiet: the caller (a test) writes its answer on this line next, so nothing here may wipe it later
      if (!notes.length && !quiet) setTimeout(() => { fb.textContent = ''; fb.className = 'ab-fb'; }, 6000);
      return true;
    })
    .catch(() => {
      fb.className = 'ab-fb ab-bad';
      fb.textContent = 'could not reach the daemon';
      return false;
    });
}

function abResetSettings() {
  if (!confirm('Reset conversion, scanning, catalog and Watcher limits and guard?\\n\\n' +
               'Conversion, CPU, backups, scan and Watcher schedules, Audible store, and Watcher ' +
               'limits, membership tier and allowed IP will use the values from the container ' +
               'environment.')) return;
  const fb = document.getElementById('ab-reset-general-fb');
  const before = new Map();  // control -> its value when Reset was pressed
  document.querySelectorAll('[data-setting]').forEach(wrap => {
    const el = abSettingControl(wrap);
    if (el) before.set(el, el.value);
  });
  fb.className = 'ab-fb';
  fb.textContent = 'resetting...';
  fetch('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'},
                         body: JSON.stringify({reset: true})})
    .then(r => r.json())
    .then(body => {
      if (body.ok) {
        document.querySelectorAll('[data-setting]').forEach(wrap => {
          const el = abSettingControl(wrap);
          const env = body.env_defaults[wrap.dataset.setting];
          if (!el || env === undefined) return;
          // a box changed while the reset was pending keeps that edit, unsaved against the new baseline
          if (before.has(el) && el.value !== before.get(el)) {
            el.dataset.initial = String(env);
          } else {
            el.value = String(env);
            if (el.type === 'range') abRangeShow(el);
            if (el.type === 'number') abUnitShow(el);
            el.dataset.initial = el.value;
          }
          const mark = wrap.querySelector('.ab-custom');
          if (mark) mark.hidden = true;
        });
        abSyncProfile();
        fb.className = 'ab-fb ab-good';
        fb.textContent = 'reset to environment defaults';
        if (abSettingsDirty()) fb.textContent += ' - unsaved changes remain';
        setTimeout(() => { fb.textContent = ''; fb.className = 'ab-fb'; }, 6000);
      } else {
        fb.className = 'ab-fb ab-bad';
        fb.textContent = body.error || 'could not reset';
      }
    })
    .catch(() => {
      fb.className = 'ab-fb ab-bad';
      fb.textContent = 'could not reach the daemon';
    });
}

// ---- quality profiles: named presets for the two conversion settings below ----
const AB_PROFILES = {
  'balanced':     {label: 'Balanced',      auto_convert: 'HIGH', audio_bitrate: '128k'},
  'high':         {label: 'High',          auto_convert: 'HIGH', audio_bitrate: '256k'},
  'source-match': {label: 'Source-match',  auto_convert: 'HIGH', audio_bitrate: '64k'},
};

function abProfileField(key) {
  const wrap = document.querySelector('[data-setting="' + key + '"]');
  return wrap ? wrap.querySelector('select') : null;
}

function abSyncProfile() {
  const sel = document.getElementById('ab-profile');
  if (!sel) return;
  const tier = abProfileField('auto_convert');
  const bitrate = abProfileField('audio_bitrate');
  for (const [name, p] of Object.entries(AB_PROFILES)) {
    if (tier && bitrate && tier.value === p.auto_convert && bitrate.value === p.audio_bitrate) {
      sel.value = name;
      return;
    }
  }
  sel.value = 'custom';
}

function abApplyProfile(name) {
  const preset = AB_PROFILES[name];
  if (!preset) return;
  const tier = abProfileField('auto_convert');
  const bitrate = abProfileField('audio_bitrate');
  if (tier) tier.value = preset.auto_convert;
  if (bitrate) bitrate.value = preset.audio_bitrate;
  abSyncProfile();
}

// Each setting's label is a <span> beside its control, so a screen reader met an unnamed box. Name the
// control from the label's own text (not the "set here" / Reset badges inside it) and point it at
// the hint, which holds the unit, the limits and what the setting does.
function abNameSettings(root) {
  root.querySelectorAll('.ab-setting').forEach(wrap => {
    const label = wrap.querySelector('.ab-setting-label');
    const control = wrap.querySelector('select, textarea, input:not([type=checkbox]):not([type=hidden])');
    const first = label && label.firstChild;
    const name = first && first.nodeType === 3 ? first.textContent.trim() : '';
    if (!control || !name || control.hasAttribute('aria-label') || control.hasAttribute('aria-labelledby')) return;
    control.setAttribute('aria-label', name);
    const hint = wrap.querySelector('.ab-setting-hint');
    if (hint) {
      hint.id = hint.id || 'ab-sh-' + (abHintSeq++);
      control.setAttribute('aria-describedby', hint.id);
    }
  });
}
document.addEventListener('DOMContentLoaded', () => abNameSettings(document));
// The tabs, the rail and a refresh are all plain page loads, so a typed-but-unsaved value used to vanish
// without a word. Every control remembers what the server last had (data-initial; Save and Reset both
// update it before any reload), so "differs from that" is exactly "not saved yet".
function abSettingsDirty() {
  return [...document.querySelectorAll('[data-setting]')].some(wrap => {
    const box = wrap.querySelector('input[data-clear]');
    if (box && box.checked) return true;
    const el = abSettingControl(wrap);
    return el && String(el.value) !== String(el.dataset.initial);
  });
}
window.addEventListener('beforeunload', function (e) {
  if (!abSettingsDirty()) return;
  e.preventDefault();
  e.returnValue = '';  // the browser shows its own "leave site? changes you made may not be saved"
});
// the profile picker follows the two settings it fills in; it lives in the Library panel, which may be
// mounted at load or later
function abInitProfile() {
  abSyncProfile();
  ['auto_convert', 'audio_bitrate'].forEach(key => {
    const el = abProfileField(key);
    if (el && !el.dataset.profileBound) {
      el.dataset.profileBound = '1';
      el.addEventListener('change', abSyncProfile);
    }
  });
}
document.addEventListener('DOMContentLoaded', abInitProfile);
"""

SETTINGS_SCRIPT += OVERVIEW_SCRIPT

SERIES_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Audiobind &middot; Series</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="apple-touch-icon" href="/favicon.svg">
<meta name="theme-color" content="#5e6ad2">
<link rel="stylesheet" href="{styles_href}">
<script src="{nav_src}" defer></script>
<script src="{page_src}" defer></script></head><body>
<aside class="ab-rail">
  <div class="ab-rail-brand"><a href="/?status=all" title="Back to the library">Audiobind</a></div>
  <div class="ab-rail-label">Workspace</div>
  <nav class="ab-rail-section" aria-label="Main">
    <a class="ab-rail-item{lib_active}" href="/?status=all"{lib_current}>
      <span class="ab-glyph">&#8962;</span> Library
      <span class="ab-count">{rail_total}</span></a>
    <a class="ab-rail-item{rail_attention_alert}{att_active}" href="/?status=attention"{att_current}>
      <span class="ab-glyph">&#9888;</span> Needs your review
      <span class="ab-count">{rail_attention_count}</span></a>
    {series_item}
    {discover_item}
    <a class="ab-rail-item" href="/settings">
      <span class="ab-glyph">&#9881;</span> Settings
      </a>
  </nav>
  <div class="ab-rail-spacer"></div>
  <div class="ab-rail-foot">
    <b>library</b> <span title="{library_attr}">{library}</span><br>
    <b>output</b> &rarr; <span title="{output_attr}">{output}</span>{signout}
    <div>Version v{version}</div>
  </div>
</aside>
<div class="ab-scrim" hidden data-on-click="abNav(false)"></div>
<main class="ab-main" data-series-rev="{series_rev}">
  <header class="ab-topbar">
    <button class="ab-navbtn btn" type="button" aria-label="Open navigation" aria-controls="ab-rail"
            aria-expanded="false" data-on-click="abNav(true)">
      <span class="ab-navbars" aria-hidden="true"></span></button>
    <h1>Series</h1>
    <div class="ab-right"></div>
  </header>
  <div class="ab-series-wrap">
{body}
  </div>
</main>
<div id="ab-toast" role="status" aria-live="polite"></div>
</body></html>"""

SERIES_SCRIPT = """
function abToast(text) {
  const el = document.getElementById('ab-toast');
  if (!el) return;
  el.textContent = text;
  el.classList.add('on');
  clearTimeout(abToast.t);
  abToast.t = setTimeout(() => el.classList.remove('on'), 5000);
}
function abCoverFail(img) {
  // A new book's cover is downloaded in the background on its first request, so that request 404s
  // (covers.on_disk). Ask again a few times, widening the gap, instead of hiding the image at once.
  const tried = Number(img.dataset.covTry || 0);
  if (tried < 6 && img.isConnected) {
    img.dataset.covTry = String(tried + 1);
    if (!img.dataset.covSrc) img.dataset.covSrc = img.getAttribute('src') || '';
    const base = img.dataset.covSrc;
    setTimeout(function () {
      if (!img.isConnected || !base) return;
      img.setAttribute('src', base + (base.indexOf('?') >= 0 ? '&' : '?') + 'r=' + (tried + 1));
    }, [600, 1200, 2000, 3000, 4000, 6000][tried] || 6000);
    return;
  }
  img.classList.add('ab-gone');
}
// Copy Audible link: the clipboard API only exists on https or localhost, and this page is
// usually opened over plain http on the LAN - so fall back to a hidden textarea copy
function abSeriesCopy(btn) {
  const row = btn.closest('[data-link]');
  if (!row) return;
  const link = row.dataset.link;
  const done = () => abToast('Audible link copied - paste it into your browser');
  const fallback = () => {
    const box = document.createElement('textarea');
    box.value = link;
    box.setAttribute('readonly', '');
    box.style.position = 'fixed';
    box.style.opacity = '0';
    document.body.appendChild(box);
    box.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    document.body.removeChild(box);
    if (ok) done(); else abToast('Copy this link: ' + link);
  };
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(link).then(done, fallback);
  } else {
    fallback();
  }
}
// I have this / Undo: a per-ASIN "owned without a rip" marker kept by the server
function abSeriesMark(btn, on) {
  const row = btn.closest('[data-asin]');
  if (!row) return;
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'saving…';
  fetch('/api/series', {method:'POST', headers:{'Content-Type':'application/json'},
                       body: JSON.stringify({action: on ? 'mark_owned' : 'unmark_owned',
                                             asin: row.dataset.asin})})
    .then(r => r.json().then(res => ({ok: r.ok, res: res})))
    .then(out => {
      if (!out.ok) {
        abToast(out.res.error || 'that did not work');
        btn.disabled = false;
        btn.textContent = label;
        return;
      }
      abToast(on ? 'Marked as yours - it no longer counts as missing' : 'Back on your missing list');
      setTimeout(() => location.reload(), 700);
    })
    .catch(() => {
      abToast(AB_DOWN);
      btn.disabled = false;
      btn.textContent = label;
    });
}
// Want / Want all missing: onto the wishlist (the Wishlist tab); nothing is downloaded
function abSeriesPost(body, url = '/api/wishlist') {
  return fetch(url, {method:'POST', headers:{'Content-Type':'application/json'},
                                 body: JSON.stringify(body)})
    .then(r => {
      if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
      return r.json().then(res => ({ok: r.ok, res: res}));
    });
}
function abSeriesPrefer(select) {
  select.disabled = true;
  const series = select.closest('[data-slug]').dataset.slug;
  abSeriesPost({series, preference: select.value}, '/api/series/prefer')
    .then(out => {
      if (!out.ok) throw new Error(out.res.error || 'Could not save the edition preference.');
      location.reload();
    })
    .catch(error => {
      select.value = select.dataset.saved;
      select.disabled = false;
      abToast(error.message);
    });
}
function abSeriesWanted(count) {
  const el = document.getElementById('ab-rail-wanted');
  if (el && typeof count === 'number') { el.textContent = count; el.hidden = count < 1; }
}
function abSeriesWant(btn) {
  const row = btn.closest('[data-asin]');
  if (!row) return;
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'adding\\u2026';
  abSeriesPost({asin: row.dataset.asin, origin: 'series'})
    .then(out => {
      if (!out.ok) {
        abToast(out.res.error || 'that did not work');
        btn.disabled = false;
        btn.textContent = label;
        return;
      }
      // a marker, not a disabled button: a disabled one would hold off the auto-reload
      const pill = document.createElement('span');
      pill.className = 'ab-series-pill ab-series-wanted';
      pill.textContent = 'On your wishlist';
      btn.replaceWith(pill);
      abSeriesWanted(out.res.count);
      abToast(out.res.added ? 'Added to your wishlist' : 'Already on your wishlist');
    })
    .catch(() => {
      abToast(AB_DOWN);
      btn.disabled = false;
      btn.textContent = label;
    });
}
function abSeriesWantAll(btn) {
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'adding\\u2026';
  abSeriesPost({series: btn.dataset.series, missing: 'all'})
    .then(out => {
      if (!out.ok) {
        abToast(out.res.error || 'that did not work');
        btn.disabled = false;
        btn.textContent = label;
        return;
      }
      const n = (out.res.added || []).length;
      abSeriesWanted(out.res.count);
      abToast(n ? (n === 1 ? 'Added 1 book to your wishlist' : 'Added ' + n + ' books to your wishlist')
                : 'They are all on your wishlist already');
      setTimeout(abReloadKeepPlace, 700);
    })
    .catch(() => {
      abToast(AB_DOWN);
      btn.disabled = false;
      btn.textContent = label;
    });
}
// /series#jack-reacher (from a book's "See what you're missing"): scroll to that card and
// light it up for a moment; the hash is then dropped so a later refresh does not jump back
function abSeriesFocus() {
  let slug = '';
  try { slug = decodeURIComponent((location.hash || '').slice(1)); } catch (e) { slug = ''; }
  if (!slug || slug.indexOf('ab-series-') === 0) return;
  const card = document.getElementById('ab-series-' + slug);
  if (!card) return;
  card.scrollIntoView({block: 'center', behavior: 'smooth'});
  card.classList.remove('ab-series-flash');
  void card.offsetWidth;
  card.classList.add('ab-series-flash');
  setTimeout(() => card.classList.remove('ab-series-flash'), 2400);
  try { history.replaceState(null, '', location.pathname); } catch (e) {}
}
document.addEventListener('DOMContentLoaded', abSeriesFocus);
window.addEventListener('hashchange', abSeriesFocus);
// Covers a screenful ahead. loading="lazy" starts an image only at the browser's own distance from the
// viewport, which a fast scroll outruns. One IntersectionObserver with an 800px margin turns an image eager
// once it is within that distance, so it is already loading when the tile arrives; the observer is
// disconnected when the page goes away. Without IntersectionObserver the native lazy loading stays.
let abCoverObserver = null;
function abCoversAhead() {
  if (!('IntersectionObserver' in window)) return;
  const lazy = document.querySelectorAll('img[loading="lazy"]');
  if (!lazy.length) return;
  abCoverObserver = new IntersectionObserver(entries => {
    entries.forEach(entry => {
      if (!entry.isIntersecting) return;
      const img = entry.target;
      abCoverObserver.unobserve(img);
      img.loading = 'eager';
      if (img.decode) img.decode().catch(() => {});
    });
  }, {rootMargin: '800px 0px'});
  lazy.forEach(img => abCoverObserver.observe(img));
}
function abCoversStop() {
  if (abCoverObserver) { abCoverObserver.disconnect(); abCoverObserver = null; }
}
document.addEventListener('DOMContentLoaded', abCoversAhead);
window.addEventListener('pagehide', abCoversStop);
// reload when the server-side picture moves (a series list arrived, a book was marked,
// a scan changed the library) - but never while you have something open or in progress
function abSeriesBusy() {
  if (document.querySelector('details.ab-series-extra[open]')) return true;
  if (document.querySelector('.ab-series-row button:disabled, .ab-series-marks button:disabled, '+
                             '.ab-series-preference select:disabled')) return true;
  const el = document.activeElement;
  if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT')) return true;
  return false;
}
// stale series listings are fetched in the background; asking is a POST, never a GET
document.addEventListener('DOMContentLoaded', () => {
  fetch('/api/series', {method:'POST', headers:{'Content-Type':'application/json'},
                        body: JSON.stringify({action:'refresh'})}).catch(() => {});
});
const abSeriesRev = document.querySelector('[data-series-rev]').dataset.seriesRev;
function abSeriesWatch() {
  return fetch('/api/state').then(r => {
    if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
    if (r.ok === false) throw new Error('HTTP ' + r.status);
    return r.json();
  }).then(d => {
    const moved = !!(d.rev && d.rev !== abSeriesRev);
    if (moved && !abSeriesBusy()) abReloadKeepPlace();
    return moved ? 'active' : 'idle';
  });
}
// P7: one poll at a time, none while the tab is hidden, longer gaps while the page is unchanged
abPollStart(abSeriesWatch, 5000);
"""


def _html(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _attr(text: str) -> str:
    return _html(text).replace('"', "&quot;").replace("'", "&#x27;")


def _data_json(data: dict) -> str:
    """The body of <script type="application/json" id="ab-data">: per-request values as data, never code (P5).
    ``<``, ``>`` and ``&`` are written as \\u escapes, so no value can close the element or open a comment."""
    return json.dumps(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def public_settings(values: dict) -> dict:
    """A settings dict safe to send to a browser: a secret (the tracker session, the qBittorrent
    password) becomes True/False - is one set - and never its value. SEC-05c: an address with an
    ``@`` in it is masked (redact_url), so no login in a URL reaches a page or a JSON answer."""
    return {key: (bool(value) if key in SECRET_SETTING_KEYS
                  else redact_url(value) if key in URL_SETTING_KEYS and "@" in str(value or "")
                  else value)
            for key, value in values.items()}


def _breakable_path(p) -> str:
    """The path HTML-escaped, with a zero-width break after every separator.

    The rail footer is narrow: a long path wraps at a "/" instead of mid-word
    ("audiob /ooks"). Only for visible text - a title attribute keeps the plain path.
    """
    return _html(str(p or "")).replace("/", "/&#8203;").replace("\\", "\\&#8203;")


def _fmt_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h {(seconds % 3600) // 60:02d}m"


def _fmt_age(seconds: float) -> str:
    if seconds == float("inf"):
        return "never"
    if seconds < 90:
        return f"{seconds:.0f}s ago"
    if seconds < 5400:
        return f"{seconds / 60:.0f}m ago"
    return f"{seconds / 3600:.1f}h ago"


# --- table semantics kit (queue hygiene, 0.15.0-dev3) -------------------------------------
# Numbers that align, empty cells that admit it, ages that read like a person wrote them.

#: an unknown or empty value is an explicit em-dash - never blank, "N/A" or "null"
DASH = '<span class="ab-dash">&mdash;</span>'

#: Statuses that exist because the match needs a decision. A book in one of these is waiting on the
#: reader, so its book window opens on Match and the tab carries the red flag - the evidence is the
#: answer to "why is this here", and making the reader find the tab is friction for no reason.
NEEDS_MATCH_STATUSES = ("review", "held")
#: ages read relative ("5h ago") up to this many days old, then as the date itself
AGE_CUTOFF_DAYS = 7
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def rel_age(timestamp, now: float | None = None, waiting: bool = False) -> str:
    """"2d ago" / "5h ago" / "waiting 3h" within the 7-day cutoff; the date after it.

    Plain text (no HTML). Empty when the time is unknown - the caller renders the dash.
    """
    try:
        ts = float(timestamp or 0)
    except (TypeError, ValueError):
        return ""
    if ts <= 0:
        return ""
    now = time.time() if now is None else float(now)
    seconds = max(0.0, now - ts)
    if seconds > AGE_CUTOFF_DAYS * 86400:
        then = time.localtime(ts)
        date = f"{_MONTHS[then.tm_mon - 1]} {then.tm_mday}"
        if then.tm_year != time.localtime(now).tm_year:
            date += f", {then.tm_year}"
        return f"waiting since {date}" if waiting else date
    if seconds < 60:
        return "waiting <1m" if waiting else "just now"
    if seconds < 3600:
        span = f"{int(seconds // 60)}m"
    elif seconds < 86400:
        span = f"{int(seconds // 3600)}h"
    else:
        span = f"{int(seconds // 86400)}d"
    return f"waiting {span}" if waiting else f"{span} ago"


def fmt_hours(hours) -> str:
    """"13.18 h" (HTML); the dash when the length is unknown."""
    value = _num(hours)
    return f"{value:.2f} h" if value > 0 else DASH


def fmt_mb(mb) -> str:
    """"1,856 MB" (HTML); the dash when the size is unknown."""
    value = _num(mb)
    return f"{value:,.0f} MB" if value > 0 else DASH


#: status -> (word, dot family, pulses). The word is always printed beside the dot (color is
#: never the only signal); only a state that is still moving pulses, settled ones hold steady.
STATUS_DOTS = {
    "converted": ("Converted", "ok", False),
    "held": ("Held", "hold", False),
    "review": ("Review", "rev", False),
    "failed": ("Failed", "err", False),
    "ready": ("Ready", "enc", False),
    "interrupted": ("Interrupted", "rev", False),
    "gone": ("Source gone", "idle", False),
}
#: states that wait on the operator read "waiting 3h" instead of "3h ago"
WAITING_STATUSES = {"review"}


def status_dot(status: str, updated_at=0.0, now: float | None = None, label: bool = True, dot: bool = True) -> str:
    """One labeled dot: color + word + age. Replaces the old per-row status pill.

    The word sits in its own span so a narrow column ellipsizes the word, never the age.
    ``label=False`` is the Waiting column (0.21.0): the dot and the bare age ("6d"); the
    word stays in the title. ``dot=False`` is the Needs you view (0.21.0-dev4): the group
    header names the status already, so only the age shows (the title keeps status + age).
    """
    name = (status or "").lower()
    word, family, moving = STATUS_DOTS.get(name, (name.capitalize() or "Unknown", "idle", False))
    age = rel_age(updated_at, now, waiting=name in WAITING_STATUSES)
    classes = f"ab-st ab-st-{family}" + (" ab-st-moving" if moving else "")
    title = word + (f" · {age}" if age else "")
    if not label:
        bare = short_age(updated_at, now)
        age_html = f'<span class="ab-st-age">{_html(bare)}</span>' if bare else DASH
        return (
            f'<span class="{classes}" title="{_attr(title)}">'
            + ('<span class="ab-st-dot" aria-hidden="true"></span>' if dot else "")
            + f"{age_html}</span>"
        )
    age_html = f'<span class="ab-st-age">{_html(age)}</span>' if age else ""
    return (
        f'<span class="{classes}" title="{_attr(title)}">'
        f'<span class="ab-st-dot" aria-hidden="true"></span>'
        f'<span class="ab-st-label">{_html(word)}</span>{age_html}</span>'
    )


def status_age(status: str, updated_at=0.0, now: float | None = None) -> str:
    """"Held · 7d": the status word and how long it has been in it. Plain text.

    0.21.0-dev4: the table has no Waiting column; this is the row's tooltip and the detail
    panel's line, so the age never leaves the product.
    """
    name = (status or "").lower()
    word = STATUS_DOTS.get(name, (name.capitalize() or "Unknown",))[0]
    age = short_age(updated_at, now)
    return f"{word} · {age}" if age else word


def short_age(timestamp, now: float | None = None) -> str:
    """The bare age for the Waiting column, always relative, never a date.

    "<1m", "39m", "5h", "6d", "12d", then weeks ("5w") up to 8 weeks, months ("5mo") up to a
    year, then years ("2y"). Empty when the time is unknown.
    """
    try:
        ts = float(timestamp or 0)
    except (TypeError, ValueError):
        return ""
    if ts <= 0:
        return ""
    now = time.time() if now is None else float(now)
    seconds = max(0.0, now - ts)
    days = seconds / 86400
    if seconds < 60:
        return "<1m"
    if seconds < 3600:
        return f"{int(seconds // 60)}m"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h"
    if days < 14:
        return f"{int(days)}d"
    if days < 56:
        return f"{int(days // 7)}w"
    if days < 365:
        return f"{max(2, int(days // 30))}mo"
    return f"{int(days // 365)}y"


#: the long form ("High Confidence") is the cell's title and the panel's word; the cell itself
#: shows the short word after the meter (0.21.0, the mockup's wording)
CONFIDENCE_WORDS = {
    "HIGH": ("High Confidence", "ab-conf-high"),
    "MEDIUM": ("Medium Confidence", "ab-conf-medium"),
    "LOW": ("Low Confidence", "ab-conf-low"),
}


def series_label(detail: dict, overrides: dict) -> str:
    """"Jack Reacher #14" - the series the file is tagged with (Q-B12: overrides.series_of, the
    recorded Audnex value with the operator's series on top). Plain text."""
    name, seq, _source = overrides_mod.series_of((detail or {}).get("match"), overrides or {})
    if not name:
        return ""
    return f"{name} #{seq}" if seq else name


def series_source_note(detail: dict, overrides: dict) -> str:
    """Q-B12: one plain sentence when the series shown is not the one the file will carry from
    Audnex - the Audible fallback. "" otherwise (Audnex, the operator's own, or no series)."""
    match = (detail or {}).get("match") or {}
    name, _seq, source = overrides_mod.series_of(match, overrides or {})
    if not name or source != overrides_mod.SERIES_CATALOG or "series_source" not in match:
        return ""
    if match.get("audnex_checked"):
        return (f"The series ({name}) comes from the Audible search. Audnex lists no series for this "
                "book, so the converted file won't carry one unless you set one above.")
    return f"The series ({name}) comes from the Audible search; Audnex hasn't been checked for this book yet."


def match_cell(unit, detail: dict, overrides: dict, asin_override: str = "",
               pin_source: str = "") -> tuple[str, str]:
    """(HTML, plain-text title) for the Match column.

    A hand-set ASIN reads "Current ASIN · <word>"; an automatic match reads
    "<series #n> · <word>" on a converted row and just "<word>" on a row that needs you, the word being High / Medium / Low / Collection / Not on Audible.
    The title keeps the long form ("Jack Reacher #14 · High Confidence"). No match is the dash.
    """
    conf = (unit.confidence or "").upper()
    match = (detail or {}).get("match") or {}
    conf_html = conf_text = ""
    if conf in CONFIDENCE_WORDS:
        conf_text, cls = CONFIDENCE_WORDS[conf]
        conf_html = f'<span class="ab-match-word {cls}">{conf_text.split()[0]}</span>'
    elif conf == "COLLECTION":
        conf_text = "Looks like a collection"
        conf_html = '<span class="ab-match-word ab-conf-none">Collection</span>'
    elif asin_override and match.get("asin_pin_failed"):
        conf_text = "Not in Audible's catalog"
        conf_html = '<span class="ab-match-word ab-conf-low">Not on Audible</span>'

    if asin_override and pin_source == PIN_SOURCE_DOWNLOAD:
        # the app's own pin: say so, never "you set it"
        lead_html = '<span class="ab-match-lead ab-match-cur">Downloaded by Audiobind</span>'
        lead_text = "Downloaded by Audiobind"
    elif asin_override:
        lead_html = '<span class="ab-match-lead ab-match-cur">Current ASIN</span>'
        lead_text = f"Current ASIN {asin_override} (you set it)"
    else:
        lead_text = series_label(detail, overrides) if conf_html else ""
        lead_html = f'<span class="ab-match-lead">{_html(lead_text)}</span>' if lead_text else ""

    parts_html = [p for p in (lead_html, conf_html) if p]
    if not parts_html:
        return DASH, ""
    title = " · ".join(p for p in (lead_text, conf_text) if p)
    # a row that needs you shows the bare word (the series position stays in the title);
    # a hand-set ASIN keeps its "Current ASIN · <word>" either way
    if not asin_override and (unit.status or "").lower() in ATTENTION_STATUSES and conf_html:
        parts_html = [conf_html]
    # 0.21.0: a readout, not a button - segments filled to the level, the word beside it
    level = {"LOW": 1, "MEDIUM": 2, "HIGH": 3}.get(conf, 0)
    meter = (
        '<span class="ab-mmeter" aria-hidden="true">'
        + "".join('<b class="ab-f"></b>' if i < level else "<b></b>" for i in range(3))
        + "</span>"
        if level
        else ""
    )
    return (
        '<span class="ab-match-in">'
        + meter
        + '<span class="ab-match-sep">&middot;</span>'.join(parts_html)
        + "</span>",
        title,
    )


LOCK_ON_TEXT = "Locked by you"
LOCK_OFF_TEXT = "Unlocked"


def lock_chip(field: str, locked: bool) -> str:
    """The per-field chip: green "Locked by you" (click to unlock) or muted "Unlocked"."""
    if locked:
        cls, text = "ab-lock-on", LOCK_ON_TEXT
        title = "A rescan, re-check or re-rip will never overwrite this. " + (
            "Click to unlock: the next re-check matches this book on its own."
            if field == "asin"
            else "Click to unlock and hand it back to the catalog."
        )
    else:
        cls, text = "ab-lock-off", LOCK_OFF_TEXT
        title = (
            "Matched automatically. Choose the exact Audible edition to keep that match."
            if field == "asin"
            else "Follows the catalog. Edit and save it to lock it."
        )
    return (
        f'<button type="button" class="ab-lock {cls}" data-field="{_attr(field)}" '
        f'title="{title}" data-on-click="abLockChip(this)">{text}</button>'
    )


def is_ingest_row(unit) -> bool:
    """A row whose source is a torrent in INGEST_DIR (the key prefix says so even if the column lags)."""
    return getattr(unit, "source", "") == SOURCE_INGEST or key_source(unit.path) == SOURCE_INGEST


#: on the table row: an ingest book never blurs with a library one
INGEST_BADGE = (
    '<span class="ab-ingest-badge" title="From the watch folder: a downloaded torrent that is '
    'still seeding. Audiobind only reads it.">&#8675; watch folder</span>'
)


def edition_label(unit, data=None) -> str:
    """2026-12-25-ux-5: the Audible edition Convert will use, for its confirmation: the saved ASIN,
    and the title and narrators recorded for it when the recorded match is that same ASIN."""
    asin = str(getattr(unit, "asin", "") or "").strip()
    if not asin:
        return ""
    match = (data or {}).get("match") if isinstance(data, dict) else None
    match = match if isinstance(match, dict) else {}
    if str(match.get("asin") or "").strip().upper() != asin.upper():
        return asin
    title = str(match.get("title") or "").strip()
    narrators = "; ".join(str(n) for n in (match.get("narrators") or []) if n)
    bits = [b for b in (f"“{title}”" if title else "", f"read by {narrators}" if narrators else "") if b]
    return asin + (" (" + ", ".join(bits) + ")" if bits else "")


def kebab_menu(unit, data=None) -> str:
    """The row's one action menu (LIBRARY-REDESIGN: hidden until the row is hovered or focused).

    Exactly the actions that already exist: check match, convert, use this ASIN, delete. Opening
    the book is the row itself, so it is not repeated here."""
    path = _attr(unit.path)
    title = _attr(unit.title or unit.path)
    # the delete item reads this: an ingest row's Delete opens the remove-from-Audiobind wording
    source_attr = f' data-source="{SOURCE_INGEST}"' if is_ingest_row(unit) else ""
    return (
        '<div class="ab-kebabwrap" data-stop-click>'
        f'<button type="button" class="ab-kebab" aria-haspopup="menu" aria-expanded="false" '
        f'aria-label="Actions for {title}" title="Actions" data-path="{path}" data-title="{title}"{source_attr} '
        'data-on-click="abMenuToggle(this)">&#8942;</button>'
        '<div class="ab-menu" role="menu" hidden>'
        '<button type="button" role="menuitem" data-act="recheck" data-on-click="abMenuPick(this)" '
        'title="Ask Audible about this one book again: refreshes the match, the other editions and '
        "the confidence. An ASIN you set is kept. It still follows your auto-convert rules.\">"
        "Check match</button>"
        '<button type="button" role="menuitem" data-act="force" data-on-click="abMenuPick(this)" '
        f'data-edition="{_attr(edition_label(unit, data))}" '
        'title="Convert this book even though the automatic checks flagged it.">Convert</button>'
        '<button type="button" role="menuitem" data-act="asin" data-on-click="abMenuPick(this)" '
        'title="Open the book to paste the exact Audible edition (its ASIN).">Use this ASIN</button>'
        '<button type="button" role="menuitem" class="ab-menu-danger" data-act="delete" '
        'data-on-click="abMenuPick(this)">Delete&hellip;</button>'
        "</div></div>"
    )


STATUS_ORDER =("converted", "ready", "review", "held", "failed", "interrupted", "gone")
MAX_ROWS = 400

COLUMNS = (
    # Book has no width: it is the content, so it absorbs whatever room is left and a long
    # title uses it (td.ab-bookcell caps the text at min(720px,100%)). Why and Match are fixed:
    # Why narrows below 1360 px (the 20vw media rule), Match is a meter and one word, so 150 px
    # holds it - the meter shrinks before the word ever clips. At 820 px Match moves below Book.
    # 0.21.0-dev4: Length and Waiting are gone from the table in every view. Why carries the
    # runtimes where they matter; the age lives in the row's tooltip and the detail panel.
    ("title", "Book", "", ""),
    ("why", "Why", "min(300px,22vw)", ""),
    ("tier", "Match", "150px", ""),
)
COVER_WIDTH = "50px"
#: the Match column's width on the Converted view, where it is the only column besides Book
CONVERTED_TIER_WIDTH = "min(450px,36vw)"
#: the table renderer's Status column (after Book); the grid and list renderers show the same cell
STATUS_COLUMN = ("status", "Status", "120px", "")
#: the cover column and the row's action column flank COLUMNS, and the Status column follows Book;
#: every colspan uses this
TOTAL_COLUMNS = len(COLUMNS) + 1 + 1 + 1
#: the sortable header columns
SORT_COLUMNS = tuple(key for key, *_ in COLUMNS)
#: every key a row carries sort data for and a stored sort may name: the header columns plus
#: length and last activity, which no longer have a header ("scan" - newest first - stays the
#: default order)
SORT_KEYS = SORT_COLUMNS + ("status", "runtime", "scan")


def _width_step(percent) -> int:
    """A percentage as the whole number 0-100 that names its ``ab-w<N>`` class (P5: no style= attribute)."""
    try:
        return max(0, min(100, int(round(float(percent)))))
    except (TypeError, ValueError):
        return 0


def _col_class(width: str) -> str:
    """The class that gives a <col> its width (P5: no style= attribute). Only widths this file declares."""
    if width not in COL_WIDTHS:
        raise KeyError(f"no column-width class for {width!r}")
    return "ab-cw-" + re.sub(r"[^a-z0-9]+", "-", width.lower()).strip("-")


COL_WIDTHS = frozenset(
    {COVER_WIDTH, CONVERTED_TIER_WIDTH, STATUS_COLUMN[2], *(width for _k, _l, width, _c in COLUMNS if width)}
)
NUMERIC_COLUMNS = {"why", "tier", "status", "runtime", "scan"}
#: LIBRARY-REDESIGN: one book list, three renderers; the first is the default
VIEW_MODES = ("grid", "list", "table")
#: the view switcher's buttons: (mode, label, icon); at 480 px only the icons show
VIEW_SWITCH = (("grid", "Grid", "&#9638;"), ("list", "List", "&#9776;"), ("table", "Table", "&#9783;"))
#: the filter bar's Sort control: (column:direction, label). Table headers sort the same state.
SORT_CHOICES = (
    ("scan:desc", "Recently changed"),
    ("title:asc", "Title A&ndash;Z"),
    ("title:desc", "Title Z&ndash;A"),
    ("status:asc", "Status"),
    ("tier:asc", "Match, best first"),
    ("tier:desc", "Match, weakest first"),
    ("runtime:desc", "Longest first"),
)
#: a sort column in words, for a stored sort SORT_CHOICES has no entry for
SORT_WORDS = {"title": "Title", "why": "Why", "status": "Status", "tier": "Match", "runtime": "Length",
              "scan": "Recently changed"}
TIER_ORDER = ("HIGH", "MEDIUM", "LOW", "COLLECTION", "NONE")


def search_terms(query: str) -> list[str]:
    """The words a library search needs every one of, lower-cased."""
    return (query or "").strip().lower().split()


def search_matches(unit, query: str) -> bool:
    terms = search_terms(query)
    if not terms:
        return True
    haystack = " ".join([unit.title or "", unit.author or "", unit.path or ""]).lower()
    return all(term in haystack for term in terms)


def tier_rank(confidence: str) -> int:
    name = (confidence or "").upper()
    return TIER_ORDER.index(name) if name in TIER_ORDER else len(TIER_ORDER)


def status_rank(status: str) -> int:
    name = (status or "").lower()
    return STATUS_ORDER.index(name) if name in STATUS_ORDER else len(STATUS_ORDER)


def sort_value(unit, column: str):
    if column in ("why", "status"):
        return status_rank(unit.status)
    if column == "tier":
        return tier_rank(unit.confidence)
    if column == "runtime":
        return float(unit.hours or 0)
    if column == "scan":
        return float(unit.updated_at or 0)
    return (unit.title or unit.path or "").lower()


def sort_units(units: list, column: str, direction: str) -> list:
    if column not in SORT_KEYS:
        column = "scan"
    reverse = str(direction).lower() == "desc"
    ordered = sorted(units, key=lambda u: (unit_title_key(u),))
    return sorted(ordered, key=lambda u: sort_value(u, column), reverse=reverse)


def unit_title_key(unit) -> str:
    return (unit.title or unit.path or "").lower()


#: AB-COVER-THUMBS: the thumbnail width each kind of cover tile asks /cover for (covers.THUMB_WIDTHS)
THUMB_TILE = 96      # series tiles and rows, Discover and wishlist rows (30-34 px wide)
THUMB_PANEL = 192    # the Discover book window cover (96x96)
THUMB_LIBRARY = 400  # library rows, grid tiles and the 190 px book window share one URL


def asin_cover_src(asin: str, width: int) -> str:
    """The /cover URL of an ASIN's cover at a thumbnail width, or "" with no ASIN (the placeholder shows)."""
    return f"/cover?asin={quote(asin, safe='')}&w={width}" if asin else ""


def path_cover_src(rel_path: str, width: int) -> str:
    """The /cover URL of a converted book's published cover at a thumbnail width."""
    return f"/cover?path={quote(rel_path, safe='')}&w={width}"


def cover_src(unit) -> str:
    if unit.output:
        return path_cover_src(unit.path, THUMB_LIBRARY)
    if unit.asin:
        return asin_cover_src(unit.asin, THUMB_LIBRARY)
    return ""


#: gradient tiles for a book without a cover: --ab-tile-0 .. --ab-tile-N in :root
COVER_TILES = 6
_INITIALS_SKIP = {"the", "a", "an"}


def cover_initials(title: str) -> str:
    """"BR" for "The Burning Room", "6H" for "61 Hours", "?" for nothing: what a cover tile shows."""
    words = re.findall(r"\w+", title or "")
    if len(words) > 1 and words[0].lower() in _INITIALS_SKIP:
        words = words[1:]
    return "".join(w[0] for w in words[:2]).upper() or "?"


def _tile_title(unit) -> str:
    return unit.title or (unit.path or "").rstrip("/").rsplit("/", 1)[-1]


def cover_tile(unit, big: bool = False, pin: str = "") -> str:
    """LIBRARY-REDESIGN: the cover, or a gradient tile with the book's initials - never a broken image.

    The tile is chosen from the title alone (crc32), so the same book always gets the same tile. A
    fetched cover sits on top of the tile, lazy and with fixed dimensions; if it fails to load,
    abCoverFail hides it and the initials show through."""
    title = _tile_title(unit)
    tile = zlib.crc32(title.strip().lower().encode()) % COVER_TILES
    initials = _html(cover_initials(title))
    cls = f"ab-cov ab-tile-{tile}" + (" ab-cov-big" if big else "")
    src = asin_cover_src(pin, THUMB_LIBRARY) if pin and not unit.output else cover_src(unit)
    img = ""
    if src:
        alt = _attr(f"cover of {unit.title or unit.path}")
        img = (f'<img class="ab-cov-img" src="{src}" alt="{alt}" loading="lazy" decoding="async" '
               'width="300" height="300" data-on-error="abCoverFail(this)">')
    art = f'<span class="ab-cov-ini" aria-hidden="true">{initials}</span>{img}'
    tile_html = f'<div class="{cls}">{art}</div>'
    if not big:
        return tile_html
    asin = pin or unit.asin
    action = "Match this book to get its ASIN first."
    if asin:
        action = (
            f'<button type="button" class="ab-retry-cover" data-cover="{_attr(asin)}" '
            f'aria-label="Retry cover for {_attr(unit.title or unit.path)}" '
            'data-on-click="abRetryCover(this)">Retry cover</button>'
        )
    hidden = " hidden" if src else ""
    return (f'<div class="ab-art">{tile_html}<div class="ab-cover-action"{hidden}>{action}'
            '<div role="status"></div></div></div>')


def status_pill(status: str) -> str:
    """The one status pill a book carries (row, card and book window)."""
    name = (status or "").lower()
    word = STATUS_DOTS.get(name, (name.capitalize() or "Unknown",))[0]
    return f'<span class="pill {_attr(name or "unknown")}"><span class="pdot"></span>{_html(word)}</span>'


#: P3-replace: what each wishlist status of a replacement job means for the book it replaces. Every
#: line says the same last thing - the current copy is kept - because that is true in every state:
#: nothing here deletes a file. Derived from the durable row on each render, so it cannot go stale.
_REPLACEMENT_LINES = {
    "wanted": ("Replacement queued",
               "A fresh copy was requested and is waiting for the watcher to search the tracker. "
               "Your current copy is kept."),
    "downloading": ("Replacement downloading",
                    "The fresh copy is downloading. Your current copy is kept."),
    "downloaded": ("Replacement downloaded",
                   "The fresh copy has downloaded. Your current copy is kept until the new one has "
                   "converted and you confirm the swap on its row."),
    "in_library": ("Replacement in the library",
                   "The fresh copy is in the library. Your current copy is kept until you delete it."),
    "not_found": ("Replacement not found",
                  "The tracker has no usable copy of this book. Your current copy is kept. "
                  "Press Retry on the Wishlist to search again."),
    "error": ("Replacement failed",
              "The fresh copy could not be fetched. Your current copy is kept. "
              "Press Retry on the Wishlist to try again."),
}


def replacement_notice(job: dict | None) -> tuple[str, str]:
    """(short label, sentence) for the replacement job a book has, or ("", "") when it has none."""
    if not job:
        return "", ""
    label, line = _REPLACEMENT_LINES.get(
        str(job.get("status") or ""),
        ("Replacement pending", "A fresh copy was requested. Your current copy is kept."))
    note = " ".join(str(job.get("note") or "").split())
    if note and job.get("status") in ("not_found", "error", "downloaded"):
        line = f"{line} ({note})"
    return label, line


def cover_html(unit, big: bool = False) -> str:
    classes = "ab-covbigwrap" if big else "ab-covwrap"
    src = cover_src(unit)
    if not src:
        return f'<div class="{classes}"></div>'
    alt = _attr(f"cover of {unit.title or unit.path}")
    return (
        f'<div class="{classes}"><img class="ab-thumb" src="{src}" alt="{alt}" '
        'loading="lazy" data-on-error="abCoverFail(this)"></div>'
    )


# --- "Why this match?" evidence panel ---------------------------------------------------
# Display only: every number here was computed by the matcher before it decided. Copy is
# operator-facing (approved mockup, 0.15.0) - plain, second person, no developer shorthand.

#: the score multiplier the matcher applies to non-English products, as a whole percent
PENALTY_PCT = int(round((1 - matching.LANGUAGE_PENALTY) * 100))


def _num(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _pct(value) -> int:
    return int(round(_num(value) * 100))


def _signed(n: int) -> str:
    """+13 / −22 (a real minus sign, like the approved copy)."""
    return f"+{n}" if n >= 0 else f"−{abs(n)}"


def _hrs(hours) -> str:
    return f"{_num(hours):.1f}"


def _tolerance() -> float:
    return _num(effective_val("max_runtime_delta"), 0.25)


def _over_tolerance(local_hours, catalog_hours, tolerance: float) -> bool:
    """Out of tolerance by the exact rule the pipeline holds books on (not the rounded %)."""
    local, cat = _num(local_hours), _num(catalog_hours)
    if local <= 0 or cat <= 0:
        return False
    return not matching.runtime_ok(local, cat, tolerance)


def _edition_values(record):
    fmt = str(record.get("format_type") or "").casefold()
    abridged = record.get("abridged")
    return {
        "title": record.get("title") or "",
        "authors": "; ".join(overrides_mod.split_names(record.get("authors"))),
        "narrator": "; ".join(overrides_mod.split_names(record.get("narrators"))),
        "series": record.get("series") or "",
        "series_index": str(record.get("sequence") or record.get("series_index") or ""),
        "language": record.get("language") or "",
        "hours": _num(record.get("hours")),
        "abridged": ("Yes" if abridged else "No") if isinstance(abridged, bool)
        else {"abridged": "Yes", "unabridged": "No"}.get(fmt, ""),
    }


def _edition_diff(match, alt, custom, locked):
    current = _edition_values(match)
    current.update({k: v for k, v in overrides_mod.describe(custom).items() if v})
    proposed = _edition_values(alt)
    protected = set(locked) | overrides_mod.custom_fields(custom)
    blanks = {k: proposed[k] for k in overrides_mod.FIELDS
              if k not in protected and not current[k] and proposed[k]}
    return current, proposed, protected, blanks


def _edition_author_keys(names):
    keys = set()
    for name in overrides_mod.split_names(names):
        name = matching._author_name(name).casefold()
        name = re.sub(r"\bet\.?\s+al\b.*$", "", name).strip(" ,.")
        if name.count(",") == 1:
            surname, given = name.split(",")
            name = given + " " + surname
        words = norm_letters(re.sub(r"['’‐‑-]", "", name)).split()
        if words and words[-1] in {"jr", "sr", "ii", "iii", "iv"}:
            words.pop()
        if words:
            keys.add((words[-1], words[0][0]))
    return keys


def _edition_warning(current, proposed):
    # Advisory only. Unknown or overlapping lists stay quiet. Never gate Apply or affect tier or score.
    before, after = _edition_author_keys(current), _edition_author_keys(proposed)
    if before and after and before.isdisjoint(after):
        return f'<span class="ab-author-change">Author changes: {_html(current)} → {_html(proposed)}</span>'
    return ""


def _edition_comparison(unit, match, alt, custom, locked):
    current, proposed, protected, blanks = _edition_diff(match, alt, custom, locked)
    changes, kept = [], []
    labels = {"title": "Title", "authors": "Author(s)", "narrator": "Narrator(s)",
              "series": "Series", "series_index": "Series position", "language": "Language",
              "hours": "Length", "abridged": "Abridged"}
    for key, label in labels.items():
        old, new = current[key], proposed[key]
        if key in protected:
            kept.append(f"{label}: {_html(str(old or '—'))}")
            continue
        if old == new:
            continue
        if key == "hours":
            delta = ""
            if old and new:
                minutes = round(abs(new - old) * 60)
                amount = f"{minutes} min" if minutes else "less than 1 min"
                delta = f" ({amount} {'longer' if new > old else 'shorter'})"
            old = f"{old:.2f} h" if old else ""
            new = f"{new:.2f} h{delta}" if new else ""
        changes.append(f'<tr><td><strong>{label}</strong><br>{_html(str(old or "—"))}</td>'
                       f'<td>{_html(str(new or "—"))}</td></tr>')
    warning = _edition_warning(current["authors"], proposed["authors"])
    rows = f'<tr><td colspan="2">{warning}</td></tr>' if warning else ""
    rows += "".join(changes)
    if kept:
        rows += '<tr><td colspan="2"><strong>Kept</strong><br>' + "<br>".join(kept) + "</td></tr>"
    asin = _attr(str(alt["asin"]))
    apply = '<button class="ab-save" data-apply>Apply edition</button>'
    if not changes and alt["asin"] == unit.asin:
        rows += '<tr><td colspan="2">This edition is identical. Nothing would change.</td></tr>'
        apply = ""
    fill = ('<p><label><input type="checkbox" checked> Fill blanks</label> '
            'Keep these values as metadata corrections.</p>' if blanks else "")
    return (
        f'<div class="ab-ed-choice">{warning}'
        '<button title="Compare this Audible entry with the saved match before choosing it." '
        f'data-on-click="abUseEdition(this)" data-asin="{asin}">Use this edition</button>'
        '<dialog class="ab-draft ab-compare" aria-label="Compare editions">'
        f'<h3>Compare editions</h3><p>{_html(unit.asin or "—")} → {asin}</p>'
        '<table><thead><tr><th>Current</th><th>Proposed</th></tr></thead>'
        f'<tbody>{rows}</tbody></table>{fill}{apply}<button data-cancel>Cancel</button></dialog></div>'
    )


def _save_edition(state, rel, asin, edit):
    """Recompute optional corrections from saved evidence under the same writer as the pin."""
    if edit and edit.get("fill_blanks") is True:
        unit = state.get(rel)
        custom = state.get_overrides(rel) or {}
        locked = state.locked_fields(rel)
        for alt in json.loads(unit.alternates or "[]"):
            if isinstance(alt, dict) and alt.get("asin") == asin:
                match = _detail_dict(unit).get("match") or {}
                blanks = _edition_diff(match, alt, custom, locked)[3]
                if blanks:
                    merged = overrides_mod.normalise({**custom, **blanks})
                    state.save_overrides(rel, merged, overrides_mod.custom_fields(merged))
                break
    state.set_asin_override(rel, asin)
    state.lock_fields(rel, {"asin"})


def edition_runtime(alt: dict, local_hours, tolerance: float) -> str:
    """AB-EDITION-RESOLVE: one edition's length against the files, the deciding number for a pick.

    Inside the tolerance (the exact rule the pipeline holds books on) it is marked as fitting. Holds
    only numbers and fixed copy, so it needs no escaping."""
    hours, local = _num(alt.get("hours")), _num(local_hours)
    if hours <= 0:
        return '<span class="ab-edrt">runtime not listed</span>'
    if local <= 0:
        return f'<span class="ab-edrt">{_hrs(hours)} hrs</span>'
    delta = int(round((local - hours) / hours * 100))
    gap = f"your files are {abs(delta)}% {'longer' if delta >= 0 else 'shorter'}"
    if _over_tolerance(local, hours, tolerance):
        return f'<span class="ab-edrt">{_hrs(hours)} hrs &middot; {gap}</span>'
    return (f'<span class="ab-edrt ab-edfit">{_hrs(hours)} hrs &middot; {gap} &mdash; '
            f'fits, inside the {int(round(tolerance * 100))}% tolerance</span>')


def _has_evidence(data: dict) -> bool:
    """Rows recorded before 0.15.0 carry no evidence; they keep the old panel until re-checked."""
    return isinstance(data, dict) and "title_sim" in data


#: the badge on a catalog entry the matcher flagged as a knockoff (fixed copy, no escaping needed)
KNOCKOFF_BADGE = (
    '<span class="ab-ko" title="A summary, review, study guide or zero-runtime catalog entry - '
    'not an edition of the book. It never counts against the match margin.">Knockoff</span>'
)


def knockoff_badge(entry: dict) -> str:
    return KNOCKOFF_BADGE if isinstance(entry, dict) and entry.get("knockoff") else ""


def rival_reason(
    alt: dict,
    local_hours: float,
    tolerance: float,
    winner_score: float = 1.0,
    author_known: bool = True,
    winner_corroborated: bool = False,
    *,
    same_author: bool = True,
) -> str:
    """One plain-English line (HTML) saying why this candidate lost to the pick.

    Holds only numbers and fixed copy - never catalog or folder text - so it needs no escaping.
    Empty for a pre-0.15.0 row with no evidence.
    """
    if not _has_evidence(alt):
        return ""
    title, author = _num(alt.get("title_sim")), _num(alt.get("author_sim"))
    clauses: list[str] = []
    if alt.get("knockoff"):
        clauses.append("A summary, review or catalog stub, not an edition — it never counts against the pick")
    elif winner_corroborated and alt.get("corroborated") is False:
        clauses.append("Audnex doesn&#8217;t back this entry, and it does back the pick")
    if author_known and author >= 0.9 and title < 0.6:
        clauses.append(f"Title match only <b>{_pct(title)}%</b> — a different book by the same author")
    if alt.get("language_penalized"):
        penalty = f"<b>−{PENALTY_PCT}% penalty</b>"
        if clauses:
            clauses.append(f"wrong language — {penalty}")
        elif title >= 0.6:
            clauses.append(f"Right title, wrong language — {penalty}")
        else:
            clauses.append(f"Wrong language — {penalty}")
    delta = alt.get("runtime_delta_pct")
    if delta is not None and _over_tolerance(local_hours, alt.get("hours"), tolerance):
        # same measure as the hold rule and the Runtime bar: your files against this edition
        longer = "longer" if int(delta) >= 0 else "shorter"
        runtime = (
            f"untime {_hrs(alt.get('hours'))} hrs — your files are "
            f"<b>{abs(int(delta))}% {longer}</b>, over the {int(round(tolerance * 100))}% tolerance"
        )
        clauses.append(("r" if clauses else "R") + runtime)
    if clauses:
        return ", ".join(clauses)
    if _num(alt.get("score")) >= _num(winner_score):
        if not same_author:
            return "Same score as the pick, but a different author — check which one you have"
        return "Same score as the pick — most likely another edition of the same book"
    if not author_known:
        return f"Weaker title match — title <b>{_pct(title)}%</b>"
    return f"Weaker title and author match — title <b>{_pct(title)}%</b>, author <b>{_pct(author)}%</b>"


def _ev_bar(label: str, value: str, width: int, fill: str, note: str) -> str:
    """One labeled bar. ``note`` is HTML the caller has already escaped."""
    width = max(0, min(100, int(width)))
    cls = f' class="{fill + " " if fill else ""}ab-w{width}"'
    return (
        f'<div class="ab-evbar"><div class="ab-evlbl">{label} <em>{value}</em></div>'
        f'<div class="ab-evtrack"><i{cls}></i></div>'
        f'<div class="ab-evnote">{note}</div></div>'
    )


def _sim_fill(value: float) -> str:
    return "" if value >= 0.85 else ("ab-mid" if value >= 0.6 else "ab-bad")


def evidence_html(unit, data: dict, alternates: list[dict], custom=None, locked=()) -> str:
    """The "why this match" block: winner card, four evidence bars, rivals with reasons.

    Empty when the row has no match or was recorded before the evidence existed.
    """
    match = (data or {}).get("match") or {}
    if not unit.asin or not match.get("asin") or not _has_evidence(match):
        return ""
    tolerance = _tolerance()
    tol_pct = int(round(tolerance * 100))
    local_hours = _num((data.get("source") or {}).get("hours")) or _num(data.get("hours"))
    cat_hours = _num(match.get("hours"))
    pinned = bool(match.get("pinned"))
    downloaded = pinned and match.get("pin_source") == PIN_SOURCE_DOWNLOAD
    author_known = bool(match.get("author_known", True))
    score = _num(match.get("score"))
    title_sim, author_sim = _num(match.get("title_sim")), _num(match.get("author_sim"))
    authors = [str(a) for a in (match.get("authors") or [])]
    narrators = [str(n) for n in (match.get("narrators") or [])]

    # winner card
    byline = _html("; ".join(authors)) if authors else "Author not listed"
    if narrators:
        byline += " &middot; Narrated by " + _html("; ".join(narrators))
    facts = []
    if cat_hours > 0:
        facts.append(f"{_hrs(cat_hours)} hrs")
    asin = _attr(str(match.get("asin")))
    facts.append(
        f'ASIN <a class="ab-alink" href="https://www.audible.com/pd/{asin}" '
        f'target="_blank" rel="noopener">{asin}</a>'
    )
    winner_corroborated = match.get("corroborated") is True
    if winner_corroborated:
        facts.append("Audnex agrees")
    resolved = downloaded and isinstance(match.get("edition_resolved"), dict)
    if pinned:
        picked = "downloaded by Audiobind" if downloaded else "you picked this edition"
        if resolved:
            # AB-EDITION-RESOLVE: the download was another edition; this is the one the files fit
            picked = "chosen by Audiobind to fit your files"
        score_html = f'<div class="ab-evv">&mdash;</div><div class="ab-evl">{picked}</div>'
    else:
        mid = "" if score >= 0.85 else " ab-mid"
        label = "match score" if author_known else "title-only score"
        score_html = f'<div class="ab-evv{mid}">{score:.2f}</div><div class="ab-evl">{label}</div>'
        grade = str(match.get("confidence") or "").upper()
        if grade:
            facts.append(f"graded {_html(grade)}")
        if "margin" in match:
            facts.append(f"margin {_num(match.get('margin')):.2f} over the next different book")
    win = (
        '<div class="ab-evwin">'
        + cover_html(unit)
        + '<div class="ab-evmeta">'
        + f'<div class="ab-evt">{knockoff_badge(match)}{_html(str(match.get("title") or unit.title))}</div>'
        + f'<div class="ab-eva">{byline}</div>'
        + f'<div class="ab-evm">{" &middot; ".join(facts)}</div>'
        + "</div>"
        + f'<div class="ab-evscore">{score_html}</div>'
        + "</div>"
    )

    bars = []
    if pinned:
        pin_note = (
            "This edition is the one Audiobind fetched for your wishlist, "
            "so titles and authors weren't scored"
            if downloaded and not resolved
            else "The edition Audiobind downloaded didn't fit your files; this is the only edition of "
            "the same title and author that does"
            if resolved
            else "You set this ASIN yourself, so titles and authors weren't scored"
        )
        bars.append(_ev_bar("Title match", picked, 100, "ab-acc", pin_note))
        bars.append(_ev_bar("Author match", picked, 100, "ab-acc", pin_note))
    else:
        q_title = str(match.get("query_title") or "")
        cat_title = str(match.get("title") or "")
        title_note = (
            f"&ldquo;{_html(q_title)}&rdquo; vs &ldquo;{_html(cat_title)}&rdquo;"
            if q_title
            else "Your folder gave no title to compare"
        )
        if match.get("name_source") == "embedded":
            # an ingest unit whose torrent name found nothing, matched on its own audio tags
            title_note += " &#183; from the audio file&#8217;s embedded tags, not the torrent name"
        bars.append(
            _ev_bar("Title match", f"{_pct(title_sim)}%", _pct(title_sim), _sim_fill(title_sim), title_note)
        )
        if author_known and match.get("author_from_series"):
            # MATCH-HOLES: the author was inferred from the series name and then found on that
            # series' own books - circular, so it is shown as no evidence, never as agreement
            q_author = str(match.get("query_author") or "")
            bars.append(
                _ev_bar(
                    "Author match",
                    "&mdash;",
                    0,
                    "",
                    f"Your folder names no author &mdash; &ldquo;{_html(q_author)}&rdquo; was inferred "
                    "from the series name, so it is not evidence",
                )
            )
        elif author_known:
            q_author = str(match.get("query_author") or "")
            if authors and q_author and q_author.strip().lower() != authors[0].strip().lower():
                author_note = f"&ldquo;{_html(q_author)}&rdquo; vs &ldquo;{_html(authors[0])}&rdquo;"
            elif authors:
                author_note = f"&ldquo;{_html(authors[0])}&rdquo; listed as the author"
            else:
                author_note = "The catalog lists no author for this edition"
            author_pct = _pct(author_sim)
            bars.append(
                _ev_bar("Author match", f"{author_pct}%", author_pct, _sim_fill(author_sim), author_note)
            )
        else:
            bars.append(
                _ev_bar(
                    "Author match",
                    "&mdash;",
                    0,
                    "",
                    "Your folder names no author, so only the title was scored",
                )
            )

    delta = match.get("runtime_delta_pct")
    if delta is None:
        if local_hours <= 0:
            rt_note = "We couldn't read the length of your files, so runtime wasn't compared"
        else:
            rt_note = "The catalog lists no runtime for this edition, so runtime wasn't compared"
        bars.append(_ev_bar("Runtime", "&mdash;", 0, "", rt_note))
    else:
        delta = int(delta)
        over = _over_tolerance(local_hours, cat_hours, tolerance)
        where = "outside" if over else "inside"
        rt_note = (
            f"Your files {_hrs(local_hours)} hrs vs catalog {_hrs(cat_hours)} hrs "
            f"&mdash; {where} the {tol_pct}% tolerance"
        )
        width = 100 if over else (abs(delta) * 100 // tol_pct if tol_pct else 0)
        bars.append(_ev_bar("Runtime", f"{_signed(delta)}%", width, "ab-mid" if over else "ab-acc", rt_note))

    language = str(match.get("language") or "")
    lang_label = _html(language.capitalize()) if language else "Not listed"
    if match.get("language_penalized"):
        bars.append(
            _ev_bar(
                "Language",
                lang_label,
                100,
                "ab-mid",
                f"Not listed as English &mdash; <b>&minus;{PENALTY_PCT}% penalty</b> on the score",
            )
        )
    else:
        bars.append(_ev_bar("Language", lang_label, 100, "", "No language penalty applied"))

    # the runners-up, each with the reason it lost and a comparison button
    others = [
        a for a in alternates if isinstance(a, dict) and a.get("asin") and a.get("asin") != unit.asin
    ][:4]
    rivals_html = ""
    if others:
        rows = []
        for alt in others:
            alt_authors = alt.get("authors") or []
            reason = rival_reason(
                alt,
                local_hours,
                tolerance,
                winner_score=score,
                author_known=author_known,
                winner_corroborated=winner_corroborated,
                # unknown author on either side: don't accuse
                same_author=not authors
                or not alt_authors
                or matching.norm(authors[0]) == matching.norm(str(alt_authors[0])),
            )
            if pinned:
                # AB-EDITION-RESOLVE: a pin was never scored against these, so "why it lost" means
                # nothing - the length against your files is what tells the editions apart
                reason = edition_runtime(alt, local_hours, tolerance)
            elif not reason:
                reason = _html("; ".join(str(a) for a in (alt.get("authors") or [])))
            choice = _edition_comparison(unit, match, alt, custom or {}, locked)
            rows.append(
                '<div class="ab-evrival"><div class="ab-evmeta">'
                f'<b class="ab-evrt">{knockoff_badge(alt)}{_html(str(alt.get("title") or ""))}</b>'
                f'<div class="ab-evwhy">{reason}</div></div>'
                f'<span class="ab-evsc">{_num(alt.get("score")):.2f}</span>'
                f'{choice}</div>'
            )
        if pinned:
            rivals_html = (
                '<h4 class="ab-evh2">Other editions of this book &mdash; and their length</h4>'
                + "".join(rows)
                + '<p class="ab-hint">Your files run the length shown above. Use this edition opens a '
                "comparison before you choose.</p>"
            )
        else:
            rivals_html = (
                '<h4 class="ab-evh2">The other candidates &mdash; and why they lost</h4>'
                + "".join(rows)
                + '<p class="ab-hint">Think a runner-up is the right book? Use this edition '
                "shows what would change.</p>"
            )

    note = f'<p class="ab-hint">{_html(unit.note)}</p>' if unit.note else ""
    return (
        '<div class="ab-ev"><h4>The Audible match</h4>'
        + win
        + '<div class="ab-evbars">'
        + "".join(bars)
        + "</div>"
        + note
        + hardcover_line(data)
        + rivals_html
        + "</div>"
    )


#: how a Hardcover comparison point is named in the panel line
_HC_FIELD = {"series": "series", "position": "series position", "year": "year", "first published": "first published"}


def hardcover_line(data: dict) -> str:
    """The detail panel's one Hardcover line: what it lists and whether that agrees with the catalogue.

    "" while Hardcover evidence is off (toggle off or no token) - even for a row recorded while it was
    on - and for a row recorded without it. Reads the stored detail only; never a request."""
    hc = (data or {}).get("hardcover")
    if not isinstance(hc, dict) or not hardcover_mod.enabled():
        return ""
    status = hc.get("status")
    if status == "not_found":
        text = "Hardcover has no record of this book."
    elif status == "error":
        text = (f"Hardcover could not be asked: {_html(str(hc.get('message') or 'lookup failed'))}"
                " &#8212; it is asked again on the next scan.")
    elif status == "found":
        rec = hc.get("record") if isinstance(hc.get("record"), dict) else {}
        title = _html(str(rec.get("title") or ""))
        url = str(rec.get("url") or "")
        if url.startswith("https://hardcover.app/books/"):
            title = f'<a class="ab-alink" href="{_attr(url)}" target="_blank" rel="noopener">{title}</a>'
        facts = []
        series, pos = str(rec.get("series") or ""), str(rec.get("position") or "")
        if series:
            facts.append(f"book {_html(pos)} of {_html(series)}" if pos else f"in {_html(series)}")
        if rec.get("via") == "asin" and rec.get("edition_year"):
            facts.append(f"{_html(str(rec['edition_year']))} edition")
        elif rec.get("first_year"):
            facts.append(f"first published {_html(str(rec['first_year']))}")
        verdict = hc.get("verdict")
        points = [p for p in (hc.get("points") or []) if isinstance(p, dict)]
        if verdict == "disagrees":
            why = []
            for p in points:
                if p.get("agrees") is not False:
                    continue
                if p.get("field") == "book":
                    why.append(f"its record is a different book ({_html(str(p.get('hardcover') or ''))})")
                else:
                    name = _HC_FIELD.get(str(p.get("field")), _html(str(p.get("field"))))
                    why.append(f"{name} {_html(str(p.get('hardcover') or ''))}, catalogue says "
                               f"{_html(str(p.get('catalogue') or ''))}")
            judged = "<b>disagrees with the catalogue</b>: " + "; ".join(why)
        elif verdict == "agrees":
            judged = "agrees with the catalogue"
        else:
            judged = "lists nothing the catalogue can be compared with"
        listed = f" &#8212; {', '.join(facts)}" if facts else ""
        text = f"Hardcover: {title}{listed} &#183; {judged}."
    else:
        return ""
    return f'<p class="ab-hint ab-hc" data-hardcover="{_attr(str(status))}">{text}</p>'


def read_sort(state) -> tuple:
    # P1-6: both rows in one snapshot (one query, one lock hold); a legacy two-row store reads the same
    stored = state.get_meta_many(("sort_column", "sort_dir"))
    column = stored.get("sort_column", "scan")
    direction = stored.get("sort_dir", "desc")
    if not isinstance(column, str) or column not in SORT_KEYS:
        column = "scan"
    if not isinstance(direction, str) or direction not in ("asc", "desc"):
        direction = "desc"
    return column, direction


# --- Series shelf (approved mockups 3 and 3b, 0.15.0) -------------------------------------
# Everything here reads the stored series listings; nothing on a render path touches the
# network (series.aggregate queues stale listings for its background refresher instead).
# f-strings only: series and book titles come from the catalog and from folder names.

AUDIBLE_PD = "https://www.audible.com/pd/"
_EMPTY_SHELF = {"series": [], "by_path": {}, "missing_total": 0}


def _series_shelf(state, refresh: bool = False) -> dict:
    """The aggregation, or an empty shelf - a series problem must never blank a page."""
    try:
        return series_mod.aggregate(state, refresh=refresh)
    except Exception:  # noqa: BLE001
        logging.getLogger("audiobind").exception("series shelf could not be built")
        return dict(_EMPTY_SHELF)


#: 2026-12-26-web-13: (state, revision, shelf) for book windows. Opening a book used to rebuild the
#: whole shelf: every unit's detail, every listing, one locked preference query per series.
_DETAIL_SHELF: tuple = (None, None, None)


def _detail_series_view(state, path: str) -> dict | None:
    """The series card for one book window, built once per library and series revision.

    The key is rev() (units), series_rev() (listings, preferences, owned marks) and today's date (a
    release date can stop being "coming soon"). It is read before the build, so a write that lands
    during one only makes the next window rebuild. A failed build is not kept. Read-only callers only.
    """
    global _DETAIL_SHELF
    key = (state.rev(), state.series_rev(), catalog.date.today().isoformat())
    ref, cached_key, shelf = _DETAIL_SHELF
    if shelf is None or cached_key != key or ref is None or ref() is not state:
        try:
            shelf = series_mod.aggregate(state, refresh=False)
        except Exception:  # noqa: BLE001
            logging.getLogger("audiobind").exception("series shelf could not be built")
            return None
        try:
            ref = weakref.ref(state)  # a closed test State is not kept alive by the cache
        except TypeError:
            return shelf["by_path"].get(path)
        _DETAIL_SHELF = (ref, key, shelf)
    return shelf["by_path"].get(path)


def _alert_class(count) -> str:
    """The rail's amber mark, only for an item (Needs you, Series) that has something in it."""
    try:
        return " ab-alert" if int(count) > 0 else ""
    except (TypeError, ValueError):
        return ""


def _rail_view_marks(view: str | None) -> dict:
    """Active state for the rail's Library and Needs-your-review items, from the view render() computed.
    Library is the `all` view, Needs your review the `attention` view; any other page passes None."""
    def marks(on: bool) -> tuple[str, str]:
        return (" ab-active", ' aria-current="page"') if on else ("", "")
    lib_active, lib_current = marks(view == "all")
    att_active, att_current = marks(view == "attention")
    return {"lib_active": lib_active, "lib_current": lib_current,
            "att_active": att_active, "att_current": att_current}


def _series_rail_item(missing: int, active: bool = False) -> str:
    """The rail's Series tab, under Library; the count is books missing across series (an opportunity, not an alarm)."""
    classes = "ab-rail-item" + (" ab-active" if active else "")
    current = ' aria-current="page"' if active else ""
    count = (
        f'<span class="ab-count" title="books missing from your series">{int(missing)}</span>'
        if missing
        else ""
    )
    return (
        f'<a class="{classes}" href="/series"{current}>\n'
        f'      <span class="ab-glyph">&#9878;</span> Series\n      {count}</a>'
    )


def _series_cover_src(tile: dict) -> str:
    if tile.get("kind") == "owned" and tile.get("has_output") and tile.get("path"):
        return path_cover_src(tile["path"], THUMB_TILE)
    if tile.get("asin"):
        return asin_cover_src(tile["asin"], THUMB_TILE)
    return ""


def _cover_box(src: str, kind: str, opens: str = "") -> str:
    """The cover container of a series or Discover row: the placeholder (``ab-cover-ph``) with the lazy image
    on top, or the placeholder alone when there is no ASIN to ask for. Classes only - no style attribute.
    ``opens`` (a Discover result: the origin its wishlist add is filed under) makes a click on the cover open
    the book's window, like its title."""
    img = f'<img src="{_attr(src)}" alt="" loading="lazy" data-on-error="abCoverFail(this)">' if src else ""
    hook = f' data-on-click="abDiscBook(this)" data-origin="{_attr(opens)}"' if opens else ""
    return f'<span class="ab-cover-ph {kind}"{hook}>{img}</span>'


def _series_tile(tile: dict) -> str:
    n = int(tile["n"])
    label = f"{n:02d}"
    if tile["kind"] in ("gap", "uncertain"):
        word = "Missing" if tile["kind"] == "gap" else "Check which edition is"
        title = _attr(f"{word} #{n} {tile.get('title') or ''}".strip())
        return f'<div class="ab-series-tile ab-series-gap" title="{title}"><span class="ab-series-qn">{label}</span></div>'
    words = f"#{n} {tile.get('title') or ''}".strip()
    if tile["kind"] == "coming":
        words += " (coming soon)"
    if tile["kind"] == "marked":
        words += " (you marked this as yours)"
    src = _series_cover_src(tile)
    img = f'<img src="{_attr(src)}" alt="" loading="lazy" data-on-error="abCoverFail(this)">' if src else ""
    inner = f'{img}<span class="ab-series-n">{label}</span>'
    path = tile.get("path") or ""
    if path:
        # an owned rip is a link to its own row in the library; the page script opens it (?book=)
        href = "/?book=" + quote(path, safe="")
        tile_html = (f'<a class="ab-series-tile ab-cover-ph" href="{_attr(href)}" '
                     f'title="{_attr(words)}">{inner}</a>')
    else:
        tile_html = f'<div class="ab-series-tile ab-cover-ph" title="{_attr(words)}">{inner}</div>'
    if tile.get("short_copy"):
        tip = (f'Your copy is {tile["copy_hours"]:.1f}h; the full reading is {tile["full_hours"]:.1f}h. '
               'Delete it and re-add to get the full one.')
        return (
            f'<div class="ab-series-edition">{tile_html}'
            f'<span class="ab-series-pill ab-series-missing" title="{_attr(tip)}">abridged copy</span></div>'
        )
    return tile_html


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


#: why a series has no total - the card and the detail-panel hook say which, never a number
SERIES_UNKNOWN_WHY = {
    series_mod.SOURCE_PENDING: "Checking&hellip;",
    series_mod.SOURCE_NOT_FOUND: "Unlisted on Audible",
    series_mod.SOURCE_UNREACHABLE: (
        "Could not reach Audible. Check your internet connection. Audiobind will try again."
    ),
}


def _series_source(view: dict) -> str:
    """Where the total came from: 'total from the Audible catalog · checked 3h ago'."""
    age = rel_age(view.get("fetched_at"))
    text = "total from the Audible catalog" + (f" &#183; checked {_html(age)}" if age else "")
    if view.get("last_error"):
        text += " &#183; the last check failed, so this is the earlier listing"
    return text


def _release_label(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


def _series_card(view: dict) -> str:
    coming = view.get("coming") or []
    dates = ""
    slug = _attr(view["slug"])
    sub_bits = [_html(view["author"])] if view.get("author") else []
    if view["known"] and (view["unnumbered"] or view["between"] or view["other"]):
        sub_bits.append("mainline numbering")
    sub = f'<div class="ab-series-sub">{" &middot; ".join(sub_bits)}</div>' if sub_bits else ""
    if view["known"]:
        missing = len(view["missing"])
        uncertain = view.get("uncertain") or []
        if missing:
            badge = f'<span class="ab-series-missing">{missing} MISSING</span>'
        elif uncertain or coming:
            badge = ""
        else:
            badge = '<span class="ab-series-complete">COMPLETE</span>'
        if coming:
            badge += f'<span class="ab-series-dim ab-series-coming">{len(coming)} coming</span>'
            labels = " &middot; ".join(
                f'#{int(m["n"])} {_release_label(date.fromisoformat(m["release_date"]))}' for m in coming
            )
            dates = f'<div class="ab-series-foot ab-series-dim">Coming soon: {labels}</div>'
        count = f'<b>{view["have"]}</b><span class="ab-series-of">of {view["total"]} owned</span>{badge}'
        strip = (
            f'<div class="ab-series-src">{_series_source(view)}</div>'
            '<div class="ab-series-strip">' + "".join(_series_tile(t) for t in view["tiles"]) + "</div>"
        )
        if missing:
            nxt = view["next_gap"] or {}
            foot = (
                f'<a class="ab-series-link" href="#ab-series-missing-{slug}">Show the {missing} missing &darr;</a>'
                f'<span class="ab-series-dim">next gap: #{int(nxt.get("n") or 0)} {_html(nxt.get("title") or "")}</span>'
            )
        elif coming:
            foot = '<span class="ab-series-dim">nothing to chase yet</span>'
        elif uncertain:
            foot = ""
        else:
            foot = '<span class="ab-series-dim">nothing to chase</span>'
    else:
        count = f'<b>{view["owned"]}</b><span class="ab-series-of">owned</span>'
        strip = ""
        why = SERIES_UNKNOWN_WHY.get(view.get("source"), SERIES_UNKNOWN_WHY[series_mod.SOURCE_PENDING])
        foot = f'<span class="ab-series-dim">{why}</span>'
    if view["known"] and (view["missing"] or coming):
        hint = f'Show the {len(view["missing"])} missing' if view["missing"] else "Show coming soon"
        # same target as the "Show the N missing" link: one anchor, one panel, no extra state
        name_html = (
            f'<a class="ab-series-name" href="#ab-series-missing-{slug}" '
            f'title="{hint}">{_html(view["name"])}</a>'
        )
    else:
        name_html = f'<div class="ab-series-name">{_html(view["name"])}</div>'
    # the recording index doubts which edition fills these slots: said quietly, never wanted or counted
    checks = "".join(
        f'<div class="ab-series-foot"><span class="ab-series-dim">#{int(u["n"])} {_html(u.get("title") or "")}'
        f" &mdash; check which edition: index says {_num(u.get('index_hours')):.1f}h</span></div>"
        for u in (view.get("uncertain") or [])
    )
    preference = view.get("preference", "unabridged")
    options = "".join(
        f'<option value="{value}"{" selected" if value == preference else ""}>{value.title()}</option>'
        for value in ("unabridged", "abridged", "any")
    )
    control = (
        '<label class="ab-series-preference">Edition '
        f'<select data-saved="{_attr(preference)}" '
        f'data-on-change="abSeriesPrefer(this)">{options}</select></label>'
    )
    return (
        f'<article class="ab-series-card" id="ab-series-{slug}" data-slug="{slug}">'
        f'{name_html}{sub}{control}'
        f'<div class="ab-series-count">{count}</div>{strip}'
        f'<div class="ab-series-foot">{foot}</div>{dates}{checks}</article>'
    )


def _series_row(entry: dict, seq_label: str, actions: bool = True,
                wanted: frozenset | set = frozenset(), *, coming: bool = False) -> str:
    """One listing entry. ``actions`` (the missing list): I have this, and Want - or the
    "On your wishlist" marker when it is already there."""
    asin = str(entry.get("asin") or "")
    facts = []
    if coming:
        facts.append(_release_label(date.fromisoformat(entry["release_date"])))
    if _num(entry.get("hours")) > 0:
        facts.append(f"{_num(entry.get('hours')):.1f} hrs")
    facts.append(f"ASIN {_html(asin)}")
    facts.append("Audible.com")
    src = asin_cover_src(asin, THUMB_TILE)
    img = _cover_box(src, "ab-series-cov")
    if entry.get("owned"):
        pill = '<span class="ab-series-pill ab-series-have">In your library</span>'
        buttons = ""
    else:
        pill = '<span class="ab-series-pill">Not in your library</span>'
        if coming or not actions or not watcher_mod.configured():
            want = ""
        elif asin in wanted:
            want = '<span class="ab-series-pill ab-series-wanted">On your wishlist</span>'
        else:
            want = (
                '<button class="btn primary" '
                'data-on-click="abSeriesWant(this)">Add to wishlist</button>'
            )
        buttons = (
            (
                '<button title="You own this book without a rip - stop counting it as missing." '
                'data-on-click="abSeriesMark(this,true)">I have this</button>'
                if actions
                else ""
            )
            + '<button title="Copy this book\'s Audible page address." '
            'data-on-click="abSeriesCopy(this)">Copy Audible link</button>'
            + want
        )
    return (
        f'<div class="ab-series-row" data-asin="{_attr(asin)}" data-link="{_attr(AUDIBLE_PD + quote(asin, safe=""))}">'
        f'<span class="ab-series-seq">{seq_label}</span>{img}'
        f'<div class="ab-series-meta"><div class="ab-series-t">{_html(str(entry.get("title") or ""))}</div>'
        f'<div class="ab-series-m">{" &middot; ".join(facts)}</div></div>'
        f"{pill}{buttons}</div>"
    )


def _series_want_bar(view: dict, wanted: frozenset | set) -> str:
    """'Want all 13 missing' - one click, every missing entry onto the wishlist - and where
    the list came from."""
    missing = view["missing"]
    open_ = [m for m in missing if m.get("asin") not in wanted]
    owned, total = view["have"], view["total"]
    source = f"You own {owned} of {total} &#183; {_series_source(view)}"
    if not missing or not watcher_mod.configured():
        action = ""
    elif not open_:
        action = f'<span class="ab-series-pill ab-series-wanted">All {len(missing)} on your wishlist</span>'
    else:
        n = len(open_)
        label = f"Want all {n} missing" if n == len(missing) else f"Want the other {n} missing"
        action = (
            f'<button class="btn primary" data-series="{_attr(view["slug"])}" '
            f'title="Put every missing book in this series on your wishlist. Nothing is downloaded." '
            f'data-on-click="abSeriesWantAll(this)">{label}</button>'
        )
    return f'<div class="ab-series-bar"><span>{source}</span><span class="ab-spacer"></span>{action}</div>'


def _series_panel(view: dict, wanted: frozenset | set = frozenset()) -> str:
    """'Missing from Jack Reacher — 13 books', with the hidden not-numbered entries below."""
    coming = view.get("coming") or []
    if not view["known"] or not (view["missing"] or view["marked"] or coming):
        return ""
    slug = _attr(view["slug"])
    name = _html(view["name"])
    missing = len(view["missing"])
    if missing:
        head = f"Missing from {name} &mdash; {missing} {_plural(missing, 'book', 'books')}"
    else:
        head = f"Nothing missing from {name}"
    rows = _series_want_bar(view, wanted) + "".join(
        _series_row(m, str(int(m["n"])), wanted=wanted) for m in view["missing"]
    )

    if coming:
        rows += "<h4>Coming soon</h4>" + "".join(
            _series_row(m, f'#{int(m["n"])}', coming=True) for m in coming
        )

    kpis = []
    if missing:
        avg = f" &middot; {view['avg_hours']:.1f} hrs avg" if view.get("avg_hours") else ""
        kpis.append(f"<div><b>{missing}</b><span>missing{avg}</span></div>")
    if view["unnumbered"]:
        u = view["unnumbered"]
        kpis.append(f"<div><b>{u}</b><span>{_plural(u, 'novella', 'novellas')}, unnumbered &middot; hidden</span></div>")
    if view["between"]:
        b = len(view["between"])
        labels = ", ".join("#" + _html(s) for s in view["between"])
        kpis.append(
            f"<div><b>{b}</b><span>between-the-numbers {_plural(b, 'entry', 'entries')} "
            f"({labels}) &middot; hidden</span></div>"
        )
    if view["other"]:
        o = view["other"]
        kpis.append(f"<div><b>{o}</b><span>{_plural(o, 'box set', 'box sets')} and collections &middot; hidden</span></div>")
    kpi_html = f'<div class="ab-series-kpi">{"".join(kpis)}</div>' if kpis else ""

    extras_html = ""
    if view["extras"]:
        k = len(view["extras"])
        extra_rows = "".join(
            _series_row(e, "#" + _html(e["sequence"]) if e.get("sequence") else "&mdash;", actions=False)
            for e in view["extras"]
        )
        extras_html = (
            f'<details class="ab-series-extra"><summary>Show the {k} not-numbered '
            f"{_plural(k, 'entry', 'entries')}</summary>{extra_rows}</details>"
        )

    marks_html = ""
    if view["marked"]:
        items = "".join(
            f'<span data-asin="{_attr(m["asin"])}">#{int(m["n"])} {_html(m.get("title") or "")} '
            '<button title="Put this book back on your missing list." '
            'data-on-click="abSeriesMark(this,false)">Undo</button></span>'
            for m in view["marked"]
        )
        marks_html = f'<div class="ab-series-marks"><span>You said you have:</span>{items}</div>'

    return (
        f'<section class="ab-series-panel" id="ab-series-missing-{slug}" aria-label="Missing from {_attr(view["name"])}">'
        f"<h3>{head}</h3>{rows}{kpi_html}{extras_html}{marks_html}</section>"
    )


def series_hook_html(view: dict | None) -> str:
    """The detail panel's "See what you're missing" block (mockup 3b) for a book in a shelf series."""
    if not view:
        return ""
    name = _html(view["name"])
    missing = len(view["missing"])
    uncertain = len(view.get("uncertain") or [])
    complete = view["known"] and not missing and not uncertain
    if view["known"]:
        head = f"{name} &mdash; you're {view['have']} of {view['total']}"
        if missing:
            nxt = view["next_gap"] or {}
            first = f"#{int(nxt.get('n') or 0)} {_html(nxt.get('title') or '')}"
            sub = (
                f"{missing} books missing from this series, starting with {first}"
                if missing > 1
                else f"1 book missing from this series: {first}"
            )
        elif uncertain:
            need = _plural(uncertain, "slot needs", "slots need")
            sub = f"No book is certainly missing; {uncertain} {need} an edition check"
        elif view.get("coming"):
            sub = f'{len(view["coming"])} coming soon'
        else:
            sub = "You have every numbered book in this series &mdash; nothing to chase"
    else:
        head = f"{name} &mdash; you have {view['owned']}"
        sub = SERIES_UNKNOWN_WHY.get(
            view.get("source"), SERIES_UNKNOWN_WHY[series_mod.SOURCE_PENDING]
        )
    owned_tiles = [t for t in view["tiles"] if t["kind"] not in ("gap", "uncertain", "coming")][:8]
    gap_tiles = [t for t in view["tiles"] if t["kind"] in ("gap", "uncertain", "coming")][:5]
    tiles = owned_tiles + gap_tiles
    strip = (
        '<div class="ab-series-strip">' + "".join(_series_tile(t) for t in tiles) + "</div>" if tiles else ""
    )
    label = "See the series" if complete else "See what you're missing"
    return (
        '<div class="ab-series-hook">'
        f'<div class="ab-series-hooktxt"><div class="ab-series-hookname">{head}</div>'
        f'<div class="ab-series-hooksub">{sub}</div></div>'
        f"{strip}"
        f'<a class="btn primary" href="/series#{_attr(view["slug"])}">{label}</a>'
        "</div>"
    )


def render_series(state) -> str:
    """The Series page: the shelf of series cards, then what's missing from each."""
    # Capture the revision before reading the shelf, so a refresh during render also triggers an update.
    rev = _page_revision(state)
    counts = state.counts()
    rc = rail_counts(state, counts)
    shelf = _series_shelf(state)
    views = shelf["series"]
    if views:
        want_help = (
            "<b>Add to wishlist</b> puts a missing book on your wishlist "
            "(<b>Want all missing</b> does the whole list in one click); nothing is downloaded. "
            if watcher_mod.configured() else ""
        )
        intro = (
            '<p class="ab-series-intro">Every series your books belong to that Audible lists '
            "with two or more books, checked against the Audible series order. " + want_help +
            "<b>I have this</b> marks a book you own without a rip, so it stops counting as "
            "missing. Series totals come from the Audible catalog.</p>"
        )
        try:
            wanted = frozenset(state.wishlist_asins())
        except Exception:  # noqa: BLE001 - the wishlist must never blank the Series page
            logging.getLogger("audiobind").debug("series page: wishlist ASINs unreadable", exc_info=True)
            wanted = frozenset()
        cards = "".join(_series_card(v) for v in views)
        panels = "".join(_series_panel(v, wanted) for v in views)
        body = f'{intro}<section class="ab-series-shelf" aria-label="Your series">{cards}</section>{panels}'
    else:
        body = (
            '<div class="ab-series-empty">No series on your shelf yet. Once one of your books belongs '
            "to a series Audible lists with two or more books, it shows up here &mdash; with what you have and "
            "what you're missing.</div>"
        )
    return SERIES_PAGE.format(
        **_rail_view_marks(None),
        signout=signout_html(state),
        styles_href=STYLES_HREF,
        nav_src=NAV_SRC,
        page_src=SERIES_PAGE_SRC,
        version=__version__,
        rail_total=sum(counts.values()),
        rail_attention_count=rc["attention"],
        rail_attention_alert=_alert_class(rc["attention"]),
        series_item=_series_rail_item(shelf["missing_total"], active=True),
        discover_item=_discover_rail_item(state),
        library=_breakable_path(CONFIG.host_library or str(CONFIG.library_root)),
        library_attr=_attr(CONFIG.host_library or str(CONFIG.library_root)),
        output=_breakable_path(CONFIG.host_output or str(CONFIG.output_root)),
        output_attr=_attr(CONFIG.host_output or str(CONFIG.output_root)),
        body=body,
        series_rev=_attr(rev),
    )


# ---------------------------------------------------------------------------- Discover
# Search the catalog, suggestions from what you own, the wishlist. A "Add to wishlist"
# click is the only thing that ever adds a wishlist row. f-strings only for anything that
# carries a catalog title; numeric character references in new markup.

DISCOVER_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Audiobind &#183; {page_title}</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="apple-touch-icon" href="/favicon.svg">
<meta name="theme-color" content="#5e6ad2">
<link rel="stylesheet" href="{styles_href}">
<script src="{nav_src}" defer></script>
<script src="{page_src}" defer></script></head><body>
<aside class="ab-rail">
  <div class="ab-rail-brand"><a href="/?status=all" title="Back to the library">Audiobind</a></div>
  <div class="ab-rail-label">Workspace</div>
  <nav class="ab-rail-section" aria-label="Main">
    <a class="ab-rail-item{lib_active}" href="/?status=all"{lib_current}>
      <span class="ab-glyph">&#8962;</span> Library
      <span class="ab-count">{rail_total}</span></a>
    <a class="ab-rail-item{rail_attention_alert}{att_active}" href="/?status=attention"{att_current}>
      <span class="ab-glyph">&#9888;</span> Needs your review
      <span class="ab-count">{rail_attention_count}</span></a>
    {series_item}
    {discover_item}
    <a class="ab-rail-item" href="/settings">
      <span class="ab-glyph">&#9881;</span> Settings
      </a>
  </nav>
  <div class="ab-rail-spacer"></div>
  <div class="ab-rail-foot">
    <b>library</b> <span title="{library_attr}">{library}</span><br>
    <b>output</b> &#8594; <span title="{output_attr}">{output}</span>{signout}
    <div>Version v{version}</div>
  </div>
</aside>
<div class="ab-scrim" hidden data-on-click="abNav(false)"></div>
<main class="ab-main">
  <header class="ab-topbar">
    <button class="ab-navbtn btn" type="button" aria-label="Open navigation" aria-controls="ab-rail"
            aria-expanded="false" data-on-click="abNav(true)">
      <span class="ab-navbars" aria-hidden="true"></span></button>
    <h1>{page_title}</h1>
    <div class="ab-right">{top_right}</div>
  </header>
  <div class="ab-disc-wrap">
{disc_body}
  </div>
</main>
<div id="ab-toast" role="status" aria-live="polite"></div>
</body></html>"""

DISCOVER_SCRIPT = """
function abToast(text) {
  const el = document.getElementById('ab-toast');
  if (!el) return;
  el.textContent = text;
  el.classList.add('on');
  clearTimeout(abToast.t);
  abToast.t = setTimeout(() => el.classList.remove('on'), 5000);
}
function abCoverFail(img) {
  // A new book's cover is downloaded in the background on its first request, so that request 404s
  // (covers.on_disk). Ask again a few times, widening the gap, instead of hiding the image at once.
  const tried = Number(img.dataset.covTry || 0);
  if (tried < 6 && img.isConnected) {
    img.dataset.covTry = String(tried + 1);
    if (!img.dataset.covSrc) img.dataset.covSrc = img.getAttribute('src') || '';
    const base = img.dataset.covSrc;
    setTimeout(function () {
      if (!img.isConnected || !base) return;
      img.setAttribute('src', base + (base.indexOf('?') >= 0 ? '&' : '?') + 'r=' + (tried + 1));
    }, [600, 1200, 2000, 3000, 4000, 6000][tried] || 6000);
    return;
  }
  img.classList.add('ab-gone');
}
function abPost(url, body) {
  return fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)})
    .then(r => {
      if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
      return r.json().then(res => ({ok: r.ok, res: res}));
    });
}
// ---- the top bar's Download wishlist button: one watcher cycle now, the same POST Settings makes
function abCycle(btn) {
  if (!btn) return;
  const was = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'Starting\\u2026';
  abPost('/api/watcher', {action: 'run'})
    .then(out => {
      if (!out.ok) {
        abToast(out.res.error || 'that did not work');
        btn.textContent = was; btn.disabled = false;
        return;
      }
      if (out.res.busy) abToast('Checking your wishlist\\u2026');
      abCycleStatus(btn, out.res);
    })
    .catch(err => {
      if (String(err && err.message) === 'signed out') return;
      abToast('could not start a cycle - Audiobind did not answer');
      btn.textContent = was; btn.disabled = false;
    });
}
function abCycleStatus(btn, status) {
  if (status.busy) {
    btn.textContent = 'Checking\\u2026';
    setTimeout(() => abCyclePoll(btn), 1500);
    return;
  }
  delete btn.dataset.cycleRunning;
  btn.textContent = 'Download wishlist';
  const wishlist = document.getElementById('ab-watch-bar');
  btn.disabled = !!wishlist || !status.enabled || !!status.paused;
  abRailWanted(Object.values(status.counts || {}).reduce((total, count) => total + count, 0));
  const message = status.cycle_message || 'Cycle ended. See Watcher settings for its last result.';
  abToast(message);
  if (wishlist) abCycleRefresh(message);
}
function abCyclePoll(btn) {
  fetch('/api/watcher', {cache: 'no-store'}).then(r => {
    if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
    if (!r.ok) throw new Error('status unavailable');
    return r.json();
  }).then(status => {
    if (typeof status.busy !== 'boolean') throw new Error('status unavailable');
    abCycleStatus(btn, status);
  }).catch(err => {
    if (String(err && err.message) === 'signed out') return;
    btn.textContent = 'Status unavailable\\u2026';
    abToast('Could not check the wishlist cycle. Waiting for Audiobind to answer.');
    setTimeout(() => abCyclePoll(btn), 6000);
  });
}
function abCycleRefresh(message) {
  // The server already renders the current status, note and actions for each wishlist row.
  // Keep the outcome through that refresh, and wait if the operator is editing a row.
  if (abPlaceLocked() || document.querySelector('.ab-wl-edit, .ab-wl-acts button:disabled')) {
    setTimeout(() => abCycleRefresh(message), 1000);
    return;
  }
  try { sessionStorage.setItem('abFlash', message); } catch (e) {}
  abKeepPlace();
  location.reload();
}
document.addEventListener('DOMContentLoaded', () => {
  const btn = document.getElementById('ab-toprun');
  if (btn && btn.dataset.cycleRunning) abCyclePoll(btn);
});
function abRailWanted(count) {
  const el = document.getElementById('ab-rail-wanted');
  if (el && typeof count === 'number') { el.textContent = count; el.hidden = count < 1; }
}
// The same book listed on the page behind the book window: its Add to wishlist becomes the marker too, so the
// list never says "add" about a book the window just added. Cosmetic: a page without rows does nothing.
function abWantRows(asin, except) {
  try {
    document.querySelectorAll('.ab-disc-row[data-asin]').forEach(other => {
      if (other === except || other.dataset.asin !== asin) return;
      const old = other.querySelector('button');
      if (!old) return;
      const pill = document.createElement('span');
      pill.className = 'ab-disc-pill ab-disc-want';
      pill.textContent = 'On your wishlist';
      old.replaceWith(pill);
    });
  } catch (e) { /* the list is only a mirror */ }
}
// Add to wishlist: one click, one wishlist row - nothing is downloaded
function abWant(btn, origin) {
  const row = btn.closest('[data-asin]');
  if (!row) return;
  const label = btn.textContent;
  // the spoken name carries the book's title; it must not outlive the visible words it describes
  const spoken = btn.getAttribute('aria-label');
  const speak = () => { if (spoken) btn.setAttribute('aria-label', spoken); };
  btn.removeAttribute('aria-label');
  btn.disabled = true;
  btn.textContent = 'adding\\u2026';
  return abPost('/api/wishlist', {asin: row.dataset.asin, origin: origin})
    .then(out => {
      if (!out.ok) {
        abToast(out.res.error || 'that did not work');
        btn.disabled = false;
        btn.textContent = label;
        speak();
        return;
      }
      btn.textContent = 'On your wishlist';
      btn.classList.remove('primary');
      abRailWanted(out.res.count);
      abWantRows(row.dataset.asin, row);
      abToast(out.res.added ? 'Added to your wishlist' : 'Already on your wishlist');
    })
    .catch(() => {
      abToast(AB_DOWN);
      btn.disabled = false;
      btn.textContent = label;
      speak();
    });
}
// Add all missing: every book of one series bucket the page drew as missing, in one click. The server
// re-checks each ASIN against its own records; nothing is downloaded.
function abWantAll(btn) {
  const box = btn.closest('.ab-disc-series');
  const asins = (btn.dataset.asins || '').split(',').filter(Boolean);
  if (!box || !asins.length) return;
  btn.disabled = true;
  btn.textContent = 'adding\\u2026';
  const failed = text => { btn.disabled = false; btn.textContent = text; };
  abPost('/api/discover/want-series', {asins: asins})
    .then(out => {
      if (!out.ok) {
        failed('Not added: ' + (out.res.error || 'that did not work') + ' - try again');
        return;
      }
      const added = out.res.added || [];
      const on = new Set(added.concat(out.res.already || []));
      box.querySelectorAll('[data-asin]').forEach(row => {
        if (!on.has(row.dataset.asin)) return;
        const old = row.querySelector('button');
        if (!old) return;
        const pill = document.createElement('span');
        pill.className = 'ab-disc-pill ab-disc-want';
        pill.textContent = 'On your wishlist';
        old.replaceWith(pill);
      });
      btn.removeAttribute('aria-label');
      btn.textContent = added.length ? 'Added ' + added.length + ' to your wishlist' : 'Nothing to add';
      abRailWanted(out.res.count);
    })
    .catch(() => failed('Not added: Audiobind could not be reached - try again'));
}
// A book the watcher has already handed to qBittorrent: what removing or re-queuing it does to the torrent
function abWishlistInFlight(row) {
  return row.dataset.status === 'downloading' || row.dataset.status === 'downloaded';
}
function abWishlistTitle(row) {
  const t = row.querySelector('.ab-disc-t');
  return ((t && t.textContent) || 'this book').trim();
}
// An in-app confirmation (the page's #ab-modal), because a native confirm() cannot start on the safe answer.
// Resolves true only for the confirm button; Cancel, Escape and the backdrop all resolve false. Focus starts
// on Cancel, Tab stays inside (NAV_SCRIPT), and focus goes back to the control that asked.
let abAskDone = null;
function abAsk(trigger, title, lines, confirmLabel, cancelLabel) {
  const modal = document.getElementById('ab-modal');
  if (!modal) return Promise.resolve(confirm(title + '\\n\\n' + lines.join('\\n\\n')));
  if (abAskDone) abAskDone(false);
  document.getElementById('ab-modal-title').textContent = title;
  const warning = document.getElementById('ab-modal-warning');
  warning.textContent = lines.join('\\n\\n');
  if (warning.style) warning.style.whiteSpace = 'pre-line';
  document.getElementById('ab-modal-confirm').textContent = confirmLabel;
  const cancel = document.getElementById('ab-modal-cancel');
  cancel.textContent = cancelLabel || 'Cancel';
  modal.hidden = false;
  if (typeof abInertSync === 'function') abInertSync();  // F12
  cancel.focus();
  return new Promise(resolve => {
    abAskDone = answer => {
      abAskDone = null;
      modal.hidden = true;
      if (typeof abInertSync === 'function') abInertSync();  // F12: before focus goes back
      resolve(answer);
      if (trigger && trigger.isConnected && trigger.focus) trigger.focus();
    };
  });
}
function abModalCancel() { if (abAskDone) abAskDone(false); }
function abModalConfirm() { if (abAskDone) abAskDone(true); }
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && abAskDone) { e.preventDefault(); abAskDone(false); }
});
// What removing this row would discard that adding the book again does not bring back: a search title
// the person typed, and the record of a failed search.
function abWishlistLoses(row) {
  const lines = [];
  const custom = row.dataset.custom || '';
  if (custom) {
    lines.push('Its custom search title, \\u201c' + custom + '\\u201d, is discarded. ' +
               'Adding the book again searches for the catalog title.');
  }
  if (row.dataset.status === 'error' || row.dataset.status === 'not_found') {
    const pill = row.querySelector('.ab-disc-pill');
    const note = row.querySelector('.ab-wl-note');
    const what = ((pill && pill.textContent) || row.dataset.status).trim();
    const why = note && note.textContent.trim();
    const lost = why ? ' and its note (\\u201c' + why + '\\u201d)' : '';
    lines.push('It is marked ' + what + '. That status' + lost + ' are discarded.');
  }
  return lines;
}
// The heading, its counts and the empty state follow the rows, after every change that moves one: the page
// never says "5 wanted" about a list that is now 4 books of which 1 is an error, and never leaves a blank
// panel.
// ``focus`` sends focus somewhere real when the control that had it is gone: the heading, or the empty note.
const AB_WL_ORDER = ['wanted', 'downloading', 'downloaded', 'in_library', 'not_found', 'error'];
function abWishlistRefresh(focus) {
  const panel = document.querySelector('.ab-disc-panel[aria-label="Wishlist"]');
  if (!panel) return;
  const rows = [...panel.querySelectorAll('.ab-disc-row[data-status]')];
  if (!rows.length) {
    const head = panel.querySelector('h3');
    if (head) head.remove();
    let empty = panel.querySelector('.ab-disc-empty');
    if (!empty) {
      empty = document.createElement('div');
      empty.className = 'ab-disc-empty';
      empty.textContent = 'Your wishlist is empty.';
      panel.appendChild(empty);
    }
    empty.tabIndex = -1;
    if (focus) empty.focus();
    return;
  }
  const counts = {};
  rows.forEach(row => { counts[row.dataset.status] = (counts[row.dataset.status] || 0) + 1; });
  const parts = AB_WL_ORDER.filter(key => counts[key]).map(key => counts[key] + ' ' + key.replace('_', ' '));
  const total = panel.querySelector('.ab-wl-total');
  const why = panel.querySelector('.ab-disc-why');
  if (total) total.textContent = rows.length + (rows.length === 1 ? ' book' : ' books');
  if (why) why.textContent = parts.join(' \u00b7 ');
  const head = panel.querySelector('h3');
  if (focus && head) head.focus();
}
// a Retry / Re-queue / title save can remove the very button that had focus: keep it in the row
function abWishlistKeepFocus(row) {
  const next = row.querySelector('.ab-wl-acts button');
  if (next) next.focus();
}
function abUnwant(btn) {
  const row = btn.closest('[data-asin]');
  if (!row) return;
  const lines = abWishlistLoses(row);
  if (abWishlistInFlight(row)) {
    lines.push('The watcher already sent it to qBittorrent. ' +
      'Removing it here does not stop or delete the torrent, ' +
      'and Audiobind stops tracking it - it will not be marked In library when it lands.');
  }
  const asked = lines.length
    ? abAsk(btn, 'Remove \\u201c' + abWishlistTitle(row) + '\\u201d from your wishlist?', lines,
            'Remove from wishlist', 'Keep it')
    : Promise.resolve(true);
  asked.then(go => {
    if (!go) return;
    btn.disabled = true;
    return abPost('/api/wishlist/remove', {asin: row.dataset.asin})
      .then(out => {
        if (!out.ok) { abToast(out.res.error || 'that did not work'); btn.disabled = false; return; }
        row.remove();
        abRailWanted(out.res.count);
        abWishlistRefresh(true);
        abToast('Taken off your wishlist');
      });
  }).catch(() => { abToast(AB_DOWN); btn.disabled = false; });
}
function abRelease(btn) {
  const row = btn.closest('[data-asin]');
  const key = btn.dataset.key;
  const body = {asin: row.dataset.asin, tid: btn.dataset.tid, key};
  btn.disabled = true;
  abPost(key ? '/api/wishlist/unblock' : '/api/wishlist/reject', body)
    .then(out => {
      if (!out.ok) { abToast(out.res.error); btn.disabled = false; return; }
      const template = document.createElement('template');
      template.innerHTML = out.res.html;
      const next = template.content.firstElementChild;
      row.replaceWith(next);
      const details = next.querySelector('.ab-releases');
      if (details) {
        details.open = true;
        details.querySelector('summary').focus();
      } else { abWishlistKeepFocus(next); }
      abToast(key ? 'Release unblocked' : 'Release rejected for this book');
    })
    .catch(() => { btn.disabled = false; abToast('Refresh the wishlist to check this release.'); });
}
// Retry: a not-found / failed wishlist book goes back to wanted for the next watcher cycle
function abRetry(btn) {
  const row = btn.closest('[data-asin]');
  if (!row) return;
  btn.disabled = true;
  abPost('/api/wishlist/retry', {asin: row.dataset.asin})
    .then(out => {
      if (!out.ok) { abToast(out.res.error || 'that did not work'); btn.disabled = false; return; }
      const pill = row.querySelector('.ab-disc-pill');
      if (pill) { pill.textContent = 'WANTED'; pill.className = 'ab-disc-pill ab-wl-wanted'; pill.title = ''; }
      const note = row.querySelector('.ab-wl-note');
      if (note) { note.textContent = (out.res.item && out.res.item.note) || ''; note.classList.remove('ab-wl-bad'); }
      row.dataset.status = 'wanted';
      btn.remove();
      abWishlistRefresh(false);
      abWishlistKeepFocus(row);
      abToast('Back to wanted - the watcher searches for it in its next cycle');
    })
    .catch(() => { abToast(AB_DOWN); btn.disabled = false; });
}
// Re-queue: a book already handed to qBittorrent (or in the library) goes back to wanted. Confirms first:
// the existing torrent is not removed, so the watcher can send a second copy.
function abRequeue(btn) {
  const row = btn.closest('[data-asin]');
  if (!row) return;
  if (!confirm('Search again for \\u201c' + abWishlistTitle(row) + '\\u201d?\\n\\n' +
      'It is already ' + row.dataset.status.replace('_', ' ') + '. Re-queuing puts it back to wanted and the watcher ' +
      'searches the tracker again, which can send a second copy to qBittorrent. ' +
      'The existing torrent is not removed from qBittorrent.')) return;
  btn.disabled = true;
  abPost('/api/wishlist/requeue', {asin: row.dataset.asin})
    .then(out => {
      if (!out.ok) { abToast(out.res.error || 'that did not work'); btn.disabled = false; return; }
      const pill = row.querySelector('.ab-disc-pill');
      if (pill) { pill.textContent = 'WANTED'; pill.className = 'ab-disc-pill ab-wl-wanted'; pill.title = ''; }
      const note = row.querySelector('.ab-wl-note');
      if (note) { note.textContent = (out.res.item && out.res.item.note) || ''; note.classList.remove('ab-wl-bad'); }
      row.dataset.status = 'wanted';
      btn.remove();
      abWishlistRefresh(false);
      abWishlistKeepFocus(row);
      abToast('Back to wanted - the watcher searches for it in its next cycle');
    })
    .catch(() => { abToast(AB_DOWN); btn.disabled = false; });
}
// Edit title: the watcher searches this title for the row (blank = the catalog title again).
// P8: the limit and the blank-resets rule sit under the box all the time (a placeholder is gone once the box
// is filled, and the box starts filled); the box is described by them (aria-describedby) and by its error;
// a title over the limit is refused here, counted the way the server counts (characters, not UTF-16 units);
// and focus goes back to Edit title whether the editor closes by Save or by Cancel.
const AB_TITLE_MAX = 300;
function abEditTitle(btn) {
  const row = btn.closest('[data-asin]');
  if (!row) return;
  const open = row.querySelector('.ab-wl-edit');
  if (open) {
    const field = open.querySelector('input');
    if (field) field.focus();
    return;
  }
  const form = document.createElement('div');
  form.className = 'ab-wl-edit';
  const base = 'ab-wl-' + row.dataset.asin;
  const input = document.createElement('input');
  input.type = 'text';
  input.className = 'ab-in';
  input.id = base + '-title';
  input.value = row.dataset.search || '';
  input.placeholder = 'Title to search the tracker for';
  input.setAttribute('aria-label', 'Title to search the tracker for');
  const hint = document.createElement('div');
  hint.className = 'ab-hint ab-wl-hint';
  hint.id = base + '-hint';
  hint.textContent = 'Up to ' + AB_TITLE_MAX +
    ' characters. Leave it blank to search for the catalog title again.';
  const err = document.createElement('div');
  err.className = 'ab-wl-err';
  err.id = base + '-err';
  err.setAttribute('role', 'alert');
  err.hidden = true;
  input.setAttribute('aria-describedby', hint.id);
  const save = document.createElement('button');
  save.className = 'btn primary';
  save.textContent = 'Save';
  const cancel = document.createElement('button');
  cancel.className = 'btn';
  cancel.textContent = 'Cancel';
  form.append(input, save, cancel, hint, err);
  row.querySelector('.ab-disc-meta').appendChild(form);
  input.focus();
  input.select();
  const problem = text => {
    err.textContent = text;
    err.hidden = false;
    input.setAttribute('aria-invalid', 'true');
    input.setAttribute('aria-describedby', hint.id + ' ' + err.id);
  };
  const clear = () => {
    err.hidden = true;
    err.textContent = '';
    input.removeAttribute('aria-invalid');
    input.setAttribute('aria-describedby', hint.id);
  };
  const close = () => {
    form.remove();
    if (btn.isConnected) btn.focus();
  };
  cancel.onclick = close;
  input.oninput = () => { if (!err.hidden && Array.from(input.value).length <= AB_TITLE_MAX) clear(); };
  input.onkeydown = e => {
    if (e.key === 'Enter') save.click();
    else if (e.key === 'Escape') cancel.click();
  };
  save.onclick = () => {
    const length = Array.from(input.value).length;  // what the server counts: characters, not UTF-16 units
    if (length > AB_TITLE_MAX) {
      problem('That title is ' + length + ' characters and the limit is ' + AB_TITLE_MAX +
              '. Shorten it by ' + (length - AB_TITLE_MAX) + ' and save again.');
      input.focus();
      return;
    }
    clear();
    save.disabled = true;
    abPost('/api/wishlist/title', {asin: row.dataset.asin, title: input.value})
      .then(out => {
        if (!out.ok) {
          problem(out.res.error || 'That did not work. Try again.');
          save.disabled = false;
          input.focus();
          return;
        }
        const item = out.res.item || {};
        const meta = row.querySelector('.ab-disc-meta');
        let mark = row.querySelector('.ab-wl-search');
        const custom = item.search_title || '';
        if (custom) {
          if (!mark) {
            mark = document.createElement('div');
            mark.className = 'ab-wl-search';
            meta.querySelector('.ab-disc-t').after(mark);
          }
          mark.textContent = 'searching for “' + custom + '”';
        } else if (mark) {
          mark.remove();
        }
        row.dataset.search = custom;
        row.dataset.custom = custom;
        close();
        // only a row the server put back to wanted changes; one past searching keeps its status
        if (item.status !== 'wanted') {
          abToast('Saved - it is already ' + String(item.status || row.dataset.status).replace('_', ' ') +
                  ', so it is not searched again. Use Re-queue to search for it again.');
          return;
        }
        const pill = row.querySelector('.ab-disc-pill');
        if (pill) { pill.textContent = 'WANTED'; pill.className = 'ab-disc-pill ab-wl-wanted'; pill.title = ''; }
        const note = row.querySelector('.ab-wl-note');
        if (note) note.remove();
        const retry = row.querySelector('.ab-wl-retry');
        if (retry) retry.remove();
        row.dataset.status = 'wanted';
        abWishlistRefresh(false);
        abToast(custom ? 'Saved - the watcher searches for that title in its next cycle'
                       : 'Back to the catalog title - the watcher searches for it in its next cycle');
      })
      .catch(() => { problem(AB_DOWN); save.disabled = false; input.focus(); });
  };
}
// For you: the page shows the stored suggestions only. Opening it asks for a refresh, which
// the server runs only when nothing is stored or it is over a week old; Refresh always asks.
function abRecsLive(on) {
  const live = document.getElementById('ab-recs-live');
  const btn = document.getElementById('ab-recs-btn');
  if (live) live.hidden = !on;
  if (btn) btn.disabled = on;
}
// P8: a refusal or a dropped connection is a failed poll (an error body is not "finished refreshing"). It is
// asked again with a longer wait each time, and after three in a row the page says when it last heard back,
// with Retry; the first good answer clears that. One timer, so Retry never starts a second chain.
let abRecsFails = 0, abRecsOk = Date.now(), abRecsTimer = 0;
function abRecsPoll(before) {
  clearTimeout(abRecsTimer);
  fetch('/api/discover/recommendations').then(r => {
    if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
    if (r.ok === false) throw new Error('HTTP ' + r.status);
    return r.json();
  }).then(d => {
    abRecsFails = 0;
    abRecsOk = Date.now();
    abStaleClear();
    const now = d.fetched_at ? String(Math.round(d.fetched_at * 1000)) : '';
    if (!d.refreshing) {
      if (now !== before) { location.reload(); return; }
      abRecsLive(false);
      return;
    }
    abRecsTimer = setTimeout(() => abRecsPoll(before), 3000);
  }).catch(() => {
    abRecsFails += 1;
    if (abRecsFails >= AB_STALE_AFTER) abStaleShow('Suggestions', abRecsOk, () => abRecsPoll(before));
    abRecsTimer = setTimeout(() => abRecsPoll(before), Math.min(30000, 6000 * abRecsFails));
  });
}
function abRecsRefresh(force) {
  const box = document.getElementById('ab-recs');
  if (!box) return;
  const before = box.dataset.fetched || '';
  abPost('/api/discover/recommendations', {action: 'refresh', force: !!force})
    .then(out => {
      if (!out.ok) { abToast(out.res.error || 'that did not work'); return; }
      if (out.res.refreshing) { abRecsLive(true); abRecsPoll(before); }
      else if (force) abToast('Suggestions are up to date');
    })
    .catch(() => abToast(AB_DOWN));
}
document.addEventListener('DOMContentLoaded', () => {
  if (document.getElementById('ab-recs')) abRecsRefresh(false);
});
// ---- a book's window: a result's title or cover opens #ab-disc-book, filled from /api/discover/book.
// The page asks for nothing at load; a book is fetched only when it is opened, and a slow answer shows
// "Loading" in the window. Escape and Close shut it, focus goes in on open and back to the clicked
// element on close, and Tab stays inside while it is open.
let abBookSeq = 0;
let abBookBack = null;
function abBookSay(body, text, kind) {
  body.textContent = '';
  const line = document.createElement('p');
  line.className = kind;
  line.setAttribute('role', kind === 'ab-bkm-err' ? 'alert' : 'status');
  line.textContent = text;
  body.appendChild(line);
}
function abDiscBook(el) {
  const modal = document.getElementById('ab-disc-book');
  const body = document.getElementById('ab-disc-book-body');
  const row = el && el.closest ? el.closest('[data-asin]') : null;
  const asin = row ? row.dataset.asin : '';
  if (!modal || !body || !asin) return;
  const origin = el.dataset && el.dataset.origin === 'for_you' ? 'for_you' : 'search';
  abBookBack = (row.querySelector('.ab-disc-link') || el);
  const seq = ++abBookSeq;
  abBookSay(body, 'Loading\\u2026', 'ab-bkm-wait');
  modal.hidden = false;
  if (typeof abInertSync === 'function') abInertSync();  // F12
  const close = document.getElementById('ab-disc-book-close');
  if (close) close.focus();
  fetch('/api/discover/book?asin=' + encodeURIComponent(asin) + '&origin=' + origin)
    .then(r => {
      if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
      return r.json().then(res => ({ok: r.ok, res: res || {}}));
    })
    .then(out => {
      if (seq !== abBookSeq || modal.hidden) return;
      if (!out.ok || !out.res.html) {
        abBookSay(body, out.res.error || 'That book could not be shown.', 'ab-bkm-err');
        return;
      }
      body.innerHTML = out.res.html;
    })
    .catch(err => {
      if (seq !== abBookSeq || modal.hidden || String(err && err.message) === 'signed out') return;
      abBookSay(body, AB_DOWN, 'ab-bkm-err');
    });
}
function abDiscBookClose() {
  const modal = document.getElementById('ab-disc-book');
  if (!modal || modal.hidden) return;
  abBookSeq++;
  modal.hidden = true;
  if (typeof abInertSync === 'function') abInertSync();  // F12: before focus goes back
  const back = abBookBack;
  abBookBack = null;
  if (back && back.isConnected && back.focus) back.focus();
}
// a click on the dimmed area around the box (the dialog element itself), not on anything inside it
function abDiscBookBackdrop(ev) {
  if (ev && ev.target && ev.target.id === 'ab-disc-book') abDiscBookClose();
}
document.addEventListener('keydown', e => {
  const modal = document.getElementById('ab-disc-book');
  if (!modal || modal.hidden) return;
  if (e.key === 'Escape') { e.preventDefault(); abDiscBookClose(); return; }
  if (e.key !== 'Tab') return;
  const stops = [...modal.querySelectorAll('a[href], button:not([disabled])')];
  if (!stops.length) { e.preventDefault(); return; }
  const first = stops[0], last = stops[stops.length - 1];
  if (!modal.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
  else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
});
// ---- a search is a job (P7). The page is sent without results; the script asks /api/discover/job, which
// runs the search on a bounded worker (one already running for the same words is joined, not repeated) and
// polls it.
// The results already on the page stay (dimmed) while a new search runs; a failure or a timeout is said above
// them with a Retry, and never replaces them.
const AB_DISC_DEADLINE_MS = 60000;
let abDiscSeq = 0;
function abDiscSay(text, retry) {
  const line = document.getElementById('ab-disc-state');
  if (!line) return;
  line.textContent = text;
  if (retry) {
    const again = document.createElement('button');
    again.type = 'button';
    again.className = 'btn ab-disc-retry';
    again.textContent = 'Retry';
    again.onclick = retry;
    line.appendChild(document.createTextNode(' '));
    line.appendChild(again);
  }
}
function abDiscRun(title, author, narrator, retry, genre) {
  const live = document.getElementById('ab-disc-live');
  const results = document.getElementById('ab-disc-results');
  if (!live || !results) return;
  const seq = ++abDiscSeq;
  const current = () => seq === abDiscSeq;
  const route = live.dataset.job || '/api/discover/job';
  const started = Date.now();
  const stale = results.childNodes.length > 0;
  results.setAttribute('aria-busy', 'true');
  if (stale) results.classList.add('ab-disc-stale');
  abDiscSay('Searching the Audible catalog\u2026');
  const fail = text => {
    results.removeAttribute('aria-busy');
    results.classList.remove('ab-disc-stale');
    abDiscSay(text, () => abDiscRun(title, author, narrator, true, genre));
  };
  const ask = url => fetch(url).then(r => {
    if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
    return r.json().then(body => ({status: r.status, body: body}));
  });
  const step = (url, wait) => ask(url).then(out => {
    if (!current()) return;
    const job = out.body || {};
    if (job.state === 'running') {
      if (Date.now() - started > AB_DISC_DEADLINE_MS) {
        fail('The catalog is taking too long to answer.');
        return;
      }
      const next = route + '?id=' + encodeURIComponent(job.id);
      setTimeout(() => { if (current()) step(next, Math.min(wait * 1.5, 2000)); }, wait);
      return;
    }
    if (job.state === 'done') {
      results.innerHTML = job.html || '';
      results.removeAttribute('aria-busy');
      results.classList.remove('ab-disc-stale');
      abDiscSay('');
      return;
    }
    if (job.state === 'timeout') { fail('The catalog is taking too long to answer.'); return; }
    fail(job.error || 'That search did not work.');
  }).catch(() => {
    // on every poll, not only the first: a later one runs from a timer, outside the first request's chain
    if (current()) fail('Could not reach Audiobind.');
  });
  const query = genre ? new URLSearchParams({genre: genre})
    : new URLSearchParams({title: title || '', author: author || ''});
  if (!genre && narrator) query.set('narrator', narrator);
  if (retry) query.set('retry', '1');
  step(route + '?' + query.toString(), 400);
}
// ---- categories: the chip row. A chip is a catalogue browse run as a job, like a search. With no results
// area on the page yet (the For you landing) it is an ordinary page load of /discover?genre=<key>.
function abGenreMark(key) {
  document.querySelectorAll('.ab-disc-genre').forEach(chip => {
    const on = !!key && chip.dataset.genre === key;
    chip.classList.toggle('on', on);
    if (on) chip.setAttribute('aria-current', 'true'); else chip.removeAttribute('aria-current');
  });
}
function abGenre(key) {
  const url = '/discover?genre=' + encodeURIComponent(key);
  if (!document.getElementById('ab-disc-live')) { location.href = url; return; }
  abDiscFill('', '', '');
  abDiscPick('', '');
  if (location.pathname + location.search !== url) history.pushState({disc: 1}, '', url);
  abGenreMark(key);
  abDiscRun('', '', '', false, key);
}
// the three search boxes, and the From your library select (value "author:<name>" / "narrator:<name>")
function abDiscFill(title, author, narrator) {
  const form = document.querySelector('.ab-disc-form');
  if (!form) return;
  form.elements.title.value = title;
  form.elements.author.value = author;
  if (form.elements.narrator) form.elements.narrator.value = narrator;
}
function abDiscPick(author, narrator) {
  const pick = document.getElementById('ab-disc-person');
  if (!pick) return;
  const want = author ? 'author:' + author : narrator ? 'narrator:' + narrator : '';
  pick.value = Array.from(pick.options).some(o => o.value === want) ? want : '';
}
document.addEventListener('submit', ev => {
  const form = ev.target;
  if (!form || !form.classList || !form.classList.contains('ab-disc-form')) return;
  if (!document.getElementById('ab-disc-live')) return;  // no search on the page yet: an ordinary page load
  const title = form.elements.title.value.trim();
  const author = form.elements.author.value.trim();
  const narrator = form.elements.narrator ? form.elements.narrator.value.trim() : '';
  if (!title && !author && !narrator) return;
  ev.preventDefault();
  const link = new URLSearchParams({title: title, author: author, narrator: narrator}).toString();
  history.pushState({disc: 1}, '', '/discover?' + link);
  abGenreMark('');
  abDiscPick('', '');
  abDiscRun(title, author, narrator, false, '');
});
// From your library: one pick clears the boxes, fills its own and runs that person's browse at once. With no
// results area on the page yet (the For you landing) it is an ordinary page load of the same URL.
document.addEventListener('change', ev => {
  const pick = ev.target;
  if (!pick || pick.id !== 'ab-disc-person') return;
  const value = pick.value || '';
  const cut = value.indexOf(':');
  const kind = cut > 0 ? value.slice(0, cut) : '';
  const name = cut > 0 ? value.slice(cut + 1) : '';
  if (!name || (kind !== 'author' && kind !== 'narrator')) return;
  const url = '/discover?' + new URLSearchParams({[kind]: name}).toString();
  if (!document.getElementById('ab-disc-live')) { location.href = url; return; }
  abDiscFill('', kind === 'author' ? name : '', kind === 'narrator' ? name : '');
  history.pushState({disc: 1}, '', url);
  abGenreMark('');
  if (kind === 'author') abDiscRun('', name, '', false, '');
  else abDiscRun('', '', name, false, '');
});
window.addEventListener('popstate', () => {
  const live = document.getElementById('ab-disc-live');
  if (!live) return;
  const q = new URLSearchParams(location.search);
  const title = q.get('title') || '', author = q.get('author') || '', narrator = q.get('narrator') || '';
  const known = Array.from(document.querySelectorAll('.ab-disc-genre'))
    .some(chip => chip.dataset.genre === q.get('genre'));
  const genre = known && !title && !author && !narrator ? q.get('genre') : '';
  if (!title && !author && !narrator && !genre) { location.reload(); return; }
  abDiscFill(title, author, narrator);
  abDiscPick(title ? '' : author, title ? '' : narrator);
  abGenreMark(genre);
  abDiscRun(title, author, narrator, false, genre);
});
document.addEventListener('DOMContentLoaded', () => {
  const live = document.getElementById('ab-disc-live');
  if (!live) return;
  const narrator = live.dataset.narrator || '';
  const form = document.querySelector('.ab-disc-form');
  const box = form && form.elements.narrator;
  if (box && !box.value) box.value = narrator;
  abDiscRun(live.dataset.title || '', live.dataset.author || '', narrator, false, live.dataset.genre || '');
});
"""

def _discover_rail_item(state, active: str | bool = "") -> str:
    """The rail's Discover books tab, under Series, and (with the watcher configured) the Wishlist tab
    right below it. The count badge on Wishlist is the books still wanted/downloading."""
    if active is True:
        active = "discover"

    def link(key: str, href: str, glyph: str, label: str, badge: str = "") -> str:
        on = active == key
        classes = "ab-rail-item" + (" ab-active" if on else "")
        current = ' aria-current="page"' if on else ""
        return (
            f'<a class="{classes}" href="{href}"{current}>\n'
            f'      <span class="ab-glyph">{glyph}</span> {label}{badge}</a>'
        )

    out = link("discover", "/discover", "&#8981;", "Discover books")
    if watcher_mod.configured():  # a watcher-only surface: nothing consumes the wishlist without the watcher
        try:
            wanted = state.wishlist_count()
        except Exception:  # noqa: BLE001 - the rail must never blank a page
            logging.getLogger("audiobind").debug("rail: wishlist count unreadable", exc_info=True)
            wanted = 0
        hidden = "" if wanted else " hidden"
        badge = (
            f'\n      <span class="ab-count" id="ab-rail-wanted" title="books on your wishlist"{hidden}>{int(wanted)}</span>'
        )
        out += "\n    " + link("wishlist", "/wishlist", "&#9734;", "Wishlist", badge)
    return out


def _disc_names(names) -> str:
    return _html(", ".join(str(n) for n in (names or []) if n))


def _disc_upcoming_button(release: date) -> str:
    label = _release_label(release)
    return f'<button class="btn" disabled title="Not on sale until {label}">Coming soon</button>'


def _disc_genres(item: dict, limit: int = 2) -> list[str]:
    """The book's broadest genre names (the ladder is root first), at most ``limit``, each escaped."""
    out: list[str] = []
    for raw in item.get("genres") or []:
        name = str(raw or "").strip()
        if name and name not in out:
            out.append(name)
        if len(out) >= limit:
            break
    return out


def _disc_row(item: dict, origin: str, seq_label: str = "") -> str:
    """One catalog book: cover, title, who wrote and reads it, the facts, and what you can do."""
    asin = str(item.get("asin") or "")
    title = str(item.get("title") or "")
    badge = '<span class="ab-ko" title="A summary, review or study guide - not the book itself.">Knockoff</span>' if item.get("knockoff") else ""
    byline = []
    if item.get("authors"):
        byline.append("By " + _disc_names(item["authors"]))
    if item.get("narrators"):
        byline.append("Narrated by " + _disc_names(item["narrators"]))
    facts = []
    if _num(item.get("hours")) > 0:
        facts.append(f"{_num(item.get('hours')):.1f} hrs")
    if item.get("series"):
        seq = f" #{_html(str(item['sequence']))}" if item.get("sequence") else ""
        facts.append(_html(str(item["series"])) + seq)
    release = catalog.upcoming_release(item.get("release_date"))
    if release:
        facts.append(f"Releases {_release_label(release)}")
    elif item.get("year"):
        facts.append(_html(str(item["year"])))
    facts.append(f"ASIN {_html(asin)}")
    genres = _disc_genres(item)
    if genres:
        ladder = [str(g).strip() for g in (item.get("genres") or []) if str(g or "").strip()]
        facts.append(
            f'<span title="{_attr("Genres: " + ", ".join(ladder))}">'
            + " &#183; ".join(_html(g) for g in genres) + "</span>"
        )
    src = asin_cover_src(asin, THUMB_TILE)
    img = _cover_box(src, "ab-disc-cov", origin if asin else "")
    seq_html = f'<span class="ab-disc-seq">{seq_label}</span>' if seq_label else ""
    if item.get("in_library"):
        state_html = '<span class="ab-disc-pill ab-disc-have" title="A book in your library is this one (same ASIN, or same title and author).">In your library</span>'
    elif item.get("wishlisted") and watcher_mod.configured():
        state_html = '<span class="ab-disc-pill ab-disc-want">On your wishlist</span>'
    elif release and watcher_mod.configured():
        state_html = _disc_upcoming_button(release)
    elif watcher_mod.configured():
        state_html = (
            f'<button class="btn" '
            f'aria-label="Add to wishlist: {_attr(title)}" '
            f"data-on-click=\"abWant(this,'{origin}')\">Add to wishlist</button>"
        )
    else:
        state_html = ""
    sub = f'<div class="ab-disc-a">{" &#183; ".join(byline)}</div>' if byline else ""
    # the title opens the book's window (a link with no address of its own: the script answers the click)
    name = (
        f'<a class="ab-disc-link" href="#ab-disc-book" aria-haspopup="dialog" data-prevent-click '
        f'data-on-click="abDiscBook(this)" data-origin="{_attr(origin)}">{_html(title)}</a>'
        if asin else _html(title)
    )
    return (
        f'<div class="ab-disc-row" data-asin="{_attr(asin)}">{seq_html}{img}'
        f'<div class="ab-disc-meta"><div class="ab-disc-t" title="{_attr(title)}">{badge}{name}</div>'
        f'{sub}<div class="ab-disc-m">{" &#183; ".join(facts)}</div></div>'
        f"{state_html}</div>"
    )


#: where a book window's Add to wishlist is filed from: only the origins a Discover row itself uses
BOOK_ORIGINS = ("search", "for_you")


def _disc_book_panel(item: dict, origin: str = "search") -> str:
    """One catalog book as the Discover book window shows it: cover, title, who wrote and reads it, the
    facts, the description, and (not owned, not wanted, watcher configured) the same Add to wishlist a
    result row has. ``item`` is a catalog_seen record with the ``in_library`` / ``wishlisted`` /
    ``knockoff`` flags of ``discover.mark``.
    Every catalogue string goes through ``_html`` / ``_attr``; none is ever interpolated raw."""
    asin = str(item.get("asin") or "")
    title = str(item.get("title") or "")
    origin = origin if origin in BOOK_ORIGINS else "search"
    facts: list[tuple[str, str]] = []

    def fact(label: str, value_html: str) -> None:
        if value_html:
            facts.append((label, value_html))

    authors, narrators = item.get("authors") or [], item.get("narrators") or []
    fact("Author" if len(authors) == 1 else "Authors", _disc_names(authors))
    fact("Narrator" if len(narrators) == 1 else "Narrators", _disc_names(narrators))
    if item.get("series"):
        seq = f" #{_html(str(item['sequence']))}" if item.get("sequence") else ""
        fact("Series", _html(str(item["series"])) + seq)
    if _num(item.get("hours")) > 0:
        fact("Length", f"{_num(item.get('hours')):.1f} hours")
    release = catalog.upcoming_release(item.get("release_date"))
    if release:
        fact("Releases", _release_label(release))
    else:
        fact("Released", _html(str(item.get("year") or "")))
    fact("Publisher", _html(str(item.get("publisher") or "")))
    fact("Genres", _disc_names(item.get("genres")))
    fact("ASIN", _html(asin))
    rows = "".join(f"<dt>{label}</dt><dd>{value}</dd>" for label, value in facts)
    paragraphs = [line.strip() for line in str(item.get("summary") or "").splitlines() if line.strip()]
    summary = (
        "".join(f"<p>{_html(line)}</p>" for line in paragraphs)
        if paragraphs else '<p class="ab-bk-none">The catalog gave no description for this book.</p>'
    )
    badge = (
        '<span class="ab-ko" title="A summary, review or study guide - not the book itself.">Knockoff</span>'
        if item.get("knockoff") else ""
    )
    sub = f'<div class="ab-bk-sub">{_html(str(item["subtitle"]))}</div>' if item.get("subtitle") else ""
    if item.get("in_library"):
        action = '<span class="ab-disc-pill ab-disc-have">In your library</span>'
    elif item.get("wishlisted") and watcher_mod.configured():
        action = '<span class="ab-disc-pill ab-disc-want">On your wishlist</span>'
    elif release and watcher_mod.configured():
        action = _disc_upcoming_button(release)
    elif watcher_mod.configured():
        action = (
            f'<button class="btn primary" type="button" aria-label="Add to wishlist: {_attr(title)}" '
            f"data-on-click=\"abWant(this,'{origin}')\">Add to wishlist</button>"
        )
    else:
        action = ""
    src = asin_cover_src(asin, THUMB_PANEL)
    return (
        f'<div class="ab-bk" data-asin="{_attr(asin)}">'
        f'<div class="ab-bk-head">{_cover_box(src, "ab-bk-cov")}'
        f'<div class="ab-bk-top"><h3 class="ab-bk-title" id="ab-disc-book-title">'
        f'{badge}{_html(title)}</h3>{sub}'
        f'<div class="ab-bk-act">{action}</div></div></div>'
        f'<dl class="ab-bk-facts">{rows}</dl>'
        f'<div class="ab-bk-sum" aria-label="Description">{summary}</div></div>'
    )


def render_discover_book(state, asin: str, origin: str = "search") -> str | None:
    """The book window's panel for an ASIN a Discover page already showed (the ``catalog_seen`` record), or
    None when this server has not seen it. Nothing here asks the catalog."""
    asin = (asin or "").strip().upper()
    record = state.catalog_seen(asin) if discover_mod.valid_asin(asin) else None
    if not record or not str(record.get("title") or "").strip():
        return None
    row = discover_mod.mark(state, [{**record, "asin": asin}])[0]
    return _disc_book_panel(row, origin)


def _discover_book_modal() -> str:
    """The Discover book window: one empty dialog the page script fills from /api/discover/book when a
    result is opened. Hidden on load; the page makes no request for it until a book is clicked (P7)."""
    return (
        '<div class="ab-bkm" id="ab-disc-book" role="dialog" aria-modal="true" aria-label="Book details" '
        'aria-labelledby="ab-disc-book-title" tabindex="-1" data-on-click="abDiscBookBackdrop(event)" hidden>'
        '<div class="ab-bkm-box">'
        '<button class="btn ab-bkm-x" type="button" id="ab-disc-book-close" '
        'data-on-click="abDiscBookClose()">Close</button>'
        '<div id="ab-disc-book-body" aria-live="polite"></div>'
        "</div></div>"
    )


def _discover_genres(active: str = "") -> str:
    """The category chips (Sci-Fi, Fantasy, ...): buttons the page script runs as a catalogue browse. The
    active one is marked for assistive technology and for the stylesheet; labels are escaped."""
    chips = "".join(
        '<button type="button" class="ab-disc-genre{on}" data-genre="{key}"{current} '
        'data-on-click="abGenre(\'{key}\')">{label}</button>'.format(
            key=_attr(g["key"]), label=_html(g["label"]),
            on=" on" if g["key"] == active else "",
            current=' aria-current="true"' if g["key"] == active else "",
        )
        for g in discover_mod.GENRES
    )
    return f'<nav class="ab-disc-genres" aria-label="Browse by category">{chips}</nav>'


def _discover_people(people: dict | None, author: str = "", narrator: str = "") -> str:
    """From your library: one select of the library's authors and narrators (``discover.library_people``),
    each "Name (count)"; picking one runs that person's browse (the page script's change listener). The
    option naming the current author (or narrator) is selected. Nothing at all when the library names
    nobody."""
    people = people or {}
    groups = []
    for kind, label, current in (("author", "Authors", author), ("narrator", "Narrators", narrator)):
        entries = people.get(kind + "s") or []
        if not entries:
            continue
        wanted = current.casefold() if current else ""
        options = "".join(
            f'<option value="{_attr(kind + ":" + str(name))}"'
            f'{" selected" if wanted and str(name).casefold() == wanted else ""}>'
            f"{_html(str(name))} ({int(count)})</option>"
            for name, count in entries
        )
        groups.append(f'<optgroup label="{label}">{options}</optgroup>')
    if not groups:
        return ""
    return (
        '<div class="ab-disc-people"><label for="ab-disc-person">From your library</label>'
        '<select id="ab-disc-person" class="ab-disc-person">'
        '<option value="">Pick an author or narrator</option>' + "".join(groups) + "</select></div>"
    )


def _discover_search_body(result: dict, pending: bool = False, genre: str = "",
                          people: dict | None = None) -> str:
    """The Discover search page: intro, the From your library select, form, the category chips, and the
    results. ``pending`` (P7) draws the results area as a "Searching" placeholder the page script fills from
    the job endpoint, so the page never waits on the catalog; otherwise ``result`` is the finished search.
    ``genre`` is the selected category's key (a finished category result carries its own). ``people`` is
    ``discover.library_people`` (None: no select)."""
    genre = discover_mod.genre_key(genre or result.get("genre") or "")
    title, author = result.get("title") or "", result.get("author") or ""
    narrator = result.get("narrator") or ""
    if genre and pending:
        title = author = narrator = ""  # a category run is not a title search: the form stays empty
    if watcher_mod.configured():
        intro = (
            '<p class="ab-disc-intro">Search the Audible catalog by title, author or narrator. '
            "<b>Add to wishlist</b> puts a book on your wishlist, and <b>Add all missing</b> puts the rest "
            "of a series there in one click &#8212; nothing is downloaded by either, every download still "
            "waits on the watcher and its budgets, and books already in your library are marked.</p>"
        )
    else:
        intro = (
            '<p class="ab-disc-intro">Search the Audible catalog by title, author or narrator. '
            "Books already in your library are marked.</p>"
        )
    form = (
        '<form class="ab-disc-form" method="get" action="/discover" role="search">'
        f'<input class="ab-search" name="title" type="search" maxlength="200" autocomplete="off" '
        f'spellcheck="false" placeholder="Title or keywords" value="{_attr(title)}" aria-label="Title">'
        f'<input class="ab-search ab-disc-author" name="author" type="search" maxlength="200" '
        f'autocomplete="off" spellcheck="false" placeholder="Author (optional)" value="{_attr(author)}" '
        'aria-label="Author">'
        f'<input class="ab-search ab-disc-narrator" name="narrator" type="search" maxlength="200" '
        f'autocomplete="off" spellcheck="false" placeholder="Narrator (optional)" value="{_attr(narrator)}" '
        'aria-label="Narrator">'
        '<button class="primary" type="submit">Search</button></form>'
    )
    # the select marks the person only for a person browse (no title): a title search is not "picked"
    picker = _discover_people(people, "" if title else author, "" if title else narrator)
    chips = _discover_genres(genre)
    if not title and not author and not narrator and not genre:
        return intro + picker + form + chips
    if pending:
        return f"{intro}{picker}{form}{chips}{_discover_pending(title, author, genre, narrator)}"
    return f"{intro}{picker}{form}{chips}{_discover_results(result)}"


def _discover_pending(title: str, author: str, genre: str = "", narrator: str = "") -> str:
    """The results area of a search the page has not run yet: a status line, the query the script reads
    (title, author and narrator, or a category's ``data-genre``), and nothing that needs the catalogue
    (P7)."""
    entry = discover_mod.genre_entry(genre)
    if entry:
        title = author = narrator = ""
        note = (f"Browsing {_html(entry['label'])} needs JavaScript in this browser. "
                "Turn on JavaScript, then pick the category again.")
        extra = f' data-genre="{_attr(entry["key"])}"'
    else:
        note = "Searching the catalog needs JavaScript in this browser."
        extra = ""
    return (
        '<div class="ab-disc-live" id="ab-disc-live" '
        f'data-title="{_attr(title)}" data-author="{_attr(author)}" data-narrator="{_attr(narrator)}"{extra} '
        f'data-job="{DISCOVER_JOB_ROUTE}">'
        '<p class="ab-disc-state" id="ab-disc-state" role="status" aria-live="polite">'
        "Searching the Audible catalog&#8230;</p>"
        '<div id="ab-disc-results" aria-busy="true"></div>'
        f'<noscript><p class="ab-disc-empty">{note}</p></noscript>'
        "</div>"
    )


def _discover_results(result: dict) -> str:
    """The results of one finished search: the panel the page script puts in #ab-disc-results."""
    title, author = result.get("title") or "", result.get("author") or ""
    narrator = "" if result.get("genre") else result.get("narrator") or ""
    category = bool(discover_mod.genre_key(result.get("genre") or ""))
    person = not category and not title and bool(author or narrator)  # a person browse, oldest first

    def quoted(q: str) -> str:
        return f"&#8220;{_html(q)}&#8221;"

    if category:
        asked = _html(title)
    elif person:
        # 'by "A"', 'read by "N"', or 'by "A", read by "N"' (docs/discover-by-person.md, Copy)
        asked = ", ".join(([f"by {quoted(author)}"] if author else [])
                          + ([f"read by {quoted(narrator)}"] if narrator else []))
    else:
        asked = " by ".join(quoted(q) for q in (title, author) if q)
        if narrator:
            asked += f", read by {quoted(narrator)}"
    if not result.get("ok"):
        panel = f'<div class="ab-disc-empty ab-disc-err">{_html(result.get("error") or "")}</div>'
        return f'<section class="ab-disc-panel" aria-label="Search results">{panel}</section>'
    results = result.get("results") or []
    if not results:
        if category:
            body = (f'<h3>{asked}</h3><div class="ab-disc-empty">Nothing new in {asked} right now: what the '
                    "catalog listed is already in your library or on your wishlist, or is not in this "
                    "category.</div>")
        elif person:
            body = f'<div class="ab-disc-empty">Nothing in the Audible catalog for books {asked}.</div>'
        else:
            body = f'<div class="ab-disc-empty">Nothing in the Audible catalog for {asked}.</div>'
    else:
        owned = sum(1 for r in results if r.get("in_library"))
        why = f'<span class="ab-disc-why">{owned} already in your library</span>' if owned else ""
        n = len(results)
        buckets, rest = discover_mod.series_buckets(results)
        if not buckets:
            rows = "".join(_disc_row(r, "search") for r in results)
        else:
            rows = "".join(_disc_series_section(name, members) for name, members in buckets)
            if rest:
                rows += (
                    '<div class="ab-disc-series ab-disc-more">'
                    '<div class="ab-disc-shead"><h4>More results</h4></div>'
                    + "".join(_disc_row(r, "search") for r in rest) + "</div>"
                )
        if category:
            head = f"{asked}: {n} {_plural(n, 'book', 'books')}"
        elif person:
            try:
                total = int(result.get("total") or 0)
            except (TypeError, ValueError):
                total = 0
            # the note is for the 5-page cap only: when the filters shrink a complete walk, the list is
            # that person's whole set, not "the first N"
            cap = (f", first {n} of {total} catalog matches"
                   if total > discover_mod.PERSON_PAGES * discover_mod.SEARCH_LIMIT else "")
            head = (f"{n} {_plural(n, 'book', 'books')} {asked}"
                    f'<span class="ab-disc-why">oldest first{cap}</span>')
        else:
            head = f"{n} {_plural(n, 'result', 'results')} for {asked}"
        body = f"<h3>{head}{why}</h3>" + rows
    return f'<section class="ab-disc-panel" aria-label="Search results">{body}</section>'


def _disc_series_section(name: str, members: list[dict]) -> str:
    """One series bucket of a search: its name as the catalog gives it, how many you own, an
    "Add all K missing" button (watcher configured and K > 0), then its rows in reading order."""
    have = sum(1 for r in members if r.get("in_library"))
    missing = discover_mod.series_missing(members)
    button = ""
    if missing and watcher_mod.configured():
        k = len(missing)
        asins = ",".join(str(r.get("asin") or "") for r in missing)
        button = (
            f'<button class="btn" data-asins="{_attr(asins)}" '
            f'aria-label="Add all {k} missing from {_attr(name)} to your wishlist" '
            f'data-on-click="abWantAll(this)">Add all {k} missing to wishlist</button>'
        )
    head = (
        f'<div class="ab-disc-shead"><h4>{_html(name)}'
        f"<span>{have} of {len(members)} in your library</span></h4>{button}</div>"
    )
    return (
        f'<div class="ab-disc-series" data-series="{_attr(name)}">{head}'
        + "".join(_disc_row(r, "search") for r in members) + "</div>"
    )


RECS_SEED_WORDS = {
    "author": ("you own {n}", "you own 1"),
    "narrator": ("reads {n} of yours", "reads 1 of yours"),
    "genre": ("{n} of your books", "1 of your books"),
}


def _discover_recs_body(state) -> str:
    """For you: stored suggestions grouped by why they are suggested. Cache only."""
    recs = discover_mod.recommendations(state)
    fetched = recs.get("fetched_at")
    if watcher_mod.configured():
        intro = (
            '<p class="ab-disc-intro">Suggestions from what you already own: more by your top authors, '
            "books read by your top narrators, and your top genres. <b>Add to wishlist</b> puts one on your "
            "wishlist &#8212; nothing is ever added on its own, and books you own or already want "
            "are left out.</p>"
        )
    else:
        intro = (
            '<p class="ab-disc-intro">Suggestions from what you already own: more by your top authors, '
            "books read by your top narrators, and your top genres. Books you own are left out.</p>"
        )
    if fetched:
        n = int(recs.get("calls") or 0)
        status = (
            f"Updated <b>{_html(rel_age(fetched))}</b> &#183; {n} catalog "
            f"{_plural(n, 'request', 'requests')} (at most {discover_mod.MAX_CALLS} per refresh)"
        )
        if recs.get("last_error") or (recs.get("failed") and recs.get("failed") == n):
            status += ' &#183; <span class="warn">the last refresh could not reach the catalog</span>'
        elif recs.get("failed"):
            status += f' &#183; <span class="warn">{int(recs["failed"])} of them failed</span>'
        if recs.get("stale"):
            status += " &#183; over a week old"
    else:
        status = "No suggestions stored yet."
    stamp = str(int(round(float(fetched) * 1000))) if fetched else ""
    bar = (
        f'<div class="ab-disc-bar" id="ab-recs" data-fetched="{stamp}"><span>{status}</span>'
        '<span id="ab-recs-live" hidden><span class="ab-spin"></span> Asking the catalog&#8230;</span>'
        '<span class="ab-spacer"></span>'
        f'<button id="ab-recs-btn" title="Ask the catalog again (at most {discover_mod.MAX_CALLS} requests)." '
        'data-on-click="abRecsRefresh(true)">Refresh</button></div>'
    )
    if not fetched:
        empty = (
            "Building your suggestions from your library &#8212; this takes a few seconds."
            if recs.get("refreshing")
            else "Press <b>Refresh</b> to build suggestions from your library."
        )
        return f'{intro}{bar}<section class="ab-disc-panel"><div class="ab-disc-empty">{empty}</div></section>'
    signals = recs.get("signals") or {}
    if not any(signals.get(k) for k in ("authors", "narrators", "genres")):
        return (
            f'{intro}{bar}<section class="ab-disc-panel"><div class="ab-disc-empty">Your library has '
            "nothing to go on yet. Suggestions come from the authors, narrators and genres of the "
            "books Audiobind has matched.</div></section>"
        )
    panels = []
    for section in recs["sections"]:
        kind = section["kind"]
        groups = section.get("groups") or []
        head = f'<h3>{_html(section["title"])}</h3>'
        if not groups:
            if kind == "genre":
                note = (
                    "No genre data yet. Genres are read from the metadata.json Audiobind writes "
                    "beside each published book, so they show up once books are converted."
                )
            elif kind == "narrator":
                note = "No narrator data yet. Narrators are kept with each book's catalog match."
            else:
                note = "No author data yet."
            panels.append(f'<section class="ab-disc-panel">{head}<div class="ab-disc-empty">{note}</div></section>')
            continue
        parts = [head]
        many, one = RECS_SEED_WORDS[kind]
        for group in groups:
            owned = int(group.get("owned") or 0)
            words = one if owned == 1 else many.format(n=owned)
            parts.append(f'<h4>{_html(str(group.get("seed") or ""))}<span>{words}</span></h4>')
            items = group.get("items") or []
            if not group.get("ok"):
                parts.append('<div class="ab-disc-empty ab-disc-err">The catalog could not be reached for this one on the last refresh.</div>')
            elif not items:
                parts.append('<div class="ab-disc-empty">Nothing new &#8212; what the catalog lists is already yours or on your wishlist.</div>')
            else:
                parts.append("".join(_disc_row(i, "for_you") for i in items))
        panels.append(f'<section class="ab-disc-panel" aria-label="{_attr(section["title"])}">{"".join(parts)}</section>')
    return intro + bar + "".join(panels)


#: the wishlist state chips: (label, hover text)
WISHLIST_CHIPS = {
    "wanted": ("WANTED", "Waiting: the watcher searches for it in a coming cycle."),
    "downloading": ("DOWNLOADING", "Found on the tracker and handed to qBittorrent; it becomes In library once converted."),
    "downloaded": ("DOWNLOADED", "The torrent finished in qBittorrent; it becomes In library once the converted book lands."),
    "in_library": ("IN LIBRARY", "A converted book in your library is this one."),
    "not_found": ("NOT FOUND", "The tracker had no good match in several searches. Retry searches again."),
    "error": ("ERROR", "The download or the hand-off to qBittorrent failed - the note says why. "
                       "Retry searches again."),
}


def _until(timestamp, now: float | None = None) -> str:
    """"in 35m" / "in 2h" / "due now" (plain text); "" when unknown."""
    try:
        ts = float(timestamp or 0)
    except (TypeError, ValueError):
        return ""
    if ts <= 0:
        return ""
    seconds = ts - (time.time() if now is None else float(now))
    if seconds <= 60:
        return "due now"
    if seconds < 3600:
        return f"in {int(seconds // 60)}m"
    return f"in {int(seconds // 3600)}h {int(seconds % 3600 // 60)}m"


def _wedge_sentence(w: dict) -> str:
    """The wedge budget in one sentence (ledger only; shown only when a freeleech parameter is set)."""
    if not w.get("can_spend"):
        return "No freeleech parameter set, so no credits are ever spent."
    # 2026-12-25-ux-11: the cap is a rolling 24 hours, not a midnight reset; say what can be spent once
    # the reserve is kept, when the window next frees a credit, or that the reserve leaves none at all
    spent = int(w.get("spent_day") or 0)
    per_day, reserve = int(w.get("per_day") or 0), int(w.get("reserve") or 0)
    text = f"Freeleech credits: {spent} spent in the last 24 hours (a rolling window, not a midnight reset)"
    if not per_day:
        return text + (", no daily cap, so no reserve is kept." if reserve else ", no daily cap.")
    if w.get("reserve_blocks"):
        return text + (f"; the reserve of {reserve} takes the whole cap of {per_day}, so none is ever "
                       "spent - lower the reserve or raise the daily cap in Watcher settings.")
    if w.get("spendable") is None:  # a status without the rolling-window facts
        text += f", {int(w.get('left') or 0)} left of the {per_day} allowed"
        return text + (f", {reserve} kept in reserve." if reserve else ".")
    spendable = int(w["spendable"])
    text += f", {spendable} of {per_day} can be spent now"
    if reserve:
        text += f" ({reserve} kept in reserve)"
    if not spendable and w.get("next_at"):
        at = float(w["next_at"])
        text += f"; next credit {_until(at)} ({time.strftime('%H:%M', time.localtime(at))})"
    return text + "."


def _watcher_cycle_message(last: dict) -> str:
    if not last.get("at"):
        return ""
    if last.get("error"):
        title = f"Wishlist check stopped: {last['error']}"
    elif last.get("watcher_dry_run"):
        title = "Wishlist preview complete"
    else:
        title = "Wishlist check complete"
    if "searched" not in last:
        return title.rstrip(".") + "."
    parts = [f"{int(last.get('searched') or 0)} searched",
             f"{int(last.get('sent') or 0)} sent to download client",
             f"{int(last.get('not_found') or 0)} not found"]
    for key, label in (("refused", "refused by the tracker"), ("errors", "errors"),
                       ("would_send", "would be sent (preview)"), ("adopted", "adopted"),
                       ("would_adopt", "would be adopted (preview)"),
                       ("skipped_budget", "skipped for credit budget"),
                       ("downloaded", "finished downloading"), ("resolved", "now in library")):
        if last.get(key):
            parts.append(f"{int(last[key])} {label}")
    if last.get("held"):
        parts.append("held by the download limit")
    if last.get("held_unsatisfied"):
        parts.append("held by the unsatisfied snatch limit")
    return title.rstrip(".") + ". " + ", ".join(parts) + "."


def _watcher_bar(status: dict) -> str:
    """One line above the wishlist: is anything going to look for these books?"""
    link = '<span class="ab-spacer"></span><a href="/settings?tab=watcher#watcher">Watcher settings</a>'
    if not status["configured"]:
        text = (f"The watcher is <b>off</b> ({_html(status.get('reason') or 'not configured')}): "
                "nothing here is searched for or downloaded.")
    elif not status["enabled"]:
        if status.get("download_client", "qbittorrent") == "qbittorrent" and not status["qbit_url"]:
            text = ('Add the <a href="/settings?tab=watcher#ab-qbit-address">qBittorrent address</a> '
                    'and save it to turn on the watcher.')
        else:
            text = f'<span class="warn">The watcher is disabled: {_html(status["reason"])}.</span>'
    elif status.get("egress_guard") == "blocked":
        text = ('<span class="warn">The watcher is <b>stopped</b>: this connection is not the one you allowed '
                f'({_html(status.get("egress_reason") or "")}). Nothing is searched for.</span>')
    elif status.get("egress_guard") == "unknown" and status.get("egress_checked_at"):
        text = ('<span class="warn">The watcher is <b>stopped</b>: it cannot confirm this connection is the VPN, '
                "so it will not contact the tracker.</span>")
    elif status["paused"]:
        text = "The watcher is <b>paused</b>: nothing is searched for until you resume it."
    else:
        bits = [f"The watcher checks up to <b>{int(status['max_per_cycle'])}</b> wanted "
                f"{_plural(int(status['max_per_cycle']), 'book', 'books')} every "
                f"<b>{int(status['interval_min'])} min</b>"]
        if status["busy"]:
            bits.append("a cycle is running now")
        elif status.get("next_cycle_at"):
            bits.append(f"next cycle {_html(_until(status['next_cycle_at']))}")
        last = (status.get("last_cycle") or {}).get("at")
        if last:
            bits.append(f"last cycle {_html(rel_age(last))}")
        bits.append(_html(_wedge_sentence(status.get("wedges") or {})))
        if status["watcher_dry_run"]:
            bits.append('<span class="warn">Tracker download preview is on. Nothing is downloaded.</span>')
        text = " &#183; ".join(bits)
    if not status.get("busy") and (message := _watcher_cycle_message(status.get("last_cycle") or {})):
        text += "<br>" + _html(message)
    return f'<div class="ab-disc-bar" id="ab-watch-bar"><span>{text}</span>{link}</div>'


def _release_html(state, asin):
    candidates = state.wishlist_candidates(asin)
    blocks = state.blocked_releases(asin)
    if not candidates and not blocks:
        return ""
    shown = set()
    lines = []

    def add(name, size, status, tid, key):
        action = "Unblock" if key else "Reject"
        lines.append(
            f'<li>{_html(name)} · {_html(size or "size unknown")} · {_html(status)} '
            f'<button type="button" data-key="{_attr(key)}" data-tid="{_attr(tid)}" '
            f'aria-label="{action} {_attr(name)}" data-on-click="abRelease(this)">{action}</button></li>'
        )

    for item in candidates:
        tid = str(item["tid"])
        key = next((b["release_key"] for b in blocks if b["tracker_tid"] == tid or
                    (b["torrent_hash"] and b["torrent_hash"] == item.get("torrent_hash"))), "")
        shown.add(key)
        status = item.get("verdict", "seen")
        if status == "blocked":
            status = "seen"
        add(item.get("name") or "#" + tid, item.get("size"), "rejected" if key else status, tid, key)
    for block in blocks:
        key = block["release_key"]
        if key not in shown:
            add(block["release_name"] or key, "", "rejected", block["tracker_tid"], key)
    heading = "Releases seen" if candidates else "Rejected releases"
    return f'<details class="ab-releases"><summary>{heading}</summary><ul>{"".join(lines)}</ul></details>'


def _wishlist_row_html(row: dict, state=None) -> str:
    releases = _release_html(state, row["asin"]) if state else ""
    origins = {"search": "from Search", "for_you": "from For you", "series": "from Series", "api": "from the API"}
    asin = row["asin"]
    status = row.get("status") or "wanted"
    facts = []
    source = row.get("hours_source") or "unknown"
    if row.get("hours"):
        facts.append(f"{_num(row['hours']):.1f} hrs (runtime: {_html(source)})")
    else:
        facts.append("runtime: unknown")
    if row.get("series"):
        seq = f" #{_html(row['sequence'])}" if row.get("sequence") else ""
        facts.append(_html(row["series"]) + seq)
    facts.append(f"ASIN {_html(asin)}")
    facts.append(_html(f"added {rel_age(row['added_at'])} {origins.get(row.get('origin') or '', '')}".strip()))
    checked = rel_age(row.get("checked_at"))
    facts.append(_html(f"checked {checked}" if checked else "never checked"))
    src = asin_cover_src(asin, THUMB_TILE)
    by = f'<div class="ab-disc-a">By {_disc_names(row["authors"])}</div>' if row.get("authors") else ""
    note = ""
    if row.get("note"):
        # 2026-12-27-core-10: the download's book failed to convert - its reason, and a link to the
        # book, whose window runs it again (no scan ever retries a failed book by itself)
        failed = (status == "downloaded" and bool(row.get("note_unit"))
                  and str(row["note"]).split("\n", 1)[0] == watcher_mod.FAILED_NOTE)
        bad = " ab-wl-bad" if status in ("error", "not_found") or failed else ""
        # AB-WISHLIST-HELD: a note may carry a second line (the unit's own note under its state)
        lines = "<br>".join(_html(line) for line in str(row["note"]).split("\n"))
        if failed:
            href = "/?book=" + quote(str(row["note_unit"]), safe="")
            lines += (f'<br><a class="ab-wl-open" href="{_attr(href)}" title="Open the book: Check match '
                      f'or Convert there runs it again.">Open the book to try again</a>')
        note = f'<div class="ab-wl-note{bad}">{lines}</div>'
    label, hover = WISHLIST_CHIPS.get(status, (status.upper(), ""))
    retry = (
        '<button title="Put this book back to wanted: the watcher searches for it again in its next cycle." '
        f'class="ab-wl-retry" aria-label="Retry: {_attr(row["title"])}" '
        f'data-on-click="abRetry(this)">Retry</button>'
        if status in ("not_found", "error") else ""
    )
    requeue = (
        '<button title="Search for this book again. It is already past searching, so the torrent in qBittorrent '
        'is not removed and the watcher can send a second copy." '
        f'class="ab-wl-requeue" aria-label="Re-queue: {_attr(row["title"])}" '
        f'data-on-click="abRequeue(this)">Re-queue</button>'
        if status in WISHLIST_REQUEUEABLE else ""
    )
    custom = row.get("search_title") or ""
    searching =f'<div class="ab-wl-search">searching for &#8220;{_html(custom)}&#8221;</div>' if custom else ""
    edit = (
        '<button title="Change the title the watcher searches the tracker for (the title shown here stays)." '
        f'aria-label="Edit title: {_attr(row["title"])}" data-on-click="abEditTitle(this)">Edit '
        f'title</button>'
        if status != "in_library" else ""
    )
    return (
        f'<div class="ab-disc-row" data-asin="{_attr(asin)}" data-status="{_attr(status)}" '
        f'data-search="{_attr(custom or row["title"])}" data-custom="{_attr(custom)}">'
        f'{_cover_box(src, "ab-disc-cov")}'
        f'<div class="ab-disc-meta"><div class="ab-disc-t" title="{_attr(row["title"])}">{_html(row["title"])}</div>'
        f'{searching}{by}<div class="ab-disc-m">{" &#183; ".join(facts)}</div>{note}{releases}</div>'
        f'<span class="ab-disc-pill ab-wl-{_attr(status)}" title="{_attr(hover)}">{_html(label)}</span>'
        f'<span class="ab-wl-acts">{retry}{requeue}{edit}'
        f'<button title="Take this book off your wishlist." aria-label="Remove from wishlist: {_attr(row["title"])}" '
        'data-on-click="abUnwant(this)">Remove</button></span></div>'
    )


#: the wishlist page's confirmation dialog (DISCOVER_SCRIPT's abAsk). It lives in the wishlist body, not the
#: shared Discover shell: the Series and wizard pages use that shell with scripts that have no abAsk.
WISHLIST_CONFIRM_DIALOG = (
    '<div id="ab-modal" class="ab-modal" hidden>'
    '<div class="ab-modal-backdrop" data-on-click="abModalCancel()"></div>'
    '<div class="ab-modal-dialog" role="dialog" aria-modal="true" aria-labelledby="ab-modal-title" '
    'aria-describedby="ab-modal-warning"><h3 id="ab-modal-title"></h3><p id="ab-modal-warning"></p>'
    '<div class="ab-modal-actions"><button class="btn danger" id="ab-modal-confirm" '
    'data-on-click="abModalConfirm()"></button>'
    '<button class="btn" id="ab-modal-cancel" data-on-click="abModalCancel()">Cancel</button>'
    '</div></div></div>'
)


def _discover_wishlist_body(state) -> str:
    rows = state.wishlist_all()
    status = watcher_mod.WATCHER.status(state)
    if status["enabled"]:
        how = ("The watcher searches for <b>wanted</b> books and hands a good match to qBittorrent; "
               "a book turns <b>In library</b> once it is converted. ")
    else:
        how = "This list is the hand-off point: nothing here is searched for or downloaded while the watcher is off. "
    intro = (
        f'<p class="ab-disc-intro">The books you asked for with <b>Add to wishlist</b>. {how}'
        "<b>Retry</b> searches again for a book that was not found or failed; "
        "<b>Re-queue</b> searches again for one already sent to qBittorrent; "
        "<b>Remove</b> takes a book off.</p>"
    )
    bar = _watcher_bar(status)
    if not rows:
        return (intro + bar + '<section class="ab-disc-panel"><div class="ab-disc-empty">'
                "Your wishlist is empty.</div></section>")
    n = len(rows)
    counts = state.wishlist_status_counts()
    breakdown = " &#183; ".join(
        f"{counts[key]} {WISHLIST_CHIPS[key][0].lower()}" for key in WISHLIST_CHIPS if counts.get(key)
    )
    # the heading names the list and its size; "wanted" is one status among the others, not the whole list.
    # abWishlistRefresh (DISCOVER_SCRIPT) rewrites .ab-wl-total and .ab-disc-why after every change.
    return intro + bar + (
        '<section class="ab-disc-panel" aria-label="Wishlist"><h3 id="ab-wl-head" tabindex="-1">Wishlist'
        f'<span class="ab-wl-total">{n} {_plural(n, "book", "books")}</span>'
        f'<span class="ab-disc-why">{breakdown}</span></h3>'
        + "".join(_wishlist_row_html(r, state) for r in rows) + "</section>" + WISHLIST_CONFIRM_DIALOG
    )


#: the session hint when Tracker URL is on myanonamouse.net: where that site gives you the value. Only
#: "Preferences > Security" and the toggle's name are used - both are already in docs/ip-updater.md
MAM_SESSION_HINT = (
    "On MyAnonamouse: Preferences \u2192 Security \u2192 create a session for the address the tracker will see "
    "(the VPN egress address if the tracker is reached through a VPN), tick "
    "'Allow session to set dynamic seedbox IP', and paste the long value MAM gives you. "
    "The browser cookies mbsc and uid are not the session value. The saved value stays hidden.")

#: under the qBittorrent category field (Settings and the template say the same)
ONE_FOLDER_THREE_NAMES = (
    "One folder, three names. Example: host folder /mnt/user/downloads/audiobooks \u2192 Audiobind's watch "
    "folder (Audiobind calls it /watch) \u2192 in qBittorrent, the category's save path is whatever "
    "qBittorrent's own Docker page maps that host folder to (often /downloads/audiobooks or /data/audiobooks). "
    "Never type the watch folder path into qBittorrent.")

#: what the proxy and the IP checks do not cover (ONB-16), and where the two container-only settings
#: live on Unraid (ONB-17): said the same on the Watcher tab, the Advanced tab, the template and the docs
VPN_SCOPE_NOTE = ("The proxy and the IP checks cover Audiobind's own visits to the tracker (searches and .torrent "
                  "files). The download itself is qBittorrent's; route qBittorrent through your VPN separately.")
UNRAID_CONTAINER_ONLY_PATH = ("On Unraid: Docker tab \u2192 Audiobind \u2192 Edit \u2192 Show more settings \u2192 "
                              "'Tracker proxy' / 'Home IP (guard)' \u2192 Apply (restarts the container).")

#: the one rule for the qBittorrent address (template, Settings and docs say the same)
QBIT_URL_HINT = ("The address you open qBittorrent's WebUI with, e.g. http://192.168.1.10:8080. Only if Audiobind "
                 "shares a VPN container's network with qBittorrent: http://127.0.0.1:<its port>.")

#: hints for the watcher's connection settings (Settings > Watcher > Where it looks)
WATCH_FIELD_HINTS = {
    "tracker_url": "The site's address, e.g. https://tracker.example - no path; the paths are below.",
    "tracker_session": ("The value of the site's session cookie, copied from your browser while you are signed in. "
                        "It is never shown again once saved."),
    "tracker_cookie_name": "The name of that session cookie, e.g. session_id.",
    "tracker_search_path": "Where the site answers searches, e.g. /search.json.",
    "tracker_search_body": ('The search request as a JSON object. {{title}} and {{author}} are filled in for each '
                            'book, e.g. {"q": "{{title}} {{author}}"}.'),
    "tracker_search_method": "How the search is sent. Most sites take POST.",
    "tracker_search_encoding": "How a POST search is encoded: json, or form for a classic web form.",
    "tracker_search_category": ("Optional. The tracker's own value for the search request, filled in for {{category}} "
                                "- not one of Audiobind's tiers; every tracker defines its own (often a number). A "
                                "preset file can supply the list as a dropdown. Empty = {{category}} is left out of "
                                "the request."),
    "tracker_download_path": "Where the site hands out .torrent files, e.g. /download.php.",
    "tracker_download_param": "The download link's torrent id parameter. Usually tid.",
    "tracker_freeleech_param": ("Optional. The parameter that spends a freeleech credit on a download. Empty = "
                                "Audiobind never spends one."),
    "tracker_user_agent": "Optional. Empty = audiobind/<version>; none = send no User-Agent at all.",
    "qbit_url": QBIT_URL_HINT,
    "qbit_user": "The qBittorrent WebUI login.",
    "qbit_pass": "The qBittorrent WebUI password. It is never shown again once saved.",
    "qbit_category": "The category new torrents get. " + ONE_FOLDER_THREE_NAMES,
    "watch_max_incomplete": "Add nothing while this many torrents in that category are still downloading. 0 = off.",
    "download_client": ("The program the watcher hands torrents to. qBittorrent unless you choose another; only the "
                        "chosen client's settings below are used."),
    "deluge_url": "Your Deluge web UI, e.g. http://deluge:8112. Its Label plugin must be enabled.",
    "deluge_pass": "The Deluge web UI password. It is never shown again once saved.",
    "transmission_url": ("Your Transmission RPC, e.g. http://transmission:9091/transmission/rpc (a bare "
                         "http://host:9091 gets that path added). Transmission 3.0 or newer."),
    "transmission_user": "Optional. Only when Transmission asks for a login.",
    "transmission_pass": "Optional. It is never shown again once saved.",
    "rtorrent_url": ("scgi://rtorrent:5000 for rTorrent's SCGI port, or http://rutorrent/RPC2 for an XML-RPC "
                     "mount behind a web server. SCGI has no password: keep that port off any network you do not trust."),
    "rtorrent_user": "Optional. Only for an http(s) /RPC2 mount that asks for a login.",
    "rtorrent_pass": "Optional. It is never shown again once saved.",
    "hardcover_token": ("From hardcover.app > Settings > Hardcover API (with or without the leading "
                        "\"Bearer\"). It is never shown again once saved. Set in the container as HARDCOVER_TOKEN."),
}


def _source_mark(key: str) -> str:
    """Where a watcher setting's value comes from: this page (with a way back) or the container."""
    if is_custom(SETTING_MAP[key]):
        return (
            '<span class="ab-src ab-src-here">set here</span>'
            f'<button type="button" class="ab-src-reset" data-on-click="abResetSetting(\'{key}\')" '
            'title="Forget the value saved here and use the container\'s again">Reset to container value</button>'
        )
    return '<span class="ab-src">from the container</span>'


def _watch_wrap(key: str, label: str, hint: str, control: str, secret: bool = False) -> str:
    hint_html = f'<div class="ab-setting-hint">{_html(hint)}</div>' if hint else ""
    return (
        f'<div class="ab-setting" data-setting="{key}" data-reload{" data-secret" if secret else ""}>'
        f'<span class="ab-setting-label">{_html(label)}{_source_mark(key)}</span>'
        f"{hint_html}{control}</div>"
    )


def _watch_text(key: str, label: str, placeholder: str = "", area: bool = False, hint: str | None = None) -> str:
    value = _attr(str(setting_effective(key) or ""))
    # these are URLs, paths, parameter names and logins: a phone keyboard must not capitalise the
    # first letter, and the address boxes get the URL keyboard. (type stays text: scgi:// and
    # relative paths are valid here and the form never validates natively.)
    kb = ' autocapitalize="none"' + (' inputmode="url"' if key.endswith("_url") else "")
    field_id = ' id="ab-qbit-address"' if key == "qbit_url" else ""
    if area:
        control = (f'<textarea class="ab-in" rows="3" data-initial="{value}" placeholder="{_attr(placeholder)}" '
                   f'autocomplete="off" spellcheck="false" autocapitalize="none">{value}</textarea>')
    else:
        control = (f'<input type="text" class="ab-in"{field_id} value="{value}" data-initial="{value}" '
                   f'placeholder="{_attr(placeholder)}" autocomplete="off" spellcheck="false"{kb}>')
    if hint is None:
        hint = EXPECTED_EGRESS_HINT if key == "expected_egress" else WATCH_FIELD_HINTS.get(key, "")
    return _watch_wrap(key, label, hint, control)


def _watch_secret(key: str, label: str) -> str:
    """A secret: an empty password box, a placeholder that says whether one is set, and Clear.
    The stored value is never written into the page - not as a value, an attribute or a title."""
    is_set = bool(setting_effective(key))
    placeholder = "set - leave blank to keep it" if is_set else "not set"
    control = (f'<input type="password" class="ab-in" value="" data-initial="" placeholder="{placeholder}" '
               'autocomplete="new-password" spellcheck="false">')
    if is_set:
        control += '<label class="ab-src ab-src-clear"><input type="checkbox" data-clear> Clear</label>'
    hint = WATCH_FIELD_HINTS.get(key, "")
    if key == "tracker_session" and ipupdate_mod.is_mam(str(setting_effective("tracker_url") or "")):
        hint = MAM_SESSION_HINT
    if key == "tracker_session":
        # AB-AUTH-2: tests what is typed (or, left blank, what is saved) - one search, nothing is saved
        control += (
            '<div class="ab-acct-row"><button class="btn" type="button" id="ab-test-session" '
            'data-on-click="abTestSession()">Test</button>'
            '<span class="ab-fb" id="ab-test-session-fb" role="status"></span></div>')
    return _watch_wrap(key, label, hint, control, secret=True)


def _watch_select(key: str, label: str, hint: str, titlecase: bool = False) -> str:
    options = setting_choices(key)
    value = str(setting_effective(key))
    selected = next((o for o in options if str(o).upper() == value.upper()), options[0])
    opt_html = "".join(
        f'<option value="{_attr(o)}"{" selected" if o == selected else ""}>{_html(o.title() if titlecase else o)}</option>'
        for o in options
    )
    return _watch_wrap(key, label, hint, f'<select class="ab-in" data-initial="{_attr(selected)}">{opt_html}</select>')


CATEGORY_NONE = "None (leave {{category}} out)"
CATEGORY_DROPDOWN_HINT = ("The tracker's own category for the search request, from your preset file. The value saved "
                          "is the number or text in brackets. None = {{category}} is left out of the request.")


def _watch_category(label: str = "Search category") -> str:
    """The search category: a dropdown when the preset file supplies the tracker's own list, else a text field.
    The option value is the bare key; a saved value that is not in the list stays, as its own option."""
    preset, _why = preset_mod.load()
    categories = preset.categories if preset is not None else {}
    if not categories:
        return _watch_text("tracker_search_category", label)
    value = str(setting_effective("tracker_search_category") or "").strip()
    options = [("", CATEGORY_NONE)] + [(k, f"{n} ({k})") for k, n in categories.items()]
    if value and value not in categories:
        options.append((value, f"{value} (not in the preset list)"))
    opt_html = "".join(
        f'<option value="{_attr(k)}"{" selected" if k == value else ""}>{_html(text)}</option>' for k, text in options
    )
    control = f'<select class="ab-in" data-initial="{_attr(value)}">{opt_html}</select>'
    return _watch_wrap("tracker_search_category", label, CATEGORY_DROPDOWN_HINT, control)


def _watch_number(key: str, label: str, value: int, suffix: str, hint: str = "") -> str:
    lo, hi = setting_bounds(key)
    control = (
        '<div class="ab-range-wrap">'
        f'<input type="number" class="ab-in" min="{lo}" max="{hi}" value="{value}" step="1" data-initial="{value}">'
        f"{_unit_span(suffix, value)}</div>"
    )
    return _watch_wrap(key, label, hint, control)


def _preset_box() -> str:
    """Settings > Watcher > Where it looks: "Fill the tracker fields from preset file" - only when the file is
    there. A good file: its own label, the fields it will fill, which of them replace something, one button.
    A bad file: a plain error and no button. The file is read here only to draw this box."""
    preset, why = preset_mod.load()
    path = _html(str(preset_mod.path_of()))
    if preset is None:
        if not why:
            return ""
        return ('<div class="ab-hintbox ab-watch-warn" id="ab-preset-error" role="alert"><b>Tracker preset file.</b> '
                f"{_html(why)} Nothing was changed. Fix <code>{path}</code>, or remove it.</div>")
    plan = preset_mod.plan(preset, setting_effective)

    def names(keys) -> str:
        return ", ".join(_html(preset_mod.label_of(k)) for k in keys)

    parts = [f'<div class="ab-acct-who" id="ab-preset"><b>Tracker preset: {_html(preset.label)}</b> '
             f"(from <code>{path}</code>). "]
    if not preset.values:
        # a category list and nothing to fill: name it, say what it does, offer no button that would fill nothing
        return "".join(parts) + ("It lists the tracker's search categories, so Search category below is a dropdown. "
                                 "It has no fields to fill, and nothing is saved from it.</div>")
    if plan["fill"]:
        parts.append(f"It will fill: {names(plan['fill'])}. ")
    if plan["replace"]:
        parts.append(f"It will replace what is set now in: <b>{names(plan['replace'])}</b> (you are asked first). ")
    if plan["same"]:
        parts.append(f"Already the same: {names(plan['same'])}. ")
    parts.append("Your session cookie value is never in a preset: you still paste that yourself. "
                 "Nothing is saved until you press the button.</div>")
    if not plan["fill"] and not plan["replace"]:
        return "".join(parts)
    return (
        "".join(parts)
        + '<div class="ab-acct-row"><button class="btn" type="button" id="ab-preset-fill" '
          'data-on-click="abPreset(false)">'
        "Fill the tracker fields from preset file</button>"
        '<span class="ab-fb" id="ab-preset-fb" role="status"></span></div>'
        '<div class="ab-hintbox" id="ab-preset-confirm" role="alert" hidden><span id="ab-preset-confirm-text"></span> '
        '<button class="btn" type="button" id="ab-preset-yes" data-on-click="abPreset(true)">Replace '
        'them</button> '
        '<button class="btn" type="button" id="ab-preset-no" '
        'data-on-click="abPresetCancel()">Cancel</button></div>'
    )


def _watch_tracker_fields() -> str:
    """Settings > Watcher > 1 Tracker: the preset box, then where and how the tracker is searched and where
    it hands out .torrent files."""
    return (
        _preset_box()
        + _watch_text("tracker_url", "Tracker URL", "https://tracker.example")
        + _watch_text("tracker_search_path", "Search path", "/search.json")
        + _watch_text("tracker_search_body", "Search request body", '{"q": "{{title}} {{author}}"}', area=True)
        + _watch_select("tracker_search_method", "Search method", WATCH_FIELD_HINTS["tracker_search_method"])
        + _watch_select("tracker_search_encoding", "Search encoding", WATCH_FIELD_HINTS["tracker_search_encoding"])
        + _watch_category("Search category")
        + _watch_text("tracker_download_path", "Download path", "/download.php")
        + _watch_text("tracker_download_param", "Download parameter", "tid")
        + _watch_text("tracker_freeleech_param", "Freeleech parameter")
        + _watch_text("tracker_user_agent", "User-Agent", "audiobind/<version>")
    )


#: Settings > Watcher > 2 Session: why the cookie should be a session made for Audiobind
OWN_SESSION_STEPS = (
    "On the tracker's website, give Audiobind its own session, created for the address the tracker sees "
    "from Audiobind (Check IP, under Optional, shows it) "
    '<span class="ab-ov-why">&mdash; a tracker session is often tied to the address it was created for, and '
    "Audiobind may reach the tracker from another address than your browser (a VPN or a proxy).</span>",
    "Paste the cookie's name and value below, then press Test "
    '<span class="ab-ov-why">&mdash; one search, nothing is saved, so you learn now whether the tracker '
    "accepts it.</span>",
)


def _watch_session_fields() -> str:
    """Settings > Watcher > 2 Session: the steps, the cookie name, the cookie value (with its Test)."""
    return (
        _tile_steps(*OWN_SESSION_STEPS)
        + _watch_text("tracker_cookie_name", "Session cookie name", "session_id")
        + _watch_secret("tracker_session", "Session cookie value")
    )


def _container_only_note() -> str:
    """Settings > Watcher > Optional: the two tracker settings that cannot be saved here."""
    return (
        '<div class="ab-acct-title">Set in the container only</div>'
        '<div class="ab-acct-who" id="ab-watch-container-only">A value saved on this tab wins over the '
        "container's; Reset to container value goes back to it. Two settings stay container-only: "
        "<code>TRACKER_PROXY</code> and <code>TRACKER_HOME_IP</code>. "
        f"{_html(UNRAID_CONTAINER_ONLY_PATH)} {_html(VPN_SCOPE_NOTE)}</div>"
    )


def _download_client_fields() -> str:
    """Settings > Watcher > Download client: which client, its connection, one Test connection. Every
    client's fields are in the form (so each setting is there exactly once); the ones of the clients
    not chosen are hidden, and the select shows them as it changes."""
    kind = watcher_mod.client_kind()
    options = "".join(
        f'<option value="{_attr(key)}"{" selected" if key == kind else ""}>{_html(label)}</option>'
        for key, label in DOWNLOAD_CLIENTS.items()
    )
    select = _watch_wrap(
        "download_client", "Download client", WATCH_FIELD_HINTS["download_client"],
        f'<select class="ab-in" data-initial="{_attr(kind)}" '
        f'data-on-change="abDownloadClient(this.value)">{options}</select>')

    def group(name: str, body: str) -> str:
        return f'<div class="ab-dc" data-client="{name}"{"" if name == kind else " hidden"}>{body}</div>'

    return (
        '<div class="ab-acct-title">Download client</div>'
        + select
        + group("qbittorrent",
                _watch_text("qbit_url", "qBittorrent URL", "http://192.168.1.10:8080")
                + _watch_text("qbit_user", "qBittorrent user")
                + _watch_secret("qbit_pass", "qBittorrent password"))
        + group("deluge",
                _watch_text("deluge_url", "Deluge URL", "http://deluge:8112")
                + _watch_secret("deluge_pass", "Deluge password"))
        + group("transmission",
                _watch_text("transmission_url", "Transmission URL", "http://transmission:9091/transmission/rpc")
                + _watch_text("transmission_user", "Transmission user")
                + _watch_secret("transmission_pass", "Transmission password"))
        + group("rtorrent",
                _watch_text("rtorrent_url", "rTorrent URL", "scgi://rtorrent:5000")
                + _watch_text("rtorrent_user", "rTorrent user")
                + _watch_secret("rtorrent_pass", "rTorrent password"))
        + (_watch_text("qbit_category", "qBittorrent category", "audiobooks") if kind == "qbittorrent" else
           _watch_text("qbit_category", f"{DOWNLOAD_CLIENTS[kind]} label", "audiobooks", hint=(
               "The label new torrents get (rTorrent: custom1, which ruTorrent shows as the label). Have the "
               "client move or save that label's downloads into Audiobind's watch folder. Set in the container "
               "as QBIT_CATEGORY, whichever client is chosen.")))
        + '<p class="ab-setting-hint" id="ab-dc-test-saves">This tile\'s changes are saved even if the test '
        "fails; changes on other tiles and tabs are not. The download client test only reads connection "
        "details and adds nothing.</p>"
        + '<div class="ab-acct-row">'
        '<button class="btn" type="button" id="ab-dc-test" data-on-click="abWatchTest(\'qbit\', '
        '\'ab-dc-test-fb\')">'
        "Save and test</button>"
        '<span class="ab-fb" id="ab-dc-test-fb" role="status"></span></div>'
        '<div class="ab-test-detail" id="ab-dc-test-fb-detail" hidden></div>'
    )


def _watch_schedule_fields() -> str:
    """Settings > Watcher > How often it looks: pacing and the account-protection budgets."""
    fields = (
        '<div class="ab-acct-title">How often it looks</div>'
        + _watch_number("watch_interval", "Check the wishlist every", watch_interval_min(), "minutes")
        + _watch_number("watch_per_cycle", "Books per cycle", watch_max_per_cycle(), "books")
        + _watch_number("watch_max_incomplete", "Downloads in progress allowed", watch_max_incomplete(), "torrents",
                        WATCH_FIELD_HINTS["watch_max_incomplete"])
    )
    for key, label, value, suffix in (
        ("wedge_per_cycle", "Freeleech credits per cycle", wedge_per_cycle(), "credits"),
        ("wedge_per_day", "Freeleech credits per day", wedge_per_day(), "credits"),
        ("wedge_reserve", "Freeleech credits kept in reserve", wedge_reserve(), "credits"),
        ("watch_max_unsatisfied", "Unsatisfied snatches allowed", watch_max_unsatisfied(), "torrents"),
    ):
        fields += _watch_number(key, label, value, suffix, WEDGE_HINTS[key])
    return fields


def _watch_test_and_save() -> str:
    """Settings > Watcher > 1 Tracker: test the tracker with one search. (The download client's test is the
    Download client tile's own Save and test, ab-dc-test.)"""
    return (
        '<div class="ab-acct-title">Test the tracker</div>'
        '<div class="ab-acct-who" id="ab-watch-test-saves">This tile\'s changes, and the session cookie name '
        "and value from the Session tile (the search sends them), are saved even if the test fails; changes "
        "on other tiles and tabs are not. The tracker test searches once for the title below.</div>"
        + _watch_wrap_plain(
            "Search the tracker for",
            f'<input type="text" class="ab-in" id="ab-watch-test-query" maxlength="{watcher_mod.MAX_TEST_QUERY}" '
            f'value="{_attr(watcher_mod.DEFAULT_TEST_QUERY)}" autocomplete="off" spellcheck="false" '
            'aria-label="Title to search the tracker for">')
        + '<div class="ab-acct-row">'
        '<button class="btn" type="button" id="ab-watch-test-tracker" '
        'data-on-click="abWatchTest(\'tracker\')">Save and test tracker</button>'
        '<span class="ab-fb" id="ab-watch-test-fb" role="status"></span></div>'
        '<div class="ab-test-detail" id="ab-watch-test-fb-detail" hidden></div>'
    )


def _watch_wrap_plain(label: str, control: str) -> str:
    """A labelled control that is not a saved setting (no data-setting: the Save button never reads it)."""
    return f'<div class="ab-setting"><span class="ab-setting-label">{_html(label)}</span>{control}</div>'


def _egress_pin_field() -> str:
    """Settings > Watcher: the allowed-IP pin, beside the Guard row that refers to it."""
    return _watch_text("expected_egress", "Only reach the tracker from one IP", "e.g. 198.51.100.7") + _check_ip_block()


CHECK_IP_NOTE = (
    "Which address would the tracker see from here, right now? Works with the guard off or armed. It asks an "
    "address-lookup service (through the tracker proxy, if you set one) and never contacts the tracker. A tracker "
    "that ties your session to an address needs the session created for exactly this address.")


def _check_ip_block() -> str:
    """Settings > Watcher: the Check IP button, the address in a box that can be copied, and the guard's verdict."""
    return (
        '<div class="ab-setting ab-checkip">'
        f'<div class="ab-setting-hint">{_html(CHECK_IP_NOTE)}</div>'
        '<div class="ab-acct-row"><button class="btn" type="button" id="ab-checkip" '
        'data-on-click="abCheckIp()">'
        'Check IP</button><span class="ab-fb" id="ab-checkip-fb" role="status"></span></div>'
        '<div class="ab-checkip-ip" id="ab-checkip-row" hidden>'
        '<input type="text" class="ab-in" id="ab-checkip-ip" readonly aria-label="The address the tracker would see" '
        'data-on-click="abSelectSelf(this)">'
        '<button class="btn" type="button" id="ab-checkip-copy" '
        'data-on-click="abCopyIp()">Copy</button></div></div>'
    )


def render_watcher_section(state) -> str:
    """Settings > Watcher: a short status header (status, Run / Pause / Preview, the setup guide), then the
    tiles - 1 Tracker, 2 Session, 3 Download client, 4 Watching - and one Optional group (_watcher_tiles).
    The status rows that used to sit in one grid are shown in the tile each one is about."""
    s = watcher_mod.WATCHER.status(state)
    guide_link = (
        '<div class="ab-acct-who ab-setup-guide">'
        f'<a href="{wizard_mod.PATH}">View the setup guide</a></div>'
    )
    warn = ""
    missing_qbit_address = watcher_mod.client_kind() == "qbittorrent" and not watcher_mod.qbit_url()
    address_help = (
        'Add the <a href="#ab-qbit-address">qBittorrent address</a> and save it. '
        if missing_qbit_address else ""
    )
    if not s["configured"]:
        # LIBRARY-REDESIGN: the one-time "Fetch books too?" question lives here, not on the Library page
        card = _wizard_card(state)
        missing_fields = ", ".join(
            "Session cookie value" if key == "tracker_session" else preset_mod.label_of(key)
            for name, key in WATCHER_REQUIRED if name in s["missing"]
        )
        header = (
            '<section class="ab-acct ab-watch" id="watcher" aria-labelledby="ab-watch-head">'
            '<h2 class="ab-acct-head" id="ab-watch-head">Acquisition source (optional)</h2>'
            f'<div class="ab-acct-who">{address_help}'
            "The watcher is off until you finish setting up your tracker and download client below. "
            f'<span id="ab-watch-missing">Still to fill in: {_html(missing_fields)}.</span> '
            "Save your settings here to apply them, no restart needed. "
            "You can still convert books from the watch folder. "
            "A Wishlist tab appears once setup is complete.</div>"
            + card
            + _wizard_open_button(hidden=bool(card))
            + guide_link
            + "</section>"
        )
        return header + _watcher_tiles(s, {}, open_client=missing_qbit_address)
    if not s["enabled"]:
        state_html = '<span class="warn">Disabled</span>'
        warn = (
            f'<div class="ab-hintbox ab-watch-warn" role="alert">{address_help}'
            + ('The watcher is disabled.' if missing_qbit_address else
               'Set the qBittorrent user and password below and save to turn on the watcher.'
               if s.get("download_client", "qbittorrent") == "qbittorrent" else
               "Fill in the download client's settings below and save to turn on the watcher.")
            + "</div>"
        )
    elif s["paused"]:
        state_html = '<span class="warn">Paused</span> &#8212; no cycle runs until you resume it'
    else:
        state_html = '<span class="ok">Enabled</span>' + (" &#8212; running a cycle now" if s["busy"] else "")
    state_html += (
        f'<span id="ab-watch-dry-status"{"" if s["watcher_dry_run"] else " hidden"}>'
        ' &#183; <span class="warn">Tracker download preview is on</span></span>'
    )
    guard = s.get("egress_guard") or "off"
    if guard == "blocked":
        warn += (
            '<div class="ab-hintbox ab-watch-warn" role="alert"><b>Stopped: the tracker would not see the allowed address.</b> '
            f"{_html(s['egress_reason'])}. The watcher will not contact the tracker from here. Either update "
            '"Only reach the tracker from one IP" to the address you really want, or start your VPN '
            "container (or fix TRACKER_PROXY); the next cycle will carry on.</div>")
    elif guard == "unknown" and s.get("egress_checked_at"):
        warn += (
            '<div class="ab-hintbox ab-watch-warn" role="alert"><b>Stopped: the guard could not check your connection.</b> '
            f"{_html(s['egress_reason'])}. Check that your VPN container is running and TRACKER_PROXY is right; "
            "the watcher will not contact the tracker until it can see where it is connecting from.</div>")
    verdict_html = {"ok": '<span class="ok">allowed</span>', "blocked": '<span class="warn">blocked</span>',
                    "unknown": '<span class="warn">unverified</span>'}.get(guard, "")
    if s["egress_ip"]:
        sees = f"The tracker sees <b>{_html(s['egress_ip'])}</b>"
        if s.get("egress_expected"):
            sees += f" &#183; expected <b>{_html(s['egress_expected'])}</b>"
        if verdict_html:
            sees += f" &#183; {verdict_html}"
        if s.get("egress_checked_at"):
            sees += f" &#183; Checked {_html(time.strftime('%H:%M', time.localtime(float(s['egress_checked_at']))))}"
    elif guard == "off":
        sees = "Not checked &#8212; the guard is off, so Audiobind does not look up what the tracker sees"
    else:
        sees = "Not checked yet &#8212; it is looked up at the start of each cycle"
        if s.get("egress_expected"):
            sees += f" &#183; expected <b>{_html(s['egress_expected'])}</b>"
    guard_bits = []
    if s.get("egress_expected"):
        guard_bits.append(f"only searches and downloads from {_html(s['egress_expected'])}")
    if s.get("egress_home_ip"):
        guard_bits.append(f"refuses to run from your home IP ({_html(s['egress_home_ip'])})")
    if guard_bits:
        guard_html = " and ".join(guard_bits)
        if guard == "blocked":
            guard_html = f'<span class="warn">{guard_html} &#8212; blocking now</span>'
    else:
        guard_html = "not armed (set the allowed IP, or TRACKER_HOME_IP, to arm it)"
    last = s["last_cycle"] or {}
    if last.get("at"):
        parts = [f"{int(last.get('searched') or 0)} searched", f"{int(last.get('sent') or 0)} sent to qBittorrent"]
        if last.get("would_send"):
            parts.append(f"{int(last['would_send'])} would be sent (preview)")
        if last.get("adopted"):
            parts.append(f"{int(last['adopted'])} adopted (already in the download client)")
        if last.get("would_adopt"):
            parts.append(f"{int(last['would_adopt'])} would be adopted (preview)")
        if last.get("auto_retried"):
            parts.append(f"{int(last['auto_retried'])} parked book(s) re-queued (auto-retry)")
        if last.get("would_auto_retry"):
            parts.append(f"{int(last['would_auto_retry'])} would be re-queued (preview)")
        parts.append(f"{int(last.get('not_found') or 0)} not found")
        if last.get("refused"):
            parts.append(f"{int(last['refused'])} refused by the tracker (the book's note says why)")
        if last.get("normal_tracker_blocked"):
            parts.append("tracker searches and downloads blocked")
        if last.get("errors"):
            parts.append(f"{int(last['errors'])} error(s)")
        last_html = f"{_html(rel_age(last['at']))} ({_html(str(last.get('trigger') or ''))}) &#8212; {_html(', '.join(parts))}"
    else:
        last_html = "never"
    if s["next_cycle_at"]:
        next_html = _html(_until(s["next_cycle_at"]))
    elif s["configured"] and s["enabled"] and not s["paused"]:
        next_html = "when the daemon is running"
    else:
        next_html = DASH
    error = s["last_error"] or {}
    error_html = (f'<span class="warn">{_html(str(error.get("message") or ""))}</span> &#183; {_html(rel_age(error.get("at")))}'
                  if error.get("message") else "none")
    rows = [
        ("Schedule", f"every {int(s['interval_min'])} min, at most {int(s['max_per_cycle'])} "
                     f"{_plural(int(s['max_per_cycle']), 'book', 'books')} per cycle"),
        ("Download limit", (f"adds nothing while {int(s['max_incomplete'])} torrent(s) are still downloading"
                            if s["max_incomplete"] else "off")),
        ("Guard", guard_html),
        ("Last cycle", last_html),
        ("Next cycle", next_html),
        ("Last error", error_html),
    ]
    connection_rows = [
        ("Tracker", _html(s["tracker_host"]) if s.get("tracker_host") else DASH),
        (("qBittorrent", (_html(urlsplit(s['qbit_url']).netloc or s['qbit_url']) if s['qbit_url']
                          else '<span class="warn">no address set</span>') + f" &#183; category <code>{_html(s['qbit_category'])}</code> &#183; "
                         + ("login set" if s["qbit_credentials"] else '<span class="warn">no login set</span>'))
         if s.get("download_client", "qbittorrent") == "qbittorrent" else
         (_html(s["client_label"]), (f"{_html(urlsplit(s['client_url']).netloc or s['client_url'])}" if s["client_url"]
                                     else '<span class="warn">no address set</span>')
                                    + f" &#183; label <code>{_html(s['qbit_category'])}</code>")),
        ("Connection", _session_row_html(s.get("session_state", "unknown"))),
        ("Address seen", sees),
    ]
    if s["backoff_seconds"]:
        rows.append(("Tracker backoff", f'<span class="warn">no tracker request for {int(s["backoff_seconds"])}s</span>'))
    # each status row is shown in the tile it is about: the cadence rows in Watching, the guard in Optional
    by_label = dict(rows + connection_rows)
    client_row = connection_rows[1][0]
    grids = {
        "tracker": ["Tracker"],
        "session": ["Connection"],
        "client": [client_row],
        "watching": ["Schedule", "Download limit", "Last cycle", "Next cycle", "Last error"]
                    + (["Tracker backoff"] if s["backoff_seconds"] else []),
        "optional": ["Guard", "Address seen"],
    }
    grids = {tile: [(label, by_label[label]) for label in labels] for tile, labels in grids.items()}
    # the same hold the Watching tile reads (overview.watch_hold), so "Ready." is never beside "Stopped"
    ready = ""
    hold = overview_mod.watch_hold(s) if s["enabled"] else "disabled"
    if hold in (None, "preview"):
        # both lines are drawn and the preview switch shows one: it saves in place, without a reload
        nxt = (f" Next check {_html(time.strftime('%H:%M', time.localtime(float(s['next_cycle_at']))))}."
               if s["next_cycle_at"] else "")
        ready = (f'<div class="ab-acct-who" id="ab-watch-ready"{" hidden" if hold else ""}><b>Ready.</b> '
                 f"Add a book: Discover books &#8594; Add to wishlist.{nxt}</div>"
                 f'<div class="ab-acct-who" id="ab-watch-preview-hold"{"" if hold else " hidden"}>'
                 "<b>Not downloading: tracker download preview is on.</b> Wanted books are searched for and "
                 "reported, never downloaded. Turn off Preview tracker downloads above to fetch them.</div>")
    elif hold == "guard":
        fix = ('update "Only reach the tracker from one IP" to the address you really want, or start your '
               "VPN container (or fix TRACKER_PROXY)" if s.get("egress_guard") == "blocked" else
               "check that your VPN container is running and TRACKER_PROXY is right")
        ready = ('<div class="ab-acct-who" id="ab-watch-held"><b>Not fetching: stopped by the IP guard.</b> '
                 f"Nothing on the wishlist is searched or downloaded until you {fix}; the next cycle carries "
                 "on by itself.</div>")
    can_run = s["enabled"] and not s["paused"] and not s["busy"]
    run_btn = (f'<button class="btn" type="button" id="ab-watch-run" '
               f'data-on-click="abWatcher(\'run\')"{"" if can_run else " disabled"} '
               'title="Download wishlist: one watcher cycle now (same caps and pacing as a timed cycle).">'
               "Download wishlist</button>")
    toggle = ""
    if s["configured"]:
        action, label = ("resume", "Resume watcher") if s["paused"] else ("pause", "Pause watcher")
        toggle = (f'<button class="btn" type="button" id="ab-watch-toggle" '
                  f'data-on-click="abWatcher(\'{action}\')">{label}</button>')
    wdry = bool(s["watcher_dry_run"])
    dry_toggle = (
        f'<button class="btn dry{" on" if wdry else ""}" id="ab-watch-dry" type="button" aria-pressed="{"true" if wdry else "false"}" '
        f'title="Searches and reports what it would download, never downloads. Click to turn it {"off" if wdry else "on"}." '
        'aria-describedby="ab-watch-dry-note" '
        f'data-on-click="abWatcherDry({"false" if wdry else "true"})">Preview tracker downloads '
        '<span class="ab-switch"></span></button>'
    )
    dry_line = (
        '<div class="ab-acct-who" id="ab-watch-dry-note">When on, the Watcher searches and reports what it '
        'would download without downloading. Library conversions keep running as configured.</div>'
    )
    return (
        '<section class="ab-acct ab-watch" id="watcher" aria-labelledby="ab-watch-head">'
        '<h2 class="ab-acct-head" id="ab-watch-head">Watcher</h2>'
        '<div class="ab-acct-who">Searches the tracker for the <b>wanted</b> books on your wishlist and hands a good '
        "match to qBittorrent; the watch folder takes it from there. Everything below can be set here or as a "
        "container variable; a value saved here wins and applies from the next cycle, no restart. The pause switch "
        "is kept across restarts.</div>"
        f'{warn}<div class="ab-acct-who"><b>Status</b> {state_html}</div>'
        + f'<div class="ab-acct-row ab-watch-actions">{run_btn}{toggle}{dry_toggle}'
        + '<span class="ab-fb" id="ab-watch-fb" role="status"></span></div>'
        + dry_line
        + f"{ready}{guide_link}"
        + "</section>"
        + _watcher_tiles(s, grids, open_client=missing_qbit_address)
    )


def _watch_grid(rows: list[tuple[str, str]]) -> str:
    """A tile's status rows (already HTML), or nothing while the watcher is not set up."""
    if not rows:
        return ""
    return '<dl class="ab-watch-grid">' + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>"


def _second_source() -> str:
    if setting_effective("abt_enabled") != "on":
        return ""
    return (
        '<section id="ab-second-source"><h3>ABTorrents</h3>'
        + _watch_text("abt_url", "Address", hint="Use the scheme and host only.")
        + _watch_secret("abt_apikey", "API key")
        + _watch_text("abt_download_path", "Download path",
                      hint="Optional placeholders are {id} and {apikey}. Downloads are unavailable.")
        + _tile_save("ab-second-source")
        + """<button class="btn" type="button" data-on-click="abWatchTest('abt','ab-second-test')">
        Test</button> <span id="ab-second-test" class="ab-fb" role="status"></span>
        <p>Test saves these fields and searches once for Dune by Frank Herbert.</p></section>"""
    )


def _watcher_tiles(s: dict, grids: dict[str, list[tuple[str, str]]], open_client: bool = False) -> str:
    """Settings > Watcher below the status header: 1 Tracker, 2 Session, 3 Download client, 4 Watching, then
    the one unnumbered Optional group. Every watcher setting is in exactly one of them; each tile has its own
    Save (abSaveTile, that tile's settings only) beside its own test. ``grids`` holds each tile's status rows
    (empty while the watcher is not set up). ``open_client`` opens the Download client tile, so the
    "Add the qBittorrent address" link lands on a visible field."""
    bodies = {
        "tracker": (_watch_grid(grids.get("tracker", [])) + _watch_tracker_fields()
                    + _watch_select("abt_enabled", "Second source", "Save to show or hide its settings.")
                    + _tile_save("ab-tile-tracker-body") + _watch_test_and_save()
                    + _second_source()),
        "session": (_watch_grid(grids.get("session", [])) + _watch_session_fields()
                    + _tile_save("ab-tile-session-body")),
        "client": (_watch_grid(grids.get("client", [])) + _download_client_fields()
                   + _tile_save("ab-tile-client-body")),
        # the cadence and the limits only once the watcher is set up (as before the tiles)
        "watching": (_watch_grid(grids.get("watching", []))
                     + _watch_select("vip", "VIP / Premium member", VIP_HINT, titlecase=True)
                     + (_watch_schedule_fields() if s.get("configured") else WATCH_LATER_HTML)
                     + _tile_save("ab-tile-watching-body")),
    }
    tiles = [{**tile, "body": bodies[tile["key"]], "open": open_client and tile["key"] == "client"}
             for tile in overview_mod.watcher_tab_tiles(s)]
    optional = (
        _container_only_note()
        + _watch_grid(grids.get("optional", []))
        + _egress_pin_field()
        + _ip_updater_section(s)
        + _tile_save("ab-opt-watcher-body")
    )
    return (
        '<section class="ab-ov ab-ov-settings" aria-label="Watcher settings">'
        + render_tiles("watcher", tiles)
        + render_optional("watcher", "set in the container, allowed IP, Check IP, allowed-IP updater",
                          optional)
        + "</section>"
    )


#: Settings > Watcher > 4 Watching, before the watcher is set up (the cadence fields appear after)
WATCH_LATER_HTML = ('<p class="ab-setting-hint" id="ab-watch-later">How often it looks, and how much it may '
                    "take, can be set here once the tracker and session are set.</p>")


#: Settings > Watcher > Allowed-IP updater: one plain sentence per mode, shown under the select
IP_UPDATER_MODE_HINTS = {
    "off": ("Off (default): nothing automatic. If your VPN's address changes and the IP guard is armed, the "
            "watcher stops and tells you."),
    "notify": "Shows and logs when the IP has drifted; never writes to the tracker.",
    "auto": ("MAM only: when your VPN's address changes, tells MAM the new one. Needs 'Allow session to "
             "set dynamic seedbox IP' ticked on MAM's Preferences \u2192 Security page, and TRACKER_HOME_IP set. "
             "('Seedbox IP' is MAM's name for the address you connect from.)"),
}


def _ip_updater_section(s: dict) -> str:
    """Settings > Watcher > Allowed-IP updater, always rendered: the mode select, a sentence per mode,
    then the live drift / status rows - or, while the mode is off, one line saying so (the status
    carries no updater data then, so nothing was looked up to draw this)."""
    kind = watcher_mod.ip_updater_mode()
    options = "".join(f'<option value="{m}"{" selected" if m == kind else ""}>{m}</option>'
                      for m in IP_UPDATER_MODES)
    modes = "".join(f"<li><b>{m}</b> &#8212; {_html(IP_UPDATER_MODE_HINTS[m])}</li>" for m in IP_UPDATER_MODES)
    select = _watch_wrap(
        "ip_updater", "Allowed-IP updater", "",
        f'<select class="ab-in" data-initial="{_attr(kind)}">{options}</select>'
        f'<ul class="ab-setting-hint ab-ipupd-modes">{modes}</ul>')
    rows = _ip_updater_rows(s)
    if rows:
        body = '<dl class="ab-watch-grid ab-ipupd-grid">' + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>"
    elif kind != "off":
        body = '<div class="ab-acct-who">Its drift and status show here once the watcher is set up.</div>'
    else:
        body = ('<div class="ab-acct-who" id="ab-ipupd-off">The allowed-IP updater is <b>off</b>. Switched on, it '
                "would watch for the IP the tracker sees drifting away from the allowed IP, then tell you "
                "(<code>notify</code>) or update the tracker's dynamic seedbox IP for you (<code>auto</code>).</div>")
    return '<div class="ab-acct-title">Allowed-IP updater</div>' + select + body


def _ip_updater_rows(s: dict) -> list[tuple[str, str]]:
    """Settings > Watcher: the allowed-IP updater's rows. None at all while IP_UPDATER=off."""
    upd = s.get("ip_updater")
    if not upd:
        return []
    mode = str(upd.get("mode") or "off")
    mode_html = f"<code>IP_UPDATER={_html(mode)}</code>"
    can_write = bool(upd.get("can_write"))
    if mode == "auto" and not can_write:
        mode_html += (" &#8212; acting as <code>notify</code>: no MyAnonamouse session is configured, "
                      "so Audiobind never changes the allowed IP on the tracker")
    elif mode == "auto":
        mode_html += (" &#8212; a verified change away from your home IP can be set on "
                      "MyAnonamouse automatically")
    elif can_write:
        mode_html += " &#8212; read-only: Audiobind only changes MyAnonamouse when you press the button"
    decision = str(upd.get("decision") or "")
    label = {"update": '<span class="warn">drifted &#8212; update needed</span>', "noop": '<span class="ok">in step</span>',
             "refuse": '<span class="warn">no change</span>'}.get(decision, DASH)
    verdict_html = f"{label} &#183; {_html(str(upd.get('reason') or ''))}"
    if upd.get("last_updated_at"):
        last = (f"{_html(rel_age(upd['last_updated_at']))} &#183; {_html(upd.get('last_old') or DASH)} &#8594; "
                f"{_html(upd.get('last_new') or DASH)}")
    else:
        last = "never"
    if can_write:
        title = ("Ask MyAnonamouse which IP it sees, set it as the session's dynamic seedbox IP, check that MAM now "
                 "sees it, then use it as the allowed address for tracker searches and downloads.")
    else:
        title = ("After changing the allowed IP on the tracker's website, check this connection again and "
                 "save it for tracker searches and downloads.")
    button = (
        '<button class="btn" type="button" id="ab-watch-useip" data-on-click="abWatcher(\'use_current_ip\')" '
        f'title="{_html(title)}">Use the current IP</button>'
    )
    rows = [
        ("Allowed-IP updater", mode_html),
        ("Allowed IP", f"{_html(s.get('egress_expected') or 'not pinned')} &#183; {verdict_html}"),
        ("Last updated", f"{last} {button}"),
    ]
    cycle = s.get("last_cycle") or {}
    if cycle.get("updater_result"):
        action = "Attempted" if cycle.get("updater_attempted") else "Skipped"
        rows.append(("Last cycle's IP recovery", f"{action} &middot; {_html(cycle['updater_result'])}"))
    result = upd.get("last_result") or {}
    if result:
        when = _html(rel_age(result["at"])) if result.get("at") else DASH
        if result.get("ok"):
            text = f'<span class="ok">set on MyAnonamouse</span> &#183; {_html(result.get("ip") or DASH)} (verified)'
        else:
            text = (f'<span class="warn">failed ({_html(result.get("kind") or "error")})</span> &#183; '
                    f'{_html(result.get("message") or "")}')
        rows.append(("Last MAM result", f"{when} &#183; {text}"))
    return rows


ABS_LAYOUT_WARNING = (
    "This moves and renames folders inside /output. Audiobookshelf may treat a renamed folder as "
    "a new book and lose its listening progress."
)


def render_library_section(hardcover: bool = True) -> str:
    """Settings > Library: "Match Audiobookshelf layout" - preview, then apply behind a confirm. The
    Library tab's tiles put Hardcover evidence in the Optional group, so they pass ``hardcover=False``."""
    return (
        '<section class="ab-acct" id="library" aria-labelledby="ab-lib-head">'
        '<h2 class="ab-acct-head" id="ab-lib-head">Library</h2>'
        '<div class="ab-acct-title">Match Audiobookshelf layout</div>'
        '<div class="ab-acct-who">New conversions are filed the way Audiobookshelf expects: '
        "<code>Author/Series/1 - Title/</code> or <code>Author/Title/</code>, with several authors "
        "joined by <code>&amp;</code>. Books converted before that keep their old folders until you "
        "move them here. Preview first: nothing changes until you press Apply. Books whose new folder "
        "already exists, or whose folder holds another book's audio, are skipped. Every move is recorded "
        "in an <code>abs-layout-&lt;time&gt;.json</code> journal beside the database.</div>"
        f'<div class="ab-hintbox ab-watch-warn" role="alert"><b>Heads up.</b> {_html(ABS_LAYOUT_WARNING)}</div>'
        '<div class="ab-acct-row">'
        '<button class="btn" type="button" id="ab-abs-preview" '
        'data-on-click="abAbsPreview()">Preview</button>'
        '<button class="btn" type="button" id="ab-abs-apply" disabled '
        'data-on-click="abAbsAsk()">Apply</button>'
        '<span class="ab-fb" id="ab-abs-fb" role="status"></span></div>'
        '<div id="ab-abs-plan" hidden></div>'
        + (_hardcover_section() + _index_section() if hardcover else "")
        + "</section>"
    )


HARDCOVER_EVIDENCE_HINT = (
    "Off: Hardcover is never asked. On (with a token): after each book is matched and graded, Hardcover is "
    "asked whether it knows the book, and the book's detail panel gets one line saying what it lists for "
    "series and year and whether that agrees with the Audible catalogue. It never changes a grade or what "
    "converts. Answers are cached (two weeks; two days for a book it does not have). Set in the container as HARDCOVER_EVIDENCE."
)


def _hardcover_section() -> str:
    """Settings > Library > Hardcover evidence: the toggle, the token, Test connection."""
    return (
        '<div class="ab-acct-title">Hardcover evidence</div>'
        '<div class="ab-acct-who">A second opinion from Hardcover (hardcover.app), '
        'shown beside the Audible match. Evidence only: it is '
        "never the reason a book converts or is held.</div>"
        + _watch_select("hardcover_evidence", "Hardcover evidence", HARDCOVER_EVIDENCE_HINT, titlecase=True)
        + _watch_secret("hardcover_token", "Hardcover API token")
        + '<p class="ab-setting-hint" id="ab-hc-test-saves">These two settings are saved even if the test '
        "fails; nothing else on the page is.</p>"
        + '<div class="ab-acct-row">'
        '<button class="btn" type="button" id="ab-hc-test" '
        "data-on-click=\"abWatchTest('hardcover', 'ab-hc-test-fb', '/api/hardcover/test')\">Save and "
        "test</button>"
        '<span class="ab-fb" id="ab-hc-test-fb" role="status"></span></div>'
    )


INDEX_ENABLED_HINT = (
    "Off (the default): nothing is downloaded and no file is made. On: Audiobind downloads a community "
    "recording index (a CC0 public-domain database, rebuilt daily; about 570 MB to download and 2.2 GB on "
    "disk, kept in the config folder) and, for books it could not match with confidence, the Match tab "
    "gets one line naming the index's best candidate, marked unverified. It never changes a grade or what "
    "converts. Set in the container as INDEX_ENABLED."
)
INDEX_URL_HINT = (
    "Leave blank to use the index's own releases list on GitHub. To use a mirror, paste the address of its "
    "releases list, or of the meta.sqlite.gz file itself (its checksum is read from the same address plus "
    ".sha256). Set in the container as INDEX_URL."
)
INDEX_MAX_AGE_HINT = (
    "How often Audiobind looks for a newer index, in days. It only ever downloads between scans, never "
    "while a book is converting or waiting. Set in the container as INDEX_MAX_AGE_DAYS."
)


def _index_status_text(status: dict | None = None) -> str:
    """One plain line for Settings > Library > Enhanced matching: what is on disk, never the address."""
    st = status if status is not None else catalog_index.status()

    def day(ts) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(float(ts))) if ts else ""

    if st["state"] == "off":
        return "Off. Nothing is downloaded."
    if st["state"] == "missing":
        why = st["unavailable"]
        extra = f" Not usable: {why}." if why and "no index file" not in why else ""
        return ("On, but no index has been downloaded yet. It is fetched between scans, or press "
                "Update index now." + extra)
    tag = str(st["tag"] or "")
    parts = ["Index in place" + (f" ({tag})" if tag else "")]
    if st["size_mb"]:
        parts.append(f"{st['size_mb']} MB download")
    if st["fetched_at"]:
        parts.append(f"fetched {day(st['fetched_at'])}")
    if st["checked_at"]:
        parts.append(f"last checked {day(st['checked_at'])}")
    text = ", ".join(parts) + "."
    if st["unavailable"]:
        text += f" Not usable right now: {st['unavailable']}."
    return text


def _index_section() -> str:
    """Settings > Library > Enhanced matching: the switch, the address, the interval, Update index now."""
    st = catalog_index.status()
    active = "1" if st["progress"].get("active") else "0"
    lo, hi = setting_bounds("index_max_age_days")
    return (
        '<div class="ab-acct-title">Enhanced matching</div>'
        '<div class="ab-acct-who">A local copy of a community database of audiobook recordings, used as a '
        "second opinion for books the ordinary match could not settle. Evidence only: it is never the reason "
        "a book converts or is held.</div>"
        + _watch_select("index_enabled", "Enhanced matching", INDEX_ENABLED_HINT, titlecase=True)
        + _watch_text("index_url", "Index address", "blank = the default", hint=INDEX_URL_HINT)
        + _watch_number("index_max_age_days", SETTING_LABELS["index_max_age_days"],
                        int(setting_effective("index_max_age_days") or lo), "days",
                        hint=f"{INDEX_MAX_AGE_HINT} ({lo}-{hi}.)")
        + f'<p class="ab-setting-hint" id="ab-idx-status" data-active="{active}">'
        f"{_html(_index_status_text(st))}</p>"
        + '<p class="ab-setting-hint" id="ab-idx-saves">Update index now saves these three settings first; '
        "nothing else on the page.</p>"
        + '<div class="ab-acct-row">'
        '<button class="btn" type="button" id="ab-idx-update" data-on-click="abIndexUpdate()">'
        'Update index now</button>'
        '<progress id="ab-idx-bar" max="100" hidden></progress>'
        '<span class="ab-fb" id="ab-idx-fb" role="status"></span></div>'
    )


def index_line(data: dict) -> str:
    """The Match tab's one line from the local recording index: its best candidate, that candidate's length
    and narrator(s), and the word "unverified". "" while Enhanced matching is off (even for a row recorded
    while it was on) and for a row with no candidates. Reads the stored detail only; never opens the index."""
    found = ((data or {}).get("match") or {}).get("index_candidates")
    if not isinstance(found, list) or not found or not isinstance(found[0], dict):
        return ""
    if not catalog_index.enabled():
        return ""
    best = found[0]
    title = _html(str(best.get("title") or ""))
    parts = [f"<b>{title}</b>" if title else "a recording"]
    minutes = best.get("runtime_min")
    if isinstance(minutes, (int, float)) and minutes > 0:
        parts.append(f"{int(minutes) // 60} h {int(minutes) % 60:02d} min")
    narrators = [str(n) for n in (best.get("narrators") or []) if n]
    if narrators:
        parts.append("read by " + _html("; ".join(narrators)))
    asin = str(best.get("asin") or "")
    if valid_asin(asin):
        parts.append(f"ASIN {_html(asin)}")
    more = len(found) - 1
    tail = f" (and {more} other candidate{'s' if more != 1 else ''})" if more > 0 else ""
    return ('<p class="ab-hint ab-idx" data-index="unverified">Recording index, <b>unverified</b>: '
            + " &#183; ".join(parts) + f"{tail}. Not used to grade or convert this book.</p>")


LIBRARY_SCRIPT = """
// ---- Settings > Library > Enhanced matching: Update index now (one background refresh, with progress)
function abIndexShow(s) {
  const fb = document.getElementById('ab-idx-fb');
  const bar = document.getElementById('ab-idx-bar');
  const p = (s && s.progress) || {};
  const mb = n => (Math.round((n || 0) / 1e5) / 10);
  if (p.active) {
    let text = 'Checking for a newer index...';
    bar.hidden = false;
    if (p.phase === 'downloading') {
      text = 'Downloading ' + mb(p.done) + (p.total ? ' of ' + mb(p.total) : '') + ' MB';
      if (p.total) bar.value = Math.min(100, 100 * p.done / p.total); else bar.removeAttribute('value');
    } else if (p.phase === 'unpacking') {
      text = 'Unpacking ' + mb(p.done) + ' MB...';
      bar.removeAttribute('value');
    } else if (p.phase === 'installing') {
      text = 'Installing...';
      bar.removeAttribute('value');
    } else {
      bar.removeAttribute('value');
    }
    fb.className = 'ab-fb';
    fb.textContent = text;
    return;
  }
  bar.hidden = true;
  const good = p.outcome === 'downloaded' || p.outcome === 'current';
  fb.className = 'ab-fb ' + (good ? 'ab-good' : p.outcome === 'skipped' ? 'ab-warn' : 'ab-bad');
  fb.textContent = p.message || '';
}
function abIndexPoll() {
  const btn = document.getElementById('ab-idx-update');
  fetch('/api/index/status').then(r => {
    if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
    return r.json();
  }).then(s => {
    abIndexShow(s);
    if (s.progress && s.progress.active) { setTimeout(abIndexPoll, 1500); return; }
    btn.disabled = false;
    const line = document.getElementById('ab-idx-status');
    if (line && s.line) line.textContent = s.line;
  }).catch(err => {
    if (String(err && err.message) === 'signed out') return;
    btn.disabled = false;
    const fb = document.getElementById('ab-idx-fb');
    fb.className = 'ab-fb ab-bad';
    fb.textContent = 'could not reach the daemon';
  });
}
function abIndexUpdate() {
  const btn = document.getElementById('ab-idx-update');
  const fb = document.getElementById('ab-idx-fb');
  btn.disabled = true;
  fb.className = 'ab-fb';
  fb.textContent = 'saving, then updating...';
  // saves the three Enhanced matching settings only (not the rest of the Optional group or another tab)
  abSaveSettings('ab-idx-fb', true, abTileKeys('', ['index_enabled', 'index_url', 'index_max_age_days']))
    .then(saved => {
    if (!saved) { btn.disabled = false; return; }
    const init = {method:'POST', headers:{'Content-Type':'application/json'}, body: '{}'};
    return fetch('/api/index/refresh', init)
      .then(r => {
        if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
        return r.json().then(body => ({ok: r.ok, body: body}));
      })
      .then(res => {
        if (!res.ok) {
          btn.disabled = false;
          fb.className = 'ab-fb ab-warn';
          fb.textContent = res.body.message || res.body.error || 'could not start';
          return;
        }
        abIndexPoll();
      });
  }).catch(err => {
    if (String(err && err.message) === 'signed out') return;
    btn.disabled = false;
    fb.className = 'ab-fb ab-bad';
    fb.textContent = 'could not reach the daemon';
  });
}
// the index line picks its progress poll back up when its panel is on the page: at load, or when the
// Library panel is mounted later (P7). A second call while a poll runs is harmless: it only re-arms the
// button.
function abIndexResume() {
  const line = document.getElementById('ab-idx-status');
  const button = document.getElementById('ab-idx-update');
  if (line && button && line.dataset.active === '1' && !line.dataset.resumed) {
    line.dataset.resumed = '1';
    button.disabled = true;
    abIndexPoll();
  }
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', abIndexResume);
else abIndexResume();
// ---- Settings > Library: Match Audiobookshelf layout (preview, then apply behind the confirm modal)
function abAbsRel(path, root) {
  path = String(path || '');
  if (root && path.indexOf(root.replace(/\\/+$/, '') + '/') === 0) return path.slice(root.replace(/\\/+$/, '').length + 1);
  return path;
}
function abAbsPost(body) {
  return fetch('/api/library/abs-layout', {method:'POST', headers:{'Content-Type':'application/json'},
                                          body: JSON.stringify(body)})
    .then(r => {
      if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
      return r.json().then(res => ({ok: r.ok, res: res}));
    });
}
function abAbsLine(cls, from, to, note) {
  const row = document.createElement('div');
  row.className = 'ab-abs-line ' + cls;
  const a = document.createElement('code'); a.textContent = from; row.appendChild(a);
  if (to) {
    row.appendChild(document.createTextNode(' \\u2192 '));
    const b = document.createElement('code'); b.textContent = to; row.appendChild(b);
  }
  if (note) {
    const n = document.createElement('span'); n.className = 'ab-abs-why'; n.textContent = note; row.appendChild(n);
  }
  return row;
}
function abAbsRender(res) {
  const box = document.getElementById('ab-abs-plan');
  const root = res.output_root || '';
  box.textContent = '';
  const moves = res.moves || res.moved || [];
  const failed = res.failed || [];
  const skipped = res.skipped || [];
  const panel = document.createElement('section');
  panel.className = 'ab-disc-panel ab-abs-panel';
  const head = document.createElement('h3');
  const verb = res.dry_run ? 'would be renamed' : 'renamed';
  head.textContent = moves.length + ' book(s) ' + verb;
  const why = document.createElement('span');
  why.className = 'ab-disc-why';
  why.textContent = ' \\u00b7 ' + (res.unchanged || 0) + ' already in place \\u00b7 ' + skipped.length + ' skipped' +
                    (failed.length ? ' \\u00b7 ' + failed.length + ' failed' : '');
  head.appendChild(why);
  panel.appendChild(head);
  if (!moves.length && !failed.length && !skipped.length) {
    const empty = document.createElement('div');
    empty.className = 'ab-disc-empty';
    empty.textContent = 'Every converted book already matches the Audiobookshelf layout.';
    panel.appendChild(empty);
  }
  moves.forEach(m => {
    panel.appendChild(abAbsLine('', abAbsRel(m.from, root), abAbsRel(m.to, root), ''));
    (m.companion_moves || []).forEach(f => {
      panel.appendChild(abAbsLine('', abAbsRel(f.from, root), abAbsRel(f.to, root), 'Companion file'));
    });
  });
  if (failed.length) {
    const h = document.createElement('h4'); h.textContent = 'Failed'; panel.appendChild(h);
    failed.forEach(f => panel.appendChild(abAbsLine('ab-abs-bad', abAbsRel(f.from, root), abAbsRel(f.to, root), f.error)));
  }
  if (skipped.length) {
    const h = document.createElement('h4'); h.textContent = 'Skipped'; panel.appendChild(h);
    skipped.forEach(s => panel.appendChild(abAbsLine('ab-abs-skip', abAbsRel(s.from, root), '', s.reason)));
  }
  if (res.journal) {
    const j = document.createElement('div');
    j.className = 'ab-acct-who';
    j.textContent = 'Undo journal: ' + res.journal;
    panel.appendChild(j);
  }
  box.appendChild(panel);
  box.hidden = false;
}
let abAbsPlanId = null;
function abAbsPreview() {
  const apply = document.getElementById('ab-abs-apply');
  abAbsPlanId = null;
  apply.disabled = true;
  const fb = document.getElementById('ab-abs-fb');
  const btn = document.getElementById('ab-abs-preview');
  fb.className = 'ab-fb';
  fb.textContent = 'working out the plan\\u2026';
  btn.disabled = true;
  abAbsPost({dry_run: true}).then(out => {
    btn.disabled = false;
    if (!out.ok) { fb.className = 'ab-fb ab-bad'; fb.textContent = out.res.error || 'that did not work'; return; }
    fb.textContent = 'preview only - nothing was changed';
    abAbsRender(out.res);
    abAbsPlanId = out.res.plan_id;
    apply.disabled = !abAbsPlanId;
  }).catch(err => {
    btn.disabled = false;
    if (String(err && err.message) === 'signed out') return;
    fb.className = 'ab-fb ab-bad';
    fb.textContent = 'could not reach the daemon';
  });
}
function abTrashAsk(btn) {
  abRestoreTrigger = btn;
  const restore = btn.dataset.action === 'restore';
  const title = btn.parentElement.querySelector('strong').textContent;
  document.getElementById('ab-modal-title').textContent =
    restore ? 'Restore ' + title + '?' : 'Delete ' + title + ' permanently?';
  document.getElementById('ab-modal-warning').textContent = restore ?
    'Files return to their original paths. Existing files will stay untouched.' : 'This cannot be undone.';
  document.getElementById('ab-modal-confirm').textContent = btn.textContent;
  document.getElementById('ab-modal').hidden = false;
  if (typeof abInertSync === 'function') abInertSync();
  document.getElementById('ab-modal-cancel').focus();
}
async function abTrashRun({id, action}) {
  const fb = document.getElementById('ab-trash-feedback');
  fb.textContent = 'Working…';
  try {
    const response = await fetch('/api/trash/' + action, {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id})
    });
    const result = await response.json();
    if (result.html) document.getElementById('ab-trash-rows').innerHTML = result.html;
    fb.textContent = result.ok ? (action === 'restore' ?
      'The book is back and will be re-scanned on the next scan.' : 'Deleted permanently.') : result.error;
  } catch {
    fb.textContent = 'Refresh Trash to check the result.';
  }
}
let abRestoreTrigger = null;
function abRestoreAsk(btn) {
  abRestoreTrigger = btn;
  document.getElementById('ab-modal-title').textContent = 'Restore ' + btn.dataset.name + '?';
  document.getElementById('ab-modal-warning').textContent =
    'The live database stays unchanged now. On the next start, Audiobind will snapshot the current ' +
    'database first, then replace it with this copy. The staged restore expires in 7 days.';
  document.getElementById('ab-modal-confirm').textContent = 'Stage restore';
  document.getElementById('ab-modal').hidden = false;
  if (typeof abInertSync === 'function') abInertSync();
  document.getElementById('ab-modal-cancel').focus();
}
async function abRestore(name) {
  const fb = document.getElementById('ab-snapshot-feedback');
  fb.textContent = name ? 'Checking snapshot…' : 'Cancelling restore…';
  try {
    const response = await fetch('/api/backup/restore' + (name ? '' : '/cancel'), {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name})
    });
    if (response.status === 401) { location.href = '/login'; return; }
    const result = await response.json();
    if (result.html) document.getElementById('ab-restore').innerHTML = result.html;
    fb.textContent = result.ok ? '' : result.error;
  } catch {
    fb.textContent = 'Refresh Settings to check the staged restore before restarting.';
  }
}
let abAbsTrigger = null;
function abAbsAsk() {
  if (!abAbsPlanId) return;
  document.getElementById('ab-abs-preview').disabled = true;
  abAbsTrigger = document.getElementById('ab-abs-apply');
  document.getElementById('ab-modal-title').textContent = 'Match the Audiobookshelf layout?';
  document.getElementById('ab-modal-warning').textContent = """ + json.dumps(ABS_LAYOUT_WARNING) + """ +
    ' Books whose new folder already exists are skipped, never overwritten.';
  document.getElementById('ab-modal-confirm').textContent = 'Move and rename';
  document.getElementById('ab-modal').hidden = false;
  if (typeof abInertSync === 'function') abInertSync();  // F12
  document.getElementById('ab-modal-cancel').focus();
}
function abModalCancel() {
  if (document.getElementById('ab-modal-confirm').disabled) return;
  if (abRestoreTrigger) {
    document.getElementById('ab-modal').hidden = true;
    if (typeof abInertSync === 'function') abInertSync();
    abRestoreTrigger.focus();
    abRestoreTrigger = null;
    return;
  }
  document.getElementById('ab-abs-preview').disabled = false;
  document.getElementById('ab-modal').hidden = true;
  if (typeof abInertSync === 'function') abInertSync();  // F12: before focus goes back
  if (abAbsTrigger) abAbsTrigger.focus();
}
function abModalConfirm() {
  if (abRestoreTrigger) {
    const data = abRestoreTrigger.dataset;
    abModalCancel();
    if (data.action) abTrashRun(data);
    else abRestore(data.name);
    return;
  }
  const planId = abAbsPlanId;
  if (!planId) return;
  abAbsPlanId = null;
  const btn = document.getElementById('ab-modal-confirm');
  const fb = document.getElementById('ab-abs-fb');
  const apply = document.getElementById('ab-abs-apply');
  btn.disabled = true;
  apply.disabled = true;
  btn.textContent = 'moving\\u2026';
  fb.className = 'ab-fb';
  fb.textContent = 'moving books\\u2026';
  const done = () => {
    btn.disabled = false;
    document.getElementById('ab-abs-preview').disabled = false;
    document.getElementById('ab-modal').hidden = true;
    if (typeof abInertSync === 'function') abInertSync();  // F12: before focus goes back
    document.getElementById('ab-abs-preview').focus();
  };
  abAbsPost({dry_run: false, confirm: true, plan_id: planId}).then(out => {
    done();
    if (!out.ok && !out.res.dry_run && out.res.renamed === undefined) {
      fb.className = 'ab-fb ab-bad';
      fb.textContent = out.res.error || 'that did not work';
      abToastSettings(out.res.error || 'The layout change did not run.');
      return;
    }
    const n = out.res.renamed || 0, bad = out.res.failed_count || 0;
    if (bad) {
      fb.className = 'ab-fb ab-bad';
      fb.textContent = n + ' renamed, ' + bad + ' failed';
      abToastSettings('Renamed ' + n + ' book(s); ' + bad + ' could not be moved - see the list below.');
    } else {
      fb.className = 'ab-fb ab-good';
      fb.textContent = n + ' renamed';
      abToastSettings('Renamed ' + n + ' book(s) to the Audiobookshelf layout.');
    }
    abAbsRender(out.res);
  }).catch(err => {
    done();
    if (String(err && err.message) === 'signed out') return;
    fb.className = 'ab-fb ab-bad';
    fb.textContent = 'could not reach the daemon';
    abToastSettings('Could not reach the daemon - nothing is known to have moved. Preview again to check.');
  });
}
window.addEventListener('keydown', function(e) {
  const modal = document.getElementById('ab-modal');
  if (e.key === 'Escape' && modal && !modal.hidden) abModalCancel();
});
"""


WATCHER_SCRIPT = """
// ---- Settings > Watcher: the one-time "Fetch books too?" card (LIBRARY-REDESIGN moved it here from the
// Library page). "No, just my library" is stored on the server, so the card never returns; the plain
// Set up downloading button it stood in for takes its place.
function abWizardDismiss() {
  const fb = document.getElementById('ab-wizcard-fb');
  const btn = document.getElementById('ab-wizcard-no');
  if (fb) { fb.className = 'ab-fb'; fb.textContent = 'saving...'; }
  abBusy(btn, true);
  abFetchTimed('/api/setup/downloading', {action: 'dismiss'})
    .then(res => {
      if (!res.ok) {
        if (fb) { fb.className = 'ab-fb ab-bad'; fb.textContent = abHttpProblem(res); }
        abBusy(btn, false);
        return;
      }
      const card = document.getElementById('ab-wizcard');
      if (card) card.remove();
      const open = document.querySelector('.ab-wiz-open');
      if (open) open.hidden = false;
      const next = document.getElementById('ab-wiz-open');
      if (next) next.focus();
    })
    .catch(err => {
      if (fb) { fb.className = 'ab-fb ab-bad'; fb.textContent = abFetchProblem(err); }
      abBusy(btn, false);
    });
}
// ---- Settings > Watcher: Run a cycle now (a worker thread on the server), Pause / Resume
function abWatcher(action) {
  const fb = document.getElementById('ab-watch-fb');
  const run = document.getElementById('ab-watch-run');
  fb.className = 'ab-fb';
  fb.textContent = action === 'run' ? 'starting a cycle\\u2026' : 'saving\\u2026';
  if (action === 'run' && run) run.disabled = true;
  fetch('/api/watcher', {method:'POST', headers:{'Content-Type':'application/json'},
                         body: JSON.stringify({action: action})})
    .then(r => {
      if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
      return r.json().then(res => ({ok: r.ok, res: res}));
    })
    .then(out => {
      if (!out.ok) {
        fb.className = 'ab-fb ab-bad';
        fb.textContent = out.res.error || 'that did not work';
        if (run) run.disabled = false;
        return;
      }
      if (action === 'run') { fb.textContent = 'cycle running\\u2026'; setTimeout(abWatchPoll, 1500); }
      else location.reload();
    })
    .catch(err => {
      if (String(err && err.message) === 'signed out') return;
      fb.className = 'ab-fb ab-bad';
      fb.textContent = 'could not reach the daemon';
      if (run) run.disabled = false;
    });
}
// Preview tracker downloads is a saved control, independent of library conversions. Update in place.
function abWatcherDry(on) {
  const btn = document.getElementById('ab-watch-dry');
  const fb = document.getElementById('ab-watch-fb');
  const status = document.getElementById('ab-watch-dry-status');
  if (btn.disabled) return;
  btn.disabled = true;
  fb.className = 'ab-fb';
  fb.textContent = 'saving...';
  return abFetchTimed('/api/control', {action: 'watcher_dry_run', value: on})
    .then(res => {
      if (res.status === 401) return;
      if (!res.ok) {
        fb.className = 'ab-fb ab-bad';
        fb.textContent = abHttpProblem(res);
        return;
      }
      const saved = res.body.watcher_dry_run;
      if (typeof saved !== 'boolean') {
        fb.className = 'ab-fb ab-bad';
        fb.textContent = 'Audiobind did not confirm the preview state. Refresh to check.';
        return;
      }
      btn.setAttribute('aria-pressed', String(saved));
      btn.classList.toggle('on', saved);
      btn.setAttribute('data-on-click', 'abWatcherDry(' + !saved + ')');
      btn.title = 'Searches and reports what it would download, never downloads. Click to turn it ' +
                  (saved ? 'off' : 'on') + '.';
      status.hidden = !saved;
      // the header's Ready line and its preview twin: only drawn while nothing else holds the watcher
      const ready = document.getElementById('ab-watch-ready');
      const held = document.getElementById('ab-watch-preview-hold');
      if (ready && held) { ready.hidden = saved; held.hidden = !saved; }
      fb.className = 'ab-fb ab-good';
      fb.textContent = saved ? 'Tracker download preview is on: no downloads.'
                             : 'Tracker download preview is off: downloads allowed.';
    })
    .catch(err => {
      fb.className = 'ab-fb ab-bad';
      fb.textContent = abFetchProblem(err);
    })
    .finally(() => { btn.disabled = false; });
}
function abWatchPoll() {
  fetch('/api/watcher').then(r => {
    if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
    return r.json();
  }).then(s => {
    if (s.busy) { setTimeout(abWatchPoll, 3000); return; }
    location.reload();
  }).catch(() => setTimeout(abWatchPoll, 6000));
}
// ---- Settings > Watcher: "Reset to container value" for one setting
function abResetSetting(key) {
  const fb = document.getElementById('ab-settings-fb');
  fetch('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'},
                          body: JSON.stringify({reset_keys: [key]})})
    .then(r => r.json().then(body => ({ok: r.ok, body: body})))
    .then(res => {
      if (res.ok) { location.reload(); return; }
      if (fb) { fb.className = 'ab-fb ab-bad'; fb.textContent = res.body.error || 'could not reset'; }
    })
    .catch(() => { if (fb) { fb.className = 'ab-fb ab-bad'; fb.textContent = 'could not reach the daemon'; } });
}
// ---- Settings > Watcher: Test qBittorrent / Test tracker - save what is typed, then one request
// ---- Settings > Watcher > Download client: show only the chosen client's fields
function abDownloadClient(kind) {
  document.querySelectorAll('.ab-dc[data-client]').forEach(g => { g.hidden = g.dataset.client !== kind; });
}
function abShowDetail(fbId, body) {
  const box = document.getElementById(fbId + '-detail');
  if (!box) return;
  box.textContent = '';
  const lines = (body.details || []).slice();
  if (!lines.length) { box.hidden = true; return; }
  lines.forEach(t => { const p = document.createElement('p'); p.textContent = t; box.appendChild(p); });
  if (body.rule) {
    const p = document.createElement('p'); p.className = 'ab-rule'; p.textContent = body.rule; box.appendChild(p);
  }
  box.hidden = false;
}
// What each Save and test saves first: its own tile's settings plus the ones the test cannot run without,
// which the hint beside its button names. Nothing on another tile or tab is saved by a test.
const AB_TEST_SCOPE = {
  abt: {box: 'ab-second-source', extra: []},
  // the tracker search sends the session cookie, which is on 2 Session
  tracker: {box: 'ab-tile-tracker-body', extra: ['tracker_cookie_name', 'tracker_session']},
  qbit: {box: 'ab-tile-client-body', extra: []},
  hardcover: {box: '', extra: ['hardcover_evidence', 'hardcover_token']},
};
function abWatchTest(target, fbId, url) {
  fbId = fbId || 'ab-watch-test-fb';
  const scope = AB_TEST_SCOPE[target] || {box: '', extra: []};
  url = url || ('/api/watcher/test-' + target);
  const fb = document.getElementById(fbId);
  const detail = document.getElementById(fbId + '-detail');
  if (detail) { detail.hidden = true; detail.textContent = ''; }
  let payload = {};
  if (target === 'tracker') {
    const q = document.getElementById('ab-watch-test-query');
    if (q) payload = {query: q.value};
  }
  fb.className = 'ab-fb';
  fb.textContent = 'saving, then testing...';
  abSaveSettings(fbId, true, abTileKeys(scope.box, scope.extra)).then(saved => {
    if (!saved) return;
    // the save's own words ("saved - <clamp note>", "... unsaved changes remain") stay beside the answer
    const said = fb.textContent.startsWith('saved') ? fb.textContent : '';
    fb.className = 'ab-fb';
    fb.textContent = 'testing...';
    return fetch(url, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload)})
      .then(r => {
        if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
        return r.json().then(body => ({ok: r.ok && body.ok, body: body}));
      })
      .then(res => {
        // a connected qBittorrent whose folders are not proven right is amber, a proven problem is red
        const chain = res.body.chain || '';
        fb.className = 'ab-fb ' + (!res.ok ? 'ab-bad' : chain === 'problem' ? 'ab-bad' : chain === 'unknown' ? 'ab-warn' : 'ab-good');
        fb.textContent = (res.body.message || res.body.error || 'no answer')
          + (said ? ' (' + said + ')' : '');
        abShowDetail(fbId, res.body);
        // Test tracker records a verdict on the saved session too: keep the Session block honest
        if (target === 'tracker') return abRefreshSessionCard();
      });
  }).catch(err => {
    if (String(err && err.message) === 'signed out') return;
    fb.className = 'ab-fb ab-bad';
    fb.textContent = 'could not reach the daemon';
  });
}
// Settings > Watcher > session cookie: Test sends the typed value (or the saved one when blank) in ONE
// search and saves nothing; the answer is in plain words.
function abTestAbs() {
  const fb = document.getElementById('ab-test-abs-fb');
  const btn = document.getElementById('ab-test-abs');
  const urlBox = document.querySelector('[data-setting="abs_url"] input');
  const tokenBox = document.querySelector('[data-setting="abs_token"] input[type=password]');
  fb.className = 'ab-fb';
  fb.textContent = 'testing...';
  btn.disabled = true;
  fetch('/api/abs/test', {method:'POST', headers:{'Content-Type':'application/json'},
                          body: JSON.stringify({url: urlBox ? urlBox.value : '',
                                                token: tokenBox ? tokenBox.value : ''})})
    .then(r => {
      if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
      return r.json().then(body => ({ok: r.ok && body.ok, message: body.message || ''}));
    })
    .then(res => {
      fb.className = 'ab-fb ' + (res.ok ? 'ab-good' : 'ab-bad');
      fb.textContent = res.message;
      btn.disabled = false;
    })
    .catch(() => {
      fb.className = 'ab-fb ab-bad';
      fb.textContent = 'could not reach the daemon';
      btn.disabled = false;
    });
}

async function abRebuildAudit() {
  const btn = document.getElementById('ab-rebuild-check');
  const fb = document.getElementById('ab-rebuild-fb');
  const out = document.getElementById('ab-rebuild-result');
  btn.disabled = true;
  out.textContent = '';
  fb.textContent = 'Checking every published book. This can take a while on a large library...';
  try {
    const response = await fetch('/api/library/rebuild', {headers:{'Accept':'application/json'}});
    if (response.status === 401) { location.href = '/login'; return; }
    if (!response.ok) throw new Error('status ' + response.status);
    const report = await response.json();
    const bad = report.offenders || [];
    if (!bad.length) {
      fb.textContent = 'Every published book is self-describing.';
      return;
    }
    fb.textContent = bad.length + ' of ' + report.published
      + ' published books could not rebuild on their own:';
    for (const entry of bad) {
      const line = document.createElement('div');
      line.textContent = entry.path + ' - ' + entry.problems.join(', ');
      out.appendChild(line);
    }
  } catch {
    fb.textContent = 'Could not run the check. Refresh Settings and try again.';
  } finally {
    btn.disabled = false;
  }
}

async function abSnapshotNow() {
  const btn = document.getElementById('ab-snapshot');
  const fb = document.getElementById('ab-snapshot-feedback');
  btn.disabled = true;
  fb.textContent = 'Saving and checking the snapshot…';
  try {
    const response = await fetch('/api/backup/now', {method:'POST',
      headers:{'Content-Type':'application/json'}, body:'{}'});
    if (response.status === 401) { location.href = '/login'; return; }
    const result = await response.json();
    if (result.html) document.getElementById('ab-restore').innerHTML = result.html;
    if (result.status) document.getElementById('ab-backup-status').textContent = result.status;
    fb.textContent = result.ok ? 'Saved ' + result.file : result.error;
  } catch {
    fb.textContent = 'Could not confirm the snapshot. Refresh Settings to check before trying again.';
  } finally {
    btn.disabled = false;
  }
}

function abTestSession() {
  const fb = document.getElementById('ab-test-session-fb');
  const btn = document.getElementById('ab-test-session');
  const input = document.querySelector('[data-setting="tracker_session"] input[type=password]');
  fb.className = 'ab-fb';
  fb.textContent = 'testing once...';
  btn.disabled = true;
  fetch('/api/watcher/test-session', {method:'POST', headers:{'Content-Type':'application/json'},
                                      body: JSON.stringify({session: input ? input.value : ''})})
    .then(r => {
      if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
      return r.json().then(body => ({ok: r.ok && body.ok, body: body}));
    })
    .then(res => {
      fb.className = 'ab-fb ' + (res.ok ? 'ab-good' : 'ab-bad');
      fb.textContent = res.body.message || res.body.error || 'no answer';
      // a typed cookie that is not the saved one: the server compared the two and worded it in the message
      // the Test may have recorded a verdict (a pass or a rejection): redraw the Session block from it
      return abRefreshSessionCard();
    })
    .catch(err => {
      if (String(err && err.message) === 'signed out') return;
      fb.className = 'ab-fb ab-bad';
      fb.textContent = 'could not reach the daemon';
    })
    .finally(() => { btn.disabled = false; });
}
// Settings > Watcher > Session: after a Test, re-fetch the status the block was drawn from and redraw its
// tile (dot, word, subtitle) and its Connection row in place. Nothing else on the page is touched, and a
// failed refresh leaves the card as it was (the Test's own answer is already in its feedback line).
function abRefreshSessionCard() {
  return fetch('/api/watcher').then(r => {
    if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
    return r.ok ? r.json() : null;
  }).then(s => {
    const card = s && s.session_card;
    const tile = document.getElementById('ab-tile-session');
    if (!card || !tile) return;
    tile.classList.remove('ab-ov-green', 'ab-ov-amber', 'ab-ov-red', 'ab-ov-done');
    tile.classList.add('ab-ov-' + card.status);
    if (card.status === 'green') tile.classList.add('ab-ov-done');
    tile.dataset.status = card.status;
    const word = tile.querySelector('.ab-ov-word');
    if (word) word.textContent = card.word;
    const sub = tile.querySelector('.ab-ov-sub');
    if (sub) sub.textContent = card.subtitle;
    tile.querySelectorAll('.ab-watch-grid dt').forEach(dt => {
      if (dt.textContent !== 'Connection' || !dt.nextElementSibling) return;
      const dd = dt.nextElementSibling;
      dd.textContent = '';
      if (card.warn) {
        const span = document.createElement('span');
        span.className = 'warn';
        span.textContent = card.connection;
        dd.appendChild(span);
      } else {
        dd.textContent = card.connection;
      }
    });
  }).catch(err => { if (String(err && err.message) === 'signed out') throw err; });
}
// ---- Settings > Watcher: fill the tracker fields from the preset file (the server checks the whole file first)
function abPresetCancel() {
  document.getElementById('ab-preset-confirm').hidden = true;
  document.getElementById('ab-preset-fb').textContent = '';
}
function abPreset(overwrite) {
  const fb = document.getElementById('ab-preset-fb');
  const confirmBox = document.getElementById('ab-preset-confirm');
  fb.className = 'ab-fb';
  fb.textContent = 'filling...';
  fetch('/api/watcher/preset', {method:'POST', headers:{'Content-Type':'application/json'},
                                body: JSON.stringify({overwrite: overwrite === true})})
    .then(r => {
      if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
      return r.json().then(body => ({status: r.status, ok: r.ok, body: body}));
    })
    .then(res => {
      if (res.status === 409 && res.body.needs_confirm) {
        fb.textContent = '';
        document.getElementById('ab-preset-confirm-text').textContent =
          'This replaces what is set now in: ' + (res.body.replace || []).join(', ') + '. Nothing is saved until you say so.';
        confirmBox.hidden = false;
        return;
      }
      confirmBox.hidden = true;
      if (!res.ok) { fb.className = 'ab-fb ab-bad'; fb.textContent = res.body.error || 'that did not work'; return; }
      const n = (res.body.filled || []).length + (res.body.replaced || []).length;
      fb.className = 'ab-fb ab-good';
      fb.textContent = 'filled ' + n + ' field' + (n === 1 ? '' : 's') + ' from "' + res.body.label + '" - now paste your session cookie value';
      setTimeout(() => { location.reload(); }, 1200);
    })
    .catch(err => {
      if (String(err && err.message) === 'signed out') return;
      fb.className = 'ab-fb ab-bad';
      fb.textContent = 'could not reach the daemon';
    });
}
// ---- Settings > Watcher: Check IP - which address would the tracker see (never contacts the tracker)
function abCheckIp() {
  const fb = document.getElementById('ab-checkip-fb');
  const row = document.getElementById('ab-checkip-row');
  const box = document.getElementById('ab-checkip-ip');
  fb.className = 'ab-fb';
  fb.textContent = 'checking...';
  row.hidden = true;
  fetch('/api/watcher/check-ip', {method:'POST', headers:{'Content-Type':'application/json'}, body: '{}'})
    .then(r => {
      if (r.status === 401) { location.href = '/login'; throw new Error('signed out'); }
      return r.json();
    })
    .then(body => {
      fb.className = 'ab-fb ' + (body.ok && body.guard !== 'blocked' ? 'ab-good' : 'ab-bad');
      fb.textContent = body.message || body.error || 'no answer';
      if (body.ip) { box.value = body.ip; row.hidden = false; box.focus(); box.select(); }
    })
    .catch(err => {
      if (String(err && err.message) === 'signed out') return;
      fb.className = 'ab-fb ab-bad';
      fb.textContent = 'could not reach the daemon';
    });
}
function abCopyIp() {
  const box = document.getElementById('ab-checkip-ip');
  const fb = document.getElementById('ab-checkip-fb');
  box.focus();
  box.select();
  const done = () => { fb.className = 'ab-fb ab-good'; fb.textContent = 'copied ' + box.value; };
  if (navigator.clipboard && window.isSecureContext) {
    navigator.clipboard.writeText(box.value).then(done, () => { if (document.execCommand('copy')) done(); });
  } else if (document.execCommand('copy')) {
    done();
  }
}
"""


def render_discover(state, tab: str = "search", title: str = "", author: str = "", result: dict | None = None,
                    genre: str = "", narrator: str = "") -> str:
    """Discover books: the search form with the recommendations under it (one screen). A typed
    query runs one catalog search and its results replace the recommendations. tab="wishlist"
    renders the separate Wishlist page (the library page's rail, no watcher: falls back to search).
    ``genre`` (a category slug) selects a category chip: the page is the shell with that category pending, for
    the script to fill from the job endpoint. An unknown slug selects nothing, and a typed search wins."""
    if tab == "wishlist" and not watcher_mod.configured():
        tab = "search"  # no wishlist surface without the watcher: land on Discover books
    if tab == "wishlist":
        body = _discover_wishlist_body(state)
        page_title, active = "Wishlist", "wishlist"
    else:
        page_title, active = "Discover books", "discover"
        genre = discover_mod.genre_key(genre)
        people = discover_mod.library_people(state)  # the From your library select, read once per page
        if result is None and genre and not (title or author or narrator):
            body = _discover_search_body({"title": "", "author": "", "narrator": ""}, pending=True,
                                         genre=genre, people=people)
        elif result is None and (title or author or narrator):
            # P7: the page is the shell; the search runs in a worker the script asks for (DISCOVER_JOB_ROUTE)
            body = _discover_search_body({"title": discover_mod.query_text(title),
                                          "author": discover_mod.query_text(author),
                                          "narrator": discover_mod.query_text(narrator)}, pending=True,
                                         people=people)
        elif result is not None and (result.get("title") or result.get("author") or result.get("narrator")
                                     or title or author or narrator):
            body = _discover_search_body(result, people=people)
        else:
            body = (_discover_search_body({"title": "", "author": "", "narrator": ""}, people=people)
                    + _discover_recs_body(state))
        body += _discover_book_modal()
    return _discover_shell(state, page_title, body, DISCOVER_PAGE_SRC, active,
                           top_right=_download_wishlist_button(state))


def render_wishlist_unavailable(state) -> str:
    """/wishlist and /discover/wishlist before the tracker is set up (2026-12-25-ux-9): the wishlist is the
    list the watcher searches the tracker for, so it is not there yet. The page says so, names the step 4
    boxes still empty, and links to them - it is not the Library page, which read as the wishlist having
    gone."""
    missing = wizard_mod.tracker_missing()
    still = f" Still empty: {_html(', '.join(missing))}." if missing else ""
    body = (
        '<div class="ab-hintbox" id="ab-wl-unavailable" role="status">'
        "<b>The wishlist needs your tracker.</b> "
        "Your wishlist is the list of books Audiobind searches your tracker for, so it opens once the "
        f"tracker settings are filled in.{still} Your library is not affected.</div>"
        '<div class="ab-acct-row">'
        f'<a class="btn ab-save" id="ab-wl-setup" href="{wizard_mod.PATH}?step=4">Finish tracker setup</a>'
        '<a class="btn" id="ab-wl-library" href="/?status=all">Back to the Library</a></div>'
    )
    return _discover_shell(state, "Wishlist not set up yet", body, DISCOVER_PAGE_SRC)


def _download_wishlist_button(state) -> str:
    """The top-bar button on Wishlist and Discover books: download the wishlist now. It is the same action
    as Settings > Watcher's button (a POST to /api/watcher with action=run), so the two can never disagree;
    the label names the outcome and the title says a cycle still obeys the caps. Nothing is drawn when no
    watcher is configured, and the button is disabled while one is paused or already running."""
    if not watcher_mod.configured():
        return ""
    try:
        status = watcher_mod.WATCHER.status(state)
    except Exception:  # noqa: BLE001 - a status that cannot be read hides the shortcut, never the page
        return ""
    can_run = status.get("enabled") and not status.get("paused") and not status.get("busy")
    label = "Checking&hellip;" if status.get("busy") else "Download wishlist"
    running = 'data-cycle-running="1" ' if status.get("busy") else ""
    return (
        '<button class="btn" type="button" id="ab-toprun" data-on-click="abCycle(this)"'
        f'{" disabled" if not can_run else ""} '
        f'{running}'
        'title="Download wishlist: start one watcher cycle now. It searches for the books on your '
        'wishlist and adds what it finds, within your download caps and pacing.">'
        f"{label}</button>"
    )


def _discover_shell(state, page_title: str, body: str, script_src: str, active: str = "",
                    top_right: str = "") -> str:
    """The rail, the top bar and one content column (the Discover books page's frame; the Set up downloading
    wizard uses it too). ``body`` goes in as it is; ``script_src`` is the hashed path of the page's own script asset."""
    counts = state.counts()
    rc = rail_counts(state, counts)
    return DISCOVER_PAGE.format(
        **_rail_view_marks(None),
        signout=signout_html(state),
        styles_href=STYLES_HREF,
        nav_src=NAV_SRC,
        page_src=script_src,
        version=__version__,
        page_title=page_title,
        rail_total=sum(counts.values()),
        rail_attention_count=rc["attention"],
        rail_attention_alert=_alert_class(rc["attention"]),
        series_item=_series_rail_item(_series_shelf(state, refresh=False)["missing_total"]),
        discover_item=_discover_rail_item(state, active=active),
        library=_breakable_path(CONFIG.host_library or str(CONFIG.library_root)),
        library_attr=_attr(CONFIG.host_library or str(CONFIG.library_root)),
        output=_breakable_path(CONFIG.host_output or str(CONFIG.output_root)),
        output_attr=_attr(CONFIG.host_output or str(CONFIG.output_root)),
        disc_body=body,
        top_right=top_right,
    )


# ---------------------------------------------------------------------------- Set up downloading
def _wizard_open_button(hidden: bool = False, note: str = "", secondary: bool = False) -> str:
    """The way into the guided setup: Settings > Watcher (above the fields) and the Library page's first-run
    checklist. Hidden while the one-time card (which carries the same link) is showing; dismissing the card
    shows it. ``note`` replaces the line beside the button (the default talks about the fields below it, which
    only the Watcher tab has); ``secondary`` drops the filled look when another button leads."""
    note = note or "A short guide, one question at a time. It fills in the same fields as below."
    return (
        f'<div class="ab-acct-row ab-wiz-open"{" hidden" if hidden else ""}>'
        f'<a class="btn{"" if secondary else " ab-save"}" id="ab-wiz-open" href="{wizard_mod.PATH}">'
        "Set up downloading</a>"
        f'<span class="ab-acct-who">{note}</span>'
        "</div>"
    )


def _split_long_paragraph(text: str, limit: int = 380) -> list[str]:
    """Audible often sends the whole description as ONE paragraph. Break it at sentence
    boundaries into readable blocks; a single 3,000-character wall is not readable text."""
    if len(text) <= limit:
        return [text]
    sentences = re.split(r"(?<=[.!?])\s+", text)
    blocks: list[str] = []
    current = ""
    for sentence in sentences:
        if current and len(current) + len(sentence) + 1 > limit:
            blocks.append(current.strip())
            current = sentence
        else:
            current = f"{current} {sentence}".strip() if current else sentence
    if current.strip():
        blocks.append(current.strip())
    return blocks


def _dedupe_paragraphs(paragraphs: list[str], summary: str = "") -> list[str]:
    """Audible descriptions repeat one promotional paragraph verbatim, and the summary is usually
    that same paragraph again. The summary already sits above the description as the lede, so a
    paragraph that repeats it is dropped rather than shown twice."""
    def key(text: str) -> str:
        return " ".join(text.lower().split())

    lede = key(summary)
    seen: set[str] = {lede} if lede else set()
    kept: list[str] = []
    for chunk in paragraphs:
        normalised = key(chunk)
        if normalised in seen:
            continue
        # the description sometimes carries the lede with extra trailing copy
        if lede and (normalised.startswith(lede[:60]) or lede.startswith(normalised[:60])):
            continue
        seen.add(normalised)
        kept.append(chunk)
    return kept


def _wizard_card(state) -> str:
    """The one-time, dismissible "Fetch books too?" card, on Settings > Watcher (LIBRARY-REDESIGN moved it off
    the Library page, which keeps one line pointing here). Not shown once it was answered, nor while a tracker
    is already set up. "No, just my library" stores the answer: the card never returns."""
    if not wizard_mod.card_visible(state, watcher_mod.configured()):
        return ""
    lead = "Your library is being scanned." if CONTROL.scanning else "Your library is set up."
    return (
        '<section class="ab-wizcard" id="ab-wizcard" aria-labelledby="ab-wizcard-head">'
        '<div class="ab-wizcard-text"><b id="ab-wizcard-head">Fetch books too?</b> '
        f"{lead} Do you also want Audiobind to fetch books for you?</div>"
        '<div class="ab-acct-row">'
        f'<a class="btn ab-save" id="ab-wizcard-yes" href="{wizard_mod.PATH}">Set up downloading</a>'
        '<button class="btn" type="button" id="ab-wizcard-no" data-on-click="abWizardDismiss()">No, just my '
        'library</button>'
        '<span class="ab-fb" id="ab-wizcard-fb" role="status"></span></div></section>'
    )


#: the setup tiles' Check buttons (POST {"tile": "library" | "incoming"})
OVERVIEW_CHECK_ROUTE = "/api/overview/check"

#: the words beside a tile's dot, so its state never rests on colour alone
OVERVIEW_WORDS = {overview_mod.GREEN: "Ready", overview_mod.AMBER: "Needs a look",
                  overview_mod.RED: "Not set"}


def _tile_check(key: str, label: str, what: str) -> str:
    """A tile's Check button (container-set values cannot be saved here, only checked)."""
    return (f'<div class="ab-ov-row"><button class="btn" type="button" id="ab-ov-check-{key}" '
            f"data-on-click=\"abOvCheck(this, '{key}')\">{label}</button>"
            f'<span class="ab-fb ab-ov-result" id="ab-ov-result-{key}" role="status">{what}</span></div>')


def _tile_save(box_id: str) -> str:
    """A tile's own Save: posts only the changed settings inside ``box_id`` (abSaveTile). A plain button, so
    the form's one Save settings stays the only submit and the only filled button."""
    return (f'<div class="ab-ov-row"><button class="btn" type="button" id="{box_id}-save" '
            f"data-on-click=\"abSaveTile('{box_id}')\">Save</button>"
            f'<span class="ab-fb ab-ov-result" id="{box_id}-fb" role="status"></span></div>')


def _tile_steps(*items: str) -> str:
    return '<ol class="ab-ov-steps">' + "".join(f"<li>{item}</li>" for item in items) + "</ol>"


def render_tiles(group: str, tiles: list[dict]) -> str:
    """One tab's numbered tiles. Each tile dict carries ``key``, ``number``, ``name``, ``status``,
    ``subtitle`` and ``body`` (its fields, opened in place behind the disclosure), and may carry ``open``
    (drawn unfolded, e.g. when a link on the page points at a field inside it). The numbers come from the
    tile dicts (``overview.numbered``), which restart at 1 for every tab. Built with f-strings, never inside a
    ``.format()`` template. A green tile stays on the page, dimmed."""
    items = []
    for tile in tiles:
        key, status = tile["key"], tile["status"]
        done = " ab-ov-done" if status == overview_mod.GREEN else ""
        items.append(
            f'<li class="ab-ov-tile ab-ov-{status}{done}" id="ab-tile-{key}" data-tile="{key}" '
            f'data-status="{status}">'
            f'<details{" open" if tile.get("open") else ""}><summary>'
            f'<span class="ab-ov-n" aria-hidden="true">{tile["number"]}</span>'
            '<span class="ab-ov-name"><span class="ab-ov-dot" aria-hidden="true"></span>'
            f'{_html(tile["name"])}'
            f' <span class="ab-ov-word">{OVERVIEW_WORDS[status]}</span></span>'
            f'<span class="ab-ov-sub">{_html(tile["subtitle"])}</span>'
            '<span class="ab-ov-chev" aria-hidden="true"></span>'
            f'</summary><div class="ab-ov-body" id="ab-tile-{key}-body">{tile["body"]}</div></details></li>'
        )
    return f'<ol class="ab-ov-tiles" data-tiles="{group}">{"".join(items)}</ol>'


def render_optional(group: str, summary: str, body: str) -> str:
    """A tab's one unnumbered Optional group: quieter, collapsed, below the tiles."""
    return (f'<details class="ab-ov-opt" id="ab-opt-{group}"><summary>Optional '
            f'<small>{_html(summary)}</small></summary>'
            f'<div class="ab-ov-body" id="ab-opt-{group}-body">{body}</div></details>')


def _scan_dry_switch(preview: bool) -> str:
    """Settings > Library > Scanning: the library dry run. A state you flip (POST /api/control), not a
    setting, so it is not in the form's data-setting set; it flips in place, without a reload."""
    return (
        '<div class="ab-setting ab-ov-dry">'
        '<span class="ab-setting-label">Dry run</span>'
        '<div class="ab-setting-hint" id="ab-scan-dry-note">When on, conversions are planned without writing '
        "files.</div>"
        f'<div class="ab-ov-row"><button class="btn dry{" on" if preview else ""}" type="button" '
        'id="ab-scan-dry" '
        f'aria-pressed="{str(preview).lower()}" aria-describedby="ab-scan-dry-note" '
        'data-on-click="abTileDry(this)">Preview library conversions <span class="ab-switch"></span></button>'
        '<span class="ab-fb ab-ov-result" id="ab-scan-dry-fb" role="status"></span></div></div>'
    )


_BACKUP_HELP = "Check free space and write permissions in the state folder."


def _restore_section(state, files):
    def when(at):
        return time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(at))

    pending = backups.pending_restore()
    last = state.get_meta("restore_last")
    parts = []
    if pending:
        parts.append(
            '<p role="status">Restore staged: restart Audiobind to apply it. '
            f'Staged {when(pending["staged_at"])}, expires {when(pending["expires_at"])}. '
            f'{_html(pending["source_name"])} '
            '<button type="button" class="btn" data-on-click="abRestore()">Cancel staged restore</button></p>'
        )
    if last:
        if last["ok"]:
            message = (f'Database restored from {last["file"]} at {when(last["at"])}. '
                       f'Previous database kept as {last["pre_restore"]}.')
        elif last.get("skipped"):
            message = f'Restore skipped: {last["skipped"]}. Stage a snapshot again.'
        else:
            message = last["error"]
        parts.append("<p>" + _html(message) + "</p>")
    for item in files:
        name = item["name"]
        parts.append(f'<p>{_html(name)} ({item["size"] / 1024:,.1f} KiB) '
                     f'<button type="button" class="btn" data-name="{_attr(name)}" '
                     'data-on-click="abRestoreAsk(this)">Restore</button></p>')
    return "".join(parts)


def _backup_status(state, files) -> str:
    last = state.get_meta("backup_last")
    failure = state.get_meta("backup_last_error")
    when = "never"
    if last:
        when = time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(last["at"]))
        when += f' ({last["size"] / 1024:,.1f} KiB)'
    total = sum(item["size"] for item in files)
    status = f"Last successful snapshot: {when}. Stored snapshots: {len(files)} ({total / 1024:,.1f} KiB)."
    if failure:
        status += f' Last error: {failure["error"]}. {_BACKUP_HELP}'
    return status


def _library_tab(state, books: int, fields: dict[str, str]) -> str:
    """Settings > Library: 1 Output folder, 2 Publishing rules, 3 Scanning, then the Optional group.
    ``fields`` are the existing setting controls (data-setting wrappers), keyed by setting."""
    edit = "Docker &rarr; Audiobind &rarr; Edit"
    bodies = {
        "output": _tile_steps(
            f"In Unraid open {edit} and set <b>Output path</b> to the share your player reads "
            '<span class="ab-ov-why">&mdash; finished books are saved there and nowhere else.</span>',
            "Keep it a different folder from the Library path "
            '<span class="ab-ov-why">&mdash; the library is read-only and never receives output.</span>',
            "Press Apply, then Check "
            '<span class="ab-ov-why">&mdash; you learn now, not after an hour of encoding, whether the '
            "container can create files there.</span>",
        ) + _tile_check("library", "Check: write and delete a test file",
                        "Creates one hidden test file and removes it. No book is touched."),
        "publishing": (
            fields["profile"] + fields["output_format"] + fields["audio_bitrate"]
            + _tile_save("ab-tile-publishing-body")
            + '<p class="ab-ov-why">New conversions follow these; books already converted are not '
            "touched.</p>"
            + render_library_section(hardcover=False)
        ),
        "scanning": (
            fields["scan_interval"] + fields["nice"] + fields["manual_workers"] + fields["manual_queue_max"]
            + _tile_save("ab-tile-scanning-body")
            + _scan_dry_switch(CONTROL.dry_run)
        ),
        "audiobookshelf": (
            _watch_text("abs_url", "Audiobookshelf address", "http://172.17.0.1:13378",
                        hint="Where your Audiobookshelf runs. Audiobind sits inside the VPN "
                             "container, whose firewall blocks the LAN, so a service on this same "
                             "NAS is http://172.17.0.1:&lt;its port&gt;. Leave both boxes blank to "
                             "ignore it.")
            + _watch_secret("abs_token", "API token")
            + _tile_save("ab-tile-abs-body")
            + '<div class="ab-ov-row"><button class="btn" type="button" id="ab-test-abs" '
            'data-on-click="abTestAbs()">Test</button>'
            '<span class="ab-fb" id="ab-test-abs-fb" role="status"></span></div>'
            + '<p class="ab-ov-why">Audiobind asks Audiobookshelf to scan as soon as a book is '
            "published, so the new file appears at once instead of after the delete and publish sit "
            "apart. Make a token in ABS under Settings &rarr; Users &rarr; your user &rarr; API Tokens."
            "</p>"
        ),
    }
    tiles = [{**tile, "body": bodies[tile["key"]]}
             for tile in overview_mod.library_tab_tiles(books, CONTROL.dry_run)]
    optional = (
        fields["auto_convert"] + fields["runtime_delta"] + _tile_save("ab-opt-library-body")
        + '<details class="ab-setting"><summary>Match tiers and player compatibility</summary>'
        '<p>High means the title and author strongly match an Audible edition. Medium means the match '
        'has weaker evidence. Low matches, mixed collections and books without a match need review.</p>'
        '<p>Audiobookshelf and Plex can read the chapter marks in MP3s. Apple Music and iTunes '
        'need M4B for chapter marks.</p></details>'
        + _hardcover_section()
        + _index_section()
        + '<div class="ab-setting"><p class="ab-setting-hint">Reset uses the values from the container '
        'environment for conversion, scanning, Audible store and Watcher schedules, limits and '
        'guard.</p>'
        '<button class="btn ab-reset-general" type="button" data-on-click="abResetSettings()">'
        'Reset conversion, scanning, catalog and Watcher limits and guard</button>'
        '<span class="ab-fb" id="ab-reset-general-fb" role="status"></span></div>'
    )
    return (
        '<section class="ab-ov ab-ov-settings" aria-label="Library settings">'
        + render_tiles("library", tiles)
        + '<section id="ab-backups"><h3>Backups</h3>'
        + fields["backup_enabled"] + fields["backup_keep"] + _tile_save("ab-backups")
        + '<p id="ab-backup-status">' + _html(_backup_status(state, backups.list_snapshots())) + '</p>'
        + '<div id="ab-restore">' + _restore_section(state, backups.list_snapshots()) + '</div>'
        + '<button type="button" class="btn" id="ab-snapshot" data-on-click="abSnapshotNow()">'
        'Snapshot now</button> <span id="ab-snapshot-feedback" role="status"></span></section>'
        + '<section id="ab-rebuild"><h3>Rebuild audit</h3>'
        '<p class="ab-ov-why">Audiobookshelf keeps its own copy of your library details. If that is ever '
        'lost, each book has to describe itself from its own folder. This checks that every published '
        'book still has its audio file with a title and author, a cover image and a readable '
        'details file. It only looks; nothing is changed.</p>'
        '<button type="button" class="btn" id="ab-rebuild-check" data-on-click="abRebuildAudit()">'
        'Check library files</button> <span class="ab-fb" id="ab-rebuild-fb" role="status"></span>'
        '<div id="ab-rebuild-result"></div></section>'
        + render_optional("library", "match threshold, edition tolerance, Hardcover evidence, reset",
                          optional)
        + "</section>"
        + '<p class="ab-setting-hint">Changes take effect on the next scan or conversion. '
        'Existing output files stay as they are.</p>'
    )


def _advanced_tab(region_field: str) -> str:
    """Settings > Advanced: no numbered tiles, one Optional group - the Audible store and, when the
    acquisition source is shown, the container-only values (all of them are the tracker's)."""
    container = "" if ACQUISITION_HIDDEN else _container_only_section()
    return (
        '<section class="ab-ov ab-ov-settings" aria-label="Advanced settings">'
        + render_optional("advanced",
                          "Audible store" + ("" if ACQUISITION_HIDDEN else ", set in the container"),
                          region_field + _tile_save("ab-opt-advanced-body") + container)
        + "</section>"
    )


def _account_tab(state) -> str:
    """Settings > Account: the existing forms, unchanged, as one unnumbered card (they are not a sequence)."""
    return (f'<div class="ab-ov-card">{render_account_section(state)}{render_api_keys_section(state)}'
            f'{SIGNOUT_PANEL_HTML}</div>')


def _watcher_tab(state) -> str:
    """Settings > Watcher: the status header and the tiles (render_watcher_section). With ACQUISITION_HIDDEN
    the acquisition source is not rendered at all: one plain line instead."""
    if ACQUISITION_HIDDEN:
        return f'<p class="ab-ov-hidden" id="ab-acq-hidden">{_html(ACQUISITION_HIDDEN_LINE)}</p>'
    return render_watcher_section(state)


def render_setup_line(books: int) -> str:
    """The Library page's one Settings line: shown only when an Output folder / Publishing rules tile is not
    green, naming the first such tile and linking to it. Empty otherwise (the tiles live on Settings)."""
    gap = overview_mod.setup_gap(books)
    if gap is None:
        return ""
    name, subtitle = gap["name"], gap["subtitle"]
    text = subtitle if subtitle.startswith(name) else f"{name}: {subtitle}"
    return (f'<p class="ab-ov-line" id="ab-ov-line"><span class="ab-ov-dot ab-ov-{gap["status"]}" '
            f'aria-hidden="true"></span>{_html(text)} &middot; '
            f'<a href="/settings?tab=library#ab-tile-{gap["key"]}">Open Settings</a></p>')


def _wizard_indicator(step: int, mode: str) -> str:
    """Start · 1 How books arrive · 2 Download client · 3 The address the tracker sees ·
    4 Your tracker · Done. The one shown is marked. After a route is chosen, show only the steps on that
    route."""
    reachable = mode == wizard_mod.MODE_TRACKER
    short = mode in (wizard_mod.MODE_LIBRARY, wizard_mod.MODE_FILES)
    items = []
    steps = list(wizard_mod.STEPS) + [(wizard_mod.DONE, "Done")]
    if short:
        first_two = [s for s in wizard_mod.STEPS if s[0] in (wizard_mod.FIRST_STEP, 1)]
        steps = first_two + [(wizard_mod.DONE, "Done")]
    for number, name in steps:
        glyph = "&#10003;" if number == wizard_mod.DONE else str(number)
        label = f'<span class="ab-wiz-n" aria-hidden="true">{glyph}</span> {_html(name)}'
        spoken = wizard_mod.INDICATOR_LABELS.get(number)
        if spoken:
            # one word stands for the whole step: the bubble is that word (readable, not hidden), so the
            # visible text, the link text and the accessible name are the same string
            label = f'<span class="ab-wiz-n">{_html(spoken)}</span>'
        target = "done" if number == wizard_mod.DONE else str(number)
        if number == step == 1 and short:
            items.append(f'<li class="ab-done">{label}</li>')
        elif number == step:
            items.append(f'<li class="ab-on" aria-current="step">{label}</li>')
        elif number == wizard_mod.DONE and short and step == 1:
            items.append(f'<li class="ab-on" aria-current="step">{label}</li>')
        elif number in (wizard_mod.FIRST_STEP, 1) or (
                reachable and (number in wizard_mod.BUILT or number == wizard_mod.DONE)):
            klass = "ab-done" if number < step else "ab-ahead"
            name_attr = f' aria-label="{_attr(spoken)}"' if spoken else ""
            href = f"{wizard_mod.PATH}?step={target}"
            items.append(f'<li class="{klass}"><a href="{href}"{name_attr}>{label}</a></li>')
        else:
            items.append(f'<li class="ab-later" aria-disabled="true">{label}</li>')
    return f'<nav aria-label="Set up downloading: the steps"><ol class="ab-wiz-steps">{"".join(items)}</ol></nav>'


#: Step 1's three answers: (value stored, what the person reads, one line under it)
WIZARD_ARRIVALS = (
    (wizard_mod.MODE_LIBRARY, "Only my library: nothing to fetch",
     "Audiobind converts the books that are already in your library. Nothing is downloaded."),
    (wizard_mod.MODE_FILES, "My own downloader, or I copy files into a folder",
     "Audiobind watches one folder and converts what shows up in it, whatever put it there."),
    (wizard_mod.MODE_TRACKER, "A private tracker, through a download client",
     "Audiobind looks for the books on your wishlist at your tracker and hands them to your download client."),
)

#: where the person is told to point the watch folder (the Unraid click path, word for word). The template's
#: own label for it is "Watch folder", so the click path names that and says what it is.
WIZARD_INGEST_MISSING = (
    "In Unraid: Docker \u2192 Audiobind \u2192 Edit \u2192 Show more settings \u2192 <b>Watch folder</b> (the "
    "watch folder) \u2192 pick the folder your downloader finishes audiobooks into \u2192 Apply.")


def _wizard_check(ok: bool | None, text: str, word: str = "", neutral: bool = False) -> str:
    """One line of a status list: a glyph AND words, so the state never rests on colour alone. ``word`` puts
    the state in plain sight ("Ready", "Note"); without it the word is read out to screen readers only.
    ``neutral`` (with ``ok`` None) is a plain fact, not a warning: the same dot, in the muted text colour."""
    glyph, klass, spoken = {True: ("&#10003;", "ab-good", "OK"), False: ("&#10007;", "ab-bad", "Problem"),
                            None: ("&#9679;", "ab-warn", "Note")}[ok]
    if neutral and ok is None:
        klass = "ab-info"
    label = (f'<b class="ab-wiz-word">{_html(word)}</b> ' if word
             else f'<span class="ab-wiz-sr">{spoken}: </span>')
    return (f'<li class="{klass}"><span class="ab-wiz-glyph" aria-hidden="true">{glyph}</span>'
            f'{label}{text}</li>')


def _wizard_fact(ok: bool, label: str, where: str, verdict: str) -> str:
    """One checked thing as three parts a person can read across: what it is (``label``), the value being
    checked (``where``, already HTML: a path in its own ``<code>``) and the verdict. A tick therefore always
    sits beside the value it vouches for. The verdict opens with its state in words ("Ready" or "Problem"),
    so the state never rests on the glyph or the colour alone."""
    glyph, klass, word = ("&#10003;", "ab-good", "Ready") if ok else ("&#10007;", "ab-bad", "Problem")
    return (f'<li class="{klass}"><span class="ab-wiz-glyph" aria-hidden="true">{glyph}</span>'
            f'<dl class="ab-fact"><dt class="ab-fact-label">{_html(label)}</dt>'
            f'<dd class="ab-fact-where">{where}</dd>'
            f'<dd class="ab-fact-verdict"><b class="ab-wiz-word">{word}</b> - {verdict}</dd></dl></li>')


def _fact_path(path: str) -> str:
    """The value half of a fact row: the path in its own ``<code>``, or a plain "not set" when there is none."""
    return f"<code>{_html(path)}</code>" if path else '<span class="ab-fact-none">not set</span>'


#: where the person is told to point the library and output folders (the Unraid click path, word for word).
#: Both fields are always on the template's first screen, so there is no "Show more settings" in these.
WIZARD_LIBRARY_MISSING = (
    "In Unraid: Docker → Audiobind → Edit → <b>Library path</b> → pick the folder your "
    "audiobooks are in → Apply.")
WIZARD_OUTPUT_MISSING = (
    "In Unraid: Docker → Audiobind → Edit → <b>Output path</b> → pick a folder for the "
    "finished books, not your library folder → Apply.")
WIZARD_OUTPUT_READONLY = (
    "In Unraid: Docker → Audiobind → Edit → <b>Output path</b> → set its Access Mode to "
    "Read/Write, or pick another folder → Apply.")


def _folder_rows(folders: dict | None = None) -> tuple[str, bool]:
    """The two folder checks as list rows, and whether both are fine. One function for the Library page's
    first-run checklist and the guide's first step, so the two always say the same sentences. ``folders`` is
    ``overview_mod.first_run_folders()`` (looked up when not given)."""
    folders = folders or overview_mod.first_run_folders()
    lib, out = folders["library"], folders["output"]

    def line(ok: bool, label: str, path: str, text: str, fix: str = "") -> str:
        if ok:
            return _wizard_fact(True, label, _fact_path(path), text)
        return _wizard_fact(False, label, _fact_path(path), f'{text} <span class="ab-first-fix">{fix}</span>')

    if lib["ok"]:
        row1 = line(True, "Library", lib["path"], "Audiobind can read it")
    elif lib["why"] == "unreadable":
        row1 = line(False, "Library", lib["path"], "Audiobind cannot read this folder, so it cannot see the "
                    "books in it. Check the folder's permissions on the server, or pick another folder.",
                    WIZARD_LIBRARY_MISSING)
    else:
        row1 = line(False, "Library", lib["path"], "this folder was not found, so there are no books to "
                    "look at.", WIZARD_LIBRARY_MISSING)
    if out["ok"]:
        row2 = line(True, "Output", out["path"], "wrote a test file and removed it again")
    else:
        said, fix = {
            "unset": ("no output folder is set, so finished books have nowhere to go.",
                      WIZARD_OUTPUT_MISSING),
            "overlap": ("this folder and your library folder overlap. Audiobind never writes into your "
                        "library, so nothing is converted until they are apart.", WIZARD_OUTPUT_MISSING),
            "uncompared": ("this folder could not be compared with your library folder, so it was not "
                           "tested. Audiobind never writes into your library.", WIZARD_OUTPUT_MISSING),
            "missing": ("this folder was not found, so finished books have nowhere to go.",
                        WIZARD_OUTPUT_MISSING),
        }.get(out["why"], ("Audiobind cannot save a file in this folder, so every conversion would fail. It "
                           "may be mounted read-only, full, or owned by someone else.",
                           WIZARD_OUTPUT_READONLY))
        row2 = line(False, "Output", out["path"], said, fix)
    return row1 + row2, bool(lib["ok"] and out["ok"])


def _first_scan_row(state, total: int, folders_ok: bool) -> str:
    """Row 3 of the first-run checklist: amber while a scan is running or none has finished, green with the
    count once one has. A scan that finished and found nothing is amber too: a green tick beside "0 books"
    would say all is well when the person has no books."""
    finished = state.last_run(finished_only=True)
    prog = CONTROL.scan_progress()
    if prog["scanning"]:
        seen = f" {prog['done']} of {prog['total']} books looked at so far." if prog["total"] else ""
        return _wizard_check(None, "The first scan is running." + seen, "Note")
    if not finished:
        tail = ("Press <b>Scan now</b> to start one, or wait: Audiobind scans on its own." if folders_ok
                else "It starts once the two folders above are ready.")
        return _wizard_check(None, "No scan has finished yet. " + tail, "Note")
    when = _fmt_age(max(0, time.time() - finished["finished_at"]))
    if total:
        return _wizard_check(True, f"The first scan finished {when} and found {total} "
                                   f"book{'' if total == 1 else 's'}.", "Ready")
    return _wizard_check(None, f"The first scan finished {when} and found no books in "
                               f"<code>{_html(CONFIG.host_library or str(CONFIG.library_root))}</code>. "
                               f'<span class="ab-first-fix">{WIZARD_LIBRARY_MISSING}</span>', "Note")


def _first_run_checklist(state, total: int) -> str:
    """The Library page's empty state on a fresh install: the two folders, the first scan, and the way into
    the downloading guide. It replaces the Scan and Re-match buttons (there is nothing to scan or re-match).
    Footer: Scan now (only when both folders are fine) leads; Set up downloading is always there."""
    rows, folders_ok = _folder_rows()
    scan_row = _first_scan_row(state, total, folders_ok)
    busy = CONTROL.paused or CONTROL.scanning
    scan_now = (f'<button class="btn ab-save" type="button" id="ab-first-scan" data-on-click="act(\'scan\')"'
                f'{" disabled" if busy else ""}>Scan now</button>') if folders_ok else ""
    open_button = _wizard_open_button(
        note="Optional. A short guide for having Audiobind fetch books for you.", secondary=folders_ok)
    return (
        '<section class="ab-first" id="ab-first" aria-labelledby="ab-first-head">'
        '<h2 class="ab-first-title" id="ab-first-head">Getting started</h2>'
        '<p class="ab-first-lead">Audiobind needs two folders and a first scan before it has books '
        'to show.</p>'
        f'<ul class="ab-wiz-checks ab-first-checks">{rows}{scan_row}</ul>'
        f'<div class="ab-first-foot">{scan_now}{open_button}</div></section>'
    )


def _ingest_overlap_text(overlap: str) -> str:
    return ("It overlaps your library or output folder, so the watch folder is switched off: published books "
            f"would be picked up again. Pick a different folder. <small>({_html(overlap)})</small>")


def _wizard_ingest_status() -> str:
    """Step 1, for "my own downloader" and "a private tracker": is the watch folder there? Reads what ingest
    computes (mounted, readable, no overlap with the library or output folders, how many folders it holds).
    Drawn like the library and output checks of step 0: the label, the path on its own, then the verdict."""
    st = ingest_mod.status()
    lines = []
    if not st["configured"]:
        lines.append(_wizard_fact(False, "Watch folder", _fact_path(""),
                                  "Audiobind has no watch folder yet, so it has nowhere to look for books."))
        if st["half"]:
            lines.append(_wizard_check(None, _html(st["half"])))
        note = (f'<p class="ab-wiz-fix">{WIZARD_INGEST_MISSING}</p>'
                "<p>Applying restarts the container. Open this page again afterwards: it comes back to this step.</p>")
    else:
        where = _fact_path(st["dir"])
        if not st["mounted"]:
            lines.append(_wizard_fact(False, "Watch folder", where, "there is no folder here inside the "
                                      "container: the mount is missing."))
        elif not st["readable"]:
            lines.append(_wizard_fact(False, "Watch folder", where, "Audiobind cannot read it. Check the "
                                      "folder's permissions on the server."))
            if st["overlap"]:
                lines.append(_wizard_check(False, _ingest_overlap_text(st["overlap"])))
        elif st["overlap"]:
            lines.append(_wizard_fact(False, "Watch folder", where, _ingest_overlap_text(st["overlap"])))
        else:
            lines.append(_wizard_fact(True, "Watch folder", where, "Audiobind can read it, and it does not "
                                      "overlap your library or output folder"))
        if st["mounted"] and st["readable"] and st["folders"] is not None:
            n = st["folders"]
            lines.append(_wizard_check(True, f"{n} {'folder' if n == 1 else 'folders'} seen"
                                       + ("." if n else " yet. That is fine: books show up here when your "
                                          "downloader finishes them.")))
        if st["ok"] and not st["running"]:
            lines.append(_wizard_check(None, "Audiobind checked this folder when it started and switched the "
                                       "watch folder off for this run. Restart the container to turn it on."))
        note = "" if st["ok"] else (f'<p class="ab-wiz-fix">{WIZARD_INGEST_MISSING}</p>'
                                    "<p>Applying restarts the container. Open this page again afterwards: it comes "
                                    "back to this step.</p>")
    return ('<div class="ab-hintbox ab-wiz-ingest" id="ab-wiz-ingest"><b>The watch folder</b>'
            f'<ul class="ab-wiz-checks">{"".join(lines)}</ul>{note}</div>')


def _wizard_step1(state, mode: str) -> str:
    """Step 1: how do books arrive? Three answers. "Only my library" closes the flow; "my own downloader" shows the
    ingest folder and finishes; only "a private tracker" goes on to step 2."""
    choices = "".join(
        f'<label class="ab-wiz-choice"><input type="radio" name="ab-arrive" value="{value}"'
        f'{" checked" if value == mode else ""}>'
        f'<span><b>{_html(label)}</b><span class="ab-wiz-sub">{_html(sub)}</span></span></label>'
        for value, label, sub in WIZARD_ARRIVALS
    )
    if mode == wizard_mod.MODE_LIBRARY:
        outcome = ('<div class="ab-hintbox" role="status"><b>Nothing to fetch.</b> Audiobind will convert what is '
                   "already in your library.</div>"
                   '<div class="ab-acct-row"><a class="btn ab-save" id="ab-wiz-done" href="/?status=all">'
                   "Back to the Library</a></div>")
    elif mode == wizard_mod.MODE_FILES:
        outcome = (_wizard_ingest_status()
                   + '<div class="ab-hintbox" role="status"><b>That is all.</b> Audiobind converts every book that '
                   "appears in the watch folder, whatever put it there. You will not see the download steps.</div>"
                   '<div class="ab-acct-row"><a class="btn ab-save" id="ab-wiz-done" href="/?status=all">'
                   "Back to the Library</a></div>")
    elif mode == wizard_mod.MODE_TRACKER:
        outcome = (_wizard_ingest_status()
                   + '<div class="ab-acct-row"><a class="btn ab-save" id="ab-wiz-next" '
                   f'href="{wizard_mod.PATH}?step=2">Next: the download client</a></div>')
    else:
        outcome = ""
    return (
        '<form class="ab-wiz-form" data-on-submit="abWizardMode()" data-prevent-submit novalidate>'
        '<fieldset class="ab-wiz-choices"><legend class="ab-acct-who">Audiobind always converts the books in '
        "your library. How do new books arrive, if any?</legend>" + choices + "</fieldset>"
        '<div class="ab-acct-row"><button class="btn ab-save" type="submit" id="ab-wiz-continue">Continue</button>'
        '<span class="ab-fb" id="ab-wiz-fb" role="status"></span></div></form>'
        f'<div id="ab-wiz-outcome" tabindex="-1" class="ab-wiz-outcome">{outcome}</div>'
    )


def _wizard_field(field_id: str, label: str, control: str, hint: str = "", wrap_attrs: str = "") -> str:
    """One labelled box of step 2. The hint is tied to the control (aria-describedby) so it is read with it."""
    hint_html = f'<div class="ab-setting-hint" id="{field_id}-hint">{hint}</div>' if hint else ""
    return (f'<div class="ab-setting" id="{field_id}-wrap"{wrap_attrs}>'
            f'<label class="ab-setting-label" for="{field_id}">{_html(label)}</label>{hint_html}{control}</div>')


def _wizard_client_info(host: str) -> dict:
    """What step 2's boxes hold for each download client: the saved address, user and category, whether a password
    is saved (never the password), and the keys they are saved under - the Watcher tab's own. The qBittorrent
    address, when none is saved, is the Host the browser used with qBittorrent's usual port."""
    prefill = wizard_mod.default_client_url(host, lambda name: host_accepted(name))
    placeholders = {"qbittorrent": "http://your-server:8080", "deluge": "http://your-server:8112",
                    "transmission": "http://your-server:9091/transmission/rpc", "rtorrent": "scgi://your-server:5000"}
    info = {}
    for kind, label in DOWNLOAD_CLIENTS.items():
        keys = wizard_mod.CLIENT_KEYS[kind]
        url = str(setting_effective(keys["url"]) or "")
        prefilled = kind == "qbittorrent" and not url and bool(prefill)
        info[kind] = {
            "label": label, "keys": keys, "url": prefill if prefilled else url, "prefilled": prefilled,
            "placeholder": placeholders[kind], "has_user": bool(keys["user"]),
            "user": str(setting_effective(keys["user"]) or "") if keys["user"] else "",
            "pass_set": bool(setting_effective(keys["pass"])),
        }
    return info


def _wizard_step2(state, host: str) -> str:
    """Step 2: which download client, and how to sign in to it. Saved under the Watcher tab's own keys; Test
    saves, then runs the tab's client check and answers in plain words."""
    kind = watcher_mod.client_kind()
    info = _wizard_client_info(host)
    now = info[kind]
    options = "".join(
        f'<option value="{_attr(key)}"{" selected" if key == kind else ""}>{_html(label)}</option>'
        for key, label in DOWNLOAD_CLIENTS.items())
    category = str(setting_effective("qbit_category") or wizard_mod.DEFAULT_CATEGORY)
    url_hint = ("The address you open the client's web page (its WebUI) with."
                + (" This is the address you are using to open Audiobind, with qBittorrent's usual port 8080. Change "
                   "it if yours is different." if now["prefilled"] else ""))
    pass_placeholder = "set - leave blank to keep it" if now["pass_set"] else "not set"
    fields = (
        _wizard_field("ab-wiz-client", "Download client",
                      f'<select class="ab-in" id="ab-wiz-client" aria-describedby="ab-wiz-client-hint" '
                      f'data-on-change="abWizardClient(this.value)">{options}</select>',
                      "The program Audiobind hands torrents to. qBittorrent is the usual one.")
        + _wizard_field("ab-wiz-url", "Address (URL)",
                        f'<input type="text" class="ab-in" id="ab-wiz-url" value="{_attr(now["url"])}" '
                        f'placeholder="{_attr(now["placeholder"])}" autocomplete="off" spellcheck="false" '
                        'autocapitalize="none" inputmode="url" aria-describedby="ab-wiz-url-hint">', url_hint)
        + _wizard_field("ab-wiz-user", "User name",
                        f'<input type="text" class="ab-in" id="ab-wiz-user" value="{_attr(now["user"])}" '
                        'autocomplete="off" spellcheck="false" autocapitalize="none" '
                        'aria-describedby="ab-wiz-user-hint">',
                        "The one you sign in to the client's web page with.",
                        wrap_attrs="" if now["has_user"] else " hidden")
        + _wizard_field("ab-wiz-pass", "Password",
                        f'<input type="password" class="ab-in" id="ab-wiz-pass" value="" '
                        f'placeholder="{pass_placeholder}" autocomplete="new-password" spellcheck="false" '
                        'aria-describedby="ab-wiz-pass-hint">'
                        f'<label class="ab-src ab-src-clear" id="ab-wiz-clear-wrap"{"" if now["pass_set"] else " hidden"}>'
                        '<input type="checkbox" id="ab-wiz-clear"> Clear the saved password</label>',
                        "It is saved on the server and never shown here again.")
        + _wizard_field("ab-wiz-category", "Category",
                        f'<input type="text" class="ab-in" id="ab-wiz-category" value="{_attr(category)}" '
                        'autocomplete="off" spellcheck="false" autocapitalize="none" '
                        'aria-describedby="ab-wiz-category-hint">',
                        "The label Audiobind puts on the torrents it adds, so its books stay apart from the rest. "
                        "The test shows whether the client has it and where it saves it.")
    )
    return (
        '<p class="ab-acct-who">Audiobind logs in to your download client to hand it torrents. Fill in the boxes '
        "and press Save and test. Your changes are saved even if the test fails. The test checks your "
        "connection and category without adding torrents.</p>"
        f'<form class="ab-wiz-form" id="ab-wiz-client-form" data-clients="{_attr(json.dumps(info))}" '
        'data-on-submit="abWizardClientTest()" data-prevent-submit novalidate>'
        + fields
        + '<div class="ab-acct-row">'
        '<button class="btn ab-save" type="submit" id="ab-wiz-test">Save and test</button>'
        '<span class="ab-fb" id="ab-wiz-test-fb" role="status"></span></div>'
        '<div class="ab-test-detail" id="ab-wiz-test-fb-detail" tabindex="-1" hidden></div>'
        '<div class="ab-acct-row">'
        f'<a class="btn" id="ab-wiz-back" href="{wizard_mod.PATH}?step=1">Back</a>'
        '<button class="btn ab-save" type="button" id="ab-wiz-continue" '
        'data-on-click="abWizardClientContinue()">'
        "Continue</button></div></form>"
    )


def _session_row_html(state: str) -> str:
    """The Watcher status Connection row: the stored outcome of the last real tracker request, in one of
    three sentences. It is never the egress result - that is the "Address seen" row."""
    text = _html(watcher_mod.SESSION_TEXT.get(state, watcher_mod.SESSION_TEXT["unknown"]))
    return f'<span class="warn">{text}</span>' if state == "rejected" else text


def session_card(state, status: dict | None = None) -> dict:
    """What the Settings > Watcher Session block shows, as data, for the page to redraw in place after a Test
    (AB-SESSION-PROOF): the tile's ``status`` and heading ``word``, its ``subtitle``, and the Connection row's
    ``connection`` sentence (``warn`` when it is drawn as a warning). Built from the same stored outcome the
    page was drawn from (``session_state``) by the same tile function; no request, and no setting's value.
    ``status`` is ``WATCHER.status(state)`` when the caller already has it."""
    set_effective(state)
    status = status or watcher_mod.WATCHER.status(state)
    tile = next(t for t in overview_mod.watcher_tab_tiles(status) if t["key"] == "session")
    session = status["session_state"]
    return {"state": session, "status": tile["status"], "word": OVERVIEW_WORDS[tile["status"]],
            "subtitle": tile["subtitle"],
            "connection": watcher_mod.SESSION_TEXT.get(session, watcher_mod.SESSION_TEXT["unknown"]),
            "warn": session == "rejected"}


def _wizard_address_box(view: dict) -> str:
    """Step 3's finding: the address the tracker sees, when it was checked, and whether it is the one
    the session was made for. ``view`` is ``wizard.address_view``. Drawn by the page and by Check
    again's answer. ``data-auto`` asks the page to check once by itself when nothing was ever checked."""
    ip_html = f'<code class="ab-wiz-ip">{_html(view["ip"])}</code>'
    expected_html = f'<code class="ab-wiz-ip">{_html(view["expected"])}</code>'
    lines = []
    if view["at"] is None:
        lines.append(_wizard_check(None, "Not checked yet. Audiobind is checking now; this can take a few "
                                         "seconds."))
    elif view["failed"]:
        fix = ("Check that your tracker proxy is running." if view["proxy"] else
               "Check this container's internet connection.")
        lines.append(_wizard_check(False, (
            "Audiobind could not find out its address: neither address lookup answered. "
            f"{fix} You can still go on; this does not stop the setup.")))
    else:
        how = "through your tracker proxy" if view["proxy"] else "straight from this container, with no proxy"
        lines.append(_wizard_check(True, f"Audiobind's requests to your tracker leave from {ip_html}, "
                                         f"{how}."))
    verdict = view["verdict"]
    if verdict == "match":
        lines.append(_wizard_check(True, "That is the address you said your tracker session was created for, "
                                         "so the two match."))
    elif verdict == "mismatch":
        lines.append(_wizard_check(False, (
            f"The allowed IP is {expected_html}, but your requests leave from {ip_html}. "
            "Until the two match, Audiobind does not contact your tracker. "
            "If you intend to use this address, go to Settings &rarr; Watcher &rarr; Optional, set "
            "&ldquo;Only reach the tracker from one IP&rdquo; "
            f"to {ip_html} and save. Return to the guide. Create a session for this address and paste it in "
            "the next step.")))
    elif verdict == "home":
        lines.append(_wizard_check(False, (
            "That is your home connection, so Audiobind will not contact your tracker from it. Send "
            "Audiobind through your VPN (the tracker proxy) and check again.")))
    elif verdict == "unset" and view.get("tracker"):
        lines.append(_wizard_check(None, (
            "You have not told Audiobind which address your tracker session was created for, so it cannot "
            f"compare the two. Create your session from {ip_html}. To make Audiobind stop rather than use "
            "any other address, enter it under Settings &rarr; Watcher &rarr; &ldquo;Only reach the tracker "
            "from one IP&rdquo;.")))
    elif verdict == "unset":  # a bare install: no tracker session exists, so there is nothing to warn about
        lines.append(_wizard_check(None, (
            "Nothing to compare yet: there is no tracker session. Audiobind's requests leave from the "
            "address shown above. Once you add a tracker session, this shows whether the two match."),
            neutral=True))
    elif view["expected"]:  # no address now, but the person did say which one the session is for
        lines.append(_wizard_check(None, (
            f"Your tracker session is for {expected_html}. Until Audiobind can see its own address, it does "
            "not contact your tracker.")))
    when = (f'<p class="ab-wiz-when" id="ab-wiz-addr-when">Last checked: {_html(view["checked"])}.</p>'
            if view["checked"] else "")
    auto = ' data-auto="1"' if view["at"] is None else ""
    return (f'<div class="ab-hintbox ab-wiz-addr" id="ab-wiz-addr"{auto}>'
            "<b>The address your tracker sees</b>"
            f'<ul class="ab-wiz-checks">{"".join(lines)}</ul>{when}</div>')


#: Check again's closing words, by verdict
WIZARD_ADDRESS_VERDICTS = {"match": " It matches your session's address.",
                           "mismatch": " It does not match your session's address.",
                           "home": " That is your home connection."}


def _wizard_address_message(view: dict) -> str:
    """Check again's one line, beside the button."""
    if view["failed"]:
        return "Checked just now: the address could not be found."
    closing = WIZARD_ADDRESS_VERDICTS.get(view["verdict"], "")
    return f"Checked just now: your requests leave from {view['ip']}.{closing}"


def _wizard_step3(state) -> str:
    """Step 3: the address the tracker sees. Shows the last egress check on record (a page view sends
    nothing); Check again runs the watcher's own probe once. Continue is never held back by it. The
    paragraph explains a tracker session only when there is one: a bare install gets the plain sentence,
    because the owner read the session-first wording as a warning about something he had not set."""
    view = wizard_mod.address_view(state)
    if view.get("tracker"):
        intro = ('<p class="ab-acct-who">Your tracker ties each session to the internet address it was created '
                 "from. If Audiobind's requests arrive from a different address, the session is refused. This "
                 "step shows the address your tracker sees and whether it is the one your session was made "
                 "for.</p>")
    else:
        intro = ('<p class="ab-acct-who">This shows the internet address your requests leave from. You have no '
                 "tracker session yet, so there is nothing to compare it with; once you add one, this step "
                 "tells you whether the address matches.</p>")
    return (
        intro
        + _wizard_address_box(view)
        + f'<p class="ab-setting-hint" id="ab-wiz-session">{_html(wizard_mod.session_line(state))}</p>'
        + '<div class="ab-acct-row"><button class="btn" type="button" id="ab-wiz-recheck" '
        'data-on-click="abWizardAddress()">Check again</button>'
        '<span class="ab-fb" id="ab-wiz-recheck-fb" role="status"></span></div>'
        '<p class="ab-setting-hint">Check again asks an address lookup service which address your requests '
        "come from, the same way the watcher checks before it searches. It does not contact your tracker.</p>"
        '<div class="ab-acct-row">'
        f'<a class="btn" id="ab-wiz-back" href="{wizard_mod.PATH}?step=2">Back</a>'
        f'<a class="btn ab-save" id="ab-wiz-continue" href="{wizard_mod.PATH}?step=4">Continue</a></div>'
    )


#: step 4's search settings: (settings key, element id suffix, placeholder) - shown under "Search settings"
WIZARD_SEARCH_FIELDS = (
    ("tracker_search_path", "tpath", "/search.json"),
    ("tracker_search_body", "tbody", '{"q": "{{title}} {{author}}"}'),
    ("tracker_search_method", "tmethod", ""),
    ("tracker_search_encoding", "tenc", ""),
    ("tracker_search_category", "tcat", ""),
    ("tracker_download_path", "tdl", "/download.php"),
)

#: what a session cookie is, said once, for the person who has none yet. Says where it comes from and
#: never asks for a password.
WIZARD_SESSION_WHAT = (
    "A session cookie is a long code your tracker hands out so a program like Audiobind can search as you "
    "without ever knowing your password. You make one on your tracker's own website, on its preferences page "
    "(often under Security): create a session for the address from step 3, copy its value and paste it here. "
    "Audiobind never asks for your tracker password.")


def _wizard_tracker_text(key: str, suffix: str, placeholder: str, area: bool = False) -> str:
    """One text box of step 4, holding the saved value, with ``data-key`` (the Watcher tab's own settings key)
    and ``data-initial`` so only what changed is saved."""
    value = _attr(str(setting_effective(key) or ""))
    common = (f'class="ab-in" id="ab-wiz-{suffix}" data-key="{key}" data-initial="{value}" '
              f'placeholder="{_attr(placeholder)}" autocomplete="off" spellcheck="false" '
              'autocapitalize="none" '
              f'aria-describedby="ab-wiz-{suffix}-hint"')
    if area:
        control = f"<textarea rows=\"3\" {common}>{value}</textarea>"
    else:
        url = ' inputmode="url"' if key.endswith("_url") else ""
        control = f'<input type="text" {common}{url} value="{value}">'
    hint = _html(WATCH_FIELD_HINTS.get(key, ""))
    return _wizard_field(f"ab-wiz-{suffix}", wizard_mod.TRACKER_LABELS[key], control, hint)


def _wizard_tracker_select(key: str, suffix: str, options: list, hint: str) -> str:
    """One choice of step 4: ``options`` is [(value, text)]; the saved value is selected."""
    value = str(setting_effective(key) or "")
    if not any(v == value for v, _t in options):
        found = next((v for v, _t in options if v.upper() == value.upper()), None)
        value = found if found is not None else options[0][0]
    opts = "".join(f'<option value="{_attr(v)}"{" selected" if v == value else ""}>{_html(t)}</option>'
                   for v, t in options)
    control = (f'<select class="ab-in" id="ab-wiz-{suffix}" data-key="{key}" data-initial="{_attr(value)}" '
               f'aria-describedby="ab-wiz-{suffix}-hint">{opts}</select>')
    return _wizard_field(f"ab-wiz-{suffix}", wizard_mod.TRACKER_LABELS[key], control, _html(hint))


def _wizard_search_fields() -> str:
    """Step 4's search settings, with the Watcher tab's own hints and choices. The search category is a
    dropdown when the preset file lists the tracker's categories, as on the Watcher tab."""
    parts = []
    preset, _why = preset_mod.load()
    categories = preset.categories if preset is not None else {}
    for key, suffix, placeholder in WIZARD_SEARCH_FIELDS:
        if key in ("tracker_search_method", "tracker_search_encoding"):
            options = [(c, c) for c in setting_choices(key)]
            parts.append(_wizard_tracker_select(key, suffix, options, WATCH_FIELD_HINTS[key]))
        elif key == "tracker_search_category" and categories:
            options = [("", CATEGORY_NONE)] + [(k, f"{n} ({k})") for k, n in categories.items()]
            saved = str(setting_effective(key) or "").strip()
            if saved and saved not in categories:
                options.append((saved, f"{saved} (not in the preset list)"))
            parts.append(_wizard_tracker_select(key, suffix, options, CATEGORY_DROPDOWN_HINT))
        else:
            parts.append(_wizard_tracker_text(key, suffix, placeholder, area=key == "tracker_search_body"))
    return "".join(parts)


def _wizard_preset_names(keys) -> str:
    """Settings keys as the names step 4 gives them (the preset's own name for a field it does not show)."""
    return ", ".join(_html(wizard_mod.TRACKER_LABELS.get(k) or preset_mod.label_of(k)) for k in keys)


def _wizard_preset_filled(preset, filled: str) -> str:
    """The notice after Fill from preset: which fields came from the preset. ``filled`` is the ?filled= text
    (the names the route answered with). It is only believed for a field whose saved value is the preset's."""
    by_name = {name: key for key, name in preset_mod.LABELS.items()}
    asked = {by_name[name.strip()] for name in filled.split(",") if name.strip() in by_name}
    same = set(preset_mod.plan(preset, setting_effective)["same"])
    keys = [key for key in preset.values if key in asked and key in same]
    if not keys:
        return ""
    return ('<div class="ab-hintbox" id="ab-wiz-preset-done" role="status" tabindex="-1">'
            f"<b>Filled from the preset &ldquo;{_html(preset.label)}&rdquo;:</b> "
            f"{_wizard_preset_names(keys)}. Check them below, change anything that is not right, and paste "
            "your session cookie value: a preset never carries it.</div>")


def _wizard_preset_box(filled: str = "") -> str:
    """Step 4: the tracker preset file. A good file is named by its own label with what it will fill and one
    button (the Watcher tab's own route, overwrite false); no file says where to put one; a file that cannot
    be used shows preset.py's own message. Nothing is applied by drawing this: the file is only read."""
    preset, why = preset_mod.load()
    path = _html(str(preset_mod.path_of()))
    if preset is not None:
        twin = next((d for d in preset_mod.definitions() if d.preset == preset), None)
        if twin is not None:
            return ('<div class="ab-hintbox" id="ab-wiz-preset-same">'
                    f"<b>Tracker preset file.</b> <code>{path}</code> holds the same as the definition "
                    f"&ldquo;{_html(twin.label)}&rdquo; ({_html(twin.file)}), so it is offered once, in "
                    "Choose your site above.</div>")
    if preset is None and why:
        return ('<div class="ab-hintbox ab-watch-warn" id="ab-wiz-preset-error" role="alert">'
                f"<b>Tracker preset file.</b> {_html(why)} Nothing was changed. Fix <code>{path}</code>, or "
                "remove it. You can still fill in the boxes below by hand.</div>")
    if preset is None:
        return ('<div class="ab-hintbox" id="ab-wiz-preset"><b>Tracker preset.</b> A preset is a small file '
                "that fills in the tracker address, search and download settings for you, so you only add "
                f"your session cookie. To use one, save it as <code>{path}</code> and open this page again. "
                "It cannot carry your session value, VIP, proxy or addresses: those stay yours. Without one, "
                "fill in the boxes below by hand.</div>")
    done = _wizard_preset_filled(preset, filled) if filled else ""
    head = ('<div class="ab-hintbox" id="ab-wiz-preset">'
            f"<b>Tracker preset: {_html(preset.label)}</b> (from <code>{path}</code>). ")
    if not preset.values:
        return done + head + ("It lists the tracker's search categories, so Search category below is a "
                              "dropdown. It has nothing to fill.</div>")
    plan = preset_mod.plan(preset, setting_effective)
    if plan["replace"]:
        # the route refuses to replace without a confirmation this step never asks for: no button that fails
        names = _wizard_preset_names(plan["replace"])
        return done + head + (
            f"It would replace what is already set in: <b>{names}</b>, so this step leaves it alone. Fill in "
            "the boxes below by hand, or use Settings &rarr; Watcher, which asks before it replaces anything."
            "</div>")
    if not plan["fill"]:
        return done + head + "Everything in it is already saved here, so there is nothing to apply.</div>"
    count, names = len(plan["fill"]), _wizard_preset_names(plan["fill"])
    return done + (
        head + f"It will fill {count} field{'' if count == 1 else 's'}: {names}. "
        "Your session cookie value is never in a preset: you still paste that yourself. "
        'Nothing is saved until you press the button.<div class="ab-acct-row">'
        '<button class="btn" type="button" id="ab-wiz-preset-apply" data-on-click="abWizardPreset()">'
        f"Fill from {_html(preset.label)}</button>"
        '<span class="ab-fb" id="ab-wiz-preset-fb" role="status"></span></div></div>'
    )


def _wizard_definition_offer(found, plan: dict) -> str:
    """What one usable definition will do, and its button when there is something it may fill."""
    label = _html(found.label)
    if not found.preset.values:
        return f"<b>{label}</b> lists the tracker's search categories only, so it has nothing to fill."
    if plan["replace"]:
        names = _wizard_preset_names(plan["replace"])
        return (f"<b>{label}</b> would replace what is already set in: <b>{names}</b>, "
                "so this step leaves it alone. Use Settings &rarr; Watcher, "
                "which asks before it replaces anything.")
    if not plan["fill"]:
        return f"<b>{label}</b>: everything in it is already saved here, so there is nothing to apply."
    count = len(plan["fill"])
    return (f"<b>{label}</b> will fill {count} field{'' if count == 1 else 's'}: "
            f"{_wizard_preset_names(plan['fill'])}."
            '<div class="ab-acct-row"><button class="btn" type="button" '
            f'data-definition="{_attr(found.file)}" data-on-click="abWizardPreset(this)">Fill from '
            f'{label}</button>'
            '<span class="ab-fb" role="status"></span></div>')


def _wizard_definition_source(found, folder: str) -> str:
    """Which file a definition is: the one shipped with the app, or the person's own of the same name."""
    if found.replaces:
        return (f" <small>Using your file <code>{_html(found.file)}</code> in <code>{folder}</code>, "
                "not the one shipped with Audiobind.</small>")
    if found.shipped:
        return " <small>Ships with Audiobind.</small>"
    return ""


def _wizard_definitions_box(filled: str = "", site: str = "") -> str:
    """Step 4: Choose your site. One entry per usable definition in the definitions folder, each with a button
    that fills through the Watcher tab's route with overwrite false; a file that cannot be used is one plain
    line with no button; with no usable file one sentence names the folder. Drawing this only reads files."""
    folder = _html(str(preset_mod.definitions_path()))
    rows, seen, notice = [], {}, ""
    for item in preset_mod.definitions():
        if item.preset is None:
            rows.append(f"<div>{_html(item.why)} It is not offered."
                        f"{_wizard_definition_source(item, folder)}</div>")
        elif item.preset in seen.values():
            first = next(name for name, other in seen.items() if other == item.preset)
            rows.append(f"<div>{_html(item.file)} holds the same as {_html(first)}, so it is not offered "
                        "again.</div>")
        else:
            seen[item.file] = item.preset
            plan = preset_mod.plan(item.preset, setting_effective)
            rows.append(f"<div>{_wizard_definition_offer(item, plan)}"
                        f"{_wizard_definition_source(item, folder)}</div>")
            if site == item.file and filled:
                notice = _wizard_preset_filled(item.preset, filled)
    if not seen:
        return ('<div class="ab-hintbox" id="ab-wiz-definitions"><b>Choose your site.</b> To pick your site '
                f"from a list, put one definition file for each site in <code>{folder}</code> and open this "
                "page again." + "".join(rows) + "</div>")
    return notice + (
        '<div class="ab-hintbox" id="ab-wiz-definitions"><b>Choose your site.</b> Each one fills in the '
        "tracker address and search settings from a definition file, one that ships with Audiobind or one in "
        f"<code>{folder}</code>. It never carries your session cookie value, and it never replaces what you "
        "already saved. Nothing is saved until you press a button." + "".join(rows) + "</div>")


def _wizard_step4(state, filled: str = "", site: str = "") -> str:
    """Step 4: your tracker. The address, the session cookie, then the search settings, saved under the
    Watcher tab's own keys through its own save (so its checks apply). Test saves, then sends ONE search
    and says what came back."""
    session_set = bool(setting_effective("tracker_session"))
    if session_set:
        session_hint = ("A session cookie is saved. It is never shown here again; paste a new one to "
                        "replace it.")
        what = ""
    else:
        session_hint = "Paste the value here. It is saved on the server and never shown again."
        what = (f'<div class="ab-hintbox" id="ab-wiz-session-what"><b>What is a session cookie?</b> '
                f"{_html(WIZARD_SESSION_WHAT)}</div>")
    session = _wizard_field(
        "ab-wiz-tsession", wizard_mod.TRACKER_LABELS["tracker_session"],
        '<input type="password" class="ab-in" id="ab-wiz-tsession" data-key="tracker_session" data-secret '
        f'value="" placeholder="{"set - leave blank to keep it" if session_set else "not set"}" '
        'autocomplete="new-password" spellcheck="false" aria-describedby="ab-wiz-tsession-hint">'
        + ('<label class="ab-src ab-src-clear"><input type="checkbox" id="ab-wiz-tclear"> Clear the saved '
           "session cookie</label>" if session_set else ""),
        _html(session_hint))
    query = _wizard_field(
        "ab-wiz-tquery", "Title to test with",
        '<input type="text" class="ab-in" id="ab-wiz-tquery" value="" '
        f'placeholder="{_attr(watcher_mod.DEFAULT_TEST_QUERY)}" autocomplete="off" '
        'aria-describedby="ab-wiz-tquery-hint">',
        "The test searches your tracker once for this title. Leave it empty to search for "
        f"{_html(watcher_mod.DEFAULT_TEST_QUERY)}.")
    return (
        '<p class="ab-acct-who">Audiobind searches your tracker for the books on your wishlist. Fill in the '
        "boxes from top to bottom and press Save and test. Your changes are saved even if the test fails. "
        "The test sends one search and tells you what came back.</p>"
        + _wizard_definitions_box(filled, site)
        + _wizard_preset_box(filled)
        + '<form class="ab-wiz-form" id="ab-wiz-tracker-form" '
        'data-on-submit="abWizardTrackerTest()" data-prevent-submit '
        "novalidate>"
        + _wizard_tracker_text("tracker_url", "turl", "https://tracker.example")
        + what + session
        + _wizard_field(
            "ab-wiz-tcookie", wizard_mod.TRACKER_LABELS["tracker_cookie_name"],
            '<input type="text" class="ab-in" id="ab-wiz-tcookie" data-key="tracker_cookie_name" '
            f'data-initial="{_attr(str(setting_effective("tracker_cookie_name") or ""))}" '
            f'value="{_attr(str(setting_effective("tracker_cookie_name") or ""))}" placeholder="session_id" '
            'autocomplete="off" spellcheck="false" autocapitalize="none" '
            'aria-describedby="ab-wiz-tcookie-hint">',
            "The name your tracker gives that cookie, shown beside it or on your tracker's API page, "
            "e.g. session_id.")
        + '<fieldset class="ab-wiz-group"><legend>Search settings</legend>'
        '<p class="ab-setting-hint">How Audiobind asks your tracker for a book. Your tracker\'s API page '
        "lists "
        "these; the two choices already hold the usual answers.</p>"
        + _wizard_search_fields() + "</fieldset>"
        + query
        + '<div class="ab-acct-row">'
        '<button class="btn ab-save" type="submit" id="ab-wiz-test">Save and test</button>'
        '<span class="ab-fb" id="ab-wiz-test-fb" role="status"></span></div>'
        '<p class="ab-setting-hint">The rest of the tracker settings (download parameter, freeleech, '
        "User-Agent, VIP) keep their usual values; Settings &rarr; Watcher has them.</p>"
        '<div class="ab-acct-row">'
        f'<a class="btn" id="ab-wiz-back" href="{wizard_mod.PATH}?step=3">Back</a>'
        '<button class="btn ab-save" type="button" id="ab-wiz-continue" '
        'data-on-click="abWizardTrackerContinue()">'
        "Continue</button></div></form>"
    )


def _wizard_done(state) -> str:
    """The end state after step 4: what is now set up, each line with a glyph and words, and what Audiobind
    does next. Anything still missing is named with the step that fixes it, and the heading says so.

    Saved boxes are not a working connection (2026-12-17-ux-9): the tracker and download-client lines also
    say what their last connection test showed - the stored outcomes, nothing is sent from here - with a link
    to the step that repeats it, and "What happens now" is promised only once both tests have passed."""
    missing = wizard_mod.tracker_missing()
    if missing:  # the watcher's own reason names the tracker first; the address is what can be said here
        client_ready = bool(watcher_mod.client_url().strip())
    else:
        client_ready = not watcher_mod.disabled_reason()
    lines = []
    if missing:
        lines.append(_wizard_check(False, f"Your tracker: still missing {_html(', '.join(missing))}. "
                                          f'<a href="{wizard_mod.PATH}?step=4">Step 4</a> has the boxes.'))
    else:
        saved = "Your tracker: the address, session cookie and search settings are saved."
        session, step4 = watcher_mod.session_state(state), f'<a href="{wizard_mod.PATH}?step=4">'
        if session == "signed_in":
            at = watcher_mod.session_checked_at(state)
            when = f" (checked {_html(watcher_mod._stamp(at))})" if at is not None else ""
            lines.append(_wizard_check(True, f"{saved} Connection test: your tracker answered a "
                                             f"search{when}."))
        elif session == "rejected":
            lines.append(_wizard_check(False, f"{saved} Connection test failed: your tracker turned the "
                                              "session cookie away. Paste a fresh one and "
                                              f"{step4}test again in step 4</a>."))
        else:
            lines.append(_wizard_check(None, f"{saved} Connection test: no search has succeeded with these "
                                             f"settings yet. {step4}Test it in step 4</a>."))
    label, category = watcher_mod.client_label(), watcher_mod.qbit_category()
    client_test, client_at = watcher_mod.client_test_state(state)
    if client_ready:
        step2 = f'<a href="{wizard_mod.PATH}?step=2">'
        saved = (f"Download client: {_html(label)} at <code>{_html(watcher_mod.client_url())}</code>, "
                 f"category <code>{_html(category)}</code>.")
        if client_test == "passed":
            when = f" (checked {_html(watcher_mod._stamp(client_at))})" if client_at is not None else ""
            lines.append(_wizard_check(True, f"{saved} Connection test: signed in{when}."))
        elif client_test == "failed":
            lines.append(_wizard_check(False, f"{saved} Connection test failed: Audiobind could not sign in "
                                              f"to {_html(label)}. {step2}Test again in step 2</a>."))
        else:
            lines.append(_wizard_check(None, f"{saved} Connection test: not run since these settings were "
                                             f"saved. {step2}Test it in step 2</a>."))
    else:
        lines.append(_wizard_check(False, f"Download client: {_html(label)}'s address or sign-in is not "
                                          f'finished. <a href="{wizard_mod.PATH}?step=2">Step 2</a> has it.'))
    st = ingest_mod.status()
    if st["ok"]:
        lines.append(_wizard_check(True, "Finished downloads are picked up from "
                                         f"<code>{_html(st['dir'])}</code>."))
    else:
        lines.append(_wizard_check(False, "There is no working watch folder yet, so finished downloads "
                                          "cannot reach the converter. "
                                          f'<a href="{wizard_mod.PATH}?step=1">Step 1</a> '
                                          "shows how to set it."))
    view = wizard_mod.address_view(state)
    # 2026-12-28-web-8: the watcher's own pause, preview and IP-guard conditions (the hold the Watching tile
    # and the Watcher header read) choose the closing box, so it never promises a download they stop
    wstat = watcher_mod.WATCHER.status(state)
    hold, armed = overview_mod.watch_hold(wstat), wstat["egress_guard"] != "off"
    step3 = f'<a href="{wizard_mod.PATH}?step=3">Step 3</a>'
    if not view["ip"] and armed and view["failed"]:
        lines.append(_wizard_check(False, "The address your tracker sees could not be found, and the IP "
                                          "guard is on, so the watcher searches nothing until it can check "
                                          f"it. {step3} checks it again."))
    elif not view["ip"] and armed:
        lines.append(_wizard_check(None, "The address your tracker sees has not been checked yet. The IP "
                                         "guard is on, so the watcher checks it before it searches and stops "
                                         f"if it cannot. {step3} checks it now."))
    elif not view["ip"]:
        lines.append(_wizard_check(None, f"The address your tracker sees has not been found yet. {step3} "
                                         "checks it."))
    elif view["verdict"] in ("mismatch", "home"):
        lines.append(_wizard_check(False, f"Your tracker sees <code class=\"ab-wiz-ip\">{_html(view['ip'])}"
                                          "</code>, and Audiobind will not use it: "
                                          + ("it is your home connection. " if view["verdict"] == "home" else
                                             "your session was created for another address. ")
                                          + f"{step3} says what to do."))
    else:
        closing = (" It matches your session's address." if view["verdict"] == "match" else "")
        lines.append(_wizard_check(True, f"Your tracker sees <code class=\"ab-wiz-ip\">{_html(view['ip'])}"
                                         f"</code> (checked {_html(view['checked'])}).{closing}"))
    if wstat["paused"]:
        lines.append(_wizard_check(None, "The watcher is paused, so nothing is searched until you resume it "
                                         "on Settings &rarr; Watcher."))
    if wstat["watcher_dry_run"]:
        lines.append(_wizard_check(
            None, "Tracker download preview is on. Each round reports what it would add."
        ))
    ready = (not missing and client_ready and st["ok"] and view["verdict"] not in ("mismatch", "home")
             and hold != "guard")
    # with the IP guard on, an address never seen is not a verified one: the first round may stop on it
    verified = (watcher_mod.session_state(state) == "signed_in" and client_test == "passed"
                and not (armed and not view["ip"]))
    if ready and not wizard_mod.read(state)["dismissed"]:
        state.set_meta(wizard_mod.META_DISMISSED, True)  # finished: the Library card has nothing to ask
    if ready and hold == "paused":
        nxt = ('<div class="ab-hintbox" id="ab-wiz-next-steps" role="status"><b>Paused.</b> '
               "Everything is set up, but the watcher is paused, so nothing is searched or downloaded until "
               "you resume it on Settings &rarr; Watcher.</div>")
    elif ready and not verified:
        nxt = ('<div class="ab-hintbox" id="ab-wiz-next-steps" role="status"><b>Not confirmed yet.</b> '
               "Everything is saved, but a check above has not passed, so searches or downloads "
               "may fail. Repeat it from the link on its line.</div>")
    elif ready and hold == "preview":
        nxt = ('<div class="ab-hintbox" id="ab-wiz-next-steps" role="status"><b>Preview only.</b> '
               "Audiobind searches your tracker for the books on your wishlist and reports what it would "
               f"add, but hands nothing to {_html(label)} until you turn off Preview tracker downloads on "
               "Settings &rarr; Watcher.</div>")
    elif ready:
        interval, per_round = watcher_mod.watch_interval_min(), watcher_mod.watch_max_per_cycle()
        nxt = (
            '<div class="ab-hintbox" id="ab-wiz-next-steps"><b>What happens now</b><ol class="ab-wiz-next">'
            f"<li>Every {interval} minutes, Audiobind searches your tracker for the books on your "
            "wishlist: at "
            f"most {per_round} a round, one request at a time, a few seconds apart.</li>"
            f"<li>When it finds one, it hands the torrent to {_html(label)} with the category "
            f"&ldquo;{_html(category)}&rdquo;.</li>"
            "<li>When the download finishes, the converter picks the book up from the watch folder, tags it "
            "and adds it to your library.</li></ol>"
            "<p>Nothing is fetched until a book is on your wishlist.</p></div>")
    else:
        nxt = ('<div class="ab-hintbox" id="ab-wiz-next-steps" role="status"><b>Not fetching yet.</b> '
               "Audiobind fetches nothing until every line marked as a problem is fixed. Everything you "
               "set up "
               "so far is saved.</div>")
    # 2026-12-25-ux-9: the wishlist exists only once the tracker settings are all in (the route's own test);
    # until then the button goes back to the boxes, never to a page that is not there
    if watcher_mod.configured():
        onward = ('<a class="btn ab-save" id="ab-wiz-wishlist" href="/discover/wishlist">'
                  "Open your wishlist</a>")
    else:
        onward = (f'<a class="btn ab-save" id="ab-wiz-tracker" href="{wizard_mod.PATH}?step=4">'
                  "Finish tracker setup</a>")
    return (
        '<h2 class="ab-wiz-title" id="ab-wiz-title">Done</h2>'
        f'<div class="ab-hintbox" id="ab-wiz-summary"><b>What is set up</b>'
        f'<ul class="ab-wiz-checks">{"".join(lines)}</ul></div>'
        + nxt
        + '<div class="ab-acct-row">'
        f'<a class="btn" id="ab-wiz-back" href="{wizard_mod.PATH}?step=4">Back</a>'
        + onward +
        '<a class="btn" id="ab-wiz-library" href="/?status=all">Back to the Library</a>'
        '<a class="btn" id="ab-wiz-settings" href="/settings?tab=watcher">Settings &rarr; Watcher</a></div>'
    )


def _wizard_step0() -> str:
    """Step 0: the library and output folders, with the same two checks and the same sentences as the Library
    page's first-run checklist. It never blocks: Next is always there, because the folders can be fixed
    later."""
    rows, ok = _folder_rows()
    note = "" if ok else ("<p>Applying restarts the container. Open this page again afterwards: it comes "
                          "back to this step.</p>")
    return (
        '<p class="ab-acct-who">Audiobind needs two folders before anything else: the one your audiobooks '
        "are in, and one to save the finished books to.</p>"
        f'<div class="ab-hintbox ab-wiz-folders" id="ab-wiz-folders"><b>Your folders</b>'
        f'<ul class="ab-wiz-checks">{rows}</ul>{note}</div>'
        '<div class="ab-acct-row"><a class="btn ab-save" id="ab-wiz-next" '
        f'href="{wizard_mod.PATH}?step=1">Next: how books arrive</a></div>'
    )


def _wizard_body(state, step: int, mode: str, host: str, filled: str = "", site: str = "") -> str:
    """The content of one step."""
    if step == 0:
        return _wizard_step0()
    if step == 1:
        return _wizard_step1(state, mode)
    if step == 2:
        return _wizard_step2(state, host)
    if step == 3:
        return _wizard_step3(state)
    return _wizard_step4(state, filled, site)


def render_wizard(state, step_param=None, host: str = "", filled: str = "", site: str = "") -> str:
    """GET /setup/downloading: the "Set up downloading" guide. ``step_param`` is the ?step= text (None = resume
    where the person was; "done" = the end state); ``host`` is the Host the browser used, for the client
    address pre-fill; ``filled`` is the ?filled= text step 4 reads after Fill from preset (``site`` is the
    ?site= definition file name when the fill came from Choose your site). Showing a step
    stores it, so a container restart in the middle resumes there."""
    set_effective(state)
    progress = wizard_mod.read(state)
    step = wizard_mod.resolve_step(step_param, progress["mode"], progress["step"])
    wizard_mod.remember_step(state, step)
    if step == wizard_mod.DONE:
        inner = _wizard_done(state)
    else:
        name = dict(wizard_mod.STEPS)[step]
        if step == wizard_mod.FIRST_STEP:
            heading = name  # the folders come before "Step 1 of 4": they are not one of the four
        elif progress["mode"] in (wizard_mod.MODE_LIBRARY, wizard_mod.MODE_FILES):
            heading = "Done"
        else:
            heading = f"Step {step} of {wizard_mod.LAST_STEP}: {name}"
        inner = (f'<h2 class="ab-wiz-title" id="ab-wiz-title">{_html(heading)}</h2>'
                 + _wizard_body(state, step, progress["mode"], host, filled, site))
    body = '<div class="ab-wiz">' + _wizard_indicator(step, progress["mode"]) + inner + "</div>"
    return _discover_shell(state, "Set up downloading", body, WIZARD_PAGE_SRC)


WIZARD_SCRIPT = """
// EVERY call in this guide goes through abFetchTimed (NAV_SCRIPT): it gives up after 20 seconds, so a
// button can never sit on "saving..." for ever. Each button turns itself off while it waits (abBusy) and
// back on when the call fails or times out; abFetchProblem / abHttpProblem say which of the two it was.
// Do not add a bare fetch here: tests/test_wizard_timeout.py fails the build on one.
// POST one answer to the guide; resolves {ok, status, body}. A 401 is handled by the page-wide fetch wrapper.
function abWizPost(payload) {
  return abFetchTimed('/api/setup/downloading', payload);
}
// What the server said about an action: its message, else its error, else why it is an HTTP error.
function abWizSaid(res) {
  return res.body.message || res.body.error ||
    (res.ok ? 'Audiobind answered, but with nothing to show.' : abHttpProblem(res));
}
// A page restored from the back-forward cache would keep its buttons as they were left: draw it again.
window.addEventListener('pageshow', e => { if (e.persisted) location.reload(); });
// Step 1: store the answer, then show the page again: it draws what that answer needs.
function abWizardMode() {
  const fb = document.getElementById('ab-wiz-fb');
  const btn = document.getElementById('ab-wiz-continue');
  const picked = document.querySelector('input[name="ab-arrive"]:checked');
  fb.className = 'ab-fb';
  if (!picked) { fb.className = 'ab-fb ab-bad'; fb.textContent = 'Choose one of the three first.'; return; }
  fb.textContent = 'saving...';
  abBusy(btn, true);
  abWizPost({action: 'mode', mode: picked.value}).then(res => {
    if (!res.ok) {
      fb.className = 'ab-fb ab-bad'; fb.textContent = abHttpProblem(res); abBusy(btn, false); return;
    }
    fb.textContent = 'saved. Showing the next part...';
    abGo('/setup/downloading?step=1#ab-wiz-outcome');
  }).catch(err => {
    fb.className = 'ab-fb ab-bad'; fb.textContent = abFetchProblem(err); abBusy(btn, false);
  });
}
// Step 2. The boxes hold one client at a time; each client's values and keys come from the form's data-clients.
function abWizClients() { return JSON.parse(document.getElementById('ab-wiz-client-form').dataset.clients); }
function abWizardClient(kind) {
  const c = abWizClients()[kind];
  abWizWarned = false;
  document.getElementById('ab-wiz-url').value = c.url;
  document.getElementById('ab-wiz-url').placeholder = c.placeholder;
  document.getElementById('ab-wiz-user').value = c.user;
  document.getElementById('ab-wiz-user-wrap').hidden = !c.has_user;
  document.getElementById('ab-wiz-pass').value = '';
  document.getElementById('ab-wiz-pass').placeholder = c.pass_set ? 'set - leave blank to keep it' : 'not set';
  document.getElementById('ab-wiz-clear-wrap').hidden = !c.pass_set;
  document.getElementById('ab-wiz-clear').checked = false;
}
// Save the boxes under the Watcher tab's own settings keys, through the tab's own save. A blank password keeps
// the saved one. Resolves true when saved; says why in `fb` when not.
function abWizSave(fb) {
  const kind = document.getElementById('ab-wiz-client').value;
  const keys = abWizClients()[kind].keys;
  const settings = {download_client: kind, qbit_category: document.getElementById('ab-wiz-category').value.trim()};
  settings[keys.url] = document.getElementById('ab-wiz-url').value.trim();
  if (keys.user) settings[keys.user] = document.getElementById('ab-wiz-user').value.trim();
  const pass = document.getElementById('ab-wiz-pass').value;
  if (pass) settings[keys.pass] = pass;
  const clear = document.getElementById('ab-wiz-clear').checked && !pass ? [keys.pass] : [];
  if (!settings[keys.url]) {
    fb.className = 'ab-fb ab-bad'; fb.textContent = 'Type the address first.'; return Promise.resolve(false);
  }
  return abFetchTimed('/api/settings', {settings: settings, clear: clear})
    .then(res => {
      if (!res.ok) { fb.className = 'ab-fb ab-bad'; fb.textContent = abHttpProblem(res); return false; }
      return true;
    });
}
function abWizDetail(body) {
  const box = document.getElementById('ab-wiz-test-fb-detail');
  box.textContent = '';
  (body.details || []).forEach(t => { const p = document.createElement('p'); p.textContent = t; box.appendChild(p); });
  if (body.rule) { const p = document.createElement('p'); p.className = 'ab-rule'; p.textContent = body.rule; box.appendChild(p); }
  box.hidden = !box.childNodes.length;
}
function abWizardClientTest() {
  const fb = document.getElementById('ab-wiz-test-fb');
  const btn = document.getElementById('ab-wiz-test');
  document.getElementById('ab-wiz-test-fb-detail').hidden = true;
  fb.className = 'ab-fb'; fb.textContent = 'saving, then signing in...';
  abBusy(btn, true);
  // 2026-12-26-web-7: what was sent; a box edited (or another client chosen) since keeps the edit
  const url = document.getElementById('ab-wiz-url');
  const client = document.getElementById('ab-wiz-client');
  const sent = {url: url.value, kind: client.value};
  abWizSave(fb).then(saved => {
    if (!saved) return;
    fb.textContent = 'signing in... this can take a few seconds';
    return abWizPost({action: 'test'}).then(res => {
      const b = res.body;
      fb.className = 'ab-fb ' + (!b.ok || b.chain === 'problem' ? 'ab-bad' :
        b.stale || b.chain === 'unknown' ? 'ab-warn' : 'ab-good');
      fb.textContent = abWizSaid(res);
      if (b.saved_url && url.value === sent.url && client.value === sent.kind) url.value = b.saved_url;
      abWizDetail(b);
    });
  }).catch(err => { fb.className = 'ab-fb ab-bad'; fb.textContent = abFetchProblem(err); })
    .finally(() => { abBusy(btn, false); });
}
// True when the chosen client takes a login and both boxes are blank (a saved password counts as filled).
function abWizNoLogin() {
  const c = abWizClients()[document.getElementById('ab-wiz-client').value];
  const user = c.keys.user ? document.getElementById('ab-wiz-user').value.trim() : '';
  const pass = document.getElementById('ab-wiz-pass').value;
  const kept = c.pass_set && !document.getElementById('ab-wiz-clear').checked;
  return !user && !pass && !kept;
}
// Warn, never trap: with no login the first press explains; pressing Continue again goes on regardless.
let abWizWarned = false;
function abWizardClientContinue() {
  const fb = document.getElementById('ab-wiz-test-fb');
  const btn = document.getElementById('ab-wiz-continue');
  if (!abWizWarned && abWizNoLogin()) {
    const c = abWizClients()[document.getElementById('ab-wiz-client').value];
    abWizWarned = true;
    fb.className = 'ab-fb ab-warn';
    fb.textContent = c.label + ' will refuse this address until ' +
      (c.has_user ? 'a user name and password are' : 'a password is') +
      ' added. Press Continue again to go on without ' + (c.has_user ? 'them.' : 'it.');
    return;
  }
  fb.className = 'ab-fb'; fb.textContent = 'saving...';
  abBusy(btn, true);
  abWizSave(fb).then(saved => {
    if (!saved) { abBusy(btn, false); return; }
    fb.textContent = 'saved. Showing the next step...';
    abGo('/setup/downloading?step=3');
  }).catch(err => {
    fb.className = 'ab-fb ab-bad'; fb.textContent = abFetchProblem(err); abBusy(btn, false);
  });
}
// Step 3: Check again asks Audiobind to look up its address once; the answer redraws the finding.
function abWizardAddress() {
  const fb = document.getElementById('ab-wiz-recheck-fb');
  const btn = document.getElementById('ab-wiz-recheck');
  if (!fb || !btn) return;
  fb.className = 'ab-fb'; fb.textContent = 'checking... this can take a few seconds';
  abBusy(btn, true);
  abWizPost({action: 'address'}).then(res => {
    const b = res.body;
    const box = document.getElementById('ab-wiz-addr');
    if (b.html && box) box.outerHTML = b.html;
    const bad = !res.ok || !b.ok || b.verdict === 'mismatch' || b.verdict === 'home';
    fb.className = 'ab-fb ' + (bad ? 'ab-bad' : 'ab-good');
    fb.textContent = abWizSaid(res);
  }).catch(err => { fb.className = 'ab-fb ab-bad'; fb.textContent = abFetchProblem(err); })
    .finally(() => { abBusy(btn, false); });
}
(function () {
  const box = document.getElementById('ab-wiz-addr');
  if (box && box.dataset.auto === '1') abWizardAddress();
})();
// Step 4. Save what changed under the Watcher tab's own keys (data-key), through the tab's own save, so its
// checks apply. A blank session box keeps the saved cookie. Resolves true when saved; says why in `fb`.
function abWizTrackerSave(fb) {
  const settings = {};
  const submitted = new Map();  // box -> what it held when sent; the reply acknowledges only that
  document.querySelectorAll('#ab-wiz-tracker-form [data-key]').forEach(el => {
    if (el.hasAttribute('data-secret')) {
      if (el.value) { settings[el.dataset.key] = el.value; submitted.set(el, el.value); }
      return;
    }
    const value = el.value.trim();
    if (value !== el.dataset.initial) { settings[el.dataset.key] = value; submitted.set(el, el.value); }
  });
  const clearBox = document.getElementById('ab-wiz-tclear');
  const clear = clearBox && clearBox.checked && !settings.tracker_session ? ['tracker_session'] : [];
  if (!Object.keys(settings).length && !clear.length) return Promise.resolve(true);
  return abFetchTimed('/api/settings', {settings: settings, clear: clear})
    .then(res => {
      if (!res.ok) {
        fb.className = 'ab-fb ab-bad'; fb.textContent = abHttpProblem(res); return false;
      }
      // A box typed in while this save was pending keeps the newer value, still unsaved for the next save.
      submitted.forEach((sent, el) => {
        if (!el.hasAttribute('data-secret')) el.dataset.initial = settings[el.dataset.key];
        else if (el.value === sent) el.value = '';
      });
      return true;
    });
}
function abWizardTrackerTest() {
  const fb = document.getElementById('ab-wiz-test-fb');
  const btn = document.getElementById('ab-wiz-test');
  fb.className = 'ab-fb'; fb.textContent = 'saving, then searching once...';
  abBusy(btn, true);
  abWizTrackerSave(fb).then(saved => {
    if (!saved) return;
    fb.textContent = 'searching your tracker once... this can take a few seconds';
    const query = document.getElementById('ab-wiz-tquery').value.trim();
    return abWizPost({action: 'tracker_test', query: query}).then(res => {
      fb.className = 'ab-fb ' + (res.ok && res.body.ok ? 'ab-good' : 'ab-bad');
      fb.textContent = abWizSaid(res);
    });
  }).catch(err => { fb.className = 'ab-fb ab-bad'; fb.textContent = abFetchProblem(err); })
    .finally(() => { abBusy(btn, false); });
}
// Step 4: fill the boxes from the preset file, through the Watcher tab's own route, never replacing anything.
// What was typed and not saved would be lost when the page is drawn again, so it is asked to be saved first.
function abWizardPreset(src) {
  // src is a Choose your site button (it names its definition file); no src is the preset file's own button
  const btn = src || document.getElementById('ab-wiz-preset-apply');
  const fb = src ? src.parentNode.querySelector('.ab-fb') : document.getElementById('ab-wiz-preset-fb');
  const body = {overwrite: false};
  if (src) body.definition = src.dataset.definition;
  const typed = Array.from(document.querySelectorAll('#ab-wiz-tracker-form [data-key]')).some(el =>
    el.hasAttribute('data-secret') ? el.value !== '' : el.value.trim() !== el.dataset.initial);
  fb.className = 'ab-fb';
  if (typed) {
    fb.className = 'ab-fb ab-bad';
    fb.textContent = 'You have typed in the boxes below. Press Save and test first, then use the preset.';
    return;
  }
  fb.textContent = 'filling...';
  abBusy(btn, true);
  abFetchTimed('/api/watcher/preset', body).then(res => {
    if (res.status === 409 && res.body.needs_confirm) {
      fb.className = 'ab-fb ab-bad';
      fb.textContent = 'Nothing was changed. These already hold something else: ' +
        (res.body.replace || []).join(', ') + '.';
      abBusy(btn, false);
      return;
    }
    if (!res.ok) {
      fb.className = 'ab-fb ab-bad'; fb.textContent = abWizSaid(res); abBusy(btn, false); return;
    }
    fb.className = 'ab-fb ab-good';
    fb.textContent = 'filled. Showing the step again...';
    abGo('/setup/downloading?step=4&filled=' + encodeURIComponent((res.body.filled || []).join(',')) +
      (src ? '&site=' + encodeURIComponent(src.dataset.definition) : '') + '#ab-wiz-preset-done');
  }).catch(err => {
    fb.className = 'ab-fb ab-bad'; fb.textContent = abFetchProblem(err); abBusy(btn, false);
  });
}
function abWizardTrackerContinue() {
  const fb = document.getElementById('ab-wiz-test-fb');
  const btn = document.getElementById('ab-wiz-continue');
  fb.className = 'ab-fb'; fb.textContent = 'saving...';
  abBusy(btn, true);
  abWizTrackerSave(fb).then(saved => {
    if (!saved) { abBusy(btn, false); return; }
    fb.textContent = 'saved. Showing the last step...';
    abGo('/setup/downloading?step=done');
  }).catch(err => {
    fb.className = 'ab-fb ab-bad'; fb.textContent = abFetchProblem(err); abBusy(btn, false);
  });
}
// After an answer the page reloads at the result: put keyboard and screen-reader focus on it.
(function () {
  if (location.hash !== '#ab-wiz-outcome') return;
  const box = document.getElementById('ab-wiz-outcome');
  if (box && box.textContent.trim()) box.focus();
})();
function abToast(text) {
  const el = document.getElementById('ab-toast');
  if (!el) return;
  el.textContent = text;
  el.classList.add('on');
  clearTimeout(abToast.t);
  abToast.t = setTimeout(() => el.classList.remove('on'), 4000);
}
"""


def _trash_rows():
    rows = []
    for entry in trash_mod.list_entries():
        key = _attr(entry["id"])
        title = _html(str(entry.get("title") or entry["id"]))
        date = time.strftime("%Y-%m-%d", time.localtime(entry["created_at"]))
        size = sum(int(f["size"]) for t in entry["targets"] for f in t["files"])
        days = max(0, int(-((time.time() - entry["expires_at"]) // 86400)))
        ready = entry["state"] == "ready" and days > 0
        status = f"{days} day{'s' if days != 1 else ''} left" if days else "Expired"
        if entry["state"] != "ready":
            status = entry["state"].capitalize()
        rows.append(
            f'<div class="ab-ov-card"><strong>{title}</strong>'
            f'<p>Deleted {date} · {size:,} bytes · {status}</p>'
            f'<button type="button" class="btn" data-id="{key}" data-action="restore" '
            f'data-on-click="abTrashAsk(this)"{"" if ready else " disabled"}>Restore</button> '
            f'<button type="button" class="btn danger" data-id="{key}" data-action="purge" '
            'data-on-click="abTrashAsk(this)">Delete permanently</button></div>')
    return "".join(rows) or "<p>Trash is empty.</p>"


def _trash_section(custom):
    key = "trash_retention_days"
    field = _setting_number(key, "Trash retention", setting_effective(key), *setting_bounds(key),
                            "days", custom, setting_env(key),
                            hint="0 turns Trash off. New deletes are then permanent.")
    return (f'<h2>Trash</h2>{field}<p id="ab-trash-feedback" role="status"></p>'
            f'<div id="ab-trash-rows">{_trash_rows()}</div>')


def _settings_builders(state) -> dict:
    """tab name -> a function that builds that tab's panel body (P7: only the one asked for is called)."""
    set_effective(state)

    fields: dict[str, str] = {}

    # 0. Quality profile (client-side preset - not itself a stored setting)
    fields["profile"] = (
        '<div class="ab-setting" data-profile>'
        '<span class="ab-setting-label">Quality profile</span>'
        '<div class="ab-setting-hint">Fills in the automatic conversion and output quality settings.</div>'
        '<select class="ab-in" id="ab-profile" data-on-change="abApplyProfile(this.value)">'
        '<option value="balanced">Balanced - HIGH tier, 128k floor</option>'
        '<option value="high">High - HIGH tier, 256k floor</option>'
        '<option value="source-match">Source-match - HIGH tier, 64k floor (keeps '
        "the source bitrate)</option>"
        '<option value="custom">Custom</option>'
        "</select></div>"
    )

    # 1-6: every value shown is the effective one (UI override, else the live environment),
    # and every control carries data-initial so Save posts only what you changed
    def custom(key: str) -> bool:
        return is_custom(SETTING_MAP[key])

    fields["output_format"] = (
        _setting_select(
            "output_format",
            "Output format",
            setting_effective("output_format"),
            setting_choices("output_format"),
            custom("output_format"),
            setting_env("output_format"),
            hint=OUTPUT_FORMAT_HINT,
        )
    )
    fields["auto_convert"] = (
        _setting_select(
            "auto_convert",
            "Auto-convert tier",
            setting_effective("auto_convert"),
            setting_choices("auto_convert"),
            custom("auto_convert"),
            setting_env("auto_convert"),
            hint="Choose how sure Audiobind must be before it converts a book on its own.",
        )
    )
    fields["audio_bitrate"] = (
        _setting_select(
            "audio_bitrate",
            "Output quality floor",
            setting_effective("audio_bitrate"),
            setting_choices("audio_bitrate"),
            custom("audio_bitrate"),
            setting_env("audio_bitrate"),
            hint="Sets the minimum bitrate. Higher source bitrates are kept up to 320k.",
        )
    )
    lo, hi = setting_bounds("runtime_delta")
    fields["runtime_delta"] = (
        _setting_range(
            "runtime_delta",
            "Wrong-edition tolerance",
            setting_effective("runtime_delta"),
            lo,
            hi,
            "%",
            custom("runtime_delta"),
            setting_env("runtime_delta"),
            hint="Holds books for review when their length differs from Audible by more than this.",
        )
    )
    key = "backup_enabled"
    fields[key] = _setting_select(key, SETTING_LABELS[key], setting_effective(key), setting_choices(key),
                                  custom(key), setting_env(key), titlecase=True,
                                  hint="Save app data daily, including passwords. Audio is excluded.")
    key = "backup_keep"
    fields[key] = _setting_number(key, SETTING_LABELS[key], setting_effective(key), *setting_bounds(key),
                                  "snapshots", custom(key), setting_env(key))
    lo, hi = setting_bounds("scan_interval")
    fields["scan_interval"] = (
        _setting_number(
            "scan_interval",
            "Scan interval",
            setting_effective("scan_interval"),
            lo,
            hi,
            "min",
            custom("scan_interval"),
            setting_env("scan_interval"),
            hint="Sets how often Audiobind scans the library.",
        )
    )
    lo, hi = setting_bounds("nice")
    fields["nice"] = (
        _setting_range(
            "nice",
            "CPU priority (nice)",
            setting_effective("nice"),
            lo,
            hi,
            "",
            custom("nice"),
            setting_env("nice"),
            hint="Higher values give other apps more time to use the CPU.",
        )
    )
    # QUEUE-DEPTH: the manual-action limits; both apply at once on Save, no restart
    for key, suffix, hint in (("manual_workers", "books", MANUAL_WORKERS_HINT),
                              ("manual_queue_max", "books", MANUAL_QUEUE_HINT)):
        lo, hi = setting_bounds(key)
        fields[key] = _setting_number(key, SETTING_LABELS[key], setting_effective(key), lo, hi, suffix,
                                      custom(key), setting_env(key), hint=hint)
    # Advanced: the Audible store (what only the container can set is added by _advanced_tab)
    region = (
        _setting_select(
            "region",
            "Audible store",
            setting_effective("region"),
            setting_choices("region"),
            custom("region"),
            setting_env("region"),
            labels={
                "us": "United States", "uk": "United Kingdom", "ca": "Canada",
                "au": "Australia", "de": "Germany",
            },
            hint="Applies to future catalog lookups.",
        )
    )

    return {
        "library": lambda: _library_tab(state, library_stats(state)["converted"], fields),
        "watcher": lambda: _watcher_tab(state),
        "advanced": lambda: _advanced_tab(region),
        "trash": lambda: _trash_section(custom("trash_retention_days")),
        "account": lambda: _account_tab(state),
    }


def render_settings_panel(state, tab: str) -> str | None:
    """One Settings panel's body (what GET /api/settings-panel sends); None for a tab that does not exist."""
    name = str(tab or "").strip().lower()
    if name not in dict(SETTINGS_TABS):
        return None
    return _settings_builders(state)[name]()


def render_settings(state, tab: str = "") -> str:
    """The settings page on the tab named by ?tab=. P7: only that tab's panel is built and sent; the others
    are empty placeholders the page script fills the first time their tab is opened."""
    counts = state.counts()
    total = sum(counts.values())
    tab = settings_tab(tab)
    builders = _settings_builders(state)

    def panel(name: str) -> str:
        if name == tab:
            return f'<div class="ab-tabpanel" id="ab-tab-{name}" data-tab="{name}">{builders[name]()}</div>'
        return f'<div class="ab-tabpanel" id="ab-tab-{name}" data-tab="{name}" data-lazy="1" hidden></div>'

    rc = rail_counts(state, counts)
    return SETTINGS_PAGE.format(
        signout=signout_html(state),
        styles_href=STYLES_HREF,
        nav_src=NAV_SRC,
        page_src=SETTINGS_PAGE_SRC,
        version=__version__,
        **_rail_view_marks(None),
        set_active=" ab-active",
        series_item=_series_rail_item(_series_shelf(state, refresh=False)["missing_total"]),
        discover_item=_discover_rail_item(state),
        rail_total=total,
        rail_attention_count=rc["attention"],
        rail_attention_alert=_alert_class(rc["attention"]),
        library=_breakable_path(CONFIG.host_library or str(CONFIG.library_root)),
        library_attr=_attr(CONFIG.host_library or str(CONFIG.library_root)),
        output=_breakable_path(CONFIG.host_output or str(CONFIG.output_root)),
        output_attr=_attr(CONFIG.host_output or str(CONFIG.output_root)),
        ingest_line=_ingest_line(),
        ingest_warning=_ingest_warning(),
        find_watcher="0" if ACQUISITION_HIDDEN else "1",
        settings_tabs=settings_tab_bar(tab),
        library_panel=panel("library"),
        watcher_panel=panel("watcher"),
        advanced_panel=panel("advanced"),
        trash_panel=panel("trash"),
        account_panel=panel("account"),
        savebar_hidden=" hidden" if tab == "account" else "",
    )


#: P7: one book's detail window as an HTML fragment, fetched when the book is opened. HTML rather than JSON:
#: the window is a deep server-rendered tree (escaping, 40 delegated handlers, tab ids) and JSON would mean
#: rebuilding it in the browser with a second escaping path and a second place for the two to drift apart.
DETAIL_ROUTE = "/api/detail"

#: P7: a Discover search runs in a bounded worker; the page asks this route for its state and results
DISCOVER_JOB_ROUTE = "/api/discover/job"
#: GET ?asin=<ASIN>[&origin=search|for_you]: one book's window as a finished fragment (never asks the catalog)
DISCOVER_BOOK_ROUTE = "/api/discover/book"

#: P7: one Settings panel's body as an HTML fragment, fetched the first time its tab is opened
SETTINGS_PANEL_ROUTE = "/api/settings-panel"

#: the Settings page's tabs, in order: (?tab= value, label). The first is the default.
SETTINGS_TABS = (("library", "Library"), ("watcher", "Watcher"), ("account", "Account"),
                 ("advanced", "Advanced"), ("trash", "Trash"))

#: Review build: the acquisition source (the tracker, its download client, guard and IP updater, and the
#: container-only tracker values on Advanced) is not rendered on the Settings page; the Watcher tab shows
#: ACQUISITION_HIDDEN_LINE instead. With False (the default) the Watcher tab renders its tiles
#: (render_watcher_section) and Advanced lists the container-only values.
ACQUISITION_HIDDEN = False
ACQUISITION_HIDDEN_LINE = "Acquisition source \u2014 hidden in this review build."


def settings_tab(value: str) -> str:
    """The tab a ?tab= value names; anything unknown (or nothing) is the first, Library."""
    value = str(value or "").strip().lower()
    return value if value in dict(SETTINGS_TABS) else SETTINGS_TABS[0][0]


def settings_tab_bar(active: str) -> str:
    """The tab row: the library's chip pills, plain links (a refresh or bookmark keeps the tab)."""
    links = []
    for name, label in SETTINGS_TABS:
        on = name == active
        current = ' aria-current="page"' if on else ""
        links.append(f'<a class="chip{" on" if on else ""}" href="/settings?tab={name}"{current}>{label}</a>')
    return f'<nav class="chips ab-tabs" aria-label="Settings sections">{"".join(links)}</nav>'


#: the Account tab's sign-out (the rail keeps its own link too)
SIGNOUT_PANEL_HTML = (
    '<form class="ab-acct-form" method="post" action="/logout">'
    '<span class="ab-acct-title">Sign out</span>'
    '<div class="ab-acct-row"><button class="btn" type="submit">Sign out of this browser</button></div>'
    "</form>"
)


def _container_only_section() -> str:
    """Settings > Advanced: what can only be set in the container's environment, read-only. The proxy
    can carry a login, so only whether it is set is shown."""
    proxy = "set" if CONFIG.tracker_proxy else "not set"
    home = _html(CONFIG.tracker_home_ip) if CONFIG.tracker_home_ip else "not set"
    return (
        '<section class="ab-acct" id="container-only" aria-labelledby="ab-env-head">'
        '<h2 class="ab-acct-head" id="ab-env-head">Set in the container only</h2>'
        '<div class="ab-acct-who">Read from the container\'s environment; change them there and restart the '
        f"container. {_html(UNRAID_CONTAINER_ONLY_PATH)} {_html(VPN_SCOPE_NOTE)}</div>"
        '<dl class="ab-watch-grid">'
        f"<dt><code>TRACKER_PROXY</code></dt><dd>{proxy} &#8212; how tracker requests leave the container "
        "(it can hold a login, so its value is never shown)</dd>"
        f"<dt><code>TRACKER_HOME_IP</code></dt><dd>{home} &#8212; the watcher refuses to reach the tracker "
        "from this address</dd>"
        "</dl></section>"
    )


def _custom_mark(key: str, custom: bool, env_val) -> str:
    hidden = "" if custom else " hidden"
    return f'<span class="ab-custom" data-field="{key}"{hidden}>custom (was {_html(str(env_val))} from env)</span>'


def _setting_select(
    key: str, label: str, value: str, options: list[str], custom: bool, env_val,
    hint: str = "", titlecase: bool = False, labels: dict[str, str] | None = None,
) -> str:
    mark = _custom_mark(key, custom, env_val)
    selected = next((o for o in options if str(o).upper() == str(value).upper()), options[0])
    labels = labels or {}
    opt_html = "".join(
        f'<option value="{_attr(o)}"{" selected" if o == selected else ""}>'
        f'{_html(labels.get(o, o.title() if titlecase else o))}</option>'
        for o in options
    )
    hint_html = f'<div class="ab-setting-hint">{_html(hint)}</div>' if hint else ""
    return (
        f'<div class="ab-setting" data-setting="{key}">'
        f'<span class="ab-setting-label">{_html(label)}{mark}</span>'
        f"{hint_html}"
        f'<select class="ab-in" data-initial="{_attr(selected)}">{opt_html}</select>'
        "</div>"
    )


OUTPUT_FORMAT_HINT = (
    "Choose which files Audiobind writes for each book. M4B: one .m4b with chapters, "
    "tags and cover (the default). MP3: one .mp3 with chapters, tags and cover embedded. "
    "M4B + MP3 writes one M4B and one MP3 into the same folder."
)

#: the page label of each numeric setting, for save errors ("Scan interval: use a whole number ...")
SETTING_LABELS = {
    "runtime_delta": "Wrong-edition tolerance",
    "backup_enabled": "Daily snapshots",
    "backup_keep": "Snapshots to keep",
    "scan_interval": "Scan interval",
    "trash_retention_days": "Trash retention",
    "nice": "CPU priority (nice)",
    "watch_interval": "Check the wishlist every",
    "watch_per_cycle": "Books per cycle",
    "wedge_reserve": "Freeleech credits kept in reserve",
    "wedge_per_cycle": "Freeleech credits per cycle",
    "wedge_per_day": "Freeleech credits per day",
    "watch_max_unsatisfied": "Unsatisfied snatches allowed",
    "watch_max_incomplete": "Downloads in progress allowed",
    "manual_workers": "Books converting at once",
    "manual_queue_max": "Waiting list size",
    "index_max_age_days": "Check for a newer index every",
}

# Only static copy belongs here. Live tile subtitles can contain hosts, paths or account data.
_FIND_GROUPS = (
    ("library", "Output folder", "check write permissions published files", "output_path"),
    ("library", "Publishing rules", "conversion format quality floor minimum bitrate",
     "profile output_format audio_bitrate"),
    ("library", "Scanning", "schedule dry run CPU queue limits",
     "scan_interval nice manual_workers manual_queue_max dry_run"),
    ("library", "Audiobookshelf", "notify player after publishing", "abs_url abs_token"),
    ("library", "Backups", "save app data daily restore", "backup_enabled backup_keep"),
    ("library", "Optional", "automatic conversion matching edition length", "auto_convert runtime_delta"),
    ("library", "Optional", "Hardcover evidence", "hardcover_evidence hardcover_token"),
    ("library", "Optional", "enhanced matching index updates", "index_enabled index_url index_max_age_days"),
    ("watcher", "Session", "connection authentication", "tracker_cookie_name tracker_session"),
    ("watcher", "Tracker", "search and download requests",
     "tracker_url tracker_search_path tracker_search_body tracker_search_method tracker_search_encoding "
     "tracker_search_category tracker_download_path tracker_download_param tracker_freeleech_param "
     "tracker_user_agent abt_enabled"),
    ("watcher", "Download client", "torrent server connection qBittorrent Deluge Transmission rTorrent",
     "download_client qbit_category"),
    ("watcher", "Watching", "wishlist schedule spending limits",
     "vip watch_interval watch_per_cycle wedge_reserve wedge_per_day wedge_per_cycle "
     "watch_max_unsatisfied watch_max_incomplete"),
    ("watcher", "Optional", "VPN address guard", "expected_egress ip_updater"),
    ("account", "Account", "login credentials", "password username"),
    ("advanced", "Optional", "region country marketplace", "region"),
    ("trash", "Trash", "deleted books retention days", "trash_retention_days"),
)
_FIND_LABELS = {
    "profile": "Quality profile", "auto_convert": "Auto-convert tier", "audio_bitrate": "Bitrate",
    "abs_url": "Audiobookshelf address", "abs_token": "API token", "hardcover_token": "Hardcover API token",
    "index_enabled": "Enhanced matching", "index_url": "Index address", "tracker_url": "Tracker URL",
    "tracker_cookie_name": "Tracker cookie", "tracker_session": "Tracker session",
    "abt_enabled": "Second source", "vip": "VIP / Premium member", "ip_updater": "Allowed-IP updater",
    "region": "Audible store", "password": "Change password", "username": "Change username",
    "qbit_category": "Download category or label",
}
_FIND_ALIASES = {
    "tracker_cookie_name": "cookie name", "tracker_session": "session cookie value",
    "expected_egress": "ip only reach the tracker from one", "audio_bitrate": "output quality floor",
    "backup_enabled": "backup", "backup_keep": "trash", "wedge_reserve": "wedge reserve credit",
    "wedge_per_day": "wedge per day credit", "wedge_per_cycle": "wedge per cycle credit",
}


def settings_index():
    tabs = dict(SETTINGS_TABS)
    entries = []
    for tab, tile, description, keys in _FIND_GROUPS:
        if tab == "watcher" and ACQUISITION_HIDDEN:
            continue
        for key in keys.split():
            label = SETTING_LABELS.get(key) or _FIND_LABELS.get(key) or key.replace("_", " ").capitalize()
            entries.append(dict(path=f"{tabs[tab]} › {tile} › {label}", tab=tab, key=key,
                                words=description, aliases=_FIND_ALIASES.get(key, "")))
    return entries


#: QUEUE-DEPTH: the two manual-action limits on Settings > Library > Scanning
MANUAL_WORKERS_HINT = ("How many books you asked to convert run at the same time. Encoding is heavy on the "
                       "CPU, so more at once is rarely faster; the rest wait their turn.")
MANUAL_QUEUE_HINT = ("How many more of your conversion requests may wait for a free slot, first come, first "
                     "served. Past this a request is refused. 0 = no waiting list.")

WEDGE_HINTS = {
    "wedge_per_cycle": "Most freeleech credits one cycle may spend. 0 = no limit.",
    "wedge_per_day": ("Most freeleech credits spent in any rolling 24 hours (not a midnight reset): each "
                      "credit counts until 24 hours after it was spent. 0 = no daily limit, which also "
                      "switches the reserve off."),
    "wedge_reserve": ("Keep this many of the daily allowance unspent, in case you want them. 0 = no reserve. "
                      "It is measured against the daily limit, so it only applies when a daily limit is set; "
                      "a reserve at or above the daily limit means nothing is ever spent. "
                      "Counted from what Audiobind itself spent, never read from the site."),
    "watch_max_unsatisfied": ("Add nothing while this many torrents Audiobind added are still downloading or "
                              "below a 1.0 ratio, so unsatisfied snatches stay under the account's limit. "
                              "0 = no limit."),
}

VIP_HINT = (
    "Whether your account holds the tracker's top membership tier. Some trackers call it VIP, others Premium. "
    "When this is No, torrents restricted to that tier are skipped instead of attempted. "
    "(Environment variable TRACKER_VIP.)"
)

EXPECTED_EGRESS_HINT = (
    "Optional. Your VPN's exit address. If Audiobind ever sees a different address it stops before "
    "contacting the tracker, because a tracker session is often tied to one IP. Leave it empty to skip this check."
)


def _setting_range(
    key: str, label: str, value: int, vmin: int, vmax: int, suffix: str, custom: bool, env_val, hint: str = ""
) -> str:
    mark = _custom_mark(key, custom, env_val)
    hint_html = f'<div class="ab-setting-hint">{_html(hint)}</div>' if hint else ""
    return (
        f'<div class="ab-setting" data-setting="{key}">'
        f'<span class="ab-setting-label">{_html(label)}{mark}</span>'
        f"{hint_html}"
        '<div class="ab-range-wrap">'
        f'<input type="range" min="{vmin}" max="{vmax}" value="{value}" step="1" '
        f'data-initial="{value}" data-on-input="abRangeShow(this)">'
        f'<span class="ab-range-val">{value}{suffix}</span>'
        "</div></div>"
    )


def _unit_span(word: str, value: int) -> str:
    """The unit label for a number field: singular at exactly 1, and both forms kept for the live swap."""
    one = word[:-1] if word.endswith("s") else word
    shown = one if value == 1 else word
    return f'<span data-unit-one="{_attr(one)}" data-unit-many="{_attr(word)}">{_html(shown)}</span>'


def _setting_number(
    key: str, label: str, value: int, vmin: int, vmax: int, suffix: str, custom: bool, env_val, hint: str = ""
) -> str:
    mark = _custom_mark(key, custom, env_val)
    hint_html = f'<div class="ab-setting-hint">{_html(hint)}</div>' if hint else ""
    return (
        f'<div class="ab-setting" data-setting="{key}">'
        f'<span class="ab-setting-label">{_html(label)}{mark}</span>'
        f"{hint_html}"
        '<div class="ab-range-wrap">'
        f'<input type="number" class="ab-in" min="{vmin}" max="{vmax}" value="{value}" step="1" '
        f'data-initial="{value}">'
        f"{_unit_span(suffix, value)}"
        "</div></div>"
    )


def control_view() -> dict:
    """One reading of the encoder: the book encoding, its progress, the queue and the waiting list.

    2026-12-26-web-6: the library page builds its rows, its encode strip and the baseline its first poll
    compares (AB_CTL) from this one reading. Reading CONTROL field by field let the strip and the
    excluded rows describe different moments, and a queue entry that finished before the first poll
    stayed on screen."""
    current_unit = CONTROL.current_unit
    return {
        "running": bool(current_unit),
        "current_unit": current_unit,
        "current_title": CONTROL.current_title,
        "progress": CONTROL.progress or {},
        "queue": CONTROL.queue_snapshot(),
        "waiting": MANUAL_QUEUE.waiting(),
    }


def in_flight_units(ctl: dict | None = None) -> set[str]:
    """Paths of books waiting in the manual queue plus the one encoding right now (``ctl``: one reading)."""
    if ctl is None:
        units = set(CONTROL.queue_snapshot()["units"])
        current = CONTROL.current_unit
    else:
        units = set(ctl["queue"]["units"])
        current = ctl["current_unit"]
    if current:
        units.add(current)
    return units


def _ingest_line() -> str:
    """Rail footer: the watch folder is the universal way in, watcher configured or not."""
    root = ingest_mod.configured_dir()
    where = f' <span title="{_attr(root)}">{_html(root)}</span>' if root else ""
    state = "" if root and ingest_mod.ingest_root() is not None else " (off &#8212; set Watch folder in the container settings)"
    if ingest_mod.half_configured():
        state = " (off)"
    return (
        f'<br><b>watch folder</b> &larr;{where}{state}<br><small>Files dropped in the watch folder are '
        "converted whether or not the watcher is configured.</small>"
    )


def _ingest_warning() -> str:
    instructions = ingest_mod.half_configured()
    if not instructions:
        return ""
    folder = ingest_mod.configured_dir()
    if folder:
        warning = f'The watch folder <b>{_html(folder)}</b> is missing. New downloads cannot be converted.'
        summary = "How to mount this folder"
    else:
        warning = f'<b>{_html(ingest_mod.MOUNT_PATH)}</b> is mounted, but Audiobind is not watching it.'
        summary = "How to turn on the watch folder"
    return (
        f'<div class="ab-ingest-warning ab-hintbox"><p>{warning}</p>'
        f'<details><summary>{summary}</summary><p>{_html(instructions)}</p></details></div>'
    )


def _group_sentence(key: str) -> str:
    """The sentence under a group header; the runtime one names your real tolerance."""
    sentence = GROUP_REASONS.get(key, ("", ""))[1]
    pct = round(_tolerance() * 100)
    # the shipped sentence carries the default; whatever the setting is, name the real number
    return re.sub(r"\d+ % tolerance", f"{pct} % tolerance", sentence)


def grouped_rows(units: list, row, detail_panel, total_columns: int = TOTAL_COLUMNS, detail_of=None) -> str:
    """The "Needs you" table body: one header per group, most severe group first.

    Rows keep the order they arrive in (already sorted). A group is a status; its one
    sentence is the one for the reason most of its rows share.
    """
    detail_of = detail_of or _detail_dict
    out = []
    for status in group_order():
        members = [u for u in units if u.status == status]
        if not members:
            continue
        keys = [short_reason(u.status, u.confidence or "", u.note, detail_of(u))[0] for u in members]
        tally: dict[str, int] = {}
        for k in keys:
            tally[k] = tally.get(k, 0) + 1
        lead_key = max(tally, key=lambda k: (tally[k], -keys.index(k)))
        title = GROUP_TITLES[status]
        out.append(
            f'<tr class="ab-group" data-group="{status}"><td colspan="{total_columns}">'
            f'<div class="ab-group-h"><span class="ab-group-t">{title}</span>'
            f'<span class="ab-group-n">{len(members)}</span></div>'
            f'<p class="ab-group-p">{_html(_group_sentence(lead_key))}</p></td></tr>'
        )
        for unit in members:
            out.append(row(unit, group=status) + detail_panel(unit))
    return "".join(out)


def _detail_dict(unit) -> dict:
    return loads_dict(unit.detail)


#: the plain word for a confidence tier, as the details rail prints it ("Low · 42%")
MATCH_WORDS = {"HIGH": "High", "MEDIUM": "Medium", "LOW": "Low", "COLLECTION": "Collection",
               "NONE": "No match"}


def match_summary(unit, data: dict) -> tuple[str, str]:
    """("Low &middot; 42%", "Low match") - our confidence and its plain-language reason, as HTML.

    The reason is the row's Why label; a converted book has none, so it says what was merged."""
    conf = (unit.confidence or "").upper()
    match = data.get("match") or {}
    word = MATCH_WORDS.get(conf, "")
    score = match.get("score")
    head = word
    if word and score not in (None, ""):
        head = f"{word} &middot; {_pct(score)}%"
    _key, reason = short_reason(unit.status, unit.confidence or "", unit.note, data)
    numbers = reason_numbers(unit.status, unit.confidence or "", unit.note, data)
    if not reason:
        parts = _num((data.get("source") or {}).get("parts"), 1)
        reason = f"{int(parts)} split parts merged" if parts > 1 else ""
    reason = " &middot; ".join(_html(p) for p in (reason, numbers) if p)
    return head or DASH, reason


def _avg_kbps(mb, hours) -> int:
    """The average bitrate a size and a length imply (MB and hours -> kb/s); 0 when either is unknown."""
    mb, hours = _num(mb), _num(hours)
    return int(round(mb * 8000 / (hours * 3600))) if mb > 0 and hours > 0 else 0


def _rail_date(timestamp) -> str:
    ts = _num(timestamp)
    if ts <= 0:
        return DASH
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def book_rail(unit, data: dict, overrides: dict, src: dict, out: dict, now: float) -> str:
    """The book window's details rail: ASIN, match and reason, duration, narrator, series, bitrate,
    added, source. Display only; every value is already in the row's state."""
    head, reason = match_summary(unit, data)
    match = data.get("match") or {}
    narrators = "; ".join(match.get("narrators") or [])
    series = series_label(data, overrides)
    if out and out.get("mb"):
        kbps, kbps_of = _avg_kbps(out.get("mb"), out.get("hours") or unit.hours), "converted file"
    else:
        kbps = _avg_kbps(src.get("mb") or unit.src_mb, src.get("hours") or unit.hours)
        kbps_of = "source files"
    bitrate = f'&asymp; {kbps} kb/s <span class="dim">average, {kbps_of}</span>' if kbps else DASH
    asin = (
        f'<a class="ab-alink" href="{AUDIBLE_PD}{_attr(unit.asin)}" target="_blank" rel="noopener">'
        f"{_html(unit.asin)}</a>" if unit.asin else DASH
    )
    source = ingest_mod.source_dir(unit.path) if is_ingest_row(unit) else unit.path
    rows = (
        ("ASIN", asin),
        # LIBRARY-REDESIGN: the match verdict lives on the Match tab, not in the details rail
        ("Duration", fmt_hours(src.get("hours") or unit.hours)),
        ("Narrator", _html(narrators) or DASH),
        ("Series", _html(series) or DASH),
        ("Bitrate", bitrate),
        # the state keeps no first-seen time; the last change is the honest date it has
        ("Added", f'<span class="dim" title="Audiobind does not record when a book first appeared">'
                  f"not recorded</span> &middot; changed {_rail_date(unit.updated_at)}"),
        ("Source", f"<code>{_breakable_path(source)}</code>"),
    )
    items = "".join(f"<dt>{label}</dt><dd>{value}</dd>" for label, value in rows)
    return f'<aside class="ab-bw-rail" aria-label="Details"><dl>{items}</dl></aside>'


def book_history(unit, data: dict, locked: set, pin_source: str, now: float) -> list[str]:
    """The book window's History tab: what the state keeps about this book, newest first. Audiobind
    stores each book's latest state, not a timeline, and the tab says so."""
    items = [f"{_html(status_age(unit.status, unit.updated_at, now))} &middot; since "
             f"{_rail_date(unit.updated_at)}"]
    if unit.note:
        items.append(f"Last message: {_html(unit.note)}")
    if data.get("reopen"):
        items.append("Re-checked by hand and still waiting for your decision.")
    if pin_source == PIN_SOURCE_DOWNLOAD:
        items.append("Audiobind chose this edition when the wishlist downloaded this book.")
    elif "asin" in locked:
        items.append("You chose this edition.")
    other = sorted(f for f in locked if f != "asin")
    if other:
        items.append("Locked by you: " + _html(", ".join(other)) + ".")
    if unit.output:
        items.append(f'Converted to <code>{_html(Path(unit.output).name)}</code>.')
    items.append('<span class="dim">Audiobind keeps the latest state of each book, '
                 "not a full timeline.</span>")
    return items


#: chip text per status: the same words the group headers use
STATUS_CHIP_LABELS = {
    "converted": "Converted",
    "ready": "Ready",
    "review": "Check matches",
    "held": "Held",
    "failed": "Conversion failed",
    "interrupted": "Stopped",
    "gone": "Source gone",
}

#: Settings > Watcher connection tests (POST only): path -> what is tested
WATCHER_TEST_ROUTES = {"/api/watcher/test-abt": "abt",
                       "/api/watcher/test-qbit": "qbit", "/api/watcher/test-tracker": "tracker",
                       "/api/watcher/check-ip": "ip", "/api/watcher/test-session": "session"}
#: Settings > Watcher > Where it looks: fill the tracker fields from the preset file (POST only)
WATCHER_PRESET_ROUTE = "/api/watcher/preset"
#: Settings > Library > Hardcover evidence: Test connection (POST only)
HARDCOVER_TEST_ROUTE = "/api/hardcover/test"
#: Settings > Library > Audiobookshelf: Test connection (POST only)
ABS_TEST_ROUTE = "/api/abs/test"
#: Settings > Library > Enhanced matching: Update index now (POST only); progress is GET INDEX_STATUS_ROUTE
INDEX_REFRESH_ROUTE = "/api/index/refresh"
RECHECK_ACK_ROUTE = "/api/recheck-ack"
INDEX_STATUS_ROUTE = "/api/index/status"
#: Settings > Library > Rebuild audit: a read-only GET (ffprobe once per published book)
REBUILD_AUDIT_ROUTE = rebuildaudit.ROUTE

#: routes do_POST serves and do_GET does not: a GET on one is 405 + "Allow: POST", never the page
#: shell (/api/series, /api/wishlist, /api/watcher, /api/discover/recommendations take both)
POST_ONLY_ROUTES = {
    "/logout": "sign out with POST",
    "/api/account": "account changes are a POST",
    "/api/credentials": "creating a credential is a POST",
    "/api/credentials/revoke": "revoking a credential is a POST",
    "/api/recheck-failed": "This action requires POST. Use the Re-check failed matches button.",
    "/api/unit": "unit actions are a POST",
    "/api/backup/now": "snapshots require a POST",
    "/api/backup/restore": "snapshots require a POST",
    "/api/backup/restore/cancel": "snapshots require a POST",
    "/api/trash/restore": "restoring files requires a POST",
    "/api/trash/purge": "purging files requires a POST",
    "/api/settings": "settings are saved with a POST",
    "/api/series/prefer": "series preferences are saved with a POST",
    "/api/wishlist/remove": "this wishlist action is a POST",
    "/api/wishlist/retry": "this wishlist action is a POST",
    "/api/wishlist/reject": "this wishlist action is a POST",
    "/api/wishlist/unblock": "this wishlist action is a POST",
    "/api/wishlist/requeue": "this wishlist action is a POST",
    "/api/wishlist/title": "this wishlist action is a POST",
    "/api/discover/want-series": "adding a series to the wishlist is a POST",
    "/api/library/abs-layout": "the layout tool is a POST",
    "/api/control": "control actions are a POST",
    wizard_mod.API: "the setup guide's answers are a POST",
    **{route: "a connection test is a POST" for route in WATCHER_TEST_ROUTES},
    HARDCOVER_TEST_ROUTE: "a connection test is a POST",
    ABS_TEST_ROUTE: "a connection test is a POST",
    INDEX_REFRESH_ROUTE: "an index update is a POST",
    RECHECK_ACK_ROUTE: "acknowledging a re-check is a POST",
    WATCHER_PRESET_ROUTE: "filling from the preset file is a POST",
}

#: P6: the scope an API credential needs for each POST route ("read" < "write"). OWNER routes are for the
#: signed-in owner only (the browser session, or the deprecated account-password Bearer): no API
#: credential ever reaches them. A POST route missing from this table is OWNER, so a new route is
#: refused to credentials until someone classifies it. Every GET is a read (GET_OWNER_ONLY aside).
ROUTE_SCOPES = {
    # the owner's account and the credentials themselves
    "/api/account": auth_mod.OWNER,
    "/api/credentials": auth_mod.OWNER,
    "/api/credentials/revoke": auth_mod.OWNER,
    # library, control and settings
    "/api/recheck-failed": "write",
    "/api/cover/retry": "write",
    "/api/unit": "write",  # and /api/unit/<anything>, see route_scope()
    "/api/backup/now": "write",
    "/api/backup/restore": "write",
    "/api/backup/restore/cancel": "write",
    "/api/trash/restore": "write",
    "/api/trash/purge": "write",
    "/api/settings": "write",
    "/api/series": "write",
    "/api/series/prefer": "write",
    "/api/wishlist": "write",
    "/api/wishlist/remove": "write",
    "/api/wishlist/retry": "write",
    "/api/wishlist/reject": "write",
    "/api/wishlist/unblock": "write",
    "/api/wishlist/requeue": "write",
    "/api/wishlist/title": "write",
    "/api/discover/want-series": "write",
    "/api/discover/recommendations": "write",  # the POST refreshes the stored result
    "/api/watcher": "write",
    "/api/watcher/preset": "write",
    "/api/index/refresh": "write",
    "/api/recheck-ack": "write",
    "/api/library/abs-layout": "write",
    "/api/control": "write",
    wizard_mod.API: "write",
    # connection tests and the overview probes store nothing, but they make the server call out
    # (to a URL / token the request may carry), so a read credential does not get them
    **dict.fromkeys(WATCHER_TEST_ROUTES, "write"),
    HARDCOVER_TEST_ROUTE: "write",
    # audiobind-F14: the only test that calls an address the request types, and it answers which of
    # "could not reach" / "answered 404" / "refused that token" happened - with a leaked write token
    # that maps the internal network from inside the container. It is the Settings button, so owner only.
    ABS_TEST_ROUTE: auth_mod.OWNER,
    OVERVIEW_CHECK_ROUTE: "write",
}
#: GET paths that are not plain reads
GET_OWNER_ONLY = ("/api/credentials", "/api/account")
#: 2026-12-19-web-9: Settings panels (GET SETTINGS_PANEL_ROUTE?tab=) that show the owner's account (the
#: username and the credential inventory), so no API credential gets them
SETTINGS_OWNER_TABS = ("account",)


def route_scope(method: str, path: str) -> str:
    """The scope a request needs: "read", "write" or OWNER. ``path`` is the request target, query included:
    the Settings panel route's scope depends on its ?tab=."""
    clean, _, query = path.partition("?")
    clean = clean.rstrip("/")
    if method in ("GET", "HEAD"):
        if any(clean == p or clean.startswith(p + "/") for p in GET_OWNER_ONLY):
            return auth_mod.OWNER
        if clean == SETTINGS_PANEL_ROUTE:
            # the tab exactly as the handler reads it (first value, render_settings_panel's normalising)
            tab = parse_qs(query, keep_blank_values=True).get("tab", [""])[0]
            if str(tab).strip().lower() in SETTINGS_OWNER_TABS:
                return auth_mod.OWNER
        return "read"
    if clean.startswith("/api/unit/"):
        clean = "/api/unit"
    return ROUTE_SCOPES.get(clean, auth_mod.OWNER)


#: ?status= values that open the "Needs you" view
ATTENTION_ALIASES = ("attention", "needs-you")


#: QUEUE-DEPTH: rows shown in the strip; the rest are summed in one line
WAITING_ROWS_SHOWN = 20


def waiting_position_label(position: int) -> str:
    """"Waiting to convert · 2 ahead" for a 1-based place on the waiting list; first in line says so."""
    return "Waiting to convert \u00b7 " + waiting_ahead_label(position)


def waiting_ahead_label(position: int) -> str:
    """"2 ahead" for a 1-based place on the waiting list; first in line is "next in line"."""
    ahead = position - 1
    return "next in line" if ahead == 0 else f"{ahead} ahead"


def waiting_rows(state, waiting: list[dict]) -> str:
    """The waiting list as rows in the queue strip: each book's title and where it stands."""
    if not waiting:
        return ""
    rows = []
    for entry in waiting[:WAITING_ROWS_SHOWN]:
        row = state.get(entry["unit"])
        title = row.title if row is not None and row.title else entry["unit"]
        rows.append(
            f'<li data-path="{_attr(entry["unit"])}" data-position="{entry["position"]}">'
            f'<span class="ab-qwait-title">{_html(title)}</span>'
            f'<span class="ab-qwait-pos">{_html(waiting_position_label(entry["position"]))}</span></li>'
        )
    more = len(waiting) - WAITING_ROWS_SHOWN
    if more > 0:
        rows.append(f'<li class="ab-qwait-more"><span class="ab-qwait-pos">and {more} more waiting'
                    "</span></li>")
    return f'<ol class="ab-qwait" aria-label="Waiting list">{"".join(rows)}</ol>'


def queue_reconcile_control(count: int) -> str:
    if count:
        label = f"{count} {'row whose source is' if count == 1 else 'rows whose sources are'} gone"
        text = f'<span>{label} &mdash; </span>'
        button = "Clear them"
    else:
        text, button = "", "Check for missing sources"
    return (
        f'<p class="ab-note">{text}<button type="button" class="btn" '
        f'data-on-click="act(\'reconcile_queue\')">{button}</button></p>'
    )


def book_revision(unit, overrides, locked, pin):
    """Carry the displayed values with the row timestamp so a stale client can see the diff."""
    return {"updated_at": State.reopen_rev(unit.updated_at), "asin": pin or (unit.asin or "").strip(),
            **overrides_mod.describe(overrides), "locked": sorted(locked)}


def current_book_revision(state, path):
    unit = state.get(path)
    if unit is None:
        return None
    return book_revision(unit, state.get_overrides(path), state.locked_fields(path),
                         state.get_asin_override(path))


class BookChanged(Exception):
    def __init__(self, previous, current):
        old = previous if isinstance(previous, dict) else {}
        changes = [{"field": key, "old": old.get(key), "new": value}
                   for key, value in current.items() if key != "updated_at" and old.get(key) != value]
        if not changes:
            changes.append({"field": "updated_at", "old": old.get("updated_at"),
                            "new": current["updated_at"]})
        self.body = {"error": "This book changed in another window. Review the changes and try again.",
                     "changes": changes, "revision": current}


def check_book_revision(state, path, payload):
    if "revision" in payload:
        current = current_book_revision(state, path)
        if current is None:
            raise WriterBusy("This book is no longer here. Reload the page.")
        if payload["revision"] != current:
            raise BookChanged(payload["revision"], current)


def render_detail(state, unit) -> str:
    """One book's detail window (P7: built when the book is opened, by GET /api/detail - never for every
    row of a page). Header, the four tabs and the details rail, for ``unit`` as the database holds it now."""
    now = time.time()
    path = unit.path
    data = _detail_dict(unit)
    custom_overrides = state.get_overrides(path) or {}
    locked = state.locked_fields(path)
    asin_pin = state.get_asin_override(path)
    pin_source = state.get_pin_source(path)
    replacement = state.wishlist_replacing([path]).get(path)
    series_view = _detail_series_view(state, path)
    ingest_row = is_ingest_row(unit)
    src = data.get("source") or {}
    out = data.get("output") or {}
    if not out and unit.output:
        out = {
            "path": unit.output,
            "mb": unit.out_mb,
            "hours": unit.hours,
            "chapters": unit.chapters,
            "chapters_from": "",
        }

    mb = src.get("mb") or unit.src_mb
    size = f"{mb:.0f} MB &middot; " if mb else ""
    codecs = " + ".join(src.get("codecs") or [])
    n_parts = src.get("parts", 1)
    n_files = src.get("files") or unit.files
    before = [
        "{nf} audio file{fs} in {np} part{ps}".format(
            nf=n_files, fs="" if n_files == 1 else "s", np=n_parts, ps="" if n_parts == 1 else "s"
        ),
        # a row with no match yet has no hours at all: say so instead of crashing the page
        ("{sz}{hr:.2f} hours of audio".format(sz=size, hr=src.get("hours") or unit.hours)
         if (src.get("hours") or unit.hours) else f"{size}length not measured yet"),
        ("Audio format: " + codecs if codecs else "Audio format not detected in the files")
        + (" &middot; {} ch".format(", ".join(src.get("channels") or [])) if src.get("channels") else ""),
        (
            # the container path of the torrent folder, which Audiobind only ever reads
            "Watch folder source (read-only, still seeding): "
            f'<span class="dim"><code>{_html(ingest_mod.source_dir(unit.path))}</code></span>'
            if ingest_row
            else f'<span class="dim"><code>{_html(unit.path)}</code></span>'
        ),
    ]
    if out:
        after = [
            "<code>{nm}</code>".format(nm=_html(Path(out.get("path", "")).name)),
            "{mb:.0f} MB &middot; {hr:.2f} h".format(mb=out.get("mb") or 0, hr=out.get("hours") or 0),
            "{ch} chapters ({cf})".format(
                ch=out.get("chapters", 0), cf=_html(str(out.get("chapters_from") or ""))
            ),
            '<span class="dim">{op}</span>'.format(op=_html(str(out.get("path") or ""))),
        ]
        if unit.output and not drift.resolve_output(unit):
            # SELF-CORRECT-6: the row stays as it is (status, history); it just says so
            after.insert(0, '<span class="ab-out-gone">The published file is no longer in the output '
                            "folder, so it was moved or deleted outside Audiobind; check the output "
                            "folder before you convert this book again.</span>")
    else:
        after = [
            "Nothing converted yet &mdash; still in your source folder.",
            "Once it converts: <b>one M4B</b> with chapters, cover and tags, filed into your library.",
        ]

    match_data = data.get("match") or {}
    mtitle = match_data.get("title") or unit.title
    decision = [f"Audible match: <b>{_html(mtitle)}</b>"]
    authors = match_data.get("authors") or []
    if authors:
        decision.append("Author: <b>{a}</b>".format(a=_html("; ".join(authors))))
    narrators = match_data.get("narrators") or []
    if narrators:
        decision.append("Narrated by <b>{n}</b>".format(n=_html("; ".join(narrators))))
    if unit.confidence:
        decision.append(f"Match confidence: <b>{_html(unit.confidence)}</b>")
    if unit.asin:
        decision.append(
            f'ASIN <a class="ab-alink" href="https://www.audible.com/pd/{_attr(unit.asin)}" '
            f'target="_blank" rel="noopener">{_attr(unit.asin)}</a>'
        )
    else:
        decision.append("ASIN &mdash;")
    if unit.note:
        decision.append(_html(unit.note))

    tier = str(effective_val("auto_convert") or "high")
    why, todo = explain(unit.status, unit.confidence or "", unit.note, data, tier=tier)

    # status-specific plain-English section titles
    why_headers = {
        "review": "Why it's waiting for you",
        "held": "Why it's paused",
        "failed": "Why it failed",
        "ready": "Why nothing was written",
        "interrupted": "Why it stopped",
        "converted": "What happened",
    }
    why_header = why_headers.get(unit.status, "Status")

    meter = ""
    if unit.confidence in ("LOW", "MEDIUM", "HIGH"):
        cells = "".join(
            '<span class="{cls}">{t}</span>'.format(
                cls="ab-on" if t == unit.confidence else "ab-off", t=t
            )
            for t in ("LOW", "MEDIUM", "HIGH")
        )
        meter = (
            f'<div class="ab-meter">{cells}</div>'
            f'<div class="ab-meterhint">{unit.confidence.capitalize()} confidence &middot; How sure we are this is the '
            "right book</div>"
        )

    # a manual re-check (Retry now / Choose the exact Audible edition) that still ended in a
    # decision-needed state says so up top
    # The reason the conversion stopped, said where it is asked for. The failure advice used to
    # send people to a "conversion error" view that no screen ever rendered: the message was
    # recorded in units.note and only surfaced inside the Match tab's evidence list.
    conv_error = ""
    if unit.status in ("failed", "interrupted") and unit.note:
        conv_error = (
            '<div class="ab-bw-err" role="note">'
            '<h4 class="ab-bw-err-head">What Audiobind recorded</h4>'
            f'<p class="ab-bw-err-body">{_html(unit.note)}</p>'
            '<p class="ab-bw-err-hint">Convert runs the conversion again. If it ends the same '
            'way, the message above is what it hit.</p>'
            "</div>"
        )

    banner = ""
    if data.get("reopen") and unit.status in ("review", "held", "failed"):
        tier = str(effective_val("auto_convert") or "high").lower()
        if unit.status == "review":
            if tier == "off":
                btxt = (
                    "<b>Re-checked &mdash; still needs your decision.</b> "
                    "Auto-convert is off, so every book waits for your OK."
                )
            else:
                btxt = (
                    "<b>Re-checked &mdash; still not confident enough.</b> "
                    "ASIN {a} matches at <b>{c}</b>, below your {t} "
                    "auto-convert setting."
                ).format(a=_html(unit.asin or "the one you set"), c=unit.confidence or "?", t=tier)
        elif unit.status == "held":
            # 2026-12-25-ux-7: the banner names the hold reason the row and the explanation use
            # (advice.short_reason). A missing disc, an unsafe name or a catalog miss is held before
            # any runtime comparison, so calling it "not a runtime match" contradicted the panel.
            hold_key, hold_label = short_reason(unit.status, unit.confidence or "", unit.note, data)
            if hold_key == "narrator_conflict":
                conflict = narrator_conflict(unit.note, data)
                btxt = (
                    "<b>Re-checked &mdash; still a different narrator.</b> "
                    "Your files are read by {m}; {a} is read by {t}."
                ).format(m=_html(conflict["file"]), a=_html(conflict["asin"]),
                         t=_html(" and ".join(conflict["catalog"])))
            elif hold_key == "download_conflict":
                # 2027-01-01-ux-3: a shared download folder is a question of which book it holds
                claimed = " and ".join(
                    _html(f'"{title}" ({asin})' if title else asin)
                    for asin, title in download_conflict(unit.note) if title or asin
                ) or "more than one book"
                btxt = (
                    "<b>Re-checked &mdash; still claimed by more than one download.</b> "
                    f"The wishlist downloaded {claimed} into this folder. Choose the right ASIN "
                    "for the book it really holds."
                )
            elif hold_key in ("runtime_short", "runtime_long", "runtime_gap"):
                btxt = (
                    "<b>Re-checked &mdash; still not a runtime match.</b> "
                    "This edition still disagrees with the catalog runtime."
                )
            else:
                held_words = {
                    "incomplete_book": "a disc or part is still missing",
                    "unsafe_name": "a file name is still unsafe",
                    "no_catalog_match": "still no catalog match",
                    "damaged_files": "a source file still can't be read",
                    "unmeasured": "a file still can't be measured",
                }
                words = held_words.get(hold_key) or f"still held: {_html(hold_label.lower())}"
                btxt = f"<b>Re-checked &mdash; {words}.</b>"
        else:
            btxt = "<b>Re-checked &mdash; the conversion failed again.</b>"
        banner = f'<div class="ab-rebanner">{btxt}</div>'

    def block(title, items):
        return f"<div><h4>{title}</h4><ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul></div>"

    custom = overrides_mod.describe(custom_overrides)
    # Q-B12: the boxes' placeholders are the recorded series the file is tagged with when
    # nothing is typed, and a fallback to the Audible search value says so
    base_series, base_seq, _src = overrides_mod.series_of(match_data, {})
    series_note = series_source_note(data, custom_overrides)
    series_note_html = (
        f'<p class="ab-hint ab-series-note">{_html(series_note)}</p>' if series_note else ""
    )

    def field(key, label_str, catalog_value, width_hint=""):
        placeholder = _attr(catalog_value or "catalog value")
        on = " ab-locked" if key in locked else ""
        return (
            f'<div class="ab-field{on}"><span class="ab-lab">{label_str}{lock_chip(key, key in locked)}</span>'
            f'<input class="ab-in" data-field="{key}" value="{_attr(custom[key])}" '
            f'placeholder="{placeholder}" spellcheck="false" autocomplete="off" '
            f'aria-label="{_attr(label_str)}" '
            f'data-on-keydown="abEnterClicks(event,this)"{width_hint}></div>'
        )

    # f-strings only: user text must never sit inside a str.format() template,
    # or one brace in a folder name or override takes the whole page down
    editor = (
        f'<div class="ab-edit" data-path="{_attr(unit.path)}"><h4>Metadata</h4>'
        '<p class="ab-hint">Editing a field locks it automatically &mdash; a rescan, '
        "re-check or re-rip will never overwrite it again. One click unlocks. The lock "
        "lives with the book, so it survives restarts and rescans. What you set wins over "
        "the catalog when this book is converted - tags, metadata.json and the author/title "
        "layout. Leave a box empty to use the catalog value; separate several names with a "
        "semicolon.</p>"
        '<div class="ab-grid">'
        + field("title", "title", match_data.get("title") or unit.title)
        + field(
            "authors",
            "author(s)",
            "; ".join(match_data.get("authors") or ([unit.author] if unit.author else [])),
        )
        + field("narrator", "narrator(s)", "; ".join(match_data.get("narrators") or []))
        + field("series", "series", base_series)
        + field("series_index", "series index", base_seq)
        + "</div>"
        + series_note_html
        + '<div class="ab-editbar">'
        '<button class="ab-save" data-enter data-on-click="abSaveMeta(this)">Save metadata</button>'
        '<span class="ab-fb" role="status"></span></div></div>'
    )

    # other editions the catalog search also scored highly, each available to compare
    editions_html = ""
    try:
        alternates = json.loads(unit.alternates) if getattr(unit, "alternates", "") else []
    except ValueError:
        alternates = []
    if not isinstance(alternates, list):
        alternates = []
    others = [
        a for a in alternates if isinstance(a, dict) and a.get("asin") and a.get("asin") != unit.asin
    ][:4]
    # rows recorded since 0.15.0 carry the matcher's evidence: show the "why this match"
    # block in place of the plain match list and the "Other editions seen" list
    evidence = evidence_html(unit, data, alternates, custom_overrides, locked)
    if evidence:
        others = []
    if others:
        edition_rows = []
        # AB-EDITION-RESOLVE: each edition's length against the files - the deciding number
        files_hours = _num((data.get("source") or {}).get("hours")) or _num(data.get("hours"))
        tolerance = _tolerance()
        for alt in others:
            edition_rows.append(
                (
                    '<div class="ab-edition">'
                    '<span class="ab-edmain"><b>{ko}{ti}</b>'
                    '<span class="ab-edsub">{au} &middot; '
                    '<a class="ab-alink" href="https://www.audible.com/pd/{a}" '
                    'target="_blank" rel="noopener">{a}</a> &middot; {rt}</span></span>'
                    '{choice}</div>'
                ).format(
                    choice=_edition_comparison(unit, match_data, alt, custom_overrides, locked),
                    ko=knockoff_badge(alt),
                    ti=_html(str(alt.get("title") or "")),
                    au=_html("; ".join(alt.get("authors") or [])),
                    a=_attr(str(alt.get("asin"))),
                    rt=edition_runtime(alt, files_hours, tolerance),
                )
            )
        editions_html = (
            '<div class="ab-editions"><h4>Other editions seen</h4>'
            + "".join(edition_rows)
            + '<p class="ab-hint">Audible entries the search also scored highly for '
            "this book - different narrations or editions of the same title. "
            "Using one chooses it as this book's edition, and every later scan keeps it.</p></div>"
        )

    asin_btn = (
        '<button data-enter title="Choose the exact Audible edition and check this book against it." '
        'data-on-click="abUnitAction(this,\'set_asin\')">Choose the exact Audible edition</button>'
    )

    explain_html = (
        '<div class="explain">'
        + f'<div><h4 class="ab-detail-reason" tabindex="-1">{why_header}</h4>'
        + f'<p>{_html(why)}</p>{meter}'
        + f'<div class="ab-meterhint ab-panel-age">{_html(status_age(unit.status, unit.updated_at, now))}</div></div>'
        + f'<div class="todo"><h4>Your options</h4><p>{_html(todo)}</p></div>'
        + "</div>"
    )
    # 2026-12-26-web-9: the box holds the pin (asin_override) - what Choose and Convert use - not the
    # last match (asin), which a queued or unsuccessful pin leaves behind. Pressing Choose on the old
    # match would re-pin the wrong edition. When the two differ, the last match is named beside it.
    last_match = (unit.asin or "").strip()
    asin_box = asin_pin or last_match
    matched_html = (
        f'<span class="ab-pinmatched">Last matched edition: {_html(last_match)}</span>'
        if asin_pin and last_match and last_match.upper() != asin_pin.strip().upper() else ""
    )
    actions = (
        '<div class="ab-pinrow">'
        + '<span class="ab-pinlab">Paste the ASIN, the code for this edition on Audible.</span>'
        + '<input data-asin value="{av}" data-saved-asin="{av}" placeholder="ASIN, e.g. B005EHN61O" '
        'aria-label="ASIN, the code for this edition on Audible" '
        'autocomplete="off" autocapitalize="characters" spellcheck="false" maxlength="14" '
        'data-on-input="abAsinTyped(this)" '
        'data-on-keydown="abEnterClicks(event,this)">'.format(av=_attr(asin_box))
        + asin_btn
        + lock_chip("asin", "asin" in locked)
        + matched_html
        + '<span class="ab-pinhint">Choosing it keeps the match - every future '
        "scan checks this book against this exact entry instead of guessing. "
        "Passes your confidence setting &rarr; converts automatically. Still "
        "too unsure &rarr; this panel re-opens with the reason.</span>" + "</div>"
    )
    delete_source_attr = f' data-source="{SOURCE_INGEST}"' if ingest_row else ""
    delete_label = "Remove from library" if ingest_row else "Delete"
    reopen_attr = (
        f' data-reopen="1" data-reopen-rev="{State.reopen_rev(unit.updated_at)}"'
        if data.get("reopen") and unit.status in ("review", "held", "failed") else ""
    )
    after_title = "What you got" if out else "What you'll get"
    toprow = '<div class="ab-toprow"><div class="ab-topmain">' + explain_html + actions + "</div></div>"

    # LIBRARY-REDESIGN: the book window. Header (cover, title, author, status, match, the four
    # existing actions), then Overview / Files / History tabs and the details rail. P7: built per request
    # (GET /api/detail) and put in the one dialog when the row is opened.
    n = 0  # one book window is on the page at a time, so its tab ids need no per-page counter
    match_html, match_title = match_cell(
        unit, data, custom_overrides, asin_pin,
        pin_source=pin_source,
    )
    match_attr = f' title="{_attr(match_title)}"' if match_title else ""
    # Re-download queues a replacement job and deletes nothing (P3-replace). A book with no ASIN has
    # nothing to search for, so the button says why instead of queuing a search it cannot run.
    # 2026-12-17-ux-8: a library-only install (no watcher) has nobody to fetch the copy and no
    # Wishlist to manage the job from, so the button is off and the window says what to set up.
    _asin = (unit.asin or "").strip()
    redownload_hint = ""
    if not watcher_mod.configured():
        redownload_button = (
            '<button type="button" class="btn ab-bw-redl" disabled '
            'title="Re-download asks your tracker for a fresh copy, so downloading has to be set up '
            'first in Settings &rsaquo; Watcher.">Re-download</button>'
        )
        redownload_hint = (
            '<p class="ab-hint ab-bw-redl-hint">Re-download asks your tracker for a fresh copy, '
            "so it needs downloading set up first: "
            '<a href="/settings?tab=watcher">Settings &rsaquo; Watcher</a>.</p>'
        )
    elif valid_asin(_asin):
        redownload_button = (
            '<button type="button" class="btn ab-bw-redl" '
            'title="Ask the tracker for a fresh copy. Nothing is deleted: this copy is kept until the '
            'new one has converted." '
            'data-on-click="unitRedownload(this)" '
            f'data-path="{_attr(unit.path)}" data-title="{_attr(unit.title or unit.path)}" '
            f'data-asin="{_attr(_asin)}"{delete_source_attr}>Re-download</button>'
        )
    else:
        redownload_button = (
            '<button type="button" class="btn ab-bw-redl" disabled '
            'title="Re-download needs an ASIN to search for: match this book, or paste its ASIN, '
            'first.">Re-download</button>'
        )
    # A book whose conversion was refused because a file already sits at its output path: the
    # owner's answer is "replace it and encode again", so the file is moved aside, named in the
    # confirm, and only discarded once a fresh encode has landed.
    replace_button = ""
    if str(unit.note or "").startswith("Output collision:"):
        # The file named in the refusal is what the operator has to judge; the folder is only
        # known once the book has published, so never print a bare "." when it is not.
        in_the_way = str(unit.note or "").split("Output collision:", 1)[1].split(" already exists", 1)[0]
        folder = str(Path(str(unit.output)).parent) if str(unit.output or "").strip() else ""
        replace_button = (
            '<button type="button" class="warn" title="Move the existing file aside and encode '
            'this book again" data-replace-file="' + _attr(in_the_way.strip())
            + '" data-replace-folder="' + _attr("" if folder in ("", ".") else folder)
            + '" data-on-click="abUnitAction(this,\'replace\')">Replace and convert</button>'
        )
    split_button = (
        '<button type="button" class="btn ab-bw-split" title="See the books in this folder and split it '
        'into one book each. Nothing is moved or written." '
        'data-on-click="abSplitBooks(this)">Split into books…</button>'
        if split_offered(state, unit) else ""
    )
    actions_row = (
        '<div class="ab-bw-actions">'
        '<button type="button" title="Ask Audible about this book again and convert it if it passes your '
        "rules. An ASIN you set is kept.\" "
        "data-on-click=\"abUnitAction(this,'recheck')\">Check match</button>"
        '<button type="button" class="warn" title="Convert this book even though the automatic checks '
        'flagged it." data-force '
        f'data-edition="{_attr(edition_label(unit, data))}" '
        "data-on-click=\"abUnitAction(this,'force')\">Convert</button>"
        '<button type="button" title="Paste the exact Audible edition (its ASIN) for this book." '
        'data-on-click="abUseAsin(this)">Use this ASIN</button>'
        + replace_button
        + split_button
        + redownload_button +
        '<button type="button" class="btn danger ab-bw-delete" '
        'title="Review what this delete will remove" '
        f'data-delete-preflight="{DELETE_PREFLIGHT_ROUTE}" data-on-click="unitDelete(this)" '
        f'data-path="{_attr(unit.path)}" data-title="{_attr(unit.title or unit.path)}"'
        f"{delete_source_attr}>{delete_label}</button></div>"
        + redownload_hint
    )
    head = (
        '<header class="ab-bw-head">'
        + cover_tile(unit, big=True, pin=asin_pin)
        + '<div class="ab-bw-headmain">'
        + f'<h2 class="ab-bw-title">{_html(unit.title or unit.path)}</h2>'
        + f'<p class="ab-bw-author">{_html(unit.author or "") or DASH}</p>'
        + f'<p class="ab-bw-pills">{status_pill(unit.status)}'
        + f'<span class="ab-bw-match"{match_attr}>{match_html}</span></p>'
        + (f'<p class="ab-bw-replace" role="status"><b>{_html(repl[0])}.</b> {_html(repl[1])}</p>'
           if (repl := replacement_notice(replacement))[0] else "")
        + actions_row
        + "</div></header>"
    )
    tabs = (("overview", "Overview"), ("match", "Match"), ("files", "Files"), ("history", "History"))
    # A book in review or held is in that state for one reason - its match - so the window opens
    # on the evidence that explains it. A converted or ready book opens on Overview, which is
    # about the book itself.
    needs_match = unit.status in NEEDS_MATCH_STATUSES
    first = "match" if needs_match else "overview"
    tablist = (
        '<div class="ab-bw-tabs" role="tablist" aria-label="Book details">'
        + "".join(
            f'<button type="button" role="tab" id="ab-bwt-{n}-{key}" aria-controls="ab-bwp-{n}-{key}" '
            f'class="{"ab-tab-issue" if key == "match" and needs_match else ""}" '
            f'data-tab="{key}" aria-selected="{"true" if key == first else "false"}" '
            f'tabindex="{0 if key == first else -1}" data-on-click="abTabClick(this)" '
            f'data-on-keydown="abTabKey(event,this)">{label}</button>'
            for i, (key, label) in enumerate(tabs)
        )
        + "</div>"
    )

    def tabpanel(key: str, body: str) -> str:
        hidden = "" if key == first else " hidden"
        return (
            f'<div class="ab-bw-panel" role="tabpanel" id="ab-bwp-{n}-{key}" '
            f'aria-labelledby="ab-bwt-{n}-{key}" tabindex="0"{hidden}>{body}</div>'
        )

    # LIBRARY-REDESIGN: Overview answers "what is this book?", not "how was it matched".
    # The synopsis is fetched once when the window opens (the catalogue record is normally
    # already cached); the match evidence lives on its own tab.
    synopsis = (
        '<div class="ab-bw-syn" data-path="{path}">'
        '<p class="ab-bw-syn-lede"></p>'
        '<h4 class="ab-bw-syn-head">About this book</h4>'
        '<div class="ab-bw-syn-wrap"><div class="ab-bw-syn-body ab-clamped">'
        '<p class="ab-bw-syn-wait">Loading the description…</p></div></div>'
        '<button type="button" class="ab-syn-more" hidden data-on-click="abSynMore(this)">Show '
        'more</button>'
        "</div>"
    ).format(path=_attr(unit.path))
    # 2026-12-25-ux-7: the re-check banner sits with the explanation it qualifies. A held or review
    # book opens on Match, so it goes above "Why it's paused"; a failed one opens on Overview, beside
    # the recorded error.
    match_banner, overview_banner = (banner, "") if needs_match else ("", banner)
    overview = conv_error + overview_banner + synopsis + series_hook_html(series_view)
    match = (
        match_banner
        + toprow
        + '<div class="ab-detail-match" tabindex="-1" aria-label="The Audible match">'
        + (evidence or block("The Audible match", decision))
        + index_line(data)
        + "</div>"
        + editions_html
        + editor
    )
    files = block("Your source files", before) + block(after_title, after)
    # 2026-12-17-ux-1: an unrecoverable publication blocks every book operation on this book and its
    # output folder; the Delete refusal sends the operator here, so the release control lives here
    quarantine = state.publication_quarantine(path)
    if quarantine:
        files = (
            '<div class="ab-bw-quarantine"><h4>Publication quarantine</h4>'
            f'<p role="status">{_html(quarantine)}</p>'
            '<p class="ab-hint">Inspect the published files, backups and staged files in the output '
            "folder first. Dismissing leaves them all on disk and lets book operations resume.</p>"
            '<button type="button" class="warn" data-on-click="abUnitAction(this,'
            "'dismiss_publication_quarantine')\">Dismiss publication quarantine</button></div>"
        ) + files
    history = block("History", book_history(unit, data, locked, pin_source, now))
    rail = book_rail(unit, data, custom_overrides, src, out, now)
    revision = book_revision(unit, custom_overrides, locked, asin_pin)
    return (
        f'<section class="dd" data-path="{_attr(unit.path)}" '
        f'data-open-tab="{first}"{reopen_attr} data-revision="{_attr(json.dumps(revision))}">'
        + head
        + tablist
        + tabpanel("overview", overview)
        + tabpanel("match", match)
        + tabpanel("files", files)
        + tabpanel("history", history)
        + rail
        + "</section>"
    )


def split_offered(state: State, unit) -> bool:
    """AB-MULTIBOOK-SPLIT: a Review / held row whose folder is one flat folder of 2+ audio files with no
    stored split gets the Split into books button. One folder listing, only for such rows."""
    if unit.status not in ("review", "held") or BUCKET_SEPARATOR in unit.path:
        return False
    found = ingest_mod.find_any_unit(unit.path, state)
    return bool(found and not found.multi_part and not found.key and found.n_files >= 2
                and state.get_split(found.rel_path, found.source) is None)


def _page_number(raw) -> int:
    """?page= as a number: 1 for anything that is not a whole number of 1 or more."""
    try:
        return max(1, int(str(raw or "1").strip()))
    except ValueError:
        return 1


def _library_href(**fields) -> str:
    """The library page's address for these filters. Only what is set is named, so the plain library stays
    ``/``; the page is left out for page 1."""
    pairs = [(key, str(value)) for key, value in fields.items() if value not in ("", None, 1)]
    return "/" + ("?" + urlencode(pairs) if pairs else "")


def _library_pager(shown: int, page: int, pages: int, href) -> str:
    """"Showing 401-800 of 1,234" with Previous and Next, or nothing when everything fits on one page.
    ``href(n)`` is the address of page n with every filter the request carried."""
    if pages <= 1:
        return ""
    first = (page - 1) * MAX_ROWS + 1
    last = min(shown, page * MAX_ROWS)

    def step(label: str, target: int, rel: str) -> str:
        if not 1 <= target <= pages:
            return f'<span class="btn ab-pager-off" aria-disabled="true">{label}</span>'
        return f'<a class="btn" rel="{rel}" href="{_attr(href(target))}">{label}</a>'

    return (
        '<nav class="ab-pager" aria-label="Library pages">'
        f'{step("&lsaquo; Previous", page - 1, "prev")}'
        f'<span class="ab-pager-range" aria-live="polite">Showing {first:,}&ndash;{last:,} of {shown:,}'
        f' &middot; page {page} of {pages}</span>'
        f'{step("Next &rsaquo;", page + 1, "next")}</nav>'
    )


def render(state, status: str = "", query: str = "", view_mode: str = "", book: str = "",
           page: int = 1, series: str = "", source: str = "") -> str:
    """The library page. ``view_mode`` is ?view= (grid / list / table); anything else is grid, and the
    page script then applies the mode remembered in localStorage unless the address names one.
    ``book`` is ?book=<path> (an owned tile on the Series page): with no status it opens on All, not
    Needs you, and that book's row is on the page even past its page, so the page script can open it.
    ``page`` (?page=, 1-based, MAX_ROWS books each), ``series`` (?series=) and ``source`` (?source=library or
    ingest) are filters of the same kind as ``status`` and ``query``: the server applies them to the whole
    library and every Previous / Next link carries them."""
    mode = (view_mode or "").strip().lower()
    mode = mode if mode in VIEW_MODES else VIEW_MODES[0]
    # ux-10: the revision this page is built from, read before the rows (as render_series does), so the
    # page's first poll can tell a change it never showed from the baseline
    rev = _page_revision(state)
    counts = state.counts()
    stats = library_stats(state)
    status = (status or "").strip().lower()
    total = sum(counts.values())

    # books with a manual conversion request are waiting on the one-at-a-time
    # encoder: they leave every list (the queue strip shows them instead) and
    # the visible counts stay honest
    # (the book encoding right now is no longer in the queue, so it is added here)
    # 2026-12-26-web-6: one reading of the encoder for the excluded rows, the strip and AB_CTL
    ctl = control_view()
    queued = in_flight_units(ctl)
    queued_by_status = Counter(state.statuses_of(queued).values())
    visible_total = total - sum(queued_by_status.values())
    visible_counts = {name: count - queued_by_status[name] for name, count in counts.items()}
    attention_count = sum(max(0, visible_counts.get(name, 0)) for name in ATTENTION_STATUSES)
    gone_notices = state.gone_notices()

    # 0.21.0: "Needs you" is the default view whenever something needs you; with nothing
    # to do the default is All plus a one-line all-clear. ?status=all is the old All view.
    # A server-side search (?q=) with no status looks through the whole library.
    if status in ATTENTION_ALIASES or (
        not status and not query and not book and (attention_count or gone_notices)
    ):
        view = "attention"
    elif status in counts:
        view = status
    else:
        view = "all"
    attention = view == "attention"
    # the heading names the view, so clicking Needs you visibly lands somewhere; the count lives in
    # the status filter only (LIBRARY-REDESIGN)
    if attention:
        view_heading = "Needs your review"
    elif view == "all":
        view_heading = "Library"
    else:
        view_heading = _html(STATUS_CHIP_LABELS.get(view, view.capitalize()))

    # P7: the selection, its order and its first MAX_ROWS are SQLite's work (state.library_page); the page
    # builds a UnitState for the rows it shows, not for the library. Same rows, same order as filtering
    # state.all() and sort_units() here; a tie always breaks the same way (title, newest, path)
    sort_column, sort_dir = read_sort(state)
    terms = search_terms(query)
    # 2026-12-26-web-12: a search past MAX_SEARCH_TERMS words is refused, not run - SQLite cannot hold its
    # WHERE (state._library_scope) - and the table's empty line says why instead of the page failing
    too_many_words = len(terms) > MAX_SEARCH_TERMS
    scope = {
        "status": None if view in ("attention", "all") else view,
        "statuses": ATTENTION_STATUSES if attention else None,
        "exclude": queued,
        "terms": terms,
        "source": source if source in (SOURCE_LIBRARY, SOURCE_INGEST) else None,
    }
    series = (series or "").strip()
    source = scope["source"] or ""
    # web-15: no page past the whole library's last - the selection is never larger, so the offset stays a
    # row count SQLite can hold (?page=10**30 was a datatype mismatch); the selection's own last page is below
    page = min(max(1, int(page)), max(1, -(-total // MAX_ROWS)))
    if too_many_words:
        shown, units, page = 0, [], 1
    else:
        shown, units = state.library_page(**scope, series=series or None, sort=(sort_column, sort_dir),
                                          status_order=STATUS_ORDER, tier_order=TIER_ORDER, limit=MAX_ROWS,
                                          offset=(page - 1) * MAX_ROWS)
    pages = max(1, -(-shown // MAX_ROWS))
    if page > pages:  # the library shrank, or the address is old: the last page, not an empty one
        page = pages
        shown, units = state.library_page(**scope, series=series or None, sort=(sort_column, sort_dir),
                                          status_order=STATUS_ORDER, tier_order=TIER_ORDER, limit=MAX_ROWS,
                                          offset=(page - 1) * MAX_ROWS)

    # LIBRARY-REDESIGN: the status filter is the one place the counts live - Needs your review
    # first, the problem statuses, the rest, All last (the order the chips had)
    def status_option(value: str, label: str, n: int) -> str:
        on = " selected" if view == value else ""
        return f'<option value="{value}"{on}>{label} ({n})</option>'

    options = []
    # 2026-12-28-web-9: the view the page shows keeps its option even at zero, as each status below does -
    # an explicit ?status=attention (or a gone-book notice) with nothing left to review used to drop it, and
    # the browser then selected the first remaining option ("All") above the empty review table
    if attention_count or attention:
        options.append(status_option("attention", "Needs your review", attention_count))
    ordered = [n for n in STATUS_ORDER if n in ATTENTION_STATUSES] + [
        n for n in STATUS_ORDER if n not in ATTENTION_STATUSES
    ]
    for name in ordered:
        visible = visible_counts.get(name, 0)
        if visible > 0 or view == name:
            label = STATUS_CHIP_LABELS.get(name, name.capitalize())
            options.append(status_option(name, label, max(0, visible)))
    options.append(status_option("all", "All", visible_total))
    status_options = "".join(options)
    navigation = []
    if pages > 1:
        keys = state.library_order(**scope, series=series or None, sort=(sort_column, sort_dir),
                                   status_order=STATUS_ORDER, tier_order=TIER_ORDER)
        for path, status_key, title, author, confidence, hours, updated in keys:
            item = UnitState(path, status_key, confidence, title=title, hours=hours, updated_at=updated)
            navigation.append([path, status_key, sort_value(item, "title"),
                               sort_value(item, sort_column), author or ""])
    list_label = ("Needs your review" if attention else STATUS_CHIP_LABELS.get(view, view.capitalize()))
    if view == "review":
        list_label = "Review"
    if view == "all":
        list_label = series or query or ("Watch folder" if source == SOURCE_INGEST else
                                        "Library" if source else "All books")
    rc = rail_counts(state, counts, queued_by_status)
    # stored series listings only; stale ones are refreshed in the background
    series_shelf = _series_shelf(state)

    finished_run = state.last_run(finished_only=True)
    scan_freshness = "No scan has finished"
    if finished_run:
        scan_freshness = "Last scan finished " + _fmt_age(max(0, time.time() - finished_run["finished_at"]))
    scan_failed = _scan_failure_line(scan_failure(state))

    # nothing needs you: one line above the table, no box, no icon
    allclear = ""
    if view == "all" and not status and attention_count == 0:
        allclear = '<p class="ab-allclear">Nothing needs your review.</p>'

    # table
    columns = COLUMNS
    if view == "converted":
        columns = (COLUMNS[0], ("tier", "Match", CONVERTED_TIER_WIDTH, ""))
    # the table renderer's columns: cover, Book, Status, the rest, actions (LIBRARY-REDESIGN:
    # status is a column; the series cell exists for the list renderer and has no table column)
    total_columns = len(columns) + 3
    # a deep link to a book past the cap: its row rides along (it is in this selection, else no row)
    target = None
    if book and pages > 1 and not any(u.path == book for u in units):
        target = state.library_row(book, **scope, series=series or None)
    units = units + ([target] if target else [])
    # Previous / Next carry the request's own filters, spelled as it spelled them (the status the address
    # named, not the one it resolved to), so a page 2 of "Needs your review" stays page 2 of it
    shown_view = mode if (view_mode or "").strip().lower() in VIEW_MODES else ""
    pager = _library_pager(
        shown, page, pages,
        lambda n: _library_href(status=status, q=query, series=series, source=source, view=shown_view,
                                page=n))
    scope_name = " · ".join(part for part in (
        view_heading if view != "all" else "",
        "Watch folder" if source == SOURCE_INGEST else "Library" if source else "",
        _html(series),
    ) if part)

    def empty_message(default):
        if not scope_name or too_many_words:
            return default
        words = _html(query.strip())
        return (
            f'<span id="ab-scope-default"{ " hidden" if words else ""}>{default}</span>'
            f'<span id="ab-widen"{"" if words else " hidden"}>'
            f'No match for “<span>{words}</span>” in {scope_name}. '
            f'<button type="button" class="btn">Search all books for “{words}”</button></span>'
        )

    page_empty = "no books match these filters"
    if units:
        page_empty = empty_message(page_empty)
    empty_more = (
        f'<br>No match on this page - press Enter to search all {shown:,} '
        '<button class="btn" type="submit" form="ab-searchform">Search all</button>'
        if pages > 1
        else ""
    )

    now = time.time()
    # one query each for the whole table, not one per row
    # (P7: for the books on this page, not for the library)
    visible = [u.path for u in units]
    locks = state.all_locks(visible)
    asin_pins = state.all_asin_overrides(visible)
    pin_sources = state.all_pin_sources(visible)
    overrides_by_path = state.all_overrides(visible)
    parsed_details: dict[str, dict] = {}

    def detail_of(unit) -> dict:
        """The row's detail blob as a dict, parsed once per render (the row, its panel, the
        group tally and the re-open pass each used to parse it) and never a non-dict: one hand-
        edited row holding ``[]`` or ``null`` crashed the whole page in the panel's ``.get``."""
        data = parsed_details.get(unit.path)
        if data is None:
            data = parsed_details[unit.path] = _detail_dict(unit)
        return data

    #: P3-replace: library key -> the replacement job (wishlist row) queued for it, read once per render
    replacements = state.wishlist_replacing(visible)

    def replacement_tag(path: str) -> str:
        label, line = replacement_notice(replacements.get(path))
        return f'<span class="ab-repl" title="{_attr(line)}">{_html(label)}</span>' if label else ""

    def row(unit, group: str = "") -> str:
        tier = str(effective_val("auto_convert") or "high")
        haystack = " ".join(filter(None, [unit.title, unit.author, unit.path]))
        data = " ".join(f'data-sort-{key}="{_attr(str(sort_value(unit, key)))}"' for key in SORT_KEYS)
        hidden = "" if locks.get(unit.path) else " hidden"
        badge = f'<span class="ab-custom" title="Some of this book\'s metadata is locked by you"{hidden}>locked</span>'
        detail_data = detail_of(unit)

        # one short reason per row, the numbers beside it; the full sentence on hover
        why_html = ""
        _key, why_label = short_reason(unit.status, unit.confidence or "", unit.note, detail_data)
        if why_label:
            why, _todo = explain(unit.status, unit.confidence or "", unit.note, detail_data, tier=tier)
            numbers = reason_numbers(unit.status, unit.confidence or "", unit.note, detail_data)
            sub = f'<span class="ab-why-sub">{_html(numbers)}</span>' if numbers else ""
            why_html = (
                f'<div class="ab-why" title="{_attr(why)}"><span class="ab-why-l">{_html(why_label)}</span>{sub}</div>'
            )

        match_html, match_title = match_cell(
            unit, detail_data, overrides_by_path.get(unit.path, {}), asin_pins.get(unit.path, ""),
            pin_source=pin_sources.get(unit.path, ""),
        )
        match_attr = f' title="{_attr(match_title)}"' if match_title else ""
        # a re-check that still needs a decision: the page opens this book's window on load (P2-4). The
        # revision it shows travels with the window itself, so what is acknowledged is what was displayed.
        reopen_row = ' data-reopen="1"' if (
            detail_data.get("reopen") and unit.status in ("review", "held", "failed")) else ""
        ingest = is_ingest_row(unit)
        row_src_badge = INGEST_BADGE if ingest else ""
        group_attr = f' data-group="{_attr(group)}"' if group else ""
        unit_overrides = overrides_by_path.get(unit.path, {})
        series = series_label(detail_data, unit_overrides)
        series_name = overrides_mod.series_of(detail_data.get("match"), unit_overrides)[0]
        why_cell = f'<td class="ab-whycell">{why_html}</td>' if view != "converted" else ""
        # LIBRARY-REDESIGN: one row, three renderers (grid / list / table are CSS on #ab-books). The
        # row opens the book window; its kebab is the only control in the reading path.
        # f-strings only: titles and paths come from folder names and the catalog
        return (
            f'<tr class="urow" data-on-click="abOpenBook(this, event)" data-path="{_attr(unit.path)}" '
            'tabindex="0" aria-haspopup="dialog" data-on-keydown="abRowKey(event,this)" '
            f'title="{_attr(status_age(unit.status, unit.updated_at, now))}" '
            f'data-search="{_attr(haystack)}" data-status="{_attr(unit.status)}" '
            f'data-source="{SOURCE_INGEST if ingest else SOURCE_LIBRARY}" '
            f'data-series="{_attr(series_name or "")}"{reopen_row} '
            f'{data}{group_attr}>'
            f'<td class="ab-covcell">{cover_tile(unit)}</td>'
            f'<td class="ab-bookcell"><span class="ab-btitle">{_html(unit.title or unit.path)}{badge}'
            f"{row_src_badge}</span>"
            f'<span class="ab-bauthor">{_html(unit.author or "") or DASH}</span></td>'
            f'<td class="ab-seriescell">{_html(series) or DASH}</td>'
            f'<td class="ab-statuscell">{status_pill(unit.status)}{replacement_tag(unit.path)}</td>'
            f'{why_cell}'
            f'<td class="ab-match"{match_attr}>{match_html}</td>'
            f'<td class="ab-actcol">{kebab_menu(unit, detail_data)}</td></tr>'
        )

    # P7: no book window is built here. The page holds one empty dialog; opening a row fetches that book's
    # window from /api/detail, so a page of 400 books carries 0 detail panels instead of 400
    if view == "attention":
        rows = grouped_rows(units, row, lambda _u: "", total_columns=total_columns, detail_of=detail_of)
    else:
        rows = "".join(row(u) for u in units)
    # the Series filter offers every series in the selection (status, search and source applied), not just
    # the ones on this page; a series the address names stays on the list even when nothing is in it
    series_names = [] if too_many_words else state.library_series(**scope)
    if series and series not in series_names:
        series_names = sorted([*series_names, series], key=str.lower)
    series_options = "".join(
        f'<option value="{_attr(name)}"{" selected" if name == series else ""}>{_html(name)}</option>'
        for name in series_names
    )
    source_options = "".join(
        f'<option value="{value}"{" selected" if value == source else ""}>{label}</option>'
        for value, label in (("", "All sources"), (SOURCE_LIBRARY, "Library"),
                             (SOURCE_INGEST, "Watch folder"))
    )
    sort_key = f"{sort_column}:{sort_dir}"
    sort_options = "".join(
        f'<option value="{value}"{" selected" if value == sort_key else ""}>{label}</option>'
        for value, label in SORT_CHOICES
    )
    if sort_key not in dict(SORT_CHOICES):
        # a stored sort the bar has no wording for (a table header such as Why): name it plainly
        word = SORT_WORDS.get(sort_column, sort_column.capitalize())
        sort_options = (f'<option value="{_attr(sort_key)}" selected>{word}, '
                        f'{"descending" if sort_dir == "desc" else "ascending"}</option>') + sort_options
    view_switch = "".join(
        f'<button type="button" role="radio" data-view="{key}" '
        f'aria-checked="{"true" if key == mode else "false"}" class="{"ab-von" if key == mode else ""}" '
        f'tabindex="{0 if key == mode else -1}" title="{label} view" data-on-click="abSetView(\'{key}\', '
        f'true)" '
        f'data-on-keydown="abViewKey(event,this)"><span class="ab-vicon" aria-hidden="true">{icon}</span>'
        f'<span class="ab-vlab">{label}</span></button>'
        for key, label, icon in VIEW_SWITCH
    )
    # a fresh install: no books and no search. The checklist stands where the Scan and Re-match buttons
    # would be; the table keeps its plain line. The checklist already names both folders and carries the one
    # way into the downloading guide, so the setup strip and the feed line stay out on this page. The status
    # filter does not decide this: with no books there is nothing to filter, and the guide's "Back to the
    # Library" arrives with it set to all. A search with no results is a different state (its own line).
    first_run = not units and not total and not query
    feed_line = ""
    if (not first_run and status in ("", "all") and not query
            and wizard_mod.card_visible(state, watcher_mod.configured())):
        feed_line = (
            '<p class="ab-feedline">Audiobind can also fetch books for you: '
            '<a href="/settings?tab=watcher">set up downloading in Settings &rsaquo; Watcher</a>.</p>'
        )

    # P2-4: rendering never consumes a re-check notice. The browser opens one panel and says so
    # (POST /api/recheck-ack, naming that book and the revision it showed); a deep link, a HEAD
    # request or a second flagged book on the same page keeps its notice until it is displayed.
    if not units:
        if first_run:
            empty = (f"No books found in {_html(str(CONFIG.library_root))} yet. If a scan has finished and this is "
                     "still empty, check the Library path in the container settings.")
        elif too_many_words:
            empty = (f"This search has {len(terms):,} words; a search can have at most {MAX_SEARCH_TERMS}. "
                     "Shorten it and search again.")
        else:
            empty = "no books match this filter"
        empty = empty_message(empty)
        rows = f'<tr class="ab-empty"><td colspan="{total_columns}">{empty}</td></tr>'

    def header(key: str, label: str, klass: str) -> str:
        on = key == sort_column
        arrow = ("&#9660;" if sort_dir == "desc" else "&#9650;") if on else ""
        aria = ("descending" if sort_dir == "desc" else "ascending") if on else "none"
        return (
            f'<th class="ab-sort{" ab-on" if on else ""} {klass}" data-column="{key}" aria-sort="{aria}">'
            f'<button type="button" class="ab-sortbtn">{label}<span class="ab-arrow">{arrow}</span></button></th>'
        )

    # the table renderer: Status follows Book (LIBRARY-REDESIGN: status is a column)
    table_columns = (columns[0], STATUS_COLUMN) + tuple(columns[1:])
    headers = '<th class="ab-covhead"></th>' + "".join(
        header(key, label, klass) for key, label, _width, klass in table_columns
    )
    colgroup = (f'<col class="{_col_class(COVER_WIDTH)}">') + "".join(
        (f'<col class="ab-col-{key} {_col_class(width)}">' if key in ("why", "tier", "status")
         else f'<col class="{_col_class(width)}">')
        if width
        else "<col>"
        for key, _l, width, _c in table_columns
    )

    # controls
    paused = CONTROL.paused
    scanning = CONTROL.scanning
    prog = CONTROL.scan_progress()
    scan_button = (
        '<button class="btn" title="Re-read the folders now and check the books that have no decision yet - '
        'new arrivals, and ones still waiting. Books already converted are not re-checked (Re-match all '
        'does that). Ones that pass the automatic rules convert." '
        'data-on-click="act(\'scan\')" id="ab-scanbtn"{di}>{lbl}</button>'
    ).format(
        di=" disabled" if (paused or scanning) else "",
        lbl=("Scanning {} / {}&hellip;".format(prog["done"], prog["total"])
             if scanning else "Scan for new books"),
    )
    recheck_button = (
        '<button class="btn" id="ab-recheckbtn" title="Re-check every book against '
        "Audible, including ones already decided - refreshes the match, the Other "
        'editions list and the chapters. Books still follow the auto-convert rules." '
        "data-on-click=\"act('recheck')\"{di2}>Re-match all&hellip;</button>"
    ).format(di2=" disabled" if (paused or scanning) else "")
    last = state.last_run()
    finished = not scanning and last and last.get("finished_at") and not scan_failure(state)
    failed = state.failed_checks() if finished else []
    recheck_button += '<span id="ab-failed-strip" role="status">'
    if failed:
        noun = "match" if len(failed) == 1 else "matches"
        recheck_button += (
            f'<button class="btn" data-on-click="abFailed(this)" data-rows="{_attr(json.dumps(failed))}"'
            f'{" disabled" if paused else ""}>Re-check {len(failed)} failed {noun}</button>')
    recheck_button += '</span>'
    # 2026-12-25-ux-10: why both are disabled while paused; the status poll shows and hides it
    paused_note = (
        '<span class="ab-note" id="ab-pausednote"{h}>Paused - press Resume to scan or re-match.</span>'
    ).format(h="" if paused else " hidden")
    pause_button = (
        '<button class="btn" title="Finish the book that is encoding, then stop converting '
        'until you press Resume." data-on-click="act(\'resume\')">Resume</button>'
        if paused
        else (
            '<button class="btn warn" title="Finish the book that is encoding, then stop '
            'converting until you press Resume." data-on-click="act(\'pause\')">Pause after this '
            "book</button>"
            if ctl["running"]
            else ""  # nothing is encoding: the queue strip carries Pause/Stop while something is
        )
    )
    preview = CONTROL.dry_run
    dry_button = (
        f'<button class="btn dry{" on" if preview else ""}" type="button" '
        f'aria-pressed="{str(preview).lower()}" aria-describedby="ab-library-preview-note" '
        'title="Preview mode: reports what it would do but writes nothing to the output library." '
        f'data-on-click="dry({str(not preview).lower()})">Preview library conversions '
        '<span class="ab-switch"></span></button>'
    )
    dry_note = (
        '<span class="ab-note" id="ab-library-preview-note">'
        'When on, conversions are planned without writing files.'
        ' Tracker downloads keep running as configured.</span>'
    )
    stop_button = (
        '<button class="btn danger" title="Abort the current conversion immediately: the '
        'partial file is discarded and the book is retried on the next scan." '
        'data-on-click="stop_now()">Stop now</button>'
        if ctl["running"]
        else ""
    )

    # encode strip
    queue_strip = ""
    qsnap = ctl["queue"]
    waiting = ctl["waiting"]
    waiting_html = waiting_rows(state, waiting)
    if ctl["running"]:
        prog = ctl["progress"]
        percent = float(prog.get("percent") or 0)
        meta_parts = []
        if prog.get("speed"):
            meta_parts.append("<b>{}x</b> realtime".format(prog["speed"]))
        if prog.get("eta"):
            meta_parts.append("<b>{}</b> left".format(_fmt_duration(prog["eta"])))
        if prog.get("elapsed"):
            meta_parts.append("{} elapsed".format(_fmt_duration(prog["elapsed"])))
        if not prog:
            meta_parts.append("analysing - the bar appears once encoding starts")
        queue_meta = " &middot; <b>{}</b> waiting in queue".format(qsnap["count"]) if qsnap["count"] else ""

        title_html = _html(ctl["current_title"] or ctl["current_unit"])
        queue_strip = (
            '<section class="ab-queue" aria-label="Currently encoding">'
            '<div class="ab-label"><span class="ab-pulse"></span> Now encoding</div>'
            '<div class="ab-qtitle" id="ab-qtitle">{ti}</div>'
            '<div class="ab-qact">'
            '<button class="btn" data-on-click="act(\'pause\')">Pause</button>'
            '<button class="btn danger" data-on-click="stop_now()">Stop</button>'
            "</div>"
            '<div class="ab-qmeta"><span id="ab-qprog">{mp}</span>{mq}</div>'
            '<div class="ab-qbarwrap">'
            '<div class="ab-qbar"><i id="ab-qfill" class="ab-w{pcw}"></i></div>'
            '<span class="ab-qpct" id="ab-qpct">{pc:.1f}%</span>'
            "</div>{wr}</section>"
        ).format(ti=title_html, mp=" &middot; ".join(meta_parts), mq=queue_meta, pc=percent,
                 pcw=_width_step(percent), wr=waiting_html)
    elif qsnap["count"]:
        # QUEUE-DEPTH: the head is a started action still checking the book unless it is itself waiting
        waiting_units = {entry["unit"] for entry in waiting}
        head = next((u for u in qsnap["units"] if u not in waiting_units), qsnap["units"][0])
        label = "Waiting to convert" if head in waiting_units else "Getting ready to convert"
        nxt = state.get(head)
        queue_strip = (
            '<section class="ab-queue" aria-label="Conversion queue">'
            '<div class="ab-label"><span class="ab-pulse"></span> {lb}</div>'
            '<div class="ab-qtitle">{ti}</div>'
            '<div class="ab-qmeta"><b>{n}</b> in queue</div>'
            "{wr}</section>"
        ).format(lb=label, ti=_html(nxt.title if nxt and nxt.title else head), n=qsnap["count"],
                 wr=waiting_html)

    # service check-in
    set_effective(state)
    heartbeat_age = state.heartbeat_age()
    eff_interval = effective_val("scan_interval_min")
    healthy = heartbeat_age < eff_interval * 60 * 2.5 + 300
    health_stale = "" if healthy else " ab-stale"
    if heartbeat_age == float("inf"):
        health_text = "Service status unknown"
        service_check_in = "never checked in"
    else:
        health_text = "Service alive" if healthy else "Service check-in overdue"
        service_check_in = f"checked {_fmt_age(heartbeat_age)}"

    return PAGE.format(
        **_rail_view_marks(view),
        signout=signout_html(state),
        styles_href=STYLES_HREF,
        nav_src=NAV_SRC,
        page_src=LIBRARY_PAGE_SRC,
        version=__version__,
        ingest_warning=_ingest_warning(),
        health_stale=health_stale,
        health_text=health_text,
        service_check_in=service_check_in,
        scan_freshness=scan_freshness,
        scan_failed=scan_failed,
        rail_total=visible_total,
        series_item=_series_rail_item(series_shelf["missing_total"]),
        discover_item=_discover_rail_item(state),
        rail_attention_count=rc["attention"],
        rail_attention_alert=_alert_class(rc["attention"]),
        scan_button="" if first_run else scan_button,
        recheck_button="" if first_run else recheck_button,
        first_run=_first_run_checklist(state, total) if first_run else "",
        pause_button=pause_button,
        stop_button=stop_button,
        paused_note="" if first_run else paused_note,
        dry_button=dry_button,
        dry_note=dry_note,
        queue_strip=queue_strip,
        wizard_card=_wizard_card(state) if (status in ("", "all") and not query) else "",
        overview=(render_setup_line(stats["converted"])
                  if (status in ("", "all") and not query and not first_run) else ""),
        feed_line=feed_line,
        allclear=allclear,
        queue_reconcile_control=(
            queue_reconcile_control(gone_notices) if view in ("attention", "review", "held") else ""
        ),
        stat_hours="{}".format(stats["hours"]),
        stat_gb="{}".format(stats["gb"]),
        stat_pct_width=max(0.0, min(100.0, stats["progress"])),
        stat_pct_class=_width_step(stats["progress"]),
        stat_conv=stats["converted"],
        stat_total=stats["total"],
        status_options=status_options,
        series_options=series_options,
        source_options=source_options,
        sort_options=sort_options,
        view_switch=view_switch,
        view_mode=mode,
        pager=pager,
        rows=rows,
        headers=headers,
        colgroup=colgroup,
        columns=total_columns,
        view_heading=view_heading,
        query=_attr(query),
        book_list=_attr(json.dumps(dict(keys=navigation, size=MAX_ROWS, page=page,
                                        groups=list(group_order()) if attention else [], label=list_label))),
        page_data=_data_json({"AB_QUERY": query, "AB_STATUS": status, "AB_SERIES": series,
                              "AB_SOURCE": source, "AB_PAGES": pages,
                              "AB_SORT_COLUMN": sort_column, "AB_SORT_DIR": sort_dir,
                              "AB_REV": rev,
                              # 2026-12-26-web-6: the encode strip as drawn, the first poll's baseline
                              "AB_CTL": {"running": ctl["running"], "current_unit": ctl["current_unit"],
                                         "queue": {"units": ctl["queue"]["units"]},
                                         "waiting": [{"unit": w["unit"]} for w in ctl["waiting"]]}}),
        empty_message=page_empty,
        empty_more=empty_more,
    )


def library_stats(state) -> dict:
    total, converted, hours, out_mb = state.library_totals()
    progress = round(100.0 * converted / total, 1) if total else 0.0
    return {
        "hours": round(hours, 1),
        "gb": round(out_mb / 1000.0, 2),
        "converted": converted,
        "total": total,
        "progress": progress,
    }


def rail_counts(state, counts: dict, queued_by_status: Counter | None = None) -> dict:
    """DB counts minus books currently waiting in the manual-conversion queue."""
    if queued_by_status is None:
        queued_by_status = Counter(state.statuses_of(in_flight_units()).values())
    adjusted = {k: counts.get(k, 0) - queued_by_status[k] for k in ATTENTION_STATUSES}
    adjusted["attention"] = sum(adjusted[k] for k in ATTENTION_STATUSES)
    return adjusted


def _page_revision(state) -> str:
    return f"{state.rev()}|s{state.series_rev()}"


def _rail_numbers(state) -> dict:
    """The two rail numbers the library page prints (total, needs your review), as render() computes them:
    books waiting for a manual conversion leave both. /api/state carries them so the page can patch them."""
    counts = state.counts()
    queued_by_status = Counter(state.statuses_of(in_flight_units()).values())
    return {
        "total": sum(counts.values()) - sum(queued_by_status.values()),
        "attention": rail_counts(state, counts, queued_by_status)["attention"],
    }


# 2026-12-28-F03: daemon.record_scan_failure stores why a pass ended early ({at, reason, run_id})
SCAN_ERROR_KEY = "last_scan_error"


def scan_failure(state) -> dict | None:
    """The last scan failure, while no pass has finished since it; None otherwise."""
    err = state.get_meta(SCAN_ERROR_KEY)
    if not isinstance(err, dict) or not err.get("at"):
        return None
    done = state.last_run(finished_only=True)
    if done and (done.get("finished_at") or 0) >= err["at"]:
        return None
    return {"at": float(err["at"]), "reason": str(err.get("reason") or "the scan stopped with an error"),
            "run_id": int(err.get("run_id") or 0)}


def _scan_failure_line(failure: dict | None) -> str:
    """Beside "Last scan finished ...": always on the page (hidden when there is nothing to say), so the
    status poll can fill it in when a pass fails after the page loaded."""
    if not failure:
        return '<span class="ab-scan-age ab-scan-fail" id="ab-scan-fail" role="status" hidden></span>'
    age = _fmt_age(max(0, time.time() - failure["at"]))
    return (f'<span class="ab-scan-age ab-scan-fail" id="ab-scan-fail" role="status">'
            f"Last scan failed {age}: {_html(failure['reason'])}</span>")


_failed_lock = threading.Lock()
_failed_progress = None


def recheck_failed_row(state, path, revision):
    current = state.get(path)
    if not current or State.reopen_rev(current.updated_at) != revision:
        return {"reason": "Revision changed. Review the updated book."}
    if not state.failed_checks(path) or CONTROL.paused:
        return {"reason": "No longer eligible. Check the Library."}
    unit = ingest_mod.find_any_unit(path, state)
    if unit is None and not ingest_mod.is_ingest(path):
        unit = pipeline_mod.find_source_alias(path)
    if unit is None or unit.state_key != path:
        return {"reason": "Source changed. Scan for new books."}
    audit = process_unit(state, unit, log=_log, audit_revision=revision)
    if audit.action == "changed":
        return {"reason": "Revision changed. Review the updated book."}
    if not audit.outcome and audit.action != "split":
        return {"reason": "Book unavailable. Check the Library and try again."}
    return {"matched": bool(audit.match.product and audit.confidence != "NONE")}


def snapshot(state) -> dict:
    set_effective(state)
    return {
        "version": __version__,
        "counts": state.counts(),
        # cheap change signature: moves even when a re-check ends in the same status,
        # so the page notices a manual Retry / ASIN re-check and reloads - and when a
        # series listing arrives or a book is marked "I have this" (series shelf, badge)
        "rev": _page_revision(state),
        "rail": _rail_numbers(state),
        "stats": library_stats(state),
        "last_run": state.last_run() or {},
        "failed_progress": _failed_progress,
        "scan_error": scan_failure(state),  # 2026-12-28-F03: null unless the last pass failed
        "heartbeat_age_seconds": state.heartbeat_age(),
        "library_root": str(CONFIG.library_root),
        "output_root": str(CONFIG.output_root),
        # "" when INGEST_DIR is unset; ingest_enabled is False also when it was missing at start
        "ingest_dir": ingest_mod.configured_dir(),
        "ingest_enabled": ingest_mod.ingest_root() is not None,
        "auto_convert": effective_val("auto_convert"),
        "dry_run": CONTROL.dry_run,
        "settings": public_settings({sk: setting_effective(sk) for sk in SETTING_KEYS}),
        **CONTROL.describe(),
        # QUEUE-DEPTH: the manual waiting list in start order, and the limits in force
        "waiting": MANUAL_QUEUE.waiting(),
        "manual_limits": {"at_once": MANUAL_QUEUE.limit, "list_size": MANUAL_QUEUE.capacity},
    }


#: QUEUE-DEPTH: the waiting list's default size - "no practical limit" for one person, never unbounded
MANUAL_QUEUE_DEFAULT = 100


class _ManualSlot:
    """One running manual action's claim on a slot. ``release`` frees it exactly once; a slot taken
    before ``ManualQueue.reset`` (tests) frees nothing, so a stale thread cannot open an extra slot."""

    def __init__(self, owner: "ManualQueue", generation: int) -> None:
        self._owner = owner
        self._generation = generation
        self._released = False

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._owner._release(self._generation)


class ManualQueue:
    """QUEUE-DEPTH: at most ``limit`` manual actions run at once; the rest wait in FIFO order on a
    bounded list (``capacity``) and one drainer thread starts each as a slot frees.

    A counter rather than a semaphore, so changing the limit while actions run is exact: lowering it
    never lets a new action start until the running ones are under the new limit, and raising it
    starts waiting ones at once. A waiting book stays in CONTROL's queue the whole time, so the
    per-book check-and-add, the delete claim and the audit claim all keep refusing it."""

    def __init__(self, limit: int, capacity: int) -> None:
        self._cond = threading.Condition()
        self._limit = max(1, int(limit))
        self._capacity = max(0, int(capacity))
        self._running = 0
        self._generation = 0
        #: (rel, action, start, token) - ``start(slot)`` launches the action and owns the slot from then
        #: on; ``token`` is the book's CONTROL claim (QD-FIX F2), released only under that token
        self._waiting: list[tuple[str, str, object, int | None]] = []
        #: 2026-12-28-web-2: (rel, token) of waiting entries the request thread has not finished
        #: setting up - the drainer never starts one until ``ready`` names it
        self._held: set[tuple[str, int | None]] = set()
        self._drainer: threading.Thread | None = None

    # ------------------------------------------------------------------ settings
    @property
    def limit(self) -> int:
        return self._limit

    @property
    def capacity(self) -> int:
        return self._capacity

    def configure(self, limit: int | None = None, capacity: int | None = None) -> None:
        with self._cond:
            if limit is not None:
                self._limit = max(1, int(limit))
            if capacity is not None:
                self._capacity = max(0, int(capacity))
            self._cond.notify_all()  # a raised limit starts waiting actions now, not at the next finish

    # ------------------------------------------------------------------ admission
    def admit(self, rel: str, action: str, start, token: int | None = None,
              hold: bool = False) -> tuple[str, object]:
        """("run", slot): a slot is free and nobody is waiting - the caller starts the action itself.
        ("queued", position): placed on the waiting list, 1-based. ("full", capacity): refused.
        ("no_worker", None): the drainer thread could not start (QD-FIX F1), so the entry is taken
        back off the list - left there, it would make every later request wait behind it forever.

        ``hold`` (2026-12-28-web-2): a queued entry is not runnable until the caller calls ``ready``
        with the same rel and token - the request thread's own write for it lands first, while the
        book's claim is still its own, never after the action has run and given the claim up."""
        with self._cond:
            if not self._waiting and self._running < self._limit:
                self._running += 1
                return "run", _ManualSlot(self, self._generation)
            if len(self._waiting) >= self._capacity:
                return "full", self._capacity
            entry = (rel, action, start, token)
            self._waiting.append(entry)
            if hold:
                self._held.add((rel, token))
            try:
                self._ensure_drainer()
            except Exception:  # noqa: BLE001 - e.g. RuntimeError "can't start new thread"
                logging.getLogger("audiobind").exception("the waiting list's worker thread could not start")
                self._waiting.remove(entry)
                self._held.discard((rel, token))
                return "no_worker", None
            self._cond.notify_all()
            return "queued", len(self._waiting)

    def cancel_held(self, rel, token):
        """Withdraw a queued choice whose conditional pin failed before ready()."""
        with self._cond:
            if (rel, token) in self._held:
                self._waiting = [entry for entry in self._waiting if (entry[0], entry[3]) != (rel, token)]
                self._held.remove((rel, token))
                self._cond.notify_all()

    def ready(self, rel: str, token: int | None = None) -> None:
        """2026-12-28-web-2: the held entry for ``rel`` / ``token`` may start now."""
        with self._cond:
            self._held.discard((rel, token))
            self._cond.notify_all()

    def _head_runnable(self) -> bool:
        """The caller holds ``_cond``: the first waiting entry may start now."""
        if not self._waiting or self._running >= self._limit:
            return False
        rel, _action, _start, token = self._waiting[0]
        return (rel, token) not in self._held

    def waiting(self) -> list[dict]:
        """The waiting list in start order: [{"unit", "action", "position"}], position 1-based."""
        with self._cond:
            return [{"unit": rel, "action": action, "position": i}
                    for i, (rel, action, _start, _token) in enumerate(self._waiting, 1)]

    def running(self) -> int:
        with self._cond:
            return self._running

    # ------------------------------------------------------------------ draining
    def _release(self, generation: int) -> None:
        with self._cond:
            if generation == self._generation and self._running > 0:
                self._running -= 1
            self._cond.notify_all()

    def _ensure_drainer(self) -> None:
        if self._drainer is None or not self._drainer.is_alive():
            # not "manual-...": tests wait for the manual-* action threads to end, never for this one
            self._drainer = threading.Thread(target=self._drain, daemon=True, name="audiobind-manual-drainer")
            self._drainer.start()

    def _drain(self) -> None:
        log = logging.getLogger("audiobind")
        while True:
            with self._cond:
                while not self._head_runnable():
                    self._cond.wait()
                rel, action, start, token = self._waiting.pop(0)
                self._running += 1
                slot = _ManualSlot(self, self._generation)
            try:
                start(slot)
            except Exception:  # noqa: BLE001 - the drainer must outlive any one action
                log.exception("manual %s for %s could not start from the waiting list", action, rel)
                CONTROL.dequeue(rel, token)
                slot.release()

    def reset(self) -> None:
        """Forget every waiting action and running count. Test isolation only."""
        with self._cond:
            for rel, _action, _start, token in self._waiting:
                CONTROL.dequeue(rel, token)
            self._waiting.clear()
            self._held.clear()
            self._running = 0
            self._generation += 1
            self._cond.notify_all()


#: caps the manual-action threads (each runs ffprobe over the book plus catalog calls)
MANUAL_QUEUE = ManualQueue(CONFIG.manual_workers, MANUAL_QUEUE_DEFAULT)


def index_busy_reason() -> str:
    """AB-INDEX-RETRIEVAL: why a 570 MB index download must wait ("" = nothing is running or waiting)."""
    if CONTROL.running:
        return "a book is converting"
    if CONTROL.scanning:
        return "a scan is running"
    if CONTROL.queue_snapshot()["count"] or MANUAL_QUEUE.running() or MANUAL_QUEUE.waiting():
        return "the manual queue is not empty"
    return ""


catalog_index.set_busy_probe(index_busy_reason)


def reset_manual_slots(n: int | None = None) -> None:
    """Re-size the manual-action cap: ``n``, else the effective "Books converting at once" (the page
    value, else MANUAL_WORKERS). Waiting actions are kept: a raised cap starts them at once."""
    MANUAL_QUEUE.configure(limit=n if n is not None else effective_val("manual_workers"))


def apply_manual_limits() -> None:
    """QUEUE-DEPTH: put the effective "Books converting at once" and "Waiting list size" into force -
    at start and after every settings save or reset, so neither needs a restart."""
    MANUAL_QUEUE.configure(limit=effective_val("manual_workers"), capacity=effective_val("manual_queue_max"))


def run_manual(state, unit, force: bool = False, slot=None, reencode: bool = False,
               replace: bool = False, token: int | None = None) -> None:
    """A Retry / Choose the exact Audible edition / Convert anyway request, run off the request thread.

    The book leaves the queue however it ends - converted, still in review, held, a dry
    run, already published or an exception - or it would vanish from every list until a
    restart (render() hides queued books and shows them in the queue strip instead).
    """
    try:
        # reencode: only Convert anyway may encode a book that is already converted again
        process_unit(state=state, unit=unit, log=_log, force=force, manual=True,
                     reencode=reencode, replace=replace)
    except Exception:  # noqa: BLE001 - a background thread has nobody to raise to
        logging.getLogger("audiobind").exception("manual action for %s failed", unit.state_key)
    finally:
        CONTROL.dequeue(unit.state_key, token)  # QD-FIX F2: only this request's own claim
        if slot is not None:
            slot.release()


#: QUEUE-DEPTH: where the waiting list's size is raised; named in the refusal so a person can act on it
MANUAL_QUEUE_SETTING_PATH = 'Settings › Library › Scanning › "Waiting list size"'


def manual_queue_full_message(capacity: int) -> str:
    """The over-capacity refusal: what the cap is and where to raise it."""
    if capacity <= 0:
        return ("The waiting list is turned off (size 0), and every conversion slot is busy. Wait for one to "
                f"finish, or set {MANUAL_QUEUE_SETTING_PATH} above 0.")
    books = "book" if capacity == 1 else "books"
    return (f"The waiting list is full ({capacity} {books}). Wait for one to start, or raise "
            f"{MANUAL_QUEUE_SETTING_PATH}.")


#: QD-FIX F1: the answer when the waiting list's worker thread could not be started
MANUAL_NO_WORKER_MESSAGE = ("The service could not start a worker to run the waiting list, so this "
                            "book was not queued. Try again in a moment.")


def _launch_manual(state, rel: str, action: str, unit, asin: str, slot, token: int | None = None,
                   wait: bool = True, edit=None):
    """Start one admitted manual action on its own thread, holding ``slot``.

    Returns None once the action has started (the thread then owns the slot and the queue entry), or
    the WriterBusy that stopped it - in which case the slot is released and the book has left the
    queue. Any other start-up failure is re-raised the same way, with the slot already released.
    ``token`` is the claim ``CONTROL.try_enqueue`` gave this request: every release here names it, so
    a failure can never remove a newer request's claim on the same book (QD-FIX F2).

    ``wait=False`` (the drainer, QD-FIX F3) returns as soon as the thread is running instead of
    waiting for it to take the writer: nobody is left to answer, the worker already releases the slot
    and the claim on a failed start, and it logs that failure itself - so other free slots fill now."""
    started = threading.Event()
    failure = []
    started_action = "retry" if action == "set_asin" else action

    def worker():
        try:
            with state.unit_writer(rel):
                if edit is not None:
                    check_book_revision(state, rel, edit)
                if state.undismiss(rel):
                    logging.getLogger("audiobind").info("%s: removal undone by a manual %s", rel, action)
                if action == "set_asin":
                    _save_edition(state, rel, asin, edit)
                    if edit is not None:
                        edit["revision"] = current_book_revision(state, rel)
                logging.getLogger("audiobind").info("manual %s requested for %s", started_action, rel)
                started.set()
                force = action in ("force", "replace")
                run_manual(state, unit, force=force, reencode=force, slot=slot,
                           replace=action == "replace", token=token)
        except Exception as exc:
            if started.is_set():
                raise
            failure.append(exc)
            CONTROL.dequeue(rel, token)
            slot.release()
            started.set()
            if not wait:
                logging.getLogger("audiobind").warning(
                    "manual %s for %s did not start from the waiting list: %s", started_action, rel, exc,
                    exc_info=not isinstance(exc, WriterBusy))

    try:
        threading.Thread(target=worker, daemon=True, name="manual-" + started_action).start()
    except BaseException:
        CONTROL.dequeue(rel, token)
        slot.release()
        raise
    if not wait:
        return None
    started.wait()
    if failure:
        exc = failure[0]
        if not isinstance(exc, WriterBusy):
            raise exc
        return exc
    return None


OUTPUT_CHANGED = (b'{"error":"The published folder changed on disk. '
                  b'Please re-check the book before deleting it."}')

SOURCE_CHANGED = (b'{"error":"A source entry changed on disk since the last check. '
                  b'Please re-check the book before deleting it."}')
SOURCE_UNCHECKED = (b'{"error":"There is no saved list of the source files. '
                    b'Please re-check the book before deleting it."}')
SOURCE_OUTSIDE = b'{"error":"source path escapes library root"}'


#: memo key for the one discover_units() walk a page render shares (unit paths are always str)
_MEMO_UNITS = ("discover_units",)


def current_source_ownership(unit_state, lib_root: Path, memo: dict | None = None) -> dict:
    """Ownership for a row whose audit predates the recorded-inventory change.

    The owner asked for the files, so a row with nothing recorded authorises **what its folder
    holds now**: the inventory is taken immediately before staging, and the delete dialog names the
    folder, so the confirmation is about real files rather than a remembered list.

    ``memo`` (AUDIT-TOP5-1) is one page render's cache: the answer per unit path, and the one
    library walk every row shares. ``None`` walks live - the delete executor never passes one.
    """
    if memo is None:
        return _current_source_ownership(unit_state, lib_root, None)
    if unit_state.path not in memo:
        memo[unit_state.path] = _current_source_ownership(unit_state, lib_root, memo)
    return memo[unit_state.path]


def _current_source_ownership(unit_state, lib_root: Path, memo: dict | None) -> dict:
    try:
        name, marker, _ = split_unit_key(unit_state.path)
        if marker:
            return {"blocked": "the source folder holds more than one book; re-check the book"}
        raw = lib_root / name
        target = pipeline_mod.source_target(lib_root, raw)
        if not os.path.lexists(target):
            return {}
        entries = pipeline_mod.source_entries(lib_root, [target])
    except (OSError, ValueError, RuntimeError):
        return {}
    if not entries:
        return {}
    rel = target.relative_to(lib_root).as_posix()
    try:
        from .units import discover_units

        if memo is None:
            others = discover_units(lib_root, CONFIG.ignore_globs)
        else:
            if _MEMO_UNITS not in memo:
                memo[_MEMO_UNITS] = discover_units(lib_root, CONFIG.ignore_globs)
            others = memo[_MEMO_UNITS]
    except (OSError, RuntimeError, ValueError):
        return {"blocked": "Audiobind cannot check what else is inside that folder"}
    # The path must BE a book folder, not a folder that happens to contain books: an author or
    # series folder holding several of them has no unit of its own and must never be removed whole.
    if not any(other.rel_path == unit_state.path for other in others):
        return {"blocked": "that folder holds more than one book"}
    # 2026-12-24-support-13: a book folder with audio of its own can still hold a child folder that
    # is a separate book. Deleting the folder whole would take that book's audio and orphan its row.
    nested = rel + "/"
    for other in others:
        if other.rel_path == unit_state.path:
            continue
        for name in other.files:
            owned = Path(os.path.relpath(name, lib_root)).as_posix()
            if owned == rel or owned.startswith(nested):
                return {"blocked": "that folder also holds audio belonging to other books"}
    return {"targets": [rel], "entries": entries, "current": True}


def source_inventory_summary(lib_root: Path, rel: str, memo: dict | None = None) -> dict:
    """(files, bytes, other_audio) for the folder a delete would take, or {} when unreadable."""
    ownership = current_source_ownership(type("R", (), {"path": rel})(), lib_root, memo)
    if not ownership:
        return {}
    files = size = 0
    audio = set()
    for name, identity in ownership["entries"].items():
        if identity is None:
            continue
        files += 1
        size += identity[0] if isinstance(identity, list) else identity["id"][3]
        if Path(name).suffix.lower() in pipeline_mod.AUDIO_EXT:
            audio.add(Path(name).name)
    return {"files": files, "mb": size / 1_000_000, "audio": audio,
            "folder": ownership["targets"][0]}


def source_ownership_for(row) -> dict:
    try:
        ownership = json.loads(row.detail).get("source", {}).get("ownership", {})
    except (ValueError, TypeError, AttributeError):
        return {}
    if not isinstance(ownership, dict):
        return {}
    if isinstance(ownership.get("blocked"), str):
        return ownership
    targets = ownership.get("targets")
    if not isinstance(targets, list) or not targets or not all(isinstance(name, str) for name in targets):
        return {}
    return ownership if isinstance(ownership.get("entries"), dict) else {}


def _delete_source_kind(targets: list[Path], src_path: Path | None) -> str:
    if any(target.is_dir() for target in targets):
        return "folder"
    if len(targets) > 1:
        return "files"
    return "file" if targets or (src_path and src_path.is_file()) else "folder"


def _delete_source_confirmation(unit, memo: dict | None = None) -> str:
    root = Path(CONFIG.library_root).resolve()
    source = root / split_unit_key(unit.path)[0]
    ownership = source_ownership_for(unit)
    targets = [root / name for name in ownership.get("targets", [])]
    kind = _delete_source_kind(targets, source)
    label = f"The source {kind}"
    stays = "stay" if kind == "files" else "stays"
    if ownership.get("blocked"):
        return f"{label} {stays}. Re-check the book before deleting."
    if not targets:
        if not source.exists():
            return "There is no source to remove."
        if current_source_ownership(unit, root, memo).get("blocked"):
            return "That folder also holds other books, so Audiobind will not delete it. Remove them one at a time."
        summary = source_inventory_summary(root, unit.path, memo)
        if not summary:
            return "Audiobind cannot read the source folder, so nothing can be removed."
        size = f"{summary['mb']:.0f} MB" if summary["mb"] >= 1 else "under 1 MB"
        noun = "file" if summary["files"] == 1 else "files"
        return (f"Audiobind will delete everything in {summary['folder']}: "
                f"{summary['files']} {noun}, {size}.")
    for raw in targets:
        try:
            target, target_kind = plan_target(pipeline_mod.source_target(root, raw))
        except (OSError, ValueError, RuntimeError):
            return f"{label} {stays} if the source path cannot be checked."
        if removal_unsafe(target, root, target_kind) or not os.path.lexists(target):
            return f"{label} {stays} if the source changed. Re-check the book before deleting."
        if os.statvfs(target.parent).f_flag & os.ST_RDONLY:
            return f"{label} {stays} because the library is read-only."
        if not os.access(target.parent, os.W_OK | os.X_OK):
            return f"{label} {stays} because Audiobind cannot delete it."
        if target_kind == "dir" and os.statvfs(target).f_flag & os.ST_RDONLY:
            return f"{label} {stays} because the library is read-only."
    return f"Audiobind will delete the source {kind} if it still matches the last scan."


_output_folder_key = output_folder_key


def _delete_output_confirmation(unit, output_counts: Counter) -> str:
    if not unit.output:
        return "There is no converted copy to remove."
    if not audiobind_wrote_output(unit):
        return "The output stays because Audiobind did not create it."
    path = Path(unit.output).resolve()
    folder = path.parent
    root = Path(CONFIG.output_root).resolve()
    if root not in folder.parents:
        return "The output stays because its folder cannot be safely removed."
    if output_counts[_output_folder_key(unit.output)] > 1:
        return "The output stays because another book uses it."
    if not folder.is_dir():
        return "There is no converted copy to remove."
    if os.statvfs(folder).f_flag & os.ST_RDONLY:
        return "The output stays because its folder is read-only."
    recorded = pipeline_mod.wrote_files(unit)
    if recorded is None:
        return "Files Audiobind cannot verify stay unless you approve their deletion separately."
    if not recorded:
        return "The output stays because Audiobind cannot verify that it wrote those files."
    return "Only unchanged files Audiobind can verify it wrote will be deleted from the output folder."


def _delete_confirmation(unit, ingest_row: bool, output_counts: Counter, memo: dict | None = None) -> str:
    return _delete_warning(unit, ingest_row, output_counts, memo)[0]


def _delete_warning(unit, ingest_row: bool, output_counts: Counter,
                    memo: dict | None = None, days=None) -> tuple[str, bool]:
    """Return the warning and whether confirmation removes files from their current location."""
    try:
        # 2026-12-17-ux-5: name the source files that stay, so "delete" is not read as reaching them
        source = (f"Your source files in {ingest_mod.source_dir(unit.path)} stay untouched and keep "
                  "seeding in qBittorrent."
                  if ingest_row else _delete_source_confirmation(unit, memo))
    except (OSError, RuntimeError):
        source = "Source files stay unless Audiobind can verify their ownership and permissions."
    try:
        output = _delete_output_confirmation(unit, output_counts)
    except (OSError, RuntimeError):
        output = "Output files stay unless Audiobind can verify they are safe to delete."
    # State the recovery window first, then name the files that stay.
    name = (unit.title or unit.path).strip()
    removes_files = source.startswith("Audiobind will delete") or output.startswith("Only unchanged")
    if days is None:
        days = effective_val("trash_retention_days")
    if days and (removes_files or output.startswith("Files Audiobind cannot verify")):
        period = "day" if days == 1 else "days"
        return (f"{name} goes to Trash. Restore deleted files for {days} {period} from Settings → Trash. "
                f"{source} {output}"), removes_files
    if removes_files:
        lead = f"This permanently deletes {name}: your files go with it."
        tail = "This cannot be undone."
    else:
        lead = f"This permanently removes {name} from Audiobind."
        tail = "Your files stay on disk, so the next scan finds the book again."
    return f"{lead} {source} {output} {tail}", removes_files


#: P7: the delete warning is built when Delete is opened, never while a page renders
DELETE_PREFLIGHT_ROUTE = "/api/delete-preflight"
DELETE_UNCHECKED = "File removal could not be checked. Cancel and open the book details."
#: 2026-12-19-web-3: the confirm named a revision the book is no longer at
DELETE_REVISION_CHANGED = ("This book changed after this window opened (it was re-converted, replaced or its "
                           "files changed), so nothing was deleted. Check what Delete will remove now, "
                           "then confirm again.")


def _delete_inventory(read) -> object:
    """``read()``, or why it could not be read - an unreadable inventory is part of the revision too."""
    try:
        return read()
    except (OSError, ValueError, RuntimeError) as exc:
        return f"unreadable: {type(exc).__name__}"


def delete_revision(unit, days=None) -> str:
    """2026-12-19-web-3: a digest of everything a delete of ``unit`` acts on - the row itself (its
    output, its recorded source ownership) and the files on disk it would take: the source targets'
    inventory and the output folder's files with their [size, mtime_ns].

    The preflight hands it to the dialog and the confirm sends it back. The executor recomputes it
    under the book and publication locks, so a book that another tab replaced or re-converted, or
    whose files changed, after the warning was shown is not deleted on a confirmation about
    something else."""
    try:
        detail = json.loads(unit.detail) if unit.detail else {}
    except ValueError:
        detail = unit.detail
    if isinstance(detail, dict):
        # the page clears the re-check notice flag when it shows the book (POST /api/recheck-ack):
        # that marks the notice as seen and changes nothing a delete would remove
        detail = {key: value for key, value in detail.items() if key != "reopen"}
    row = {**vars(unit), "detail": detail}
    source: dict = {}
    if not is_ingest_row(unit):
        lib_root = Path(CONFIG.library_root).resolve()
        names = source_ownership_for(unit).get("targets") or [split_unit_key(unit.path)[0]]
        for name in names:
            raw = lib_root / name

            def read(raw=raw):
                if not os.path.lexists(pipeline_mod.source_target(lib_root, raw)):
                    return "absent"
                return pipeline_mod.source_entries(lib_root, [raw])

            source[name] = _delete_inventory(read)
    output: object = {}
    if unit.output:
        published = Path(unit.output)

        def read_output():
            folder = published.parent.resolve()
            if Path(CONFIG.output_root).resolve() not in folder.parents or not folder.is_dir():
                return {published.name: pipeline_mod.file_identity(published)}
            return {name: pipeline_mod.file_identity(folder / name)
                    for name in pipeline_mod.folder_files(folder)}

        output = _delete_inventory(read_output)
    if days is None:
        days = effective_val("trash_retention_days")
    material = json.dumps({"days": days, "row": row, "source": source, "output": output},
                          sort_keys=True, default=str)
    return hashlib.sha256(material.encode()).hexdigest()


def delete_preflight(state, rel: str) -> dict | None:
    """What deleting ``rel`` will do, in words, read from the disk as it is *now* (None: no such book).

    This is the only caller of the deletion wording. It touches the filesystem (resolves paths, stats
    the mounts, inventories the source folder), which is why it runs when someone opens Delete and not
    in every render. It authorises nothing: the executor in ``_handle_unit_action`` re-reads the
    ownership and re-checks every target (``removal_unsafe``) when the delete is confirmed."""
    unit = state.get(rel)
    if unit is None:
        return None
    # P7: how many books keep their output in this folder or under it, counted in SQLite - not every
    # row's output path tallied here for every folder above it
    output_counts = Counter()
    if unit.output:
        folder = _output_folder_key(unit.output)
        output_counts[folder] = state.output_folder_count(folder)
    ingest_row = is_ingest_row(unit)
    # 2026-12-19-web-3: taken before the wording reads the disk, so a change while it is being
    # built moves the book off this revision and the confirm is refused rather than trusted
    days = effective_val("trash_retention_days")
    revision = delete_revision(unit, days)
    summary, deletes_files = _delete_warning(unit, ingest_row, output_counts, {}, days)
    return {
        "ok": True,
        "path": unit.path,
        "ingest": ingest_row,
        "summary": summary,
        "trash_days": days,
        # 2026-12-19-web-3: the confirm sends this back; the executor deletes only at this revision
        "revision": revision,
        # 2026-12-17-ux-5: the modal softens its button to "Remove from library" only when this is False
        "deletes_files": deletes_files,
        # 2027-01-01-ux-2: a delete of this book is running now (its answer may never have reached the
        # page), so the window offers no second delete and the status check says "still deleting"
        "deleting": CONTROL.deleting(rel),
    }


def conversion_claim(rel: str) -> str:
    """WEBAPI-01: why a conversion has a claim on ``rel`` right now ('' = none).

    begin_unit sets current_unit before it takes the book off the queue, so a manual action is
    always one or the other from the moment it is queued until its encode ends."""
    if CONTROL.current_unit == rel:
        return "cannot delete a book that is currently encoding"
    if rel in CONTROL.queue_snapshot()["units"]:
        return "this book is waiting for a manual action - delete it once that finishes"
    return ""


def _os_error_code(exc: OSError) -> str:
    """A client-safe label for an OSError: its errno name, never the message (which
    carries container paths). The full error goes to the log."""
    return errno.errorcode.get(exc.errno or 0, "error") if isinstance(exc, OSError) else "error"


def removal_unsafe(target: Path, root: Path, kind: str) -> str:
    """Re-check a planned delete target right before removing it ('' = go ahead).

    ``target`` was built from a resolved parent plus its own name when the delete was
    planned. If anything was swapped since - a parent folder replaced by a symlink, the
    root re-pointed, a folder turned into a link - the path no longer means what was
    checked, so the delete must stop.
    """
    try:
        parent_now = target.parent.resolve(strict=True)
    except OSError:
        return "its parent folder disappeared"
    if parent_now != target.parent:
        return "a parent folder was replaced by a link"
    try:
        target.relative_to(root)
    except ValueError:
        return "it is no longer inside the allowed folder"
    if target == root or target.parent == target:
        return "it is the root folder itself"
    if target.is_symlink() and kind != "link":
        return "the folder was replaced by a link"
    return ""


#: WEBAPI-02c: the file in the state directory where Delete records where each target went
#: (source path -> trash name) before the first rename, so a crash mid-delete can be undone
DELETE_JOURNAL = "delete-intent.json"
def _delete_journal_lock(journal: Path):
    return file_claim(journal.with_suffix(".lock"), blocking=True)


def delete_journal(state) -> Path | None:
    """The delete journal beside ``state``'s database (None for a state without one)."""
    path = getattr(state, "path", None)
    return Path(path).parent / DELETE_JOURNAL if path else None


def _journal_entries(journal: Path) -> list[dict]:
    """The journal's entries ([] when there is none). ValueError when it cannot be understood."""
    try:
        data = json.loads(journal.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not all(
        isinstance(e, dict) and isinstance(e.get("path"), str) and isinstance(e.get("trash"), str) for e in entries
    ):
        raise ValueError(f"{journal} is not a delete journal")
    return entries


def _journal_write(journal: Path, entries: list[dict]) -> None:
    """Replace the journal atomically and durably (an empty one is removed)."""
    if not entries:
        try:
            journal.unlink()
        except FileNotFoundError:
            pass
        return
    tmp = journal.with_name(f".{journal.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"entries": entries}, fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, journal)
    try:
        fd = os.open(journal.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def settle_journal(journal: Path | None, moved: dict[Path, Path]) -> None:
    """Drop the journal entries of ``moved`` whose trash is gone (removed, or put back). An entry
    whose trash is still there stays for the startup recovery. Never raises (logged)."""
    if journal is None or not moved:
        return
    done = {(str(path), str(trash)) for path, trash in moved.items() if not os.path.lexists(trash)}
    try:
        with _delete_journal_lock(journal):
            entries = _journal_entries(journal)
            kept = [e for e in entries if (e["path"], e["trash"]) not in done]
            if len(kept) != len(entries):
                _journal_write(journal, kept)
    except (OSError, ValueError) as exc:
        logging.getLogger("audiobind").error("HARD DELETE: could not update %s: %s", journal, exc)


def recover_deletes(journal: Path) -> list[Path]:
    """WEBAPI-02c, at startup: put back every path a Delete moved aside and never finished (the
    process died between the rename and the removal), then clear the journal. Each path put back
    is logged; one that cannot go back (something new is at its name) stays listed and is logged
    again on the next start. Running it twice changes nothing. Returns the paths put back."""
    log = logging.getLogger("audiobind")
    with _delete_journal_lock(journal):
        try:
            entries = _journal_entries(journal)
        except (OSError, ValueError) as exc:
            log.error("HARD DELETE recovery: %s could not be read (%s) - check it by hand", journal, exc)
            return []
        restored, kept = [], []
        for entry in entries:
            path, trash = Path(entry["path"]), Path(entry["trash"])
            if not os.path.lexists(trash):
                log.info("HARD DELETE recovery: %s was already removed completely - nothing to put back", path)
            elif put_back({path: trash}):
                kept.append(entry)  # put_back logged why
            else:
                restored.append(path)
                log.warning("HARD DELETE recovery: an interrupted delete was undone - put %s back from %s",
                            path, trash)
        try:
            _journal_write(journal, kept)
        except OSError as exc:
            log.error("HARD DELETE recovery: could not update %s: %s", journal, exc)
    return restored


def move_aside(paths: list[Path], journal: Path | None = None) -> tuple[dict[Path, Path], OSError | None]:
    """WEBAPI-02b: rename each path to a hidden trash name in its own folder (one atomic rename
    each - a link is moved, never followed). On the first failure the ones already moved are put
    back, so either all of them moved ({path: trash}, None) or none did ({}, the error).

    2026-12-28-web-3: one that could not be put back is returned with the error ({path: trash}
    of the stranded ones, the error) - the caller must stop the delete, never read it as "none
    moved". Its journal entry stays for the startup recovery.

    WEBAPI-02c: with a ``journal``, every path -> trash pair is written there (durably) before the
    first rename; a journal that cannot be written stops the delete before anything moved."""
    planned = {path: path.with_name(f".{path.name}.audiobind-delete-{os.getpid()}-{os.urandom(4).hex()}")
               for path in paths}
    if journal is not None and planned:
        try:
            with _delete_journal_lock(journal):
                entries = _journal_entries(journal)
                entries += [{"path": str(path), "trash": str(trash)} for path, trash in planned.items()]
                _journal_write(journal, entries)
        except (OSError, ValueError) as exc:
            logging.getLogger("audiobind").error("HARD DELETE: could not record the intent in %s: %s", journal, exc)
            return {}, OSError(errno.EIO, f"the delete journal {journal} could not be written: {exc}")
    moved: dict[Path, Path] = {}
    for path, trash in planned.items():
        try:
            os.rename(path, trash)
        except OSError as exc:
            left = set(put_back(moved))
            settle_journal(journal, planned)
            return {p: t for p, t in moved.items() if t in left}, exc
        moved[path] = trash
    return moved, None


def put_back(moved: dict[Path, Path], journal: Path | None = None) -> list[Path]:
    """Rename what is left of each trashed path back to its own name - never over something that
    appeared there since. Returns the trash paths that could not go back (logged). With a
    ``journal``, the entries of the ones that went back (or were already gone) are dropped."""
    left = []
    for path, trash in moved.items():
        if not os.path.lexists(trash):
            continue  # removed completely
        if not os.path.lexists(path):
            try:
                if trash.is_dir() and not trash.is_symlink():
                    os.rename(trash, path)
                else:
                    # A rename could overwrite a new file that arrived at its original name.
                    os.link(trash, path, follow_symlinks=False)
                    trash.unlink()
                continue
            except OSError:
                pass
        left.append(trash)
        logging.getLogger("audiobind").error("HARD DELETE: could not put %s back at %s", trash, path)
    settle_journal(journal, moved)
    return left


def staged_entries(moved: dict[Path, Path], root: Path, entries: dict) -> dict:
    """Translate the authorized names to the hidden staging paths."""
    staged = {}
    for target, trash in moved.items():
        for name, identity in entries.items():
            path = root / name
            if path.is_relative_to(target):
                staged[(trash / path.relative_to(target)).relative_to(root).as_posix()] = identity
    return staged


def staged_matches(moved: dict[Path, Path], root: Path, entries: dict) -> bool:
    try:
        return pipeline_mod.source_entries(root, list(moved.values())) == entries
    except (OSError, ValueError, RuntimeError):
        return False


def remove_trashed(trash: Path, root: Path, entries: dict) -> None:
    """Purge only staged entries from the authorized inventory, never a recursive sweep."""
    children = {}
    for name, identity in entries.items():
        path = root / name
        if path.is_relative_to(trash):
            children.setdefault(path.parent, []).append((path, identity))

    def remove(parent_fd, path, identity):
        info = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
        if identity is None:
            child_fd = os.open(path.name, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
            try:
                for child, expected in children.get(path, ()):
                    remove(child_fd, child, expected)
            finally:
                os.close(child_fd)
            os.rmdir(path.name, dir_fd=parent_fd)
        else:
            actual = pipeline_mod.source_entry_identity(info)
            if actual != identity or (isinstance(actual, dict) and actual["kind"] != "link"):
                raise OSError(errno.ESTALE, "staged file identity changed", str(path))
            os.unlink(path.name, dir_fd=parent_fd)

    flags = os.O_DIRECTORY | os.O_NOFOLLOW
    parent_fd = os.open(root, flags)
    try:
        for name in trash.parent.relative_to(root).parts:
            child_fd = os.open(name, flags, dir_fd=parent_fd)
            os.close(parent_fd)
            parent_fd = child_fd
        remove(parent_fd, trash, entries[trash.relative_to(root).as_posix()])
    finally:
        os.close(parent_fd)


def plan_target(p) -> tuple[Path, str]:
    """(absolute path with a resolved parent, kind) - the leaf itself is never followed."""
    raw = Path(p)
    target = raw.parent.resolve() / raw.name
    if target.is_symlink():
        kind = "link"
    elif target.is_dir():
        kind = "dir"
    else:
        kind = "file"
    return target, kind


#: Delete's output_kept_reason for a row whose output Audiobind did not write
OUTPUT_NOT_OURS = "that folder was not created by Audiobind"


def audiobind_wrote_output(unit_state) -> bool:
    """True only for a row whose ``output`` is a book Audiobind itself encoded and published
    (pipeline.wrote_output; which files in its folder are Audiobind's is pipeline.wrote_files)."""
    return pipeline_mod.wrote_output(unit_state)


def quarantined_folder_refusal(state, folder: Path) -> str:
    """2026-12-17-ux-1: why a delete stopped at a quarantined output folder. The quarantine may
    belong to another book, so name it and the control that releases it."""
    names = ", ".join(
        f"“{(held.title if (held := state.get(key)) else '') or key}”"
        for key in pipeline_mod.publication_folder_quarantine_holders(state, folder)
    ) or "the book that holds it"
    return (f"This output folder has a quarantined publication. Open {names}, inspect its files, "
            "then use Dismiss publication quarantine on its Files tab.")


def output_sharers(state, rel: str, folder: Path) -> int:
    """How many OTHER rows point their output into ``folder`` (a re-rip that reached
    "already published" records the first book's output as its own)."""
    count = 0
    for other_path, other_output in state.outputs():
        if other_path == rel:
            continue
        try:
            other_dir = Path(other_output).resolve().parent
        except (OSError, RuntimeError):
            continue
        if other_dir == folder or folder in other_dir.parents:
            count += 1
    return count


def host_name(value: str) -> str:
    """A Host header (or ALLOWED_HOSTS entry) as a bare lower-case name: no port, no brackets."""
    v = value.strip().lower()
    if v.startswith("["):  # [v6] or [v6]:port
        end = v.find("]")
        return v[1:end] if end > 0 else ""
    if v.count(":") == 1:  # name:port or v4:port; a bare v6 address has several colons
        v = v.split(":", 1)[0]
    return v.rstrip(".")


_PRIVATE_V4 = tuple(
    ipaddress.ip_network(n)
    for n in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "100.64.0.0/10",  # CGNAT / Tailscale
    )
)
_PRIVATE_V6 = tuple(ipaddress.ip_network(n) for n in ("::1/128", "fc00::/7", "fe80::/10"))


def is_private_literal(name: str) -> bool:
    """True when `name` (already port-stripped) is a literal IP in a local/private range.

    A literal IP cannot be DNS-rebound, so it is safe to answer when ALLOWED_HOSTS is unset.
    Hostnames, public IPs and garbage are all False; this never raises.
    """
    try:
        addr = ipaddress.ip_address((name or "").strip())
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        nets = _PRIVATE_V4 if addr.version == 4 else _PRIVATE_V6
        return any(addr in n for n in nets)
    except (ValueError, TypeError, AttributeError):
        return False


def allowed_host_names() -> set[str]:
    return {host_name(h) for h in CONFIG.allowed_hosts if host_name(h)}


def host_accepted(name: str) -> bool:
    """The Host check every request passes: ``name`` (port-stripped) is listed in ALLOWED_HOSTS, or - with the
    list unset - is a literal private IP, which cannot be DNS-rebound."""
    return name in allowed_host_names() or (not CONFIG.allowed_hosts_set and is_private_literal(name))


_HOSTS_WARNED = False
_REFUSED_HOSTS: set[str] = set()
#: AUDIT-TOP5-5: peers whose X-Forwarded-* was ignored and already logged (capped like _REFUSED_HOSTS)
_UNTRUSTED_FORWARDERS: set[str] = set()
#: the 403 for a refused host also names the proxy settings: behind an untrusted proxy every client
#: shares one sign-in limit, and the forwarded host is not the one checked
PROXY_HOSTS_HINT = (" If you reach Audiobind through a reverse proxy, also set TRUSTED_PROXY and list the "
                    "proxy's address in TRUSTED_PROXY_IPS.")


def warn_default_hosts() -> None:
    """One clear line at start-up when ALLOWED_HOSTS was never set."""
    global _HOSTS_WARNED
    if _HOSTS_WARNED or CONFIG.allowed_hosts_set:
        return
    _HOSTS_WARNED = True
    logging.getLogger("audiobind").warning(
        "ALLOWED_HOSTS is not set: the web UI answers to this machine and to private LAN "
        "addresses (like 192.168.1.10). Set ALLOWED_HOSTS to restrict it to exactly the names "
        "you list (for example ALLOWED_HOSTS=192.168.1.10,tower.local)"
    )


#: P5: scripts, styles, images and requests come from this origin and nowhere else. There is no
#: 'unsafe-inline' and no 'unsafe-eval' anywhere: the pages carry no inline handler (see DELEGATE_SCRIPT),
#: no inline script that runs and no style="" attribute. Covers are served by the app itself (/cover?...), so
#: img-src is 'self'; the data: in it is the brief's policy and nothing in the app uses a data: URL today.
#: Do not widen a directive to make something work; fix the page.
SECURITY_HEADERS_CSP = (
    "default-src 'self'; script-src 'self'; script-src-attr 'none'; style-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; object-src 'none'; "
    "base-uri 'none'; form-action 'self'"
)
#: added to every response (including BaseHTTPRequestHandler's own error pages)
SECURITY_HEADERS = (
    ("X-Frame-Options", "DENY"),
    ("Content-Security-Policy", SECURITY_HEADERS_CSP),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "same-origin"),
)
#: P1-3: response types that carry owner-specific content and are never stored
NO_STORE_TYPES = frozenset({"text/html", "application/json"})
#: the largest JSON body any endpoint accepts
MAX_BODY = 64 * 1024
# ---------------------------------------------------------------------------- static assets
# P4: the stylesheet and the page scripts are stable code, so they are served as separate responses at
# content-hashed URLs, cached for a year and compressed once, not inlined into every page. Only the
# per-request data (the AB_* values) stays inline. The hash is taken from the bytes at import time: change
# a byte and the URL changes, so a browser can never keep an old copy under a new page.
ASSET_PREFIX = "/assets/"
#: one year: the URL changes with the bytes, so a copy can never go stale
ASSET_MAX_AGE = 31536000
ASSET_CACHE_CONTROL = f"public, max-age={ASSET_MAX_AGE}, immutable"
ASSET_HASH_LEN = 16


class Asset:
    """One static asset: its bytes, its hashed path, and its gzip form (made once, on first use)."""

    __slots__ = ("name", "content_type", "body", "digest", "path", "_gzip", "_lock")

    def __init__(self, name: str, text: str, content_type: str, ext: str):
        self.name = name
        self.content_type = content_type
        self.body = text.encode("utf-8")
        #: sha256 of the stored bytes, cut to ASSET_HASH_LEN hex characters
        self.digest = hashlib.sha256(self.body).hexdigest()[:ASSET_HASH_LEN]
        self.path = f"{ASSET_PREFIX}{name}.{self.digest}.{ext}"
        self._gzip: bytes | None = None
        self._lock = threading.Lock()

    def gzipped(self) -> bytes:
        """The gzip form of ``body``. Compressed the first time it is asked for and kept: a repeat
        request (or another thread) gets the stored bytes, never a second compression."""
        stored = self._gzip
        if stored is None:
            with self._lock:
                if self._gzip is None:
                    self._gzip = gzip.compress(self.body, compresslevel=GZIP_LEVEL, mtime=0)
                stored = self._gzip
        return stored


#: hashed path -> Asset, for every static asset the pages reference
ASSETS: dict[str, Asset] = {}


def _register_asset(name: str, text: str, kind: str) -> str:
    """Add one asset and return its hashed URL path. ``kind`` is "css" or "js"."""
    content_type, ext = {
        "css": ("text/css; charset=utf-8", "css"),
        "js": ("application/javascript; charset=utf-8", "js"),
    }[kind]
    asset = Asset(name, text, content_type, ext)
    ASSETS[asset.path] = asset
    return asset.path


# P5: what style="" attributes used to carry. style-src 'self' refuses an inline style attribute, so a bar's
# width is one of ab-w0..ab-w100 (the script still sets style.width on the live queue bar: that is CSSOM,
# which the policy allows) and a column's width is a class made from the same constants the table reads.
STYLES += (
    "".join(f".ab-w{n}{{width:{n}%}}\n" for n in range(101))
    + "".join(f".{_col_class(w)}{{width:{w}}}\n" for w in sorted(COL_WIDTHS))
    + """.ab-settings.ab-settings-page{padding:24px;max-width:640px}
.ab-editbar.ab-editbar-tight{margin-top:8px}
form.ab-signout{display:inline;margin:0}
form.ab-signout button{background:none;border:0;padding:0;font:inherit;cursor:pointer;
  text-decoration:underline;color:var(--ab-text3)}
"""
)

# Registered after every STYLES/SCRIPT constant is final (STYLES and SETTINGS_SCRIPT are extended above).
STYLES_HREF = _register_asset("styles", STYLES, "css")
LOGIN_STYLES_HREF = _register_asset("login", LOGIN_STYLES, "css")
SETUP_STYLES_HREF = _register_asset("setup", SETUP_STYLES, "css")
#: shared by every page (the drawer, the reload that keeps your place, abFetchTimed)
NAV_SRC = _register_asset("nav", NAV_SCRIPT, "js")
#: the page's own code
LIBRARY_PAGE_SRC = _register_asset("library", SCRIPT, "js")
# Cache the static vocabulary with the Settings script. Only visibility varies by page.
SETTINGS_SCRIPT += "\nconst AB_SETTINGS_INDEX = " + json.dumps(settings_index(), ensure_ascii=False) + ";\n"
SETTINGS_PAGE_SRC = _register_asset(
    "settings", "\n".join((SETTINGS_SCRIPT, ACCOUNT_SCRIPT, WATCHER_SCRIPT, LIBRARY_SCRIPT)), "js"
)
SERIES_PAGE_SRC = _register_asset("series", SERIES_SCRIPT, "js")
DISCOVER_PAGE_SRC = _register_asset("discover", DISCOVER_SCRIPT, "js")
WIZARD_PAGE_SRC = _register_asset("wizard", WIZARD_SCRIPT, "js")


#: PERF-HTTP11: response compression. Only these text types, only between these sizes; level 6 is
#: zlib's default speed/ratio point (a 200 KB page compresses in a couple of milliseconds)
GZIP_TYPES = frozenset({"text/html", "application/json", "text/css", "application/javascript"})
GZIP_MIN = 1024
GZIP_MAX = 5 * 1024 * 1024
GZIP_LEVEL = 6


def accepts_gzip(header: str) -> bool:
    """True when an Accept-Encoding value accepts gzip (by name or ``*``) with a non-zero q."""
    star = False
    for item in (header or "").split(","):
        name, _, params = item.partition(";")
        name = name.strip().lower()
        if name not in ("gzip", "x-gzip", "*"):
            continue
        q = 1.0
        for param in params.split(";"):
            key, _, value = param.partition("=")
            if key.strip().lower() == "q":
                try:
                    q = float(value.strip())
                except ValueError:
                    q = 0.0
        if name == "*":
            star = q > 0
        else:
            return q > 0
    return star


def peer_is_trusted(peer: str, allowed: list[str]) -> bool:
    """Is ``peer`` (an address string) inside one of the IPs / CIDRs in ``allowed``?
    Bad entries and an unparsable peer are never a match."""
    try:
        address = ipaddress.ip_address(str(peer).split("%", 1)[0])
    except ValueError:
        return False
    if getattr(address, "ipv4_mapped", None):
        address = address.ipv4_mapped
    for entry in allowed:
        try:
            if address in ipaddress.ip_network(str(entry).strip(), strict=False):
                return True
        except ValueError:
            continue
    return False


class BoundedServer(ThreadingHTTPServer):
    """ThreadingHTTPServer with a cap on concurrent connections. Over the cap the peer gets a
    503 and the socket is closed at once - nothing queues, so a flood of idle or slow
    connections cannot starve the UI of threads."""

    daemon_threads = True

    def __init__(self, address, handler, max_connections: int = 64):
        self.max_connections = max(1, int(max_connections))
        self._slots = threading.BoundedSemaphore(self.max_connections)
        self._open = 0
        self._open_lock = threading.Lock()
        self.peak_open = 0
        super().__init__(address, handler)

    def open_connections(self) -> int:
        with self._open_lock:
            return self._open

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):
            try:
                request.settimeout(1)
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\nRetry-After: 5\r\nContent-Length: 0\r\n"
                    b"Connection: close\r\n\r\n"
                )
            except OSError:
                pass
            self.shutdown_request(request)
            return
        with self._open_lock:
            self._open += 1
            self.peak_open = max(self.peak_open, self._open)
        try:
            super().process_request(request, client_address)
        except BaseException:  # the thread never started: its finally will not run
            self._release()
            raise

    def handle_error(self, request, client_address) -> None:
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return  # a peer that left, or one cut at the header deadline: not worth a traceback
        super().handle_error(request, client_address)

    def _release(self) -> None:
        with self._open_lock:
            self._open -= 1
        self._slots.release()

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._release()


class Handler(BaseHTTPRequestHandler):
    state = None
    server_version = f"audiobind/{__version__}"
    #: PERF-HTTP11: keep-alive. A page with 200 covers reuses a handful of connections instead of
    #: opening (and queueing behind) one per image. Every response is framed by Content-Length.
    protocol_version = "HTTP/1.1"
    #: PERF-HTTP11: headers and body are two writes; on a kept-alive socket Nagle would hold the
    #: body's last segment for the peer's delayed ACK (~40 ms) instead of closing it out
    disable_nagle_algorithm = True
    #: a client that stops sending (slowloris, Content-Length larger than the body) is cut off
    timeout = 15
    #: total seconds allowed to deliver the request line and headers (``timeout`` is per recv,
    #: so a peer sending one byte every few seconds would otherwise hold a thread for ever).
    #: On a kept-alive connection this is also the idle limit between two requests.
    HEADER_DEADLINE = 10.0
    BODY_DEADLINE = 10.0
    _header_timer = None
    #: per request: bytes of the request body read so far, whether this is a HEAD, whether a
    #: response has been started
    _body_consumed = 0
    _head = False
    _responded = False

    def _header_deadline_hit(self) -> None:
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def handle_one_request(self) -> None:
        self._body_consumed, self._head, self._responded = 0, False, False
        timer = threading.Timer(self.HEADER_DEADLINE, self._header_deadline_hit)
        timer.daemon = True
        self._header_timer = timer
        timer.start()
        try:
            super().handle_one_request()
        finally:
            timer.cancel()
        if not self._responded and not self.close_connection:
            # PERF-HTTP11: a handler that returned without answering would leave a 1.1 client
            # waiting on a kept-alive socket; closing it is what HTTP/1.0 did implicitly
            self.close_connection = True

    def parse_request(self) -> bool:
        try:
            ok = super().parse_request()
        finally:  # the headers are in (or the request was refused): the deadline has done its job
            if self._header_timer is not None:
                self._header_timer.cancel()
        if ok and self.request_version != "HTTP/1.1":
            # PERF-HTTP11: an HTTP/1.0 client is answered exactly as before - one request, then close
            self.close_connection = True
        if ok:
            problem = self._framing_problem()
            if problem:
                # P1-2: ambiguous framing is refused before any handler runs, and the connection
                # closes - the unread bytes could be parsed as a second, smuggled request
                self.close_connection = True
                self._send(400, json.dumps({"error": problem}).encode(), "application/json")
                return False
        return ok

    def _framing_problem(self) -> str:
        """P1-2: why this request's body framing is ambiguous, or "" when it is plain.

        Transfer-Encoding is never accepted (this server does not decode chunked bodies, so a proxy
        in front could disagree about where the request ends); Content-Length must be one
        non-negative decimal integer, repeated only with an identical value."""
        headers = self.headers
        if headers.get_all("Transfer-Encoding"):
            return "Transfer-Encoding is not supported"
        values = headers.get_all("Content-Length") or []
        if not values:
            return ""
        if any(not (v.strip().isascii() and v.strip().isdigit()) for v in values):
            return "bad Content-Length"
        if len({int(v) for v in values}) > 1:
            return "conflicting Content-Length"
        return ""

    def send_response(self, code, message=None) -> None:
        self._responded = True
        super().send_response(code, message)

    def _body_unread(self) -> bool:
        """True when request-body bytes may still be on the socket, so the next request on this
        connection could not be parsed: a body nobody read (a refusal answered before reading it),
        a body read only in part, a Content-Length that is not a number, or a chunked body."""
        headers = getattr(self, "headers", None)
        if headers is None:
            return False
        if headers.get("Transfer-Encoding"):
            return True
        raw = headers.get("Content-Length")
        if raw in (None, ""):
            return False
        try:
            return int(raw) != self._body_consumed
        except ValueError:
            return True

    @staticmethod
    def _gzip_eligible(body: bytes, content_type: str) -> bool:
        """A text body of GZIP_MIN..GZIP_MAX bytes: one that is compressed for a client that accepts
        gzip, and so one whose answer varies with Accept-Encoding. Covers, icons and anything else
        binary are never compressed (the type allowlist)."""
        if not GZIP_MIN <= len(body) <= GZIP_MAX:
            return False
        return content_type.split(";", 1)[0].strip().lower() in GZIP_TYPES

    def _accepts_gzip(self) -> bool:
        headers = getattr(self, "headers", None)
        return headers is not None and accepts_gzip(headers.get("Accept-Encoding", ""))

    def _wants_gzip(self, body: bytes, content_type: str) -> bool:
        """PERF-HTTP11: compress this body for this client (eligible, and the client accepts gzip)."""
        return self._gzip_eligible(body, content_type) and self._accepts_gzip()

    def _send_asset(self, path: str) -> None:
        """P4: a hashed static asset (the stylesheet or one script). The URL carries the content hash,
        so the answer never changes and may be kept for a year; an unknown or stale hash is a 404."""
        asset = ASSETS.get(path)
        if asset is None:
            self._send(404, b"no such asset", "text/plain")
            return
        self._send(
            200, asset.body, asset.content_type, {"Cache-Control": ASSET_CACHE_CONTROL}, asset=asset
        )

    def do_HEAD(self):  # noqa: N802
        """The GET answer's status and headers (Content-Length included), without the body."""
        self._head = True
        self.do_GET()

    def end_headers(self) -> None:
        for name, value in SECURITY_HEADERS:
            self.send_header(name, value)
        super().end_headers()

    def _read_body(self, length: int) -> bytes | None:
        """Read a size-checked body within one absolute deadline."""
        if not length:
            return b""
        deadline = time.monotonic() + self.BODY_DEADLINE
        original_timeout = self.connection.gettimeout()
        body = bytearray()
        try:
            while len(body) < length:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                self.connection.settimeout(remaining)
                # read1 consults the header reader's buffer and makes at most one recv.
                chunk = self.rfile.read1(length - len(body))
                if not chunk:
                    break
                body.extend(chunk)
            if time.monotonic() >= deadline:
                raise TimeoutError
        except TimeoutError:
            code, message = 408, b"request body timed out"
        else:
            if len(body) == length:
                self._body_consumed = length
                return bytes(body)
            code, message = 400, b"incomplete request body"
        finally:
            self.connection.settimeout(original_timeout)
        self.close_connection = True
        self._send(code, message, "text/plain")
        return None

    def _read_json(self, limit=MAX_BODY) -> dict | None:
        """The request body as a JSON object, or None after an error response."""
        raw_length = self.headers.get("Content-Length")
        try:
            length = int(raw_length) if raw_length not in (None, "") else 0
        except ValueError:
            self._send(400, b'{"error":"bad Content-Length"}', "application/json")
            return None
        if length < 0 or length > limit:
            self.close_connection = True
            self._send(413, b'{"error":"request body too large"}', "application/json")
            return None
        raw = self._read_body(length)
        if raw is None:
            return None
        try:
            payload = json.loads(raw or b"{}")
        except (ValueError, UnicodeDecodeError):
            self._send(400, b'{"error":"bad request"}', "application/json")
            return None
        if not isinstance(payload, dict):
            self._send(400, b'{"error":"the body must be a JSON object"}', "application/json")
            return None
        return payload

    def _send(
        self, code: int, body: bytes, content_type: str, headers: dict | None = None, asset: Asset | None = None
    ) -> None:
        """``asset``: ``body`` is that static asset's bytes. A gzip client then gets the form stored
        with the asset (made once), not a fresh compression of ``body``."""
        if self._body_unread():
            # PERF-HTTP11: whatever is left of the request body would be read as the next request
            self.close_connection = True
        if asset is not None:
            varies = True
            gzipped = self._accepts_gzip()
            if gzipped:
                body = asset.gzipped()
        else:
            # P4: Vary goes on every answer that COULD be compressed, the plain one too, or a shared
            # cache that stored the plain copy would hand it to a gzip client (and the reverse)
            varies = self._gzip_eligible(body, content_type)
            gzipped = varies and self._accepts_gzip()
            if gzipped:
                body = gzip.compress(body, compresslevel=GZIP_LEVEL, mtime=0)
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        if code != 304:  # a 304's Content-Length would have to be the 200's, so it sends none
            self.send_header("Content-Length", str(len(body)))
        if gzipped:
            self.send_header("Content-Encoding", "gzip")
        if varies:
            self.send_header("Vary", "Accept-Encoding")
        for name, value in (headers or {}).items():
            for one in value if isinstance(value, list) else [value]:  # Set-Cookie may repeat
                self.send_header(name, one)
        if not any(name.lower() == "cache-control" for name in (headers or {})) and (
            code >= 300 or content_type.split(";", 1)[0].strip().lower() in NO_STORE_TYPES
        ):
            # P1-3: pages and JSON are personalised to the signed-in owner (and a 401/redirect is
            # the answer to "who are you"): no shared cache and no history copy may keep them
            self.send_header("Cache-Control", "private, no-store")
        if self.close_connection and self.request_version == "HTTP/1.1":
            self.send_header("Connection", "close")  # a 1.0 client expects the close already
        self.end_headers()
        if not self._head:
            self.wfile.write(body)

    def _proxy_trusted(self) -> bool:
        """True when X-Forwarded-* may be believed: TRUSTED_PROXY is on AND this connection's
        peer address is one of TRUSTED_PROXY_IPS. Anyone else's forwarded headers are ignored."""
        peer = self.client_address[0] if self.client_address else ""
        trusted = CONFIG.trusted_proxy and peer_is_trusted(peer, CONFIG.trusted_proxy_ips)
        if not trusted:
            self._note_untrusted_forward(peer)
        return trusted

    def _note_untrusted_forward(self, peer: str) -> None:
        """AUDIT-TOP5-5: forwarded headers from an untrusted peer are ignored - say so, once per peer.
        A reverse proxy without TRUSTED_PROXY puts every client behind one sign-in limit (the proxy's
        address), so five wrong passwords from anyone lock everyone out."""
        headers = getattr(self, "headers", None) or {}
        if not (headers.get("X-Forwarded-For") or headers.get("X-Forwarded-Host")):
            return
        key = peer[:64]
        if key in _UNTRUSTED_FORWARDERS or len(_UNTRUSTED_FORWARDERS) >= 64:  # once per peer: no log flood
            return
        _UNTRUSTED_FORWARDERS.add(key)
        logging.getLogger("audiobind").warning(
            "ignored X-Forwarded-For/X-Forwarded-Host from %s: it is not a trusted proxy, so every client "
            "it forwards shares its sign-in limit. If Audiobind is behind a reverse proxy, set TRUSTED_PROXY "
            "and list the proxy's address in TRUSTED_PROXY_IPS.", key or "?"
        )

    def _request_host(self) -> str:
        """The host this request was addressed to: X-Forwarded-Host behind a trusted proxy,
        else Host. Empty when there is none (HTTP/1.0 without a Host header)."""
        if self._proxy_trusted():
            forwarded = (self.headers.get("X-Forwarded-Host") or "").split(",", 1)[0].strip()
            if forwarded:
                return forwarded
        return (self.headers.get("Host") or "").strip()

    def _host_refused(self) -> bool:
        """DNS-rebinding guard for every request: refuse (403) a Host not in ALLOWED_HOSTS.

        A hostile page can point its own domain at this server's LAN address, which makes
        it "same-origin" to the browser - but the browser still sends that domain as Host.
        With ALLOWED_HOSTS unset a literal private/local IP is accepted too (it cannot be
        rebound); once ALLOWED_HOSTS is set, exactly the listed names pass and nothing implicit.
        """
        requested = self._request_host()
        if requested:
            name = host_name(requested)
            if host_accepted(name):
                return False
        if requested and CONFIG.allowed_hosts_set:
            # a list is set: exactly its names answer, the IP included only if it is listed
            message = (
                f"Audiobind doesn't answer to '{name[:100]}'. Allowed hosts (ALLOWED_HOSTS) in the container settings lists "
                f"exactly the names it answers to: add '{name[:100]}' to that list and keep the names you "
                "already use." + PROXY_HOSTS_HINT
            )
        elif requested:
            message = (
                f"Audiobind doesn't answer to '{name[:100]}' yet. It does answer at its IP address (the one you "
                f"use for the Unraid web UI). To use '{name[:100]}' as well, set Allowed hosts (ALLOWED_HOSTS) in the "
                f"container settings to every name you use, e.g. 192.168.1.10,{name[:100]}. A list replaces the default, "
                "so include the IP." + PROXY_HOSTS_HINT
            )
        else:
            message = "Requests must name a Host (HTTP/1.1)."
        key = requested[:100].lower()
        if key not in _REFUSED_HOSTS and len(_REFUSED_HOSTS) < 64:  # once per host: no log flood
            _REFUSED_HOSTS.add(key)
            logging.getLogger("audiobind").warning(
                "refused a request for host %r (not in ALLOWED_HOSTS)", requested[:100]
            )
        self._send(403, message.encode("utf-8", "replace"), "text/plain; charset=utf-8")
        return True

    # ---- sign-in: the account (or the legacy AUTH_TOKEN) ---------------------------------

    #: the one other path reachable without signing in, once an account exists too: an uptime
    #: monitor must not need a session. It exposes nothing but "ok" / "stale".
    HEALTH_PATH = "/healthz"
    #: reachable without signing in: the login page itself and the icon it shows
    AUTH_EXEMPT = ("/login", "/logout", "/favicon.svg", "/icon.svg")
    #: before the first account exists (and with no AUTH_TOKEN) nothing else is reachable:
    #: only these, plus the setup page and the health probe
    SETUP_EXEMPT = AUTH_EXEMPT + ("/setup", HEALTH_PATH)
    #: _auth_status code for "no account yet - go to /setup"
    SETUP_NEEDED = 428
    #: _auth_status code for "a valid API credential, but its scope does not cover this route"
    SCOPE_REFUSED = 403
    _scope_error = ""

    def _session_version(self, creds) -> int:
        """What a session is stamped with: the account's version, or - before an account exists -
        a number bound to the legacy AUTH_TOKEN's hash."""
        return creds.version if creds else auth_mod.legacy_version(CONFIG.auth_token)

    def _https(self) -> bool:
        """The browser reached us over https: only knowable through a trusted proxy that says so."""
        if not self._proxy_trusted():
            return False
        return (self.headers.get("X-Forwarded-Proto") or "").split(",", 1)[0].strip().lower() == "https"

    def _client_ip(self) -> str:
        """Source address for the failed-login limit (the proxy's last hop when trusted)."""
        if self._proxy_trusted():
            hops = [h.strip() for h in (self.headers.get("X-Forwarded-For") or "").split(",") if h.strip()]
            if hops:
                return hops[-1][:64]
        return self.client_address[0] if self.client_address else "?"

    def _setup_pending(self) -> bool:
        """First run: no account in the DB and no legacy AUTH_TOKEN to sign in with."""
        return not CONFIG.auth_token and not self.state.has_credentials()

    def _bearer_ok(self, given: str, creds) -> bool:
        """The account password (once an account exists), else the legacy AUTH_TOKEN."""
        if creds is None:
            return auth_mod.token_matches(auth_mod.login_secret(given), CONFIG.auth_token)
        if auth_mod.BEARERS.hit(given, creds.version):
            return True
        if auth_mod.verify_login_password(given, creds):  # SEC-06b: as sent, then trimmed
            auth_mod.BEARERS.add(given, creds.version)
            return True
        return False

    def _auth_status(self, path: str) -> int:
        """0 when the request may proceed, else 401 (not signed in), 429 (locked out) or
        SETUP_NEEDED (no account exists yet)."""
        if path in ASSETS:  # P4: public static code (the login page needs its stylesheet), never data
            return 0  # audiobind-F03: decided before the credentials read, so assets never take the lock
        clean = path.rstrip("/")
        creds = self.state.get_credentials()
        if creds is None and not CONFIG.auth_token:
            return 0 if clean in self.SETUP_EXEMPT else self.SETUP_NEEDED
        if clean in self.AUTH_EXEMPT or clean == self.HEALTH_PATH:
            return 0  # the public liveness probe: it only ever says "ok" or "stale"
        version = self._session_version(creds)
        sid = auth_mod.cookie_value(self.headers.get("Cookie"))
        if sid and auth_mod.SESSIONS.valid(sid, version):
            return 0  # the interactive session: the owner
        header = self.headers.get("Authorization") or ""
        scheme, _, given = header.partition(" ")
        # SEC-06b: passed on as sent; _bearer_ok tries it as is, then trimmed, like the sign-in form
        if path.startswith("/api/") and scheme.lower() == "bearer" and auth_mod.login_secret(given):
            ip = self._client_ip()
            parsed = auth_mod.parse_api_key(auth_mod.login_secret(given)) if creds is not None else None
            if parsed is not None:
                return self._api_key_status(path, parsed, ip)
            if creds is not None and auth_mod.BEARERS.hit(given, creds.version):
                self._warn_legacy_bearer(ip)
                return 0  # a password already proven: no PBKDF2, nothing to count
            if not auth_mod.LIMITER.attempt(ip):  # counted before verifying, cleared on success
                return 429
            if self._bearer_ok(given, creds):
                auth_mod.LIMITER.reset(ip)
                self._warn_legacy_bearer(ip)
                return 0
            logging.getLogger("audiobind").warning("wrong API credentials from %s", ip)
        return 401

    def _warn_legacy_bearer(self, ip: str) -> None:
        """P6: the account password (or the legacy AUTH_TOKEN) sent as a Bearer still works, but it is
        deprecated. One warning per client address per ten minutes, never the secret."""
        if auth_mod.LEGACY_BEARER_WARNINGS.due(ip):
            logging.getLogger("audiobind").warning(
                "deprecated: %s signed in to the API with the account password as a Bearer token. Create an "
                "API credential in Settings > Account and send that instead; the password Bearer will be "
                "removed in a later release.", ip,
            )

    def _api_key_status(self, path: str, parsed: tuple[str, str], ip: str) -> int:
        """P6: a Bearer that has the shape of an API token. The credential row is read on every request,
        so a revoke ends it at once; only the PBKDF2 of a secret already proven is remembered. 0 when it
        is valid and its scope covers this route, 401 unknown/wrong, 429 locked out, 403 wrong scope."""
        key_id, secret = parsed
        row = self.state.get_api_key(key_id)
        if row is None or not auth_mod.API_KEY_PROOFS.hit(secret, row.id):
            if not auth_mod.LIMITER.attempt(ip):
                return 429
            if row is None or not auth_mod.verify_api_key(secret, row):
                logging.getLogger("audiobind").warning("wrong API credentials from %s", ip)
                return 401
            auth_mod.LIMITER.reset(ip)
            auth_mod.API_KEY_PROOFS.add(secret, row.id)
        needed = route_scope(self.command, self.path)  # the full target: some scopes depend on the query
        if not auth_mod.scope_allows(row.scope, needed):
            self._scope_error = (
                "This credential can only read. Use a write credential, or sign in, to change anything."
                if needed == "write" and row.scope == "read"
                else "Only the signed-in owner can do this; an API credential cannot."
            )
            logging.getLogger("audiobind").warning(
                "API credential %s%s (%s) refused on %s %s: needs %s", auth_mod.API_KEY_PREFIX, row.key_id,
                row.scope, self.command, path, needed,
            )
            return self.SCOPE_REFUSED
        self.state.touch_api_key(row.key_id, time.time())
        return 0

    def _auth_refused(self, path: str) -> bool:
        code = self._auth_status(path)
        if code == 0:
            return False
        if code == 429:
            wait = auth_mod.LIMITER.retry_after(self._client_ip())
            self._send(
                429,
                b'{"error":"too many failed sign-ins - try again later"}',
                "application/json",
                {"Retry-After": str(wait)},
            )
        elif code == self.SCOPE_REFUSED:
            self._send(403, json.dumps({"error": self._scope_error}).encode(), "application/json")
        elif code == self.SETUP_NEEDED:
            if self.command == "GET" and not path.startswith(("/api/", "/cover")):
                self._send(303, b"", "text/plain", {"Location": "/setup"})
            else:
                self._send(
                    403,
                    b'{"error":"no account yet - open /setup to create one","setup":"/setup"}',
                    "application/json",
                )
        elif self.command == "GET" and not path.startswith(("/api/", "/cover")):
            # F10: the full target (path + query) rides along, so signing in returns to it
            self._send(303, b"", "text/plain", {"Location": login_location(self.path)})
        else:
            self._send(
                401,
                b'{"error":"Your session has ended. Sign in again to continue."}',
                "application/json",
                {"WWW-Authenticate": 'Bearer realm="audiobind"'},
            )
        return True

    def _form_body(self, names: tuple[str, ...]) -> tuple[dict[str, str], bool] | None:
        """({name: value}, wants_json) from a small form or JSON POST (login, setup).
        Fields that were not sent are absent from the dict, not empty."""
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > 4096:
            raise ValueError("bad length")
        raw = self._read_body(length)
        if raw is None:
            return None
        if ctype == "application/json":
            payload = json.loads(raw or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("not an object")
            return {n: str(payload[n]) for n in names if payload.get(n) is not None}, True
        form = parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=True)
        return {n: form[n][0] for n in names if n in form}, False

    def _locked_out_message(self, ip: str) -> tuple[str, int]:
        wait = auth_mod.LIMITER.retry_after(ip)
        return f"Too many failed sign-ins. Try again in {max(1, (wait + 59) // 60)} minute(s).", wait

    def _handle_login(self) -> None:
        refusal = self._origin_refusal()
        if refusal is not None:
            code, message = refusal
            self._send(code, json.dumps({"error": message}).encode(), "application/json")
            return
        try:
            form = self._form_body(("username", "password", "token", "remember", "next"))
        except (ValueError, UnicodeDecodeError):
            self._send(400, b'{"error":"bad request"}', "application/json")
            return
        if form is None:
            return
        fields, wants_json = form
        if self._setup_pending():
            self._send(303, b"", "text/plain", {"Location": "/setup"})
            return
        creds = self.state.get_credentials()
        username = fields.get("username", "").strip()
        ip = self._client_ip()
        next_path = safe_next(fields.get("next"))  # F10: never trusted as sent

        def reply(code: int, message: str, headers: dict | None = None) -> None:
            if wants_json:
                self._send(code, json.dumps({"error": message}).encode(), "application/json", headers)
            else:
                page = render_login(message, username, legacy=creds is None, next_path=next_path)
                self._send(code, page.encode(), "text/html; charset=utf-8", headers)

        if not auth_mod.LIMITER.attempt(ip):  # counted before verifying, cleared on success
            message, wait = self._locked_out_message(ip)
            reply(429, message, {"Retry-After": str(wait)})
            return
        password = fields.get("password", "")  # SEC-06b: check_login tries it as sent, then trimmed
        if creds is not None:
            # the account: both fields, one generic answer, the same work either way
            ok = auth_mod.check_login(creds, username, password)
        elif "password" in fields:
            # legacy AUTH_TOKEN, no account yet: any username, the token as the password
            ok = bool(username) and auth_mod.token_matches(auth_mod.login_secret(password), CONFIG.auth_token)
        else:
            # a pre-0.16 token-only form or script ({"token": ...}) keeps working until an account exists
            ok = auth_mod.token_matches(fields.get("token", ""), CONFIG.auth_token)
        if not ok:
            logging.getLogger("audiobind").warning("failed sign-in from %s", ip)
            reply(401, "That username or password is not right.")
            return
        auth_mod.LIMITER.reset(ip)
        version = self._session_version(creds)
        remember = fields.get("remember", "").strip().lower() in ("1", "on", "true", "yes")
        ttl = auth_mod.REMEMBER_TTL if remember else auth_mod.SESSION_TTL
        sid = auth_mod.SESSIONS.create(version, ttl=ttl)
        cookies = [auth_mod.session_cookie(sid, ttl, self._https())]
        if username and remember:  # F09: an unticked "Keep me signed in" leaves no 30-day username behind
            cookies.append(auth_mod.username_cookie(username, self._https()))
        cookie = {"Set-Cookie": cookies}
        logging.getLogger("audiobind").info("signed in from %s", ip)
        if wants_json:
            self._send(200, b'{"ok":true}', "application/json", cookie)
        else:
            self._send(303, b"", "text/plain", {**cookie, "Location": next_path})

    def _handle_setup(self) -> None:
        """First run: create THE account and sign this browser in. Refused once an account
        exists - and while AUTH_TOKEN guards the server, so nobody can claim an install
        that is still protected by its token."""
        refusal = self._origin_refusal()
        if refusal is not None:
            code, message = refusal
            self._send(code, json.dumps({"error": message}).encode(), "application/json")
            return
        try:
            form = self._form_body(("username", "password", "confirm"))
        except (ValueError, UnicodeDecodeError):
            self._send(400, b'{"error":"bad request"}', "application/json")
            return
        if form is None:
            return
        fields, wants_json = form

        def refuse_existing() -> None:
            if wants_json:
                self._send(409, b'{"error":"setup is already done - sign in instead"}', "application/json")
            else:
                self._send(303, b"", "text/plain", {"Location": "/"})

        if not self._setup_pending():
            refuse_existing()
            return
        username = fields.get("username", "").strip()
        password = fields.get("password", "")
        problem = auth_mod.username_problem(username) or auth_mod.password_problem(
            password, fields.get("confirm", "")
        )
        if problem:
            if wants_json:
                self._send(400, json.dumps({"error": problem}).encode(), "application/json")
            else:
                self._send(400, render_setup(problem, username).encode(), "text/html; charset=utf-8")
            return
        version = self.state.create_credentials(username, auth_mod.hash_password(password))
        if not version:  # another setup won the race
            refuse_existing()
            return
        cookie = {"Set-Cookie": auth_mod.session_cookie(auth_mod.SESSIONS.create(version), secure=self._https())}
        logging.getLogger("audiobind").info("account created from %s", self._client_ip())
        if wants_json:
            self._send(200, b'{"ok":true}', "application/json", cookie)
        else:
            self._send(303, b"", "text/plain", {**cookie, "Location": "/"})

    def _handle_account(self) -> None:
        """Settings > Account. Every change needs the current password (the access token
        while there is no account yet); a wrong one counts towards the sign-in lockout.
        A change bumps the credential version: this browser stays signed in, every other
        session ends."""
        payload = self._read_json()
        if payload is None:
            return
        action = str(payload.get("action", "")).lower()
        if action not in ("password", "username", "create"):
            self._send(400, b'{"error":"unknown action"}', "application/json")
            return
        ip = self._client_ip()
        creds = self.state.get_credentials()
        if (creds is None) != (action == "create"):
            message = "an account already exists" if creds else "there is no account yet - create one first"
            self._send(409, json.dumps({"error": message}).encode(), "application/json")
            return
        if not auth_mod.LIMITER.attempt(ip):  # counted before verifying, cleared on success
            message, wait = self._locked_out_message(ip)
            self._send(429, json.dumps({"error": message}).encode(), "application/json", {"Retry-After": str(wait)})
            return
        current = str(payload.get("current") or "")
        if creds is None:
            current_ok = auth_mod.token_matches(current, CONFIG.auth_token)
        else:
            current_ok = auth_mod.verify_login_password(current, creds)  # SEC-06b: as sign-in does
        if current_ok:
            auth_mod.LIMITER.reset(ip)
        if not current_ok:
            logging.getLogger("audiobind").warning("wrong current password on Settings from %s", ip)
            what = "access token" if creds is None else "current password"
            self._send(403, json.dumps({"error": f"The {what} is not right."}).encode(), "application/json")
            return
        username = str(payload.get("username") or "").strip()
        new_password = str(payload.get("new_password") or "")
        problem = ""
        if action in ("username", "create"):
            problem = auth_mod.username_problem(username)
        if not problem and action in ("password", "create"):
            problem = auth_mod.password_problem(new_password, str(payload.get("confirm") or ""))
        if problem:
            self._send(400, json.dumps({"error": problem}).encode(), "application/json")
            return
        old_version = self._session_version(creds)
        if action == "password":
            version = self.state.set_password(auth_mod.hash_password(new_password), creds.version)
        elif action == "username":
            version = self.state.set_username(username, creds.version)
        else:  # create: the single INSERT, so it cannot overwrite an account made a moment ago
            version = self.state.create_credentials(username, auth_mod.hash_password(new_password))
        if not version:
            self._send(409, b'{"error":"the account changed meanwhile - reload the page"}', "application/json")
            return
        sid = auth_mod.cookie_value(self.headers.get("Cookie"))
        keep = sid if sid and auth_mod.SESSIONS.valid(sid, old_version) else ""
        auth_mod.SESSIONS.bump(version, keep=keep)
        auth_mod.BEARERS.clear()
        logging.getLogger("audiobind").info("account: %s changed from %s", action, ip)
        current_creds = self.state.get_credentials()
        self._send(
            200,
            json.dumps({"ok": True, "username": current_creds.username if current_creds else ""}).encode(),
            "application/json",
        )

    def _handle_credentials(self, revoke: bool = False) -> None:
        """P6, Settings > Account > API credentials. Owner only (ROUTE_SCOPES: no API credential gets here).
        Creating needs the current password, like every other account change, so a hijacked session
        cannot mint a credential that outlives a password change. The plaintext token is in this one
        response and nowhere else: only a hash is stored, and it is never logged."""
        payload = self._read_json()
        if payload is None:
            return
        ip = self._client_ip()
        creds = self.state.get_credentials()
        if creds is None:
            self._send(409, b'{"error":"Create an account first: credentials are made with its password."}',
                       "application/json")
            return
        if revoke:
            key_id = str(payload.get("id") or "").strip()
            if not self.state.revoke_api_key(key_id):
                gone = b'{"error":"That credential is already gone. Reload the page."}'
                self._send(404, gone, "application/json")
                return
            auth_mod.API_KEY_PROOFS.clear()
            logging.getLogger("audiobind").info(
                "api credential %s%s revoked from %s", auth_mod.API_KEY_PREFIX, key_id, ip)
            self._send(200, b'{"ok":true}', "application/json")
            return
        if not auth_mod.LIMITER.attempt(ip):  # counted before verifying, cleared on success
            message, wait = self._locked_out_message(ip)
            self._send(429, json.dumps({"error": message}).encode(), "application/json",
                       {"Retry-After": str(wait)})
            return
        if not auth_mod.verify_login_password(str(payload.get("current") or ""), creds):
            logging.getLogger("audiobind").warning("wrong current password on Settings from %s", ip)
            wrong = b'{"error":"The current password is not right. Try it again."}'
            self._send(403, wrong, "application/json")
            return
        auth_mod.LIMITER.reset(ip)
        label = str(payload.get("label") or "").strip()
        scope = str(payload.get("scope") or "")
        problem = auth_mod.label_problem(label)
        if not problem and scope not in auth_mod.API_SCOPES:
            problem = "Pick a scope: read or write."
        if problem:
            self._send(400, json.dumps({"error": problem}).encode(), "application/json")
            return
        token, key_id, hashed = auth_mod.new_api_key()
        key = self.state.create_api_key(key_id, label, scope, hashed, limit=auth_mod.API_KEY_LIMIT)
        if key is None:
            message = (f"You already have {auth_mod.API_KEY_LIMIT} credentials. "
                       "Revoke one you no longer use first.")
            self._send(409, json.dumps({"error": message}).encode(), "application/json")
            return
        logging.getLogger("audiobind").info(
            "api credential %s%s created (%s, %s) from %s", auth_mod.API_KEY_PREFIX, key_id, scope, label, ip
        )
        shown = {"id": key.key_id, "label": key.label, "scope": key.scope}
        body = {"ok": True, "token": token, "credential": shown}
        self._send(200, json.dumps(body).encode(), "application/json", {"Cache-Control": "no-store"})

    def _handle_logout(self) -> None:
        """POST only, through the same origin check as every other POST (a cross-site GET or
        form cannot sign anyone out)."""
        refusal = self._origin_refusal()
        if refusal is not None:
            code, message = refusal
            self._send(code, json.dumps({"error": message}).encode(), "application/json")
            return
        sid = auth_mod.cookie_value(self.headers.get("Cookie"))
        if sid:
            auth_mod.SESSIONS.revoke(sid)
        target = "/setup" if self._setup_pending() else "/login"
        self._send(303, b"", "text/plain", {"Set-Cookie": auth_mod.expired_cookie(self._https()), "Location": target})

    def do_GET(self):  # noqa: N802
        if self._host_refused():
            return
        path, _, query = self.path.partition("?")
        if self._auth_refused(path):
            return
        params = {k: v[0] for k, v in parse_qs(query, keep_blank_values=True).items()}
        status = params.get("status", "")
        if path.rstrip("/") == "/login":
            if self._setup_pending():
                self._send(303, b"", "text/plain", {"Location": "/setup"})
            else:
                page = render_login(
                    legacy=not self.state.has_credentials(),
                    remembered=auth_mod.remembered_username(self.headers.get("Cookie")),
                    next_path=params.get("next", ""),
                )
                self._send(200, page.encode(), "text/html; charset=utf-8")
            return
        if path.rstrip("/") == "/setup":
            # once there is an account - or a legacy AUTH_TOKEN - setup is over (or skipped)
            if self._setup_pending():
                self._send(200, render_setup().encode(), "text/html; charset=utf-8")
            else:
                self._send(303, b"", "text/plain", {"Location": "/"})
            return
        if self._refuse_get_on_post_only(path):
            return
        if path.startswith(ASSET_PREFIX):
            self._send_asset(path)
            return
        # 2026-12-26-web-1: the path _auth_status exempted (trailing slashes stripped), never the raw one
        if path.rstrip("/") in ("/favicon.svg", "/icon.svg"):
            icon = ICON_PATH
            if icon.exists():
                self._send(200, icon.read_bytes(), "image/svg+xml")
            else:
                self._send(404, b"no icon", "text/plain")
            return
        if path.startswith("/cover"):
            self._send_cover(params.get("asin", ""), params.get("path", ""), params.get("w", ""))
            return
        if path.rstrip("/") == DETAIL_ROUTE:
            unit = self.state.get(params.get("path", ""))
            if unit is None:
                gone = {"error": "That book is no longer here - it may have been deleted in another tab. "
                                 "Reload the page."}
                self._send(404, json.dumps(gone).encode(), "application/json")
                return
            self._send(200, render_detail(self.state, unit).encode(), "text/html; charset=utf-8",
                       {"Cache-Control": "no-store"})
            return
        if path.startswith("/api/units"):
            if "path" in params:  # F03: one book, for a manual action's outcome poll - not the whole library
                one = self.state.get(params["path"])
                units = [one] if one is not None else []
            else:
                units = self.state.all(status or None, blobs=False)  # the listing: no detail/alternates
            payload = [
                {
                    "path": u.path,
                    "title": u.title,
                    "author": u.author,
                    "status": u.status,
                    "confidence": u.confidence,
                    "asin": u.asin,
                    "hours": u.hours,
                    "files": u.files,
                    "note": u.note,
                    "output": u.output,
                    "src_mb": u.src_mb,
                    "out_mb": u.out_mb,
                    "chapters": u.chapters,
                    # "library" or "ingest" (additive, 0.16.0)
                    "source": u.source or key_source(u.path),
                }
                for u in units
            ]
            self._send(
                200, json.dumps({"count": len(payload), "units": payload}).encode(), "application/json"
            )
            return
        if path.startswith("/api/state"):
            self._send(200, json.dumps(snapshot(self.state)).encode(), "application/json")
            return
        if path.rstrip("/") == DELETE_PREFLIGHT_ROUTE:
            try:
                found = delete_preflight(self.state, params.get("path", ""))
            except Exception:  # noqa: BLE001 - a warning that cannot be built leaves Delete disabled
                logging.getLogger("audiobind").debug("delete preflight failed", exc_info=True)
                failed = {"ok": False, "error": DELETE_UNCHECKED}
                self._send(500, json.dumps(failed).encode(), "application/json")
                return
            if found is None:
                gone = {"ok": False, "error": "That book is no longer here - it may have been deleted "
                                              "in another tab. Reload the page."}
                self._send(404, json.dumps(gone).encode(), "application/json")
                return
            self._send(200, json.dumps(found).encode(), "application/json", {"Cache-Control": "no-store"})
            return
        if path.startswith("/api/series"):
            shelf = _series_shelf(self.state)
            payload = {
                "missing_total": shelf["missing_total"],
                "refreshing": series_mod.REFRESHER.busy,
                "series": [series_mod.public(v) for v in shelf["series"]],
            }
            self._send(200, json.dumps(payload).encode(), "application/json")
            return
        if path.rstrip("/") == "/api/wishlist":
            rows = [discover_mod.public_row(r) for r in self.state.wishlist_all()]
            self._send(200, json.dumps({"count": len(rows), "items": rows}).encode(), "application/json")
            return
        if path.rstrip("/") == "/api/watcher":
            status = watcher_mod.WATCHER.status(self.state)
            body = {**status, "session_card": session_card(self.state, status),
                    "cycle_message": _watcher_cycle_message(status["last_cycle"])}
            self._send(200, json.dumps(body).encode(), "application/json", {"Cache-Control": "no-store"})
            return
        if path.rstrip("/") == INDEX_STATUS_ROUTE:
            set_effective(self.state)
            status = catalog_index.status()
            body = json.dumps({**status, "line": _index_status_text(status)}).encode()
            self._send(200, body, "application/json")
            return
        if path.rstrip("/") == REBUILD_AUDIT_ROUTE:
            body = json.dumps(rebuildaudit.report(self.state)).encode()
            self._send(200, body, "application/json", {"Cache-Control": "no-store"})
            return
        if path.rstrip("/") == DISCOVER_JOB_ROUTE:
            self._discover_job(params)
            return
        if path.rstrip("/") == DISCOVER_BOOK_ROUTE:
            self._discover_book(params)
            return
        if path.rstrip("/") == "/api/discover/search":
            self._discover_search(params)
            return
        if path.rstrip("/") in ("/discover", "/discover/search"):
            page = render_discover(self.state, "search", params.get("title", ""), params.get("author", ""),
                                   genre=params.get("genre", ""), narrator=params.get("narrator", ""))
            self._send(200, page.encode(), "text/html; charset=utf-8")
            return
        if path.rstrip("/") in ("/wishlist", "/discover/wishlist"):
            # without the watcher there is no wishlist surface: say why and where to finish, never a silent
            # Library page (2026-12-25-ux-9)
            if not watcher_mod.configured():
                self._send(200, render_wishlist_unavailable(self.state).encode(), "text/html; charset=utf-8")
                return
            self._send(200, render_discover(self.state, "wishlist").encode(), "text/html; charset=utf-8")
            return
        if path.rstrip("/") == "/discover/for-you":
            self._send(200, render_discover(self.state, "search").encode(), "text/html; charset=utf-8")
            return
        if path.rstrip("/") == "/api/discover/recommendations":
            # the stored result only: a GET never queries the catalog
            self._send(200, json.dumps(discover_mod.recommendations(self.state)).encode(), "application/json")
            return
        if path in ("/series", "/series/"):
            self._send(200, render_series(self.state).encode(), "text/html; charset=utf-8")
            return
        if path.startswith("/healthz"):
            set_effective(self.state)
            eff_interval = effective_val("scan_interval_min")
            healthy = self.state.heartbeat_age() < eff_interval * 60 * 2.5 + 300
            self._send(200 if healthy else 503, b"ok" if healthy else b"stale", "text/plain")
            return
        if path.rstrip("/") == wizard_mod.PATH:
            page = render_wizard(self.state, params.get("step"), self._request_host(),
                                 params.get("filled", ""), params.get("site", ""))
            self._send(200, page.encode(), "text/html; charset=utf-8")
            return
        if path.rstrip("/") == SETTINGS_PANEL_ROUTE:
            fragment = render_settings_panel(self.state, params.get("tab", ""))
            if fragment is None:
                missing = {"error": "There is no such settings section. Reload the page and pick a tab."}
                self._send(404, json.dumps(missing).encode(), "application/json")
                return
            self._send(200, fragment.encode(), "text/html; charset=utf-8", {"Cache-Control": "no-store"})
            return
        if path == "/settings" or path.startswith("/settings"):
            body = render_settings(self.state, params.get("tab", ""))
            self._send(200, body.encode(), "text/html; charset=utf-8")
            return
        if path.rstrip("/") == "/api" or path.startswith("/api/"):
            # an API client asked for something that does not exist: JSON, never the page shell
            self._send(404, b'{"error":"That is not here any more. Reload the page."}', "application/json")
            return
        if path.rstrip("/") in self.SETUP_EXEMPT:
            # 2026-12-26-web-1: a path let through without sign-in that no handler above answered is a
            # 404 - never the library page, which carries titles, authors, paths and counts
            self._send(404, b"not found", "text/plain")
            return
        body = render(self.state, status, params.get("q", ""), params.get("view", ""), params.get("book", ""),
                      _page_number(params.get("page")), params.get("series", ""), params.get("source", ""))
        self._send(200, body.encode(), "text/html; charset=utf-8")

    def _refuse_get_on_post_only(self, path: str) -> bool:
        """A GET on a POST_ONLY_ROUTES path answers 405 + Allow: POST; True when it did."""
        message = POST_ONLY_ROUTES.get(path.rstrip("/"))
        if message is None:
            return False
        self._send(405, json.dumps({"error": message}).encode(), "application/json", {"Allow": "POST"})
        return True

    def _discover_job(self, params: dict) -> None:
        """GET /api/discover/job: ``?title=&author=&narrator=`` starts the search (or joins the identical one
        already running) and answers its state; ``?genre=<slug>`` does the same for a category (an unknown
        slug is a 400); ``?id=`` answers a job already started. JSON: {id, state, title, author, narrator,
        genre, count, html};
        html is the finished results panel, built here so the page needs no second renderer. state is
        running | done | error | timeout; ``retry=1`` starts the search again."""
        jobs = discover_mod.JOBS
        job_id = params.get("id", "")
        if job_id:
            job = jobs.get(job_id)
            if job is None:
                self._send(404, json.dumps({"state": "gone", "error": "That search is no longer here - "
                                            "reload the page and search again."}).encode(), "application/json")
                return
        elif params.get("genre", ""):
            genre = discover_mod.genre_key(params.get("genre", ""))
            if not genre:
                known = ", ".join(g["key"] for g in discover_mod.GENRES)
                self._send(400, json.dumps({"state": "error", "error": f"That category is not known. Use one "
                                            f"of: {known}."}).encode(), "application/json")
                return
            job = jobs.start(self.state, "", "", fresh=params.get("retry", "") == "1", genre=genre)
        else:
            title, author = discover_mod.query_text(params.get("title", "")), discover_mod.query_text(
                params.get("author", ""))
            narrator = discover_mod.query_text(params.get("narrator", ""))
            if not title and not author and not narrator:
                self._send(400, json.dumps({"state": "error", "error": "Type a title, an author or a "
                                            "narrator, then press Search."}).encode(), "application/json")
                return
            job = jobs.start(self.state, title, author, fresh=params.get("retry", "") == "1",
                             narrator=narrator)
        snap = jobs.snapshot(job)
        result = snap.pop("result")
        if result is not None:
            snap["count"] = len(result["results"])
            snap["html"] = _discover_results(result)
            snap["error"] = result.get("error", "")
        self._send(200, json.dumps(snap).encode(), "application/json", {"Cache-Control": "no-store"})

    def _discover_search(self, params: dict) -> None:
        """GET /api/discover/search?title=&author=&narrator=: the search's result as one JSON answer {ok,
        error, title, author, narrator, results, count}. F11: it runs as a job in discover_mod.JOBS (joining
        an identical one already running), so it is bounded by the same workers and pending cap as the page;
        this request only waits for it. 502 the catalog failed, 503 the pool is full, 504 the job outran
        JOB_TIMEOUT_SECONDS."""
        title, author = discover_mod.query_text(params.get("title", "")), discover_mod.query_text(
            params.get("author", ""))
        narrator = discover_mod.query_text(params.get("narrator", ""))
        if not title and not author and not narrator:
            # no message here: "error" is empty as in any ok answer (dict(), so test_error_remedies'
            # scan of "error" literals does not read it as a dead-end message)
            empty = dict(ok=True, error="", title="", author="", narrator="", results=[], count=0)
            self._send(200, json.dumps(empty).encode(), "application/json")  # asks the catalog nothing
            return
        jobs = discover_mod.JOBS
        job = jobs.start(self.state, title, author, narrator=narrator)
        result = jobs.wait(job)
        code = 200
        if result is None:
            code = 504
            result = {"ok": False, "title": title, "author": author, "narrator": narrator, "results": [],
                      "error": "The Audible catalog is taking too long - try again in a minute."}
        elif not result["ok"]:
            code = 503 if result.get("error", "") == discover_mod.SEARCH_BUSY else 502
        payload = {**result, "count": len(result["results"])}
        self._send(code, json.dumps(payload).encode(), "application/json")

    def _discover_book(self, params: dict) -> None:
        """GET /api/discover/book?asin=: {asin, html}, html being the finished book window for a book a
        Discover page already showed (read from ``catalog_seen``; the catalog is not asked). An ASIN this
        server has not seen is a 404 with a message the page shows in the window."""
        asin = (params.get("asin", "") or "").strip().upper()
        panel = render_discover_book(self.state, asin, params.get("origin", "search"))
        if panel is None:
            gone = {"error": "That book is not in what Discover has shown here, so there is nothing to read "
                             "about it. Search for it again, then open it."}
            self._send(404, json.dumps(gone).encode(), "application/json", {"Cache-Control": "no-store"})
            return
        self._send(200, json.dumps({"asin": asin, "html": panel}).encode(), "application/json",
                   {"Cache-Control": "no-store"})

    def _send_cover(self, asin: str, rel_path: str, width_text: str = "") -> None:
        try:
            found = resolve_cover(self.state, asin=asin, rel_path=rel_path)
        except Exception:  # noqa: BLE001 - a cover that cannot be resolved is a 404, not a 500
            logging.getLogger("audiobind").debug("cover for %s could not be resolved", asin or rel_path, exc_info=True)
            found = None
        if found is None:
            # the placeholder shows; a download may be queued, so the browser must ask again next time
            self._send(404, b"no cover", "text/plain", {"Cache-Control": "no-store"})
            return
        # AB-COVER-THUMBS: a whitelisted w= serves a downscaled copy; any miss or failure sends the original
        width = covers_mod.parse_width(width_text)
        busy = False
        if width:
            try:
                thumb = covers_mod.thumb_for(found, width)
            except covers_mod.ThumbBusy:
                thumb, busy = None, True  # audiobind-F13: the original now, the thumbnail on the next visit
            except Exception:  # noqa: BLE001 - a thumbnail problem must never cost the cover itself
                logging.getLogger("audiobind").debug("thumbnail of %s failed", found, exc_info=True)
                thumb = None
            if thumb is not None:
                found = thumb
        kind = "image/png" if found.suffix.lower() == ".png" else "image/jpeg"
        cache = {"Cache-Control": "private, max-age=86400"}
        if busy:
            cache = {"Cache-Control": "no-store"}
        elif rel_path:
            # 2026-12-19-web-14: a reconversion replaces a published cover in place, under the same
            # /cover?path= URL, so the browser asks again every time; an unchanged file is a 304
            try:
                info = found.stat()
            except OSError:
                self._send(404, b"no cover", "text/plain", {"Cache-Control": "no-store"})
                return
            where = zlib.crc32(str(found).encode("utf-8", "surrogateescape"))
            cache = {"Cache-Control": "private, no-cache",
                     "ETag": f'"{where:x}-{info.st_mtime_ns:x}-{info.st_size:x}"'}
            sent = getattr(self, "headers", None)
            wanted = (sent.get("If-None-Match", "") if sent is not None else "") or ""
            tags = {tag.strip().removeprefix("W/") for tag in wanted.split(",")}
            if cache["ETag"] in tags or "*" in tags:
                self._send(304, b"", kind, cache)
                return
        try:
            with found.open("rb", buffering=0) as handle:
                body = handle.read(catalog.MAX_BODY + 1)
        except OSError:
            self._send(404, b"no cover", "text/plain")
            return
        if len(body) > catalog.MAX_BODY:
            self._send(413, b"cover too large", "text/plain")
            return
        self._send(200, body, kind, cache)

    def _handle_failed_checks(self):
        payload = self._read_json(limit=4 * 1024 * 1024)
        if payload is None:
            return
        rows = payload.get("rows")
        if (not isinstance(rows, list) or not rows or
                any(not isinstance(r, dict) or not isinstance(r.get("path"), str)
                    or not isinstance(r.get("revision"), str) for r in rows)
                or len({r["path"] for r in rows}) != len(rows)):
            self._send(400, b'{"error":"Invalid list. Refresh the Library and try again."}',
                       "application/json")
            return
        if CONTROL.scanning or CONTROL.paused or not _failed_lock.acquire(blocking=False):
            self._send(409, b'{"error":"Check the scan controls and try again when idle."}',
                       "application/json")
            return
        global _failed_progress
        results = []
        try:
            for index, item in enumerate(rows, 1):
                _failed_progress = {"current": index, "total": len(rows)}
                path = item["path"]
                try:
                    result = recheck_failed_row(self.state, path, item["revision"])
                except Exception:
                    logging.getLogger("audiobind").exception("Failed check for %s", path)
                    result = {"reason": "Check the source and log, then try again."}
                results.append({"path": path, **result})
        finally:
            _failed_progress = None
            _failed_lock.release()
        self._send(200, json.dumps({"results": results}).encode(), "application/json")

    def _handle_unit(self) -> None:
        payload = self._read_json()
        if payload is None:
            return

        rel = str(payload.get("path", ""))
        action = str(payload.get("action", "")).lower()

        if action != "delete":
            try:
                if action in ("set_asin", "set_meta", "unlock"):
                    # Even a busy book can explain a stale save. Check again under the writer.
                    check_book_revision(self.state, rel, payload)
                self._handle_unit_action(rel, action, payload)
            except BookChanged as exc:
                self._send(409, json.dumps(exc.body).encode(), "application/json")
            except WriterBusy as exc:
                self._send(409, json.dumps({"error": str(exc)}).encode(), "application/json")
            return
        if payload.get("confirm") is not True:  # 2026-12-26-web-5: "false" is truthy; only JSON true
            self._send(400, b'{"error":"confirmation required"}', "application/json")
            return
        busy = CONTROL.begin_delete(rel)
        if busy == DELETE_IN_FLIGHT:
            # AB-CLAIM-RACE-PROD: the same book's delete is already running, so this request gets
            # what it asked for. The first request still reports the real outcome.
            self._send(200, b'{"ok":true,"already":"deleting"}', "application/json")
            return
        if busy:
            self._send(409, json.dumps({"error": busy}).encode(), "application/json")
            return
        try:
            with self.state.unit_writer(rel), ExitStack() as output_claim:
                self._handle_unit_action(rel, action, payload, output_claim=output_claim)
        except WriterBusy as exc:
            self._send(409, json.dumps({"error": str(exc)}).encode(), "application/json")
        finally:
            CONTROL.end_delete(rel)

    def _handle_abs_test(self) -> None:
        """POST /api/abs/test: {"url", "token"} - blank boxes mean "test what is saved"."""
        payload = self._read_json()
        if payload is None:  # F07: already answered (400/413/408) - no second response, no outbound call
            return
        works, message = absscan.check(str(payload.get("url") or ""), str(payload.get("token") or ""))
        body = {"ok": works, "message": message}
        self._send(200 if works else 400, json.dumps(body).encode(), "application/json")

    def _split_folder(self, rel: str):
        """AB-MULTIBOOK-SPLIT: (row, folder unit) when ``rel`` is a Review / held row whose folder is one
        flat folder of 2+ audio files with no stored split; else None after sending the refusal."""
        row = self.state.get(rel)
        if row is None:
            self._send(404, b'{"error":"That book is no longer here - reload the page."}', "application/json")
            return None
        unit = None if BUCKET_SEPARATOR in rel else ingest_mod.find_any_unit(rel, self.state)
        if row.status not in ("review", "held") or unit is None or unit.multi_part or unit.key \
                or unit.n_files < 2:
            self._send(409, b'{"error":"This book is not one folder of several files waiting in Review."}',
                       "application/json")
            return None
        if self.state.get_split(unit.rel_path, unit.source) is not None:
            self._send(409, b'{"error":"This folder is already split into books - reload the page."}',
                       "application/json")
            return None
        return row, unit

    def _split_preview(self, rel: str) -> None:
        """POST /api/unit {action: split_preview}: the books the detector finds in the folder (tags and
        file names), each with its file count, length and files. Reads the source; writes nothing."""
        found = self._split_folder(rel)
        if found is None:
            return
        _row, unit = found
        def tags(path):
            return pipeline_mod.probe_tags(pipeline_mod.media_path(unit, path))

        groups = split_groups(unit.files, tags, unit)
        shown = []
        for name, files in groups or []:
            seconds = 0.0
            for path in files:
                seconds += pipeline_mod.probe(pipeline_mod.media_path(unit, path)).duration
            shown.append({"name": name, "count": len(files), "hours": round(seconds / 3600, 2),
                          "files": [os.path.basename(f) for f in files]})
        body = {"ok": True, "groups": shown, "files": [os.path.basename(f) for f in unit.files]}
        if not shown:
            body["message"] = "No clean split was found: the tags and file names do not separate the books."
        self._send(200, json.dumps(body).encode(), "application/json")

    def _split_confirm(self, rel: str, payload: dict) -> None:
        """POST /api/unit {action: split, groups: [{name, files}]}: store the owner's split and drop the
        folder's own row; the next scan emits the books. Writes no media, moves nothing."""
        found = self._split_folder(rel)
        if found is None:
            return
        _row, unit = found
        present = {os.path.basename(path) for path in unit.files}
        groups, used, slugs = [], set(), set()
        for item in payload.get("groups") if isinstance(payload.get("groups"), list) else []:
            name = " ".join(str(item.get("name", "")).split()) if isinstance(item, dict) else ""
            files = [str(f) for f in item.get("files", [])] if isinstance(item, dict) \
                and isinstance(item.get("files"), list) else []
            slug = split_slug(name)
            if not slug or slug in slugs or not files or set(files) - present or used & set(files) \
                    or len(set(files)) != len(files):
                self._send(400,
                           b'{"error":"Give each book a name and its own files, then try again."}',
                           "application/json")
                return
            slugs.add(slug)
            used |= set(files)
            groups.append({"name": name, "files": files})
        if len(groups) < 2:
            self._send(400, b'{"error":"Pick at least two books to split this folder into."}',
                       "application/json")
            return
        if CONTROL.current_unit == rel:
            self._send(409, b'{"error":"this book is encoding right now - try again once it finishes"}',
                       "application/json")
            return
        try:
            with self.state.unit_writer(rel):
                self.state.save_split(unit.rel_path, unit.source, groups, "owner")
                self.state.delete(rel)
        except WriterBusy as exc:
            self._send(409, json.dumps({"error": str(exc)}).encode(), "application/json")
            return
        logging.getLogger("audiobind").info("split %s into %d books (owner)", rel, len(groups))
        CONTROL.request_scan()  # the books appear as rows on this pass
        self._send(200, json.dumps({"ok": True, "split": len(groups), "unit": rel}).encode(),
                   "application/json")

    def _handle_unit_action(self, rel: str, action: str, payload: dict, output_claim=None) -> None:
        if action == "split_preview":
            self._split_preview(rel)
            return
        if action == "split":
            self._split_confirm(rel, payload)
            return
        if action == "describe":
            # LIBRARY-REDESIGN: the Overview tab shows what the book is about. The catalogue
            # record is already cached for any book that matched, so this is usually no request
            # at all; only a book with nothing cached reaches Audible, and only when opened.
            unit = self.state.get(rel)
            if unit is None:
                self._send(404, b'{"error":"That book is no longer here - it may have been deleted in another tab. Reload the page."}', "application/json")
                return
            asin = ""
            try:
                override = self.state.get_overrides(rel) or {}
                asin = str(override.get("asin") or "") or str(unit.asin or "")
            except Exception:  # noqa: BLE001 - no override row is not an error
                asin = str(unit.asin or "")
            if not valid_asin(asin):
                self._send(200, json.dumps({"summary": "", "paragraphs": []}).encode(), "application/json")
                return
            record = catalog.cached_book(asin)
            if record is None:
                try:
                    # P1-4: book_strict raises when the catalogue could not answer; plain book()
                    # folds an outage into {} and so cannot tell "down" from "no description"
                    record = catalog.book_strict(asin)
                except Exception:  # noqa: BLE001 - an outage is "unavailable", never a 500 and never "empty"
                    logging.getLogger("audiobind").debug("description lookup failed for %s", asin, exc_info=True)
                    body = {"unavailable": True, "error": "The description could not be fetched just now. Press Retry."}
                    self._send(503, json.dumps(body).encode(), "application/json")
                    return
            record = record or {}
            raw = str(record.get("description") or "")
            paragraphs = [
                catalog.re_strip(chunk).strip()
                for chunk in re.split(r"</(?:p|div)\s*>|<br\s*/?>", raw, flags=re.IGNORECASE)
            ]
            summary = catalog.re_strip(
                str(record.get("summary") or record.get("merchandising_summary") or "")
            )
            description = " ".join(chunk for chunk in paragraphs if chunk).strip()
            # Audible is inconsistent about which field carries the blurb: sometimes the summary
            # holds the whole description and the description holds one line, and sometimes the
            # reverse. The longer text is the body; the shorter one is a lede only if it is short.
            if len(description) >= len(summary):
                blocks = [
                    block
                    for chunk in [c for c in paragraphs if c]
                    for block in _split_long_paragraph(chunk)
                ]
                short = summary
            else:
                blocks = _split_long_paragraph(summary) if summary else []
                short = description
            lede = short if (short and len(short) <= 220) else ""
            blocks = _dedupe_paragraphs(blocks, lede)
            body = {"summary": lede, "paragraphs": blocks}
            self._send(200, json.dumps(body).encode(), "application/json")
            return
        if action == "redownload":
            # P3-replace: ask the tracker for a fresh copy of this book. ONE request, nothing client-driven
            # after it: the durable wishlist row is written first (carrying ``replaces`` = this book's key),
            # and no file or row of the book is touched at all. The copy you have stays exactly where it is
            # until a fresh copy has converted and you confirm the swap ("Replace and convert" on the new
            # copy's row, which backs the old file up as .bak- beside it and swaps only once the new encode
            # is verified). Closing the tab changes nothing: the job is in the table and the watcher owns it.
            state = self.state
            if state is None:
                self._send(500, b'{"error":"Audiobind is still starting up. Wait a moment, then reload the page."}', "application/json")
                return
            # 2026-12-17-ux-8: without a configured watcher nothing would ever fetch the copy, and the
            # Wishlist where the job is managed is not shown, so the request is refused, not queued.
            if not watcher_mod.configured():
                self._send(
                    409,
                    json.dumps({
                        "error": "Re-download asks your tracker for a fresh copy, but downloading is not "
                                 "set up, so nothing was queued. Set it up in Settings > Watcher, then "
                                 "try again. Your current copy is untouched.",
                        "settings": "/settings?tab=watcher",
                    }).encode(),
                    "application/json",
                )
                return
            # An older client deleted the book first and then called this, so the row can be gone: the
            # ASIN and title travel with the request for exactly that reason.
            unit = state.get(rel)
            asin = ""
            if unit is not None:
                try:
                    asin = str((state.get_overrides(rel) or {}).get("asin") or "")
                except Exception:  # noqa: BLE001 - no override row is not an error
                    asin = ""
                asin = asin or str(unit.asin or "")
            asin = (asin or str(payload.get("asin") or "")).strip().upper()
            if unit is None and not valid_asin(asin):
                self._send(404, b'{"error":"That book is no longer here - it may have been deleted in another tab. Reload the page."}', "application/json")
                return
            if not valid_asin(asin):
                self._send(
                    409,
                    json.dumps({
                        "error": "This book has no ASIN yet, so there is nothing to search for. "
                                 "Match it or paste the edition's ASIN, then re-download."
                    }).encode(),
                    "application/json",
                )
                return
            # P1-7: the transition and its readback are one transaction (state.wishlist_redownload),
            # and "queued" is said only for a row confirmed pending - never for the stale copy read
            # before a concurrent removal or change. P3-replace: a new row is inserted WITH its link, and
            # an existing row gets the link in the same transaction as its queue transition.
            replaces = rel if unit is not None else ""
            added = False
            if state.wishlist_get(asin) is None:
                item, error = discover_mod.wishlist_item(state, {
                    "asin": asin,
                    "title": str(payload.get("title") or (unit.title if unit else rel) or rel),
                    "authors": [unit.author] if (unit and unit.author) else [],
                    "hours": (unit.hours if unit else 0) or 0,
                    "origin": "redownload",
                })
                if item is None:
                    message = error or "could not queue the re-download"
                    self._send(400, json.dumps({"error": message}).encode(), "application/json")
                    return
                item["replaces"] = replaces
                added = state.wishlist_add(item)
            outcome, row = state.wishlist_redownload(asin, replaces=replaces)
            if outcome == "removed":
                self._send(
                    409,
                    json.dumps({"error": "This book was removed from the wishlist while the re-download was "
                                         "being queued, so nothing was queued. Your current copy is "
                                         "untouched. Add it again from Discover if you still "
                                         "want it."}).encode(),
                    "application/json",
                )
                return
            if outcome == "conflict":
                now_status = str((row or {}).get("status") or "changed")
                self._send(
                    409,
                    json.dumps({"error": f"The wishlist entry for this book changed at the same moment "
                                         f"(it is now {now_status}), so it was not queued. Your current "
                                         "copy is untouched. Check the Wishlist, then try again."}).encode(),
                    "application/json",
                )
                return
            if outcome == "pending":
                said = "queued for a fresh download" if added else "already waiting for the watcher"
            else:  # requeued / retried
                said = "queued again for a fresh download"
            logging.getLogger("audiobind").info("re-download queued: %s (%s), original kept", rel, asin)
            self._send(
                200,
                json.dumps({
                    "ok": True,
                    "asin": asin,
                    "replaces": replaces,
                    "original_kept": True,
                    "wishlist_status": (row or {}).get("status") or "wanted",
                    "message": f"{said}. The watcher searches the tracker on its next cycle; "
                               "your current copy stays until you confirm the swap.",
                }).encode(),
                "application/json",
            )
            return
        if action == "set_meta":
            # 2026-12-26-web-4: the save replaces every stored correction and unlocks each one
            # it no longer carries, so a missing, non-object or unknown-only 'fields' is refused
            # here rather than read as "clear everything"
            clean, problem = overrides_mod.parse_submission(payload.get("fields"))
            if clean is None:
                self._send(400, json.dumps({"error": problem}).encode(), "application/json")
                return
            # a human edit locks the field; a box emptied by hand hands it back to the catalog.
            # 2026-12-19-web-5: one transaction under the book's writer claim, so an overlapping
            # save cannot unlock this one's new correction and a deleted book is not re-created
            try:
                with self.state.unit_writer(rel):
                    check_book_revision(self.state, rel, payload)
                    now_locked = self.state.save_overrides(rel, clean, overrides_mod.custom_fields(clean))
                    revision = current_book_revision(self.state, rel) if "revision" in payload else None
            except WriterBusy as exc:
                self._send(409, json.dumps({"error": str(exc)}).encode(), "application/json")
                return
            if now_locked is None:
                self._send(404, b'{"error":"That book is no longer here - it may have been deleted in another tab. Reload the page."}', "application/json")
                return
            locked = sorted(now_locked)
            logging.getLogger("audiobind").info(
                "metadata overrides saved for %s: %s (locked: %s)",
                rel,
                sorted(clean) or "none",
                locked or "none",
            )
            self._send(
                200,
                json.dumps(
                    {
                        "ok": True,
                        "unit": rel,
                        "custom": sorted(overrides_mod.custom_fields(clean)),
                        **({"revision": revision} if revision else {}),
                        "locked": locked,
                        "overrides": overrides_mod.describe(clean),
                    }
                ).encode(),
                "application/json",
            )
            return

        if action == "unlock":
            field = str(payload.get("field", ""))
            if field not in LOCKABLE_FIELDS:
                self._send(400, b'{"error":"that field cannot be locked"}', "application/json")
                return
            if self.state.get(rel) is None:
                self._send(404, b'{"error":"That book is no longer here - it may have been deleted in another tab. Reload the page."}', "application/json")
                return
            try:
                with self.state.unit_writer(rel):
                    check_book_revision(self.state, rel, payload)
                    unlocked = self.state.unlock_field(rel, field)
                    revision = current_book_revision(self.state, rel) if "revision" in payload else None
                    locked = sorted(self.state.locked_fields(rel))
            except WriterBusy as exc:
                self._send(409, json.dumps({"error": str(exc)}).encode(), "application/json")
                return
            if not unlocked:
                self._send(409, b'{"error":"that field is not locked"}', "application/json")
                return
            logging.getLogger("audiobind").info("unlocked %s for %s", field, rel)
            self._send(
                200,
                json.dumps({"ok": True, "unit": rel, "field": field, "locked": locked,
                            **({"revision": revision} if revision else {})}).encode(),
                "application/json",
            )
            return

        if action == "dismiss_publication_quarantine":
            message = "Dismissing the quarantine leaves published files, backups and staged files on disk."
            if payload.get("confirm") is not True:
                self._send(409, json.dumps({"error": message, "confirmation_required": True}).encode(),
                           "application/json")
                return
            try:
                with self.state.unit_writer(rel), self.state.publication_lock(blocking=False):
                    released = self.state.dismiss_publication_quarantine(rel)
            except WriterBusy as exc:
                self._send(409, json.dumps({"error": str(exc)}).encode(), "application/json")
                return
            result = {"ok": True, "message": message} if released else {"error": "Nothing is quarantined for this book. Reload the book to see its current state."}
            self._send(200 if released else 404, json.dumps(result).encode(), "application/json")
            return

        if action == "delete":
            # an ingest row's files are a torrent that is still seeding under a read-only mount:
            # only Audiobind's converted copy goes, the source block below never runs for it, and
            # the key is dismissed so the next scan does not convert the torrent all over again
            unit_state = self.state.get(rel)
            if unit_state is None:
                # AB-CLAIM-RACE-PROD: a delete of a book that is not here is already done
                self._send(200, b'{"ok":true,"already":"gone"}', "application/json")
                return
            ingest_row = ingest_mod.is_ingest(rel) or unit_state.source == SOURCE_INGEST

            lib_root = Path(CONFIG.library_root).resolve()
            src_path: Path | None = None
            targets: list[Path] = []
            kinds: dict[Path, str] = {}
            raw_targets: list[Path] = []
            if not ingest_row:
                # Path traversal guard: resolve source inside LIBRARY_ROOT
                src_path = (lib_root / split_unit_key(rel)[0]).resolve()
                try:
                    src_path.relative_to(lib_root)
                except ValueError:
                    self._send(400, b'{"error":"source path escapes library root"}', "application/json")
                    return

                ownership = source_ownership_for(unit_state)
                if ownership.get("blocked"):
                    self._send(409, json.dumps({
                        "error": ownership["blocked"] + ". Re-check the book before deleting.",
                    }).encode(), "application/json")
                    return
                if not ownership.get("targets"):
                    # a row audited before the inventory was recorded: the owner is deleting what
                    # the dialog just showed them, so take the folder's current contents as the target
                    current = current_source_ownership(unit_state, lib_root)
                    if current.get("blocked"):
                        self._send(409, json.dumps({"error": current["blocked"]}).encode(),
                                   "application/json")
                        return
                    ownership = current
                for name in ownership.get("targets", []):
                    raw = lib_root / name
                    try:
                        target = pipeline_mod.source_target(lib_root, raw)
                    except pipeline_mod.SourceContainmentError:
                        self._send(400, SOURCE_OUTSIDE, "application/json")
                        return
                    target, kind = plan_target(target)
                    if removal_unsafe(target, lib_root, kind):
                        self._send(409, SOURCE_CHANGED, "application/json")
                        return
                    raw_targets.append(raw)
                    targets.append(target)
                    kinds[target] = kind

            # Path traversal guard: resolve output inside OUTPUT_ROOT
            out_root = Path(CONFIG.output_root).resolve()

            def plan_output(row, again=False):
                """(not_ours, out_trash, out_shared, wrote, output name) for ``row``; None once a
                refusal was sent. ``again``: the re-read under the lock - a path that passed the
                first time changed."""
                out_trash = None
                out_name = ""
                # only a folder Audiobind wrote is ever removed: a "ready" (already published) row
                # points at a book that was there before, and must not take it with it
                not_ours = bool(row.output) and not audiobind_wrote_output(row)
                if row.output and not not_ours:
                    out_path = Path(row.output).resolve()
                    try:
                        out_path.relative_to(out_root)
                    except ValueError:
                        if again:
                            self._send(409, b'{"error":"the published folder changed on disk (it is no longer '
                                       b'inside the output folder). Its removal was stopped and the book was '
                                       b'kept. Scan again, then retry.","source_removed":false}',
                                       "application/json")
                        else:
                            self._send(400, b'{"error":"output path escapes output root"}', "application/json")
                        return None
                    out_parent = out_path.parent
                    out_name = out_path.name
                    if out_parent != out_root:
                        out_trash = out_parent
                # never take a published book that another row also points at
                out_shared = output_sharers(self.state, rel, out_trash) if out_trash is not None else 0
                # None means the row has no recorded identities for its published files.
                return not_ours, out_trash, out_shared, pipeline_mod.wrote_files(row), out_name

            if plan_output(unit_state) is None:
                return

            # HARD DELETE: the published output is removed permanently and the book is
            # forgotten. The source folder is removed too when the library mount allows
            # writes; on a read-only library (the documented, recommended setup) the
            # source stays on disk and the book reappears on the next scan until the
            # operator removes the folder from the share. The path guards above are the
            # only thing between this call and the filesystem, so they must stay strict.
            log = logging.getLogger("audiobind")
            journal = delete_journal(self.state)  # WEBAPI-02c: where each move aside is recorded first

            def send_stranded(stranded: list[Path], **extra) -> None:
                # 2026-12-28-web-3: a path that could not be put back is still under its hidden
                # name: stop here - the row and the journal entry stay (the startup recovery
                # retries), and the answer names each path instead of saying it stayed put
                def shown(trash: Path) -> str:
                    for root in (lib_root, out_root):
                        if trash.is_relative_to(root):
                            return trash.relative_to(root).as_posix()
                    return trash.name
                names = [shown(trash) for trash in stranded]
                log.error("HARD DELETE %s; stopped, could not put back: %s", rel,
                          ", ".join(map(str, stranded)))
                self._send(500, json.dumps({
                    "ok": False,
                    "error": "the delete was stopped: Audiobind could not put back "
                    f"{len(names)} item(s) it had moved aside, still under a hidden name: "
                    f"{', '.join(names)}. The book was kept; restart Audiobind to put them back "
                    "(details are in the Audiobind log).",
                    "stranded_paths": names,
                    "source_removed": False,
                    **extra,
                }).encode(), "application/json")

            def restore_failed(*staged: dict[Path, Path], **extra) -> bool:
                """Put each staged set back; True (and the answer sent) when any path could not go."""
                stranded = [trash for moved in staged for trash in put_back(moved, journal)]
                if stranded:
                    send_stranded(stranded, **extra)
                return bool(stranded)

            # The book and output-folder claims span the purge and state write. The
            # publication lock protects revalidation and staging against journal recovery.
            # C2: what the source is, so neither the reasons below nor the page call a loose file a folder
            source_kind = _delete_source_kind(targets, src_path)
            source_trash: dict[Path, Path] = {}
            output_trash: dict[Path, Path] = {}
            source_staged = {}
            output_staged = {}
            source_removed = False
            source_kept_reason = ""
            output_removed = "absent"
            output_kept_reason = ""
            output_removed_files = None
            output_left = {}
            # C2: Audiobind's own files went, others in that folder were left (a short reason)
            output_other_files_left = ""
            with self.state.publication_lock(blocking=False):
                pipeline_mod._recover_publications(self.state)
                reason = self.state.publication_quarantine(rel)
                if reason:
                    reason += " Use Dismiss publication quarantine on this book's Files tab."
                    self._send(409, json.dumps({"error": reason}).encode(), "application/json")
                    return
                claim = conversion_claim(rel)
                if claim:
                    log.info("HARD DELETE %s; stopped before removing anything: %s", rel, claim)
                    self._send(409, json.dumps({"error": claim, "source_partial": False}).encode(),
                               "application/json")
                    return
                # Publication recovery may have re-pointed the row since the initial read.
                unit_state = self.state.get(rel)
                if unit_state is None:
                    self._send(200, b'{"ok":true,"already":"gone"}', "application/json")  # AB-CLAIM-RACE-PROD
                    return
                # 2026-12-19-web-3: the dialog's confirmation is about the revision its warning was
                # built from. A book replaced, re-converted or changed on disk since then is a book
                # nobody reviewed: refuse, and the dialog asks again with the current warning.
                shown = payload.get("revision")
                days = effective_val("trash_retention_days")
                if shown is not None and shown != delete_revision(unit_state, days):
                    log.info("HARD DELETE %s; stopped before removing anything: changed since the "
                             "confirmation was shown", rel)
                    self._send(409, json.dumps({"error": DELETE_REVISION_CHANGED, "revision_changed": True,
                                                "source_partial": False}).encode(), "application/json")
                    return
                planned = plan_output(unit_state, again=True)
                if planned is None:
                    return
                not_ours, out_trash, out_shared, out_wrote, out_name = planned
                if out_trash is not None:
                    if pipeline_mod.publication_folder_quarantined(self.state, out_trash):
                        error = quarantined_folder_refusal(self.state, out_trash)
                        self._send(409, json.dumps({"error": error}).encode(), "application/json")
                        return
                    output_claim.enter_context(self.state.output_writer(out_trash))

                if not ingest_row:
                    recorded = source_ownership_for(unit_state)
                    if recorded.get("targets"):
                        if ownership != recorded:
                            self._send(409, SOURCE_CHANGED, "application/json")
                            return
                    else:
                        # nothing recorded: re-take the inventory under the lock, so a file that
                        # arrived between the dialog and the confirm is part of what gets verified
                        fresh = current_source_ownership(unit_state, lib_root)
                        if not fresh:
                            if src_path is not None and src_path.exists():
                                self._send(409, SOURCE_UNCHECKED, "application/json")
                                return
                            ownership = {}  # nothing on disk: the output is all that can go
                        else:
                            if fresh.get("blocked"):
                                self._send(409, json.dumps({"error": fresh["blocked"]}).encode(),
                                           "application/json")
                                return
                            ownership = fresh

                legacy_entries = {}
                if out_wrote is None and out_trash is not None and not out_shared and out_trash.exists():
                    present = pipeline_mod.folder_files(out_trash)
                    names = sorted(pipeline_mod.legacy_owned(present, out_name))
                    for name in names:
                        candidate = out_trash / name
                        if not candidate.is_symlink() and candidate.is_file():
                            identity = pipeline_mod.file_identity(candidate)
                            if identity is not None:
                                legacy_entries[candidate.relative_to(out_root).as_posix()] = identity
                    # Keep nanosecond identities intact across the browser's JSON round trip.
                    snapshot = json.dumps(legacy_entries, sort_keys=True)
                    choice = payload.get("legacy_output")
                    if legacy_entries and choice != "keep" and choice != snapshot:
                        self._send(409, json.dumps({
                            "error": "Audiobind could not verify these output files. "
                                     "Confirm their removal separately.",
                            "legacy_output_paths": list(legacy_entries),
                            "legacy_output_snapshot": snapshot,
                        }).encode(), "application/json")
                        return
                    if choice == "keep":
                        legacy_entries = {}

                if targets:
                    changed = ""
                    for target in targets:
                        changed = removal_unsafe(target, Path(CONFIG.library_root).resolve(), kinds[target])
                        if not changed and Path(CONFIG.library_root).resolve() != lib_root:
                            changed = "the library folder was re-pointed"
                        if changed:
                            changed = f"{target.name}: {changed}"
                            break
                    if changed:
                        log.error("HARD DELETE %s; stopped, the path changed on disk: %s", rel, changed)
                        self._send(
                            409,
                            json.dumps(
                                {
                                    "error": "the book's folder changed on disk while it was being deleted "
                                    f"({changed}). Stopped - nothing was removed and the book was kept. "
                                    "Scan again, then retry.",
                                    "source_partial": False,
                                }
                            ).encode(),
                            "application/json",
                        )
                        return
                    try:
                        current = pipeline_mod.source_entries(lib_root, raw_targets)
                        if [pipeline_mod.source_target(lib_root, raw) for raw in raw_targets] != targets:
                            current = None
                    except pipeline_mod.SourceContainmentError:
                        self._send(409, b'{"error":"The source changed on disk during deletion, so nothing was deleted. '
                                   b'escapes the library root."}', "application/json")
                        return
                    except (OSError, ValueError, RuntimeError):
                        current = None
                    if current != ownership.get("entries"):
                        self._send(409, SOURCE_CHANGED, "application/json")
                        return
                    irregular = [lib_root / name for name, identity in current.items()
                                 if isinstance(identity, dict) and identity["kind"] == "irregular"]
                    if irregular:
                        protected = set(irregular)
                        for path in irregular:
                            protected.update(path.parents)
                        # Stage the largest safe subtrees. Their parents stay beside the irregular entries.
                        candidates = (lib_root / name for name in current)
                        targets = [path for path in candidates
                                   if path not in protected and path.parent in protected]
                        names = ", ".join(str(path.relative_to(lib_root)) for path in irregular)
                        source_kept_reason = f"Left special source entries in place: {names}"
                        source_kind = "files"
                        log.warning("HARD DELETE %s; %s", rel, source_kept_reason)
                    # Moving a directory across parents needs write access to the directory
                    # itself. Keep read-only sources while still handling writable output.
                    if days and any(not t.is_symlink() and t.is_dir() and not os.access(t, os.W_OK)
                                    for t in targets):
                        error = PermissionError(errno.EACCES, "Source directory is read-only")
                    else:
                        source_trash, error = move_aside(targets, journal)
                    if error is None:
                        source_staged = staged_entries(source_trash, lib_root, current)
                        if not staged_matches(source_trash, lib_root, source_staged):
                            if not restore_failed(source_trash):
                                self._send(409, SOURCE_CHANGED, "application/json")
                            return
                    elif source_trash:
                        # 2026-12-28-web-3: a rename failed and an earlier one could not be undone
                        log.error("HARD DELETE %s; source could not be moved aside: %s", rel, error)
                        send_stranded(list(source_trash.values()))
                        return
                    elif error.errno == errno.EROFS or "Read-only" in str(error):
                        source_kept_reason = "your source library is mounted read-only"
                        log.info("HARD DELETE %s; source kept: %s", rel, error)
                    elif error.errno in (errno.EACCES, errno.EPERM):
                        source_kept_reason = (
                            f"Audiobind doesn't have permission to delete the source {source_kind}")
                        log.info("HARD DELETE %s; source kept: %s", rel, error)
                    else:
                        log.error("HARD DELETE %s; source could not be moved aside: %s", rel, error)
                        self._send(500, json.dumps({
                            "error": f"source removal failed ({_os_error_code(error)}) - nothing was removed; "
                            "details are in the Audiobind log",
                            "source_removed": False,
                        }).encode(), "application/json")
                        return
                elif ingest_row:
                    source_kept_reason = "the files are a torrent that is still seeding in qBittorrent"
                    log.info("HARD DELETE %s; watch folder source left alone (still seeding)", rel)
                elif src_path is not None and src_path.exists() and "#" not in rel:
                    # a row whose folder no longer holds a book we recognise: never rmtree a
                    # folder we cannot prove belongs to this one book
                    source_kept_reason = "the folder no longer holds this book's audio, so it was left alone"
                    log.info("HARD DELETE %s; source left alone - no matching book on disk at %s", rel, src_path)
                else:
                    log.info("HARD DELETE %s; source folder not found at %s", rel, src_path)

                if not_ours:
                    output_removed = "kept"
                    output_kept_reason = OUTPUT_NOT_OURS
                    log.info("HARD DELETE %s; output kept, %s: %s", rel, output_kept_reason, unit_state.output)
                elif out_trash is None and unit_state.output and Path(unit_state.output).exists():
                    output_removed = "kept"
                    output_kept_reason = "the file is directly in the output folder"
                elif out_trash is not None and out_shared:
                    output_removed = "kept"
                    output_kept_reason = f"also used by {out_shared} other book(s)"
                    log.info("HARD DELETE %s; output kept, %s: %s", rel, output_kept_reason, out_trash)
                elif out_trash is not None and out_trash.exists():
                    changed = removal_unsafe(out_trash, out_root, "dir")
                    if not changed and Path(CONFIG.output_root).resolve() != out_root:
                        changed = "the output folder was re-pointed"
                    if changed:
                        log.error("HARD DELETE %s; output not removed, the path changed on disk: %s", rel, changed)
                        # nothing is removed yet: the source comes back whole
                        if restore_failed(source_trash):
                            return
                        self._send(
                            409,
                            json.dumps(
                                {
                                    "error": f"the published folder changed on disk ({changed}). Its removal "
                                    "was stopped and the book was kept. Scan again, then retry.",
                                    "source_removed": False,
                                }
                            ).encode(),
                            "application/json",
                        )
                        return
                    present = pipeline_mod.folder_files(out_trash)
                    if out_wrote is None:
                        own = [name for name in present
                               if (out_trash / name).relative_to(out_root).as_posix() in legacy_entries]
                        left = {name: pipeline_mod.UNATTRIBUTED for name in present if name not in own}
                    else:
                        own, left = pipeline_mod.attribute(out_trash, present, out_wrote, out_name)
                    if not left and own and out_wrote is not None:
                        moves = [out_trash]
                        output_removed = "removed"
                    else:
                        # CORE-04a: the folder also holds files Audiobind never wrote (the owner's own
                        # M4B beside an MP3 Audiobind added) or cannot prove it wrote (CORE-04c):
                        # only Audiobind's files go, and each one left is named with the reason
                        moves = [out_trash / name for name in own]
                        names = sorted(left)
                        shown = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
                        others = (f"{len(left)} file(s) Audiobind did not write or could not prove "
                                  f"it wrote ({shown})")
                        if own:
                            # C2: our conversion WAS removed - "kept" would tell the owner it is still there
                            output_removed = "removed"
                            output_other_files_left = others
                        else:
                            output_removed = "kept"
                            output_kept_reason = f"the folder holds only {others}"
                        output_removed_files = own
                        output_left = left
                    try:
                        output_entries = pipeline_mod.source_entries(out_root, moves)
                    except (OSError, ValueError, RuntimeError):
                        output_entries = None
                    expected_files = {(out_trash / name).relative_to(out_root).as_posix() for name in own}
                    if output_entries is None or {
                        name for name, identity in output_entries.items() if identity is not None
                    } != expected_files or (out_wrote is not None and any(
                        output_entries[(out_trash / name).relative_to(out_root).as_posix()] != out_wrote[name]
                        for name in own
                    )) or (out_wrote is None and output_entries != legacy_entries):
                        if not restore_failed(source_trash):
                            self._send(409, OUTPUT_CHANGED, "application/json")
                        return
                    output_trash, error = move_aside(moves, journal)
                    if error is not None:
                        log.error("HARD DELETE %s; could not move the output aside %s: %s", rel, out_trash, error)
                        stranded = list(output_trash.values()) + put_back(source_trash, journal)
                        if stranded:
                            send_stranded(stranded)
                            return
                        self._send(500, json.dumps({
                            "ok": False,
                            "error": f"the converted copy could not be removed ({_os_error_code(error)}; "
                            "details are in the Audiobind log) - nothing was removed and the book was kept. "
                            "Fix the permissions and delete again.",
                            "output": "failed",
                            "source_removed": False,
                        }).encode(), "application/json")
                        return
                    output_staged = staged_entries(output_trash, out_root, output_entries)
                    if not staged_matches(output_trash, out_root, output_staged):
                        if not restore_failed(output_trash, source_trash):
                            self._send(409, OUTPUT_CHANGED, "application/json")
                        return
                else:
                    log.info("HARD DELETE %s; output -> none", rel)

            # Each staged target sits under a hidden name beside its own. On failure, restore
            # what remains before releasing the per-unit claim.
            if days and (source_trash or output_trash):
                pending = []
                for kind, moved, root, inventory in (
                    ("source", source_trash, lib_root, source_staged),
                    ("output", output_trash, out_root, output_staged),
                ):
                    if moved and not staged_matches(moved, root, inventory):
                        if not restore_failed(source_trash, output_trash):
                            self._send(409, SOURCE_CHANGED if kind == "source" else OUTPUT_CHANGED,
                                       "application/json")
                        return
                    for original, hidden in moved.items():
                        def remove(path=hidden, base=root, entries=inventory):
                            remove_trashed(path, base, entries)
                        pending.append((kind, original, hidden, remove))
                outcome = trash_mod.stage(self.state, unit_state, pending, days=days)
                if not outcome["ok"]:
                    if not restore_failed(source_trash, output_trash):
                        self._send(500, json.dumps(outcome).encode(), "application/json")
                    return
                source_removed = bool(source_trash)
                settle_journal(journal, {**source_trash, **output_trash})
            elif source_trash:
                trashed_before = {str(lib_root / name) for name, identity in source_staged.items()
                                  if identity is not None}
                error = None
                for trash in source_trash.values():
                    try:
                        remove_trashed(trash, lib_root, source_staged)
                    except OSError as exc:
                        error = exc
                        break
                if error is None:
                    source_removed = True
                    settle_journal(journal, source_trash)
                    log.info("HARD DELETE %s; source removed: %s", rel, ", ".join(map(str, source_trash)))
                else:
                    remaining = {f for f in trashed_before if os.path.lexists(f)}
                    stranded = put_back(source_trash, journal)
                    if stranded:
                        # 2026-12-28-web-3: never read this as "kept" and go on to purge the output
                        # and drop the row - the source sits under a hidden name nobody would see
                        log.error("HARD DELETE %s; source removal failed: %s", rel, error)
                        send_stranded(stranded + put_back(output_trash, journal),
                                      source_partial=remaining != trashed_before)
                        return
                    failure = None
                    if remaining != trashed_before:
                        # some files are already gone: never call that "kept", and keep the row
                        # (and the published output) so the operator can see and finish the job
                        log.error("HARD DELETE %s; source PARTIALLY removed: %s", rel, error)
                        failure = (500, {
                            "error": f"the source was only partly deleted ({len(trashed_before) - len(remaining)} "
                            f"of {len(trashed_before)} files removed) before a file system error "
                            f"({_os_error_code(error)}; details in the Audiobind log). "
                            "Nothing else was touched - fix the permissions and delete again.",
                            "source_partial": True,
                        })
                    elif error.errno == errno.EROFS or "Read-only" in str(error):
                        source_kept_reason = "your source library is mounted read-only"
                        log.info("HARD DELETE %s; source kept: %s", rel, error)
                    elif error.errno in (errno.EACCES, errno.EPERM):
                        source_kept_reason = (
                            f"Audiobind doesn't have permission to delete the source {source_kind}")
                        log.info("HARD DELETE %s; source kept: %s", rel, error)
                    else:
                        log.error("HARD DELETE %s; source removal failed: %s", rel, error)
                        failure = (500, {
                            "error": f"source removal failed ({_os_error_code(error)}) - "
                            "details are in the Audiobind log"
                        })
                    if failure is not None:
                        if not restore_failed(output_trash, source_partial=remaining != trashed_before):
                            self._send(failure[0], json.dumps(failure[1]).encode(), "application/json")
                        return

            if not days and output_trash:
                try:
                    for trash in output_trash.values():
                        remove_trashed(trash, out_root, output_staged)
                    settle_journal(journal, output_trash)
                    if output_removed_files is None:
                        log.info("HARD DELETE %s; output removed: %s", rel, out_trash)
                    else:
                        log.info("HARD DELETE %s; output %s: removed only %s; left %s", rel,
                                 output_other_files_left or output_kept_reason,
                                 ", ".join(output_removed_files) or "nothing",
                                 "; ".join(f"{name} ({why})" for name, why in output_left.items()))
                except OSError as exc:
                    # the book is NOT forgotten: the row stays so the operator can see the
                    # converted copy is still there, fix the cause and delete again
                    log.error("HARD DELETE %s; could not remove output %s: %s", rel, out_trash, exc)
                    if restore_failed(output_trash, source_removed=source_removed):
                        return
                    self._send(
                        500,
                        json.dumps(
                            {
                                "ok": False,
                                "error": f"the converted copy could not be removed ({_os_error_code(exc)}; "
                                "details are in the Audiobind log). The book was kept - fix the "
                                "permissions and delete again."
                                + (f" The source {source_kind} was already removed."
                                   if source_removed else ""),
                                "output": "failed",
                                "source_removed": source_removed,
                            }
                        ).encode(),
                        "application/json",
                    )
                    return

            # Remove from state
            self.state.delete(rel, dismiss_ingest=ingest_row)
            result = {
                "ok": True,
                "deleted": rel,
                "source_removed": source_removed,
                "source_kind": source_kind,
                "source_kept": bool(source_kept_reason),
                "source_kept_reason": source_kept_reason,
                "output": output_removed,
                "output_kept_reason": output_kept_reason,
            }
            if output_other_files_left:
                result["output_other_files_left"] = output_other_files_left
            if output_removed_files is not None:
                result["output_removed_files"] = output_removed_files
                result["output_left"] = output_left  # CORE-04c: {name: why it was not removed}
            if ingest_row:
                # the torrent folder is still in INGEST_DIR: without this the next scan converts it again
                result["dismissed"] = True
                log.info("HARD DELETE %s; removed from Audiobind, the torrent keeps seeding", rel)
            self._send(200, json.dumps(result).encode(), "application/json")
            return

        if action not in ("retry", "force", "recheck", "set_asin", "replace"):
            self._send(400, b'{"error":"unknown action"}', "application/json")
            return
        # every manual action re-audits the book off the request thread: never stack one on a
        # book that is already encoding or waiting, and never run more than MANUAL_WORKERS at once:
        # past that the action waits its turn on MANUAL_QUEUE (QUEUE-DEPTH), up to its size
        if CONTROL.current_unit == rel:
            self._send(
                409,
                b'{"error":"this book is encoding right now - try again once it finishes"}',
                "application/json",
            )
            return
        if rel in CONTROL.queue_snapshot()["units"]:
            self._send(409, b'{"error":"this book is already waiting for an action"}', "application/json")
            return
        prepared = self._prepare_manual(rel, action, payload)
        if prepared is None:
            return
        unit, asin = prepared
        # atomic: two requests for one book can't both get past this
        token = CONTROL.try_enqueue(rel)
        if not token:
            self._send(409, b'{"error":"This book is busy with another action. Wait for it to finish, then try again."}', "application/json")
            return
        started_action = "retry" if action == "set_asin" else action
        state = self.state

        edit = payload if action == "set_asin" and "revision" in payload else None

        def start_later(slot) -> None:
            # QUEUE-DEPTH: the drainer starts a waiting action; nobody is left to answer, so a
            # refusal at this point is a log line and the book leaves the queue. A waiting book is
            # in CONTROL's queue, so begin_delete / begin_audit refuse it - this re-check is the
            # backstop should a claim ever appear anyway: a delete or audit always wins over a start.
            claims = CONTROL.claims()
            if rel in claims["deleting"] or rel in claims["auditing"]:
                CONTROL.dequeue(rel, token)
                slot.release()
                logging.getLogger("audiobind").warning(
                    "manual %s for %s did not start from the waiting list: the book is being %s",
                    started_action, rel, "deleted" if rel in claims["deleting"] else "checked")
                return
            # QD-FIX F3: no wait for the writer - the drainer moves on and fills the next free slot;
            # a failed start is logged by the worker, which also gives back the slot and the claim
            # A conditional pin was already committed. Never reapply it over a later unlock.
            queued_action = started_action if edit else action
            _launch_manual(state, rel, queued_action, unit, asin, slot, token, wait=False)

        try:
            # 2026-12-28-web-2: a queued edition choice is held until its pin is saved below - else
            # the drainer could run and finish it first, and the late write would undo a newer
            # choice or recreate a book another tab deleted once the claim was gone
            verdict, value = MANUAL_QUEUE.admit(rel, started_action, start_later, token,
                                                hold=action == "set_asin")
        except BaseException:
            CONTROL.dequeue(rel, token)
            raise
        if verdict == "full":
            CONTROL.dequeue(rel, token)
            self._send(429, json.dumps({"error": manual_queue_full_message(value)}).encode(),
                       "application/json")
            return
        if verdict == "no_worker":
            CONTROL.dequeue(rel, token)
            self._send(503, json.dumps({"error": MANUAL_NO_WORKER_MESSAGE}).encode(), "application/json")
            return
        if verdict == "queued":
            if action == "set_asin":
                # audiobind-F01: the owner's edition choice is saved now, not only when the action
                # starts: a restart, a failed start or a delete winning the book would otherwise lose
                # it with the waiting list. The worker writes it again under the book's writer.
                # 2026-12-28-web-2: under the writer too, and before the held entry may start
                try:
                    with state.unit_writer(rel):
                        check_book_revision(state, rel, payload)
                        _save_edition(state, rel, asin, edit)
                        if edit:
                            edit["revision"] = current_book_revision(state, rel)
                except Exception:
                    if edit:
                        MANUAL_QUEUE.cancel_held(rel, token)
                        CONTROL.dequeue(rel, token)
                        raise
                    # Legacy requests still save when the worker starts.
                    logging.getLogger("audiobind").exception("could not save the chosen ASIN for %s", rel)
                finally:
                    MANUAL_QUEUE.ready(rel, token)
            logging.getLogger("audiobind").info("manual %s for %s is waiting (position %d)",
                                                started_action, rel, value)
            # audiobind-F09: "waiting" is the strip's own wording, so the toast and the row agree
            self._send(200, json.dumps({"ok": True, "queued": True, "position": value,
                                        **({"revision": edit["revision"]} if edit else {}),
                                        "waiting": waiting_ahead_label(value),
                                        "action": started_action, "unit": rel}).encode(),
                       "application/json")
            return
        # a free slot and nobody waiting: start now, so a busy book is still refused in this answer
        failure = _launch_manual(state, rel, action, unit, asin, value, token,
                                 **({"edit": edit} if edit else {}))
        if failure is not None:
            self._send(409, json.dumps({"error": str(failure)}).encode(), "application/json")
            return
        self._send(
            200, json.dumps({"ok": True, "action": started_action, "unit": rel,
                             **({"revision": edit["revision"]} if edit else {})}).encode(), "application/json"
        )

    def _prepare_manual(self, rel: str, action: str, payload: dict):
        """Validate one manual action before it is admitted: (unit, asin), or None after sending the
        refusal. Runs on the request thread, so a waiting action is refused now, not when it starts."""
        unit = ingest_mod.find_any_unit(rel, self.state)
        if unit is None and not ingest_mod.is_ingest(rel) and self.state.get(rel) is not None:
            unit = pipeline_mod.find_source_alias(rel)
        if unit is None:
            if ingest_mod.is_ingest(rel):
                self._send(
                    404,
                    b'{"error":"this torrent folder is no longer in the watch folder - nothing to re-check"}',
                    "application/json",
                )
                return None
            self._send(404, b'{"error":"That book is no longer here - it may have been deleted in another tab. Reload the page."}', "application/json")
            return None

        asin = ""
        if action == "set_asin":
            asin = str(payload.get("asin", "")).strip().upper()
            if not valid_asin(asin):
                self._send(
                    400,
                    b'{"error":"That is not an ASIN. Copy one from the Audible page - it is 8-14 letters and digits, like B005EHN61O."}',
                    "application/json",
                )
                return None
        return unit, asin

    def _tracker_settings_saved(self, before: dict) -> None:
        """A save or reset touched a tracker setting (AB-SESSION-PROOF). ``before`` is
        ``watcher.tracker_effective_values()`` from ahead of the write. The backoff always resets; the stored
        session verdict goes only when an effective value changed."""
        after = watcher_mod.tracker_effective_values()
        watcher_mod.tracker_settings_changed(self.state, watcher_mod.tracker_values_changed(before, after))

    def _handle_settings(self) -> None:
        payload = self._read_json()
        if payload is None:
            return

        # Reset to defaults: clear the general settings and hand back their environment values. The
        # watcher's connection settings are left alone (a typed-in session or password is never wiped
        # by resetting the conversion settings) and none of their values is sent back.
        if payload.get("reset"):
            self.state.set_meta_many({f"setting_{key}": None for key in GENERAL_SETTING_KEYS})
            set_effective(self.state)
            apply_manual_limits()
            env = setting_env_defaults()
            env_defaults = {key: env[key] for key in GENERAL_SETTING_KEYS if key in env}
            self._send(
                200,
                json.dumps({"ok": True, "env_defaults": public_settings(env_defaults)}).encode(),
                "application/json",
            )
            return

        # Reset to container value: drop the override of the named settings, one or several
        reset_keys = payload.get("reset_keys")
        if reset_keys is not None:
            if not isinstance(reset_keys, list) or not reset_keys or any(k not in SETTING_KEYS for k in reset_keys):
                self._send(400, b'{"error":"unknown setting"}', "application/json")
                return
            set_effective(self.state)
            tracker_before = watcher_mod.tracker_effective_values()
            client_before = watcher_mod.client_effective_values()
            # 2026-12-20-core-2: the session's origin binding is stored in the same transaction
            # (2026-12-26-web-3: and computed from what that transaction reads)
            save_settings(self.state, {key: None for key in reset_keys})
            set_effective(self.state)
            if any(key in INDEX_SETTING_KEYS for key in reset_keys):
                catalog_index.reset()
            apply_manual_limits()
            # going back to the container's tracker value can fix what the backoff waited on, as a save can
            # (AB-AUTH-6)
            if any(key in watcher_mod.TRACKER_CLIENT_SETTINGS for key in reset_keys):
                self._tracker_settings_saved(tracker_before)
            watcher_mod.client_settings_changed(self.state, client_before)  # 2026-12-17-ux-9
            watcher_mod.WATCHER.settings_changed(self.state)
            custom = [key for key in SETTING_KEYS if is_custom(SETTING_MAP[key])]
            self._send(200, json.dumps({"ok": True, "custom": custom}).encode(), "application/json")
            return

        settings = payload.get("settings") or {}
        if not isinstance(settings, dict):
            self._send(400, b'{"error":"settings must be an object"}', "application/json")
            return
        # Clear: a secret's "Clear" box - store an empty value, so no session / password is used
        clear = payload.get("clear") or []
        if not isinstance(clear, list) or any(k not in SECRET_SETTING_KEYS for k in clear):
            self._send(400, b'{"error":"only the session, the download client passwords and the Hardcover token '
                       b'can be cleared"}',
                       "application/json")
            return

        errors = []
        validated = {}
        #: QUEUE-DEPTH: a value pulled back into its bounds is said, never silent: {key: message}
        clamped = {}

        # selects: one of the offered choices (which include an unusual env value)
        for key, fold in (("auto_convert", str.upper), ("output_format", str.upper), ("audio_bitrate", str.lower),
                          ("region", str.lower), ("vip", str.upper), ("tracker_search_method", str.upper),
                          ("tracker_search_encoding", str.lower), ("download_client", str.lower),
                          ("ip_updater", str.lower), ("hardcover_evidence", str.lower),
                          ("backup_enabled", str.lower),
                          ("abt_enabled", str.lower), ("index_enabled", str.lower)):
            if key not in settings:
                continue
            choices = setting_choices(key)
            v = fold(str(settings[key]))
            match = next((c for c in choices if fold(c) == v), None)
            if match is None:
                errors.append(f"{key}: must be one of {', '.join(choices)}")
            else:
                validated[key] = fold(match)

        # numbers: whole numbers inside the bounds (widened to fit the env value)
        for key in ("backup_keep", "trash_retention_days",
                    "runtime_delta", "scan_interval", "nice", "watch_interval", "watch_per_cycle",
                    "wedge_reserve", "wedge_per_cycle", "wedge_per_day", "watch_max_unsatisfied",
                    "watch_max_incomplete", "manual_workers", "manual_queue_max", "index_max_age_days"):
            if key not in settings:
                continue
            lo, hi = setting_bounds(key)
            try:
                v = int(settings[key])
                if key in FIXED_BOUNDS:
                    asked, v = v, max(lo, min(hi, v))  # politeness limits: pulled back, never stored raw
                    if v != asked:
                        side = "most" if asked > hi else "fewest"
                        clamped[key] = (f"{SETTING_LABELS.get(key, key)}: {asked} is outside {lo}-{hi}, "
                                        f"so the {side} allowed, {v}, was saved")
                elif v < lo or v > hi:
                    raise ValueError
                validated[key] = v
            except (ValueError, TypeError):
                errors.append(f"{SETTING_LABELS.get(key, key)}: use a whole number from {lo} to {hi}")

        # text: the egress pin is empty (check off) or a real IP address
        if "expected_egress" in settings:
            raw = settings["expected_egress"]
            try:
                if raw is not None and not isinstance(raw, str):
                    raise ValueError
                validated["expected_egress"] = valid_ip_or_empty(raw or "")
            except ValueError:
                errors.append(
                    f"expected_egress: {str(raw)[:64]!r} is not an IPv4 or IPv6 address "
                    "(leave it empty to turn the check off)"
                )

        # the watcher's text settings: each through the same check the container value gets at start.
        # A blank secret keeps what is stored (the page never holds it to send back); messages never
        # repeat what was typed.
        for key, (label, check) in WATCHER_TEXT_CHECKS.items():
            if key not in settings:
                continue
            raw = "" if settings[key] is None else settings[key]
            if not isinstance(raw, str):
                errors.append(f"{label}: must be text")
                continue
            if key == "tracker_session":
                raw = normalise_session_paste(raw)
            if key in SECRET_SETTING_KEYS and raw == "":
                continue
            try:
                validated[key] = check(raw)
            except ValueError as exc:
                errors.append(str(exc))
        for key in clear:
            validated[key] = ""  # Clear wins over anything typed in the same save

        if errors:
            self._send(400, json.dumps({"error": "; ".join(errors)}).encode(), "application/json")
            return

        set_effective(self.state)
        tracker_before = watcher_mod.tracker_effective_values()
        client_before = watcher_mod.client_effective_values()
        # one transaction: a reader never sees the new tracker address paired with the old session, and the
        # binding is computed from what that transaction reads (2026-12-20-core-2, 2026-12-26-web-3)
        save_settings(self.state, validated)

        set_effective(self.state)
        if any(key in INDEX_SETTING_KEYS for key in validated):
            catalog_index.reset()  # AB-INDEX-RETRIEVAL: a switch or address change forgets "unavailable"
        apply_manual_limits()  # QUEUE-DEPTH: a new limit or list size applies now, not after a restart
        # a save that touches the tracker may have fixed what the backoff was waiting on (AB-AUTH-4)
        if any(key in watcher_mod.TRACKER_CLIENT_SETTINGS for key in validated):
            self._tracker_settings_saved(tracker_before)
        # a stored client test result describes the client saved then, not a new address or sign-in
        watcher_mod.client_settings_changed(self.state, client_before)  # 2026-12-17-ux-9
        # in the daemon, a save that completes the watcher's configuration starts it (no restart)
        watcher_mod.WATCHER.settings_changed(self.state)
        # every setting with a saved override, not just the ones in this request: the page
        # posts only the fields you changed
        custom = [key for key in SETTING_KEYS if is_custom(SETTING_MAP[key])]
        answer = {"ok": True, "custom": custom}
        if "abt_url" in validated or "abt_apikey" in validated:
            answer["abt_key_set"] = bool(setting_effective("abt_apikey"))
        if clamped:
            answer["clamped"] = {key: {"saved": validated[key], "message": message}
                                 for key, message in clamped.items()}
        self._send(200, json.dumps(answer).encode(), "application/json")

    def _handle_series(self) -> None:
        """I have this / Undo: the per-ASIN "owned without a rip" marker; and "refresh",
        which queues stale series listings for the background refresher (GETs never do)."""
        payload = self._read_json()
        if payload is None:
            return
        action = str(payload.get("action", "")).lower()
        if action == "refresh":
            _series_shelf(self.state, refresh=True)
            self._send(
                200,
                json.dumps({"ok": True, "refreshing": series_mod.REFRESHER.busy}).encode(),
                "application/json",
            )
            return
        asin = str(payload.get("asin", "")).strip().upper()
        if action not in ("mark_owned", "unmark_owned"):
            self._send(400, b'{"error":"unknown action"}', "application/json")
            return
        if not valid_asin(asin):
            self._send(400, b'{"error":"That is not an ASIN. Copy one from the Audible page."}', "application/json")
            return
        if action == "mark_owned":
            # only books from a series listing we fetched - not any string someone posts
            if self.state.series_image(asin) is None:
                self._send(404, b'{"error":"That book is not in any of your series. Open Series and pick a book from a listing."}', "application/json")
                return
            self.state.set_owned_mark(asin, True)
        else:
            self.state.set_owned_mark(asin, False)
        logging.getLogger("audiobind").info("series: %s %s", action, asin)
        self._send(
            200,
            json.dumps({"ok": True, "asin": asin, "owned": action == "mark_owned"}).encode(),
            "application/json",
        )

    def _handle_series_prefer(self) -> None:
        payload = self._read_json()
        if payload is None:
            return
        slug = str(payload.get("series") or "").strip().lower()
        view = next((v for v in _series_shelf(self.state)["series"] if v["slug"] == slug), None)
        if view is None:
            self._send(
                404, b'{"error":"No series by that name on your shelf. Reload Series and choose a card."}',
                "application/json",
            )
            return
        preference = payload.get("preference")
        try:
            self.state.series_pref_set(view["key"], preference)
        except ValueError as exc:
            self._send(400, json.dumps({"error": str(exc)}).encode(), "application/json")
            return
        answer = {"ok": True, "preference": preference}
        self._send(200, json.dumps(answer).encode(), "application/json")

    def _handle_wishlist(self, remove: bool = False) -> None:
        """POST /api/wishlist adds one book (idempotent); POST /api/wishlist/remove takes one off.
        Every add is one click on a page (or one API call) - nothing adds rows on its own."""
        payload = self._read_json()
        if payload is None:
            return
        if remove:
            asin = str(payload.get("asin", "")).strip().upper()
            if not valid_asin(asin):
                self._send(400, b'{"error":"That is not an ASIN. Copy one from the Audible page."}', "application/json")
                return
            if not self.state.wishlist_remove(asin):
                self._send(404, b'{"error":"That book is not on your wishlist. Add it from Discover first."}', "application/json")
                return
            logging.getLogger("audiobind").info("wishlist: removed %s", asin)
            body = {"ok": True, "asin": asin, "removed": True, "count": self.state.wishlist_count()}
            self._send(200, json.dumps(body).encode(), "application/json")
            return
        if "series" in payload:
            # {"series": "<slug>", "missing": "all"}: the Series page's "Want all missing" click
            if str(payload.get("missing", "")).lower() != "all":
                self._send(400, b'{"error":"send \\"missing\\": \\"all\\" with a series"}', "application/json")
                return
            result, status, error = discover_mod.want_missing(self.state, str(payload.get("series") or ""))
            if result is None:
                self._send(status, json.dumps({"error": error}).encode(), "application/json")
                return
            body = {"ok": True, **result, "count": self.state.wishlist_count()}
            self._send(200, json.dumps(body).encode(), "application/json")
            return
        asin = str(payload.get("asin") or "").strip().upper()
        full = series_mod.full_reading_for_wish(self.state, asin) if valid_asin(asin) else None
        if full is not None:
            body = {
                "error": ("That is the abridged reading. "
                          "Choose the full reading or change the series preference."),
                "full_asin": full["asin"],
                "full_title": full["title"],
                "full_hours": float(full["hours"]),
            }
            self._send(409, json.dumps(body).encode(), "application/json")
            return
        row, added, error = discover_mod.add(self.state, payload)
        if row is None:
            self._send(400, json.dumps({"error": error}).encode(), "application/json")
            return
        body = {"ok": True, "asin": row["asin"], "added": added, "item": discover_mod.public_row(row),
                "count": self.state.wishlist_count()}
        self._send(200, json.dumps(body).encode(), "application/json")

    def _handle_want_series(self) -> None:
        """POST /api/discover/want-series {"asins": [...]}: a Discover search's "Add all missing" click.
        At most discover.MAX_SERIES_ADD ASINs; each is checked against the server's own records."""
        payload = self._read_json()
        if payload is None:
            return
        result, status, error = discover_mod.add_series(self.state, payload.get("asins"))
        if result is None:
            self._send(status, json.dumps({"error": error}).encode(), "application/json")
            return
        body = {"ok": True, **result, "count": self.state.wishlist_count()}
        self._send(200, json.dumps(body).encode(), "application/json")

    def _handle_wishlist_release(self, unblock):
        payload = self._read_json()
        if payload is None:
            return
        asin = str(payload.get("asin", "")).strip().upper()
        row = self.state.wishlist_get(asin) if valid_asin(asin) else None
        if not row:
            self._send(404, b'{"error":"Add the book to your wishlist first."}', "application/json")
            return
        if unblock:
            changed = self.state.unblock_release(asin, str(payload.get("key", "")))
        else:
            tid = str(payload.get("tid", "")).strip()
            item = next((c for c in self.state.wishlist_candidates(asin) if str(c["tid"]) == tid), None)
            changed = item and self.state.block_release(
                asin, tid, item.get("torrent_hash", ""), item.get("name", ""), source="manual")
        if not changed:
            self._send(409, b'{"error":"Refresh the wishlist and choose a current release."}',
                       "application/json")
            return
        body = {"ok": True, "html": _wishlist_row_html(self.state.wishlist_get(asin) or row, self.state)}
        self._send(200, json.dumps(body).encode(), "application/json")

    def _handle_wishlist_retry(self) -> None:
        """POST /api/wishlist/retry: a not_found / error row goes back to wanted."""
        payload = self._read_json()
        if payload is None:
            return
        asin = str(payload.get("asin", "")).strip().upper()
        if not valid_asin(asin):
            self._send(400, b'{"error":"That is not an ASIN. Copy one from the Audible page."}', "application/json")
            return
        row = self.state.wishlist_get(asin)
        if row is None:
            self._send(404, b'{"error":"That book is not on your wishlist. Add it from Discover first."}', "application/json")
            return
        if not self.state.wishlist_retry(asin):
            body = {"error": f"only a book that was not found or failed can be retried (this one is {row['status']})"}
            self._send(409, json.dumps(body).encode(), "application/json")
            return
        logging.getLogger("audiobind").info("wishlist: retry %s", asin)
        row = self.state.wishlist_get(asin) or row
        self._send(200, json.dumps({"ok": True, "asin": asin, "item": discover_mod.public_row(row)}).encode(),
                   "application/json")

    def _handle_wishlist_requeue(self) -> None:
        """POST /api/wishlist/requeue: a downloading / downloaded / in_library row goes back to wanted
        (the explicit "search again"). The torrent already in qBittorrent is left alone."""
        payload = self._read_json()
        if payload is None:
            return
        asin = str(payload.get("asin", "")).strip().upper()
        if not valid_asin(asin):
            self._send(400, b'{"error":"That is not an ASIN. Copy one from the Audible page."}', "application/json")
            return
        row = self.state.wishlist_get(asin)
        if row is None:
            self._send(404, b'{"error":"That book is not on your wishlist. Add it from Discover first."}', "application/json")
            return
        if not self.state.wishlist_requeue(asin):
            body = {"error": "only a book that is downloading, downloaded or in your library can be re-queued "
                             f"(this one is {row['status']}; Retry covers a book that was not found or failed)"}
            self._send(409, json.dumps(body).encode(), "application/json")
            return
        logging.getLogger("audiobind").info("wishlist: re-queue %s (was %s)", asin, row["status"])
        row = self.state.wishlist_get(asin) or row
        self._send(200, json.dumps({"ok": True, "asin": asin, "item": discover_mod.public_row(row)}).encode(),
                   "application/json")

    def _handle_wishlist_title(self) -> None:
        """POST /api/wishlist/title: {"asin", "title"} sets the title the watcher searches for;
        blank clears it. A wanted / not_found / error row goes back to wanted; a row already past
        searching (downloading / downloaded / in_library) only has the title saved."""
        payload = self._read_json()
        if payload is None:
            return
        asin = str(payload.get("asin", "")).strip().upper()
        if not valid_asin(asin):
            self._send(400, b'{"error":"That is not an ASIN. Copy one from the Audible page."}', "application/json")
            return
        title = payload.get("title", "")
        if title is None:
            title = ""
        if not isinstance(title, str) or len(title) > 300:
            self._send(400, b'{"error":"The title must be at most 300 characters. Shorten it and save again."}', "application/json")
            return
        row = self.state.wishlist_set_search_title(asin, title)
        if row is None:
            self._send(404, b'{"error":"That book is not on your wishlist. Add it from Discover first."}', "application/json")
            return
        logging.getLogger("audiobind").info("wishlist: search title for %s %s", asin,
                                            "set" if row["search_title"] else "cleared")
        self._send(200, json.dumps({"ok": True, "asin": asin, "item": discover_mod.public_row(row)}).encode(),
                   "application/json")

    def _handle_watcher_test(self, target: str) -> None:
        """AB-AUTH-8: a Test always answers. Any ordinary exception - building the client, a bad
        setting, anything unexpected - becomes a 502 JSON answer naming only the exception type; the
        message never carries a value, a session or a URL. SystemExit/KeyboardInterrupt pass through."""
        try:
            self._handle_watcher_test_inner(target)
        except Exception as exc:
            logging.getLogger("audiobind").warning("watcher test (%s) failed: %s", target, type(exc).__name__)
            what = "tracker" if target in ("tracker", "session") else target
            message = f"The {what} could not be checked ({type(exc).__name__}). Nothing was changed."
            try:
                self._send(502, json.dumps({"ok": False, "message": message}).encode(), "application/json")
            except OSError:
                pass  # the client has gone; there is nobody to answer

    def _handle_watcher_test_inner(self, target: str) -> None:
        """POST /api/watcher/test-qbit | test-tracker | check-ip: one test with the saved values.
        200 {"ok": true, "message": "..."} or 502 {"ok": false, "message": why}. The result is only
        answered, never stored (test-qbit stores only whether it signed in, for the guide's end).
        test-qbit adds "chain", "details" and "rule" (the folder check);
        test-tracker takes an optional {"query": "<title>"}; check-ip adds "ip" and "guard" and never
        contacts the tracker. No answer carries a setting's value: the messages are built from results."""
        payload = self._read_json()
        if payload is None:
            return
        if target == "abt":
            from . import abtorrents
            answer = abtorrents.test_saved(self.state)
        elif target == "qbit":
            answer = watcher_mod.probe_qbit_report()
            watcher_mod.record_client_outcome(self.state, answer["ok"])  # the guide's end shows it
        elif target == "ip":
            answer = watcher_mod.check_ip()
        elif target == "session":
            # AB-AUTH-2: the session field's Test - the typed value, NOT saved, one search
            raw = payload.get("session", "")
            session = ""
            if raw is not None and not isinstance(raw, str):
                self._send(400, b'{"ok":false,"message":"the session value must be text"}',
                           "application/json")
                return
            if raw and raw.strip():
                try:
                    session = WATCHER_TEXT_CHECKS["tracker_session"][1](raw)
                except ValueError as exc:
                    self._send(400, json.dumps({"ok": False, "message": str(exc)}).encode(),
                               "application/json")
                    return
            answer = wizard_mod.test_tracker(self.state, "", session=session, settings_page=True)
        else:
            query = payload.get("query", "")
            if query is not None and not isinstance(query, str):
                self._send(400, b'{"ok":false,"message":"the search title must be text"}', "application/json")
                return
            ok, message = watcher_mod.probe_tracker(self.state, query or "")
            answer = {"ok": ok, "message": message}
        self._send(200 if answer["ok"] else 502, json.dumps(answer).encode(), "application/json")

    def _handle_watcher_preset(self) -> None:
        """POST /api/watcher/preset {"overwrite": bool, "definition": "<file>"?}: fill the tracker fields
        from the preset file, or from the named file in the definitions folder when ``definition`` is given.
        The file is checked as a whole first (a bad one is a 400 and nothing is saved). A field that is
        empty (or still at its built-in value) is filled; a field holding something else is replaced
        only when the body says ``"overwrite": true`` - otherwise 409 with the fields' names, nothing saved.
        Everything is stored in one transaction, under the keys the tab's own Save uses."""
        payload = self._read_json()
        if payload is None:
            return
        if "definition" in payload:
            # one file from the definitions folder, held to the same checks as the single preset file
            preset, why = preset_mod.load_definition(payload.get("definition"))
        else:
            preset, why = preset_mod.load()
        if preset is None:
            self._send(400, json.dumps({"ok": False, "error": why or "There is no tracker preset file."}).encode(),
                       "application/json")
            return
        if not preset.values:
            self._send(400, json.dumps({
                "ok": False, "error": "This preset file only lists search categories; it has no fields to fill. "
                                      "Nothing was changed."}).encode(), "application/json")
            return
        set_effective(self.state)
        plan = preset_mod.plan(preset, setting_effective)
        overwrite = payload.get("overwrite") is True
        if plan["replace"] and not overwrite:
            self._send(409, json.dumps({
                "ok": False, "needs_confirm": True, "replace": [preset_mod.label_of(k) for k in plan["replace"]],
                "error": "Some of these fields already hold something else. Choose Replace to overwrite them, or Cancel to leave them as they are."}).encode(), "application/json")
            return
        keys = plan["fill"] + (plan["replace"] if overwrite else [])
        if keys:
            # 2026-12-20-core-2: a preset that moves the tracker to another origin leaves the session bound to
            # the old one - it is withheld until a fresh cookie is pasted for the new site
            written = {key: preset.values[key] for key in keys}
            tracker_before = watcher_mod.tracker_effective_values()
            save_settings(self.state, written)  # 2026-12-26-web-3: binding from the write's own snapshot
            set_effective(self.state)
            # 2026-12-19-web-11: new endpoints get the same tracker-change handling as a Save - the backoff
            # resets, and the session verdict goes when an effective value changed
            self._tracker_settings_saved(tracker_before)
            watcher_mod.WATCHER.settings_changed(self.state)
        self._send(200, json.dumps({
            "ok": True, "label": preset.label,
            "filled": [preset_mod.label_of(k) for k in plan["fill"]],
            "replaced": [preset_mod.label_of(k) for k in plan["replace"]] if overwrite else [],
            "unchanged": [preset_mod.label_of(k) for k in plan["same"]]}).encode(), "application/json")

    def _handle_hardcover_test(self) -> None:
        """POST /api/hardcover/test: one request with the saved token (asked for, so it runs even
        while HARDCOVER_EVIDENCE is off). Answered, never stored; the token is never in the answer."""
        if self._read_json() is None:
            return
        set_effective(self.state)
        token = hardcover_mod.token()
        if not token:
            ok, message = False, "No Hardcover token is set - paste one above and test again"
        else:
            ok, message = hardcover_mod.test_connection(token)
        self._send(200 if ok else 502, json.dumps({"ok": ok, "message": message}).encode(), "application/json")

    def _handle_index_refresh(self) -> None:
        """POST /api/index/refresh: start ONE background refresh of the recording index and answer at once
        (progress is GET /api/index/status). Refused, with the reason, while Enhanced matching is off or a
        conversion / scan / the manual queue is busy: the button is held to the same rule as the schedule."""
        if self._read_json() is None:
            return
        set_effective(self.state)
        if not catalog_index.enabled():
            message = "Turn Enhanced matching on first - nothing is downloaded while it is off."
            self._send(409, json.dumps({"ok": False, "message": message}).encode(), "application/json")
            return
        why = index_busy_reason()
        if why:
            message = f"Not now: {why}. Try again when it is done."
            self._send(409, json.dumps({"ok": False, "message": message}).encode(), "application/json")
            return
        started = catalog_index.start_refresh(force=True)
        self._send(200, json.dumps({"ok": True, "started": started, "running": not started}).encode(),
                   "application/json")

    def _handle_recheck_ack(self) -> None:
        """POST /api/recheck-ack: {"path", "rev"} - the browser displayed this book's re-check notice.
        Clears that one book's flag, and only while the book is still at the revision that was shown."""
        payload = self._read_json()
        if payload is None:
            return
        path, rev = payload.get("path"), payload.get("rev")
        if not isinstance(path, str) or not path or not isinstance(rev, str) or not rev:
            self._send(400, b'{"error":"path and rev are required - reload the page"}', "application/json")
            return
        cleared = self.state.clear_reopen(path, rev)
        self._send(200, json.dumps({"ok": True, "cleared": cleared}).encode(), "application/json")

    def _handle_watcher(self) -> None:
        """POST /api/watcher: {"action": "run" | "pause" | "resume" | "use_current_ip"}. The last only
        while IP_UPDATER is not off; with it off the action is unknown, exactly as before."""
        payload = self._read_json()
        if payload is None:
            return
        action = str(payload.get("action", "")).lower()
        watcher = watcher_mod.WATCHER
        if action == "run":
            started, why = watcher.request_cycle(self.state)
            if not started:
                self._send(409, json.dumps({"error": why}).encode(), "application/json")
                return
        elif action in ("pause", "resume"):
            watcher.set_paused(self.state, action == "pause")
        elif action == "use_current_ip" and watcher_mod.ip_updater_mode() != "off":
            ok, message = watcher_mod.use_current_ip(self.state)
            if not ok:
                self._send(409, json.dumps({"error": message}).encode(), "application/json")
                return
        else:
            self._send(400, b'{"error":"unknown action"}', "application/json")
            return
        status = watcher.status(self.state)
        body = {"ok": True, "action": action, **status,
                "cycle_message": _watcher_cycle_message(status["last_cycle"])}
        self._send(200, json.dumps(body).encode(), "application/json")

    def _handle_wizard(self) -> None:
        """POST /api/setup/downloading {"action": ...}: the Set up downloading guide's answers.
        "dismiss": the Library page's card is answered for good ("No, just my library").
        "mode": step 1's answer (library | files | tracker). Only "tracker" leads on to step 2; the other two
        also answer the card, so it does not ask a person who has already said what they want.
        "test": step 2's Test on the saved values (200 ok, 502 not), in plain words; see wizard.test_client.
        "address": step 3's Check again - one egress probe, stored as the watcher stores it (200 found,
        502 not), with the redrawn finding; see wizard.check_address.
        "tracker_test": step 4's Test - ONE search on the saved settings, {"query": optional title}
        (200 answered, 502 not), in plain words; see wizard.test_tracker."""
        payload = self._read_json()
        if payload is None:
            return
        action = str(payload.get("action", "")).lower()
        if action == "dismiss":
            self.state.set_meta(wizard_mod.META_DISMISSED, True)
            self._send(200, b'{"ok":true}', "application/json")
            return
        if action == "mode":
            mode = payload.get("mode")
            if mode not in wizard_mod.MODES:
                self._send(400, b'{"error":"choose one of: only my library, my own downloader, a private tracker"}',
                           "application/json")
                return
            answers = {wizard_mod.META_MODE: mode, wizard_mod.META_STEP: 1}
            if mode != wizard_mod.MODE_TRACKER:
                answers[wizard_mod.META_DISMISSED] = True  # answered: the Library page's card has nothing more to ask
            self.state.set_meta_many(answers)
            self._send(200, json.dumps({"ok": True, "mode": mode}).encode(), "application/json")
            return
        if action == "test":
            set_effective(self.state)
            folder = ingest_mod.configured_dir()
            extra = [f"Audiobind reads its watch folder: {folder}." if folder else
                     "Audiobind has no watch folder yet (step 1 shows how to set it).", ONE_FOLDER_THREE_NAMES]
            answer = wizard_mod.test_client(self.state, extra)
            self._send(200 if answer["ok"] else 502, json.dumps(answer).encode(), "application/json")
            return
        if action == "address":
            view = wizard_mod.check_address(self.state)
            answer = {"ok": not view["failed"], "message": _wizard_address_message(view),
                      "ip": view["ip"], "verdict": view["verdict"], "checked": view["checked"],
                      "html": _wizard_address_box(view)}
            self._send(200 if answer["ok"] else 502, json.dumps(answer).encode(), "application/json")
            return
        if action == "tracker_test":
            query = payload.get("query", "")
            if query is not None and not isinstance(query, str):
                self._send(400, b'{"ok":false,"message":"the title to test with must be text"}',
                           "application/json")
                return
            answer = wizard_mod.test_tracker(self.state, query or "")
            self._send(200 if answer["ok"] else 502, json.dumps(answer).encode(), "application/json")
            return
        self._send(400, b'{"error":"unknown action"}', "application/json")

    def _handle_abs_layout(self) -> None:
        """Preview a layout plan or confirm the preview's identity before moving folders."""
        payload = self._read_json()
        if payload is None:
            return
        if payload.get("dry_run", True) is not False:
            result = abs_layout.plan(self.state)
            body = {
                "ok": True,
                "dry_run": True,
                "plan_id": result["plan_id"],
                "output_root": str(CONFIG.output_root),
                "moves": [{**m.public(), "companion_moves": m.companion_moves()} for m in result["moves"]],
                "skipped": result["skipped"],
                "unchanged": result["unchanged"],
            }
            self._send(200, json.dumps(body).encode(), "application/json")
            return
        if payload.get("confirm") is not True:
            self._send(400, b'{"error":"confirmation required"}', "application/json")
            return
        plan_id = payload.get("plan_id")
        if not isinstance(plan_id, str) or re.fullmatch(r"[0-9a-f]{64}", plan_id) is None:
            self._send(400, b'{"error":"Run Preview first and submit its plan_id to apply."}',
                       "application/json")
            return
        try:
            result = abs_layout.apply(self.state, plan_id)
        except abs_layout.LayoutPlanChanged as exc:
            self._send(409, json.dumps({"error": str(exc)}).encode(), "application/json")
            return
        except WriterBusy:
            self._send(409, b'{"error":"another run is working on this book or changing the library layout"}',
                       "application/json")
            return
        except (OSError, pipeline_mod.PublicationRecoveryError) as exc:
            logging.getLogger("audiobind").error("Audiobookshelf layout: run stopped: %s", exc)
            self._send(500, json.dumps({"error": f"layout stopped: {exc}"}).encode(),
                       "application/json")
            return
        body = {
            "ok": not result["failed"],
            "dry_run": False,
            "output_root": str(CONFIG.output_root),
            "renamed": len(result["moved"]),
            "failed_count": len(result["failed"]),
            "skipped_count": len(result["skipped"]),
            **result,
        }
        self._send(200, json.dumps(body).encode(), "application/json")

    def _post_refusal(self) -> tuple[int, str] | None:
        """Cross-site request guard for every POST: (status, error) to refuse, else None.

        * The body must be declared ``application/json``. A browser can only send that
          cross-origin after a CORS preflight, which this server never answers, so a page
          on another site cannot fire a no-cors ``text/plain`` POST at the API.
        * The request's Origin (else Referer) must be this server's one external origin:
          scheme, host and port (see _trusted_origin). A request that names neither is refused
          unless it carries an explicit ``Authorization: Bearer`` credential - a script, which
          a browser cannot be made to send cross-site (docs/using.md).
        """
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            return 415, "requests must be sent as application/json"
        bearer = (self.headers.get("Authorization") or "").strip().lower().startswith("bearer ")
        return self._origin_refusal(require_source=not bearer)

    @staticmethod
    def _origin_triple(scheme: str, host: str) -> tuple[str, str, int] | None:
        """(scheme, hostname, effective port) for ``host`` (``name`` or ``name:port``) under
        ``scheme``, or None when either is malformed."""
        scheme = scheme.lower()
        if scheme not in ("http", "https") or not host or any(c in host for c in "@/\\?# "):
            return None
        try:
            parts = urlsplit("//" + host)
            name, port = parts.hostname, parts.port
        except ValueError:
            return None
        if not name:
            return None
        return scheme, name.lower(), port if port is not None else (443 if scheme == "https" else 80)

    def _trusted_origin(self) -> tuple[str, str, int] | None:
        """P2-3: the ONE origin this request may legitimately come from - the same effective host
        _host_refused validates (X-Forwarded-Host's first value behind a trusted proxy, else
        Host) and the same scheme the session cookie uses (X-Forwarded-Proto, https only behind
        a trusted proxy)."""
        return self._origin_triple("https" if self._https() else "http", self._request_host())

    def _origin_refusal(self, require_source: bool = False) -> tuple[int, str] | None:
        """Origin (else Referer), when sent, must be exactly this server's trusted origin.
        With ``require_source`` a request that sends neither is refused too."""
        source = self.headers.get("Origin")
        from_origin = source is not None
        if source is None:
            source = self.headers.get("Referer")
        if source is None:
            return (403, "cross-site request refused") if require_source else None
        source = source.strip()
        try:
            parts = urlsplit(source)
            claimed = self._origin_triple(parts.scheme, parts.netloc) if source != "null" else None
            # an Origin is only ever scheme://host[:port]; a Referer may carry a path and query
            if claimed is not None and from_origin and (parts.path not in ("", "/") or parts.query):
                claimed = None
        except ValueError:
            claimed = None
        if claimed is None or claimed != self._trusted_origin():
            return 403, "cross-site request refused"
        return None

    def do_POST(self):  # noqa: N802
        if self._host_refused():
            return
        path = self.path.partition("?")[0].rstrip("/")
        if path == "/login":
            self._handle_login()
            return
        if path == "/setup":
            self._handle_setup()
            return
        if path == "/logout":
            self._handle_logout()
            return
        if self._auth_refused(path):
            return
        refusal = self._post_refusal()
        if refusal is not None:
            code, message = refusal
            self._send(code, json.dumps({"error": message}).encode(), "application/json")
            return
        if path == "/api/account":
            self._handle_account()
            return
        if path in ("/api/credentials", "/api/credentials/revoke"):
            self._handle_credentials(revoke=path.endswith("/revoke"))
            return
        # B10: the path segment, never a bare prefix - /api/units is another route's name
        if path == "/api/cover/retry":
            body = self._read_json()
            if body is None:
                return
            asin = body.get("asin")
            image, error = covers_mod.retry_cover(self.state, asin)
            result = {"error": error} if error else {"src": asin_cover_src(image.stem, THUMB_LIBRARY)}
            self._send(409 if error else 200, json.dumps(result).encode(), "application/json")
            return
        if path == "/api/recheck-failed":
            self._handle_failed_checks()
            return
        if path == "/api/unit" or path.startswith("/api/unit/"):
            self._handle_unit()
            return
        # P1-5: settings, series and control match the whole normalised path, never a prefix - a
        # misspelled or retired route is a 404, not somebody else's valid action
        if path in ("/api/backup/restore", "/api/backup/restore/cancel"):
            body = self._read_json()
            if body is None:
                return
            if path.endswith("/cancel"):
                result = dict(ok=backups.cancel_pending())
                if not result["ok"]:
                    result["error"] = "Check state directory permissions and cancel again before restarting."
            else:
                result = backups.stage_restore(self.state, body.get("name"))
            result["html"] = _restore_section(self.state, backups.list_snapshots())
            self._send(200 if result["ok"] else 409, json.dumps(result).encode(), "application/json")
            return
        if path == "/api/backup/now":
            if self._read_json() is None:
                return
            if CONTROL.scanning:
                result = dict(ok=False, error="A scan is running. Try again when it finishes.")
            else:
                try:
                    result = backups.run_now(self.state)
                    if not result["ok"]:
                        result["error"] += ". " + _BACKUP_HELP
                except Exception:
                    logging.getLogger("audiobind").exception("Snapshot status unavailable")
                    result = dict(ok=False, error="Could not confirm the snapshot. " + _BACKUP_HELP)
            files = backups.list_snapshots()
            result["snapshots"] = files
            result["html"] = _restore_section(self.state, files)
            result["status"] = _backup_status(self.state, files)
            self._send(200 if result["ok"] else 409, json.dumps(result).encode(), "application/json")
            return
        if path in ("/api/trash/restore", "/api/trash/purge"):
            body = self._read_json()
            if body is None:
                return
            action = trash_mod.restore if path.endswith("/restore") else trash_mod.purge
            result = action(body.get("id"))
            result["html"] = _trash_rows()
            self._send(200 if result["ok"] else 409, json.dumps(result).encode(), "application/json")
            return
        if path == "/api/settings":
            self._handle_settings()
            return
        if path == "/api/series/prefer":
            self._handle_series_prefer()
            return
        if path == "/api/series":
            self._handle_series()
            return
        if path == "/api/wishlist":
            self._handle_wishlist()
            return
        if path == "/api/wishlist/remove":
            self._handle_wishlist(remove=True)
            return
        if path in ("/api/wishlist/reject", "/api/wishlist/unblock"):
            self._handle_wishlist_release(path.endswith("/unblock"))
            return
        if path == "/api/wishlist/retry":
            self._handle_wishlist_retry()
            return
        if path == "/api/wishlist/requeue":
            self._handle_wishlist_requeue()
            return
        if path == "/api/wishlist/title":
            self._handle_wishlist_title()
            return
        if path == "/api/discover/want-series":
            self._handle_want_series()
            return
        if path in WATCHER_TEST_ROUTES:
            self._handle_watcher_test(WATCHER_TEST_ROUTES[path])
            return
        if path == HARDCOVER_TEST_ROUTE:
            self._handle_hardcover_test()
            return
        if path == ABS_TEST_ROUTE:
            self._handle_abs_test()
            return
        if path == INDEX_REFRESH_ROUTE:
            self._handle_index_refresh()
            return
        if path == RECHECK_ACK_ROUTE:
            self._handle_recheck_ack()
            return
        if path == WATCHER_PRESET_ROUTE:
            self._handle_watcher_preset()
            return
        if path == "/api/watcher":
            self._handle_watcher()
            return
        if path == wizard_mod.API:
            self._handle_wizard()
            return
        if path == "/api/library/abs-layout":
            self._handle_abs_layout()
            return
        if path == OVERVIEW_CHECK_ROUTE:
            payload = self._read_json()
            if payload is None:
                return
            check = overview_mod.CHECKS.get(str(payload.get("tile", "")))
            if check is None:
                self._send(400, b'{"error":"unknown tile"}', "application/json")
                return
            self._send(200, json.dumps(check()).encode(), "application/json")
            return
        if path == "/api/discover/recommendations":
            payload = self._read_json()
            if payload is None:
                return
            if str(payload.get("action", "")).lower() != "refresh":
                self._send(400, b'{"error":"unknown action"}', "application/json")
                return
            queued = discover_mod.request_refresh(self.state, force=bool(payload.get("force")))
            # "refreshing" stays true for a refresh that already finished (memoised catalog
            # answers can be that fast): the page then polls once, sees the new result, reloads
            body = {"ok": True, "queued": queued, "refreshing": queued or discover_mod.RECS_REFRESHER.busy}
            self._send(200, json.dumps(body).encode(), "application/json")
            return
        if path != "/api/control":
            self._send(404, b'{"error":"That is not here any more. Reload the page."}', "application/json")
            return
        payload = self._read_json()
        if payload is None:
            return

        action = str(payload.get("action", "")).lower()
        try:
            if self._control_mode_change(action, payload):
                self._send(200, json.dumps({"ok": True, **CONTROL.describe()}).encode(), "application/json")
                return
        except ValueError:  # the only refusal: a dry-run switch without a JSON boolean
            self._send(400, b'{"error":"value must be true or false"}', "application/json")
            return
        except ModeSaveError as exc:
            # P2-2: the save failed, so nothing was applied - say so rather than pretend
            self._send(503, json.dumps({"error": str(exc)}).encode(), "application/json")
            return
        if action == "scan":
            CONTROL.request_scan()
        elif action == "recheck":
            CONTROL.request_scan(force=True)
        elif action == "reconcile_queue":
            counts = queue_reconcile.reconcile(self.state, clear_notice=True)
            self._send(200, json.dumps({"ok": True, **counts}).encode(), "application/json")
            return
        elif action == "sort":
            column = str(payload.get("column", "scan"))
            direction = str(payload.get("direction", "desc")).lower()
            if column not in SORT_KEYS or direction not in ("asc", "desc"):
                self._send(400, b'{"error":"bad sort"}', "application/json")
                return
            # P1-6: the pair is stored in one transaction - never a column from one tab and a
            # direction from another, never half a write
            self.state.set_meta_many({"sort_column": column, "sort_dir": direction})
        else:
            self._send(400, b'{"error":"unknown action"}', "application/json")
            return
        self._send(200, json.dumps({"ok": True, **CONTROL.describe()}).encode(), "application/json")

    def _control_mode_change(self, action: str, payload: dict) -> bool:
        """P2-2: pause, resume, stop and the two dry-run switches, through CONTROL's one
        coordinator (save, then apply). False: not a mode action. ValueError: a bad request."""
        if action == "pause":
            CONTROL.change_paused(self.state, True)
        elif action == "resume":
            CONTROL.change_paused(self.state, False)
        elif action == "stop":
            CONTROL.change_stop(self.state)
        elif action in ("dry_run", "watcher_dry_run"):
            # P1-1: an explicit JSON boolean or nothing. A missing value used to toggle (a replayed
            # stale POST could turn real downloads back on) and "false" used to become True.
            desired = payload.get("value")
            if not isinstance(desired, bool):
                raise ValueError(action)
            # the watcher's own switch never touches the pipeline's dry_run
            CONTROL.change_dry_run(self.state, action, desired)
        else:
            return False
        return True

    def log_message(self, *args):
        return


def serve(state):
    Handler.state = state
    auth_mod.SESSIONS.attach(state)
    warn_default_hosts()
    set_effective(state)
    apply_manual_limits()  # QUEUE-DEPTH: a saved "Books converting at once" holds across a restart
    server = BoundedServer(("0.0.0.0", CONFIG.web_port), Handler, CONFIG.max_connections)
    if CONFIG.web_port == 0:
        CONFIG.web_port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True, name="web").start()
    return server

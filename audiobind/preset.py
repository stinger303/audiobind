"""A tracker preset file: a Settings > Watcher convenience, never read for behaviour.

If ``<STATE_DIR>/tracker-preset.json`` (``/config/tracker-preset.json``) exists, the Watcher tab offers
to fill the tracker fields from it. The file is read only when that tab is drawn or the button is
pressed - never at start-up and never by a cycle - and applying it writes exactly the settings keys the
tab's own Save writes, through the very same checks. Nothing in this module touches the network.

The file::

    {"label": "Name shown on the tab", "settings": {"TRACKER_URL": "https://...", ...},
     "categories": {"13": "Audiobooks", "14": "Ebooks"}}

* ``label`` is the preset's own name; the app never names a tracker itself.
* ``settings`` maps ``TRACKER_*`` names to text. An empty value means "leave this field alone". It may be left
  out or empty when the file lists ``categories``: a preset carries fillable settings, a category list, or both.
* Only the fields in ``FILLABLE`` can be filled. The ones that are yours - the session cookie's value,
  VIP / Premium member, the proxy, the home address and the allowed address - are refused with a plain
  message: a file that is shared between people must not carry them.
* ``categories`` is optional when ``settings`` has something to fill: the tracker's own search-category value -> a readable name. When it is there the
  Search category field on the tab is a dropdown (the saved value is the bare key). It is only ever read to draw
  that field; applying a preset does not touch it. Absent or empty = a plain text field.
* The whole file is checked before anything is written. One bad value means no value is saved.

A folder of definitions works the same way: ``<STATE_DIR>/tracker-definitions/*.json`` (``definitions``),
one file per site, each held to ``parse`` and ``FILLABLE`` exactly like the single file. Setup-guide step 4
lists them (``Choose your site``); one unusable file is reported with its message and never hides the others.

One definition ships with the app, in ``definitions/`` beside the ``audiobind`` package (``/app/definitions``
in the image): ``myanonamouse.json``. The listing is the shipped folder first, then the state directory's
own. A file of the same name in the state directory wins over the shipped one, so a stale endpoint can be
corrected there without rebuilding the image. A missing shipped folder is an empty list, never an error.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .config import CONFIG, SETTING_CHOICES, WATCHER_TEXT_CHECKS

PRESET_FILE = "tracker-preset.json"
#: the folder (in the state directory) whose ``*.json`` files are each one site's definition
DEFINITIONS_DIR = "tracker-definitions"
#: the definitions that ship with the app: ``definitions/`` beside the package, so a source checkout and
#: the image (``/app/definitions``) resolve the same way
SHIPPED_DIR = Path(__file__).resolve().parent.parent / "definitions"
MAX_DEFINITIONS = 50
MAX_BYTES = 32 * 1024
MAX_LABEL = 60
MAX_CATEGORIES = 100
MAX_CATEGORY_NAME = 60

#: the file's name for a field -> the settings key the Watcher tab saves it under
FILLABLE = {
    "TRACKER_URL": "tracker_url",
    "TRACKER_COOKIE_NAME": "tracker_cookie_name",
    "TRACKER_SEARCH_PATH": "tracker_search_path",
    "TRACKER_SEARCH_BODY": "tracker_search_body",
    "TRACKER_SEARCH_METHOD": "tracker_search_method",
    "TRACKER_SEARCH_ENCODING": "tracker_search_encoding",
    "TRACKER_SEARCH_CATEGORY": "tracker_search_category",
    "TRACKER_DOWNLOAD_PATH": "tracker_download_path",
    "TRACKER_DOWNLOAD_PARAM": "tracker_download_param",
    "TRACKER_FREELEECH_PARAM": "tracker_freeleech_param",
    "TRACKER_USER_AGENT": "tracker_user_agent",
}
#: every other TRACKER_* name the app reads: personal to one person or one container, so never from a file
PERSONAL = ("TRACKER_SESSION", "TRACKER_VIP", "TRACKER_PROXY", "TRACKER_HOME_IP", "TRACKER_EXPECTED_EGRESS_IP")

#: the field's name on the Watcher tab
LABELS = {
    "tracker_url": "Tracker URL",
    "tracker_cookie_name": "Session cookie name",
    "tracker_search_path": "Search path",
    "tracker_search_body": "Search request body",
    "tracker_search_method": "Search method",
    "tracker_search_encoding": "Search encoding",
    "tracker_search_category": "Search category",
    "tracker_download_path": "Download path",
    "tracker_download_param": "Download parameter",
    "tracker_freeleech_param": "Freeleech parameter",
    "tracker_user_agent": "User-Agent",
}
#: what an untouched field holds: filling it is not "overwriting" anything
BUILT_IN = {"tracker_search_method": "POST", "tracker_search_encoding": "json", "tracker_download_param": "tid"}


@dataclass
class Preset:
    label: str
    #: settings key -> the value to save (already checked; empty values are left out)
    values: dict = field(default_factory=dict)
    #: the tracker's own category value -> readable name (empty = no dropdown)
    categories: dict = field(default_factory=dict)


def path_of(directory=None) -> Path:
    return Path(directory if directory is not None else CONFIG.state_dir) / PRESET_FILE


def _check_value(key: str, raw: str) -> str:
    """The value as the Watcher tab's Save would store it, or ValueError with a plain message."""
    if key in SETTING_CHOICES:
        match = next((c for c in SETTING_CHOICES[key] if c.lower() == raw.strip().lower()), None)
        if match is None:
            raise ValueError(f"{LABELS[key]}: use one of {', '.join(SETTING_CHOICES[key])}")
        return match.upper() if key == "tracker_search_method" else match.lower()
    return WATCHER_TEXT_CHECKS[key][1](raw)


def _check_categories(raw) -> dict:
    """The optional ``categories`` object as {value: name}, or ValueError with a plain message."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("categories must be an object of the tracker's value -> a readable name")
    if len(raw) > MAX_CATEGORIES:
        raise ValueError(f"categories has more than {MAX_CATEGORIES} entries")
    out: dict = {}
    for key, name in raw.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("every category needs a name written as text")
        try:
            value = WATCHER_TEXT_CHECKS["tracker_search_category"][1](key)
        except ValueError:
            raise ValueError("a category value must be one line of plain text") from None
        name = " ".join(name.split())
        if not value or len(name) > MAX_CATEGORY_NAME or any(ord(ch) < 32 for ch in name):
            raise ValueError(f"each category needs a value and a one-line name of at most {MAX_CATEGORY_NAME} characters")
        out[value] = name
    return out


def parse(text: str) -> tuple[Preset | None, str]:
    """(preset, "") for a good file's text, (None, why) for anything else. Never raises."""
    try:
        data = json.loads(text)
    except ValueError:
        return None, "it is not valid JSON"
    if not isinstance(data, dict):
        return None, "it must be a JSON object with a label and settings"
    label = data.get("label")
    if not isinstance(label, str) or not label.strip():
        return None, "it needs a \"label\": the name to show for this preset"
    label = " ".join(label.split())
    if len(label) > MAX_LABEL or any(ord(ch) < 32 for ch in label):
        return None, f"the label must be one line of at most {MAX_LABEL} characters"
    settings = data.get("settings")
    if settings is None:
        settings = {}
    if not isinstance(settings, dict):
        return None, "it needs \"settings\": an object of TRACKER_* fields to fill"
    values: dict = {}
    problems: list[str] = []
    for name, raw in settings.items():
        if name in PERSONAL:
            problems.append(f"{name} is yours to set, so a preset cannot carry it")
        elif name not in FILLABLE:
            problems.append(f"{str(name)[:40]} is not a field a preset can fill")
        elif not isinstance(raw, str):
            problems.append(f"{name} must be text")
        elif raw.strip():
            key = FILLABLE[name]
            try:
                values[key] = _check_value(key, raw)
            except ValueError as exc:
                problems.append(str(exc))
    try:
        categories = _check_categories(data.get("categories"))
    except ValueError as exc:
        problems.append(str(exc))
        categories = {}
    if problems:
        return None, "; ".join(problems[:5]) + (f"; and {len(problems) - 5} more" if len(problems) > 5 else "")
    if not values and not categories:
        if not settings:
            return None, "it needs \"settings\": an object of TRACKER_* fields to fill"
        return None, "every value in it is empty, so there is nothing to fill"
    return Preset(label, values, categories), ""


def _read(path: Path) -> tuple[str | None, str]:
    """(text, "") for a readable UTF-8 file of a sane size, else (None, why) with a short reason."""
    try:
        if not path.exists():
            return None, ""
        if not path.is_file():
            return None, "it is not a file"
        with open(path, "rb") as handle:
            raw = handle.read(MAX_BYTES + 1)
    except OSError:
        return None, "it could not be read"
    if len(raw) > MAX_BYTES:
        return None, f"it is bigger than {MAX_BYTES // 1024} KB"
    try:
        return raw.decode("utf-8"), ""
    except UnicodeDecodeError:
        return None, "it is not UTF-8 text"


def load(directory=None) -> tuple[Preset | None, str]:
    """(None, "") when there is no preset file; (preset, "") for a good one; (None, plain message) for a
    file that cannot be used. Never raises, never writes."""
    text, why = _read(path_of(directory))
    if text is None:
        return None, (f"The tracker preset file cannot be used: {why}." if why else "")
    preset, why = parse(text)
    return preset, ("" if preset else f"The tracker preset file cannot be used: {why}.")


@dataclass
class Definition:
    """One file in a definitions folder: a usable ``preset``, or ``why`` it cannot be used (never both).
    ``shipped`` = it is the file that ships with the app; ``replaces`` = it is the state directory's file of
    the same name, which is used instead of the shipped one."""
    file: str
    preset: Preset | None = None
    why: str = ""
    shipped: bool = False
    replaces: bool = False

    @property
    def label(self) -> str:
        return self.preset.label if self.preset else ""


def definitions_path(directory=None) -> Path:
    return Path(directory if directory is not None else CONFIG.state_dir) / DEFINITIONS_DIR


def _definition(path: Path) -> Definition:
    text, why = _read(path)
    if text is None:
        return Definition(path.name, None, f"{path.name} cannot be used: {why or 'it could not be read'}.")
    preset, why = parse(text)
    if preset is None:
        return Definition(path.name, None, f"{path.name} cannot be used: {why}.")
    return Definition(path.name, preset)


def _is_definition_name(name: str) -> bool:
    return name == Path(name).name and name.lower().endswith(".json") and not name.startswith(".")


def _names(folder: Path) -> list[str]:
    try:
        return sorted(entry.name for entry in folder.iterdir() if _is_definition_name(entry.name))
    except OSError:
        return []


def _listed(folder: Path, name: str) -> Definition:
    try:
        return _definition(folder / name)
    except Exception:  # noqa: BLE001 - listing the other files matters more than one odd entry
        return Definition(name, None, f"{name} cannot be used: it could not be read.")


def definitions(directory=None) -> list[Definition]:
    """Every ``*.json`` file in the shipped folder, then in the state directory's definitions folder, by file
    name: its preset when ``parse`` accepts it, its plain message when it does not. A state-directory file
    with a shipped file's name is used in its place (``replaces``), in the shipped file's position, even when
    it is unusable: the person's file is the one that was meant. Each file goes through ``parse`` alone, so a
    definition is held to exactly what the single preset file is held to. A missing or unreadable folder is an
    empty list, one bad file never hides the others, only the first ``MAX_DEFINITIONS`` of each folder are
    read. Never raises, never writes."""
    own_folder = definitions_path(directory)
    own = _names(own_folder)[:MAX_DEFINITIONS]
    shipped = _names(SHIPPED_DIR)[:MAX_DEFINITIONS]
    out = []
    for name in shipped:
        if name in own:
            found = _listed(own_folder, name)
            found.replaces = True
        else:
            found = _listed(SHIPPED_DIR, name)
            found.shipped = True
        out.append(found)
    out.extend(_listed(own_folder, name) for name in own if name not in shipped)
    return out


def load_definition(name, directory=None) -> tuple[Preset | None, str]:
    """(preset, "") for the named file, else (None, plain message): the state directory's file of that name
    when there is one, else the shipped one - the same file ``definitions`` offers under that name. A name
    that is not a plain ``*.json`` file name is refused without touching the disk."""
    if not isinstance(name, str) or not _is_definition_name(name):
        return None, "That is not the name of a file in the definitions folder."
    path = definitions_path(directory) / name
    if not path.exists() and (SHIPPED_DIR / name).is_file():
        path = SHIPPED_DIR / name
    if not path.is_file():
        return None, f"{name} is not in the definitions folder."
    found = _definition(path)
    return found.preset, found.why


def plan(preset: Preset, current) -> dict:
    """What applying would do, given ``current(key)`` -> the field's value now:
    ``{"fill": [key], "replace": [key], "same": [key]}``. ``fill`` = the field is empty (or built-in),
    ``replace`` = it holds something else that the preset would overwrite, ``same`` = already equal."""
    out: dict = {"fill": [], "replace": [], "same": []}
    for key, value in preset.values.items():
        now = str(current(key) or "").strip()
        if now == value or (key in SETTING_CHOICES and now.lower() == value.lower()):
            out["same"].append(key)
        elif not now or now == BUILT_IN.get(key):
            out["fill"].append(key)
        else:
            out["replace"].append(key)
    return out


def label_of(key: str) -> str:
    return LABELS[key]

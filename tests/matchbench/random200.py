"""AB-RANDOM200: sample catalogue books we do not own, break them the way real rips break, score the matcher.

    python3 -m tests.matchbench.random200 sample            # draw the 200 (live once, then from frame.json)
    python3 -m tests.matchbench.random200 run               # live catalogue -> random200/results.json
    python3 -m tests.matchbench.random200 run --out random200/results-rerun.json
    python3 -m tests.matchbench.random200 run --replay SNAPSHOT --out X   # offline, from a recorded run
    python3 -m tests.matchbench.random200 drift A B         # row-by-row pick comparison of two runs
    python3 -m tests.matchbench.random200 report            # random200/report.md from results + rerun
    python3 -m tests.matchbench.random200 sample --classes I   # separate format-token draw from frame.json

Common flags: ``--seed ab200`` (default), ``--limit N`` (first N rows), ``--classes A,B,...``.

A measurement harness. It changes nothing in ``audiobind/``; it observes the production path:

1. **Sample** (``sample``). A seeded set of keyword probes is sent to the live Audible catalogue through
   the app's own ``catalog._get_json``; every answer is frozen into ``random200/frame.json``. The
   sample is a pure function of (seed, frame, library): works we already have are excluded by ASIN,
   by normalized title+author and by normalized series+position, taken from the LibraForge library
   the capture harness reads (``benchmark-books.json``) plus ``corpus.csv``. Quotas: series of 3+
   volumes (verified by a series lookup, also frozen), non-English editions, abridged editions, and
   standalones / series of two. A second ``sample`` with the frame present makes no request and
   writes the same bytes.
2. **Break** (also ``sample``, written into ``sample.json``). Each work gets exactly one mutation
   class A-H and is synthesized as a *legal input*: a folder path, file names and file durations.
   Pool-side classes add one decoy: B a real sibling volume from the catalogue; C/D/E/G/H a product
   derived from a real one with seeded parameters, marked ``synthetic`` and given a ``ZR...`` ASIN no
   real product has. A decoy rides along with every non-empty live search answer (never with an
   empty one, so the keyword fallback still runs exactly when it would), and Audnex lookups of a
   synthetic ASIN get a record derived the same way.
3. **Score** (``run``). Each row is laid out as real folders and empty files in its own temp root,
   named by ``units.discover_units`` and decided by ``pipeline.audit_unit``; only ffprobe is stood in
   for (the synthesized durations). The decision is ``process_unit``'s rule (as docs/match-replay.py
   restates it). Verdicts: C exact ASIN, E same work another edition (lf_bench.same_book), W wrong
   book, N nothing chosen.

Every URL is answered once per run (the first live answer is reused for the rest of the run) and
recorded; ``--replay`` re-decides from that record offline and must write the same bytes, which
separates harness nondeterminism from catalogue drift.
"""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import random
import re
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from audiobind import __version__, catalog, config, ingest, matching, pipeline, units  # noqa: E402
from audiobind.catalog import Product  # noqa: E402
from audiobind.probe import Probe  # noqa: E402

from . import bench  # noqa: E402

DATA = HERE / "random200"
FRAME = DATA / "frame.json"
SAMPLE = DATA / "sample.json"
RESULTS = DATA / "results.json"
RERUN = DATA / "results-rerun.json"
REPORT = DATA / "report.md"
FORMAT_SAMPLE = DATA / "sample-i.json"
FORMAT_RESULTS = DATA / "results-i.json"
FORMAT_IDENTITY = DATA / "results-i-identity.json"
FORMAT_REPORT = DATA / "report-i.md"
#: the library the capture harness reads (/opt/data/ab-bench/capture_misses.py: BOOKS)
LIBRARY_BOOKS = Path("/opt/data/ab-bench/libraforge/benchmark-books.json")
CORPUS = HERE / "corpus.csv"
REGION = "us"
DEFAULT_SEED = "ab200"
FORMAT_SEED = "ab200-title-fmt"
SCHEMA = 1

CLASSES = {
    "A": "runtime_off",
    "B": "sibling_volume",
    "C": "edition_decoy",
    "D": "abridged_present",
    "E": "exact_subtitle_decoy",
    "F": "author_noise",
    "G": "production_mismatch",
    "H": "near_duplicate_title",
    "I": "library_format_token",
}
FORMAT_SUFFIXES = {"space-separated": " {}", "dot-attached": ".{}", "bracketed": " [{}]"}
PER_CLASS = 25
#: bucket quotas; the brief's minimums are series3 >= 60, non-english >= 15, abridged >= 15
QUOTAS = {"abridged": 20, "non-english": 20, "series3": 70, "rest": 90}
BUCKET_ORDER = ("series3", "non-english", "abridged", "standalone", "series2")
SYNTHETIC_PREFIX = "ZR"
HAND_WRITTEN = "<!-- hand-written analysis below: `report` keeps everything after this line -->"

# ------------------------------------------------------------------------------- the frame
#: response groups for the frame probes: the matcher's own plus product_attrs (format_type, content_type)
FRAME_GROUPS = "product_desc,media,series,contributors,product_attrs,product_extended_attrs"
SORTS = ("Relevance", "BestSellers", "AvgRating", "-ReleaseDate", "ReleaseDate")
EN_WORDS = (
    "river", "night", "house", "war", "love", "dark", "city", "king", "girl", "secret", "fire", "blood",
    "winter", "summer", "island", "garden", "storm", "shadow", "light", "death", "heart", "road", "sea",
    "mountain", "forest", "queen", "stone", "silver", "gold", "iron", "glass", "bone", "star", "moon",
    "sun", "ghost", "wolf", "dragon", "witch", "lake", "bridge", "train", "letter", "promise", "lost",
    "last", "first", "little", "wild", "silent", "broken", "hidden", "burning", "frozen", "empire",
    "kingdom", "crown", "sword", "murder", "lie", "truth", "memory", "dream", "daughter", "son",
    "mother", "father", "sister", "brother", "wife", "husband", "friend", "stranger", "doctor",
    "soldier", "spy", "hunter", "thief", "keeper", "maker", "song", "dance", "music", "paper", "book",
    "library", "school", "village", "farm", "valley", "desert", "ocean", "harbor", "station", "hotel",
    "street", "window", "door", "key", "clock", "time", "year", "day", "morning", "evening", "midnight",
    "spring", "autumn", "rain", "snow", "wind", "thunder", "flame", "ash", "dust", "salt", "sugar",
    "honey", "wine", "bread", "table", "chair", "mirror", "painting", "portrait", "map", "journey",
    "voyage", "return", "escape", "rescue", "hope", "faith", "grace", "mercy", "justice", "revenge",
    "honor", "glory", "power", "money", "business", "habit", "mind", "brain", "body", "health",
    "history", "science", "space", "planet", "machine", "code", "game", "team", "leader", "life",
)
FOREIGN_WORDS = (
    ("german", ("liebe", "nacht", "haus", "zeit", "herz", "welt", "mord", "tod", "kinder", "sommer")),
    ("spanish", ("amor", "noche", "vida", "muerte", "casa", "mujer", "historia", "corazon")),
    ("french", ("amour", "nuit", "vie", "mort", "femme", "maison", "histoire", "coeur")),
    ("italian", ("amore", "notte", "vita", "morte", "storia", "donna")),
)
N_EN_PROBES = 50
N_FOREIGN_PROBES = 14
N_ABRIDGED_PROBES = 10
MAX_PAGE = 10
#: what a sampled book must be: a real audiobook product of believable length with an author
MIN_MINUTES, MAX_MINUTES = 60, 6000
BOOK_DELIVERY = ("SinglePartBook", "MultiPartBook")
#: the raw Audible keys kept in the frame (what Product.from_audible and the sampler read)
FRAME_KEYS = (
    "asin", "title", "subtitle", "authors", "narrators", "series", "runtime_length_min", "language",
    "release_date", "publisher_name", "format_type", "content_type", "content_delivery_type",
)
STOPWORDS = frozenset("a an and the of in on at to for from with by or is my your his her our their".split())


def rng(seed: str, *parts) -> random.Random:
    """A seeded generator per purpose: str seeds hash with sha512, the same in every process."""
    return random.Random(":".join([seed, *map(str, parts)]))


def trim_product(raw: dict) -> dict:
    out = {k: raw[k] for k in FRAME_KEYS if k in raw and raw[k] not in (None, "", [])}
    for key in ("authors", "narrators"):
        if key in out:
            out[key] = [{"name": a["name"]} for a in out[key] if isinstance(a, dict) and a.get("name")]
    if "series" in out:
        out["series"] = [{k: s[k] for k in ("asin", "title", "sequence") if s.get(k)}
                         for s in out["series"] if isinstance(s, dict)]
    return out


def search_url(**params) -> str:
    base = {"num_results": 50, "products_sort_by": "Relevance", "response_groups": FRAME_GROUPS}
    base.update({k: v for k, v in params.items() if v not in (None, "")})
    return catalog.AUDIBLE + "?" + urllib.parse.urlencode(base)


class Frame:
    """URL -> trimmed product list. Answered from frame.json; a URL it lacks is fetched live once through
    catalog._get_json (the app's own access: politeness gap, backoff, validation) and kept."""

    def __init__(self, path: Path = FRAME, offline: bool = False):
        self.path = path
        self.offline = offline
        self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        self.data.setdefault("responses", {})
        self.fetched: list[str] = []

    def get(self, url: str) -> list[dict] | None:
        responses = self.data["responses"]
        if url not in responses:
            if self.offline:
                raise SystemExit(f"frame.json lacks {url} and --offline was given")
            payload = catalog._get_json(url)
            products = payload.get("products") or [] if isinstance(payload, dict) else None
            responses[url] = None if products is None else [trim_product(p) for p in products
                                                            if isinstance(p, dict)]
            self.fetched.append(url)
        return responses[url]

    def save(self, seed: str) -> None:
        self.data["_doc"] = ("AB-RANDOM200 sampling frame: live Audible catalogue answers (trimmed) for the "
                             "seeded probes and series lookups; written by `random200 sample`.")
        self.data["seed"] = seed
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=0, sort_keys=True, ensure_ascii=False) + "\n",
                             encoding="utf-8")


def probe_plan(seed: str) -> list[dict]:
    """The frame's keyword probes, from the seed alone."""
    r = rng(seed, "probes")
    plan = []
    for word in r.sample(EN_WORDS, N_EN_PROBES):
        plan.append({"keywords": word, "products_sort_by": r.choice(SORTS), "page": r.randint(1, MAX_PAGE)})
    pairs = [(lang, w) for lang, words in FOREIGN_WORDS for w in words]
    for _lang, word in r.sample(pairs, N_FOREIGN_PROBES):
        plan.append({"keywords": word, "products_sort_by": r.choice(SORTS[:3]), "page": r.randint(1, 4)})
    for word in r.sample(EN_WORDS, N_ABRIDGED_PROBES):
        plan.append({"keywords": f"abridged {word}", "products_sort_by": "Relevance", "page": 1})
    return plan


# ----------------------------------------------------------------------------- the library
def norm(text: str) -> str:
    """lf_bench.norm: lowercase, bracket groups dropped, punctuation to spaces."""
    s = (text or "").lower()
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return " ".join(s.split())


def norm_pos(pos) -> str:
    try:
        return f"{float(str(pos).strip()):g}"
    except ValueError:
        return norm(str(pos))


LANGUAGE_ALIASES = {
    "en": "english", "eng": "english",
    "de": "german", "deu": "german", "ger": "german",
    "es": "spanish", "spa": "spanish",
    "fr": "french", "fra": "french", "fre": "french",
    "it": "italian", "ita": "italian",
}


def normalized_language(value: str | None) -> str:
    language = (value or "").strip().casefold()
    if language in {"und", "undetermined", "unknown", "mul", "zxx"}:
        return ""
    return LANGUAGE_ALIASES.get(language, language)


def library_language() -> str:
    """Use the sole known language in the same LibraForge export used for exclusions."""
    try:
        books = json.loads(LIBRARY_BOOKS.read_bytes())["books"]
    except FileNotFoundError:
        return ""
    languages = {normalized_language((book.get("tags") or {}).get("language")) for book in books}
    languages.discard("")
    return languages.pop() if len(languages) == 1 else ""


def owned_library() -> tuple[dict, dict]:
    """(exclusion keys, provenance) from the LibraForge library and corpus.csv."""
    asins: set[str] = set()
    title_author: set[tuple[str, str]] = set()
    series_pos: set[tuple[str, str]] = set()

    def add_ta(title: str, authors: list[str]) -> None:
        t = norm(title)
        if not t:
            return
        heads = {t, norm(title.split(":", 1)[0])}
        for a in authors:
            if norm(a):
                for head in heads:
                    title_author.add((head, norm(a)))

    raw = LIBRARY_BOOKS.read_bytes()
    books = json.loads(raw)["books"]
    for b in books:
        ans = b.get("answer") or {}
        if ans.get("asin"):
            asins.add(ans["asin"].upper())
        authors = [a.strip() for a in (ans.get("authors") or "").split(",") if a.strip()]
        add_ta(ans.get("title") or "", authors)
        tags = b.get("tags") or {}
        add_ta(tags.get("album") or tags.get("title") or "",
               [tags.get("artist") or "", tags.get("album_artist") or ""])
        for pair in ans.get("series") or []:
            if isinstance(pair, (list, tuple)) and len(pair) == 2 and pair[0]:
                series_pos.add((norm(pair[0]), norm_pos(pair[1])))
    corpus_bytes = CORPUS.read_bytes()
    corpus = list(csv.DictReader(corpus_bytes.decode("utf-8").splitlines()))
    for row in corpus:
        for key in ("db_asin", "pin"):
            if row.get(key):
                asins.add(row[key].upper())
        add_ta(row.get("rec_title") or "", [row.get("rec_author") or ""])
    provenance = {
        "library": str(LIBRARY_BOOKS),
        "library_sha256": hashlib.sha256(raw).hexdigest(),
        "library_books": len(books),
        "corpus": "tests/matchbench/corpus.csv",
        "corpus_sha256": hashlib.sha256(corpus_bytes).hexdigest(),
        "excluded_asins": len(asins),
        "excluded_title_author_keys": len(title_author),
        "excluded_series_position_keys": len(series_pos),
    }
    return {"asins": asins, "ta": title_author, "sp": series_pos}, provenance


def owned(raw: dict, keys: dict) -> str:
    """Why this product is a work we already have, or ""."""
    if raw["asin"].upper() in keys["asins"]:
        return "asin"
    t = norm(raw.get("title", ""))
    heads = {t, norm(raw.get("title", "").split(":", 1)[0])}
    for a in raw.get("authors") or []:
        if any((h, norm(a["name"])) in keys["ta"] for h in heads if h):
            return "title+author"
    for s in raw.get("series") or []:
        if s.get("title") and (norm(s["title"]), norm_pos(s.get("sequence", ""))) in keys["sp"]:
            return "series+position"
    return ""


def legal(raw: dict) -> bool:
    """A real audiobook of believable length, with an author and a title made of words."""
    try:
        minutes = float(raw.get("runtime_length_min") or 0)
    except (TypeError, ValueError):
        return False
    return (raw.get("content_type") == "Product" and raw.get("content_delivery_type") in BOOK_DELIVERY
            and MIN_MINUTES <= minutes <= MAX_MINUTES and bool(raw.get("authors"))
            and bool(re.search(r"[^\W\d_]", raw.get("title", ""))) and bool(raw.get("language")))


def numeric_seq(seq) -> float | None:
    text = str(seq or "").strip()
    return float(text) if re.fullmatch(r"\d{1,3}(?:\.\d+)?", text) else None


def series_volumes(frame: Frame, raw: dict) -> list[dict]:
    """Every catalogue volume of ``raw``'s first series found by a series keyword search (the same
    request catalog.series_products makes), as {asin, position, raw}; the answer's own included."""
    s = raw["series"][0]
    url = search_url(keywords=s["title"], author=raw["authors"][0]["name"], page=0)
    found = frame.get(url) or []
    volumes = {raw["asin"]: {"asin": raw["asin"], "position": numeric_seq(s.get("sequence")), "raw": raw}}
    for p in found:
        for entry in p.get("series") or []:
            if s.get("asin"):
                same = entry.get("asin") == s["asin"]
            else:
                same = norm(entry.get("title")) == norm(s["title"])
            pos = numeric_seq(entry.get("sequence"))
            if same and pos is not None and p["asin"] not in volumes:
                volumes[p["asin"]] = {"asin": p["asin"], "position": pos, "raw": p}
    return sorted(volumes.values(),
                  key=lambda v: (v["position"] if v["position"] is not None else -1, v["asin"]))


# ------------------------------------------------------------------------------ the sample
def work_keys(raw: dict) -> set:
    keys = {("ta", norm(raw["title"]), norm(raw["authors"][0]["name"]))}
    for s in raw.get("series") or []:
        if s.get("title"):
            keys.add(("sp", norm(s["title"]), norm_pos(s.get("sequence", ""))))
    return keys


def eligible_products(seed: str, frame: Frame, keys: dict) -> tuple[list[dict], dict, Counter]:
    products: dict[str, dict] = {}
    for probe in probe_plan(seed):
        for p in frame.get(search_url(**probe)) or []:
            products.setdefault(p["asin"], p)
    stats = Counter(frame_products=len(products))
    eligible = []
    for asin in sorted(products):
        raw = products[asin]
        if not legal(raw):
            stats["not a legal book"] += 1
            continue
        why = owned(raw, keys)
        if why:
            stats[f"owned ({why})"] += 1
            continue
        eligible.append(raw)
    stats["eligible"] = len(eligible)
    return eligible, products, stats


def draw(seed: str, frame: Frame, keys: dict) -> tuple[list[dict], dict]:
    """The sampled works, bucketed, and the counts behind them."""
    eligible, products, stats = eligible_products(seed, frame, keys)
    order = list(eligible)
    rng(seed, "draw").shuffle(order)
    left = dict(QUOTAS)
    taken, seen = [], set()
    for raw in order:
        if not any(left.values()):
            break
        if work_keys(raw) & seen:
            stats["duplicate work"] += 1
            continue
        lang = (raw.get("language") or "").lower()
        bucket, volumes = "", []
        series = raw.get("series") or []
        if raw.get("format_type") == "abridged":
            bucket = "abridged" if left["abridged"] else ""
        elif lang != "english":
            bucket = "non-english" if left["non-english"] else ""
        elif series:
            if numeric_seq(series[0].get("sequence")) is None or not (left["series3"] or left["rest"]):
                stats["series position not numeric" if left["series3"] or left["rest"] else "quota full"] += 1
                continue
            volumes = series_volumes(frame, raw)
            positions = {v["position"] for v in volumes if v["position"] is not None}
            if len(positions) >= 3 and left["series3"]:
                bucket = "series3"
            elif len(positions) == 2 and left["rest"]:
                bucket = "series2"
            else:
                stats["series lookup found one volume" if len(positions) < 2 else "quota full"] += 1
                continue
        else:
            bucket = "standalone" if left["rest"] else ""
        if not bucket:
            stats["quota full"] += 1
            continue
        left["rest" if bucket in ("standalone", "series2") else bucket] -= 1
        seen |= work_keys(raw)
        taken.append({"raw": raw, "bucket": bucket, "volumes": volumes})
    stats["sampled"] = len(taken)
    for name, n in left.items():
        if n:
            stats[f"quota short: {name}"] = n
    return taken, {"eligible": eligible, "products": products, "stats": dict(sorted(stats.items()))}


def siblings(item: dict) -> list[dict]:
    """Real sibling volumes 1-3 positions away, legal books only."""
    raw = item["raw"]
    pos = numeric_seq(raw["series"][0].get("sequence")) if raw.get("series") else None
    if pos is None:
        return []
    return [v for v in item["volumes"]
            if v["asin"] != raw["asin"] and v["position"] is not None and 1 <= abs(v["position"] - pos) <= 3
            and legal(v["raw"])]


def assign_classes(seed: str, taken: list[dict]) -> None:
    r = rng(seed, "classes")
    pool = sorted(taken, key=lambda t: t["raw"]["asin"])
    r.shuffle(pool)
    b_ok = [t for t in pool if t["bucket"] in ("series3", "series2") and siblings(t)]
    b_ok.sort(key=lambda t: t["bucket"] != "series3")  # series of 3+ first, then series of two
    for t in b_ok[:PER_CLASS]:
        t["class"] = "B"
    rest = [t for t in pool if "class" not in t]
    for cls in ("D", "A", "C", "E", "F", "G", "H"):
        fits = [t for t in rest if not (cls == "D" and t["bucket"] == "abridged")]
        for t in fits[:PER_CLASS]:
            t["class"] = cls
        rest = [t for t in rest if "class" not in t]
    for t in rest:  # only when a quota was short: never padded, these rows are dropped
        t["class"] = ""


def synthetic_asin(seed: str, row_key: str, cls: str) -> str:
    digest = hashlib.sha256(f"{seed}:{row_key}:{cls}".encode()).digest()
    return SYNTHETIC_PREFIX + base64.b32encode(digest).decode()[:8]


def fs_name(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("/", "-").replace("\0", "")).strip(" .")


def author_variant(author: str, narrator: str, r: random.Random) -> tuple[str, str]:
    """F: dotted/undotted initials, a missing middle name, or the narrator appended."""
    options = []
    if re.search(r"\b[A-Z]\.", author):
        # "J.R.R. Tolkien" -> "JRR Tolkien", "George R. R. Martin" -> "George RR Martin",
        # "Joseph J. Ellis" -> "Joseph J Ellis": initial-only tokens lose their dots, adjacent ones merge
        tokens, merged = author.split(), []
        for token in tokens:
            initials = re.fullmatch(r"(?:[A-Z]\.)+", token)
            if initials and merged and merged[-1][1]:
                merged[-1] = (merged[-1][0] + token.replace(".", ""), True)
            else:
                merged.append((token.replace(".", "") if initials else token, bool(initials)))
        options.append(("initials undotted", " ".join(t for t, _ in merged)))
    elif re.search(r"\b[A-Z]\b", author):
        options.append(("initials dotted", re.sub(r"\b([A-Z])\b(?!\.)", r"\1.", author)))
    parts = author.split()
    if len(parts) >= 3:
        options.append(("middle name missing", f"{parts[0]} {parts[-1]}"))
    if narrator and narrator != author:
        options.append(("narrator appended", f"{author}, {narrator}"))
    if not options:
        options.append(("narrator appended", f"{author}, Full Cast"))
    return r.choice(options)


def replace_one_word(title: str, words: list[str], r: random.Random) -> str:
    tokens = title.split()
    idx = [i for i, t in enumerate(tokens) if re.fullmatch(r"[A-Za-z]{3,}", t) and t.lower() not in STOPWORDS]
    i = r.choice(idx or list(range(len(tokens))))
    old = tokens[i]
    new = r.choice([w for w in words if w.lower() != old.lower().strip(",.:;!?")])
    tokens[i] = new.capitalize() if old[:1].isupper() else new
    return " ".join(tokens)


def make_decoy(seed: str, item: dict, r: random.Random, pools: dict) -> tuple[dict | None, dict]:
    """The one decoy this row's class puts in the pool: (Audible-shaped raw product, recipe)."""
    raw, cls = item["raw"], item["class"]
    minutes = float(raw["runtime_length_min"])
    title, author = raw["title"], raw["authors"][0]["name"]
    if cls in ("A", "F"):
        return None, {}
    if cls == "B":
        sib = r.choice(siblings(item))
        pos = numeric_seq(raw["series"][0]["sequence"])
        return sib["raw"], {"kind": "real sibling volume", "distance": abs(sib["position"] - pos),
                            "position": sib["position"]}
    donors = [d for d in pools["english"] if norm(d["authors"][0]["name"]) != norm(author)]
    donor = r.choice(donors)
    decoy = {"asin": synthetic_asin(seed, raw["asin"], cls), "authors": raw["authors"],
             "language": raw.get("language", "english"), "format_type": "unabridged",
             "content_type": "Product", "content_delivery_type": "SinglePartBook",
             "narrators": donor.get("narrators") or [], "publisher_name": donor.get("publisher_name", "")}
    if raw.get("subtitle"):
        decoy["subtitle"] = raw["subtitle"]
    if cls == "C":
        kind = r.choice(("complete edition", "translated title", "unabridged marker"))
        if kind == "complete edition":
            factor = r.uniform(1.3, 1.8)
            decoy["title"] = f"{title}: The Complete Edition"
        elif kind == "translated title":
            foreign = r.choice(pools["foreign"])
            factor = r.uniform(0.95, 1.2)
            decoy["title"] = f"{foreign['title']} [{title}]"
            decoy["language"] = foreign["language"]
            decoy.pop("subtitle", None)
        else:
            factor = r.uniform(0.97, 1.03)
            decoy["title"] = f"{title} (Unabridged)"
        recipe = {"kind": kind, "runtime_factor": round(factor, 3)}
    elif cls == "D":
        factor = r.uniform(0.40, 0.60)
        decoy["title"], decoy["format_type"] = title, "abridged"
        recipe = {"kind": "same title, abridged", "runtime_factor": round(factor, 3)}
    elif cls == "E":
        factor = float(donor["runtime_length_min"]) / minutes
        decoy.update(title=donor["title"], subtitle=title, authors=donor["authors"],
                     language=donor.get("language", "english"))
        recipe = {"kind": "different work, subtitle = the answer's title", "donor": donor["asin"]}
    elif cls == "G":
        marker = r.choice((" [Dramatized Adaptation]", " (Full Cast)", " (Graphic Audio)"))
        factor = r.uniform(0.6, 1.1)
        decoy["title"] = title + marker
        if "Full Cast" not in marker:
            decoy["publisher_name"] = "Graphic Audio LLC"
        recipe = {"kind": marker.strip(" []()"), "runtime_factor": round(factor, 3)}
    else:  # H
        same_author = r.random() < 0.5
        factor = float(donor["runtime_length_min"]) / minutes
        decoy["title"] = replace_one_word(title, pools["words"], r)
        decoy.pop("subtitle", None)
        if not same_author:
            decoy["authors"] = donor["authors"]
        recipe = {"kind": "one word away", "same_author": same_author, "donor": donor["asin"]}
    decoy["runtime_length_min"] = max(1, round(minutes * factor))
    recipe["synthetic"] = True
    return decoy, recipe


def make_query(item: dict, r: random.Random) -> dict:
    """The scanned book: a folder, file names and file durations. Nothing else reaches the matcher."""
    raw, cls = item["raw"], item["class"]
    title = fs_name(raw["title"])
    author = raw["authors"][0]["name"]
    narrator = (raw.get("narrators") or [{}])[0].get("name", "")
    variant = ""
    if cls == "F":
        variant, author = author_variant(author, narrator, r)
    author = fs_name(author)
    shapes = ("author/title", "author - title")
    if cls == "B":
        shapes = ("author/series/NN - title", "author - series NN - title", "author - title")
    shape = r.choice(shapes)
    if shape.startswith("author - series") or shape.startswith("author/series"):
        series = fs_name(raw["series"][0]["title"])
        pos = numeric_seq(raw["series"][0]["sequence"])
        nn = f"{int(pos):02d}" if pos == int(pos) else f"{pos:g}"
        rel = (f"{author}/{series}/{nn} - {title}" if shape.startswith("author/")
               else f"{author} - {series} {nn} - {title}")
    else:
        rel = f"{author}/{title}" if shape == "author/title" else f"{author} - {title}"
    minutes = float(raw["runtime_length_min"])
    if cls == "A":
        factor = 1 + r.choice((-1, 1)) * r.uniform(0.04, 0.08)
    else:
        factor = 1 + r.uniform(-0.01, 0.01)
    total = minutes * 60 * factor
    if r.random() < 0.35:
        names = [f"{title}.m4b"]
    else:
        n = r.randint(2, max(2, min(40, int(minutes // 30))))
        names = [f"{title} - {i:02d}.mp3" for i in range(1, n + 1)]
    weights = [r.uniform(0.8, 1.2) for _ in names]
    files = [{"name": name, "seconds": round(total * w / sum(weights), 3)} for name, w in zip(names, weights)]
    query = {"shape": shape, "folder": rel, "files": files,
             "minutes": round(sum(f["seconds"] for f in files) / 60, 2), "runtime_factor": round(factor, 4)}
    if variant:
        query["author_variant"] = variant
    return query


def answer_fields(item: dict) -> dict:
    raw = item["raw"]
    series = (raw.get("series") or [{}])[0]
    positions = {v["position"] for v in item["volumes"] if v["position"] is not None}
    return {
        "asin": raw["asin"], "title": raw["title"], "subtitle": raw.get("subtitle", ""),
        "author": raw["authors"][0]["name"], "authors": [a["name"] for a in raw["authors"]],
        "narrators": [n["name"] for n in raw.get("narrators") or []],
        "series": series.get("title", ""), "position": series.get("sequence", ""),
        "series_volumes_found": len(positions) if item["volumes"] else None,
        "minutes": float(raw["runtime_length_min"]), "language": raw.get("language", ""),
        "format": raw.get("format_type", ""),
    }


def build_sample(seed: str, offline: bool = False) -> tuple[dict, Frame]:
    frame = Frame(offline=offline)
    keys, library = owned_library()
    taken, info = draw(seed, frame, keys)
    assign_classes(seed, taken)
    dropped = [t for t in taken if not t["class"]]
    taken = [t for t in taken if t["class"]]
    sampled = {t["raw"]["asin"] for t in taken}
    english = [p for p in info["eligible"] if p["asin"] not in sampled and p.get("language") == "english"
               and p.get("format_type") != "abridged"]
    foreign = [p for p in info["eligible"] if p["asin"] not in sampled and p.get("language") != "english"]
    words = sorted({w.lower() for p in info["products"].values() for w in p.get("title", "").split()
                    if re.fullmatch(r"[A-Za-z]{4,}", w) and w.lower() not in STOPWORDS})
    pools = {"english": english, "foreign": foreign, "words": words}
    rng(seed, "order").shuffle(taken)
    rows = []
    for i, item in enumerate(taken, 1):
        r = rng(seed, "row", item["raw"]["asin"])
        decoy, recipe = make_decoy(seed, item, r, pools)
        row = {
            "id": f"r{i:03d}", "bucket": item["bucket"], "class": item["class"],
            "class_name": CLASSES[item["class"]], "answer": answer_fields(item),
            "query": make_query(item, r), "decoy": None,
        }
        if decoy is not None:
            row["decoy"] = {"asin": decoy["asin"], "synthetic": bool(recipe.get("synthetic")),
                            "recipe": recipe, "insert_at": r.randint(0, 9), "raw": decoy}
        rows.append(row)
    sample = {
        "_doc": "AB-RANDOM200 sample: 200 catalogue works we do not own, each with one mutation class A-H.",
        "schema": SCHEMA, "seed": seed, "library": library, "frame": {
            "file": "tests/matchbench/random200/frame.json", "probes": len(probe_plan(seed)),
            "responses": len(frame.data["responses"]), **info["stats"]},
        "quotas": QUOTAS, "per_class": PER_CLASS, "rows_dropped_unassigned": len(dropped),
        "buckets": dict(sorted(Counter(r["bucket"] for r in rows).items())),
        "classes": dict(sorted(Counter(r["class"] for r in rows).items())),
        "rows": rows,
    }
    return sample, frame


def build_format_sample(seed: str) -> dict:
    """Draw class I independently from the existing frozen catalogue probes."""
    frame = Frame(offline=True)
    keys, library = owned_library()
    eligible, _, stats = eligible_products(DEFAULT_SEED, frame, keys)
    pool = [p for p in eligible if p["language"] == "english" and not p.get("series")
            and p.get("format_type") == "unabridged"
            and units.author_like(units.clean(fs_name(p["authors"][0]["name"]))) >= 0.3]
    rng(seed, "draw").shuffle(pool)
    # Generic cleanup already drops MP3, so it cannot exercise TITLE-FMT.
    tokens = [t for t in units._FORMAT_TOKENS.split("|") if units.clean(t) == t]
    taken, seen = [], set()
    for raw in pool:
        work = work_keys(raw)
        if seen & work:
            continue
        seen |= work
        taken.append(raw)
        if len(taken) == PER_CLASS:
            break
    if len(taken) != PER_CLASS:
        raise ValueError(f"class I needs {PER_CLASS} distinct works, found {len(taken)}")

    rows = []
    for i, raw in enumerate(taken, 1):
        title = fs_name(raw["title"])
        author = fs_name(raw["authors"][0]["name"])
        # The scanner uses the first ' by ' as the separator and requires a hyphen-free author.
        if re.search(r"\s+by\s+", title, re.I) or "-" in author:
            continue
        r = rng(seed, "row", raw["asin"])
        shape = r.choice(tuple(FORMAT_SUFFIXES))
        token = r.choice(tokens)
        suffix = FORMAT_SUFFIXES[shape].format(token.upper() if shape == "bracketed" else token)
        # A loose file gives the scanner a real extension to remove before it sees the title token.
        name = f"{title}{suffix} by {author}.mp3"
        minutes = float(raw["runtime_length_min"])
        rows.append({
            "id": f"i{i:03d}", "bucket": "standalone", "class": "I", "class_name": CLASSES["I"],
            "answer": answer_fields({"raw": raw, "volumes": []}), "decoy": None,
            "query": {"shape": "title by author", "folder": "",
                      "files": [{"name": name, "seconds": minutes * 60}],
                      "minutes": minutes, "runtime_factor": 1,
                      "format_shape": shape, "format_suffix": suffix},
        })
    return {
        "_doc": ("AB-RANDOM200 class I: English unabridged standalones with trailing library title "
                 "format tokens."),
        "schema": SCHEMA, "seed": seed, "library": library,
        "frame": {"file": "tests/matchbench/random200/frame.json", "probe_seed": DEFAULT_SEED,
                  "probes": len(probe_plan(DEFAULT_SEED)), "responses": len(frame.data["responses"]),
                  **stats},
        "drawn": len(taken), "rows_dropped_name_collision": len(taken) - len(rows),
        "buckets": {"standalone": len(rows)}, "classes": {"I": len(rows)}, "rows": rows,
    }


def dump(obj) -> str:
    return json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


# ------------------------------------------------------------------------------- the run
CTX = threading.local()


class RowContext:
    def __init__(self, row: dict):
        self.row = row
        decoy = row.get("decoy")
        self.decoy = Product.from_audible(decoy["raw"]) if decoy else None
        self.insert_at = decoy["insert_at"] if decoy else 0
        self.decoy_served = 0
        self.searches = 0
        self.faults = 0
        self.pool: list[str] = []
        self.ranked: list[dict] = []
        self.best: dict | None = None


def audnex_record(raw: dict) -> dict:
    """The Audnex-shaped record for a synthetic decoy, derived from its Audible-shaped one."""
    rec = {"asin": raw["asin"], "title": raw["title"], "subtitle": raw.get("subtitle", ""),
           "authors": raw.get("authors", []), "narrators": raw.get("narrators", []),
           "runtimeLengthMin": raw["runtime_length_min"], "language": raw.get("language", ""),
           "publisherName": raw.get("publisher_name", ""), "formatType": raw.get("format_type", "")}
    if raw.get("series"):
        rec["seriesPrimary"] = {"name": raw["series"][0].get("title", ""),
                                "position": raw["series"][0].get("sequence", "")}
    return rec


class RunCatalog:
    """Stands in for catalog._get_json for one run. A real URL is answered live through the real
    _get_json (or from ``replay``), trimmed as the frozen bench trims it, and the first answer is reused
    for the rest of the run. A synthetic ASIN's Audnex record comes from the sample."""

    def __init__(self, real, synthetic: dict[str, dict], replay: dict | None):
        self.real, self.synthetic, self.replay = real, synthetic, replay
        self.memo: dict[str, object] = {}
        self.lock = threading.Lock()
        self.misses: list[str] = []

    def __call__(self, url: str, *args, **kwargs):
        m = re.search(r"/books/(" + SYNTHETIC_PREFIX + r"[A-Z0-9]{8})", url)
        if m:
            raw = self.synthetic.get(m.group(1))
            return None if raw is None or "/chapters" in url else audnex_record(raw)
        with self.lock:
            if url in self.memo:
                return self.memo[url]
        if self.replay is not None:
            if url in self.replay:
                payload = self.replay[url]
            else:
                payload = None
                with self.lock:
                    self.misses.append(url)
        else:
            payload = bench.trim(url, self.real(url, *args, **kwargs))
        with self.lock:
            payload = self.memo.setdefault(url, payload)
        ctx = getattr(CTX, "row", None)
        if ctx is not None and payload is None and url.startswith(catalog.AUDIBLE + "?"):
            ctx.faults += 1
        return payload


def _offline(*_a, **_k):
    raise RuntimeError("random200 --replay is offline: something tried to open a URL")


def entry_fields(e: dict) -> dict:
    p = e["product"]
    over = e.get("runtime_over")
    return {
        "asin": p.asin, "title": p.title, "subtitle": p.subtitle, "authors": list(p.authors or []),
        "hours": p.hours, "series": p.series, "sequence": p.sequence, "language": p.language,
        "score": e["score"], "rank_score": e.get("rank_score"), "title_sim": e["title_sim"],
        "author_sim": e["author_sim"], "whole_sim": round(e.get("whole_sim", 0.0), 3),
        "runtime_delta_pct": e.get("runtime_delta_pct"), "language_penalized": e.get("language_penalized"),
        "knockoff": e.get("knockoff"), "corroborated": e.get("corroborated"),
        "unwanted_production": e.get("unwanted_production"),
        "edition_conflict": e.get("edition_conflict") or "",
        "veto": e.get("veto") or "", "collection_conflict": bool(e.get("collection_conflict")),
        "runtime_conflict": e.get("runtime_conflict"), "runtime_over": over["product"].asin if over else "",
    }


RANK_PARTS = ("conflict", "rank score", "production", "raw title", "runtime gap")


def deciding_signal(ctx: RowContext, match, answer: str) -> tuple[str, str]:
    """(signal, detail): what put the pick ahead of the answer, or why nothing was chosen."""
    if answer not in ctx.pool:
        return "retrieval", "answer never in the candidate pool"
    if not ctx.ranked:
        return "retrieval", "no ranking was made"
    ans = next(e for e in ctx.ranked if e["product"].asin == answer)
    best = ctx.best
    if not match.asin:
        if best is ans:
            return "title floor", match.rejected or "the answer ranked first and was rejected"
        return "title floor", f"a rival ranked first and was rejected: {match.rejected}"
    if best is not ctx.ranked[0]:
        if ans is ctx.ranked[0]:
            return "corroboration", ("Audnex contradicted the answer, which ranked first; "
                                     "a corroborated rival won")
        return "corroboration", "Audnex promoted a corroborated rival over the leader"
    over = best.get("runtime_over")
    if over is not None and matching._base_rank_key(best) < matching._base_rank_key(ans):
        return "runtime", (f"runtime rank lift: the pick ({best['product'].hours}h) was lifted over "
                           f"{over['product'].asin} ({over['product'].hours}h)")
    a_key, b_key = matching._base_rank_key(ans), matching._base_rank_key(best)
    for name, a, b in zip(RANK_PARTS, a_key, b_key):
        if a == b:
            continue
        if name == "conflict":
            if ans.get("veto"):
                return "series position", ans["veto"]
            if ans.get("edition_conflict"):
                return "edition marker", ans["edition_conflict"]
            return "collection", "the answer is one book of a collection folder"
        if name == "rank score":
            detail = (f"answer {ans['score']} (title {ans['title_sim']}, author {ans['author_sim']}) vs pick "
                      f"{best['score']} (title {best['title_sim']}, author {best['author_sim']})")
            if ans.get("rank_score", ans["score"]) < ans["score"]:
                return "production", "answer's rank score held to a wanted production: " + detail
            if ans["title_sim"] < best["title_sim"]:
                return "title", detail
            if ans["author_sim"] < best["author_sim"]:
                return "author", detail
            if ans.get("language_penalized") and not best.get("language_penalized"):
                return "language", detail
            return "title", detail
        if name == "production":
            return "production", "equal score, the pick is the production the folder asked for"
        if name == "raw title":
            return "title", (f"equal score, raw title tie-break {ans['whole_sim']:.3f} "
                             f"vs {best['whole_sim']:.3f}")
        return "runtime", (f"equal score and title, runtime gap {ans['runtime_delta_pct']}% "
                           f"vs {best['runtime_delta_pct']}%")
    return "catalogue order", "exactly equal rank keys: the first one the catalogue listed wins"


def same_book(chosen_title: str, chosen_authors, answer_title: str, answer_authors: str) -> bool:
    """lf_bench.same_book, verbatim: the right work, whatever the recording."""
    ct, at = norm(chosen_title), norm(answer_title)
    if not ct or not at:
        return False
    if ct != at:
        if not (ct.startswith(at) or at.startswith(ct)):
            ctoks, atoks = set(ct.split()), set(at.split())
            if len(ctoks & atoks) / max(1, len(ctoks | atoks)) < 0.6:
                return False
    ca = [norm(a) for a in (chosen_authors or [])]
    aa = [norm(a) for a in (answer_authors or "").split(",")]
    return any(a and any(a == c or a in c or c in a for c in ca) for a in aa if a)


def decide(audit) -> str:
    """process_unit's rule for an unforced, readable unit (as docs/match-replay.py restates it)."""
    converts = audit.action in ("merge+convert", "convert", "remux")
    if converts and audit.confidence in config.effective_auto_tiers() and not audit.match.pin_abandoned:
        return "remux" if audit.action == "remux" else "convert"
    if audit.action == "hold":
        return "hold"
    return "review"


def lay_out(row: dict, root: Path, durations: dict) -> Path:
    base = root / row["id"]
    folder = base / row["query"]["folder"]
    folder.mkdir(parents=True)
    for f in row["query"]["files"]:
        path = folder / f["name"]
        path.touch()
        durations[str(path.resolve())] = f["seconds"]
    return base


def is_language_substitution(row: dict, language: str) -> bool:
    """Identify a same-work edition in the library's language from the scored row."""
    pick = row.get("pick") or {}
    answer_asin, pick_asin = row.get("answer"), pick.get("asin")
    if row.get("verdict") != "E" or not answer_asin or not pick_asin or answer_asin == pick_asin:
        return False
    answer_language = normalized_language(row.get("answer_language"))
    return bool(language and answer_language and answer_language != language
                and normalized_language(pick.get("language")) == language)


def run_row(row: dict, base: Path, language: str) -> dict:
    ctx = RowContext(row)
    CTX.row = ctx
    try:
        found = units.discover_units(base, [])
        if len(found) != 1:
            return {"id": row["id"], "error": f"the scanner produced {len(found)} units, not 1"}
        unit = found[0]
        audit = pipeline.audit_unit(unit)
    finally:
        CTX.row = None
    match = audit.match
    answer = row["answer"]
    p = match.product
    if not match.asin:
        verdict = "N"
    elif match.asin == answer["asin"]:
        verdict = "C"
    elif same_book(p.title, p.authors, answer["title"], ", ".join(answer["authors"])):
        verdict = "E"
    else:
        verdict = "W"
    decoy = row.get("decoy") or {}
    verdict_lf, guard = verdict, ""
    if verdict == "E" and match.asin == decoy.get("asin") and row["class"] in "BEH":
        # lf_bench.same_book reads "I Thought My Father Beatline God" by the same author as the same work
        guard = "the pick is the planted decoy, a different work by construction"
    elif (verdict == "E" and answer["series"] and norm(p.series) == norm(answer["series"])
          and norm_pos(p.sequence) != norm_pos(answer["position"])
          and norm(p.title) != norm(answer["title"])):
        # "Katie's Mail Order Husband" for "Hannah's Mail Order Husband": another volume, another book
        guard = "another volume of the answer's series, with another title"
    if guard:
        verdict = "W"
    ranked = [e["product"].asin for e in ctx.ranked]
    if ctx.best is not None and ranked:
        ranked.remove(ctx.best["product"].asin)
        ranked.insert(0, ctx.best["product"].asin)
    out = {
        "id": row["id"], "class": row["class"], "bucket": row["bucket"],
        "answer": answer["asin"], "answer_title": answer["title"],
        "answer_language": answer.get("language", ""),
        "scan": {"author": unit.author_guess, "title": unit.title_guess, "series": unit.series_guess,
                 "alt_author": unit.alt_author_guess, "alt_title": unit.alt_title_guess},
        "hours": audit.hours, "verdict": verdict, "verdict_lf": verdict_lf, "verdict_guard": guard,
        "tier": audit.confidence, "action": audit.action,
        "decision": decide(audit),
        "pick": None if not p else {"asin": p.asin, "title": p.title, "authors": list(p.authors or []),
                                    "hours": p.hours, "language": p.language,
                                    "decoy": p.asin == decoy.get("asin")},
        "score": match.score, "margin": match.margin, "title_sim": match.title_sim,
        "author_sim": match.author_sim,
        "runtime_delta_pct": match.runtime_delta_pct, "reasons": bench.limiting_reasons(match),
        "notes": list(audit.notes), "pool_size": len(ctx.pool),
        "pool_sha": hashlib.sha256(",".join(sorted(ctx.pool)).encode()).hexdigest()[:16],
        "ranked": ranked[:10], "answer_in_pool": answer["asin"] in ctx.pool,
        "answer_rank": ranked.index(answer["asin"]) + 1 if answer["asin"] in ranked else None,
        "decoy_in_pool": bool(decoy) and decoy["asin"] in ctx.pool, "decoy_served": ctx.decoy_served,
        "searches": ctx.searches, "search_faults": ctx.faults,
        "answer_entry": next((entry_fields(e) for e in ctx.ranked if e["product"].asin == answer["asin"]),
                             None),
        "pick_entry": entry_fields(ctx.best) if ctx.best is not None else None,
    }
    out["language_substituted"] = is_language_substitution(out, language)
    if verdict != "C":
        out["signal"], out["signal_detail"] = deciding_signal(ctx, match, answer["asin"])
    return out


def run(seed: str, limit: int, classes: str, out: Path, jobs: int, replay: Path | None,
        snapshot: Path | None, *, identity_format_token: bool = False) -> int:
    class_i = classes.upper() == "I"
    sample_path = FORMAT_SAMPLE if class_i else SAMPLE
    sample_bytes = sample_path.read_bytes()
    sample = json.loads(sample_bytes)
    if sample["seed"] != seed:
        raise SystemExit(f"{sample_path.name} was drawn with seed {sample['seed']!r}, not {seed!r}: "
                         "run `sample` first")
    rows = sample["rows"]
    if classes:
        wanted = set(classes.upper().replace(",", ""))
        rows = [r for r in rows if r["class"] in wanted]
    if limit:
        rows = rows[:limit]
    language = library_language()
    synthetic = {r["decoy"]["asin"]: r["decoy"]["raw"] for r in rows
                 if r.get("decoy") and r["decoy"]["synthetic"]}
    replay_bytes = replay.read_bytes() if replay else None
    replay_data = json.loads(replay_bytes) if replay_bytes is not None else None
    run_catalog = RunCatalog(catalog._get_json, synthetic, replay_data)
    real_effective = catalog.effective_val
    real_search, real_score, real_pick = catalog.search, matching._score_reading, matching._pick_and_margin

    def search(title=None, author=None, limit=10, keywords=None):
        found = real_search(title=title, author=author, limit=limit, keywords=keywords)
        ctx = getattr(CTX, "row", None)
        if ctx is None:
            return found
        ctx.searches += 1
        if ctx.decoy is not None and found and all(p.asin != ctx.decoy.asin for p in found):
            at = min(ctx.insert_at, len(found))
            found = found[:at] + [ctx.decoy] + found[at:]
            ctx.decoy_served += 1
        return found

    def score_reading(*a, **k):
        scored = real_score(*a, **k)
        ctx = CTX.row
        for asin in scored:
            if asin not in ctx.pool:
                ctx.pool.append(asin)
        return scored

    def pick_and_margin(ranked):
        best, margin = real_pick(ranked)
        CTX.row.ranked, CTX.row.best = list(ranked), best
        return best, margin

    with tempfile.TemporaryDirectory(prefix="random200-") as tmp, ExitStack() as stack:
        library = Path(tmp) / "library"
        library.mkdir()
        durations: dict[str, float] = {}
        bases = {row["id"]: lay_out(row, library, durations) for row in rows}

        def fake_probe(path, timeout: int = 60, raise_on_timeout: bool = False) -> Probe:
            codec = "aac" if Path(path).suffix.lower() in (".m4b", ".m4a") else "mp3"
            return Probe(duration=durations.get(str(Path(path).resolve()), 0.0), codec=codec, channels="2",
                         sample_rate="44100")

        stack.enter_context(mock.patch.object(config.CONFIG, "library_root", library))
        stack.enter_context(mock.patch.object(ingest, "configured_dir",
                                              return_value=str(Path(tmp) / "ingest")))
        stack.enter_context(mock.patch.object(pipeline, "probe", fake_probe))
        stack.enter_context(mock.patch.object(ingest, "embedded_names", lambda _unit: ("", "")))
        stack.enter_context(mock.patch.object(pipeline.hardcover, "evidence_for", lambda _product: None))
        # chapter counts are panel evidence after the grade and the action are final; never fetched here
        stack.enter_context(mock.patch.object(catalog, "chapters", lambda _asin: []))
        stack.enter_context(mock.patch.object(catalog, "_get_json", run_catalog))
        stack.enter_context(mock.patch.object(
            catalog, "effective_val", lambda name: REGION if name == "region" else real_effective(name)))
        stack.enter_context(mock.patch.object(catalog, "search", search))
        stack.enter_context(mock.patch.object(matching, "_score_reading", score_reading))
        stack.enter_context(mock.patch.object(matching, "_pick_and_margin", pick_and_margin))
        if replay_data is not None:
            stack.enter_context(mock.patch.object(urllib.request, "urlopen", _offline))
            stack.enter_context(mock.patch.object(catalog._json_opener, "open", _offline))
        catalog.cache_clear()
        stack.callback(catalog.cache_clear)

        def score_rows(identity: bool) -> list[dict]:
            done = 0
            lock = threading.Lock()

            def work(row):
                nonlocal done
                result = run_row(row, bases[row["id"]], language)
                with lock:
                    done += 1
                    if done % 20 == 0 or done == len(rows):
                        print(f"  {done}/{len(rows)} rows", file=sys.stderr, flush=True)
                return result

            with ExitStack() as scoring:
                if identity:
                    scoring.enter_context(mock.patch.object(units, "strip_format_token", lambda title: title))
                with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
                    return list(pool.map(work, rows))

        results = score_rows(identity_format_token)
        capture_errors = []
        if class_i and snapshot is not None and replay is None:
            # TITLE-FMT changes search URLs. Capture the identity path's extra answers in the
            # same run and memo so neither offline score needs a live lookup.
            print("  capturing identity-path queries", file=sys.stderr, flush=True)
            catalog.cache_clear()
            capture_errors = [r for r in score_rows(True) if "error" in r]
    tree = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD:audiobind"], capture_output=True,
                          text=True).stdout.strip()
    doc = {
        "_doc": "AB-RANDOM200 results: one row per sampled work, decided by pipeline.audit_unit.",
        "schema": SCHEMA, "seed": seed, "audiobind": __version__, "audiobind_tree": tree,
        "sample_sha256": hashlib.sha256(sample_bytes).hexdigest(),
        "catalogue": f"Audible + Audnex ({REGION}), one answer per URL per run",
        "runtime_tolerance": float(config.effective_val("max_runtime_delta")),
        "auto_tiers": sorted(config.effective_auto_tiers()),
        "library_language": language,
        "selection": {"limit": limit, "classes": classes.upper()},
        "rows": results,
    }
    if snapshot is not None and replay_data is None:
        snapshot_json = json.dumps(run_catalog.memo, sort_keys=True, ensure_ascii=False)
        replay_bytes = (snapshot_json + "\n").encode("utf-8")
        snapshot.write_bytes(replay_bytes)
    if class_i:
        doc.update(identity_format_token=identity_format_token, replay_misses=len(run_catalog.misses),
                   snapshot_sha256=hashlib.sha256(replay_bytes).hexdigest() if replay_bytes else None)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(dump(doc), encoding="utf-8")
    counts = Counter(r.get("verdict", "X") for r in doc["rows"])
    print(f"{len(doc['rows'])} rows -> {out}  verdicts {dict(sorted(counts.items()))}  "
          f"urls {len(run_catalog.memo)}  replay misses {len(run_catalog.misses)}")
    if capture_errors:
        print(f"identity capture errors: {capture_errors}", file=sys.stderr)
    return 1 if run_catalog.misses or capture_errors or any("error" in r for r in results) else 0


# ---------------------------------------------------------------------------- drift / report
DRIFT_FIELDS = ("verdict", "tier", "decision", "pick")


def pick_of(row: dict) -> str:
    return (row.get("pick") or {}).get("asin", "")


def drift_rows(a: dict, b: dict) -> list[dict]:
    rows_b = {r["id"]: r for r in b["rows"]}
    moved = []
    for ra in a["rows"]:
        rb = rows_b.get(ra["id"])
        if rb is None:
            moved.append({"id": ra["id"], "what": "missing from the second run"})
            continue
        diffs = {}
        for f in ("verdict", "tier", "decision"):
            if ra.get(f) != rb.get(f):
                diffs[f] = (ra.get(f), rb.get(f))
        if pick_of(ra) != pick_of(rb):
            diffs["pick"] = (pick_of(ra), pick_of(rb))
        if diffs:
            moved.append({"id": ra["id"], "class": ra["class"], "diffs": diffs,
                          "pool_changed": ra.get("pool_sha") != rb.get("pool_sha"),
                          "answer": ra["answer"], "title": ra["answer_title"]})
    return moved


def table(header: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(lines)


def pct(n: int, d: int) -> str:
    return f"{100 * n / d:.1f}%" if d else "-"


def short(text: str, n: int = 48) -> str:
    text = (text or "").replace("|", "/")
    return text if len(text) <= n else text[: n - 1] + "…"


COARSE = {"retrieval": "retrieval", "title floor": "title floor", "corroboration": "margin/corroboration",
          "runtime": "runtime", "title": "title", "series position": "series position", "author": "author",
          "edition marker": "edition marker", "production": "production", "language": "language",
          "collection": "collection", "catalogue order": "margin/corroboration"}


WRITES = ("convert", "remux")
TIER_RANK = {"HIGH": 3, "MEDIUM": 2, "LOW": 1, "COLLECTION": 1, "NONE": 0}


def _vrow(name: str, rs: list[dict]) -> list:
    c = Counter(r["verdict"] for r in rs)
    conv = [r for r in rs if r["decision"] in WRITES]
    right = c["C"] + c["E"]
    return [name, len(rs), *[c.get(v, 0) for v in "CEWN"], f"{right} ({pct(right, len(rs))})",
            len(conv), sum(r["verdict"] == "W" for r in conv)]


def _decoy_picked(r: dict) -> bool:
    return bool((r.get("pick") or {}).get("decoy"))


def _counts(rs) -> str:
    c = Counter(r["verdict"] for r in rs)
    return " ".join(f"{v} {c[v]}" for v in "CEWN" if c[v]) or "-"


def _header(doc: dict, sample: dict, results: Path, rerun: Path | None, errors: int,
            sample_path: Path = SAMPLE) -> list[str]:
    fr = sample["frame"]
    owned_by = ", ".join(f"{fr[k]} by {k[7:-1]}" for k in sorted(fr) if k.startswith("owned ("))
    src = f"`{results.name}`" + (f" and `{rerun.name}`" if rerun else "")
    class_i = sample_path == FORMAT_SAMPLE
    title = ("# AB-RANDOM200 class I: library title format tokens" if class_i else
             "# AB-RANDOM200: 200 catalogue books we do not own, broken the way rips break")
    command = "report --classes I" if class_i else "report"
    return [
        title, "",
        f"Generated by `python3 -m tests.matchbench.random200 {command}` from {src}. Seed `{doc['seed']}`, "
        f"audiobind {doc['audiobind']} (tree `{doc['audiobind_tree'][:12]}`), runtime tolerance "
        f"{doc['runtime_tolerance']:.0%}, auto-convert tiers {', '.join(doc['auto_tiers'])}, catalogue: "
        f"{doc['catalogue']}. `{sample_path.name}` sha256 `{doc['sample_sha256'][:16]}`.", "",
        "## The sample", "",
        f"{len(sample['rows'])} works drawn from a frame of {fr['frame_products']} catalogue products "
        f"({fr['probes']} seeded probes plus series lookups, {fr['responses']} frozen answers). "
        f"{fr['eligible']} were legal books we do not own. Not legal (podcasts, under 1 h, no author): "
        f"{fr['not a legal book']}. Excluded as ours: {owned_by} (library: "
        f"{sample['library']['library_books']} LibraForge books plus corpus.csv). "
        f"Rows that could not be scored: {errors}.", "",
        table(["bucket", "n"], [[b, sample["buckets"].get(b, 0)] for b in BUCKET_ORDER]), "",
    ]


def _headline(rows: list[dict], classes: str = "ABCDEFGH") -> list[str]:
    hdr = ["class", "n", "C", "E", "W", "N", "C+E", "convert", "wrong converted"]
    body = [_vrow("**all**", rows)]
    body += [_vrow(f"{c} {CLASSES[c]}", [r for r in rows if r["class"] == c]) for c in classes]
    buckets = [_vrow(b, [r for r in rows if r["bucket"] == b]) for b in BUCKET_ORDER]
    tiers = Counter(r["tier"] for r in rows)
    decisions = Counter(r["decision"] for r in rows)
    tier_text = ", ".join(f"{t} {tiers.get(t, 0)}" for t in ("HIGH", "MEDIUM", "LOW", "COLLECTION", "NONE"))
    dec_text = ", ".join(f"{d} {decisions.get(d, 0)}" for d in ("convert", "remux", "hold", "review"))
    return [
        "## 1. Headline: verdicts overall and per mutation class", "",
        "C exact ASIN · E same work, another edition · W wrong book · N nothing chosen.", "",
        table(hdr, body), "",
        "By bucket (the work's structure, whatever its mutation):", "",
        table(hdr, buckets), "",
        f"Tiers: {tier_text}. Decisions: {dec_text}.", "",
        "The E/W line is `lf_bench.same_book` plus two guards, because same_book's word overlap reads a "
        "different work as the same one: a pick that is the planted B/E/H decoy (a different work by "
        "construction), or another volume of the answer's series with another title, is W. Rows the "
        "guards moved from E to W: "
        + (", ".join(f"`{r['id']}` ({r['verdict_guard']})" for r in rows if r.get("verdict_guard"))
           or "none") + ".", "",
    ]


def _shapes(rows: list[dict], srows: dict) -> list[str]:
    hdr = ["", "n", "C", "E", "W", "N", "C+E", "convert", "wrong converted"]
    b = _group(rows, srows, "B", lambda q: q["shape"])
    f = _group(rows, srows, "F", lambda q: q.get("author_variant", ""))
    a = _group(rows, srows, "A", lambda q: "files longer" if q["runtime_factor"] > 1
               else "files shorter")
    return ["### By scan shape (B), author variant (F) and runtime direction (A)", "",
            table(hdr, [_vrow(f"B {k}", v) for k, v in b] + [_vrow(f"F {k}", v) for k, v in f]
                  + [_vrow(f"A {k}", v) for k, v in a]), ""]


def _group(rows: list[dict], srows: dict, cls: str, key) -> list[tuple[str, list[dict]]]:
    groups: dict[str, list[dict]] = {}
    for r in rows:
        if r["class"] == cls:
            groups.setdefault(key(srows[r["id"]]["query"]), []).append(r)
    return sorted(groups.items())


def _publish(rows: list[dict]) -> list[str]:
    conv = [r for r in rows if r["decision"] in WRITES]
    wrong = [r for r in conv if r["verdict"] == "W"]
    decoy_e = [r for r in conv if r["verdict"] == "E" and _decoy_picked(r)]
    other_e = [r for r in conv if r["verdict"] == "E" and not _decoy_picked(r)]
    med = [r for r in rows if r["tier"] in ("HIGH", "MEDIUM")
           and r["action"] in ("convert", "merge+convert", "remux")]
    named = "" if not wrong else " — " + ", ".join(f"`{r['id']}` ({r['class']})" for r in wrong)
    held = Counter(r["decision"] for r in rows if r["verdict"] == "W")
    c_rows = [r for r in rows if r["verdict"] == "C"]
    c_held = [r for r in c_rows if r["decision"] not in WRITES]
    reasons = Counter(x for r in c_held for x in (r["reasons"] or ["(none: decision " + r["decision"] + ")"]))
    substitutions = [f"`{r['id']}`" for r in rows if r.get("language_substituted")]
    substitution_ids = ", ".join(substitutions) or "none"
    return [
        "## 2. The publish question", "",
        f"**{len(conv)} of {len(rows)} rows would be written into the library unseen (convert/remux). "
        f"{len(wrong)} of those {len(conv)} are the wrong book ({pct(len(wrong), len(conv))}).**", "",
        f"* right book, exact edition: {sum(r['verdict'] == 'C' for r in conv)}",
        f"* right work, another real edition: {len(other_e)}",
        f"* right work, but the planted decoy edition: {len(decoy_e)}"
        + ("" if not decoy_e else " — " + ", ".join(f"`{r['id']}` ({r['class']})" for r in decoy_e)),
        f"* wrong book: {len(wrong)}{named}",
        f"* if AUTO_CONVERT=medium: {len(med)} writes, wrong book {sum(r['verdict'] == 'W' for r in med)}, "
        f"decoy edition {sum(r['verdict'] == 'E' and _decoy_picked(r) for r in med)}", "",
        f"Every wrong pick, by decision: {dict(sorted(held.items()))}.", "",
        f"The other side of the ledger: {len(c_held)} of {len(c_rows)} exact picks (C) were **not** "
        "written unseen. What held them (a row can carry several reasons):", "",
        table(["limiting reason", "C rows held"], [[k, n] for k, n in reasons.most_common()]), "",
        "### Acceptable language substitutions", "",
        f"**{len(substitutions)}** in the sample ({substitution_ids}). Each pick is the right work "
        "in the library's language and counts as an acceptable edition.", "",
    ]


def _wrong_picks(rows: list[dict]) -> list[str]:
    ws = sorted((r for r in rows if r["verdict"] == "W"),
                key=lambda r: (r["decision"] not in WRITES, -TIER_RANK[r["tier"]], -r["score"], r["id"]))
    body = []
    for r in ws[:10]:
        pk = r["pick"]
        decoy = " (decoy)" if pk.get("decoy") else ""
        body.append([f"`{r['id']}`", r["class"], f"{short(r['answer_title'], 34)} `{r['answer']}`",
                     f"{short(pk['title'], 34)} `{pk['asin']}`{decoy}", f"{r['tier']}/{r['decision']}",
                     f"{r['margin']:.3f}",
                     f"**{COARSE.get(r['signal'], r['signal'])}**: {short(r['signal_detail'], 90)}"])
    hdr = ["row", "class", "answer", "pick", "tier/decision", "margin", "deciding signal"]
    return ["## 3. Top ten wrong picks", "",
            f"{len(ws)} wrong picks in all. Ordered by damage: written unseen first, then tier, "
            "then score.", "",
            table(hdr, body) if body else "No wrong picks.", ""]


def _pool(rows: list[dict], srows: dict) -> list[str]:
    missed = [r for r in rows if r["verdict"] != "C"]
    body = []
    for name, rs in [*((c, [r for r in missed if r["class"] == c]) for c in "ABCDEFGH"), ("**all**", missed)]:
        inp = [r for r in rs if r["answer_in_pool"]]
        out = [r for r in rs if not r["answer_in_pool"]]
        body.append([name, len(rs), len(inp), _counts(inp), len(out), _counts(out)])
    sig = Counter((COARSE.get(r["signal"], r["signal"]), r["verdict"]) for r in missed)
    sig_rows = [[s, v, n] for (s, v), n in sorted(sig.items(), key=lambda x: (-x[1], x[0]))]
    bite = []
    for cls in CLASSES:
        rs = [r for r in rows if r["class"] == cls]
        if rs and srows[rs[0]["id"]].get("decoy"):
            bite.append([cls, len(rs), sum(r["decoy_in_pool"] for r in rs), sum(_decoy_picked(r) for r in rs),
                         sum(_decoy_picked(r) and r["decision"] in WRITES for r in rs)])
    no_author = [r for r in rows if not r["scan"]["author"]]
    return [
        "## 4. In the pool and lost, versus never in the pool", "",
        "Every row that is not C. A retrieval miss and a ranking/grading loss are different bugs.", "",
        table(["class", "not C", "answer in pool", "verdicts", "never in pool", "verdicts"], body), "",
        "Deciding signal for every row that is not C:", "",
        table(["signal", "verdict", "rows"], sig_rows), "",
        "### Did the mutation bite?", "",
        table(["class", "n", "decoy reached the pool", "decoy picked", "decoy written unseen"], bite), "",
        "### The scanner, before the matcher", "",
        f"{len(no_author)} of {len(rows)} scans reached the matcher with **no author** (every one is held at "
        f"LOW): {_counts(no_author)}; by class "
        + ", ".join(f"{c} {n}" for c, n in sorted(Counter(r['class'] for r in no_author).items())) + ".", "",
    ]


def _drift(doc: dict, results: Path, rerun: Path | None) -> list[str]:
    lines = ["## 5. Drift check", ""]
    if not (rerun and rerun.exists()):
        return lines + ["No second run was given.", ""]
    other = json.loads(rerun.read_text(encoding="utf-8"))
    moved = drift_rows(doc, other)
    pools = sum(1 for a, b in zip(doc["rows"], other["rows"]) if a.get("pool_sha") != b.get("pool_sha"))
    lines += [f"Two full live runs in the same session (`{results.name}`, `{rerun.name}`), each a fresh "
              f"process with an empty catalogue cache. Rows whose pick, verdict, tier or decision moved: "
              f"**{len(moved)} of {len(doc['rows'])}**. Rows whose candidate pool changed: {pools}.", ""]
    lines += _quiet_drift(doc, other)
    if not moved:
        return lines + ["No row moved: every pick, verdict, tier and decision is identical row by row.", ""]
    body = []
    for m in moved:
        what = "; ".join(f"{k} {a} → {b}" for k, (a, b) in m.get("diffs", {}).items()) or m.get("what")
        answer = f"{short(m.get('title', ''), 40)} `{m.get('answer', '')}`"
        body.append([f"`{m['id']}`", m.get("class", ""), answer, what, m.get("pool_changed")])
    return lines + [table(["row", "class", "answer", "moved", "pool changed"], body), ""]


def _quiet_drift(doc: dict, other: dict) -> list[str]:
    """Catalogue drift that moved no decision: a changed pool, order or candidate record, named per row."""
    body = []
    for a, b in zip(doc["rows"], other["rows"]):
        if a == b or "verdict" not in a or "verdict" not in b:
            continue
        what = []
        if a["pool_sha"] != b["pool_sha"]:
            gone = [x for x in a["ranked"] if x not in b["ranked"]]
            new = [x for x in b["ranked"] if x not in a["ranked"]]
            what.append(f"pool {a['pool_size']} → {b['pool_size']} (top-10 out {len(gone)}, in {len(new)})")
        elif a["ranked"] != b["ranked"]:
            what.append("same pool, order changed")
        for key in ("answer_entry", "pick_entry"):
            x, y = a.get(key) or {}, b.get(key) or {}
            fields = sorted(f for f in x if x.get(f) != y.get(f))
            if fields:
                what.append(f"{key.split('_')[0]} record: " + ", ".join(
                    f"{f} {x[f]!r} → {y.get(f)!r}" for f in fields))
        top = a["ranked"][:3] == b["ranked"][:3]
        body.append([f"`{a['id']}`", a["class"], "; ".join(what) or "other fields",
                     "yes" if top else "**no**"])
    if not body:
        return []
    return ["Catalogue drift that moved no decision (the live answers changed between the runs):", "",
            table(["row", "class", "what changed", "top 3 identical"], body), ""]


def _format_comparison(normal: dict, identity: dict, srows: dict) -> list[str]:
    keys = ("audiobind_tree", "seed", "sample_sha256", "runtime_tolerance", "auto_tiers", "selection",
            "snapshot_sha256")
    if (not normal.get("snapshot_sha256") or normal.get("identity_format_token") is not False
            or identity.get("identity_format_token") is not True
            or any(normal[k] != identity.get(k) for k in keys)
            or any(run.get("replay_misses") != 0 for run in (normal, identity))):
        raise SystemExit("class I comparison needs both scores from the same complete snapshot")
    without = {r["id"]: r for r in identity["rows"]}
    if ({r["id"] for r in normal["rows"]} != without.keys()
            or any("verdict" not in r for run in (normal, identity) for r in run["rows"])):
        raise SystemExit("class I comparison needs matching row ids and a verdict on every row")

    verdicts, decisions, body = [], [], []
    for row in normal["rows"]:
        row_id = row["id"]
        control = without[row_id]
        if row["verdict"] != control["verdict"]:
            verdicts.append(f"`{row_id}`")
        if row["decision"] != control["decision"]:
            decisions.append(f"`{row_id}`")
        query = srows[row_id]["query"]
        title = short(srows[row_id]["answer"]["title"] + query["format_suffix"], 255)
        body.append([f"`{row_id}`", title, query["format_shape"], control["verdict"], row["verdict"],
                     control["decision"], row["decision"]])

    lines = ["## TITLE-FMT comparison", "",
             "Both scores replayed one catalogue snapshot. The identity run replaced "
             "`units.strip_format_token` with `lambda title: title` during scoring.", "",
             f"Snapshot SHA-256 `{normal['snapshot_sha256']}`. Both replays had zero misses.", "",
             f"- Verdict changes (**{len(verdicts)}**) — {', '.join(verdicts) or 'none'}.",
             f"- Decision changes (**{len(decisions)}**) — {', '.join(decisions) or 'none'}.", ""]
    if not verdicts and not decisions:
        lines += ["Class I did not exercise TITLE-FMT at the verdict or decision level.", ""]
    wrong = [f"`{r['id']}`" for r in identity["rows"] if r["verdict"] == "W" and r["decision"] in WRITES]
    lines += [f"Wrong-book auto-conversions with the stripper disabled — {', '.join(wrong) or 'none'}.", ""]
    header = ["row", "library title", "suffix shape", "identity verdict", "normal verdict",
              "identity decision", "normal decision"]
    return lines + [table(header, body), ""]


def report(results: Path, rerun: Path | None, out: Path, *, class_i: bool = False) -> str:
    doc = json.loads(results.read_text(encoding="utf-8"))
    sample_path = FORMAT_SAMPLE if class_i else SAMPLE
    sample_bytes = sample_path.read_bytes()
    sample = json.loads(sample_bytes)
    srows = {r["id"]: r for r in sample["rows"]}
    rows = [r for r in doc["rows"] if "verdict" in r]
    lines = _header(doc, sample, results, rerun, len(doc["rows"]) - len(rows), sample_path)
    if class_i:
        if not rerun or not rerun.exists():
            raise SystemExit("class I report needs the identity replay results via --rerun")
        if doc["sample_sha256"] != hashlib.sha256(sample_bytes).hexdigest():
            raise SystemExit(f"class I results do not match {sample_path.name}")
        identity = json.loads(rerun.read_text(encoding="utf-8"))
        wrong = [f"`{r['id']}`" for r in rows if r["verdict"] == "W" and r["decision"] in WRITES]
        if wrong:
            lines[2:2] = [f"**Wrong-book auto-conversions — {', '.join(wrong)}.**", ""]
        lines += [f"The draw excluded {sample['rows_dropped_name_collision']} of {sample['drawn']} works "
                  "because their names conflict with the `Title by Author` layout.", ""]
        lines += _headline(rows, "I") + _format_comparison(doc, identity, srows)
        lines += _wrong_picks(rows)
    else:
        lines += _headline(rows) + _shapes(rows, srows) + _publish(rows)
        lines += _wrong_picks(rows) + _pool(rows, srows)
        lines += _drift(doc, results, rerun)
    text = "\n".join(lines).rstrip() + "\n"
    if out.exists() and HAND_WRITTEN in out.read_text(encoding="utf-8"):
        text += "\n" + HAND_WRITTEN + out.read_text(encoding="utf-8").split(HAND_WRITTEN, 1)[1]
    else:
        text += "\n" + HAND_WRITTEN + "\n"
    out.write_text(text, encoding="utf-8")
    return text


# ----------------------------------------------------------------------------------- main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m tests.matchbench.random200", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("sample", "run", "drift", "report"))
    ap.add_argument("files", nargs="*", help="drift: two results files")
    ap.add_argument("--seed", help=f"draw seed (default {DEFAULT_SEED}, class I {FORMAT_SEED})")
    ap.add_argument("--limit", type=int, default=0, help="only the first N sample rows (0 = all)")
    ap.add_argument("--classes", default="", help="only these mutation classes, e.g. A,B")
    ap.add_argument("--out", default="", help="sample/run/report output (defaults under random200/)")
    ap.add_argument("--offline", action="store_true",
                    help="sample: never fetch; the frame must hold every answer")
    ap.add_argument("--jobs", type=int, default=4, help="run: rows in flight (the catalogue gap is global)")
    ap.add_argument("--replay", default="", help="run: answer every URL from this snapshot, offline")
    ap.add_argument("--snapshot", default="",
                    help="run: write every catalogue answer here (outside the repo)")
    ap.add_argument("--identity-format-token", action="store_true",
                    help="run --classes I --replay: score with strip_format_token replaced by identity")
    ap.add_argument("--rerun", help="report: the second run for comparison")
    args = ap.parse_args(argv)
    if args.limit < 0:
        ap.error("--limit must be nonnegative")
    class_i = args.classes.upper() == "I"
    if "I" in args.classes.upper() and not class_i:
        ap.error("class I uses a separate sample; select it with --classes I")
    seed = args.seed or (FORMAT_SEED if class_i else DEFAULT_SEED)
    if args.identity_format_token and not (args.cmd == "run" and class_i and args.replay):
        ap.error("--identity-format-token requires run --classes I --replay")
    if args.cmd == "sample":
        if class_i:
            sample, fetched = build_format_sample(seed), 0
        else:
            sample, frame = build_sample(seed, offline=args.offline)
            if frame.fetched:
                frame.save(seed)
            fetched = len(frame.fetched)
        if args.limit:
            sample["rows"] = sample["rows"][: args.limit]
        out = Path(args.out) if args.out else (FORMAT_SAMPLE if class_i else SAMPLE)
        out.write_text(dump(sample), encoding="utf-8")
        print(f"{len(sample['rows'])} rows -> {out}; buckets {sample['buckets']}; "
              f"classes {sample['classes']}; frame fetched {fetched} new answer(s)")
        print(json.dumps(sample["frame"], sort_keys=True))
        return 0
    if args.cmd == "run":
        default_out = RESULTS
        if class_i:
            default_out = FORMAT_IDENTITY if args.identity_format_token else FORMAT_RESULTS
        return run(seed, args.limit, args.classes, Path(args.out) if args.out else default_out, args.jobs,
                   Path(args.replay) if args.replay else None, Path(args.snapshot) if args.snapshot else None,
                   identity_format_token=args.identity_format_token)
    if args.cmd == "drift":
        if len(args.files) != 2:
            ap.error("drift needs two results files")
        a, b = (json.loads(Path(f).read_text(encoding="utf-8")) for f in args.files)
        moved = drift_rows(a, b)
        for m in moved:
            print(json.dumps(m, sort_keys=True))
        print(f"{len(moved)} of {len(a['rows'])} rows moved")
        return 1 if moved else 0
    results = Path(args.files[0]) if args.files else (FORMAT_RESULTS if class_i else RESULTS)
    rerun = FORMAT_IDENTITY if class_i else RERUN
    if args.rerun is not None:
        rerun = Path(args.rerun) if args.rerun else None
    out = Path(args.out) if args.out else (FORMAT_REPORT if class_i else REPORT)
    report(results, rerun, out, class_i=class_i)
    print(f"report -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

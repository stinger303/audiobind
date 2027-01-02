"""Pick the right catalog entry for a unit, and say how sure we are."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from . import catalog, markers
from .catalog import Product
from .config import effective_val
from .state import SOURCE_LIBRARY
from .units import BookUnit, is_single_file
from .util import collection_name, norm, sim, title_sim


@dataclass
class Match:
    product: Product | None = None
    score: float = 0.0
    margin: float = 0.0
    title_sim: float = 0.0
    author_sim: float = 0.0
    author_known: bool = False
    author_from_series: bool = False
    asin_override: bool = False
    #: catalog language of the matched product (grading caps non-English at MEDIUM)
    language: str = "english"
    #: set when a user-pinned ASIN had no catalog data; nothing is matched then (no search)
    asin_pin_failed: str = ""
    #: set when the catalogue could not be reached while resolving the pinned ASIN: not a delisting,
    #: nothing is matched, and the unit is looked at again on the next scan (download pins only)
    asin_pin_unreachable: str = ""
    #: set when a user-pinned ASIN had no catalog data for PIN_GIVE_UP_AFTER checks in a row: the
    #: pin stopped blocking and this match is a normal search (the pipeline never auto-converts it)
    pin_abandoned: str = ""
    confidence: str = "NONE"
    #: True when the scorer applied the non-English x0.85 penalty to this product
    language_penalized: bool = False
    #: (your files - catalog) / catalog as a whole percent; None when either runtime is unknown
    runtime_delta_pct: int | None = None
    #: what the search compared against (the folder's title/author guesses), for the evidence panel
    query_title: str = ""
    query_author: str = ""
    #: other candidates the search scored highly (other editions of the same work);
    #: [{"asin", "title", "authors", "score", "hours", "title_sim", "author_sim", "language",
    #: "language_penalized", "runtime_delta_pct", "knockoff", "corroborated"}], best first,
    #: chosen one excluded
    alternates: list[dict] = field(default_factory=list)
    #: the chosen product is a summary / review / study guide / zero-runtime catalog stub
    #: (see is_knockoff); grading never lets it past LOW
    knockoff: bool = False
    #: Audnex agreed with the chosen product (True), has a record that disagrees (False), or gave
    #: no evidence either way (None): never asked because nothing competed for the margin, no
    #: record, or the lookup failed
    corroborated: bool | None = None
    #: set when the best candidate's title did not resemble the wanted one (below TITLE_FLOOR):
    #: nothing is matched then, and this is the note that names what was rejected and why
    rejected: str = ""
    #: share of the folder title's tokens covered by the window behind floor_sim, measured when
    #: the title score (whole-string readings) is below floor_sim - a window matched better than
    #: any whole reading; 1.0 otherwise. Below MIN_HIGH_WINDOW_COVERAGE the grade is never HIGH
    title_window_coverage: float = 1.0
    #: set when the chosen product is an adaptation (Dramatized Adaptation, GraphicAudio, full
    #: cast, audio drama - see adaptation_label) and nothing the folder said asks for one: the
    #: phrase naming it ("a Dramatized Adaptation"). grade() never says HIGH for it
    unasked_adaptation: str = ""
    #: the other direction: the folder names an adaptation ("(Full Cast)") and the chosen product
    #: carries no adaptation marker - the phrase the folder asked for ("a full-cast production").
    #: grade() never says HIGH for it either
    missing_adaptation: str = ""
    edition_conflict: str = ""
    #: set when the chosen product contradicts something the folder states explicitly (another
    #: series position: "catalog hit is Book 1 of its series and your folder says Book 2"): every
    #: other candidate was vetoed too, so this is the best of a bad pool. grade() holds it at LOW
    veto: str = ""
    #: set when the ASIN in the name (unit.asin_hint) resolved to another work than the chosen
    #: product: two signals naming different books. Nothing tells which one lied (a stale hint, or
    #: a mistitled folder whose hint is right), so grade() holds it at LOW and a person decides
    hint_conflict: str = ""
    #: MATCH-HOLES: set when the runtime does not corroborate the pick - your files and the catalog
    #: differ by more than max_runtime_delta, or either runtime is unknown. The note names both
    #: figures (and the gap); grade() holds the match at LOW. Never set on a pin (never graded)
    runtime_note: str = ""
    #: MATCH-HOLES: set when the folder named no author - the search was title-only, or its author
    #: was inferred from the series name (author_from_series), which is circular evidence.
    #: A promoted title-only match uses the note to explain which checks passed.
    author_note: str = ""
    #: the bare folder named the exact title, runtime agrees, and the catalog supplied an
    #: author for the only candidate above the title floor
    title_only: bool = False
    #: MATCH-COLLECTION: set when the folder's own name says it holds several books (see
    #: util.collection_name) and the chosen product is one book, not that collection: the note names
    #: the book picked. grade() holds it at LOW - one member is never published as the folder
    collection_note: str = ""
    #: RUNTIME-RANK: set when runtime agreement decided the order - the pick was ranked above a
    #: candidate whose runtime conflicts with the files. Names both runtimes ("ranked first on
    #: length: 12:05 matches your 12:13 files ..."); evidence for the panel, never a grade input
    runtime_rank_note: str = ""
    #: AB-MATCH-L23: set when the pick was promoted on series evidence instead of title evidence
    #: (see _series_promotion): the catalog series name, the series position, the author and the
    #: language all agree with the folder, and runtime raised no veto. Names that corroboration;
    #: grade() holds it at LOW - a weak title is never converted unseen
    series_promotion: str = ""
    #: 2026-12-23-matching-3: set when the folder names a series and no series the catalog lists for
    #: the pick agrees with it (see series_conflict). Names both; grade() holds the match at LOW
    series_conflict: str = ""
    #: 2026-12-23-matching-5: set when Audnex has a record for the pick that disagrees with the
    #: catalog on title, author or runtime (``corroborated`` is False) and no corroborated rival took
    #: its place. grade() holds the match at LOW: explicit negative evidence goes to a person
    corroboration_note: str = ""
    #: AB-EDITION-RESOLVE: True when a pin whose known runtime contradicted the files made the one
    #: catalog search a disagreeing pin pays for (see _pin_editions); False on every other match
    edition_searched: bool = False
    #: AB-EDITION-RESOLVE: set when a download pin was replaced by the one edition of the same work
    #: that fits the files: {"from_asin", "from_title", "from_hours", "asin", "title", "hours",
    #: "file_hours", "author", "tolerance"}. Empty otherwise
    edition_resolved: dict = field(default_factory=dict)
    #: AB-EDITION-GUARD: set only when the one fitting edition was abridged and the pin was not, so the
    #: pin was kept instead of moved (see _pin_editions): {"from_asin", "from_title", "from_hours",
    #: "asin", "title", "hours", "file_hours", "author"}. Empty otherwise
    edition_abridged: dict = field(default_factory=dict)
    #: AB-NARRATOR-MATCH: set when the narrator decided the order between two recordings of the same
    #: work - the pick is read by the folder's narrator and the candidate it was ranked above is not.
    #: Names both; evidence for the panel, never a grade input. "" whenever either side names nobody
    narrator_rank_note: str = ""

    @property
    def asin(self) -> str:
        return self.product.asin if self.product else ""


#: AB-STALE-NOTE: the closing clause of every note that holds a match at LOW. One string, so the
#: notes cannot drift apart and the pipeline has exactly one thing to replace when the operator
#: converts the book anyway (see pipeline.FORCED_CLAUSE)
NOT_AUTO = ", not converted automatically"

#: The best candidate must clear this admission score to be suggested.
TITLE_FLOOR = 0.60

#: A separated catalogue head must resemble the whole folder title this closely to count.
TITLE_HEAD_FLOOR = 0.85
_TITLE_HEAD_SEPARATOR = re.compile(r":|\s+-\s+")


def window_sim(wanted: str, candidate: str) -> float:
    """Best ``sim`` of ``candidate`` against any run of consecutive tokens of ``wanted``.

    The windows include the whole string, so this is never below ``sim(wanted, candidate)``; it
    keeps a long or mangled folder name from dragging a correct title under TITLE_FLOOR.
    """
    tokens = (wanted or "").split()
    return max(
        (sim(" ".join(tokens[i:j]), candidate)
         for i in range(len(tokens)) for j in range(i + 1, len(tokens) + 1)),
        default=0.0,
    )


#: the catalog title alone must score this before title + subtitle is scored at all: a subtitle
#: that merely names the query ("... Hunting Lee Child's Jack Reacher ...") never carries a title
SUBTITLE_GATE = 0.60
#: "Count to Ten aka Private Delhi": an alternate name inside a catalog title
_AKA_RE = re.compile(r"\s+(?:aka|a\.k\.a\.?)\s+", re.IGNORECASE)


def strip_brackets(text: str) -> str:
    """``text`` with bracketed / braced / parenthetical groups removed ("Lock In (Narrated by X)" -> "Lock In")."""
    return re.sub(r"\s+", " ", _BRACKETED.sub(" ", text or "")).strip(" -_.")


def catalog_titles(title: str) -> list[str]:
    """The catalog title, plus each side of an "aka" in it, each scored on its own - and each of
    those again with its bracketed / parenthetical groups removed, so a narrator or edition tag
    on the catalog side never keeps a plain folder name from matching."""
    title = (title or "").strip()
    sides = [s.strip() for s in _AKA_RE.split(title)] if _AKA_RE.search(title) else []
    out: list[str] = []
    for t in [title] + [s for s in sides if s and s != title]:
        for v in (t, strip_brackets(t)):
            if v and v not in out:
                out.append(v)
    return out


def catalog_full_titles(product: Product) -> list[str]:
    """Title + subtitle, and the same with brackets removed. Only ever scored behind SUBTITLE_GATE,
    which is measured on the title alone, so a stripped subtitle never stands in for a title."""
    full = f"{product.title} {product.subtitle}".strip()
    out = [full]
    stripped = strip_brackets(full)
    if stripped and stripped != full:
        out.append(stripped)
    return out


def floor_candidates(wanted: str, product: Product) -> list[str]:
    """The catalogue strings used for the window comparison: the title (and each "aka" side of it), then
    title + subtitle only when the title alone already scored SUBTITLE_GATE. ``window_coverage``
    walks this same list, so it can never describe a subtitle the floor score did not see."""
    candidates = catalog_titles(product.title)
    if product.subtitle and title_alone(wanted, product) >= SUBTITLE_GATE:
        candidates = candidates + [f for f in catalog_full_titles(product) if f not in candidates]
    return candidates


def _floor_window_sim(wanted: str, product: Product) -> float:
    """Best window score against the catalogue title readings used for coverage."""
    return max((window_sim(wanted, c) for c in floor_candidates(wanted, product)), default=0.0)


def _floor_head_sim(wanted: str, product: Product) -> float:
    parts = _TITLE_HEAD_SEPARATOR.split(product.title or "", maxsplit=1)
    if len(parts) == 2 and parts[1].strip():
        score = sim(wanted, strip_brackets(parts[0]))
        if score >= TITLE_HEAD_FLOOR:
            return score
    return 0.0


def floor_sim(wanted: str, product: Product) -> float:
    """Admission score only. The head must match the whole wanted title to contribute."""
    return max(_floor_window_sim(wanted, product), _floor_head_sim(wanted, product))


def title_alone(wanted: str, product: Product) -> float:
    """How well the catalog title by itself (or one "aka" side of it) matches the best window of
    ``wanted`` - the SUBTITLE_GATE measure. A window, so "Moneyball The Art of Winning" still lets
    "Moneyball" + its subtitle count; a decoy whose title appears nowhere in the query never does.

    A catalog answer with no usable title (blank, whitespace, None) scores 0.0: it never opens the
    subtitle gate, and it must not raise and take the rest of the pool down with it."""
    return max((window_sim(wanted, t) for t in catalog_titles(product.title)), default=0.0)


def window_coverage(wanted: str, product: Product) -> float:
    """Share of ``wanted``'s tokens covered by the window that gives the window score (1.0 = whole string).

    Same windows, same candidates (``floor_candidates``) as ``_floor_window_sim``: a subtitle behind
    SUBTITLE_GATE that the floor score never saw cannot widen the window either.
    """
    tokens = (wanted or "").split()
    if not tokens:
        return 1.0
    best, best_len = -1.0, len(tokens)
    for candidate in floor_candidates(wanted, product):
        for i in range(len(tokens)):
            for j in range(i + 1, len(tokens) + 1):
                score = sim(" ".join(tokens[i:j]), candidate)
                # ties go to the longer window: the measure must not invent a short match
                if score > best or (score == best and j - i > best_len):
                    best, best_len = score, j - i
    return best_len / len(tokens)


#: bracketed release tags and parentheticals: "[TRACKER]", "{Narrator}", "(Unabridged)"
_BRACKETED = re.compile(r"\[[^\]]*\]|\{[^}]*\}|\([^)]*\)")
#: a leading sequence: "01 - Title", "3. Title"
_LEADING_SEQ = re.compile(r"^\s*\d{1,3}(?:\.\d)?\s*(?:-|–|—|\.)\s*(?=\S)")
#: "<Series> NN - <Title>"
_SERIES_SEQ_TITLE = re.compile(r"^(?P<x>.+?)\s+\d{1,3}(?:\.\d)?\s*(?:-|–|—|\.)\s*(?P<y>\S.*)$")
#: "Private 18 Private Rome": a bare "<word> NN <rest>", no dash
_WORD_SEQ_REST = re.compile(r"^(?P<x>[A-Za-z]+)\s+\d{1,3}(?:\.\d)?\s+(?P<y>[A-Za-z].*)$")
#: "<Title> - <Series>, Book N", "<Title> - <Series> - Book N", "<Title> — <Series> Book N"
_SERIES_BOOK_TAIL = re.compile(
    r"^(?P<t>\S.*?)\s+[-–—]\s+(?P<s>[^-–—]*[A-Za-z][^-–—]*?)\s*(?:,|\s[-–—])?\s*"
    r"\b(?:book|volume|vol\.?)\s*\d{1,3}(?:\.\d)?\s*$",
    re.IGNORECASE,
)
#: AB-MATCH-TAGS: "<Title>: <Series>, Book N" - the colon form of the tail above, as the files' own title
#: tag writes it ("Legionary: The Blood Road: Legionary, Book 7"). Taken only when the title echoes
#: the series (see title_variants): "Star Wars: Thrawn, Book 1" must never read as "Star Wars"
_SERIES_BOOK_COLON_TAIL = re.compile(
    r"^(?P<t>\S.*?)\s*:\s+(?P<s>[^:]*[A-Za-z][^:]*?)\s*,?\s*"
    r"\b(?:book|volume|vol\.?)\s*\d{1,3}(?:\.\d)?\s*$",
    re.IGNORECASE,
)
#: the series part and the title part must be this alike before the title part stands alone
SERIES_ECHO_SIM = 0.8


def _echoes(series: str, title: str) -> bool:
    """The series part is echoed by the title part: alike, or every series word is in the title
    ("Private" in "Private Dublin" - sim no longer gives one word inside two a containment boost)."""
    words = set(norm(series).split())
    return sim(series, title) >= SERIES_ECHO_SIM or bool(words) and words <= set(norm(title).split())


def title_variants(title: str) -> list[str]:
    """The query title plus its normalised readings, each scored whole-string against a candidate.

    a. the raw title; b. bracketed groups and parentheticals removed; c. a leading sequence
    (``NN - `` / ``NN. ``) removed; d. ``<X> NN - <Y>`` with X echoed in Y -> Y, the real title
    ("Dungeon Crawler Carl 01 - Dungeon Crawler Carl" -> "Dungeon Crawler Carl"); e. a bare
    ``<word> NN <rest>`` with a rest of two words or more -> rest ("Private 18 Private Rome" ->
    "Private Rome"); f. a trailing `` - <Series>, Book N`` tail dropped ("Rise of Empire -
    Riyria Revelations, Book 2" -> "Rise of Empire"); g. its colon form when the title echoes the
    series ("Legionary: The Blood Road: Legionary, Book 7" -> "Legionary: The Blood Road").
    """
    raw = (title or "").strip()
    variants = [raw]
    stripped = strip_brackets(raw)
    variants.append(stripped)
    variants.append(_LEADING_SEQ.sub("", stripped).strip())
    echo = _SERIES_SEQ_TITLE.match(stripped)
    if echo and _echoes(echo.group("x"), echo.group("y")):
        variants.append(echo.group("y").strip())
    bare = _WORD_SEQ_REST.match(stripped)
    if bare and len(bare.group("y").split()) >= 2:
        variants.append(bare.group("y").strip())
    tail = _SERIES_BOOK_TAIL.match(stripped)
    if tail:
        variants.append(tail.group("t").strip())
    colon_tail = _SERIES_BOOK_COLON_TAIL.match(stripped)
    if colon_tail and _echoes(colon_tail.group("s"), colon_tail.group("t")):
        variants.append(colon_tail.group("t").strip())
    out: list[str] = []
    for v in variants:
        if v and v not in out:
            out.append(v)
    return out


_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
}
_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10,
          "xi": 11, "xii": 12}
_POSITION_NUMBER = r"\d{1,3}(?:\.\d+)?|" + "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True)) \
    + "|" + "|".join(sorted(_ROMAN, key=len, reverse=True))
#: an explicit series position: "Book 2", "Book Two", "Vol. II", "Volume 3", "Tome 1". A range
#: ("Book 1-3", "Books 1 to 3": a box set) is never one position; "#1" and "No. 1" are not read
#: ("#1 New York Times bestseller", "Private: No. 1 Suspect")
_POSITION_RE = re.compile(
    r"(?<![a-z0-9])(?:book|bk|volume|vol|tome)\.?\s*(?P<n>" + _POSITION_NUMBER + r")(?![a-z0-9]|\.\d)"
    r"(?!\s*(?:-|–|—|to|through|thru|&|and)\s*(?:\d|" + "|".join(_NUMBER_WORDS) + r")\b)",
    re.IGNORECASE,
)
#: a bare number ending a title ("Chronicles of the Northern Kingdom 2"): only weak evidence of a
#: position - it counts in a conflict only when the other side states a position explicitly
_TRAILING_NUMBER_RE = re.compile(r"(?<=[A-Za-z])[\s,]+(?P<n>\d{1,3}(?:\.\d+)?)\s*$")


def _position(token: str) -> str:
    token = token.lower()
    if token in _NUMBER_WORDS:
        return str(_NUMBER_WORDS[token])
    if token in _ROMAN:
        return str(_ROMAN[token])
    value = float(token)
    return str(int(value)) if value == int(value) else f"{value:g}"


def series_positions(*texts: str) -> tuple[set[str], set[str]]:
    """(explicit, weak) series positions named in ``texts``: "Book 2" is explicit, a bare trailing
    number ("Kingdom 2") weak. Positions are canonical ("03", "Three", "III" -> "3")."""
    strong: set[str] = set()
    weak: set[str] = set()
    for text in texts:
        text = text or ""
        strong.update(_position(m.group("n")) for m in _POSITION_RE.finditer(text))
        trailing = _TRAILING_NUMBER_RE.search(strip_brackets(text).strip(" -_.,;:"))
        if trailing:
            weak.add(_position(trailing.group("n")))
    return strong, weak


def position_conflict(wanted: tuple[str, ...], product: Product, series_guess: str = "",
                      series_position: str = "") -> str:
    """The veto text when ``product`` is another volume than the one ``wanted`` (the folder's own
    words) names, else "".

    The product's positions come from its title, subtitle and catalog sequence (explicit). A
    conflict needs an explicit position on at least one side, a position on both, and no position
    in common: a folder that names no position never vetoes anything, and a number that is part of a
    title ("Fahrenheit 451") is only weak evidence. When both sides state a position explicitly only
    those are compared: a number both titles share ("Book 2 - The Year 99" against Book 3 "The Year
    99") never cancels the contradiction.

    2026-12-30-matching-2: ``series_position`` is the position a numbered series layout gives the
    folder ("Avery Writer/Realm/02 - The Kingdom": Book 2 of ``series_guess``), a number the scanner
    strips from the title. It is explicit, but only about that series: it counts when the catalog's
    sequence is the position in a series of the same name (the sequence belongs to the first-listed
    series), and never against another series' number."""
    q_strong, q_weak = series_positions(*wanted)
    c_strong, c_weak = series_positions(product.title, product.subtitle)
    sequence = (product.sequence or "").strip()
    if re.fullmatch(r"\d{1,3}(?:\.\d+)?", sequence):
        c_strong.add(_position(sequence))
        if (re.fullmatch(r"\d{1,3}(?:\.\d+)?", series_position or "")
                and _sequence_series_is(series_guess, product)):
            q_strong.add(_position(series_position))
    elif sequence:
        c_strong.update(series_positions(sequence)[0])
    if not (q_strong or c_strong):
        return ""
    if q_strong and c_strong:
        q, c = q_strong, c_strong
    else:
        q, c = q_strong | q_weak, c_strong | c_weak
    if not q or not c or q & c:
        return ""

    def books(nums: set[str]) -> str:
        return " / ".join(f"Book {n}" for n in sorted(nums, key=float))

    return f"catalog hit is {books(c)} of its series and your folder says {books(q)}"


def title_score(wanted: str, product: Product) -> float:
    """The title score: best WHOLE-STRING ``title_sim`` of any variant against the catalog title
    (or one "aka" side of it), then title + subtitle only when the title alone (``title_alone``)
    reached SUBTITLE_GATE."""
    variants = title_variants(wanted)
    best = max((title_sim(v, t) for v in variants for t in catalog_titles(product.title)), default=0.0)
    if product.subtitle and max(best, title_alone(wanted, product)) >= SUBTITLE_GATE:
        best = max([best] + [title_sim(v, f) for v in variants for f in catalog_full_titles(product)])
    return best


#: the scorer's multiplier for a product whose catalog language is not English
LANGUAGE_PENALTY = 0.85


def language_penalized(language: str | None) -> bool:
    """The scorer's language rule: anything not starting with "english" (even blank) is penalized."""
    return not (language or "").lower().startswith("english")


def runtime_delta_pct(local_hours: float | None, catalog_hours: float | None) -> int | None:
    """(local - catalog) / catalog as a whole percent - the same measure runtime_ok checks.

    None when either side is unknown (0 or missing), so the panel never shows a made-up delta.
    """
    try:
        local, cat = float(local_hours or 0), float(catalog_hours or 0)
    except (TypeError, ValueError):
        return None
    if local <= 0 or cat <= 0:
        return None
    return int(round((local - cat) / cat * 100))


def infer_author_from_series(series: str) -> str:
    """'Jack Reacher Series' -> 'Lee Child', from the modal author of a catalog search."""
    import re
    from collections import Counter

    query = re.sub(r"(?i)\b(series|novels|collection|complete|box|set)\b", " ", series or "").strip()
    if not query:
        return ""
    counts: Counter[str] = Counter()
    for product in catalog.search(title=query, limit=10):
        for name in product.authors:
            counts[name] += 1
    return counts.most_common(1)[0][0] if counts else ""


def _same_work(a: Product, b: Product) -> bool:
    """Same title and lead author. An adaptation marker in the title is not part of the work:
    "Rise of Empire [Dramatized Adaptation]" is another production of "Rise of Empire"."""
    return (_work_title(a.title) == _work_title(b.title)
            and norm((a.authors or [""])[0]) == norm((b.authors or [""])[0]))


#: title words that mark a catalog entry as something written *about* a book, not an edition of it
_KNOCKOFF_WORDS = re.compile(r"\b(summarized|summary|study\s+guide|workbook)\b", re.IGNORECASE)
#: "[Review] The Butcher's Masquerade ...", "Review: Atomic Habits"
_REVIEW_PREFIX = re.compile(r"^\W*(\[\s*review\s*\]|review\s*:)", re.IGNORECASE)


def _field(product, name: str) -> str:
    if isinstance(product, dict):
        return str(product.get(name) or "")
    return str(getattr(product, name, "") or "")


def _runtime_min(product) -> float:
    """Catalog runtime in minutes; 0 when missing. Takes a Product or a raw catalog dict."""
    try:
        if isinstance(product, dict):
            if product.get("runtime_length_min") is not None:
                return float(product.get("runtime_length_min") or 0)
            return float(product.get("hours") or 0) * 60
        return float(getattr(product, "hours", 0) or 0) * 60
    except (TypeError, ValueError):
        return 0.0


def is_knockoff(product, peers=()) -> bool:
    """True when a catalog candidate is a knockoff, not an edition of the work.

    A knockoff is a summary / review / study guide / workbook (by its title, or its subtitle:
    a knockoff that copies the real title verbatim carries the marker there), or an entry with
    no runtime while at least one of ``peers`` (the other candidates of the same search) has a
    real one: a zero-runtime hit beside real editions is catalog junk. Pure: no catalog calls.
    ``product`` and ``peers`` may be Products or raw catalog dicts.
    """
    for text in (_field(product, "title"), _field(product, "subtitle")):
        if _KNOCKOFF_WORDS.search(text) or _REVIEW_PREFIX.search(text):
            return True
    if _runtime_min(product) <= 0:
        return any(peer is not product and _runtime_min(peer) > 0 for peer in peers)
    return False


#: words on a catalog title / subtitle that mark an adaptation of the book rather than a reading
#: of it, each with the phrase the panel note uses. Separators may be spaces, dots, underscores
#: or dashes ("Full.Cast", "GraphicAudio")
_ADAPTATION_MARKERS = (
    (re.compile(r"(?<![a-z0-9])dramati[sz]ed[\W_]+adaptation(?![a-z0-9])", re.IGNORECASE),
     "a Dramatized Adaptation"),
    (re.compile(r"(?<![a-z0-9])graphic[\W_]*audio(?![a-z0-9])", re.IGNORECASE), "a GraphicAudio production"),
    #: the scene's abbreviation for GraphicAudio, in brackets only: "The Rose and the Thorn [GA]".
    #: Bracketed because a bare GA is two letters of ordinary prose; the group form is the convention
    #: every rip of a dramatization uses and no plain reading does.
    (re.compile(r"[\[({]\s*ga\s*[\])}]", re.IGNORECASE), "a GraphicAudio production"),
    (re.compile(r"(?<![a-z0-9])full[\W_]+cast(?![a-z0-9])", re.IGNORECASE), "a full-cast production"),
    (re.compile(r"(?<![a-z0-9])audio[\W_]+dramas?(?![a-z0-9])", re.IGNORECASE), "an audio drama"),
)


def adaptation_label(*texts: str) -> str:
    """The phrase for the first adaptation marker found in ``texts`` ("a Dramatized Adaptation"),
    or "" when none carries one."""
    for pattern, label in _ADAPTATION_MARKERS:
        if any(pattern.search(t or "") for t in texts):
            return label
    return ""


#: a bracketed / parenthesised group, for dropping the ones that only carry an adaptation marker
_GROUP = re.compile(r"\[[^\]]*\]|\([^)]*\)|\{[^}]*\}")


def _work_title(title: str) -> str:
    """``norm(title)`` without its adaptation markers: a group that carries one is dropped
    whole ("[Dramatized Adaptation]", "(Audio Drama)"), a bare marker phrase is dropped."""
    text = _GROUP.sub(lambda g: " " if adaptation_label(g.group(0)) else g.group(0), title or "")
    for pattern, _label in _ADAPTATION_MARKERS:
        text = pattern.sub(" ", text)
    return norm(text)


def unasked_adaptation(product: Product, wanted: tuple[str, ...]) -> str:
    """``adaptation_label`` of the product's title / subtitle, unless ``wanted`` (the folder's
    own words) carries any adaptation marker too - then "". Any marker counts as asking: the
    GraphicAudio productions are the ones Audible titles "[Dramatized Adaptation]"."""
    label = adaptation_label(product.title, product.subtitle)
    if not label or adaptation_label(*wanted):
        return ""
    return label


def missing_adaptation(product: Product, wanted: tuple[str, ...]) -> str:
    """``adaptation_label`` of ``wanted`` (the folder's own words) when the product's title /
    subtitle carries no adaptation marker at all, else "": the folder asked for a production the
    pick is not. The mirror of ``unasked_adaptation`` - any marker on the product counts."""
    label = adaptation_label(*wanted)
    if not label or adaptation_label(product.title, product.subtitle):
        return ""
    return label


#: margins below this are what grade() acts on (0.05 HIGH, 0.10 title-only MEDIUM), so only
#: rivals this close to the best are worth a second-source check
CORROBORATION_WINDOW = 0.10
#: how many close rivals are checked against Audnex at most (each is one memoised lookup)
CORROBORATION_MAX_RIVALS = 3
#: Audnex and the catalog must agree on the runtime within this fraction when both list one
CORROBORATION_RUNTIME_TOLERANCE = 0.05


def corroborated(product: Product) -> bool | None:
    """Does Audnex (the second catalog source) agree with this candidate? Three answers:

    True when Audnex has a record for the ASIN whose title and author match the candidate and
    whose runtime is consistent with it; False when it has a record that disagrees (evidence);
    None when it could not say - the lookup failed or there is no record (some ASINs legitimately
    have none in a region). "Could not check" is never "does not exist": None never removes a
    rival and never widens a margin. Callers only use this to break a contest between
    candidates, never to demote a lone match.
    """
    try:
        record = catalog.book(product.asin)
    except Exception:  # a lookup failure is "unknown", never a crash in matching
        return None
    if not isinstance(record, dict) or not record.get("asin"):
        return None
    if sim(product.title, str(record.get("title") or "")) < 0.85:
        return False
    names = [str(a.get("name") or "") for a in (record.get("authors") or []) if isinstance(a, dict)]
    if product.authors and not any(sim(a, b) >= 0.85 for a in product.authors for b in names):
        return False
    try:
        record_min = float(record.get("runtimeLengthMin") or 0)
    except (TypeError, ValueError):
        record_min = 0.0
    catalog_min = _runtime_min(product)
    if record_min > 0 and catalog_min > 0:
        if abs(record_min - catalog_min) / catalog_min > CORROBORATION_RUNTIME_TOLERANCE:
            return False
    return True


def contradicted_note(product: Product) -> str:
    """2026-12-23-matching-5: why a pick Audnex contradicts (corroborated() is False) is held."""
    return (f"Audnex (the second catalog source) has a record for {product.asin} that disagrees with "
            f"the catalog's '{product.title}' on title, author or runtime - graded LOW{NOT_AUTO}")


def _product_from_book(book: dict, default_language: str = "english") -> Product:
    """A Product from an Audnex book record. ``default_language`` stands in for a record that lists
    none: "english" for a pin (never graded), "" (unknown) for a candidate that is graded."""
    series = book.get("seriesPrimary") or {}
    return catalog.Product(
        asin=book["asin"],
        title=book.get("title", ""),
        subtitle=book.get("subtitle") or "",
        authors=[a.get("name", "") for a in (book.get("authors") or []) if a.get("name")],
        narrators=[n.get("name", "") for n in (book.get("narrators") or []) if n.get("name")],
        series=series.get("name", "") or "",
        sequence=str(series.get("position", "") or ""),
        hours=round(float(book.get("runtimeLengthMin") or 0) / 60, 2),
        language=book.get("language") or default_language,
        year=(book.get("releaseDate") or "")[:4],
        publisher=book.get("publisherName") or "",
        image=book.get("image") or "",
        # AB-EDITION-GUARD: only when the record carries one (Audnex normally does not) - never guessed
        format_type=str(book.get("format_type") or ""),
    )


def match_from_asin(asin: str, local_hours: float = 0.0, strict: bool = False) -> Match:
    """Build a confident match from an ASIN the user supplied. ``strict``: an unreachable catalogue
    raises catalog.CatalogUnavailable instead of reading as an empty (delisted) answer."""
    book = catalog.book_strict(asin) if strict else catalog.book(asin)
    if not book.get("asin"):
        return Match()
    product = _product_from_book(book)
    match = Match(
        product=product,
        score=1.0,
        margin=1.0,
        title_sim=1.0,
        author_sim=1.0,
        author_known=True,
        asin_override=True,
        language=product.language,
        # a pin is never scored, so no penalty was applied to it
        language_penalized=False,
        runtime_delta_pct=runtime_delta_pct(local_hours, product.hours),
    )
    match.confidence = "HIGH"
    return match


#: the swapped title/author reading is searched only when the primary reading's best score is under this
ARBITRATE_BELOW = 0.90


#: a hand-set ASIN with no catalog data on this many checks in a row stops blocking a normal match
PIN_GIVE_UP_AFTER = 3


def match_unit(
    unit: BookUnit, asin_override: str = "", local_hours: float = 0.0, pin_failures: int = 0,
    strict_pin: bool = False, resolve_edition: bool = False,
) -> Match:
    """``local_hours`` (the probed length of the files) never changes a score; it gates the grade:
    a searched match whose runtime is outside ``max_runtime_delta`` of the catalog's, or unknown on
    either side, is held at LOW (see runtime_gate). A pin is not graded.

    It also orders the candidates (RUNTIME-RANK, see _rank_runtime): a candidate whose runtime
    conflicts with the files ranks below a genuine title match whose runtime does not. That moves
    which candidate comes first, never how it is graded: the gate above reads the search's own
    runtime for the pick, exactly as before.

    ``pin_failures`` is how many checks in a row before this one found no catalog data for
    ``asin_override``. The pin is always tried first; a live pin always wins.

    AB-EDITION-RESOLVE: a live pin whose known runtime contradicts the files (outside
    ``max_runtime_delta``) searches once for the other editions of its work and carries them as
    ``alternates``. With ``resolve_edition`` (a download pin) it is replaced by one of them only when
    the evidence is unambiguous - see _pin_editions. A pin that agrees never searches.
    """
    if asin_override:
        try:
            forced = match_from_asin(asin_override, local_hours, strict=strict_pin)
        except catalog.CatalogUnavailable:
            return Match(asin_pin_unreachable=asin_override)
        if forced.product:
            if runtime_conflict(local_hours, forced.product.hours, effective_val("max_runtime_delta")):
                return _pin_editions(unit, forced, local_hours, resolve_edition, strict_pin)
            return forced
        if pin_failures + 1 < PIN_GIVE_UP_AFTER:
            # a dead pin (or a catalog hiccup) must never fall through to a search
            # that could auto-convert a different edition - review instead
            return Match(asin_pin_failed=asin_override)
        # dead on PIN_GIVE_UP_AFTER checks in a row: match normally so the panel offers a real
        # candidate instead of the same dead-pin message forever (never auto-converted)
        match = _search_match(unit, local_hours)
        match.pin_abandoned = asin_override
        return match
    return _search_match(unit, local_hours)


def _search_match(unit: BookUnit, local_hours: float) -> Match:
    """The catalog search match for a unit with no (usable) ASIN pin."""
    author, title = unit.author_guess, unit.title_guess
    # AB-MATCH-TAGS: "<Title> - <Author>" in a tag (or a folder) is the author's name, not evidence
    # against it - searched, scored and shown without the echo
    author = strip_title_echo(author, title)
    author_from_series = False
    if not author and unit.series_guess:
        author = infer_author_from_series(unit.series_guess)
        author_from_series = bool(author)

    hint = unit.asin_hint
    scored = _score_reading(title, author, local_hours, hint)
    alt_title = unit.alt_title_guess
    if alt_title and _top_score(scored) < ARBITRATE_BELOW:
        # "Past Tense - Lee Child": both sides look like names, but only a weak primary reading
        # pays for the swapped one; a confident reading never does. The swapped reading must
        # score strictly higher to win
        alt_author = strip_title_echo(unit.alt_author_guess, alt_title)
        alt_scored = _score_reading(alt_title, alt_author, local_hours, hint)
        if _top_score(alt_scored) > _top_score(scored):
            title, author, scored = alt_title, alt_author, alt_scored
            author_from_series = False

    if not scored:
        return Match(author_from_series=author_from_series, query_title=title, query_author=author)

    products = [s["product"] for s in scored.values()]
    # the folder's own words: its name, the scanner's title reading(s) and the reading searched
    # (for an ingest retry, title_guess is the embedded-tag title)
    wanted = (unit.name, unit.title_guess, unit.alt_title_guess, title)
    asks_adaptation = bool(adaptation_label(*wanted))
    # read before any bracket removal: "(Abridged)", "[Synopsis]", "(Box Set)" never reach a score
    wanted_markers = markers.edition_markers(*wanted)
    wanted_installments = markers.installments(*wanted)
    # MATCH-COLLECTION: the folder's own name, not the scanner's readings of it, says "several books"
    collection_folder = collection_name(unit.name) or markers.SCOPE in markers.edition_markers(unit.name)
    for entry in scored.values():
        entry["knockoff"] = is_knockoff(entry["product"], products)
        entry["corroborated"] = None  # None = never asked Audnex
        # the production the folder did not ask for: an adaptation for a plain folder, a plain
        # edition for a folder that names an adaptation
        entry["unwanted_production"] = (
            bool(adaptation_label(entry["product"].title, entry["product"].subtitle)) != asks_adaptation
        )
        # another edition than the folder's (a box set, an abridgment, a summary, or the plain book
        # for a folder that names one): ranked below every candidate that agrees, never
        # corroborated into first place, and graded LOW if it still wins
        # A knockoff's summary marker is the knockoff gate's (is_knockoff reads the raw strings
        # too, and holds it at LOW); only the other markers are compared for it
        found = markers.edition_markers(entry["product"].title, entry["product"].subtitle)
        asked = wanted_markers
        if entry["knockoff"]:
            found, asked = found - {markers.DERIVATIVE}, asked - {markers.DERIVATIVE}
        # 2026-12-30-matching-4: one installment ("(1 of 3)") is not the complete work the folder
        # names - the same detector the series shelf uses, read before brackets are stripped
        entry["edition_conflict"] = markers.edition_mismatch(asked, found) or markers.installment_mismatch(
            wanted_installments,
            markers.installments(entry["product"].title, entry["product"].subtitle),
        )
        # another volume than the one the folder names explicitly: ranked below every candidate
        # that is not vetoed, never corroborated into first place, and graded LOW if it still wins
        entry["veto"] = position_conflict(wanted, entry["product"], unit.series_guess,
                                          unit.series_position_guess)
        # one book for a folder that holds several: ranked below a candidate that is itself the
        # collection, and graded LOW if it still wins. The box-set marker already says so when the
        # folder carries it (edition_conflict); this covers "Collection", "Series", "1-5"
        entry["collection_conflict"] = collection_folder and not (
            markers.SCOPE in found
            or collection_name(entry["product"].title) or collection_name(entry["product"].subtitle)
        )
    _rank_productions(scored.values())
    if local_hours and local_hours > 0:
        # never pay for runtime the match cannot use: unknown files compare with nothing
        _enrich_runtime(scored.values())
    _rank_runtime(scored.values(), title, local_hours, effective_val("max_runtime_delta"))
    ranked = sorted(scored.values(), key=_rank_key, reverse=True)
    # AB-NARRATOR-MATCH: a tie-break between recordings of the same work, never a score
    ranked, narrator_note = _rank_narrator(ranked, title, unit.narrator_guess)
    best, margin = _pick_and_margin(ranked)

    floor_score = max(_floor_window_sim(title, best["product"]), _floor_head_sim(title, best["product"]))
    # AB-MATCH-L23: the title floor governs publication on title evidence; a candidate under it is
    # still scored and ranked, and may be published on independent series agreement instead
    promotion = _series_promotion(
        ranked, best, floor_score >= TITLE_FLOOR, unit.series_guess, wanted, author, author_from_series,
        local_hours, effective_val("max_runtime_delta"),
    )
    if promotion is not None:
        best, promotion_note = promotion
        margin = _promotion_margin(ranked, best)
    window_score = _floor_window_sim(title, best["product"])
    # Use the original window evidence for grading. When a window beat the whole-string score,
    # record how much of the title that window covers; grade() refuses HIGH below 60%
    coverage = 1.0
    if best["title_sim"] < round(window_score, 3):
        coverage = window_coverage(title, best["product"])
    if floor_score < TITLE_FLOOR and promotion is None:
        return Match(
            author_from_series=author_from_series, query_title=title, query_author=author,
            rejected=(f"no catalog match: closest was '{best['product'].title}' "
                      f"(title {floor_score:.2f}, needs {TITLE_FLOOR:.2f})"),
        )

    match = Match(
        product=best["product"],
        score=best["score"],
        margin=margin,
        title_sim=best["title_sim"],
        author_sim=best["author_sim"],
        author_known=bool(author),
        author_from_series=author_from_series,
        language=best["product"].language,
        language_penalized=best["language_penalized"],
        runtime_delta_pct=best["runtime_delta_pct"],
        query_title=title,
        query_author=author,
        knockoff=best["knockoff"],
        corroborated=best["corroborated"],
        title_window_coverage=round(coverage, 3),
        unasked_adaptation=unasked_adaptation(best["product"], wanted),
        missing_adaptation=missing_adaptation(best["product"], wanted),
        edition_conflict=best.get("edition_conflict", ""),
        veto=best.get("veto", ""),
        hint_conflict=_hint_conflict(unit.asin_hint, scored, best["product"]),
        runtime_note=runtime_gate(local_hours, best["product"].hours, effective_val("max_runtime_delta")),
        author_note=author_gate(author, author_from_series),
        collection_note=_collection_note(best),
        runtime_rank_note=_runtime_rank_note(best, local_hours),
        series_promotion=promotion_note if promotion is not None else "",
        series_conflict=series_conflict(unit.series_guess, best["product"]),
        corroboration_note=contradicted_note(best["product"]) if best["corroborated"] is False else "",
        narrator_rank_note=narrator_note if best is ranked[0] else "",
    )
    if (
        unit.source == SOURCE_LIBRARY
        and not (author or unit.author_guess or unit.key or hint or is_single_file(unit))
        and not collection_folder
        and not match.runtime_note
        and any(name.strip() for name in match.product.authors)
        and norm(unit.name) == norm(title) == norm(match.product.title) != ""
    ):
        survivors = 1 + sum(
            floor_sim(title, product) >= TITLE_FLOOR for product in products if product is not match.product
        )
        match.title_only = survivors == 1
        if survivors > 1:
            match.author_note = (
                f"author taken from catalog: the folder named no author and {survivors} candidates "
                "cleared the title floor - graded LOW so a person confirms the match"
            )
    match.confidence = grade(match)
    if match.title_only and match.confidence == "HIGH":
        match.author_note = (
            "author taken from catalog: exact normalized folder title, runtime within tolerance, "
            "and one candidate above the title floor"
        )
    # keep the runners-up (other editions of the same work, near misses) so the
    # detail panel can offer one-click "use this edition" ASIN pins
    match.alternates = [_alternate(s) for s in [s for s in ranked if s is not best][:4]]
    return match


def _alternate(s: dict, hours: float | None = None, local_hours: float = 0.0) -> dict:
    """One scored entry as a stored runner-up. ``hours``: a runtime learned from the product
    detail when the search listed none (AB-EDITION-RESOLVE); the search's own otherwise."""
    shown = s["product"].hours if hours is None else hours
    return {
        "asin": s["product"].asin,
        "title": s["product"].title,
        "authors": list(s["product"].authors or []),
        "narrators": list(s["product"].narrators or []),
        "series": s["product"].series,
        "sequence": s["product"].sequence,
        "format_type": s["product"].format_type,
        "score": s["score"],
        # the evidence behind the score, so the panel can say why each one lost
        "hours": shown,
        "title_sim": s["title_sim"],
        "author_sim": s["author_sim"],
        "language": s["product"].language,
        "language_penalized": s["language_penalized"],
        "runtime_delta_pct": (
            s["runtime_delta_pct"] if hours is None else runtime_delta_pct(local_hours, shown)
        ),
        # badged in the panel; a knockoff never counted against the pick's margin
        "knockoff": s["knockoff"],
        "corroborated": s["corroborated"],
    }


#: AB-EDITION-RESOLVE: the most editions listed beside a disagreeing pin (the panel shows four)
PIN_EDITIONS_MAX = 4

#: AB-EDITION-GUARD-B: an edition shorter than this fraction of the pin's runtime is a cut-down reading
#: of it, whatever the catalogue calls it (Divine Justice 5.97h against 11.55h is 0.517)
SHORT_EDITION_FRACTION = 0.75


def is_short_edition(candidate_hours, pin_hours) -> bool:
    """AB-EDITION-GUARD-B: ``candidate_hours`` is materially shorter than ``pin_hours`` - below
    SHORT_EDITION_FRACTION of it, exclusive. An unknown runtime on either side is never short."""
    candidate, pin = float(candidate_hours or 0), float(pin_hours or 0)
    return candidate > 0 and pin > 0 and candidate < pin * SHORT_EDITION_FRACTION


def _edition_head(text: str) -> str:
    """The normalised head of a title: the part before the first colon or spaced dash (the split
    _floor_head_sim makes), brackets removed. "World War Z - An Oral History ..." and "World War Z:
    The Complete Edition" -> "world war z"."""
    head = _TITLE_HEAD_SEPARATOR.split(text or "", maxsplit=1)[0]
    return norm(strip_brackets(head))


#: 2026-12-30-matching-1: words a title's tail (after the head) may hold and still only describe an edition
#: of the work the head names - "The Complete Edition", "10th Anniversary Edition", "Dramatized" - not
#: name another work ("Caliban's War"). Ordinal and bare numbers count too ("10th")
_EDITION_TAIL_WORDS = frozenset((
    "a an the complete edition unabridged uncut special anniversary deluxe expanded revised updated extended "
    "definitive new original dramatized dramatised dramatization dramatisation full cast audio audiobook "
    "version production collectors remastered"
).split())


def _title_tail(text: str) -> str:
    """The normalised part of a title after its head (_edition_head), brackets removed; "" when none."""
    parts = _TITLE_HEAD_SEPARATOR.split(text or "", maxsplit=1)
    return norm(strip_brackets(parts[1])) if len(parts) > 1 else ""


def _edition_only_tail(tail: str) -> bool:
    return all(w in _EDITION_TAIL_WORDS or re.fullmatch(r"\d{1,3}(?:st|nd|rd|th)?", w) for w in tail.split())


def _series_names(product: Product) -> set[str]:
    return {k for k in (_series_key(n) for n in (product.series_names or [product.series])) if k}


def _volumes(product: Product) -> set[str]:
    """The volumes the catalogue says this product is: its sequence number when it has one, else the
    explicit "Book N" its title or subtitle names. Empty when the catalogue says neither."""
    position = _catalog_position(product)
    if position:
        return {position}
    strong, _weak = series_positions(product.title, product.subtitle)
    return strong


def _series_sibling(a: Product, b: Product) -> bool:
    """2027-01-01-matching-1: ``a`` and ``b`` are different volumes of one series - the catalogue
    lists both in a series of the same name and their volumes are known and different.

    Such a rival is not ambiguity about WHICH book this is: the two titles differ only by a number
    the catalogue names, so the similarity that makes it a rival is the scorer's blindness to that
    number ("Mage Tank 2: A LitRPG Adventure" and "Mage Tank 4: A LitRPG Adventure" score 0.97 each
    way). Callers use it only to keep the rival out of the margin (_pick_and_margin,
    _promotion_margin), and only when the pick's own title reads better than the sibling's, so a
    folder that names no volume never turns two equally-scored volumes into a confident pick."""
    if not (_series_names(a) & _series_names(b)):
        return False
    mine, theirs = _volumes(a), _volumes(b)
    return bool(mine and theirs and not (mine & theirs))


def _other_work(candidate: Product, pin: Product) -> str:
    """2026-12-30-matching-1: why ``candidate`` is not another edition of the work ``pin`` names, or ""
    when the titles and the catalogue are evidence that it is. A shared title head alone is no evidence:
    "The Expanse: Leviathan Wakes" and "The Expanse: Caliban's War" share one.

    Same work needs all of: the same title head; when that head is a series name either side lists, the
    tails (which then name the works) share a head; tails that both name something are the same or one
    only describes an edition (_EDITION_TAIL_WORDS); the same catalogue series position when both list
    one in the same series, and no disjoint explicit "Book N" in the titles; and neither carries a box
    set or summary marker the other does not."""
    head, pin_head = _edition_head(candidate.title), _edition_head(pin.title)
    if not head or head != pin_head:
        return "another title head"
    tail, pin_tail = _title_tail(candidate.title), _title_tail(pin.title)
    if _series_key(head) in _series_names(candidate) | _series_names(pin):
        if not tail or _edition_head(tail) != _edition_head(pin_tail):
            return "the shared head is the series name and the titles name different books in it"
    elif (tail and pin_tail and tail != pin_tail
          and not (_edition_only_tail(tail) or _edition_only_tail(pin_tail))):
        return "the titles go on to name different works"
    series = _series_key(candidate.series)
    if series and series == _series_key(pin.series):
        position, pin_position = _catalog_position(candidate), _catalog_position(pin)
        if position and pin_position and position != pin_position:
            return "another position in the series"
    explicit, _weak = series_positions(candidate.title, candidate.subtitle)
    pin_explicit, _weak = series_positions(pin.title, pin.subtitle)
    if explicit and pin_explicit and not explicit & pin_explicit:
        return "another book number in the title"
    found = markers.edition_markers(candidate.title, candidate.subtitle)
    wanted = markers.edition_markers(pin.title, pin.subtitle)
    if {markers.SCOPE, markers.DERIVATIVE} & (found ^ wanted):
        return "a box set or a summary, and the other is not"
    return ""


def is_abridged(product: Product) -> bool:
    """AB-EDITION-GUARD: the catalogue labels ``product`` abridged, or its title or subtitle says so
    (markers.ABRIDGED - the one vocabulary). A product that carries neither is not abridged."""
    if (getattr(product, "format_type", "") or "").strip().lower() == markers.ABRIDGED:
        return True
    return markers.ABRIDGED in markers.edition_markers(product.title, product.subtitle)


def _cut_down_signal(pick: dict, pin: Product) -> str:
    """AB-EDITION-GUARD-B: why the one fitting edition ``pick`` is a cut-down reading of ``pin``, or "".

    Never when the pin is itself abridged. "label": the catalogue or the title calls the pick abridged
    and its runtime does not prove otherwise. "length": no label, but the pick is a short edition
    (is_short_edition) against the pin. Length overrules the label: an edition at least as long as the
    pin cannot be a cut-down reading of it, so World War Z: The Complete Edition (12.15h, Audible
    format_type "abridged") still replaces a 5.98h pin. Search results carry no format_type, so on
    live data length is the signal that fires."""
    if is_abridged(pin):
        return ""
    hours, pin_hours = float(pick["edition_hours"] or 0), float(pin.hours or 0)
    if is_abridged(pick["product"]) and not (hours > 0 and pin_hours > 0 and hours >= pin_hours):
        return "label"
    return "length" if is_short_edition(hours, pin_hours) else ""


def _pin_editions(unit: BookUnit, pinned: Match, local_hours: float, resolve: bool, strict: bool) -> Match:
    """AB-EDITION-RESOLVE: a pin whose known runtime contradicts the files.

    One ordinary candidate search (_score_reading, the folder's own title and author - nothing is
    scored differently) lists the other editions of the pinned work: a candidate whose title head
    (_edition_head) is the folder's or the pin's, and that shares an author with the folder or the
    pin. They ride on the returned match as ``alternates``, the ones that fit the files first.

    With ``resolve`` the pin is replaced only when all of these hold, else it is returned as it was:
    exactly one listed edition fits the files within ``max_runtime_delta`` and no listed edition's
    runtime is unknown (so "the only one" is proven, not assumed); its title head is the folder's
    own; the folder names an author and the candidate lists that author; it is the pin's work, not just
    under the pin's title head (_other_work); and it is no knockoff and carries no language penalty.
    The catalogue record fetched for it is then rechecked the same way - ASIN, work, series position,
    author, language and cut-down edition - before it replaces the pin (2026-12-30-matching-1). A
    fitting runtime alone never chooses anything: the bench injects runtimes, so agreement on length
    proves nothing about the work."""
    tolerance = effective_val("max_runtime_delta")
    pin = pinned.product
    title = unit.title_guess
    author = (unit.author_guess or "").strip()
    pinned.edition_searched = True
    scored = _score_reading(title, author, local_hours, unit.asin_hint)
    heads = {h for h in (_edition_head(v) for v in title_variants(title)) if h}
    work_heads = heads | ({_edition_head(pin.title)} - {""})
    work_authors = {norm(a) for a in (author, *(pin.authors or [])) if norm(a)}
    products = [s["product"] for s in scored.values()]
    pool = []
    for entry in sorted(scored.values(), key=lambda s: s["score"], reverse=True):
        product = entry["product"]
        if product.asin == pin.asin or _edition_head(product.title) not in work_heads:
            continue
        names = {norm(a) for a in product.authors or []} - {""}
        if work_authors and names and not work_authors & names:
            continue  # another author's book of the same name; one that lists none stays (never picked)
        entry["knockoff"] = is_knockoff(product, products)
        entry["corroborated"] = None  # never asked Audnex
        pool.append(entry)
    looked = 0
    for entry in pool:
        hours = float(entry["product"].hours or 0)
        if hours <= 0 and looked < RUNTIME_ENRICH_MAX:
            looked += 1
            hours = _detail_hours(entry["product"].asin)
        entry["edition_hours"] = hours
    fits = [e for e in pool
            if e["edition_hours"] > 0 and runtime_ok(local_hours, e["edition_hours"], tolerance)]
    unknown = [e for e in pool if e["edition_hours"] <= 0]
    fit_ids = {id(e) for e in fits}
    pool.sort(key=lambda e: id(e) in fit_ids, reverse=True)  # stable: best score first within each group

    def listed(entries) -> list[dict]:
        return [_alternate(e, e["edition_hours"], local_hours) for e in entries][:PIN_EDITIONS_MAX]

    def same_work(product: Product) -> bool:
        # 2026-12-30-matching-1: the folder's own head and author, and evidence that it is the pin's work
        return bool(_edition_head(product.title) in heads
                    and author and norm(author) in {norm(a) for a in product.authors or []}
                    and not _other_work(product, pin))

    def hold_cut_down(product: Product, hours: float, signal: str) -> None:
        # AB-EDITION-GUARD(-B): a download is never adopted as a cut-down reading unless the pin itself
        # is abridged. The pin stays, the editions are still listed, the runtime gate holds the row
        pinned.edition_abridged = {
            "from_asin": pin.asin, "from_title": pin.title, "from_hours": pin.hours,
            "asin": product.asin, "title": product.title, "hours": hours,
            "file_hours": local_hours, "author": author, "signal": signal,
        }

    pick = fits[0] if len(fits) == 1 and not unknown else None
    if pick is not None and not (
        same_work(pick["product"]) and not pick["knockoff"] and not pick["language_penalized"]
    ):
        pick = None
    signal = _cut_down_signal(pick, pin) if resolve and pick is not None else ""
    if signal:
        hold_cut_down(pick["product"], pick["edition_hours"], signal)
        pick = None
    if not resolve or pick is None:
        pinned.alternates = listed(pool)
        return pinned
    try:
        resolved = match_from_asin(pick["product"].asin, local_hours, strict=strict)
    except catalog.CatalogUnavailable:
        resolved = Match()
    record = resolved.product
    if not record or not runtime_ok(local_hours, record.hours, tolerance):
        # the record behind the pick says another length than the search did: nothing is proven
        pinned.alternates = listed(pool)
        return pinned
    # 2026-12-30-matching-1: the search listing chose the pick; the record that becomes the pin must say
    # the same - its ASIN, the pin's work (title, series position, no box set / summary), the folder's
    # author, a wanted language, and no cut-down reading - or nothing is proven and the pin stays
    if (record.asin != pick["product"].asin or not same_work(record) or _other_work(record, pick["product"])
            or language_penalized(record.language)):
        pinned.alternates = listed(pool)
        return pinned
    signal = _cut_down_signal({"product": record, "edition_hours": record.hours}, pin)
    if signal:
        hold_cut_down(record, record.hours, signal)
        pinned.alternates = listed(pool)
        return pinned
    resolved.edition_searched = True
    resolved.edition_resolved = {
        "from_asin": pin.asin, "from_title": pin.title, "from_hours": pin.hours,
        "asin": resolved.product.asin, "title": resolved.product.title, "hours": resolved.product.hours,
        "file_hours": local_hours, "author": author, "tolerance": tolerance,
    }
    # the edition it replaced is listed first, so the owner can put it back in one click
    was = _score_product(pin, title, author, local_hours)
    was.update(knockoff=False, corroborated=None)
    resolved.alternates = [_alternate(was), *listed(e for e in pool if e is not pick)][:PIN_EDITIONS_MAX]
    return resolved


def _clock(hours: float) -> str:
    """12.21 -> "12:13": hours and minutes, the way a player shows a length."""
    minutes = int(round(float(hours or 0) * 60))
    return f"{minutes // 60}:{minutes % 60:02d}"


def _runtime_rank_note(entry: dict, local_hours: float) -> str:
    """The evidence line when runtime agreement put ``entry`` first, or "" (see _rank_runtime)."""
    over = entry.get("runtime_over")
    if over is None:
        return ""
    return (f"ranked first on length: {_clock(entry['rank_hours'])} matches your {_clock(local_hours)} "
            f"files ('{over['product'].title}' runs {_clock(over['rank_hours'])})")


def _collection_note(entry: dict) -> str:
    """The note that holds one member of a collection folder at LOW, or "". Not repeated when the
    folder's box-set marker already holds it (edition_conflict says so)."""
    if not entry.get("collection_conflict") or entry.get("edition_conflict"):
        return ""
    return (f"your folder holds several books and the catalog hit '{entry['product'].title}' is one of "
            f"them - graded LOW{NOT_AUTO}")


#: AB-MATCH-L23: a promoted candidate's author must agree with the folder's this closely - the same
#: bar grade() sets for HIGH on author evidence
SERIES_PROMOTION_AUTHOR = 0.85
#: words a series name may carry on one side only: "American Dragons" is "American Dragons Series"
_SERIES_FILLER = re.compile(r"^(?:the|an|a)\s+|\s+(?:series|saga|trilogy|novels|books)$")


def _series_key(name: str) -> str:
    """A series name for comparison: normalised, a leading article and a trailing "Series" dropped."""
    key = norm(name or "")
    previous = None
    while key != previous:
        previous, key = key, _SERIES_FILLER.sub("", key).strip()
    return key


def _catalog_position(product: Product) -> str:
    """The product's catalog series position (its sequence) when it is one number, else ""."""
    sequence = (product.sequence or "").strip()
    return _position(sequence) if re.fullmatch(r"\d{1,3}(?:\.\d+)?", sequence) else ""


def _series_agrees(entry: dict, series: str, position: str, local_hours: float, tolerance: float) -> bool:
    """Does ``entry`` independently corroborate the folder's series ``series`` / ``position``?

    All of: the catalog series name and the catalog position agree; the author agrees; the language is
    the one the library wants (the scorer's rule); it is no knockoff, no other edition, volume or
    production, and no single book of a collection folder. Runtime is the last check and only ever
    refuses: a known runtime outside ``tolerance`` vetoes it, an unknown one vetoes nothing (and the
    runtime gate still holds the grade at LOW)."""
    product = entry["product"]
    if _series_key(product.series) != series or _catalog_position(product) != position:
        return False
    if entry["author_sim"] < SERIES_PROMOTION_AUTHOR or language_penalized(product.language):
        return False
    if entry.get("knockoff") or _conflicted(entry) or entry.get("unwanted_production"):
        return False
    hours = entry.get("rank_hours") or product.hours
    return not (runtime_conflict(local_hours, product.hours, tolerance)
                or runtime_conflict(local_hours, hours, tolerance))


def _contradicted(entry: dict, series: str, position: str) -> str:
    """Why the folder's own words contradict ``entry`` (an above-floor pick), or "". Silence is no
    contradiction: a pick the catalog lists with no series keeps its place when its author and language
    agree."""
    product = entry["product"]
    if language_penalized(product.language):
        return f"its language is {product.language or 'unknown'}"
    if entry["author_sim"] < SERIES_PROMOTION_AUTHOR:
        return f"its author agrees {entry['author_sim']:.2f}"
    if product.series and _series_key(product.series) != series:
        return f"its series is '{product.series}'"
    found = _catalog_position(product)
    if found and found != position:
        return f"it is Book {found}"
    return ""


#: 2026-12-23-matching-3: a catalog series name this similar to the folder's is a spelling of it
SERIES_CONFLICT_SIM = 0.85
#: words that say "a series" without naming one: "The Lincoln Lawyer Collection" and "A Lincoln
#: Lawyer Novel" are one series. Only the conflict gate drops them; _series_key is unchanged
_SERIES_GENERIC_WORDS = frozenset(
    "a an the of and series saga sagas trilogy duology novel novels book books collection collections "
    "omnibus complete chronicle".split()
)


def _series_words(name: str, authors: list[str]) -> set[str]:
    """The words of a series name that name it: generic series words, numbers and the author's
    names dropped ("The Lincoln Lawyer Collection - Michael Connelly" -> {"lincoln", "lawyer"})."""
    drop = _SERIES_GENERIC_WORDS | {w for a in authors or [] for w in norm(a).split()}
    return {w for w in norm(name or "").split() if w not in drop and not w.isdigit()}


def _same_series(folder: set[str], listed: set[str]) -> bool:
    """The two series names name one series: one's distinctive words all inside the other's
    ("Reacher" / "Jack Reacher"), or spelled within SERIES_CONFLICT_SIM of each other."""
    if folder <= listed or listed <= folder:
        return True
    return sim(" ".join(sorted(folder)), " ".join(sorted(listed))) >= SERIES_CONFLICT_SIM


def _sequence_series_is(series_guess: str, product: Product) -> bool:
    """2026-12-30-matching-2: is the series the catalog sequence numbers (the first-listed one) the
    folder's ``series_guess``? Either name with nothing distinctive left in it is no evidence."""
    authors = product.authors
    folder, listed = _series_words(series_guess, authors), _series_words(product.series, authors)
    return bool(folder and listed) and _same_series(folder, listed)


def series_conflict(series_guess: str, product: Product) -> str:
    """2026-12-23-matching-3: why the catalog's series membership contradicts the folder's, or "".

    Only an explicit contradiction counts: the folder names a series and the catalog lists the
    product in one or more series, none of which is the folder's. Silence on either side - or a name
    with nothing distinctive left in it ("Stephen King Collection" for a Stephen King book) - is no
    conflict. Every series the catalog lists is read, not just the first (its order is unstable)."""
    authors = product.authors
    folder = _series_words(series_guess, authors)
    names = [n for n in (product.series_names or [product.series]) if _series_words(n, authors)]
    if not folder or not names or any(_same_series(folder, _series_words(n, authors)) for n in names):
        return ""
    listed = " / ".join(f"'{n}'" for n in names)
    return (f"your folder names the series '{series_guess}' but the catalog lists '{product.title}' in "
            f"{listed} - graded LOW{NOT_AUTO}")


def _series_promotion(ranked: list[dict], best: dict, floor_ok: bool, series_guess: str,
                      wanted: tuple[str, ...], author: str, author_from_series: bool,
                      local_hours: float, tolerance: float) -> tuple[dict, str] | None:
    """AB-MATCH-L23: (entry, note) when series agreement publishes a candidate title evidence did not.

    The title floor stays the publish gate for title evidence. Below it - or when the folder's own
    words contradict the above-floor pick (``_contradicted``) - the best-ranked candidate that
    corroborates the folder on every independent signal (``_series_agrees``: series name, explicit
    position, author, language, runtime veto) is published instead. No signal promotes alone: the
    folder must name a series, exactly one explicit position ("Book 3") and an author of its own (one
    inferred from the series is circular). Runtime never promotes, it only refuses. The note names the
    corroboration; grade() holds the match at LOW."""
    if not series_guess or not author or author_from_series:
        return None
    series = _series_key(series_guess)
    strong, _weak = series_positions(*wanted)
    if not series or len(strong) != 1:
        return None
    position = next(iter(strong))
    agreeing = [e for e in ranked if _series_agrees(e, series, position, local_hours, tolerance)]
    if not agreeing:
        return None
    pick = best if any(e is best for e in agreeing) else agreeing[0]
    over = ""
    if floor_ok:
        reason = "" if pick is best else _contradicted(best, series, position)
        if not reason:
            return None
        over = f" over '{best['product'].title}' ({reason})"
    product = pick["product"]
    known = local_hours and local_hours > 0 and (product.hours or 0) > 0
    runtime = (f"runtime {_clock(product.hours)} vs your {_clock(local_hours)} files within "
               f"{round(tolerance * 100)}%" if known else "runtime could not be compared")
    note = (f"published on series evidence{over}, not on its title: catalog series '{product.series}' "
            f"Book {position} matches your folder, author {pick['author_sim']:.2f}, "
            f"{product.language}, {runtime} - graded LOW{NOT_AUTO}")
    return pick, note


def _promotion_margin(ranked: list[dict], pick: dict) -> float:
    """``pick``'s margin over the strongest rival that counts (_pick_and_margin's rivals), never
    negative: a promoted candidate often scores below the pick it replaced."""
    rivals = [s["score"] for s in ranked if s is not pick and not s["knockoff"]
              and not _same_work(s["product"], pick["product"])
              and not (_series_sibling(s["product"], pick["product"])
                       and pick["title_sim"] > s["title_sim"])]
    return round(max(pick["score"] - max(rivals, default=0.0), 0.0), 3)


#: the most catalog searches one reading of a unit may make, the keyword fallback included
MAX_QUERIES = 8
#: how many title_variants readings are each asked of the catalog
MAX_VARIANT_QUERIES = 4
#: rip noise that never appears in a catalog title; "read by ..." / "narrated by ..." run to the end
_RIP_NOISE_RE = re.compile(
    r"\bchapterized\b|\b\d+\s*kbps\b|\bby\s+chapter\b|\(\s*mp3\s*\)|\b(?:read|narrated)\s+by\b.*$",
    re.IGNORECASE,
)


def strip_rip_noise(title: str) -> str:
    """"Killing Floor Chapterized 64kbps (Read by Dick Hill)" -> "Killing Floor"."""
    text = _RIP_NOISE_RE.sub(" ", title or "")
    text = re.sub(r"\(\s*\)", " ", text)
    return re.sub(r"\s+", " ", text).strip(" -_.,;(")


def search_queries(title: str, author: str) -> tuple[list[dict], int, str]:
    """The catalog searches for one reading: (queries, how many lead with variant readings, the
    cleaned title the keyword fallback uses).

    In order, deduplicated: each title_variants reading (at most MAX_VARIANT_QUERIES), the
    rip-noise-stripped best reading, title + author for the raw title and the best reading, then
    the author alone. Title queries are trimmed so the list plus the one keyword fallback never
    exceed MAX_QUERIES. Audible's ``title=`` filter is strict ("Private 20 - Private Dublin" finds
    nothing), so the readings are what find the book.
    """
    titled: list[dict] = []

    def add(query: dict) -> None:
        if query not in titled:
            titled.append(query)

    cleaned = ""
    n_variants = 0
    variants = title_variants(title)[:MAX_VARIANT_QUERIES] if title else []
    if variants:
        for variant in variants:
            add({"title": variant})
        n_variants = len(titled)
        cleaned = strip_rip_noise(variants[-1]) or variants[-1]
        add({"title": cleaned})
        if author:
            add({"title": title, "author": author})
            add({"title": cleaned, "author": author})
    tail = [{"author": author}] if author else []
    titled = titled[: MAX_QUERIES - 1 - len(tail)]  # one slot stays free for the keyword fallback
    return titled + tail, min(n_variants, len(titled)), cleaned


def _author_name(text: str) -> str:
    """An author string without a trailing annotation.

    The watcher sends "Michael J. Sullivan (Riyria Chronicles)" so the tracker can tell series apart;
    the catalogue answers "Michael J. Sullivan". Whole-string similarity against the annotated form
    scored 0.667 for a perfect author, which alone held a certain match at MEDIUM.
    """
    return re.sub(r"\s*[\(\[][^)\]]*[\)\]]\s*$", "", str(text or "")).strip()


#: what separates a title echo from the name in an author tag: "Dead to Rights - J.N. Chaney"
_TITLE_ECHO_SEP = re.compile(r"\s+[-–—]\s+|\s*:\s+")
#: co-author lists in one author string: "Sara Clancy, Scare Street", "Lee Child; Jeff Harding"
_AUTHOR_LIST_SEP = re.compile(r"\s*[,;/]\s*")


def strip_title_echo(author: str, title: str) -> str:
    """AB-MATCH-TAGS: ``author`` without a leading echo of ``title``.

    Some files carry an author tag shaped "<Title> - <Author>" ("Thrilling Tales of Modern Men -
    Danny McBride"); scored whole against the catalogue's "Danny McBride" it gave 0.46. Only a head
    that IS the title (any title_variants reading, normalised) followed by " - ", " – ", " — " or
    ": " and a non-empty name is removed; any other author string is returned unchanged.
    """
    text = author or ""
    if not text or not title:
        return text
    heads = {norm(v) for v in title_variants(title)} - {""}
    for sep in _TITLE_ECHO_SEP.finditer(text):
        rest = text[sep.end():].strip()
        if rest and norm(text[:sep.start()]) in heads:
            return rest
    return text


def author_sim(author: str, catalog_authors) -> float:
    """Best ``sim`` of the file's author against any catalogue author, the file side read per name.

    AB-MATCH-TAGS: the catalogue side has always been a list (``product.authors``); a file side of
    "Addison Aldrich, Aaron Abrams" is a list too, so each name is compared as well as the whole
    string. The whole string stays a reading, so a "McBride, Danny" form never scores lower than it
    did; a list none of whose names is the catalogue's author gains nothing.
    """
    base = _author_name(author)
    if not base:
        return 0.0
    names = [base] + [n for n in _AUTHOR_LIST_SEP.split(base) if n and n != base]
    return max((sim(n, _author_name(a)) for n in names for a in catalog_authors), default=0.0)


def _score_product(product: Product, title: str, author: str, local_hours: float) -> dict:
    # whole-string over a few normalised readings of the folder title: release tags and a
    # "Series NN - Title" echo are dropped, but a catalog title that is only one window of
    # the folder name ("Dune" in "Dune Messiah") never scores as an exact match
    t_sim = title_score(title, product)
    a_sim = author_sim(author, product.authors) if author else 0.0
    # without a known author the title is the only evidence we have
    total = 0.60 * t_sim + 0.40 * a_sim if author else t_sim
    penalized = language_penalized(product.language)
    if penalized:
        total *= LANGUAGE_PENALTY
    return {
        "product": product,
        "score": round(total, 3),
        "title_sim": round(t_sim, 3),
        "author_sim": round(a_sim, 3),
        "language_penalized": penalized,
        "runtime_delta_pct": runtime_delta_pct(local_hours, product.hours),
        # tie-breakers only: the raw whole-string title, then the runtime gap
        "whole_sim": sim(title, product.title) if title else 0.0,
        # the runtime ranking compares (RUNTIME-RANK): the search's own, or the product detail's
        # when the search listed none (_enrich_runtime). Never a score, a grade or the Product's hours
        "rank_hours": product.hours if (product.hours or 0) > 0 else 0.0,
    }


def _hint_entry(asin: str, title: str, author: str, local_hours: float) -> dict | None:
    """The scored entry for an ASIN found in the torrent name, or None.

    Evidence, never an override: it enters the pool only when the catalog knows the ASIN and its
    title clears TITLE_FLOOR against the wanted one, and it is scored and graded exactly like any
    other candidate - no boost, so a hint naming another work loses to the exact title. A record
    with no language is unknown (penalised, capped at MEDIUM), never assumed English. The catalog
    search's own entry for the same ASIN replaces this one (see _score_reading).
    """
    try:
        book = catalog.book(asin)
    except Exception:  # a lookup failure is "no hint", never a crash in matching
        return None
    if not isinstance(book, dict) or not book.get("asin"):
        return None
    product = _product_from_book(book, default_language="")
    if not title or floor_sim(title, product) < TITLE_FLOOR:
        return None
    entry = _score_product(product, title, author, local_hours)
    entry["hinted"] = True
    return entry


def _hint_conflict(asin_hint: str, scored: dict[str, dict], pick: Product) -> str:
    """The note when the ASIN in the name entered the pool as another work than ``pick``, else ""."""
    entry = scored.get(asin_hint) if asin_hint else None
    if not entry or entry["product"].asin == pick.asin or _same_work(entry["product"], pick):
        return ""
    return (f"the ASIN in the name ({asin_hint}, '{entry['product'].title}') is another book than "
            "the catalog hit")


def _score_reading(title: str, author: str, local_hours: float, asin_hint: str = "") -> dict[str, dict]:
    """Every candidate the catalog offers for one (title, author) reading, scored."""
    scored: dict[str, dict] = {}
    if asin_hint:
        entry = _hint_entry(asin_hint, title, author, local_hours)
        if entry:
            scored[entry["product"].asin] = entry
    queries, n_variants, cleaned = search_queries(title, author)
    titled_found = 0
    for i, query in enumerate(queries):
        found = catalog.search(limit=10, **query)
        if "title" in query:
            titled_found += len(found)
        for product in found:
            # the search's own entry replaces the hint's: the hint only vouches it is in the pool
            if product.asin not in scored or scored[product.asin].get("hinted"):
                scored[product.asin] = _score_product(product, title, author, local_hours)
        # the early stop waits for every variant reading: a 0.95 on the raw title must not
        # keep the cleaner readings from being asked
        if i + 1 >= n_variants and _top_score(scored) >= 0.95 and len(scored) >= 3:
            break
    if title and cleaned and titled_found == 0 and len(queries) < MAX_QUERIES:
        for product in catalog.search(limit=10, keywords=cleaned):
            if product.asin not in scored or scored[product.asin].get("hinted"):
                scored[product.asin] = _score_product(product, title, author, local_hours)
    return scored


def _top_score(scored: dict[str, dict]) -> float:
    return max((s["score"] for s in scored.values()), default=-1.0)


def _rank_productions(entries) -> None:
    """Set each entry's ``rank_score``: its score, except that a production the folder did not
    ask for (``unwanted_production``) never ranks above the wanted production of the same work.

    Its rank score is held to the best wanted, non-knockoff same-work peer's score, and
    _rank_key breaks the then-equal scores toward the wanted one: a GraphicAudio dramatization
    whose "Book 1" subtitle out-scores the plain edition's "Volume 1" still sorts just below it
    for a plain folder - and stays above everything the plain edition beats. Against a
    different work only an exact score tie is broken this way. The score itself is untouched.
    """
    entries = list(entries)
    for entry in entries:
        entry["rank_score"] = entry["score"]
        if not entry.get("unwanted_production"):
            continue
        peers = [
            p["score"]
            for p in entries
            if not p.get("unwanted_production") and not p.get("knockoff")
            and _same_work(p["product"], entry["product"])
        ]
        if peers:
            entry["rank_score"] = min(entry["score"], max(peers))


#: the most product-detail lookups one match makes to learn the runtimes the search did not list
#: (RUNTIME-RANK). Each goes through the catalogue's URL memo, so a warm cache costs no request
RUNTIME_ENRICH_MAX = 5


def _detail_hours(asin: str) -> float:
    """The runtime in hours on the catalogue's product detail for ``asin``: the memoised record
    first (``cached_book``, never a request), then ``book``. 0.0 when it is missing or the lookup
    failed - unknown, never an error in matching."""
    try:
        record = catalog.cached_book(asin)
        if record is None:
            record = catalog.book(asin)
    except Exception:  # a lookup failure is "unknown", never a crash in matching
        return 0.0
    if not isinstance(record, dict) or not record.get("asin"):
        return 0.0
    # Audnex answers camelCase; an Audible-shaped record says runtime_length_min
    minutes = record.get("runtimeLengthMin")
    if minutes is None:
        minutes = record.get("runtime_length_min")
    try:
        minutes = float(minutes or 0)
    except (TypeError, ValueError):
        return 0.0
    if not 0 < minutes < float("inf"):
        return 0.0
    return round(minutes / 60, 2)


def _enrich_runtime(entries) -> int:
    """Fill ``rank_hours`` from the product detail for at most RUNTIME_ENRICH_MAX candidates the
    search listed no runtime for, best preliminary rank first. Returns how many were looked up.

    Ranking evidence only: the Product (and with it the score, the runtime gate and the grade) is
    untouched. A lone candidate has nothing to be ordered against, so it is never looked up."""
    entries = list(entries)
    if len(entries) < 2:
        return 0
    missing = [e for e in sorted(entries, key=_rank_key, reverse=True) if e.get("rank_hours", 0) <= 0]
    for entry in missing[:RUNTIME_ENRICH_MAX]:
        entry["rank_hours"] = _detail_hours(entry["product"].asin)
    return min(len(missing), RUNTIME_ENRICH_MAX)


def _conflicted(entry: dict) -> bool:
    """Another edition, another series volume, or one book of a collection folder."""
    return bool(entry.get("edition_conflict") or entry.get("veto") or entry.get("collection_conflict"))


def runtime_conflict(local_hours, catalog_hours, tolerance: float) -> bool:
    """Both runtimes known and further apart than ``tolerance`` (max_runtime_delta) - the same test
    as runtime_ok. Unknown on either side is no conflict: it ranks nothing down."""
    try:
        local, cat = float(local_hours or 0), float(catalog_hours or 0)
    except (TypeError, ValueError):
        return False
    return local > 0 and cat > 0 and not runtime_ok(local, cat, tolerance)


def _title_head(text: str) -> str:
    """The edition-stripped head of a catalog title: the part before the first colon, lowercased,
    punctuation removed, whitespace collapsed. "World War Z: The Complete Edition" -> "world war z"."""
    head = (text or "").split(":", 1)[0].lower()
    return " ".join(re.sub(r"[^\w\s]", " ", head).split())


def _may_lift(entry: dict, above: dict) -> bool:
    """Same-work guard: see docs/known-issues.md."""
    if entry["title_sim"] >= above["title_sim"]:
        return True
    head = _title_head(entry["product"].title)
    return bool(head) and head == _title_head(above["product"].title)


def _rank_runtime(entries, title: str, local_hours: float, tolerance: float) -> None:
    """RUNTIME-RANK: set each entry's ``runtime_conflict`` and, where it applies, ``runtime_over``.

    A candidate whose runtime conflicts with the files ranks below a candidate whose runtime is
    known and agrees - but only below one that is a genuine title match for the same reading and
    no knockoff: its ``title_sim`` clears TITLE_FLOOR, and so does the ``floor_sim`` the pick itself
    is held to (a promotion must never turn into "no catalog match"); its ``author_sim`` is no worse
    than the conflict candidate's (both unknown is equal); and it carries no language penalty and
    is no unwanted production (_rank_productions) where the conflict candidate is not - a
    translation or a dramatization whose length happens to fit is another production, not a
    sibling recording. Runtime separates sibling recordings; it never stands in for a title.

    RUNTIME-RANK-2, the same-work guard (_may_lift): it takes the place of a conflict candidate
    only when its ``title_sim`` is at least that candidate's, or both catalog titles share one
    edition-stripped head. A conflict candidate it may not take the place of is not a wall - a
    higher conflict candidate of the same work still may be taken, but only one whose ``title_sim``
    is at least that of every candidate it passed over on the way up: a same-author different book
    is never lifted over a closer title, nor carried past one.

    Done as a tie-tier in _rank_key: such a candidate is placed directly above the highest conflict
    candidate it may pass (walking up from its own place, never past one it may not on author,
    language or production, never across the _conflicted tier). Whatever ranked above that
    conflict candidate still does, and with no conflict anywhere the order is exactly today's.
    """
    entries = list(entries)
    for entry in entries:
        entry["runtime_conflict"] = runtime_conflict(local_hours, entry.get("rank_hours"), tolerance)
        entry["runtime_over"] = None
        entry["runtime_pos"] = None
    if not any(e["runtime_conflict"] for e in entries):
        return
    base = sorted(entries, key=_rank_key, reverse=True)
    for i, entry in enumerate(base):
        # the place today's order gives it: breaks the exact ties the lifted key must slot between
        entry["runtime_pos"] = i
    for i, entry in enumerate(base):
        # agreement, not absence: an unknown runtime, or catalog junk, promotes nothing
        if entry["runtime_conflict"] or entry.get("rank_hours", 0) <= 0 or entry.get("knockoff"):
            continue
        if entry["title_sim"] < TITLE_FLOOR:
            continue
        if not title or floor_sim(title, entry["product"]) < TITLE_FLOOR:
            continue
        over = None
        held = None  # the closest title_sim of a conflict candidate it may not take the place of
        for above in reversed(base[:i]):
            if _conflicted(above) != _conflicted(entry):
                break
            if not above["runtime_conflict"]:
                continue
            if entry["author_sim"] < above["author_sim"]:
                break
            if entry["language_penalized"] and not above["language_penalized"]:
                break
            if entry.get("unwanted_production") and not above.get("unwanted_production"):
                break
            if not _may_lift(entry, above) or (held is not None and above["title_sim"] < held):
                # RUNTIME-RANK-2: not the same work, or it would carry the entry past a closer title
                held = above["title_sim"] if held is None else max(held, above["title_sim"])
                continue
            over = above
        entry["runtime_over"] = over


#: AB-NARRATOR-MATCH: "read by" / "narrated by" leading a narrator string ("Narrated by: Jeff Hays")
_NARRATOR_PHRASE = re.compile(r"^\s*(?:read|narrated)\s+by\b[\s:,\-–—]*")
#: several narrators in one string: "Kate Reading & Michael Kramer", "A; B", "A, B", "A and B"
_NARRATOR_SPLIT = re.compile(r"\s*(?:;|&|,)\s*|\s+and\s+")
#: catalogue entries that name nobody: a full cast is not a person the file's narrator can contradict
_NO_PERSON = frozenset({"full cast", "a full cast", "cast", "various", "various narrators", "uncredited",
                        "anonymous", "unknown", "narrator", "unknown narrator"})
#: honorifics and suffixes that are no part of the name compared ("Sir Ian McKellen", "Jr.")
_NAME_AFFIXES = frozenset({"sir", "dame", "dr", "mr", "mrs", "ms", "prof", "jr", "sr", "ii", "iii", "iv"})


def narrator_keys(text: str) -> set[tuple[str, str]]:
    """The people named in a narrator string, each as (first initial, surname); empty when it names
    nobody. Casefolded, diacritics stripped, a leading "read by" / "narrated by" dropped, split on
    ``;`` ``&`` ``,`` and " and ", punctuation dropped, whitespace collapsed. A one-word name has no
    initial: ("", "hays")."""
    text = unicodedata.normalize("NFKD", str(text or "").casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    keys: set[tuple[str, str]] = set()
    for part in _NARRATOR_SPLIT.split(_NARRATOR_PHRASE.sub("", text)):
        part = re.sub(r"[^\w\s]", "", _NARRATOR_PHRASE.sub("", part)).replace("_", " ")
        words = [w for w in part.split() if w not in _NAME_AFFIXES]
        if not words or " ".join(words) in _NO_PERSON:
            continue
        keys.add((words[0][0] if len(words) > 1 else "", words[-1]))
    return keys


def _same_person(a: tuple[str, str], b: tuple[str, str]) -> bool:
    """Surname and first initial both match; a one-word name agrees on the surname alone (lenient on
    purpose: a wrong blocker is worse than no blocker)."""
    return a[1] == b[1] and (a[0] == b[0] or not a[0] or not b[0])


def narrators_agree(file_narrator: str, catalog_narrators) -> bool | None:
    """True when any person the file names reads the candidate, False when the candidate names people
    and none of them is the file's, None when either side names nobody - unknown, never a conflict."""
    mine = narrator_keys(file_narrator)
    theirs = set().union(*(narrator_keys(n) for n in catalog_narrators or [])) if catalog_narrators else set()
    if not mine or not theirs:
        return None
    return any(_same_person(a, b) for a in mine for b in theirs)


def _may_take_place(entry: dict, best: dict, title: str) -> bool:
    """May ``entry`` be ranked above ``best`` on narrator agreement? Only when it already clears every
    gate ``best`` clears: the title floor (title_sim and floor_sim), no knockoff, no worse conflict
    tier, production, language, author or runtime. Narrator agreement orders; it never stands in for
    any other evidence."""
    if entry.get("knockoff") or (_conflicted(entry) and not _conflicted(best)):
        return False
    if entry.get("unwanted_production") and not best.get("unwanted_production"):
        return False
    if entry["language_penalized"] and not best["language_penalized"]:
        return False
    if entry["author_sim"] < best["author_sim"]:
        return False
    if entry.get("runtime_conflict") and not best.get("runtime_conflict"):
        return False
    return entry["title_sim"] >= TITLE_FLOOR and floor_sim(title, entry["product"]) >= TITLE_FLOOR


def _rank_narrator(ranked: list[dict], title: str, file_narrator: str) -> tuple[list[dict], str]:
    """AB-NARRATOR-MATCH: (ranked, note). When the folder names a narrator and the first-ranked
    candidate lists narrators none of whom is that one, the highest-ranked recording of the SAME work
    (_same_work) read by the folder's narrator is put first - if it clears every gate the first one
    does (_may_take_place). Nothing else moves; scores are untouched. With no narrator on either side,
    or no such candidate, ``ranked`` is returned as it was and the note is ""."""
    if not ranked or not file_narrator:
        return ranked, ""
    best = ranked[0]
    if narrators_agree(file_narrator, best["product"].narrators) is not False:
        return ranked, ""
    if not title or floor_sim(title, best["product"]) < TITLE_FLOOR:
        return ranked, ""
    for entry in ranked[1:]:
        if (_same_work(entry["product"], best["product"])
                and narrators_agree(file_narrator, entry["product"].narrators)
                and _may_take_place(entry, best, title)):
            note = (f"ranked first on narrator: read by {', '.join(entry['product'].narrators)} like your "
                    f"files ('{best['product'].title}' {best['product'].asin} is read by "
                    f"{', '.join(best['product'].narrators)})")
            return [entry] + [e for e in ranked if e is not entry], note
    return ranked, ""


def _base_rank_key(entry: dict) -> tuple:
    delta = entry.get("runtime_delta_pct")
    return (
        not _conflicted(entry),
        entry.get("rank_score", entry["score"]),
        not entry.get("unwanted_production", False),
        entry.get("whole_sim", 0.0),
        -abs(delta) if delta is not None else float("-inf"),
    )


def _rank_key(entry: dict) -> tuple:
    """A candidate of another edition (``edition_conflict``), another series volume (``veto``) or
    one book of a collection folder (``collection_conflict``) below every other; then rank score
    (see _rank_productions); equal scores go to the production the folder asked for, then the
    closer raw title, then the closer runtime.

    The runtime tie-tier (RUNTIME-RANK, see _rank_runtime): a candidate lifted over a runtime
    conflict (``runtime_over``) takes that candidate's key and sorts directly above it; several
    lifted over the same one keep their own order. Ties are broken by the place today's order
    gave each (``runtime_pos``), so nothing that ranked above the conflict candidate - even at an
    exactly equal key - is passed. Without a conflict there is no place and the order is the one
    above."""
    over = entry.get("runtime_over")
    anchor = over if over is not None else entry
    return _base_rank_key(anchor) + (
        -(anchor.get("runtime_pos") or 0),
        over is not None,
        -(entry.get("runtime_pos") or 0),
    )


#: grade() never says HIGH when the floor was only reached by a window covering less of the title
MIN_HIGH_WINDOW_COVERAGE = 0.60


def _pick_and_margin(ranked: list[dict]) -> tuple[dict, float]:
    """The best candidate and its margin over the strongest rival that counts.

    Rivals that never count: other editions of the same work (duplicate editions are not
    ambiguity), knockoffs (catalog junk is not ambiguity either), and another volume of the pick's
    own series the pick's title reads better than (see _series_sibling). With no rival left the
    margin is the best score itself - decisive.

    When rivals sit within CORROBORATION_WINDOW of the best, the best and those rivals are
    checked against Audnex. Only evidence moves anything: a best that Audnex contradicts
    (False) gives way to a corroborated contender, and a rival Audnex contradicts never eats a
    corroborated best's margin. An unknown answer (None: no record, lookup failed) displaces no
    leader, removes no rival and widens no margin. With no close rival nothing is looked up, so a
    missing Audnex record can never demote a lone match.
    """
    best = ranked[0]

    def rivals_of(pick: dict) -> list[dict]:
        return [
            s
            for s in ranked
            if s is not pick and not s["knockoff"] and not _same_work(s["product"], pick["product"])
            # another volume of the pick's series is not ambiguity when the pick's title reads
            # better than it: only a rival the title evidence cannot separate still counts
            and not (_series_sibling(s["product"], pick["product"])
                     and pick["title_sim"] > s["title_sim"])
        ]

    rivals = rivals_of(best)
    if not best["knockoff"]:
        close = [r for r in rivals if best["score"] - r["score"] < CORROBORATION_WINDOW]
        close = close[:CORROBORATION_MAX_RIVALS]
        if close:
            for entry in [best, *close]:
                entry["corroborated"] = corroborated(entry["product"])
            if best["corroborated"] is False:
                # Audnex contradicts the leader; a corroborated contender takes its place. An
                # unknown leader stays: proving a rival exists says nothing about the query
                backed = [r for r in close
                          if r["corroborated"] and not _conflicted(r)]
                if backed:
                    best = backed[0]  # highest-scoring corroborated contender
                    rivals = rivals_of(best)
            if best["corroborated"]:
                # rivals Audnex contradicts step aside; unknown and unchecked (farther) ones still
                # count - only evidence removes a rival
                rivals = [r for r in rivals if r["corroborated"] is not False]
    top_rival = max((r["score"] for r in rivals), default=0.0)
    # a pick ranked first for something other than its score (it agrees with the folder's edition
    # markers, a higher-scoring rival does not) is not ahead of that rival: margin 0, never negative
    return best, round(max(best["score"] - top_rival, 0.0), 3)


def runtime_gate(local_hours: float, catalog_hours: float, tolerance: float) -> str:
    """The note that holds a searched match at LOW on runtime, or "" when the runtime corroborates it.

    The same test as runtime_ok. Unknown is not wrong, but it is not agreement either: a runtime
    that could not be compared routes the book to a person and says so - it never rejects the match.
    """
    try:
        local, cat = float(local_hours or 0), float(catalog_hours or 0)
    except (TypeError, ValueError):
        local = cat = 0.0
    if local <= 0 or cat <= 0:
        mine = f"{local}h" if local > 0 else "unknown"
        theirs = f"{cat}h" if cat > 0 else "unknown"
        return (f"runtime could not be compared (your files {mine}, catalog {theirs}) - "
                f"graded LOW{NOT_AUTO}")
    if runtime_ok(local, cat, tolerance):
        return ""
    gap = round(abs(local - cat) / cat * 100)
    return (f"runtime {local}h vs catalog {cat}h ({gap}% apart, over the {round(tolerance * 100)}% "
            f"tolerance) - graded LOW{NOT_AUTO}")


def author_gate(author: str, author_from_series: bool) -> str:
    """The note that holds a searched match at LOW for want of author evidence, or "".

    An author the folder never named - none at all (the catalog's is shown), or one inferred from
    the series name and then found on the series' own books - corroborates nothing.
    """
    if author and not author_from_series:
        return ""
    if author:
        return (f"the folder named no author ('{author}' was inferred from the series name) - "
                "graded LOW so a person confirms the match")
    return "author taken from catalog: the folder named no author - graded LOW so a person confirms the match"


def grade(match: Match) -> str:
    """Grade corroborating title and author evidence, or a unique exact title with agreeing runtime."""
    if not match.product:
        return "NONE"
    if (match.knockoff or match.edition_conflict or match.veto or match.hint_conflict
            or match.collection_note):
        # the best hit is a summary / review / zero-runtime stub, another edition than the folder's
        # (box set, abridgment), or it contradicts what the folder states (another volume, the
        # ASIN in its name names another book, or one book of a folder that holds several): a
        # person decides. LOW, not MEDIUM, so no
        # auto-convert tier (not even "medium") converts it unseen
        return "LOW"
    if match.runtime_note:
        # MATCH-HOLES: the runtime is outside the tolerance, or could not be compared: LOW
        return "LOW"
    if match.series_promotion:
        # AB-MATCH-L23: published on series evidence, not on its title - a person confirms it
        return "LOW"
    if match.series_conflict:
        # 2026-12-23-matching-3: the folder names one series, the catalog lists the pick in another
        return "LOW"
    if match.corroborated is False:
        # 2026-12-23-matching-5: Audnex has a record for the pick and it disagrees - explicit negative
        # evidence, and no corroborated rival took its place. A person decides
        return "LOW"
    if not match.author_known or match.author_from_series:
        if (match.title_only and not match.author_from_series and not language_penalized(match.language)
                and not (match.unasked_adaptation or match.missing_adaptation)):
            return "HIGH"
        return "LOW"
    # a foreign-language hit must never auto-convert at HIGH confidence: it still has to clear
    # the normal title / author / margin gates, and is then capped at MEDIUM. The scorer's rule,
    # so grade, scorer and panel agree: a blank language is not confirmed English and is capped too
    foreign = language_penalized(match.language)
    title, author = match.title_sim, match.author_sim
    window_only = match.title_window_coverage < MIN_HIGH_WINDOW_COVERAGE
    # an adaptation the folder never asked for (a GraphicAudio [Dramatized Adaptation] found for a
    # plain folder) is the right book in a different production: capped at MEDIUM, like a foreign
    # hit. At the default AUTO_CONVERT=high a MEDIUM waits for the operator's click, so a silent
    # wrong conversion becomes a visible choice. Not LOW: title and author genuinely match, so it
    # stays a useful suggestion. A folder that names the adaptation is not capped. The other
    # direction costs the same: a folder that names an adaptation and a plain pick
    # (missing_adaptation) is the right book in the wrong production too - MEDIUM at most
    adaptation = bool(match.unasked_adaptation or match.missing_adaptation)
    if (title >= 0.88 and author >= 0.85 and match.margin >= 0.05 and not window_only
            and not foreign and not adaptation):
        return "HIGH"
    # MEDIUM is one config change from auto-converting: a catalog title that is only one
    # window of the folder name is held at LOW here too. A foreign hit may still reach MEDIUM
    if title >= 0.85 and author >= 0.60 and match.margin > 0 and not window_only:
        return "MEDIUM"
    return "LOW"


def runtime_ok(local_hours: float, catalog_hours: float, tolerance: float) -> bool:
    """False when the file is a different edition (radio drama, abridged, omnibus).

    A catalogue answer with no runtime is **not** agreement: nothing corroborates the edition, so
    the book is held for a person instead of written unseen. (``is_knockoff`` only flags a
    zero-runtime candidate when a real edition sits beside it, so a lone no-runtime answer used to
    reach HIGH and convert with the one guard against a wrong edition silently disabled.)
    """
    if catalog_hours <= 0:
        return False
    return abs(local_hours - catalog_hours) / catalog_hours <= tolerance

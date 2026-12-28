"""Discover by author or narrator from the library (docs/discover-by-person.md).

The From your library select, the Narrator box, and a person search that is a browse (release-date order,
pages 0..4, credited rows only, the library's languages) rather than one relevance hit. Nothing here touches
the network: the catalog is faked at ``catalog._get_json``, ``catalog.query`` or ``catalog.query_page``.
"""

import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest
import urllib.parse
from unittest import mock

from audiobind import catalog, discover, series, web
from audiobind.catalog import Product
from audiobind.state import State, UnitState

try:
    from discoverpage import wait_for
    from live import LiveServerCase
except ImportError:
    from tests.discoverpage import wait_for
    from tests.live import LiveServerCase


def prod(asin, title, authors=("Brandon Sanderson",), narrators=("Michael Kramer",), language="english",
         release_date="2010-01-01", series_name="", sequence=""):
    return Product(asin=asin, title=title, authors=list(authors), narrators=list(narrators),
                   language=language, release_date=release_date, series=series_name, sequence=sequence,
                   hours=10.0, image=f"https://m.media-amazon.com/images/I/{asin}.jpg")


class StateCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.schedule = mock.patch.object(series.REFRESHER, "schedule", return_value=False)
        self.schedule.start()
        self.n = 0

    def tearDown(self):
        self.schedule.stop()
        self.state.close()
        self.dir.cleanup()

    def own(self, title, author, narrators=(), language="english", overrides=None, unit_author=None):
        self.n += 1
        detail = {"match": {"title": title, "authors": [author], "narrators": list(narrators),
                            "language": language}}
        path = f"lib/{self.n:03d}"
        self.state.save(UnitState(path=path, status="converted", title=title,
                                  author=author if unit_author is None else unit_author,
                                  detail=json.dumps(detail), output=""))
        if overrides:
            self.state.set_overrides(path, overrides)
        return path


class Pages:
    """A fake catalog.query_page: answers page N from ``pages`` (None = a failed request), records calls."""

    def __init__(self, pages, total):
        self.pages = pages
        self.total = total
        self.calls = []

    def __call__(self, **kw):
        self.calls.append(kw)
        page = self.pages[kw.get("page", 0)] if kw.get("page", 0) < len(self.pages) else []
        return None if page is None else (list(page), self.total)


# ------------------------------------------------------------------ 1. the library people list
class TestLibraryPeople(StateCase):
    def test_authors_and_narrators_counted_merged_and_sorted(self):
        self.own("Mistborn", "Brandon Sanderson", ["Michael Kramer"])
        self.own("Elantris", "brandon sanderson", ["Jack Garrett"])
        self.own("Warbreaker", "Brandon Sanderson", ["Alyssa Bresnahan", "Michael Kramer"])
        self.own("The Wheel", "Robert Jordan", ["Michael Kramer", "Kate Reading"])
        self.own("Dune", "Frank Herbert", ["Full Cast"])
        self.own("Old One", "Aaron Aardvark", ["Various"])
        people = discover.library_people(self.state)
        # most used spelling kept, one count per book, by count then name
        self.assertEqual(people["authors"], [["Brandon Sanderson", 3], ["Aaron Aardvark", 1],
                                             ["Frank Herbert", 1], ["Robert Jordan", 1]])
        self.assertEqual(people["narrators"], [["Michael Kramer", 3], ["Alyssa Bresnahan", 1],
                                               ["Jack Garrett", 1], ["Kate Reading", 1]])
        json.dumps(people)  # JSON-safe

    def test_author_from_the_unit_and_an_override_wins(self):
        self.own("Book A", "Matched Author", unit_author="Unit Author")
        self.own("Book B", "Matched Author", overrides={"authors": ["Override Author"],
                                                        "narrator": "Ray Porter; Full Cast"})
        people = discover.library_people(self.state)
        self.assertEqual(people["authors"], [["Override Author", 1], ["Unit Author", 1]])
        self.assertEqual(people["narrators"], [["Ray Porter", 1]])

    def test_titleless_and_malformed_rows_add_nobody(self):
        self.state.save(UnitState(path="lib/x", status="review", title="", author="Ghost Author",
                                  detail=json.dumps({"match": {"narrators": ["Ghost Narrator"]}})))
        self.state.save(UnitState(path="lib/y", status="review", title="Odd", author="",
                                  detail="{not json", output=""))
        people = discover.library_people(self.state)
        self.assertEqual(people, {"authors": [], "narrators": []})

    def test_a_row_that_raises_is_left_out(self):
        self.own("Mistborn", "Brandon Sanderson", ["Michael Kramer"])
        with mock.patch.object(discover, "_row_narrators", side_effect=TypeError("odd row")):
            self.assertEqual(discover.library_people(self.state), {"authors": [], "narrators": []})


# ------------------------------------------------------------------ 2. the page
class TestThePage(StateCase):
    def test_narrator_box_and_the_dropdown(self):
        self.own("Mistborn", "Brandon Sanderson", ["Michael Kramer"])
        self.own("Elantris", "Brandon Sanderson", ["Jack <Garrett>"])
        page = web.render_discover(self.state, "search")
        self.assertIn('name="narrator"', page)
        self.assertIn('aria-label="Narrator"', page)
        self.assertIn('placeholder="Narrator (optional)"', page)
        self.assertIn('class="ab-search ab-disc-narrator"', page)
        self.assertIn('<label for="ab-disc-person">From your library</label>', page)
        self.assertIn('<select id="ab-disc-person" class="ab-disc-person">', page)
        self.assertIn('<option value="">Pick an author or narrator</option>', page)
        self.assertIn('<optgroup label="Authors"><option value="author:Brandon Sanderson">'
                      "Brandon Sanderson (2)</option></optgroup>", page)
        self.assertIn('<optgroup label="Narrators">', page)
        self.assertIn('<option value="narrator:Michael Kramer">Michael Kramer (1)</option>', page)
        self.assertIn('value="narrator:Jack &lt;Garrett&gt;">Jack &lt;Garrett&gt; (1)</option>', page)
        self.assertNotIn("<Garrett>", page)
        self.assertIn("Search the Audible catalog by title, author or narrator.", page)
        # the select comes between the intro and the form
        self.assertLess(page.index('class="ab-disc-intro"'), page.index('id="ab-disc-person"'))
        self.assertLess(page.index('id="ab-disc-person"'), page.index('class="ab-disc-form"'))

    def test_no_dropdown_on_an_empty_library(self):
        page = web.render_discover(self.state, "search")
        self.assertNotIn("ab-disc-person", page)
        self.assertIn('name="narrator"', page)

    def test_the_matching_option_is_selected(self):
        self.own("Mistborn", "Brandon Sanderson", ["Michael Kramer"])
        page = web.render_discover(self.state, "search", narrator="michael kramer")
        self.assertIn('<option value="narrator:Michael Kramer" selected>', page)
        self.assertNotIn('value="author:Brandon Sanderson" selected', page)
        self.assertIn('data-narrator="michael kramer"', page)
        page = web.render_discover(self.state, "search", "", "Brandon Sanderson")
        self.assertIn('<option value="author:Brandon Sanderson" selected>', page)
        # a title search is not a pick
        page = web.render_discover(self.state, "search", "mistborn", "Brandon Sanderson")
        self.assertNotIn(" selected>", page)

    def test_old_positional_callers_still_work(self):
        page = web.render_discover(self.state, "search", "dune", "herbert")
        self.assertIn('data-title="dune" data-author="herbert" data-narrator=""', page)

    def test_a_category_clears_the_narrator(self):
        page = web.render_discover(self.state, "search", genre="sci-fi")
        self.assertIn('data-title="" data-author="" data-narrator=""', page)
        self.assertIn('data-genre="sci-fi"', page)


# ------------------------------------------------------------------ 3. catalog.query_page
class TestQueryPage(unittest.TestCase):
    def params(self, get):
        return urllib.parse.parse_qs(urllib.parse.urlsplit(get.call_args[0][0]).query)

    def test_page_only_above_zero_sort_sent_total_returned(self):
        payload = {"products": [{"asin": "B0AAAAAAA1", "title": "Elantris"}], "total_results": 208}
        with mock.patch.object(catalog, "_get_json", return_value=payload) as get:
            products, total = catalog.query_page(author="Brandon Sanderson", limit=50, sort="ReleaseDate")
            first = self.params(get)
            products2, _ = catalog.query_page(author="Brandon Sanderson", limit=50, page=2,
                                              sort="ReleaseDate")
            second = self.params(get)
        self.assertEqual(([p.asin for p in products], total), (["B0AAAAAAA1"], 208))
        self.assertNotIn("page", first)
        self.assertEqual(first["products_sort_by"], ["ReleaseDate"])
        self.assertEqual(first["author"], ["Brandon Sanderson"])
        self.assertEqual(first["num_results"], ["50"])
        self.assertEqual(second["page"], ["2"])
        self.assertEqual(len(products2), 1)

    def test_no_terms_failure_and_odd_total(self):
        with mock.patch.object(catalog, "_get_json", return_value=None) as get:
            self.assertEqual(catalog.query_page(), ([], 0))
            self.assertEqual(get.call_count, 0)
            self.assertIsNone(catalog.query_page(narrator="Michael Kramer"))
        with mock.patch.object(catalog, "_get_json", side_effect=catalog.InvalidProduct("bad")):
            self.assertIsNone(catalog.query_page(narrator="Michael Kramer"))
        with mock.patch.object(catalog, "_get_json", return_value={"products": [], "total_results": "lots"}):
            self.assertEqual(catalog.query_page(narrator="Michael Kramer"), ([], 0))

    def test_query_keeps_its_old_shape(self):
        payload = {"products": [{"asin": "B0AAAAAAA1", "title": "Elantris"}], "total_results": 9}
        with mock.patch.object(catalog, "_get_json", return_value=payload) as get:
            found = catalog.query(title="elantris", narrator="Jack Garrett")
        params = self.params(get)
        self.assertIsInstance(found, list)
        self.assertEqual([p.asin for p in found], ["B0AAAAAAA1"])
        self.assertEqual(params["products_sort_by"], ["Relevance"])
        self.assertEqual(params["narrator"], ["Jack Garrett"])
        self.assertNotIn("page", params)
        with mock.patch.object(catalog, "_get_json", return_value=None):
            self.assertIsNone(catalog.query(title="x"))
        self.assertEqual(catalog.query(), [])


# ------------------------------------------------------------------ 4. narrator search with a title
class TestNarratorSearch(StateCase):
    def test_the_narrator_reaches_the_catalog_and_the_result(self):
        with mock.patch.object(catalog, "query", return_value=[prod("B0AAAAAAA1", "Mistborn")]) as query, \
                mock.patch.object(catalog, "query_page", side_effect=AssertionError("a title is no browse")):
            result = discover.search(self.state, "mistborn", "", narrator="  Michael   Kramer ")
        query.assert_called_once_with(title="mistborn", author="", narrator="Michael Kramer",
                                      limit=discover.SEARCH_LIMIT)
        self.assertEqual(result["narrator"], "Michael Kramer")
        self.assertNotIn("total", result)
        html = web._discover_results(result)
        self.assertIn("1 result for &#8220;mistborn&#8221;, read by &#8220;Michael Kramer&#8221;", html)

    def test_every_result_carries_the_narrator(self):
        self.assertEqual(discover.search(self.state)["narrator"], "")
        with mock.patch.object(catalog, "query", return_value=None):
            self.assertEqual(discover.search(self.state, "x", narrator="N")["narrator"], "N")

    def test_job_snapshot_carries_it_and_narrator_splits_jobs(self):
        jobs = discover.SearchJobs()
        self.addCleanup(lambda: jobs._pool and jobs._pool.shutdown(wait=False, cancel_futures=True))
        with mock.patch.object(catalog, "query", return_value=[prod("B0AAAAAAA1", "Mistborn")]) as query:
            plain = jobs.start(self.state, "mistborn", "")
            read = jobs.start(self.state, "mistborn", "", narrator="Michael Kramer")
            again = jobs.start(self.state, "MISTBORN", "", narrator="michael kramer")
            self.assertIsNot(plain, read)
            self.assertIs(read, again)
            snap = wait_for(jobs, read)
            wait_for(jobs, plain)
            asked = sorted(c.kwargs["narrator"] for c in query.call_args_list)
            self.assertEqual(asked, ["", "Michael Kramer"])
            genre = jobs.start(self.state, "", "", genre="sci-fi", narrator="Michael Kramer")
            wait_for(jobs, genre)  # inside the patch: the category asks the fake, never the network
        self.assertEqual(snap["narrator"], "Michael Kramer")
        self.assertEqual(snap["result"]["narrator"], "Michael Kramer")
        self.assertEqual((genre.narrator, genre.key[2]), ("", ""))


# ------------------------------------------------------------------ 5. person browse
class TestPersonBrowse(StateCase):
    def browse(self, pages, total, **kw):
        fake = Pages(pages, total)
        with mock.patch.object(catalog, "query_page", fake), \
                mock.patch.object(catalog, "query", side_effect=AssertionError("a browse is query_page")):
            result = discover.search(self.state, **kw)
        return result, fake

    def test_walks_pages_until_a_short_one_oldest_first(self):
        full = [prod(f"B0P0{n:06d}", f"Book {n}") for n in range(50)]
        short = [prod("B0P1000001", "Late Book", release_date="2024-01-01")]
        never = [prod("B0NEVER001", "Never")]
        result, fake = self.browse([full, short, never], 9999, author="Brandon Sanderson")
        self.assertEqual([c["page"] for c in fake.calls], [0, 1])
        self.assertTrue(all(c["sort"] == "ReleaseDate" and c["limit"] == 50 for c in fake.calls))
        self.assertEqual(fake.calls[0].get("author"), "Brandon Sanderson")
        self.assertNotIn("narrator", fake.calls[0])
        self.assertNotIn("title", fake.calls[0])
        self.assertEqual(len(result["results"]), 51)
        self.assertEqual(result["results"][-1]["asin"], "B0P1000001")  # catalog order kept
        self.assertEqual(result["total"], 9999)

    def test_stops_at_total_and_after_five_pages(self):
        full = [prod(f"B0P0{n:06d}", f"Book {n}") for n in range(50)]
        _, fake = self.browse([full, full, full], 100, narrator="Michael Kramer")
        self.assertEqual([c["page"] for c in fake.calls], [0, 1])  # 2 x 50 reaches total_results
        self.assertEqual(fake.calls[0].get("narrator"), "Michael Kramer")
        pages = [[prod(f"B0X{p}{n:06d}", f"Book {p}.{n}") for n in range(50)] for p in range(7)]
        result, fake = self.browse(pages, 391, narrator="Michael Kramer")
        self.assertEqual([c["page"] for c in fake.calls], [0, 1, 2, 3, 4])
        self.assertEqual((len(result["results"]), result["total"]), (250, 391))
        html = web._discover_results(result)
        self.assertIn("250 books read by &#8220;Michael Kramer&#8221;", html)
        self.assertIn("oldest first, first 250 of 391 catalog matches", html)

    def test_credit_filter_and_dedupe(self):
        rows = [prod("B0AAAAAAA1", "Mistborn"),
                prod("B0AAAAAAA2", "Fan Guide", authors=("Brandon Sanderson Fan Club",)),
                prod("B0AAAAAAA3", "Read by someone else", narrators=("Kate Reading",)),
                prod("B0AAAAAAA1", "Mistborn")]
        result, _ = self.browse([rows], 4, author="Brandon Sanderson", narrator="Michael Kramer")
        self.assertEqual([r["asin"] for r in result["results"]], ["B0AAAAAAA1"])
        html = web._discover_results(result)
        self.assertIn("1 book by &#8220;Brandon Sanderson&#8221;, read by &#8220;Michael Kramer&#8221;", html)
        # a complete walk cut only by the filters is not "the first N": no cap note
        self.assertIn('oldest first</span>', html)
        self.assertNotIn("catalog matches", html)

    def test_language_filter_and_its_fallback(self):
        self.own("Mistborn", "Brandon Sanderson", ["Michael Kramer"], language="English")
        rows = [prod("B0AAAAAAA1", "Mistborn"), prod("B0AAAAAAA2", "Nacidos de la bruma", language="spanish"),
                prod("B0AAAAAAA3", "No language", language="")]
        result, _ = self.browse([rows], 3, author="Brandon Sanderson")
        self.assertEqual([r["asin"] for r in result["results"]], ["B0AAAAAAA1", "B0AAAAAAA3"])
        foreign = [prod("B0AAAAAAA4", "Kinder der Nacht", language="german")]
        result, _ = self.browse([foreign], 1, author="Brandon Sanderson")
        self.assertEqual([r["asin"] for r in result["results"]], ["B0AAAAAAA4"])  # kept: nothing else
        html = web._discover_results(result)
        self.assertIn('oldest first</span>', html)
        self.assertNotIn("catalog matches", html)

    def test_rows_are_remembered_and_marked_without_series_order(self):
        rows = [prod("B0AAAAAAA2", "Book Two", series_name="Mistborn", sequence="2", release_date="2008"),
                prod("B0AAAAAAA1", "Book One", series_name="Mistborn", sequence="1", release_date="2009")]
        with mock.patch.object(discover, "series_order", side_effect=AssertionError("no series_order")):
            result, _ = self.browse([rows], 2, author="Brandon Sanderson")
        self.assertEqual([r["asin"] for r in result["results"]], ["B0AAAAAAA2", "B0AAAAAAA1"])
        self.assertIn("in_library", result["results"][0])
        self.assertIsNotNone(self.state.catalog_seen("B0AAAAAAA1"))

    def test_a_failed_page_and_the_empty_state(self):
        result, _ = self.browse([[prod(f"B0P0{n:06d}", f"Book {n}") for n in range(50)], None], 200,
                                author="Brandon Sanderson")
        self.assertFalse(result["ok"])
        self.assertIn("could not be reached", result["error"])
        result, _ = self.browse([[]], 0, narrator="Nobody Atall")
        self.assertEqual(result["results"], [])
        self.assertIn("Nothing in the Audible catalog for books read by &#8220;Nobody Atall&#8221;.",
                      web._discover_results(result))
        result, _ = self.browse([[]], 0, author="Nobody Atall")
        self.assertIn("Nothing in the Audible catalog for books by &#8220;Nobody Atall&#8221;.",
                      web._discover_results(result))


# ------------------------------------------------------------------ 6. routes
class TestRoutes(LiveServerCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(series.REFRESHER, "schedule", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_job_with_a_narrator(self):
        seen = []

        def fake(state, title="", author="", narrator="", limit=50):
            seen.append((title, author, narrator))
            return {"ok": True, "error": "", "title": title, "author": author, "narrator": narrator,
                    "results": [], "total": 0}

        with mock.patch.object(discover, "search", fake):
            status, job = self.request("/api/discover/job?narrator=Michael+Kramer")
            self.assertEqual(status, 200)
            self.assertEqual(job["narrator"], "Michael Kramer")
            done = wait_for(discover.JOBS, discover.JOBS.get(job["id"]))
        self.assertEqual(seen, [("", "", "Michael Kramer")])
        self.assertEqual(done["result"]["narrator"], "Michael Kramer")

    def test_all_empty_is_a_400_with_the_new_sentence(self):
        status, body = self.request("/api/discover/job?title=&author=&narrator=")
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "Type a title, an author or a narrator, then press Search.")

    def test_the_synchronous_api_accepts_a_narrator(self):
        status, body = self.request("/api/discover/search")
        self.assertEqual((status, body["narrator"]), (200, ""))
        with mock.patch.object(catalog, "query_page", return_value=([prod("B0AAAAAAA1", "Mistborn")], 1)):
            status, body = self.request("/api/discover/search?narrator=Michael+Kramer")
        self.assertEqual((status, body["narrator"], body["count"]), (200, "Michael Kramer", 1))

    def test_the_page_shell_carries_data_narrator(self):
        with mock.patch.object(discover, "search", side_effect=AssertionError("the page searched")):
            status, body = self.request("/discover?narrator=Michael+Kramer", raw=True)
        html = body.decode()
        self.assertEqual(status, 200)
        self.assertIn('id="ab-disc-live"', html)
        self.assertIn('data-narrator="Michael Kramer"', html)
        self.assertIn('name="narrator" type="search" maxlength="200" autocomplete="off" spellcheck="false" '
                      'placeholder="Narrator (optional)" value="Michael Kramer"', html)


# ------------------------------------------------------------------ 7. the page script
class TestTheScript(unittest.TestCase):
    def test_script_parses_and_has_the_person_listener(self):
        script = web.DISCOVER_SCRIPT
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to parse the page script")
        with tempfile.TemporaryDirectory() as tmp:
            js = pathlib.Path(tmp) / "discover.js"
            js.write_text(script, encoding="utf-8")
            proc = subprocess.run([node, "--check", str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("function abDiscRun(title, author, narrator, retry, genre)", script)
        self.assertIn("pick.id !== 'ab-disc-person'", script)
        self.assertIn("document.addEventListener('change'", script)
        self.assertIn("live.dataset.narrator", script)
        self.assertIn("q.get('narrator')", script)
        # every abDiscRun call passes five arguments (the declaration and the retry closure included)
        for call in re.findall(r"abDiscRun\(([^()]*)\)", script):
            self.assertEqual(call.count(",") + 1, 5, call)
        self.assertNotRegex(script, r"\bon(click|change)\s*=\s*['\"]")  # no inline handlers

    def test_the_person_pick_runs_the_browse(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page script")
        script = web.DISCOVER_SCRIPT
        start = script.index("document.addEventListener('change'")
        listener = script[start:script.index("window.addEventListener('popstate'")]
        fill = script[script.index("function abDiscFill("):script.index("document.addEventListener('submit'")]
        harness = """
const runs = [], pushed = [], marks = [];
let changeHandler = null;
const boxes = {title: {value: 't'}, author: {value: 'a'}, narrator: {value: 'n'}};
const pick = {id: 'ab-disc-person', value: 'narrator:Michael Kramer',
              options: [{value: ''}, {value: 'narrator:Michael Kramer'}]};
const document = {
  addEventListener: (kind, fn) => { if (kind === 'change') changeHandler = fn; },
  getElementById: id => id === 'ab-disc-live' ? {} : id === 'ab-disc-person' ? pick : null,
  querySelector: sel => sel === '.ab-disc-form' ? {elements: boxes} : null,
};
const history = {pushState: (s, t, url) => pushed.push(url)};
const location = {href: ''};
function abDiscRun(...args) { runs.push(args); }
function abGenreMark(key) { marks.push(key); }
__FILL__
__LISTENER__
changeHandler({target: pick});
pick.value = 'author:Brandon Sanderson';
changeHandler({target: pick});
console.log(JSON.stringify({runs, pushed, marks, boxes}));
""".replace("__FILL__", fill).replace("__LISTENER__", listener)
        with tempfile.TemporaryDirectory() as tmp:
            js = pathlib.Path(tmp) / "pick.js"
            js.write_text(harness, encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(out["runs"], [["", "", "Michael Kramer", False, ""],
                                       ["", "Brandon Sanderson", "", False, ""]])
        self.assertEqual(out["pushed"], ["/discover?narrator=Michael+Kramer",
                                         "/discover?author=Brandon+Sanderson"])
        self.assertEqual(out["marks"], ["", ""])
        self.assertEqual(out["boxes"], {"title": {"value": ""}, "author": {"value": "Brandon Sanderson"},
                                        "narrator": {"value": ""}})


class TestCoverRetry(unittest.TestCase):
    """A new book's cover is downloaded in the background on its first request (covers.on_disk), so the
    page must ask again before hiding the image, or a fresh Discover list is all placeholders."""

    def _source(self) -> str:
        script = web.DISCOVER_SCRIPT
        start = script.index("function abCoverFail(")
        depth = 0
        for i in range(script.index("{", start), len(script)):
            depth += {"{": 1, "}": -1}.get(script[i], 0)
            if depth == 0:
                return script[start:i + 1]
        raise AssertionError("abCoverFail is not closed")

    def test_a_first_404_is_retried_then_hidden(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the cover-retry test")
        harness = """
const timers = [];
function setTimeout(fn, ms) { timers.push({fn, ms}); }
const img = {dataset: {}, attrs: {'src': '/cover?asin=B0TEST&w=96'}, classes: new Set(), isConnected: true,
  classList: {add: c => img.classes.add(c)},
  getAttribute: k => img.attrs[k] || null,
  setAttribute: (k, v) => { img.attrs[k] = String(v); }};
__FN__
const seen = [];
for (let n = 0; n < 8; n++) {
  abCoverFail(img);
  seen.push([img.classes.has('ab-gone'), img.dataset.covTry || '0', timers.length]);
  if (timers.length) timers.shift().fn();
}
console.log(JSON.stringify({seen, src: img.attrs.src}));
""".replace("__FN__", self._source())
        with tempfile.TemporaryDirectory() as tmp:
            js = pathlib.Path(tmp) / "coverfail.js"
            js.write_text(harness, encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        # six retries, each with one timer, never hidden; the seventh failure hides it
        self.assertEqual([row[0] for row in out["seen"]], [False] * 6 + [True, True])
        self.assertEqual([row[2] for row in out["seen"]], [1] * 6 + [0, 0])
        self.assertEqual([row[1] for row in out["seen"]], ["1", "2", "3", "4", "5", "6", "6", "6"])
        self.assertEqual(out["src"], "/cover?asin=B0TEST&w=96&r=6")

    def test_a_removed_image_is_hidden_without_retrying(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the cover-retry test")
        harness = """
const timers = [];
function setTimeout(fn, ms) { timers.push({fn, ms}); }
const img = {dataset: {}, attrs: {'src': '/cover?asin=B0TEST&w=96'}, classes: new Set(), isConnected: false,
  classList: {add: c => img.classes.add(c)},
  getAttribute: k => img.attrs[k] || null,
  setAttribute: (k, v) => { img.attrs[k] = String(v); }};
__FN__
abCoverFail(img);
console.log(JSON.stringify({gone: img.classes.has('ab-gone'), timers: timers.length}));
""".replace("__FN__", self._source())
        with tempfile.TemporaryDirectory() as tmp:
            js = pathlib.Path(tmp) / "coverfail2.js"
            js.write_text(harness, encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual((out["gone"], out["timers"]), (True, 0))


if __name__ == "__main__":
    unittest.main()


class TestRowGenres(unittest.TestCase):
    """Each Discover result row shows the book's two broadest genres after its ASIN, the full ladder on hover."""

    def _item(self, genres):
        return {"asin": "B004AM4KDC", "title": "Cascadia", "authors": ["Jay Lake"], "narrators": ["Wil Wheaton"],
                "hours": 12.9, "series": "METAtropolis", "sequence": "2", "year": 2010, "genres": genres}

    def test_the_two_broadest_genres_follow_the_asin(self):
        html = web._disc_row(self._item(["Literature & Fiction", "Action & Adventure", "Mystery, Thriller & Suspense",
                                         "Mystery"]), "search")
        self.assertIn(
            'ASIN B004AM4KDC &#183; <span title="Genres: Literature &amp; Fiction, Action &amp; Adventure, '
            'Mystery, Thriller &amp; Suspense, Mystery">Literature &amp; Fiction &#183; Action &amp; Adventure</span>',
            html,
        )

    def test_no_genres_adds_nothing(self):
        html = web._disc_row(self._item([]), "search")
        self.assertIn("ASIN B004AM4KDC", html)
        self.assertNotIn("Genres:", html)

    def test_a_repeated_or_blank_genre_is_not_shown_twice(self):
        self.assertEqual(web._disc_genres({"genres": ["", "Fantasy", "Fantasy", "Epic"]}), ["Fantasy", "Epic"])
        self.assertEqual(web._disc_genres({"genres": None}), [])

"""Discover > category chips (Sci-Fi, Fantasy, ...): the catalogue's own genre data, a filter on it, a job
for it and the chip row.

Nothing here touches the network: the catalogue is faked at ``catalog.query`` / ``catalog._get_json``, and
the series refresher is stubbed wherever a page is rendered."""

import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from audiobind import catalog, discover, series, web
from audiobind.catalog import Product

try:
    from discoverpage import wait_for
    from live import LiveServerCase
    from test_audit_p7_discover import HARNESS
    from test_discover_search import StateCase, owned
    from test_manual_outcome import function_source
except ImportError:
    from tests.discoverpage import wait_for
    from tests.live import LiveServerCase
    from tests.test_audit_p7_discover import HARNESS
    from tests.test_discover_search import StateCase, owned
    from tests.test_manual_outcome import function_source

SCIFI = ["Science Fiction & Fantasy", "Science Fiction", "Space Opera"]
FANTASY = ["Science Fiction & Fantasy", "Fantasy", "Epic"]


def book(asin, title, genres, author="Some Author", hours=9.0, **extra):
    return Product(asin=asin, title=title, authors=[author], narrators=["N. Arrator"], hours=hours,
                   language="english", genres=list(genres), **extra)


def raw(asin="B0AAAAAAA1", **extra):
    return {"asin": asin, "title": "A Book", "authors": [{"name": "A. Writer"}], "runtime_length_min": 600,
            **extra}


# ---------------------------------------------------------------- 1. genres from the catalogue
class GenresAreCarried(StateCase):
    def test_names_are_kept_deduped_and_in_order(self):
        found = Product.from_audible(raw(genres=[{"name": "Science Fiction"}, {"name": "Fantasy"},
                                                 {"name": "science  fiction"}, {"name": " Space Opera "}]))
        self.assertEqual(found.genres, ["Science Fiction", "Fantasy", "Space Opera"])

    def test_category_ladders_are_read_root_to_leaf(self):
        ladders = [{"ladder": [{"id": "1", "name": "Science Fiction & Fantasy"},
                               {"id": "2", "name": "Fantasy"}], "root": "Genres"},
                   {"ladder": [{"name": "Science Fiction & Fantasy"}, {"name": "Science Fiction"}]}]
        self.assertEqual(Product.from_audible(raw(category_ladders=ladders)).genres,
                         ["Science Fiction & Fantasy", "Fantasy", "Science Fiction"])

    def test_malformed_genres_are_an_empty_list_never_an_exception(self):
        for bad in (None, "Science Fiction", 7, {"name": "x"}, [], [None, 3, "x", {"nope": 1}, {"name": 5},
                                                                    {"name": ""}, {"name": None}, ["x"]]):
            with self.subTest(genres=bad):
                self.assertEqual(Product.from_audible(raw(genres=bad)).genres, [])
        for bad in (None, "x", 4, [None], [{"ladder": None}], [{"ladder": "x"}], [{"ladder": [3, None]}],
                    [{"ladder": [{"name": 1}]}]):
            with self.subTest(ladders=bad):
                self.assertEqual(Product.from_audible(raw(category_ladders=bad)).genres, [])

    def test_a_missing_list_is_empty_and_each_product_has_its_own(self):
        a, b = Product.from_audible(raw()), Product.from_audible(raw("B0AAAAAAA2"))
        self.assertEqual((a.genres, Product().genres), ([], []))
        a.genres.append("x")
        self.assertEqual(b.genres, [])

    def test_the_page_row_carries_a_json_safe_copy(self):
        product = book("B0AAAAAAA1", "Dune", SCIFI)
        row = discover.product_dict(product)
        self.assertEqual(row["genres"], SCIFI)
        self.assertIsNot(row["genres"], product.genres)
        self.assertEqual(json.loads(json.dumps(row))["genres"], SCIFI)

    def test_a_remembered_row_without_genres_is_still_read(self):
        old = {"asin": "B0OLDROW01", "title": "Old Row", "authors": ["A. Writer"], "series": "",
               "sequence": "", "hours": 3.0, "image": ""}
        self.state.catalog_seen_put([old, {**old, "asin": "B0NEWROW01", "genres": SCIFI}])
        self.assertNotIn("genres", self.state.catalog_seen("B0OLDROW01"))
        self.assertEqual(discover.known_product(self.state, "B0OLDROW01")["title"], "Old Row")
        self.assertEqual(self.state.catalog_seen("B0NEWROW01")["genres"], SCIFI)

    def test_the_search_asks_for_the_ladders_in_one_request(self):
        payload = {"products": [raw(category_ladders=[{"ladder": [{"name": "Horror"}]}])]}
        with mock.patch.object(catalog, "_get_json", return_value=payload) as get:
            found = catalog.query(keywords="horror", limit=30)
        self.assertEqual(get.call_count, 1)
        params = urllib.parse.parse_qs(urllib.parse.urlsplit(get.call_args[0][0]).query)
        self.assertIn("category_ladders", params["response_groups"][0].split(","))
        self.assertEqual(found[0].genres, ["Horror"])


# ---------------------------------------------------------------- 2. categories and the filter
class SlugLookup(unittest.TestCase):
    def test_the_categories_are_these_eight_in_this_order(self):
        self.assertEqual([g["key"] for g in discover.GENRES], [
            "sci-fi", "fantasy", "mystery", "thriller", "romance", "horror", "non-fiction", "kids-teens"])
        self.assertEqual([g["label"] for g in discover.GENRES], [
            "Sci-Fi", "Fantasy", "Mystery", "Thriller", "Romance", "Horror", "Non-fiction", "Kids & Teens"])
        for g in discover.GENRES:
            self.assertEqual(set(g), {"key", "label", "keyword", "matches"})
            self.assertNotIn("<", g["label"] + g["keyword"])
            self.assertTrue(g["keyword"])
            self.assertEqual(g["matches"], tuple(m.casefold() for m in g["matches"]))
        self.assertTrue({"science fiction", "sci-fi", "space opera"} <= set(discover.GENRES[0]["matches"]))

    def test_known_slugs_and_their_case_variants(self):
        for raw_slug, want in (("sci-fi", "sci-fi"), ("SCI-FI", "sci-fi"), (" Sci-Fi ", "sci-fi"),
                               ("Kids-Teens", "kids-teens"), ("non-fiction", "non-fiction")):
            self.assertEqual(discover.genre_key(raw_slug), want, raw_slug)

    def test_unknown_or_hostile_slugs_are_empty_never_an_error(self):
        for bad in ("", "scifi", "sci fi", "sci-fi;drop", "<script>", "../../x", "sci-fi\x00", "Sci-Fi!",
                    None, 5, ["sci-fi"], {"a": 1}, b"sci-fi", "x" * 10000):
            self.assertEqual(discover.genre_key(bad), "", repr(bad)[:40])


class TheFilter(StateCase):
    def browse(self, products, key="sci-fi"):
        with mock.patch.object(catalog, "query", return_value=products) as query:
            result = discover.genre_search(self.state, key)
        return result, query

    def asins(self, result):
        return [r["asin"] for r in result["results"]]

    def test_one_keywords_query_and_the_search_result_shape(self):
        result, query = self.browse([book("B0AAAAAAA1", "Dune", SCIFI)])
        query.assert_called_once_with(keywords="science fiction", limit=discover.QUERY_SIZE)
        plain = {"ok", "error", "title", "author", "results"}
        self.assertEqual(set(result), plain | {"genre", "keyword"})
        self.assertEqual((result["ok"], result["error"], result["title"], result["author"]),
                         (True, "", "Sci-Fi", ""))
        self.assertEqual((result["genre"], result["keyword"]), ("sci-fi", "science fiction"))
        row = result["results"][0]
        self.assertTrue({"asin", "title", "authors", "genres", "in_library", "wishlisted", "knockoff"}
                        <= set(row))

    def test_keeps_matching_genres_and_drops_the_rest(self):
        result, _ = self.browse([book("B0AAAAAAA1", "Dune", SCIFI), book("B0AAAAAAA2", "Elric", FANTASY),
                                 book("B0AAAAAAA3", "Gone Girl", ["Mystery, Thriller & Suspense",
                                                                  "Thriller"]),
                                 book("B0AAAAAAA4", "No Genre", [])])
        self.assertEqual(self.asins(result), ["B0AAAAAAA1"])

    def test_the_shared_parent_alone_does_not_make_fantasy_sci_fi(self):
        result, _ = self.browse([book("B0AAAAAAA2", "Elric", FANTASY)])
        self.assertEqual(result["results"], [])
        fantasy, _ = self.browse([book("B0AAAAAAA2", "Elric", FANTASY)], "fantasy")
        self.assertEqual(self.asins(fantasy), ["B0AAAAAAA2"])

    def test_names_match_case_and_whitespace_insensitively(self):
        result, _ = self.browse([book("B0AAAAAAA1", "A", ["SCIENCE   FICTION"]),
                                 book("B0AAAAAAA2", "B", ["  space\topera "]),
                                 book("B0AAAAAAA3", "C", ["Science Fictional"])])
        self.assertEqual(self.asins(result), ["B0AAAAAAA1", "B0AAAAAAA2"])

    def test_owned_and_wishlisted_books_are_dropped(self):
        owned(self.state, "/lib/Dune", "Dune", "Frank Herbert", asin="B0AAAAAAA1")
        self.state.wishlist_add({"asin": "B0AAAAAAA2", "title": "Hyperion"})
        result, _ = self.browse([book("B0AAAAAAA1", "Dune", SCIFI, author="Frank Herbert"),
                                 book("B0AAAAAAA2", "Hyperion", SCIFI),
                                 book("B0AAAAAAA3", "Ender's Game", SCIFI)])
        self.assertEqual(self.asins(result), ["B0AAAAAAA3"])

    def test_a_repeated_asin_is_listed_once(self):
        result, _ = self.browse([book("B0AAAAAAA1", "Dune", SCIFI), book("B0AAAAAAA1", "Dune (again)", SCIFI),
                                 book("B0AAAAAAA3", "Ender's Game", SCIFI)])
        self.assertEqual(self.asins(result), ["B0AAAAAAA1", "B0AAAAAAA3"])

    def test_knockoffs_are_marked_as_a_search_marks_them(self):
        result, _ = self.browse([book("B0AAAAAAA1", "Dune", SCIFI),
                                 book("B0AAAAAAA9", "Summary of Dune", SCIFI, hours=0.5)])
        self.assertEqual({r["asin"]: r["knockoff"] for r in result["results"]},
                         {"B0AAAAAAA1": False, "B0AAAAAAA9": True})

    def test_what_is_shown_is_remembered_for_its_cover(self):
        self.browse([book("B0AAAAAAA1", "Dune", SCIFI, image="https://x/y.jpg"),
                     book("B0AAAAAAA2", "Elric", FANTASY, image="https://x/z.jpg")])
        self.assertEqual(self.state.catalog_seen_image("B0AAAAAAA1"), "https://x/y.jpg")
        self.assertIsNone(self.state.catalog_seen_image("B0AAAAAAA2"))

    def test_a_failed_catalogue_call_is_an_error_not_an_empty_success(self):
        result, query = self.browse(None)
        self.assertFalse(result["ok"])
        self.assertIn("could not be reached", result["error"])
        self.assertEqual((result["results"], result["genre"], result["title"]), ([], "sci-fi", "Sci-Fi"))
        self.assertEqual(query.call_count, 1)

    def test_an_answer_with_no_genre_data_at_all_is_an_error_too(self):
        result, _ = self.browse([book("B0AAAAAAA1", "Dune", []), book("B0AAAAAAA2", "Elric", [])])
        self.assertFalse(result["ok"])
        self.assertIn("no category data", result["error"])

    def test_an_empty_catalogue_answer_is_an_honest_empty_success(self):
        result, _ = self.browse([])
        self.assertEqual((result["ok"], result["results"]), (True, []))

    def test_an_unknown_key_asks_the_catalogue_nothing(self):
        with mock.patch.object(catalog, "query", side_effect=AssertionError("queried")):
            result = discover.genre_search(self.state, "nope")
        self.assertFalse(result["ok"])


# ---------------------------------------------------------------- 3. a category is a job
class JobsCase(LiveServerCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(series.REFRESHER, "schedule", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.jobs = discover.SearchJobs(workers=2, pending_max=4)
        self.addCleanup(lambda: self.jobs._pool and self.jobs._pool.shutdown(wait=False, cancel_futures=True))

    def spin(self, test, seconds=5.0):
        end = time.monotonic() + seconds
        while not test():
            if time.monotonic() > end:
                raise AssertionError("timed out waiting for the workers")
            time.sleep(0.005)


class SlowCatalogue:
    """A stand-in for catalog.query that holds every call until released and records what it was asked."""

    def __init__(self, products=None):
        self.release = threading.Event()
        self.calls = []
        self.products = [book("B0AAAAAAA1", "Dune", SCIFI)] if products is None else products

    def __call__(self, **kw):
        self.calls.append(kw)
        self.release.wait(10)
        return self.products


class TheJobPath(JobsCase):
    def test_the_category_is_part_of_the_coalescing_key(self):
        slow = SlowCatalogue()
        with mock.patch.object(catalog, "query", slow):
            first = self.jobs.start(self.state, "", "", genre="sci-fi")
            tapped_again = self.jobs.start(self.state, "", "", genre="SCI-FI")
            other = self.jobs.start(self.state, "", "", genre="fantasy")
            typed = self.jobs.start(self.state, "Sci-Fi", "")  # a title that merely reads like the label
            self.assertIs(first, tapped_again)
            self.assertEqual(len({first.id, other.id, typed.id}), 3)
            self.assertEqual(first.key[3], "sci-fi")
            self.assertEqual((typed.key[3], other.key[3]), ("", "fantasy"))
            self.spin(lambda: len(slow.calls) == 2)  # two workers: the third search waits its turn
            slow.release.set()
            for job in (first, other, typed):
                wait_for(self.jobs, job)
        self.assertEqual(self.jobs.started, 3)
        self.assertEqual(sorted(c["keywords"] for c in slow.calls if "keywords" in c),
                         ["fantasy", "science fiction"])
        self.assertEqual([c["title"] for c in slow.calls if "title" in c], ["Sci-Fi"])

    def test_a_repeated_tap_is_one_catalogue_call(self):
        slow = SlowCatalogue()
        with mock.patch.object(catalog, "query", slow):
            jobs = [self.jobs.start(self.state, "", "", genre="sci-fi") for _ in range(5)]
            self.spin(lambda: len(slow.calls) == 1)
            slow.release.set()
            wait_for(self.jobs, jobs[0])
            self.assertIs(self.jobs.start(self.state, "", "", genre="sci-fi"), jobs[0])
        self.assertEqual((len({j.id for j in jobs}), len(slow.calls)), (1, 1))

    def test_a_job_runs_genre_search_and_carries_the_category(self):
        slow = SlowCatalogue()
        slow.release.set()
        with mock.patch.object(catalog, "query", slow):
            job = self.jobs.start(self.state, "ignored", "ignored", genre="sci-fi")
            snap = wait_for(self.jobs, job)
        self.assertEqual((snap["state"], snap["genre"]), ("done", "sci-fi"))
        self.assertEqual((snap["result"]["title"], snap["result"]["genre"]), ("Sci-Fi", "sci-fi"))
        self.assertEqual([r["asin"] for r in snap["result"]["results"]], ["B0AAAAAAA1"])

    def test_an_unknown_slug_handed_to_the_pool_is_a_finished_error_job_and_asks_nothing(self):
        with mock.patch.object(catalog, "query", side_effect=AssertionError("queried")):
            job = self.jobs.start(self.state, "", "", genre="nope")
            snap = self.jobs.snapshot(job)
        self.assertEqual(snap["state"], "error")
        self.assertEqual(self.jobs.started, 0)

    def test_a_failed_catalogue_call_is_an_error_state(self):
        with mock.patch.object(catalog, "query", return_value=None):
            snap = wait_for(self.jobs, self.jobs.start(self.state, "", "", genre="horror"))
        self.assertEqual(snap["state"], "error")
        self.assertIn("could not be reached", snap["result"]["error"])
        self.assertEqual(snap["result"]["genre"], "horror")

    def test_a_crash_in_the_worker_still_ends_the_job(self):
        with mock.patch.object(catalog, "query", side_effect=RuntimeError("boom")):
            snap = wait_for(self.jobs, self.jobs.start(self.state, "", "", genre="horror"))
        self.assertEqual((snap["state"], snap["result"]["genre"]), ("error", "horror"))


class TheEndpoint(JobsCase):
    def setUp(self):
        super().setUp()
        saved = discover.JOBS
        discover.JOBS = self.jobs
        self.addCleanup(setattr, discover, "JOBS", saved)

    def test_an_unknown_slug_is_a_400_with_a_readable_message(self):
        with mock.patch.object(catalog, "query", side_effect=AssertionError("queried")):
            for slug in ("nope", "sci%20fi", "%3Cscript%3E", "..%2F..", "x" * 300):
                status, body = self.request("/api/discover/job?genre=" + slug)
                self.assertEqual(status, 400, slug)
                self.assertEqual(body["state"], "error")
                self.assertIn("That category is not known", body["error"])
                self.assertIn("sci-fi", body["error"])
        self.assertEqual(self.jobs.started, 0)

    def test_a_valid_slug_starts_and_joins_a_job_and_answers_like_a_search(self):
        slow = SlowCatalogue()
        with mock.patch.object(catalog, "query", slow):
            status, job = self.request("/api/discover/job?genre=Sci-Fi")
            self.assertEqual((status, job["state"], job["genre"]), (200, "running", "sci-fi"))
            self.assertNotIn("html", job)
            self.assertEqual(self.request("/api/discover/job?genre=sci-fi")[1]["id"], job["id"])
            slow.release.set()
            self.spin(lambda: self.request("/api/discover/job?id=" + job["id"])[1]["state"] == "done")
            status, done = self.request("/api/discover/job?id=" + job["id"])
        self.assertEqual((status, done["count"], done["error"]), (200, 1, ""))
        self.assertIn("Sci-Fi: 1 book", done["html"])
        self.assertIn('data-asin="B0AAAAAAA1"', done["html"])
        self.assertEqual(len(slow.calls), 1)

    def test_a_failed_catalogue_call_is_an_error_state_with_its_message(self):
        with mock.patch.object(catalog, "query", return_value=None):
            _, job = self.request("/api/discover/job?genre=romance")
            self.spin(lambda: self.request("/api/discover/job?id=" + job["id"])[1]["state"] != "running")
            _, done = self.request("/api/discover/job?id=" + job["id"])
        self.assertEqual(done["state"], "error")
        self.assertIn("could not be reached", done["error"])
        self.assertIn("ab-disc-err", done["html"])

    def test_retry_runs_the_category_again(self):
        slow = SlowCatalogue()
        slow.release.set()
        with mock.patch.object(catalog, "query", slow):
            _, first = self.request("/api/discover/job?genre=horror")
            self.spin(lambda: self.request("/api/discover/job?id=" + first["id"])[1]["state"] == "done")
            _, again = self.request("/api/discover/job?genre=horror&retry=1")
            self.spin(lambda: self.request("/api/discover/job?id=" + again["id"])[1]["state"] == "done")
        self.assertNotEqual(first["id"], again["id"])
        self.assertEqual(len(slow.calls), 2)

    def test_search_and_the_empty_query_behave_as_before(self):
        status, body = self.request("/api/discover/job?title=&author=")
        self.assertEqual((status, "Type a title" in body["error"]), (400, True))
        status, body = self.request("/api/discover/job?genre=&title=&author=")
        self.assertEqual(status, 400)
        self.assertIn("Type a title", body["error"])


# ---------------------------------------------------------------- 4. the chip row
class TheChipRow(JobsCase):
    def page(self, **kw):
        with mock.patch.object(catalog, "query", side_effect=AssertionError("a page load searched")):
            return web.render_discover(self.state, "search", **kw)

    def nav(self, html):
        return re.search(r'<nav class="ab-disc-genres".*?</nav>', html, re.S).group(0)

    def chips(self, html):
        return re.findall(r'<button type="button" class="ab-disc-genre[^"]*"[^>]*>[^<]*</button>', html)

    def test_the_chips_are_on_the_landing_page_once_in_order(self):
        html = self.page()
        self.assertEqual(html.count('<nav class="ab-disc-genres" aria-label="Browse by category">'), 1)
        chips = self.chips(html)
        self.assertEqual(len(chips), 8)
        self.assertEqual([re.search(r">([^<]*)</button>", c).group(1) for c in chips],
                         ["Sci-Fi", "Fantasy", "Mystery", "Thriller", "Romance", "Horror", "Non-fiction",
                          "Kids &amp; Teens"])
        for chip, g in zip(chips, discover.GENRES):
            self.assertIn(f'data-on-click="abGenre(\'{g["key"]}\')"', chip)
        self.assertEqual(len(re.findall(r'class="ab-disc-genre( on)?"', html)), 8)

    def test_the_chips_are_on_a_search_page_and_a_category_page_exactly_once(self):
        for kw in ({"title": "dune"}, {"genre": "fantasy"}, {"title": "dune", "genre": "fantasy"}):
            html = self.page(**kw)
            self.assertEqual(html.count('class="ab-disc-genres"'), 1, kw)
            self.assertEqual(len(self.chips(html)), 8, kw)

    def test_no_inline_handlers_and_no_style_attributes_in_the_row(self):
        for kw in ({}, {"genre": "sci-fi"}, {"title": "dune"}):
            html = self.page(**kw)
            row = re.search(r"<nav class=\"ab-disc-genres\".*?</nav>", html, re.S).group(0)
            for text in (row, html):
                self.assertNotIn("onclick=", text.lower())
                self.assertNotIn("style=", text.lower())
                self.assertNotIn("javascript:", text.lower())

    def test_no_chip_is_active_without_a_category(self):
        for kw in ({}, {"title": "dune"}, {"genre": "nope"}, {"genre": "<b>"}):
            row = self.nav(self.page(**kw))
            self.assertNotIn("aria-current", row, kw)
            self.assertNotIn('class="ab-disc-genre on"', row, kw)

    def test_the_active_chip_is_marked_and_is_the_only_one(self):
        html = self.page(genre="SCI-FI")
        active = [c for c in self.chips(html) if 'aria-current="true"' in c]
        self.assertEqual(len(active), 1)
        self.assertIn('class="ab-disc-genre on"', active[0])
        self.assertIn('data-genre="sci-fi"', active[0])
        self.assertEqual(html.count('aria-current="true"'), 1)
        self.assertEqual(sum('class="ab-disc-genre on"' in c for c in self.chips(html)), 1)

    def test_a_category_page_is_the_pending_shell_and_never_queries_the_catalogue(self):
        status, body = self.request("/discover?genre=sci-fi", raw=True)
        html = body.decode()
        self.assertEqual(status, 200)
        self.assertEqual(html.count('id="ab-disc-live"'), 1)
        self.assertIn('data-genre="sci-fi"', html.split('id="ab-disc-live"')[1])
        self.assertIn('data-title="" data-author=""', html)
        self.assertNotIn('class="ab-disc-row"', html)

    def test_without_javascript_the_chips_and_a_note_not_an_empty_panel(self):
        html = self.page(genre="sci-fi")
        note = re.search(r"<noscript>(.*?)</noscript>", html.split('id="ab-disc-live"', 1)[1], re.S).group(1)
        self.assertIn("Turn on JavaScript", note)
        self.assertIn("Sci-Fi", note)
        self.assertEqual(len(self.chips(html)), 8)

    def test_an_unknown_or_hostile_slug_is_an_ignored_selection(self):
        for slug in ("nope", "<script>alert(1)</script>", '"><img src=x>', "x" * 5000, ""):
            status, body = self.request("/discover?genre=" + urllib.parse.quote(slug), raw=True)
            html = body.decode()
            self.assertEqual(status, 200, slug[:20])
            self.assertNotIn("<script>alert", html)
            self.assertNotIn('id="ab-disc-live"', html)
            self.assertEqual(len(self.chips(html)), 8)
            self.assertNotIn("aria-current", self.nav(html))
            self.assertNotIn('class="ab-disc-genre on"', self.nav(html))

    def test_a_typed_search_wins_over_a_category(self):
        html = self.page(title="dune", genre="fantasy")
        self.assertIn('data-title="dune"', html)
        self.assertNotIn("data-genre=\"fantasy\"", html.split('id="ab-disc-live"')[1])

    def test_the_category_heading_and_its_empty_and_error_panels(self):
        slow = SlowCatalogue([book("B0AAAAAAA1", "Dune", SCIFI), book("B0AAAAAAA2", "Hyperion", SCIFI)])
        slow.release.set()
        with mock.patch.object(catalog, "query", slow):
            done = wait_for(self.jobs, self.jobs.start(self.state, "", "", genre="sci-fi"))["result"]
            nothing = wait_for(self.jobs, self.jobs.start(self.state, "", "", genre="horror"))["result"]
        html = web._discover_results(done)
        self.assertIn("<h3>Sci-Fi: 2 books</h3>", html)
        self.assertEqual(html.count('class="ab-disc-row"'), 2)
        self.assertIn("Nothing new in Horror", web._discover_results(nothing))
        kids = {"ok": True, "error": "", "title": "Kids & Teens", "author": "", "results": [],
                "genre": "kids-teens"}
        self.assertIn("Kids &amp; Teens", web._discover_results(kids))
        self.assertNotIn("Kids & Teens", web._discover_results(kids))

    def test_a_finished_category_result_draws_the_chip_active(self):
        done = {"ok": True, "error": "", "title": "Fantasy", "author": "", "results": [], "genre": "fantasy"}
        html = web.render_discover(self.state, "search", result=done)
        self.assertEqual(html.count('aria-current="true"'), 1)
        self.assertIn('data-genre="fantasy" aria-current="true"', html)

    def test_the_new_classes_are_in_the_stylesheet_and_the_login_word_is_not(self):
        for cls in (".ab-disc-genres{", ".ab-disc-genre{", ".ab-disc-genre.on{"):
            self.assertIn(cls, web.STYLES)
        self.assertNotIn("checked", web.STYLES)


# ---------------------------------------------------------------- the page script
class ThePageScript(unittest.TestCase):
    def run_harness(self, body: str) -> dict:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required to run the page-script tests")
        source = "\n".join(function_source(web.DISCOVER_SCRIPT, n) for n in ("abDiscSay", "abDiscRun"))
        prelude = "const AB_DISC_DEADLINE_MS = 60000;\nlet abDiscSeq = 0;\n"
        with tempfile.TemporaryDirectory() as tmp:
            js = Path(tmp) / "discover.js"
            js.write_text(HARNESS % (prelude + source) + "\n(async () => {\n" + body + "\n})();\n",
                          encoding="utf-8")
            proc = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_a_category_asks_the_job_endpoint_for_the_slug_and_retry_keeps_it(self):
        out = self.run_harness("""
abDiscRun('', '', '', false, 'sci-fi');
await tick();
say(0, {id: 'g1', state: 'error', error: 'The Audible catalog could not be reached - try again.'});
await tick(); await tick();
const retry = line.children.find(c => c.name === 'button');
retry.onclick();
await tick();
console.log(JSON.stringify({requests}));
""")
        self.assertEqual(out["requests"], ["/api/discover/job?genre=sci-fi",
                                           "/api/discover/job?genre=sci-fi&retry=1"])

    def test_a_search_is_unchanged(self):
        out = self.run_harness("""
abDiscRun('hail mary', 'weir', '', false);
await tick();
console.log(JSON.stringify({requests}));
""")
        self.assertEqual(out["requests"], ["/api/discover/job?title=hail+mary&author=weir"])

    def test_abgenre_is_a_delegated_action_the_dispatcher_accepts(self):
        self.assertIn("function abGenre(key)", web.DISCOVER_SCRIPT)
        self.assertIn("const AB_ACTION_NAME = /^(?:ab[A-Z][A-Za-z0-9_]*|", web.DELEGATE_SCRIPT)


if __name__ == "__main__":
    unittest.main()

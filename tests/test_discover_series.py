"""DIS-COVER-SERIES: Discover search results read in series order; one click puts a series on the wishlist.

FRONTIERS is the real vector: api.audible.com, title "frontiers saga", author "ryk brown", num_results=30,
fetched 2026-12-09 through catalog.query (29 products - the catalog dropped one with a bad runtime), in the
catalog's own relevance order. Nothing here touches the network: catalog.query is faked.
"""

import json
import pathlib
import re
import tempfile
import unittest
from unittest import mock

from audiobind import catalog, discover, series, web

try:
    from discoverpage import searched_page
except ImportError:
    from tests.discoverpage import searched_page
from audiobind.catalog import Product
from audiobind.config import CONFIG
from audiobind.state import HOURS_CATALOG, State, UnitState
from tests.tracker_cfg import tracker_cfg

try:
    from live import LiveServerCase
except ImportError:
    from tests.live import LiveServerCase

P1 = "Frontiers Saga"
P2 = "Frontiers Saga, Part 2: Rogue Castes"
P3 = "Frontiers Saga, Part 3: Fringe Worlds"
P4 = "Frontiers Saga - Part 4: Leviathan"

#: (asin, title, series, sequence, hours, year) - relevance order, exactly as the catalog answered
FRONTIERS = [
    ("B0HPHSKCL6", "Rise of the Alpha", P4, "1", 7.45, "2026"),
    ("B01MXMCB23", "Rescue", P2, "2", 8.0, "2016"),
    ("B077J898CV", "For the Triumph of Evil", P1, "21", 10.97, "2017"),
    ("B0DP3L9KLS", "Enemies of My Enemy", P3, "10", 7.2, "2025"),
    ("B0CBD6NF1Z", "Escape of the Free Fleet", P3, "5", 8.22, "2023"),
    ("B00HCMUG3K", "Celestia CV-02", P1, "8", 9.0, "2013"),
    ("B0CSQ1SY86", "Birth of an Empire", P3, "7", 8.37, "2024"),
    ("B00CBXCSZY", "Aurora: CV-01", P1, "1", 7.25, "2013"),
    ("B0797N62N4", "Who Takes No Risk", P1, "22", 9.92, "2018"),
    ("B0D2DRHSDJ", "A Few Against Many", P3, "8", 7.82, "2024"),
    ("B00DL6V7WA", "Rise of the Corinari", P1, "5", 10.9, "2013"),
    ("B0DY8BLCPX", "The First Ranger", P3, "11", 6.77, "2025"),
    ("B00ZGUGLJ8", "A Show of Force", P1, "13", 13.15, "2015"),
    ("B0D2DSCTTG", "Lesser of Two Evils", P3, "9", 7.7, "2024"),
    ("B00LB8VMTI", "Born of the Ashes", P1, "11", 12.0, "2014"),
    ("B0BHJDMHFQ", "No Risk Too Great", P3, "2", 7.58, "2022"),
    ("B00S07PIHA", "Rise of the Alliance", P1, "12", 10.77, "2015"),
    ("1494589052", "A Price Too High", P1, "27", 8.32, "2019"),
    ("1494589060", "Return of the Corinari", P1, "28", 11.22, "2020"),
    ("B00DC3XD60", "Freedom's Dawn", P1, "4", 9.1, "2013"),
    ("1494589044", "A Rock and a Hard Place", P1, "26", 9.07, "2019"),
    ("B0DZZB6TXS", "The Vengeance", P3, "12", 7.5, "2025"),
    ("B00HR8SVCM", "Resistance", P1, "9", 9.12, "2014"),
    ("B0B3NH83JZ", "Aurora: EV-01", P3, "1", 8.0, "2022"),
    ("B01D91TVGA", "That Which Other Men Cannot Do", P1, "15", 14.47, "2016"),
    ("B00H3N54HG", "The Expanse", P1, "7", 10.32, "2013"),
    ("B00JDTMXGI", "Liberation", P1, "10", 10.67, "2014"),
    ("B0C2JM6NVX", "Not The Hill We Die On", P3, "4", 9.1, "2023"),
    ("B0756RX6X3", "Balance", P2, "5", 10.88, "2017"),
]


PL = "Frontiers Saga (Polish Edition)"

#: DIS-COVER-SERIES-B: the same search taken live again on 2026-12-09 with limit=50 (SEARCH_LIMIT): 49
#: products (B00JELPJ0W dropped for its runtime again; total_results 52). The catalog listed some books'
#: series in a different order than in FRONTIERS (e.g. Who Takes No Risk is Part 2 #7 here, plain #22 there),
#: and Product.from_audible keeps the first, so both vectors are frozen exactly as answered.
FRONTIERS_50 = [
    ("B0HPHSKCL6", "Rise of the Alpha", P4, "1", 7.45, "2026"),
    ("B01MXMCB23", "Rescue", P2, "2", 8.0, "2016"),
    ("B077J898CV", "For the Triumph of Evil", P1, "21", 10.97, "2017"),
    ("B0DP3L9KLS", "Enemies of My Enemy", P3, "10", 7.2, "2025"),
    ("B0CBD6NF1Z", "Escape of the Free Fleet", P3, "5", 8.22, "2023"),
    ("B00HCMUG3K", "Celestia CV-02", P1, "8", 9.0, "2013"),
    ("B00CBXCSZY", "Aurora: CV-01", P1, "1", 7.25, "2013"),
    ("B0797N62N4", "Who Takes No Risk", P2, "7", 9.92, "2018"),
    ("B0D2DRHSDJ", "A Few Against Many", P3, "8", 7.82, "2024"),
    ("B00DL6V7WA", "Rise of the Corinari", P1, "5", 10.9, "2013"),
    ("B0DY8BLCPX", "The First Ranger", P3, "11", 6.77, "2025"),
    ("B00ZGUGLJ8", "A Show of Force", P1, "13", 13.15, "2015"),
    ("B0D2DSCTTG", "Lesser of Two Evils", P3, "9", 7.7, "2024"),
    ("B00LB8VMTI", "Born of the Ashes", P1, "11", 12.0, "2014"),
    ("B0BHJDMHFQ", "No Risk Too Great", P3, "2", 7.58, "2022"),
    ("B00S07PIHA", "Rise of the Alliance", P1, "12", 10.77, "2015"),
    ("1494589052", "A Price Too High", P1, "27", 8.32, "2019"),
    ("1494589060", "Return of the Corinari", P1, "28", 11.22, "2020"),
    ("B00DC3XD60", "Freedom's Dawn", P1, "4", 9.1, "2013"),
    ("1494589044", "A Rock and a Hard Place", P2, "11", 9.07, "2019"),
    ("B0DZZB6TXS", "The Vengeance", P3, "12", 7.5, "2025"),
    ("B00HR8SVCM", "Resistance", P1, "9", 9.12, "2014"),
    ("B0B3NH83JZ", "Aurora: EV-01", P3, "1", 8.0, "2022"),
    ("B01D91TVGA", "That Which Other Men Cannot Do", P1, "15", 14.47, "2016"),
    ("B00H3N54HG", "The Expanse", P1, "7", 10.32, "2013"),
    ("B00JDTMXGI", "Liberation", P1, "10", 10.67, "2014"),
    ("B0C2JM6NVX", "Not The Hill We Die On", P3, "4", 9.1, "2023"),
    ("B0756RX6X3", "Balance", P2, "5", 10.88, "2017"),
    ("B06XYRP92W", "Resurrection", P2, "3", 8.43, "2017"),
    ("B0CDYDD4TM", "Evolution", P3, "6", 6.62, "2023"),
    ("B00CLWTGPA", "The Rings of Haven", P1, "2", 5.75, "2013"),
    ("B00CLWVEZA", "The Legend of Corinair", P1, "3", 6.65, "2013"),
    ("B0DYG995W1", "Singularity", P3, "13", 7.62, "2025"),
    ("B073VYC1WW", "Rebellion", P1, "19", 8.27, "2017"),
    ("1494589087", "Into the Serpent's Lair", P1, "30", 14.5, "2021"),
    ("B0CSQ1SY86", "Birth of an Empire", P3, "7", 8.37, "2024"),
    ("B00DVN8U82", "Head of the Dragon", P1, "6", 12.68, "2013"),
    ("B0FMGXBVY7", "Welcome to Paradise", P3, "14", 7.37, "2025"),
    ("1541440676", "Escalation", P2, "1", 7.25, "2020"),
    ("1494589079", "A Line in the Sand", P1, "29", 9.18, "2020"),
    ("B0BX7DLW2D", "Liberty and Truth, Peace and Prosperity", P3, "3", 8.67, "2023"),
    ("B017Y427UA", "Frontiers Saga Series #14: The Weak and the Innocent", P1, "14", 10.33, "2015"),
    ("1494589036", "Retaliation", P2, "10", 8.52, "2019"),
    ("B09L5G3PB3", "Fall of the Core", P1, "", 15.35, "2022"),
    ("B07HRWZH18", "I Am Justice", P2, "9", 10.18, "2018"),
    ("B07FMBQ8KF", "Sanctuary", P1, "23", 10.98, "2018"),
    ("B0HGB827C5", "Wyzwolenie", PL, "10", 11.87, "2026"),
    ("B0BYK5YBKH", "The Frontiers Saga. Tom 4. Świt wolności", PL, "4", 9.88, "2023"),
    ("B0CK8V9MWW", "The Frontiers Saga (Polish edition)", "", "", 9.2, "2023"),
]


def product(asin, title, series_name="", sequence="", hours=8.0, year="2020", authors=("Ryk Brown",)):
    return Product(asin=asin, title=title, subtitle="", authors=list(authors), narrators=["Jeffrey Kafer"],
                   series=series_name, sequence=sequence, hours=hours, language="english", year=year,
                   image=f"https://m.media-amazon.com/images/I/{asin}.jpg")


def frontiers_products():
    return [product(*row) for row in FRONTIERS]


def frontiers50_products():
    return [product(*row) for row in FRONTIERS_50]


def frontiers_rows():
    return [discover.product_dict(p) for p in frontiers_products()]


UNRELATED = [
    product("B08G9PRS1K", "Project Hail Mary", authors=("Andy Weir",)),
    product("B0BRACE001", "Dune", "Dune", "1", authors=("Frank Herbert",)),
    product("B002V0QK4C", "Leviathan Wakes", "The Expanse", "1", authors=("James S. A. Corey",)),
    product("B00B5HZGUG", "The Martian", authors=("Andy Weir",)),
]


def owned(state, path, title, author, asin=""):
    detail = {"match": {"asin": asin, "title": title, "authors": [author]}}
    state.save(UnitState(path=path, status="converted", asin=asin, title=title, author=author,
                         detail=json.dumps(detail), output=""))


def asins(rows):
    return [r["asin"] for r in rows]


class TestSeriesOrder(unittest.TestCase):
    def test_part_is_parsed_tolerantly(self):
        self.assertEqual(discover.series_part(P1), 1)
        self.assertEqual(discover.series_part(P2), 2)  # "Saga, Part 2:"
        self.assertEqual(discover.series_part(P3), 3)
        self.assertEqual(discover.series_part(P4), 4)  # "Saga - Part 4:"
        self.assertEqual(discover.series_part("frontiers saga part 12"), 12)

    def test_the_frontiers_vector_reads_in_series_order(self):
        rows = frontiers_rows()
        ordered = discover.series_order(rows)
        self.assertEqual(sorted(asins(ordered)), sorted(asins(rows)))  # nothing dropped, nothing doubled
        self.assertEqual(ordered[0]["title"], "Aurora: CV-01")  # the plain series' #1 comes first
        self.assertEqual(ordered[-1]["title"], "Rise of the Alpha")  # the part-4 row is last
        # each series string is one contiguous run
        names = [r["series"] for r in ordered]
        runs = [n for i, n in enumerate(names) if i == 0 or names[i - 1] != n]
        self.assertEqual(runs, [P1, P2, P3, P4])
        for name in (P1, P2, P3):
            seqs = [float(r["sequence"]) for r in ordered if r["series"] == name]
            self.assertEqual(seqs, sorted(seqs), name)
        self.assertEqual([r["title"] for r in ordered[:4]],
                         ["Aurora: CV-01", "Freedom's Dawn", "Rise of the Corinari", "The Expanse"])
        part3 = [r["title"] for r in ordered if r["series"] == P3]
        self.assertEqual(part3[:2], ["Aurora: EV-01", "No Risk Too Great"])

    def test_buckets_and_rest(self):
        buckets, rest = discover.series_buckets(frontiers_rows())
        self.assertEqual([name for name, _ in buckets], [P1, P2, P3, P4])
        self.assertEqual([len(m) for _, m in buckets], [16, 2, 10, 1])  # Part 4's one row is a part-sibling
        self.assertEqual(rest, [])

    def test_base_name_is_parsed_with_the_part_expression(self):
        for name in (P1, P2, P3, P4, "frontiers saga part 12", "Frontiers Saga – Part 5: X"):
            self.assertEqual(discover.series_base(name), "frontiers saga", name)
        self.assertEqual(discover.series_base(PL), "frontiers saga (polish edition)")
        self.assertEqual(discover.series_base("Part 2: Alone"), "")
        self.assertEqual(discover.series_base(""), "")

    def test_unrelated_single_row_series_stays_in_more_results(self):
        rows = [
            {"asin": "B000000001", "title": "Leviathan Wakes", "series": "The Expanse", "sequence": "1"},
            {"asin": "B000000002", "title": "Dune Messiah", "series": "Dune", "sequence": "2"},
            {"asin": "B000000003", "title": "Dune", "series": "Dune", "sequence": "1"},
        ]
        buckets, rest = discover.series_buckets(rows)
        self.assertEqual([name for name, _ in buckets], ["Dune"])
        self.assertEqual(asins(rest), ["B000000001"])  # no shared base: still not a bucket

    def test_a_single_row_part_sibling_is_a_bucket(self):
        rows = [
            {"asin": "B000000001", "title": "Other", "series": "", "sequence": ""},
            {"asin": "B000000002", "title": "Tide", "series": "Saga - Part 2: Tide", "sequence": "1"},
            {"asin": "B000000003", "title": "Two", "series": "Saga", "sequence": "2"},
            {"asin": "B000000004", "title": "One", "series": "Saga", "sequence": "1"},
        ]
        buckets, rest = discover.series_buckets(rows)
        self.assertEqual([(n, asins(m)) for n, m in buckets],
                         [("Saga", ["B000000004", "B000000003"]), ("Saga - Part 2: Tide", ["B000000002"])])
        self.assertEqual(asins(rest), ["B000000001"])

    def test_two_lone_parts_with_no_base_are_not_siblings(self):
        rows = [
            {"asin": "B000000001", "title": "A", "series": "Part 1: Alpha", "sequence": "1"},
            {"asin": "B000000002", "title": "B", "series": "Part 2: Beta", "sequence": "1"},
        ]
        self.assertEqual(discover.series_buckets(rows), ([], rows))

    def test_the_real_limit_50_answer_reads_in_part_order(self):
        rows = [discover.product_dict(p) for p in frontiers50_products()]
        buckets, rest = discover.series_buckets(rows)
        self.assertEqual([(n, len(m)) for n, m in buckets],
                         [(P1, 23), (PL, 2), (P2, 8), (P3, 14), (P4, 1)])
        self.assertEqual(len(rows), 49)
        self.assertEqual([r["asin"] for r in rest], ["B0CK8V9MWW"])  # no series at all
        self.assertEqual(buckets[-1][1][0]["title"], "Rise of the Alpha")
        plain = buckets[0][1]
        self.assertEqual([r["sequence"] for r in plain[:3]], ["1", "2", "3"])
        self.assertEqual(plain[-1]["title"], "Fall of the Core")  # the one row with no sequence, last
        order = discover.series_order(rows)
        self.assertEqual(sorted(asins(order)), sorted(asins(rows)))

    def test_the_order_is_stable_and_idempotent(self):
        once = discover.series_order(frontiers_rows())
        self.assertEqual(asins(discover.series_order(frontiers_rows())), asins(once))
        self.assertEqual(asins(discover.series_order(once)), asins(once))

    def test_unrelated_books_keep_relevance_order(self):
        rows = [discover.product_dict(p) for p in UNRELATED]
        buckets, rest = discover.series_buckets(rows)
        self.assertEqual(buckets, [])
        self.assertEqual(asins(discover.series_order(rows)), asins(rows))
        self.assertEqual(asins(rest), asins(rows))

    def test_a_bucket_of_one_is_not_a_bucket(self):
        rows = [
            {"asin": "B000000001", "title": "Other", "series": "", "sequence": ""},
            {"asin": "B000000002", "title": "Lonely Two", "series": "Solo", "sequence": "2"},
            {"asin": "B000000003", "title": "Third", "series": "", "sequence": ""},
        ]
        self.assertEqual(discover.series_buckets(rows), ([], rows))
        self.assertEqual(discover.series_order(rows), rows)

    def test_a_series_with_no_sequence_at_all_is_not_a_bucket(self):
        rows = [
            {"asin": "B000000001", "title": "B", "series": "Loose", "sequence": ""},
            {"asin": "B000000002", "title": "A", "series": "Loose", "sequence": ""},
        ]
        self.assertEqual(discover.series_buckets(rows), ([], rows))

    def test_rows_without_a_sequence_sort_last_by_title(self):
        rows = [
            {"asin": "B000000001", "title": "Zebra Omnibus", "series": "S", "sequence": ""},
            {"asin": "B000000002", "title": "Book Two", "series": "S", "sequence": "2"},
            {"asin": "B000000003", "title": "apple novella", "series": "S", "sequence": None},
            {"asin": "B000000004", "title": "Book One", "series": "S", "sequence": "1"},
            {"asin": "B000000005", "title": "Book One and a Half", "series": "S", "sequence": "1.5"},
        ]
        self.assertEqual([r["title"] for r in discover.series_order(rows)],
                         ["Book One", "Book One and a Half", "Book Two", "apple novella", "Zebra Omnibus"])


class StateCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.schedule = mock.patch.object(series.REFRESHER, "schedule", return_value=False)
        self.schedule.start()

    def tearDown(self):
        self.schedule.stop()
        self.state.close()
        self.dir.cleanup()

    def search(self, products=None):
        with mock.patch.object(catalog, "query", return_value=products or frontiers_products()):
            return discover.search(self.state, title="frontiers saga", author="ryk brown")


class TestSearchAppliesTheOrder(StateCase):
    def test_search_results_come_back_in_series_order(self):
        result = self.search()
        self.assertEqual(asins(result["results"]), asins(discover.series_order(frontiers_rows())))
        self.assertEqual(result["results"][0]["title"], "Aurora: CV-01")
        self.assertIn("in_library", result["results"][0])  # ordered, then marked

    def test_search_asks_for_fifty_in_exactly_one_catalog_call(self):
        self.assertEqual(discover.SEARCH_LIMIT, 50)
        self.assertGreaterEqual(catalog.QUERY_MAX_RESULTS, discover.SEARCH_LIMIT)  # not silently clamped
        with mock.patch.object(catalog, "query", return_value=frontiers_products()) as query:
            discover.search(self.state, title="frontiers saga", author="ryk brown")
        self.assertEqual(query.call_count, 1)
        query.assert_called_once_with(title="frontiers saga", author="ryk brown", narrator="", limit=50)

    def test_the_page_makes_exactly_one_catalog_call(self):
        # P7: rendering the page makes none; the one search the page then asks for makes one
        with mock.patch.object(catalog, "query", return_value=frontiers_products()) as query, \
                tracker_cfg("x"):
            web.render_discover(self.state, "search", title="frontiers saga", author="ryk brown")
            self.assertEqual(query.call_count, 0)
            searched_page(self.state, title="frontiers saga", author="ryk brown")
        self.assertEqual(query.call_count, 1)
        self.assertEqual(query.call_args.kwargs["limit"], 50)

    def test_frontiers_at_limit_50_gives_part_4_its_own_bucket_after_part_3(self):
        with mock.patch.object(catalog, "query", return_value=frontiers_products()) as query:
            result = discover.search(self.state, title="frontiers saga", author="ryk brown")
        self.assertEqual(query.call_args.kwargs["limit"], 50)
        buckets, rest = discover.series_buckets(result["results"])
        names = [n for n, _ in buckets]
        self.assertEqual(names, [P1, P2, P3, P4])
        self.assertEqual(asins(dict(buckets)[P4]), ["B0HPHSKCL6"])  # Rise of the Alpha
        self.assertEqual([r["title"] for r in dict(buckets)[P2]], ["Rescue", "Balance"])
        self.assertNotIn("B0HPHSKCL6", asins(rest))

    def test_catalog_seen_is_stored_for_every_result(self):
        self.search()
        for asin, *_ in FRONTIERS:
            self.assertIsNotNone(self.state.catalog_seen(asin), asin)

    def test_k_excludes_owned_and_wanted_rows(self):
        owned(self.state, "Brown/Aurora", "Aurora: CV-01", "Ryk Brown", asin="B00CBXCSZY")
        self.state.wishlist_add({"asin": "B00DC3XD60", "title": "Freedom's Dawn"})
        buckets, _ = discover.series_buckets(self.search()["results"])
        name, members = buckets[0]
        self.assertEqual(name, P1)
        missing = discover.series_missing(members)
        self.assertEqual(len(missing), len(members) - 2)
        self.assertNotIn("B00CBXCSZY", asins(missing))
        self.assertNotIn("B00DC3XD60", asins(missing))


class TestAddSeries(StateCase):
    def test_skips_unknown_owned_and_wanted_and_adds_the_rest_in_one_call(self):
        self.search()
        owned(self.state, "Brown/Aurora", "Aurora: CV-01", "Ryk Brown", asin="B00CBXCSZY")
        self.state.wishlist_add({"asin": "B00DC3XD60", "title": "Freedom's Dawn"})
        posted = ["B00CBXCSZY", "B00DC3XD60", "B0NEVERSEEN", "B00DL6V7WA", "B00H3N54HG", "b00h3n54hg"]
        with mock.patch.object(self.state, "wishlist_add_many", wraps=self.state.wishlist_add_many) as many, \
                mock.patch.object(discover, "catalog_authors", return_value=[]) as lookup:
            result, status, error = discover.add_series(self.state, posted)
        self.assertEqual((status, error), (200, ""))
        self.assertEqual(result, {"added": ["B00DL6V7WA", "B00H3N54HG"], "already": ["B00DC3XD60"],
                                  "owned": ["B00CBXCSZY"], "unknown": ["B0NEVERSEEN"]})
        many.assert_called_once()
        lookup.assert_not_called()  # the catalog record already carries the author
        row = self.state.wishlist_get("B00DL6V7WA")
        self.assertEqual(row["title"], "Rise of the Corinari")  # the server's record, not the page
        self.assertEqual(row["origin"], "series")
        self.assertEqual(row["hours_source"], HOURS_CATALOG)
        self.assertEqual(row["series"], P1)
        self.assertEqual(row["sequence"], "5")
        self.assertEqual(row["authors"], ["Ryk Brown"])
        self.assertIsNone(self.state.wishlist_get("B0NEVERSEEN"))
        self.assertNotEqual(self.state.wishlist_get("B00DC3XD60")["origin"], "series")  # untouched

    def test_an_empty_effective_list_is_zeros_not_an_error(self):
        with mock.patch.object(self.state, "wishlist_add_many") as many:
            result, status, error = discover.add_series(self.state, ["B0NEVERSEEN"])
            self.assertEqual(status, 200)
            self.assertEqual(result, {"added": [], "already": [], "owned": [], "unknown": ["B0NEVERSEEN"]})
            result, status, _ = discover.add_series(self.state, [])
        self.assertEqual((status, result["added"]), (200, []))
        many.assert_not_called()

    def test_more_than_sixty_is_refused_with_a_sentence(self):
        self.search()
        result, status, error = discover.add_series(self.state, ["B00DL6V7WA"] * 61)
        self.assertIsNone(result)
        self.assertEqual(status, 400)
        self.assertTrue(error.endswith("."), error)
        self.assertIn("60", error)
        self.assertEqual(self.state.wishlist_count(), 0)  # refused, not truncated

    def test_not_a_list_is_refused(self):
        for bad in (None, "B00DL6V7WA", {"a": 1}):
            result, status, _ = discover.add_series(self.state, bad)
            self.assertEqual((result, status), (None, 400))

    def test_want_missing_is_not_called(self):
        self.search()
        with mock.patch.object(discover, "want_missing") as legacy:
            discover.add_series(self.state, ["B00DL6V7WA"])
        legacy.assert_not_called()


def section_html(html, name):
    head = r'<div class="ab-disc-series" data-series="%s">' % re.escape(web._attr(name))
    match = re.search(head + r'.*?(?=<div class="ab-disc-series"|</section>)', html, re.S)
    return match.group(0) if match else ""


class TestSearchPage(StateCase):
    def setUp(self):
        super().setUp()
        p = tracker_cfg("x")
        p.start()
        self.addCleanup(p.stop)

    def render(self, products=None):
        with mock.patch.object(catalog, "query", return_value=products or frontiers_products()):
            return searched_page(self.state, title="frontiers saga", author="ryk brown")

    def test_one_section_per_bucket_in_order_then_more_results(self):
        owned(self.state, "Brown/Aurora", "Aurora: CV-01", "Ryk Brown", asin="B00CBXCSZY")
        self.state.wishlist_add({"asin": "B00DC3XD60", "title": "Freedom's Dawn"})
        html = self.render()
        self.assertIn("29 results for", html)
        heads = re.findall(r'<div class="ab-disc-shead"><h4>(.*?)<', html)
        self.assertEqual(heads, [web._html(P1), web._html(P2), web._html(P3), web._html(P4)])  # no rest left
        plain = section_html(html, P1)
        self.assertIn("1 of 16 in your library", plain)
        self.assertIn("Add all 14 missing to wishlist", plain)
        self.assertIn("data-on-click=\"abWantAll(this)\"", plain)
        listed = re.search(r'data-asins="([^"]*)"', plain).group(1).split(",")
        self.assertEqual(len(listed), 14)
        self.assertNotIn("B00CBXCSZY", listed)
        self.assertNotIn("B00DC3XD60", listed)
        rows = re.findall(r'<div class="ab-disc-row" data-asin="([^"]+)"', plain)
        self.assertEqual(rows[:3], ["B00CBXCSZY", "B00DC3XD60", "B00DL6V7WA"])
        self.assertIn("0 of 2 in your library", section_html(html, P2))
        part4 = section_html(html, P4)
        self.assertIn("Rise of the Alpha", part4)
        self.assertIn("0 of 1 in your library", part4)
        self.assertIn("Add all 1 missing to wishlist", part4)
        self.assertEqual(re.search(r'data-asins="([^"]*)"', part4).group(1), "B0HPHSKCL6")
        self.assertIn("Add all missing", html)  # the intro names the action
        self.assertIn("budgets", html)

    def test_an_unrelated_single_still_lands_in_more_results(self):
        html = self.render(frontiers_products() + [UNRELATED[2]])  # The Expanse #1: no shared base
        heads = re.findall(r'<div class="ab-disc-shead"><h4>(.*?)<', html)
        self.assertEqual(heads[-1], "More results")
        self.assertIn("Leviathan Wakes", html.split("<h4>More results</h4>")[1])
        self.assertEqual(section_html(html, "The Expanse"), "")

    def test_no_button_when_nothing_is_missing(self):
        self.state.wishlist_add({"asin": "B01MXMCB23", "title": "Rescue"})
        self.state.wishlist_add({"asin": "B0756RX6X3", "title": "Balance"})
        part2 = section_html(self.render(), P2)
        self.assertIn("0 of 2 in your library", part2)
        self.assertNotIn("abWantAll", part2)

    def test_no_button_without_the_watcher(self):
        with tracker_cfg(""):
            html = self.render()
        self.assertIn('<div class="ab-disc-shead"><h4>', html)
        self.assertNotIn("abWantAll(this)", html)

    def test_a_search_with_no_bucket_renders_as_before(self):
        html = self.render(UNRELATED)
        panel = html[html.index('<section class="ab-disc-panel"'):html.index("</section>")]
        self.assertNotIn("ab-disc-series", panel)
        self.assertNotIn("ab-disc-shead", panel)
        self.assertNotIn("More results", panel)
        self.assertNotIn("abWantAll", panel)
        rows = re.findall(r'<div class="ab-disc-row" data-asin="([^"]+)"', html)
        self.assertEqual(rows, [p.asin for p in UNRELATED])

    def test_script_has_the_series_action(self):
        self.assertIn("function abWantAll(btn)", web.DISCOVER_SCRIPT)
        self.assertIn("/api/discover/want-series", web.DISCOVER_SCRIPT)


class TestWantSeriesEndpoint(LiveServerCase):
    def setUp(self):
        super().setUp()
        p = tracker_cfg("x")
        p.start()
        self.addCleanup(p.stop)
        self.schedule = mock.patch.object(series.REFRESHER, "schedule", return_value=False)
        self.schedule.start()
        self.addCleanup(self.schedule.stop)
        self.query = mock.patch.object(catalog, "query", return_value=frontiers_products())
        self.query.start()
        self.addCleanup(self.query.stop)
        saved_state_dir = CONFIG.state_dir
        CONFIG.state_dir = self.root / "state"
        self.addCleanup(setattr, CONFIG, "state_dir", saved_state_dir)

    def test_adds_what_a_search_showed(self):
        self.request("/api/discover/search?title=frontiers+saga&author=ryk+brown", headers={})
        status, body = self.request("/api/discover/want-series", {"asins": ["B00CBXCSZY", "B0NEVERSEEN"]})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["added"], ["B00CBXCSZY"])
        self.assertEqual(body["unknown"], ["B0NEVERSEEN"])
        self.assertEqual(body["count"], 1)
        status, body = self.request("/api/discover/want-series", {"asins": ["B00CBXCSZY"]})
        self.assertEqual((status, body["added"], body["already"]), (200, [], ["B00CBXCSZY"]))

    def test_over_sixty_is_a_400_with_a_sentence(self):
        status, body = self.request("/api/discover/want-series", {"asins": ["B00CBXCSZY"] * 61})
        self.assertEqual(status, 400)
        self.assertIn("60", body["error"])
        self.assertEqual(self.state.wishlist_count(), 0)

    def test_get_is_405(self):
        status, _ = self.request("/api/discover/want-series", headers={}, raw=True)
        self.assertEqual(status, 405)


class TestWantSeriesNeedsAuth(LiveServerCase):
    signed_in = False

    def test_signed_out_post_is_refused(self):
        status, _ = self.request("/api/discover/want-series", {"asins": ["B00CBXCSZY"]}, raw=True)
        self.assertIn(status, (401, 403))
        self.assertEqual(self.state.wishlist_count(), 0)


if __name__ == "__main__":
    unittest.main()

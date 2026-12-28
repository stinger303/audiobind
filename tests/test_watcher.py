"""0.18.0-dev1: the wishlist watcher - cycles, dry run, failures, library match, the off switch.

The tracker is a real TrackerClient over a fake transport (mock clock: no real sleeps); qBittorrent is a
fake object. Nothing here can reach the network.
"""

import json
import pathlib
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from audiobind import daemon, tracker, qbit, watcher
from audiobind.config import CONFIG
from audiobind.control import CONTROL
from audiobind.state import State, UnitState
from tests.tracker_cfg import SETTINGS, make_client, tracker_cfg

TORRENT = b"d8:announce3:abc4:infod4:name4:book6:lengthi1eee"


def entry(tid, name, author="Andy Weir", free=False, fl_vip=False, pfl=None, numfiles=1, filetype="m4b",
          snatched=0):
    return {"id": tid, "name": name, "author_info": json.dumps({"1": author}), "narrator_info": "{}",
            "series_info": "", "catname": "Audiobooks - Science Fiction", "free": free, "fl_vip": fl_vip,
            "personal_freeleech": pfl, "numfiles": numfiles, "filetype": filetype, "my_snatched": snatched}


def answer(*entries):
    return (200, {}, json.dumps({"data": list(entries)}).encode())


NOTHING = (200, {}, b'{"error": "Nothing returned, out of 0"}')


class FakeClock:
    def __init__(self):
        self.now = 5000.0

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.now += s


class Transport:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, method, url, data, headers, timeout):
        self.calls.append((method, url))
        if not self.answers:
            raise AssertionError(f"unexpected tracker request: {method} {url}")
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a


class FakeQbit:
    instances = []

    def __init__(self, fail_login=False, fail_add=False):
        self.fail_login, self.fail_add = fail_login, fail_add
        self.added = []
        self.logged_in = self.logged_out = False
        FakeQbit.instances.append(self)

    def login(self):
        if self.fail_login:
            raise qbit.QbitError("connection refused")
        self.logged_in = True

    def add_torrent(self, torrent, filename="x", category="audiobooks"):
        if self.fail_add:
            raise qbit.QbitError("qBittorrent refused the torrent (HTTP 200, Fails.)")
        self.added.append((torrent, filename, category))
        return "f" * 40

    progress_map = {}
    fail_progress = False
    incomplete_count = 0
    fail_incomplete = False
    incomplete_calls = []

    def incomplete(self, category, done):
        FakeQbit.incomplete_calls.append((category, done))
        if self.fail_incomplete:
            raise qbit.QbitError("connection refused")
        return self.incomplete_count

    def progress(self, hashes):
        if self.fail_progress:
            raise qbit.QbitError("connection refused")
        return {h: self.progress_map[h] for h in hashes if h in self.progress_map}

    snatch_map = {}
    fail_snatch = False

    def snatch_state(self, category):
        if self.fail_snatch:
            raise qbit.QbitError("connection refused")
        return dict(self.snatch_map)

    def logout(self):
        self.logged_out = True


class WatcherCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))
        self.patches = [
            tracker_cfg("test-cookie"),
            mock.patch.object(CONFIG, "qbit_user", "admin"),
            mock.patch.object(CONFIG, "qbit_pass", "pw"),
            mock.patch.object(CONFIG, "watch_max_per_cycle", 5),
            mock.patch.object(CONFIG, "watch_max_incomplete", 0),  # the cycle tests below predate the guard
            mock.patch.object(CONFIG, "dry_run", False),
            mock.patch.object(CONFIG, "watch_dry_run", False),
        ]
        for p in self.patches:
            p.start()
        self.saved_dry = CONTROL._dry_run
        CONTROL._dry_run = None
        self.saved_wdry = CONTROL._watcher_dry_run
        CONTROL._watcher_dry_run = None
        self.w = watcher.Watcher()
        FakeQbit.instances = []
        self.qbit_kwargs = {}

    def tearDown(self):
        self.w.stop()
        CONTROL._dry_run = self.saved_dry
        CONTROL._watcher_dry_run = self.saved_wdry
        for p in reversed(self.patches):
            p.stop()
        self.state.close()
        self.dir.cleanup()

    def fake_tracker(self, *answers):
        clock = FakeClock()
        self.transport = Transport(answers)
        client = make_client("test-cookie", transport=self.transport,
                             limiter=tracker.RateLimiter(clock=clock, sleep=clock.sleep),
                             backoff=tracker.Backoff(clock=time.time))
        self.w._client = client
        return client

    def cycle(self, **qbit_kwargs):
        with mock.patch.object(watcher, "make_qbit", lambda: FakeQbit(**qbit_kwargs)), \
                mock.patch.object(watcher, "make_tracker", side_effect=AssertionError("client is preset")):
            return self.w.run_cycle(self.state, trigger="test")

    def want(self, asin="B000000001", title="Project Hail Mary", authors=("Andy Weir",), **extra):
        self.state.wishlist_add({"asin": asin, "title": title, "authors": list(authors), **extra})
        time.sleep(0.002)  # distinct added_at: "oldest first" is observable

    def row(self, asin="B000000001"):
        return self.state.wishlist_get(asin)


class TestCycle(WatcherCase):
    def loopback_tracker(self):
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.respond("/search.json", answer(entry(1001, "Project Hail Mary"))[2])

            def do_GET(self):
                self.respond("/download.php?tid=1001&fl", TORRENT)

            def respond(self, expected, body):
                calls.append(self.path)
                if self.path != expected or calls.count(self.path) > 1:
                    self.send_error(503)
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        endpoint = tracker.Endpoints.build(
            f"http://127.0.0.1:{server.server_port}", "/search.json", "/download.php",
            freeleech_param="fl", search_body='{"q": "{{title}} {{author}}"}',
        )
        clock = FakeClock()
        self.w._client = make_client(endpoints=endpoint,
                                     limiter=tracker.RateLimiter(clock=clock, sleep=clock.sleep))
        return self.w._client, calls

    def test_restart_reconciles_add_without_downloading_again(self):
        self.want()
        _, calls = self.loopback_tracker()
        digest = qbit.info_hash(TORRENT)

        def crash_after_add(*args, **kwargs):
            FakeQbit.progress_map[digest] = 0.25
            raise SystemExit("power lost after client accepted torrent")

        with mock.patch.object(FakeQbit, "add_torrent", side_effect=crash_after_add):
            with self.assertRaises(SystemExit):
                self.cycle()
        self.cycle()
        self.assertEqual(calls, ["/search.json", "/download.php?tid=1001&fl"])
        self.assertEqual(self.row()["status"], "downloading")
        self.assertEqual(self.row()["torrent_hash"], digest)
        self.assertEqual(self.state.wedges_spent_since(0), 1)

    def test_restart_holds_unknown_tracker_download_for_review(self):
        self.want()
        client, calls = self.loopback_tracker()
        download = client.download

        def crash_after_download(*args):
            download(*args)
            raise SystemExit("power lost during download")

        with mock.patch.object(client, "download", side_effect=crash_after_download):
            with self.assertRaises(SystemExit):
                self.cycle()
        self.cycle()
        self.assertEqual(calls, ["/search.json", "/download.php?tid=1001&fl"])
        self.assertEqual(self.row()["status"], "error")
        self.assertIn("review", self.row()["note"])
        # 2026-12-20-core-5: the download went out with a credit, so the possible spend is counted
        self.assertEqual(self.state.wedges_spent_since(0), 1)

    def test_found_not_free_downloads_with_a_credit_and_goes_downloading(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT))
        summary = self.cycle()
        self.assertEqual(self.transport.calls[1], ("GET", "https://tracker.example/download.php?tid=1001&fl"))
        row = self.row()
        self.assertEqual(row["status"], "downloading")
        self.assertEqual((row["tracker_tid"], row["torrent_hash"]), ("1001", "f" * 40))
        self.assertIn("freeleech credit", row["note"], "the freeleech decision is audited in the note")
        adder = next(q for q in FakeQbit.instances if q.added)
        self.assertEqual(adder.added[0][0], TORRENT)
        self.assertEqual(adder.added[0][2], "audiobooks")
        self.assertTrue(adder.logged_out)
        self.assertEqual((summary["searched"], summary["sent"]), (1, 1))

    def test_already_free_downloads_without_a_credit(self):
        for n, flags in enumerate(({"free": True}, {"fl_vip": True}, {"pfl": "2026-12-01 00:00:00"})):
            asin = f"B00000000{n}"
            self.want(asin)
            self.fake_tracker(answer(entry(2000 + n, "Project Hail Mary", **flags)), (200, {}, TORRENT))
            self.cycle()
            self.assertEqual(self.transport.calls[1][1],
                             f"https://tracker.example/download.php?tid={2000 + n}", flags)
            self.assertIn("no freeleech credit spent", self.row(asin)["note"])

    def test_not_found_stays_wanted_with_a_note_then_not_found_after_three(self):
        self.want()
        for n in range(1, watcher.MISS_LIMIT + 1):
            miss = answer(entry(1, "Something Else Entirely"))
            self.fake_tracker(miss, miss)  # two ladder rungs
            self.cycle()
            row = self.row()
            if n < watcher.MISS_LIMIT:
                self.assertEqual(row["status"], "wanted")
                self.assertTrue(row["note"].startswith("not found on the tracker (checked "), row["note"])
            else:
                self.assertEqual(row["status"], "not_found")
                self.assertIn("press Retry", row["note"])
        self.assertTrue(self.state.wishlist_retry("B000000001"))
        self.assertEqual(self.row()["status"], "wanted")

    def test_a_null_result_list_is_an_error_not_a_miss(self):
        # 2026-12-22-core-14: repeated '"data": null' answers used to park a valid book as not found
        self.want()
        for _ in range(watcher.MISS_LIMIT + 1):
            client = self.fake_tracker(*[(200, {}, b'{"data": null}')] * 2)  # two ladder rungs
            summary = self.cycle()
            row = self.row()
            self.assertEqual((row["status"], row["misses"]), ("wanted", 0), row["note"])
            self.assertIn("no data", summary["error"])
            self.assertEqual(len(self.transport.calls), 1, "the first bad answer ends the cycle")
            self.assertGreater(client.backoff.remaining(), 0)
            self.w.reset_backoff(self.state)
            self.assertNotIn("not found on the tracker", row["note"] or "")

    def test_no_results_at_all(self):
        self.want()
        self.fake_tracker(NOTHING, NOTHING)  # two ladder rungs
        self.cycle()
        self.assertIn("no results", self.row()["note"])
        self.assertEqual([q for q in FakeQbit.instances if q.logged_in or q.added], [],
                         "nothing to send: no torrent is added (the budget read is the only qBittorrent contact)")

    def test_cap_per_cycle_and_oldest_first(self):
        for n in range(7):
            self.want(f"B00000000{n}", title=f"Book Number {n}")
        CONFIG.watch_max_per_cycle = 3
        self.fake_tracker(*[NOTHING] * 6)  # two ladder rungs per row
        summary = self.cycle()
        self.assertEqual(summary["searched"], 3)
        self.assertEqual(len(self.transport.calls), 6)
        checked = [r["asin"] for r in self.state.wishlist_all() if r["checked_at"]]
        self.assertEqual(sorted(checked), ["B000000000", "B000000001", "B000000002"])

    def test_search_failure_ends_the_cycle_and_leaves_rows_untouched(self):
        self.want("B000000001")
        self.want("B000000002")
        self.fake_tracker((503, {}, b""))
        summary = self.cycle()
        self.assertIn("HTTP 503", summary["error"])
        self.assertEqual(len(self.transport.calls), 1, "the second row is not searched")
        for asin in ("B000000001", "B000000002"):
            self.assertEqual((self.row(asin)["status"], self.row(asin)["note"]), ("wanted", ""))
        self.assertIn("HTTP 503", self.state.get_meta(watcher.META_LAST_ERROR)["message"])
        self.assertGreater(self.state.get_meta(watcher.META_BACKOFF)["until"], time.time())

    def test_backoff_means_no_request_at_all(self):
        self.want()
        client = self.fake_tracker()
        client.backoff.fail()
        summary = self.cycle()
        self.assertIn("backoff", summary["error"])
        self.assertEqual(self.transport.calls, [])

    def test_qbit_down_means_no_download_and_no_credit(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")))
        summary = self.cycle(fail_login=True)
        self.assertEqual(len(self.transport.calls), 1, "searched, but never downloaded")
        self.assertIn("qBittorrent is not available", summary["error"])
        self.assertEqual(self.row()["status"], "wanted")

    def test_download_failure_is_an_error_that_is_never_retried_on_its_own(self):
        self.want("B000000001")
        self.want("B000000002")
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (500, {}, b""))
        summary = self.cycle()
        row = self.row("B000000001")
        self.assertEqual(row["status"], "error")
        self.assertIn("a freeleech credit may have been spent", row["note"])
        self.assertEqual(summary["errors"], 1)
        self.assertEqual(len(self.transport.calls), 2, "the cycle stops; the second row is not searched")
        # the next cycle never picks an error row up again
        self.assertEqual([r["asin"] for r in self.state.wishlist_due(5)], ["B000000002"])

    def test_qbit_refusal_is_an_error_with_the_reason(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT))
        self.cycle(fail_add=True)
        row = self.row()
        self.assertEqual((row["status"], row["tracker_tid"]), ("error", "1001"))
        self.assertIn("qBittorrent did not take it", row["note"])

    def test_a_row_removed_mid_cycle_is_left_alone(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")))
        real = self.state.wishlist_get

        def vanish(asin):
            self.state.wishlist_remove(asin)
            return real(asin)

        with mock.patch.object(self.state, "wishlist_get", side_effect=vanish):
            summary = self.cycle()
        self.assertEqual(len(self.transport.calls), 1, "no download for a row that is gone")
        self.assertEqual(summary.get("skipped"), 1)

    def test_paused_runs_nothing_and_survives_a_restart(self):
        self.want()
        self.fake_tracker()
        self.w.set_paused(self.state, True)
        self.assertEqual(self.cycle(), {"skipped": "paused"})
        self.assertEqual(self.transport.calls, [])
        fresh = watcher.Watcher()
        self.assertTrue(fresh.paused(self.state))
        ok, why = fresh.request_cycle(self.state)
        self.assertFalse(ok)
        self.assertIn("paused", why)

    def _act_while_waiting_for_download(self, client, act):
        wait = client.limiter.wait

        def acting_wait():
            wait()
            if client.requests == 1:  # search finished, download about to leave
                act()

        return mock.patch.object(client.limiter, "wait", side_effect=acting_wait)

    def test_pausing_while_waiting_for_a_download_sends_nothing(self):
        # 2026-12-27-core-4: the pause is saved during the tracker's spacing wait - the download must
        # not leave, no credit is spent, and the next row is not searched
        self.want()
        self.want("B000000002", title="Artemis")
        client = self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT),
                                   answer(entry(1002, "Artemis")), (200, {}, TORRENT))
        with self._act_while_waiting_for_download(client, lambda: self.w.set_paused(self.state, True)):
            summary = self.cycle()
        self.assertEqual(len(self.transport.calls), 1, "searched only - the download was never sent")
        self.assertEqual((summary["sent"], summary.get(watcher.HALTED), summary["error"]), (0, 1, ""))
        self.assertEqual(self.row()["status"], "wanted")
        self.assertEqual(self.row("B000000002")["status"], "wanted")
        self.assertEqual(self.state.tracker_handoffs(), {})
        self.assertEqual(self.state.wedges_spent_since(0), 0)
        self.assertEqual([q.added for q in FakeQbit.instances if q.added], [])

    def test_a_pause_saved_elsewhere_is_read_fresh_before_the_download(self):
        self.want()
        client = self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT))
        with self._act_while_waiting_for_download(
                client, lambda: self.state.set_meta(watcher.META_PAUSED, True)):
            summary = self.cycle()
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(summary.get(watcher.HALTED), 1)
        self.assertEqual(self.row()["status"], "wanted")
        self.assertEqual(self.state.wedges_spent_since(0), 0)

    def test_stopping_while_waiting_for_a_download_sends_nothing(self):
        self.want()
        client = self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT))
        with self._act_while_waiting_for_download(client, self.w._stop.set):
            summary = self.cycle()
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(summary.get(watcher.HALTED), 1)
        self.assertEqual(self.row()["status"], "wanted")
        self.assertEqual(self.state.tracker_handoffs(), {})

    def test_pausing_after_search_prevents_adoption_download(self):
        self.want()
        client = self.fake_tracker(answer(entry(1001, "Project Hail Mary", snatched=1)),
                                   (200, {}, TORRENT))
        search = client.search

        def pause_after(*args):
            result = search(*args)
            self.w.set_paused(self.state, True)
            return result

        with mock.patch.object(client, "search", side_effect=pause_after):
            summary = self.cycle()
        self.assertEqual(len(self.transport.calls), 1, "the adoption .torrent read was never sent")
        self.assertEqual((summary["adopted"], summary.get(watcher.HALTED), summary["error"]), (0, 1, ""))
        self.assertEqual(self.row()["status"], "wanted")

    def test_one_cycle_at_a_time(self):
        self.fake_tracker()
        self.w._cycle_lock.acquire()
        try:
            self.assertEqual(self.w.run_cycle(self.state), {"skipped": "a cycle is already running"})
            self.assertEqual(self.w.request_cycle(self.state), (False, "a cycle is already running"))
        finally:
            self.w._cycle_lock.release()

    def test_request_cycle_runs_in_a_worker_thread(self):
        self.want()
        self.fake_tracker(NOTHING)
        with mock.patch.object(watcher, "make_qbit", lambda: FakeQbit()):
            ok, why = self.w.request_cycle(self.state)
            self.assertTrue(ok, why)
            self.w._worker.join(5)
        self.assertEqual(self.state.get_meta(watcher.META_LAST_CYCLE)["trigger"], "manual")

    def test_accepted_cycle_is_busy_before_the_worker_runs(self):
        with mock.patch.object(threading.Thread, "start"), \
                mock.patch.object(self.w, "_cycle", return_value={"skipped": "paused"}):
            self.assertEqual(self.w.request_cycle(self.state), (True, ""))
            try:
                self.assertTrue(self.w.status(self.state)["busy"])
                self.assertEqual(self.w.request_cycle(self.state), (False, "a cycle is already running"))
                self.assertEqual(self.w.run_cycle(self.state), {"skipped": "a cycle is already running"})
            finally:
                # Run the reserved worker synchronously so it releases its reservation.
                self.w._worker.run()
                self.w._worker = None
        self.assertIn("paused", self.w.status(self.state)["last_cycle"]["error"])

    def test_manual_cycle_failure_replaces_previous_result(self):
        self.state.set_meta(watcher.META_LAST_CYCLE, {"at": 1, "sent": 4})
        with mock.patch.object(self.w, "_cycle", side_effect=RuntimeError("unexpected failure")):
            self.assertEqual(self.w.request_cycle(self.state), (True, ""))
            self.w._worker.join(5)
        status = self.w.status(self.state)
        self.assertFalse(status["busy"])
        self.assertEqual(status["last_cycle"]["trigger"], "manual")
        self.assertIn("failed", status["last_cycle"]["error"])


class TestDryRun(WatcherCase):
    def test_dry_run_logs_the_decision_and_downloads_nothing(self):
        CONTROL.set_watcher_dry_run(True)
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")))
        with self.assertLogs("audiobind", level="INFO") as logs:
            summary = self.cycle()
        self.assertEqual(len(self.transport.calls), 1, "searched only - no download request")
        self.assertEqual([q for q in FakeQbit.instances if q.logged_in or q.added], [],
                         "nothing is added in dry run (the budget read is the only qBittorrent contact)")
        row = self.row()
        self.assertEqual(row["status"], "wanted")
        self.assertIn("dry run", row["note"])
        self.assertIn("would download #1001", row["note"])
        self.assertIn("freeleech credit", row["note"])
        self.assertTrue(any("[dry run]" in line and "would download" in line for line in logs.output))
        self.assertEqual((summary["would_send"], summary["sent"], summary["watcher_dry_run"]), (1, 0, True))

    def test_dry_run_from_the_environment_applies_too(self):
        CONFIG.watch_dry_run = True
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")))
        self.cycle()
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(self.row()["status"], "wanted")

    def test_enabling_preview_after_a_download_previews_the_next_book(self):
        self.want()
        self.want("B000000002", title="Artemis")
        client = self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT),
                                   answer(entry(1002, "Artemis", free=True)), (200, {}, TORRENT))
        download = client.download

        def enable_preview(*args):
            result = download(*args)
            CONTROL.set_watcher_dry_run(True)
            return result

        with mock.patch.object(client, "download", side_effect=enable_preview):
            summary = self.cycle()

        self.assertEqual((summary["sent"], summary["would_send"]), (1, 1))
        self.assertEqual(len(self.transport.calls), 3)
        self.assertEqual(self.row()["status"], "downloading")
        second = self.row("B000000002")
        self.assertEqual(second["status"], "wanted")
        self.assertIn("would download #1002", second["note"])
        self.assertEqual(self.state.wedges_spent_since(0), 1)

    def test_enabling_preview_while_waiting_for_a_download(self):
        self.want()
        client = self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT))
        wait = client.limiter.wait

        def enable_preview():
            wait()
            if client.requests == 1:  # search finished, download about to leave
                CONTROL.set_watcher_dry_run(True)

        with mock.patch.object(client.limiter, "wait", side_effect=enable_preview):
            summary = self.cycle()

        self.assertEqual((summary["sent"], summary["would_send"], summary["error"]), (0, 1, ""))
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(self.row()["status"], "wanted")
        self.assertIn("would download #1001", self.row()["note"])
        self.assertEqual(self.state.tracker_handoffs(), {})
        self.assertEqual(self.state.wedges_spent_since(0), 0)

    def test_enabling_preview_after_search_prevents_adoption_download(self):
        self.want()
        client = self.fake_tracker(answer(entry(1001, "Project Hail Mary", snatched=1)),
                                   (200, {}, TORRENT))
        search = client.search

        def enable_preview(*args):
            result = search(*args)
            CONTROL.set_watcher_dry_run(True)
            return result

        with mock.patch.object(client, "search", side_effect=enable_preview):
            summary = self.cycle()

        self.assertEqual((summary["adopted"], summary["would_adopt"]), (0, 1))
        self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(self.row()["status"], "wanted")
        self.assertIn("would adopt", self.row()["note"])


class TestLibraryMatch(WatcherCase):
    def convert(self, path, title, author, asin="", status="converted", output="/output/x.m4b"):
        self.state.save(UnitState(path=path, status=status, title=title, author=author, asin=asin, output=output))

    def test_wanted_downloading_in_library(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT))
        self.cycle()
        self.assertEqual(self.row()["status"], "downloading")
        self.convert("ingest:Project Hail Mary [TRACKER]", "Project Hail Mary", "Andy Weir", asin="B000000001")
        self.assertEqual(watcher.resolve_library(self.state), ["B000000001"])
        self.assertIsNone(self.state.wishlist_get("B000000001"), "a book you have leaves the wishlist")
        self.assertEqual(watcher.resolve_library(self.state), [], "idempotent")

    def test_title_and_author_match_without_the_asin(self):
        self.want("B0OTHERED1", title="The Martian", authors=("Andy Weir",))
        self.convert("Weir/The Martian", "The Martian", "Andy Weir", asin="B0DIFFEREN")
        watcher.resolve_library(self.state)
        self.assertIsNone(self.state.wishlist_get("B0OTHERED1"))

    def test_only_a_converted_or_published_book_counts(self):
        self.want()
        self.convert("a", "Project Hail Mary", "Andy Weir", asin="B000000001", status="review")
        self.convert("b", "Project Hail Mary", "Andy Weir", asin="B000000001", status="ready", output="")
        self.assertEqual(watcher.resolve_library(self.state), [])
        self.convert("c", "Project Hail Mary", "Andy Weir", asin="B000000001", status="ready",
                     output="/output/phm.m4b")
        self.assertEqual(watcher.resolve_library(self.state), ["B000000001"])

    def test_error_and_not_found_rows_resolve_too(self):
        self.want("B000000001")
        self.want("B000000002", title="The Martian")
        self.state.wishlist_set_status("B000000001", "error", note="x")
        self.state.wishlist_set_status("B000000002", "not_found", note="x")
        self.convert("a", "Project Hail Mary", "Andy Weir", asin="B000000001")
        self.convert("b", "The Martian", "Andy Weir", asin="B000000002")
        self.assertEqual(sorted(watcher.resolve_library(self.state)), ["B000000001", "B000000002"])

    def test_a_scan_resolves_the_wishlist(self):
        self.want()
        self.convert("Weir/PHM", "Project Hail Mary", "Andy Weir", asin="B000000001")
        with mock.patch.object(daemon, "discover_units", return_value=[]), \
                mock.patch.object(daemon.ingest, "discover", return_value=[]), \
                mock.patch.object(CONFIG, "library_root", pathlib.Path(self.dir.name)):
            daemon.scan_once(self.state)
        self.assertIsNone(self.state.wishlist_get("B000000001"))

    def test_a_cycle_resolves_before_searching(self):
        self.want()
        self.convert("Weir/PHM", "Project Hail Mary", "Andy Weir", asin="B000000001")
        self.fake_tracker()
        summary = self.cycle()
        self.assertEqual(summary["resolved"], 1)
        self.assertEqual(self.transport.calls, [], "a book you have is never searched for")


class TestOffSwitch(unittest.TestCase):
    """Session unset: no thread, no network, nothing changes for the rest of the app."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.state = State(pathlib.Path(self.dir.name))

    def tearDown(self):
        self.state.close()
        self.dir.cleanup()

    def test_off_by_default(self):
        self.assertEqual(CONFIG.tracker_session, "", "the test environment never sets the session")
        self.assertFalse(watcher.configured())

    def test_settings_come_through_the_effective_config_getter(self):
        values = {**SETTINGS, "tracker_session": "m", "qbit_user": "u", "qbit_pass": "p", "qbit_url": "http://qbt:9"}
        # 2026-12-26-web-2: make_qbit reads address, user and password from ONE snapshot (effective_values)
        with mock.patch.object(watcher, "effective_val",
                               side_effect=lambda name: values.get(name, "")) as getter, \
                mock.patch.object(watcher, "effective_values",
                                  side_effect=lambda names: {n: values.get(n, "") for n in names}) as snapshot:
            self.assertTrue(watcher.configured())
            self.assertEqual(watcher.disabled_reason(), "")
            self.assertEqual(watcher.make_qbit().url, "http://qbt:9")
        self.assertTrue({"tracker_session", "qbit_user", "qbit_pass", "qbit_url"} <= {c.args[0] for c in getter.call_args_list})
        self.assertIn(("qbit_url", "qbit_user", "qbit_pass"),
                      [tuple(c.args[0]) for c in snapshot.call_args_list])

    def test_no_thread_and_no_network_when_the_session_is_unset(self):
        w = watcher.Watcher()
        before = {t.name for t in threading.enumerate()}
        with tracker_cfg(""), \
                mock.patch.object(watcher, "make_tracker", side_effect=AssertionError("no client")), \
                mock.patch.object(watcher, "make_qbit", side_effect=AssertionError("no client")), \
                mock.patch.object(urllib.request.OpenerDirector, "open", side_effect=AssertionError("no network")):
            self.assertFalse(w.start(self.state))
            self.assertEqual(w.run_cycle(self.state), {"skipped": "not set: TRACKER_SESSION"})
            ok, why = w.request_cycle(self.state)
            status = w.status(self.state)
        self.assertFalse(ok)
        self.assertIn("TRACKER_SESSION", why)
        self.assertFalse(w.alive)
        self.assertNotIn("wishlist-watcher", {t.name for t in threading.enumerate()} - before)
        self.assertEqual((status["configured"], status["enabled"], status["running"]), (False, False, False))

    def test_missing_qbit_credentials_disable_it_with_a_clear_log_line(self):
        w = watcher.Watcher()
        with tracker_cfg("x"), mock.patch.object(CONFIG, "qbit_user", ""), \
                mock.patch.object(CONFIG, "qbit_pass", ""), \
                mock.patch.object(watcher, "make_tracker", side_effect=AssertionError("no client")):
            with self.assertLogs("audiobind", level="WARNING") as logs:
                self.assertFalse(w.start(self.state))
            status = w.status(self.state)
        self.assertTrue(any("DISABLED" in line and "QBIT_USER" in line for line in logs.output))
        self.assertEqual((status["configured"], status["enabled"], status["qbit_credentials"]), (True, False, False))
        self.assertFalse(w.alive)

    def test_start_runs_the_thread_when_configured_and_status_hides_secrets(self):
        w = watcher.Watcher()
        with tracker_cfg("SECRET-COOKIE"), mock.patch.object(CONFIG, "qbit_user", "a"), \
                mock.patch.object(CONFIG, "qbit_pass", "SECRET-PASS"):
            try:
                self.assertTrue(w.start(self.state))
                self.assertTrue(w.alive)
                self.assertGreater(w.next_at, time.time() + 60, "no cycle right at start")
                status = json.dumps(w.status(self.state))
            finally:
                w.stop()
        self.assertNotIn("SECRET-COOKIE", status)
        self.assertNotIn("SECRET-PASS", status)

    def test_daemon_run_asks_the_watcher_to_start(self):
        class Started(Exception):
            pass

        # the watcher's start() raises to end run() right there, before the endless scan loop
        with mock.patch.object(daemon.watcher_mod.WATCHER, "start", side_effect=Started) as start, \
                mock.patch.object(daemon, "State", return_value=self.state), \
                mock.patch.object(daemon.CONFIG, "ensure_dirs"), \
                mock.patch.object(daemon, "install_sigterm"), \
                mock.patch.object(daemon.encode, "reclaim_stale_attempts", return_value=[]), \
                mock.patch.object(daemon.CONFIG, "web_enabled", False), \
                mock.patch.object(daemon, "scan_once", side_effect=AssertionError("not reached")):
            with self.assertRaises(Started):
                daemon.run()
        start.assert_called_once_with(self.state)


if __name__ == "__main__":
    unittest.main()


class TestDownloaded(WatcherCase):
    """0.19.0-dev3: a finished torrent reads DOWNLOADED, not DOWNLOADING."""

    H = "a" * 40

    def downloading(self, asin="B000000001", digest=None):
        self.want(asin)
        self.state.wishlist_set_status(asin, "downloading", torrent_hash=self.H if digest is None else digest,
                                       note="sent to qBittorrent")

    def run_cycle(self, progress, fail=False):
        FakeQbit.progress_map, FakeQbit.fail_progress = progress, fail
        self.addCleanup(lambda: (setattr(FakeQbit, "progress_map", {}), setattr(FakeQbit, "fail_progress", False)))
        self.fake_tracker(answer())
        return self.cycle()

    def test_finished_torrent_becomes_downloaded(self):
        self.downloading()
        summary = self.run_cycle({self.H: 1.0})
        row = self.row()
        self.assertEqual(row["status"], "downloaded")
        self.assertEqual(row["note"], "downloaded - waiting for the converted book")
        self.assertEqual(summary["downloaded"], 1)

    def test_partial_torrent_is_untouched(self):
        self.downloading()
        self.run_cycle({self.H: 0.4})
        self.assertEqual(self.row()["status"], "downloading")
        self.assertEqual(self.row()["note"], "sent to qBittorrent")

    def test_row_without_a_hash_is_held_and_a_vanished_torrent_waits_a_second_read(self):
        self.downloading("B000000001", digest="")
        self.downloading("B000000002")
        self.run_cycle({})  # qBittorrent no longer has the torrent
        # 2026-12-22-core-15: a row with no hash can never be followed - it no longer reads
        # "downloading" for ever but becomes an error held for review
        self.assertEqual(self.row("B000000001")["status"], "error")
        self.assertIn("no info hash is known", self.row("B000000001")["note"])
        # 2026-12-20-core-14: one read that does not list a hash only remembers it
        self.assertEqual(self.row("B000000002")["status"], "downloading")

    def test_qbittorrent_error_leaves_rows_and_logs_once(self):
        self.downloading("B000000001")
        self.downloading("B000000002")
        with self.assertLogs("audiobind", level="WARNING") as logs:
            summary = self.run_cycle({self.H: 1.0}, fail=True)
        self.assertEqual([self.row(a)["status"] for a in ("B000000001", "B000000002")], ["downloading"] * 2)
        self.assertEqual(sum("download progress" in m for m in logs.output), 1)
        self.assertEqual(summary["error"], "")  # the cycle itself carried on

    def test_downloaded_is_never_searched_again(self):
        self.downloading()
        self.state.wishlist_set_status("B000000001", "downloaded")
        self.assertEqual(self.state.wishlist_due(10), [])
        self.fake_tracker()  # any tracker request would raise
        FakeQbit.progress_map = {}
        self.cycle()
        self.assertEqual(self.transport.calls, [])

    def test_converted_book_still_deletes_the_row(self):
        self.downloading()
        self.state.wishlist_set_status("B000000001", "downloaded")
        self.state.save(UnitState(path="Andy Weir/Project Hail Mary", status="converted", title="Project Hail Mary",
                                  author="Andy Weir", asin="B000000001", output="/output/x.m4b"))
        watcher.resolve_library(self.state)
        self.assertIsNone(self.row())


class TestIncompleteLimit(WatcherCase):
    def setUp(self):
        super().setUp()
        FakeQbit.incomplete_calls = []
        self.addCleanup(lambda: setattr(FakeQbit, "incomplete_count", 0))
        self.addCleanup(lambda: setattr(FakeQbit, "fail_incomplete", False))
        p = mock.patch.object(CONFIG, "qbit_category", "books")
        p.start()
        self.addCleanup(p.stop)

    def run_with(self, incomplete, limit=10, fail=False):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT))
        FakeQbit.incomplete_count, FakeQbit.fail_incomplete = incomplete, fail
        with mock.patch.object(CONFIG, "watch_max_incomplete", limit), \
                self.assertLogs("audiobind", level="INFO") as logs:
            summary = self.cycle()
        return summary, [m for m in logs.output if "incomplete" in m]

    def test_under_the_limit_adds_as_before(self):
        summary, lines = self.run_with(9)
        self.assertEqual((summary["sent"], self.row()["status"]), (1, "downloading"))
        self.assertEqual(lines, [])
        self.assertEqual(FakeQbit.incomplete_calls, [("books", watcher.DONE_PROGRESS)])
        self.assertEqual(FakeQbit.instances[-1].added[0][2], "books", "QBIT_CATEGORY is the category added to")

    def test_at_the_limit_nothing_is_searched_or_added_and_one_line_is_logged(self):
        summary, lines = self.run_with(10)
        self.assertEqual((summary["sent"], summary["searched"], summary["held"]), (0, 0, 10))
        self.assertEqual(self.row()["status"], "wanted")
        self.assertEqual(self.transport.calls, [])
        self.assertEqual(len(lines), 1)
        self.assertIn("10 torrent(s)", lines[0])
        self.assertIn("limit 10", lines[0])
        self.assertIn("holding", lines[0])

    def test_zero_disables_the_check(self):
        summary, lines = self.run_with(500, limit=0)
        self.assertEqual(summary["sent"], 1)
        self.assertEqual(FakeQbit.incomplete_calls, [])

    def test_a_qbittorrent_error_leaves_the_cycle_as_it_is_today(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")), (200, {}, TORRENT))
        FakeQbit.fail_incomplete = True
        with mock.patch.object(CONFIG, "watch_max_incomplete", 10), self.assertLogs("audiobind", level="WARNING") as logs:
            summary = self.cycle()
        self.assertEqual(summary["sent"], 1)
        self.assertEqual(len([m for m in logs.output if "incomplete" in m]), 1)

    def test_a_hold_never_blocks_the_downloaded_flip_or_the_library_match(self):
        self.want(asin="B000000002", title="Other Book")
        self.state.wishlist_set_status("B000000002", "downloading", expect="wanted", torrent_hash="a" * 40)
        FakeQbit.progress_map = {"a" * 40: 1.0}
        self.addCleanup(lambda: setattr(FakeQbit, "progress_map", {}))
        FakeQbit.incomplete_count = 99
        self.fake_tracker()
        with mock.patch.object(CONFIG, "watch_max_incomplete", 10):
            summary = self.cycle()
        self.assertEqual((summary["downloaded"], summary["held"]), (1, 99))
        self.assertEqual(self.row("B000000002")["status"], "downloaded")

    def test_a_dry_run_does_not_ask(self):
        self.want()
        self.fake_tracker(answer(entry(1001, "Project Hail Mary")))
        with mock.patch.object(CONFIG, "watch_max_incomplete", 10), mock.patch.object(CONFIG, "watch_dry_run", True):
            summary = self.cycle()
        self.assertEqual(summary["would_send"], 1)
        self.assertEqual(FakeQbit.incomplete_calls, [])

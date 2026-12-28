import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qsl

from audiobind import abtorrents as abt
from audiobind import config, tracker, watcher, web
from audiobind.state import State


class Contract(unittest.TestCase):
    def test_articles(self):
        for word in ("The", "An", "A", "In", "Or", "On"):
            self.assertEqual(abt.title_for_search(word + " Long  Way"), "Long%Way")
        for title in ("the Book", "THE Book", "Theodore", "A-Team", "On: Earth", "Beyond The Sea"):
            self.assertEqual(abt.title_for_search(title), title.replace(" ", "%"))

    def test_form(self):
        self.assertEqual(abt.build_search("x", " The Last\tWord ", "A B"),
                         [("apikey", "x"), ("title", "Last%Word"), ("author", "A B"),
                          ("parent", "1"), ("subtitle", ""), ("narrator", "")])

    def test_shapes(self):
        rows = [None, {}, {"id": "x"}, {"torrent_id": "17", "title": "One", "author": "Ann",
                "narrators": ["Pat"], "series_info": {"2": ["Books", "3"]}, "size_bytes": "120",
                "added_at": "today", "format": "mp3", "catname": "Audio", "seeds": "9"}]
        for payload in [rows] + [{key: rows} for key in ("data", "results", "torrents", "rows", "items")]:
            result, = abt.parse_search(payload)
            self.assertEqual((result.tid, result.name, result.authors, result.narrators, result.series),
                             ("17", "One", ["Ann"], ["Pat"], [("Books", "3")]))
            self.assertEqual((result.size, result.added, result.filetype, result.category, result.seeders),
                             ("120", "today", "mp3", "Audio", 9))

    def test_empty_and_odd(self):
        for value in ("", None, [], {}, 42, {"items": "oops"}, [False, {"id": []}]):
            self.assertEqual(abt.parse_search(value), [])

    def test_paths(self):
        base = "https://example.org"
        self.assertEqual(abt.download_url(base, "/download.php", 7, "x"), base + "/download.php")
        self.assertEqual(abt.download_url(base, "/get/{id}?k={apikey}", 7, "a&b"), base + "/get/7?k=a%26b")
        for path in ("//elsewhere", "/{unknown}", "http://host"):
            with self.assertRaises(ValueError):
                config.WATCHER_TEXT_CHECKS["abt_download_path"][1](path)

    def test_refused_and_echo(self):
        for body in (b'{"error":"Invalid access secret"}', b'bad secret', b'[{"id":1,"title":"secret"}]'):
            transport = mock.Mock(return_value=(200, {}, body))
            client = abt.AbtClient("https://example.org", "secret", transport=transport)
            answer = client.test_search("Book", "Author")
            self.assertNotIn("secret", json.dumps(answer))
            self.assertEqual(answer["ok"], body.startswith(b"["))
            transport.assert_called_once()
            with self.assertRaises(tracker.TrackerError):
                client._request("POST", "https://example.org/other")
            transport.assert_called_once()

    def test_env(self):
        with mock.patch.dict(os.environ, {"ABT_ENABLED": "true", "ABT_APIKEY": "private-value"}):
            cfg = config.Config.from_env()
            self.assertTrue(cfg.abt_enabled)
            self.assertNotIn("private-value", repr(cfg))
            self.assertEqual(cfg.abt_url, "https://usefultrash.net")
            self.assertEqual(cfg.abt_download_path, "/download.php")
        with self.assertRaises(ValueError):
            config.WATCHER_TEXT_CHECKS["abt_url"][1]("https://example.org/path")


class Settings(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = State(Path(folder.name))
        self.addCleanup(self.state.close)
        self.addCleanup(setattr, config, "_EFFECTIVE", config._EFFECTIVE)
        self.handler = mock.Mock(state=self.state)
        self.handler._read_json.return_value = {}
        self.save(abt_enabled="on", abt_apikey="private-value", abt_url="https://example.org")

    def save(self, **values):
        config.save_settings(self.state, values)
        config.set_effective(self.state)

    def test_binding_and_render(self):
        page = web.render_settings_panel(self.state, "watcher")
        self.assertIn("ABTorrents", page)
        self.assertIn("ab-second-test", page)
        self.assertNotIn("private-value", page)
        public = web.public_settings(config.settings_effective(config.ABT_SETTING_KEYS))
        self.assertNotIn("private-value", json.dumps(public))
        self.assertTrue(public["abt_apikey"])
        self.save(abt_url="https://example.org:8443")
        self.assertTrue(config.secret_withheld("abt_apikey"))
        self.assertIn('placeholder="not set"', web._second_source())
        self.save(abt_enabled="off")
        self.assertNotIn("ABTorrents", web.render_settings_panel(self.state, "watcher"))
        self.assertFalse(abt.test_saved(self.state)["ok"])

    def test_one_search(self):
        with mock.patch.object(tracker, "urllib_transport",
                               return_value=(200, {}, b'[{"id":1,"name":"Dune"}]')) as send:
            web.Handler._handle_watcher_test_inner(self.handler, "abt")
        send.assert_called_once()
        method, url, data, headers, _ = send.call_args.args
        self.assertEqual((method, url), ("POST", "https://example.org/api/search.php"))
        self.assertNotIn("Cookie", headers)
        self.assertEqual(parse_qsl(data.decode(), keep_blank_values=True),
                         abt.build_search("private-value", "Dune", "Frank Herbert"))
        self.assertEqual(json.loads(self.handler._send.call_args.args[1]),
                         {"ok": True, "message": "1 results, first: Dune"})

    def test_guard(self):
        with mock.patch.object(config.CONFIG, "tracker_home_ip", "192.0.2.1"), \
                mock.patch.object(watcher.WATCHER, "_egress_guard", return_value=("blocked", "", "")), \
                mock.patch.object(tracker, "urllib_transport") as send:
            self.assertFalse(abt.test_saved(self.state)["ok"])
            send.assert_not_called()

    def test_save_keeps_blank_key_and_withholds_on_move(self):
        with mock.patch.object(watcher.WATCHER, "settings_changed"):
            for url, expected in (("https://example.org/", True), ("https://new.example.org", False)):
                self.handler._read_json.return_value = {"settings": {"abt_url": url, "abt_apikey": ""}}
                web.Handler._handle_settings(self.handler)
                status, body, _ = self.handler._send.call_args.args
                self.assertEqual(status, 200)
                self.assertNotIn(b"private-value", body)
                self.assertEqual(json.loads(body)["abt_key_set"], expected)
                self.assertEqual(bool(config.effective_val("abt_apikey")), expected)

    def test_container_key_is_bound_before_first_address_edit(self):
        with mock.patch.multiple(config.CONFIG, abt_url="https://origin.example", abt_apikey="from-env"):
            self.save(abt_url=None, abt_apikey=None)
            self.assertEqual(config.setting_effective("abt_apikey"), "from-env")
            self.save(abt_url="https://elsewhere.example")
            self.assertEqual(config.setting_effective("abt_apikey"), "")

"""The guide's buttons must never hang silently.

These are string and shape assertions on the served JavaScript. There is no JS runtime in the suite, so none
of them runs the timeout; they pin the helper, the 20 second constant, the three distinct messages and, above
all, that no call in the guide or the Watcher card can bypass the helper again.
"""

import re
import unittest

from audiobind import web

try:
    from pageassets import inline_assets
except ImportError:
    from tests.pageassets import inline_assets

try:
    from test_wizard_entry import WATCHER_TAB, EntryCase
except ImportError:
    from tests.test_wizard_entry import WATCHER_TAB, EntryCase

BARE_FETCH = re.compile(r"(?<![\w.$])fetch\s*\(")


def body_of(script: str, name: str) -> str:
    """The text of ``function name(...) {...}`` up to the next top-level function or the end of the script."""
    start = script.find(f"function {name}(")
    if start < 0:
        raise AssertionError(f"function {name}() is not in the script")
    rest = script[start + 1:]
    nxt = re.search(r"\n(?:function |\(function|// )", rest)
    return script[start:start + 1 + (nxt.start() if nxt else len(rest))]


def message_literals(script: str, name: str) -> list[str]:
    joined = re.sub(r"'\s*\+\s*'", "", body_of(script, name))  # 'a ' + 'b' is one message
    return re.findall(r"'([^'\n]*)'", joined)


class TestTheHelper(unittest.TestCase):
    def test_one_helper_exists_and_the_timeout_is_twenty_seconds(self):
        nav = web.NAV_SCRIPT
        self.assertIn("function abFetchTimed(", nav)
        self.assertRegex(nav, r"const AB_FETCH_TIMEOUT_MS = 20000;")

    def test_it_aborts_through_an_abort_controller_and_clears_its_timer_in_a_finally(self):
        helper = body_of(web.NAV_SCRIPT, "abFetchTimed")
        self.assertIn("new AbortController()", helper)
        self.assertRegex(helper, r"setTimeout\(.*\bAB_FETCH_TIMEOUT_MS\)")
        self.assertRegex(helper, r"\.finally\(\s*\(\)\s*=>\s*clearTimeout\(")
        self.assertIn("signal:", helper)

    def test_it_reads_the_body_inside_the_timed_window(self):
        # a server that sends headers and then stalls must also end in a rejection
        helper = body_of(web.NAV_SCRIPT, "abFetchTimed")
        self.assertLess(helper.index(".json()"), helper.index("clearTimeout("))

    def test_it_is_the_only_bare_fetch_in_the_navigation_script_it_sits_in(self):
        helper = body_of(web.NAV_SCRIPT, "abFetchTimed")
        self.assertEqual(len(BARE_FETCH.findall(helper)), 1)

    def test_a_timeout_is_told_apart_from_a_network_error(self):
        helper = body_of(web.NAV_SCRIPT, "abFetchTimed")
        self.assertIn("abKind", helper)
        self.assertIn("'timeout'", helper)
        self.assertIn("'network'", helper)


class TestEveryCallGoesThroughIt(unittest.TestCase):
    def test_no_bare_fetch_is_left_in_the_wizard_script(self):
        self.assertEqual(BARE_FETCH.findall(web.WIZARD_SCRIPT), [],
                         "every call in the guide goes through abFetchTimed")

    def test_the_wizard_script_has_no_second_post_helper_with_the_old_shape(self):
        self.assertNotIn("XMLHttpRequest", web.WIZARD_SCRIPT)
        self.assertIn("abFetchTimed('/api/setup/downloading'", web.WIZARD_SCRIPT)
        self.assertEqual(web.WIZARD_SCRIPT.count("abFetchTimed('/api/settings'"), 2,
                         "step 2 and step 4 save through the helper")

    def test_the_watcher_cards_dismiss_goes_through_it(self):
        dismiss = body_of(web.WATCHER_SCRIPT, "abWizardDismiss")
        self.assertEqual(BARE_FETCH.findall(dismiss), [])
        self.assertIn("abFetchTimed('/api/setup/downloading'", dismiss)

    def test_every_button_function_of_the_guide_uses_it_and_gives_the_button_back(self):
        for name in ("abWizardMode", "abWizardClientTest", "abWizardClientContinue", "abWizardAddress",
                     "abWizardTrackerTest", "abWizardTrackerContinue"):
            body = body_of(web.WIZARD_SCRIPT, name)
            self.assertIn("abBusy(", body, f"{name} disables its button while it waits")
            self.assertIn("abFetchProblem(", body, f"{name} says why when the request gives up")
            self.assertRegex(body, r"abBusy\([^)]*,\s*false\)", f"{name} enables the button again")
        dismiss = body_of(web.WATCHER_SCRIPT, "abWizardDismiss")
        self.assertIn("abBusy(", dismiss)
        self.assertIn("abFetchProblem(", dismiss)
        self.assertRegex(dismiss, r"abBusy\([^)]*,\s*false\)")

    def test_the_two_saves_and_the_post_helper_report_through_the_same_helper(self):
        for name in ("abWizPost", "abWizSave", "abWizTrackerSave"):
            self.assertIn("abFetchTimed(", body_of(web.WIZARD_SCRIPT, name), name)

    def test_the_old_catch_all_text_is_gone_from_the_guide(self):
        self.assertNotIn("could not reach Audiobind'", web.WIZARD_SCRIPT)
        self.assertNotIn("could not reach Audiobind'", body_of(web.WATCHER_SCRIPT, "abWizardDismiss"))


class TestThreeDifferentMessages(unittest.TestCase):
    def messages(self):
        timeout = " ".join(m for m in message_literals(web.NAV_SCRIPT, "abFetchProblem") if "20 seconds" in m)
        network = " ".join(m for m in message_literals(web.NAV_SCRIPT, "abFetchProblem")
                           if m.startswith("Could not reach Audiobind"))
        http = " ".join(m for m in message_literals(web.NAV_SCRIPT, "abHttpProblem") if "HTTP" in m)
        return timeout, network, http

    def test_the_three_messages_exist_and_differ(self):
        timeout, network, http = self.messages()
        for text in (timeout, network, http):
            self.assertTrue(text, "a message is missing")
        self.assertEqual(len({timeout, network, http}), 3)

    def test_the_timeout_message_says_no_answer_after_20_seconds_and_that_the_change_is_unknown(self):
        timeout, _network, _http = self.messages()
        self.assertIn("No answer from Audiobind after 20 seconds", timeout)
        self.assertIn("may or may not have been saved", timeout)
        self.assertIn("check", timeout.lower())
        self.assertIn("before pressing this a second time", timeout)

    def test_the_timeout_message_claims_neither_failure_nor_success(self):
        timeout, _network, _http = self.messages()
        for word in ("failed", "not saved", "was saved", "did not work", "success", "worked", "could not"):
            self.assertNotIn(word, timeout.lower(), word)

    def test_the_http_message_reports_the_status_and_prefers_the_servers_own_words(self):
        helper = body_of(web.NAV_SCRIPT, "abHttpProblem")
        self.assertIn("res.body.error", helper)
        self.assertIn("res.status", helper)

    def test_no_apostrophe_can_end_up_inside_a_served_string(self):
        for name in ("abFetchTimed", "abFetchProblem", "abHttpProblem", "abBusy"):
            self.assertNotIn("\\'", body_of(web.NAV_SCRIPT, name), name)
            for text in message_literals(web.NAV_SCRIPT, name):
                self.assertNotIn("’", text)

    def test_nothing_in_the_helper_names_a_tracker_site(self):
        helper = "".join(body_of(web.NAV_SCRIPT, n) for n in
                         ("abFetchTimed", "abFetchProblem", "abHttpProblem", "abBusy"))
        self.assertNotRegex(helper.lower(), r"myanonamouse|\bmam\b")


class TestTheServedPages(EntryCase):
    def test_the_guide_and_the_watcher_tab_both_carry_the_helper_once(self):
        for path in ("/setup/downloading?step=1", WATCHER_TAB):
            page = inline_assets(self.get(path)[1])
            self.assertEqual(page.count("function abFetchTimed("), 1, path)
            self.assertEqual(page.count("const AB_FETCH_TIMEOUT_MS = 20000;"), 1, path)

    def test_the_guide_page_has_no_label_that_starts_as_saving(self):
        page = self.get("/setup/downloading?step=1")[1]
        self.assertNotIn(">saving...<", page)


if __name__ == "__main__":
    unittest.main()

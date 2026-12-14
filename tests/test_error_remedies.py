"""Every message an operator can see ends with something they can do about it.

An error that says only what broke leaves the operator with nothing to try - which is how "Could not
reach Audiobookshelf." cost a whole round of address guessing when the answer was a different address.
So each message in a handler must either contain a next step, or be listed below as a protocol-level
refusal that a correct page never sends. A new message that is in neither list fails this test, which
forces the author to make that decision deliberately instead of shipping a dead end.
"""

import ast
import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent

#: Verbs that tell the operator what to do next. Deliberately broad - "copy" for an ASIN,
#: "reload" for a stale page, "press" for a button.
NEXT_STEP = ("press", "check", "try", "retry", "reload", "open", "turn off", "turn on", "wait",
             "choose", "pick", "paste", "make", "use", "give", "run", "add", "set ", "delete",
             "sign in", "create", "replace", "stop", "close", "fix", "contact", "match", "copy",
             "shorten", "confirm", "release", "clear", "unlock", "lock", "cancel")

#: Refusals a correct page never sends: the client broke the protocol. An operator cannot act on
#: these, and dressing them up as advice would be a lie. Anything here must stay unreachable from
#: the rendered page - if one ever shows up in a screenshot, that is a bug in the page, not a
#: wording problem.
INTERNAL = {
    "bad Content-Length",
    "request body too large",
    "bad request",
    "the body must be a JSON object",
    "settings must be an object",
    "unknown action",
    "unknown setting",
    "unknown tile",
    "bad sort",
    "value must be true or false",  # P1-1: the page's switches always send a JSON boolean
    'send "missing": "all" with a series',
    "source path escapes library root",
    "output path escapes output root",
    "confirmation required",
}


def handler_messages(source: str) -> set[str]:
    """Every literal served as an `error` value, whether a JSON dict or pre-encoded bytes."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, bytes):
            try:
                body = json.loads(node.value.decode())
            except Exception:
                continue
            if isinstance(body, dict) and isinstance(body.get("error"), str):
                found.add(body["error"])
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if (isinstance(key, ast.Constant) and key.value == "error"
                        and isinstance(value, ast.Constant) and isinstance(value.value, str)):
                    found.add(value.value)
    return found


class RemedyTests(unittest.TestCase):
    def setUp(self):
        self.messages = handler_messages((ROOT / "audiobind" / "web.py").read_text())

    def test_the_scan_finds_the_messages_at_all(self):
        # A refactor that moves the handlers elsewhere must not make this test vacuously silent.
        self.assertGreater(len(self.messages), 30)

    def test_every_message_either_has_a_next_step_or_is_declared_internal(self):
        dead_ends = sorted(message for message in self.messages
                           if message not in INTERNAL
                           and not any(verb in message.lower() for verb in NEXT_STEP))
        self.assertEqual(dead_ends, [], "these errors leave the operator with nothing to do: "
                                        + "; ".join(dead_ends))

    def test_the_internal_list_holds_no_message_that_went_away(self):
        stale = sorted(INTERNAL - self.messages)
        self.assertEqual(stale, [], f"declared internal but no handler sends them: {stale}")

    def test_a_dead_daemon_says_what_to_check(self):
        script = (ROOT / "audiobind" / "web.py").read_text()
        self.assertIn("const AB_DOWN = 'Could not reach the daemon. Check the Audiobind container",
                      script)
        # and no call site went back to the bare sentence
        self.assertNotIn("abToast('could not reach the daemon')", script)

    def test_a_session_that_ended_tells_you_to_sign_in(self):
        self.assertIn("Your session has ended. Sign in again to continue.", self.messages)

    def test_the_audiobookshelf_failure_names_the_working_address(self):
        from audiobind import absscan
        self.assertIn("172.17.0.1", absscan.VIA_HOST)
        self.assertIn("blocks the LAN", absscan.VIA_HOST)


if __name__ == "__main__":
    unittest.main()

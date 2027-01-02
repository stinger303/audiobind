"""A real web server on an ephemeral port, against throwaway library/output/state dirs."""

import json
import pathlib
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from dataclasses import replace

from audiobind import auth as auth_mod
from audiobind import discover, pipeline, web
from audiobind.config import CONFIG
from audiobind.control import CONTROL
from audiobind.state import State
from audiobind.units import find_unit

#: the account seed_account() creates (cheap PBKDF2 rounds: these tests are not about hashing)
TEST_USER = "tester"
TEST_PASSWORD = "test-password-123"


class _SessionCookie(urllib.request.BaseHandler):
    """Adds the signed-in session cookie to every urllib request that brings no credentials
    of its own (a test that sets Cookie or Authorization keeps exactly what it set)."""

    handler_order = 100

    def __init__(self, cookie: str):
        self.cookie = cookie

    def http_request(self, req):
        if not req.has_header("Cookie") and not req.has_header("Authorization"):
            req.add_unredirected_header("Cookie", self.cookie)
            # P2-3: a browser always says where a POST came from, and the server refuses a
            # cookie-authenticated POST that does not - so this stand-in for a browser does too
            if req.data is not None and not req.has_header("Origin") and not req.has_header("Referer"):
                req.add_unredirected_header("Origin", f"http://{req.host}")
        return req


def seed_account(state, username: str = TEST_USER, password: str = TEST_PASSWORD) -> str:
    """Create the account and a signed-in session; returns the Cookie header value.

    Since 0.16.0-dev2 a fresh database sends every page to /setup, so a test that just wants
    to talk to the app signs in first, exactly like a browser that has finished setup."""
    if not state.has_credentials():
        state.create_credentials(username, auth_mod.hash_password(password, iterations=1000))
    sid = auth_mod.SESSIONS.create(state.credentials_version())
    return f"{auth_mod.COOKIE_NAME}={sid}"


def sign_in_urllib(state) -> str:
    """seed_account() + make plain urllib.request.urlopen() carry the cookie. Undo with
    sign_out_urllib() in tearDown."""
    cookie = seed_account(state)
    urllib.request.install_opener(urllib.request.build_opener(_SessionCookie(cookie)))
    return cookie


def sign_out_urllib() -> None:
    urllib.request.install_opener(None)


class LiveServerCase(unittest.TestCase):
    #: sign in with a seeded account (False: start from a fresh DB with nobody signed in)
    signed_in = True

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.lib = self.root / "library"
        self.out = self.root / "output"
        self.lib.mkdir()
        self.out.mkdir()
        self.state = State(self.root / "state")
        self.addCleanup(setattr, CONFIG, "state_dir", CONFIG.state_dir)
        CONFIG.state_dir = self.root / "state"
        # QUEUE-DEPTH: a manual action left running or waiting by an earlier test holds no slot here
        # (the old per-test semaphore re-creation gave the same isolation)
        web.MANUAL_QUEUE.reset()
        # F11: /api/discover/search runs in discover.JOBS, which joins a search finished a moment ago - an
        # earlier test's "weir" (against its own state) must not answer this one's
        saved_jobs, discover.JOBS = discover.JOBS, discover.SearchJobs()
        self.addCleanup(setattr, discover, "JOBS", saved_jobs)
        fresh_jobs = discover.JOBS
        self.addCleanup(
            lambda: fresh_jobs._pool and fresh_jobs._pool.shutdown(wait=False, cancel_futures=True))
        self.saved = (CONFIG.library_root, CONFIG.output_root, CONFIG.web_port)
        CONFIG.library_root, CONFIG.output_root = self.lib, self.out
        CONFIG.web_port = 0
        self.server = web.serve(self.state)
        self.base = "http://127.0.0.1:%d" % CONFIG.web_port
        self.cookie = sign_in_urllib(self.state) if self.signed_in else ""

    #: how long a handler may keep running after its response has been read (AB-TEST-CLAIM-LEAK)
    SETTLE_S = 10.0

    def settle(self, at_most: int = 0) -> None:
        """Wait until the server has at most ``at_most`` handlers still running.

        AB-TEST-CLAIM-LEAK: a handler sends its response and only then unwinds - /api/unit releases
        the delete claim in a ``finally`` after the response is on the wire. A client that reads the
        response and fires the next request at once can find its own previous request still holding
        the claim ("this book is already being deleted"). Same shape as the CX-CONTROL fix: join the
        thread whose late action would otherwise land in the next step."""
        open_now = getattr(self.server, "open_connections", None)
        if open_now is None:
            return
        deadline = time.monotonic() + self.SETTLE_S
        while open_now() > at_most:
            if time.monotonic() > deadline:
                raise AssertionError(f"a request handler was still running {self.SETTLE_S:.0f}s after "
                                     f"its response ({open_now()} open, expected <= {at_most})")
            time.sleep(0.005)

    def tearDown(self):
        sign_out_urllib()
        try:
            self.settle()  # a handler still unwinding would release its claims after the check below
        finally:
            self.server.shutdown()
            self.server.server_close()
            web.Handler.state = None
            auth_mod.SESSIONS.detach()
            CONFIG.library_root, CONFIG.output_root, CONFIG.web_port = self.saved
            self.state.close()
            self.tmp.cleanup()
            # AB-TEST-CLAIM-LEAK: the claim store proves it is empty. Reset first so one leaker
            # fails here, in its own test, instead of 409-ing an unrelated test later in the run.
            left = CONTROL.claims()
            CONTROL.reset_claims()
        if left["deleting"] or left["auditing"]:
            raise AssertionError(f"test left delete/audit claims in CONTROL: {left}")

    def request(self, path, data=None, headers=None, raw=False):
        """(status, body). JSON bodies are decoded unless ``raw``.

        Returns only once the handler that served this request has finished (see settle())."""
        body = data if isinstance(data, bytes) or data is None else json.dumps(data).encode()
        hdrs = {"Content-Type": "application/json"} if headers is None else headers
        req = urllib.request.Request(self.base + path, data=body, headers=hdrs)
        busy = self.server.open_connections() if hasattr(self.server, "open_connections") else 0
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                status, payload = response.status, response.read()
        except urllib.error.HTTPError as exc:
            status, payload = exc.code, exc.read()
            exc.close()
        self.settle(busy)
        if raw:
            return status, payload
        return status, json.loads(payload or b"{}")

    def post(self, payload, path="/api/unit"):
        return self.request(path, payload)


def audited_row(root, row):
    """Give delete fixtures the evidence an audit would have recorded."""
    unit = find_unit(root, [], row.path)
    assert unit is not None, row.path
    detail = json.loads(row.detail or "{}")
    detail.setdefault("source", {})["ownership"] = pipeline.source_ownership(unit)
    return replace(row, detail=json.dumps(detail))


def published_row(row):
    """Give delete fixtures the evidence for their simulated main output."""
    output = pathlib.Path(row.output)
    detail = json.loads(row.detail or "{}")
    detail.setdefault("output", {}).update(
        path=row.output, wrote=[output.name], wrote_id={output.name: pipeline.file_identity(output)}
    )
    return replace(row, detail=json.dumps(detail))

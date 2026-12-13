"""The image health check must run as the app user.

The template drops every capability, including DAC_OVERRIDE, so a root probe cannot open the 0600
database the app user owns and the container reports unhealthy while the app is fine. The Dockerfile
is read as text; the runtime proof (a real container under the template's flags) lives in the report.
"""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOCKERFILE = ROOT / "Dockerfile"


def healthchecks():
    """Every HEALTHCHECK instruction as one string, continuation lines joined."""
    text = DOCKERFILE.read_text().replace("\\\n", " ")
    return [ln.strip() for ln in text.splitlines() if ln.strip().upper().startswith("HEALTHCHECK")]


def probe_command(line):
    """The part after CMD, without the `|| exit 1` tail."""
    cmd = re.split(r"\sCMD\s", line, maxsplit=1)[1]
    return cmd.split("||")[0].strip()


class DockerfileHealthcheckTests(unittest.TestCase):
    def test_there_is_exactly_one_healthcheck(self):
        self.assertEqual(len(healthchecks()), 1)

    def test_probe_runs_through_gosu_as_the_app_user(self):
        self.assertTrue(probe_command(healthchecks()[0]).startswith("gosu audiobind "))

    def test_no_healthcheck_runs_the_bare_command(self):
        for line in healthchecks():
            cmd = probe_command(line)
            self.assertNotEqual(cmd, "audiobind health", line)
            self.assertFalse(cmd.startswith("audiobind "), line)

    def test_probe_is_still_the_health_subcommand(self):
        self.assertEqual(probe_command(healthchecks()[0]), "gosu audiobind audiobind health")

    def test_a_failing_probe_still_fails_the_check(self):
        # a missing gosu exits 127; the tail turns any non-zero exit into an unhealthy container
        self.assertTrue(healthchecks()[0].endswith("|| exit 1"))

    def test_interval_timeout_start_period_and_retries_are_kept(self):
        line = healthchecks()[0]
        for flag in ("--interval=60s", "--timeout=5s", "--start-period=180s", "--retries=3"):
            self.assertIn(flag, line)

    def test_the_user_is_the_one_the_image_creates_and_the_entrypoint_uses(self):
        text = DOCKERFILE.read_text()
        self.assertIn("useradd -m -u 99 -g 99 -s /bin/bash audiobind", text)
        self.assertIn("gosu", text.split("apt-get install", 1)[1].split("\n", 1)[0])
        self.assertIn("audiobind", (ROOT / "entrypoint.sh").read_text())

    def test_the_probe_is_not_given_a_numeric_id(self):
        self.assertIsNone(re.search(r"gosu\s+\d", healthchecks()[0]))


if __name__ == "__main__":
    unittest.main()

"""AB-TEST-CLAIM-LEAK: a delete claim must not outlive the request (or the test) that took it.

The reported failure: test_d1c's legacy-confirmation test got ``409 this book is already being
deleted`` on its second delete, only inside a full-suite run. The claim was its own: /api/unit sends
the first 409 and only then unwinds the writer locks and releases the claim in a ``finally``. Under
full-suite load the client's next request could arrive inside that window. ``end_delete`` is slowed
here so the window is always open, then the real victim test runs in this process.
"""

import io
import time
import unittest
from unittest import mock

from audiobind.control import CONTROL
from tests.test_d1_data_safety import DeleteCase

VICTIM = ("tests.test_d1c_data_safety.Core04cUnknownProvenanceIsNotOwnershipTests."
          "test_legacy_candidates_are_removed_only_after_separate_confirmation")

#: how late the slowed end_delete releases the claim; far wider than any real unwind
UNWIND_S = 0.3


def run(suite) -> unittest.TestResult:
    return unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)


def problems(result) -> list[str]:
    return [tb.strip().splitlines()[-1] for _, tb in result.failures + result.errors]


class AbTestClaimLeakTests(unittest.TestCase):
    def setUp(self):
        self.assertFalse(CONTROL._deleting, "a claim leaked into this test from an earlier one")

    def test_ab_test_claim_leak_a_slow_unwind_does_not_refuse_the_next_delete(self):
        real = CONTROL.end_delete

        def late(rel):
            time.sleep(UNWIND_S)
            real(rel)

        with mock.patch.object(CONTROL, "end_delete", side_effect=late):
            # the first delete in the victim is the leaker; its second delete is the victim
            result = run(unittest.TestLoader().loadTestsFromName(VICTIM))
        deadline = time.monotonic() + 5
        while CONTROL._deleting and time.monotonic() < deadline:  # a pre-fix handler still asleep
            time.sleep(0.05)
        self.assertTrue(result.wasSuccessful(), problems(result))
        self.assertEqual(result.testsRun, 1)

    def test_ab_test_claim_leak_a_leaker_fails_in_its_own_test(self):
        class LeavesAClaim(DeleteCase):  # local: discovery must never run this broken test
            def test_leaks(self):
                self.assertEqual(CONTROL.begin_delete("Leaked/Book"), "")

        result = run(unittest.TestLoader().loadTestsFromTestCase(LeavesAClaim))
        leftover = sorted(CONTROL._deleting)
        CONTROL._deleting.clear()  # keep this test's own failure from spilling over
        self.assertFalse(result.wasSuccessful(), "the leaking test passed: teardown did not check")
        self.assertIn("left delete/audit claims", "\n".join(problems(result)))
        self.assertEqual(leftover, [], "the claim survived teardown into the next test")


if __name__ == "__main__":
    unittest.main()

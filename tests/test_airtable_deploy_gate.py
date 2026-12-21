"""Credential-free tests for the manual-only live operation gate."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from airtable_deploy_gate import authorize, REPOSITORY, REF, CONFIRMATION


class DeploymentGateTests(unittest.TestCase):
    def test_push_never_authorizes_live_work(self):
        self.assertEqual(authorize("push", REPOSITORY, REF, "true", "true", CONFIRMATION), (False, False))

    def test_pull_request_never_authorizes_live_work(self):
        self.assertEqual(authorize("pull_request", REPOSITORY, REF, "true", "true", CONFIRMATION), (False, False))

    def test_manual_default_is_offline(self):
        self.assertEqual(authorize("workflow_dispatch", REPOSITORY, REF, "false", "false"), (False, False))

    def test_unknown_event_offline(self):
        self.assertEqual(authorize("schedule", REPOSITORY, REF, "true", "true", CONFIRMATION), (False, False))

    def test_explicit_sync_only(self):
        self.assertEqual(authorize("workflow_dispatch", REPOSITORY, REF, "true", "false"), (True, False))

    def test_explicit_deployment_with_sync_and_confirmation(self):
        self.assertEqual(authorize("workflow_dispatch", REPOSITORY, REF, "true", "true", CONFIRMATION), (True, True))

    def test_deploy_without_sync_rejected(self):
        with self.assertRaisesRegex(ValueError, "explicit live Airtable sync"):
            authorize("workflow_dispatch", REPOSITORY, REF, "false", "true", CONFIRMATION)

    def test_missing_confirmation_rejected(self):
        with self.assertRaisesRegex(ValueError, "exact confirmation"):
            authorize("workflow_dispatch", REPOSITORY, REF, "true", "true")

    def test_altered_confirmation_rejected(self):
        with self.assertRaisesRegex(ValueError, "exact confirmation"):
            authorize("workflow_dispatch", REPOSITORY, REF, "true", "true", CONFIRMATION.lower())

    def test_noncanonical_repo_rejected(self):
        with self.assertRaisesRegex(ValueError, "canonical repository"):
            authorize("workflow_dispatch", "other/Skygrid", REF, "true")

    def test_nonmain_ref_rejected(self):
        with self.assertRaisesRegex(ValueError, "canonical repository"):
            authorize("workflow_dispatch", REPOSITORY, "refs/heads/dev", "true")

    def test_invalid_boolean_rejected(self):
        with self.assertRaisesRegex(ValueError, "Invalid Boolean"):
            authorize("workflow_dispatch", REPOSITORY, REF, "yes", "false")


if __name__ == "__main__":
    unittest.main()

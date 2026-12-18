import importlib.util
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("drill", Path(__file__).with_name("auto-drill.py"))
drill = importlib.util.module_from_spec(spec)
spec.loader.exec_module(drill)


class ProviderDrillTests(unittest.TestCase):
    def ecs(self, **overrides):
        state = dict(status="ACTIVE", desiredCount=2, runningCount=2, pendingCount=0,
                     deployments=[{"status": "PRIMARY", "rolloutState": "COMPLETED"}])
        state.update(overrides)
        return {"services": [state], "failures": []}

    def test_aws_health(self):
        self.assertEqual(drill.aws_status(self.ecs())[0], "healthy")
        self.assertEqual(drill.aws_status(self.ecs(runningCount=1))[0], "degraded")
        self.assertEqual(drill.aws_status(self.ecs(runningCount=0))[0], "down")
        self.assertEqual(drill.aws_status(self.ecs(desiredCount=0, runningCount=0))[0], "down")
        self.assertEqual(drill.aws_status(self.ecs(deployments=[]))[0], "unknown")
        self.assertEqual(drill.aws_status({"services": [], "failures": ["MISSING"]})[0], "unknown")

    def test_azure_health(self):
        base = {"state": "Running", "enabled": True, "availabilityState": "Normal"}
        self.assertEqual(drill.azure_status(base)[0], "healthy")
        self.assertEqual(drill.azure_status(dict(base, state="Stopped"))[0], "down")
        self.assertEqual(drill.azure_status(dict(base, availabilityState="Limited"))[0], "degraded")
        self.assertEqual(drill.azure_status(dict(base, availabilityState=None))[0], "unknown")

    def test_fail_closed_and_simulation(self):
        self.assertEqual(drill.recommend("healthy", "healthy", False), "primary")
        self.assertEqual(drill.recommend("healthy", "healthy", True), "fallback")
        for standby in ("down", "degraded", "unknown"):
            self.assertEqual(drill.recommend("healthy", standby, True), "manual_review")
            self.assertEqual(drill.recommend("down", standby, False), "manual_review")
        self.assertEqual(drill.recommend("unknown", "healthy", False), "manual_review")
        self.assertEqual(drill.recommend("down", "healthy", False), "fallback")
        self.assertEqual(drill.recommend("degraded", "healthy", False), "fallback")

    def test_aggregate_samples(self):
        def status(*items):
            return drill.aggregate([{"status": s} for s in items])
        self.assertEqual(status("healthy", "healthy", "healthy"), "healthy")
        self.assertEqual(status("healthy", "down", "healthy"), "degraded")
        self.assertEqual(status("down", "down", "down"), "down")
        self.assertEqual(status("unknown", "healthy", "healthy"), "unknown")

    def test_unconfigured_never_calls_provider(self):
        with patch.object(drill.subprocess, "run") as mock:
            self.assertEqual(drill.probe("aws_ecs", {})["status"], "unknown")
            self.assertEqual(drill.probe("azure_app_service", {})["status"], "unknown")
            mock.assert_not_called()

    def test_azure_cli_query_and_timeout(self):
        env = {"DRILL_AZURE_RESOURCE_GROUP": "private-group",
               "DRILL_AZURE_APP_NAME": "private-app", "DRILL_AZURE_AUTH": "success"}
        data = {"state": "Running", "enabled": True, "availabilityState": "Normal"}
        with patch.object(drill.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(data), "")) as mock:
            sample = drill.probe("azure_app_service", env)
            self.assertEqual(sample["status"], "healthy")
            self.assertEqual(mock.call_args.args[0][:3], ["az", "webapp", "show"])
            self.assertNotIn("private-", json.dumps(sample))
        with patch.object(drill.subprocess, "run", side_effect=subprocess.TimeoutExpired("az", 25)):
            self.assertEqual(drill.probe("azure_app_service", env)["status"], "unknown")

    def test_cli_read_only_and_sanitized(self):
        env = {"DRILL_AWS_REGION": "us-east-1", "DRILL_AWS_CLUSTER": "private-cluster",
               "DRILL_AWS_SERVICE": "private-service", "DRILL_AWS_AUTH": "success"}
        result = subprocess.CompletedProcess([], 0, json.dumps(self.ecs()), "")
        with patch.object(drill.subprocess, "run", return_value=result) as mock:
            sample = drill.probe("aws_ecs", env)
            self.assertEqual(sample["status"], "healthy")
            self.assertEqual(mock.call_args.args[0][:3], ["aws", "ecs", "describe-services"])
            self.assertNotIn("private-", json.dumps(sample))
        failed = subprocess.CompletedProcess([], 1, "", "private error details")
        with patch.object(drill.subprocess, "run", return_value=failed):
            sample = drill.probe("aws_ecs", env)
            self.assertEqual(sample["status"], "unknown")
            self.assertNotIn("private", json.dumps(sample))


if __name__ == "__main__":
    unittest.main()

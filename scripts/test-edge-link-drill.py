import hashlib
import hmac
import importlib.util
from datetime import datetime, timezone, timedelta
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("edge", Path(__file__).with_name("edge-link-drill.py"))
edge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(edge)


class LinkDrillTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        self.key = "synthetic-test-key-" * 3
        self.policy = {"site": "local-test", "workload": "emergency_telemetry", "routes": [
            {"id": name, "transport": name, "authorized": True, "full_data_approved": True}
            for name in ("wifi_mesh", "isp", "lorawan", "cellular", "satellite")]}
        self.payload = {"schema": 1, "site": "local-test", "workload": "emergency_telemetry",
                        "issued_at": self.now.isoformat(), "routes": [
            {"id": name, "transport": name, "observed_at": self.now.isoformat(),
             "sent": 20, "delivered": 20, "median_latency_ms": 25, "path_verified": True,
             "mesh_verified": True} for name in ("wifi_mesh", "isp", "lorawan", "cellular", "satellite")]}

    def envelope(self):
        return {"payload": self.payload, "hmac_sha256": hmac.new(self.key.encode(), edge.canonical(self.payload), hashlib.sha256).hexdigest()}

    def check(self, simulate=False):
        return edge.evaluate(self.policy, self.envelope(), self.key, self.now, simulate)

    def test_preferred_cellular_and_simulated_mesh(self):
        self.assertEqual(self.check()["priority"], ["cellular", "wifi_mesh", "isp", "lorawan", "satellite", "bluetooth_mesh"])
        self.assertEqual(self.check()["selected_transport"], "cellular")
        self.assertEqual(self.check(True)["selected_transport"], "wifi_mesh")

    def test_degraded_cellular_falls_back_to_mesh(self):
        self.payload["routes"][3]["delivered"] = 10
        self.assertEqual(self.check()["selected_transport"], "wifi_mesh")
        self.payload["routes"][0]["path_verified"] = False
        self.assertEqual(self.check()["selected_transport"], "isp")

    def test_only_verified_mesh_and_isp_then_lora(self):
        self.payload["routes"][3]["path_verified"] = False
        self.payload["routes"][0]["mesh_verified"] = False
        self.assertEqual(self.check()["selected_transport"], "isp")
        self.payload["routes"][1]["delivered"] = 10
        self.assertEqual(self.check()["selected_transport"], "lorawan")

    def test_lora_cannot_carry_full_data(self):
        self.policy["workload"] = self.payload["workload"] = "full_data"
        self.payload["routes"][0]["delivered"] = self.payload["routes"][1]["delivered"] = 0
        self.payload["routes"][3]["path_verified"] = False
        self.assertEqual(self.check()["selected_transport"], "satellite")
        self.assertEqual(self.check()["routes"][2]["status"], "ineligible")

    def test_stale_tampered_or_missing_evidence_hold(self):
        self.assertEqual(edge.evaluate(None, None, None, self.now)["status"], "hold")
        envelope = self.envelope()
        self.payload["routes"][0]["delivered"] = 0
        self.assertEqual(edge.evaluate(self.policy, envelope, self.key, self.now)["status"], "hold")
        self.payload["issued_at"] = (self.now - timedelta(minutes=16)).isoformat()
        self.assertEqual(self.check()["status"], "hold")

    def test_mqtt_is_overlay_and_must_be_verified_if_required(self):
        self.payload["routes"][3]["path_verified"] = False
        self.policy["routes"][0]["mqtt_required"] = True
        self.assertEqual(self.check()["selected_transport"], "isp")
        self.payload["routes"][0]["mqtt_delivery_verified"] = True
        self.assertEqual(self.check()["selected_transport"], "wifi_mesh")
        self.assertNotIn("mqtt", edge.ORDER)

    def test_unauthorized_and_malformed_routes_are_not_selected(self):
        self.payload["routes"][3]["path_verified"] = False
        self.policy["routes"][0]["authorized"] = False
        self.payload["routes"][1]["median_latency_ms"] = 10**1000
        self.assertEqual(self.check()["selected_transport"], "lorawan")
        self.payload["routes"].append(self.payload["routes"][2].copy())
        self.assertEqual(self.check()["status"], "hold")

    def test_no_unverified_fallback(self):
        for sample in self.payload["routes"][1:]:
            sample["path_verified"] = False
        self.assertEqual(self.check(True)["status"], "hold")

    def test_within_tier_delivery_precedes_latency(self):
        self.payload["routes"][3]["path_verified"] = False
        self.policy["routes"].append({"id": "second_isp", "transport": "isp", "authorized": True})
        self.payload["routes"][0]["path_verified"] = False
        self.payload["routes"][1]["delivered"] = 19
        self.payload["routes"].append({**self.payload["routes"][1], "id": "second_isp",
                                      "delivered": 20, "median_latency_ms": 100})
        self.assertEqual(self.check()["selected_route"], 6)


if __name__ == "__main__":
    unittest.main()

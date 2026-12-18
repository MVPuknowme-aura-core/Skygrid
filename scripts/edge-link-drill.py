#!/usr/bin/env python3
"""Rank authorized communications paths using fresh, authenticated collector evidence."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re

ORDER = ("wifi_mesh", "isp", "lorawan", "cellular", "satellite", "bluetooth_mesh")
SMALL_ONLY = {"lorawan", "bluetooth_mesh"}
WORKLOADS = {"emergency_telemetry", "full_data"}
MAX_AGE_SECONDS = 900
MIN_SAMPLES = 3
MIN_DELIVERY = 0.95


def canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("utf-8")


def fresh(value, now):
    try:
        observed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return observed.tzinfo is not None and 0 <= (now - observed).total_seconds() <= MAX_AGE_SECONDS
    except (AttributeError, TypeError, ValueError):
        return False


def valid_id(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value))


def evaluate(policy, envelope, key, now, simulate=False):
    report = {"mode": "advisory_simulation" if simulate else "advisory_observation",
              "priority": list(ORDER), "status": "hold", "selected_transport": None,
              "selected_route": None, "routes": [], "reason": "evidence_unverified",
              "proof_scope": "authenticated collector observations; not actual switching or delivery guarantee"}
    if not isinstance(policy, dict) or not isinstance(envelope, dict) or not isinstance(key, str) or len(key.encode()) < 32:
        return report
    payload, signature = envelope.get("payload"), envelope.get("hmac_sha256")
    if not isinstance(payload, dict) or not isinstance(signature, str):
        return report
    try:
        expected = hmac.new(key.encode(), canonical(payload), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return report
    except (TypeError, ValueError):
        return report
    workload, site = policy.get("workload"), policy.get("site")
    if (not isinstance(workload, str) or workload not in WORKLOADS or not valid_id(site)
            or payload.get("site") != site or type(payload.get("schema")) is not int or payload.get("schema") != 1
            or payload.get("workload") != workload or not fresh(payload.get("issued_at"), now)):
        return report
    configured, evidence = policy.get("routes"), payload.get("routes")
    if not isinstance(configured, list) or not isinstance(evidence, list):
        return report
    if not all(isinstance(item, dict) and valid_id(item.get("id")) for item in configured + evidence):
        return report
    policy_ids = [r["id"] for r in configured]
    evidence_ids = [r["id"] for r in evidence]
    if len(set(policy_ids)) != len(policy_ids) or len(set(evidence_ids)) != len(evidence_ids):
        return report
    observed = {r["id"]: r for r in evidence}
    eligible = []
    for route in configured:
        medium = route.get("transport")
        if not isinstance(medium, str) or medium not in ORDER or route.get("authorized") is not True:
            continue
        sample = observed.get(route["id"], {})
        # Route IDs stay out of the public artifact; the local policy maps the route index.
        entry = {"route_index": policy_ids.index(route["id"]) + 1, "transport": medium,
                 "status": "unknown", "reason": "missing_or_stale_evidence"}
        report["routes"].append(entry)
        if workload == "full_data" and (medium in SMALL_ONLY or route.get("full_data_approved") is not True):
            entry.update(status="ineligible", reason="workload_not_approved_on_link")
            continue
        if (sample.get("transport") != medium or not fresh(sample.get("observed_at"), now)
                or sample.get("path_verified") is not True):
            continue
        # Wi-Fi association is not proof of mesh; the collector must verify mesh participation.
        if medium in {"wifi_mesh", "bluetooth_mesh"} and sample.get("mesh_verified") is not True:
            entry["reason"] = "mesh_not_verified"
            continue
        # MQTT is an optional delivery overlay over an authorized transport, never a separate route.
        if route.get("mqtt_required") is True and sample.get("mqtt_delivery_verified") is not True:
            entry["reason"] = "mqtt_delivery_not_verified"
            continue
        sent, delivered = sample.get("sent"), sample.get("delivered")
        latency = sample.get("median_latency_ms")
        if (type(sent) is not int or type(delivered) is not int or not MIN_SAMPLES <= sent <= 10000
                or not 0 <= delivered <= sent or type(latency) not in (int, float)
                or not 0 <= latency <= 86400000 or not math.isfinite(latency)):
            entry["reason"] = "invalid_delivery_observations"
            continue
        ratio = delivered / sent
        entry.update(samples=sent, delivered=delivered, delivery_ratio=round(ratio, 4),
                     median_latency_ms=latency,
                     status="healthy" if ratio >= MIN_DELIVERY else "degraded",
                     reason="verified_delivery" if ratio >= MIN_DELIVERY else "delivery_below_threshold")
        if ratio >= MIN_DELIVERY:
            eligible.append((ORDER.index(medium), -ratio, latency, entry["route_index"], entry))
    # Preserve the requested preferred transport ladder, rank alternatives within a tier
    # by observed delivery and latency; failing/stale links are never eligible.
    eligible.sort(key=lambda item: item[:4])
    if simulate and eligible:
        excluded = eligible.pop(0)[4]
        report["simulated_failed_route_index"] = excluded["route_index"]
    report["eligible_route_indices"] = [item[4]["route_index"] for item in eligible]
    if eligible:
        selected = eligible[0][4]
        report.update(status="candidate_verified", selected_transport=selected["transport"],
                      selected_route=selected["route_index"], reason="advisory_route_only")
    else:
        report["reason"] = "no_verified_eligible_route"
    return report


def load_input(name):
    value = os.environ.get(name, "")
    if value:
        return json.loads(value)
    path = os.environ.get(name + "_FILE", "")
    if path:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    return None


def main():
    now = datetime.now(timezone.utc)
    try:
        policy = load_input("DRILL_EDGE_POLICY")
        evidence = load_input("DRILL_EDGE_EVIDENCE")
    except (OSError, ValueError):
        policy = evidence = None
    simulate = os.environ.get("SIMULATE_FAILURE", "false") == "true"
    report = evaluate(policy, evidence, os.environ.get("DRILL_EDGE_HMAC_KEY"), now, simulate)
    report["observed_at"] = now.isoformat()
    directory = Path(os.environ.get("EDGE_OUT_DIR", "edge-drill-reports"))
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "edge-link-drill.json"
    data = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode()
    path.write_bytes(data)
    path.with_suffix(".sha256").write_text(hashlib.sha256(data).hexdigest() + "  " + path.name + "\n")
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"status={report['status']}\n")
    print(f"Edge link drill: {report['status']}; transport={report['selected_transport'] or 'none'}")
    return 0 if report["status"] == "candidate_verified" else 2


if __name__ == "__main__":
    raise SystemExit(main())

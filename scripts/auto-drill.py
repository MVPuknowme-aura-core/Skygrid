#!/usr/bin/env python3
"""Read-only AWS ECS / Azure App Service control-plane failover readiness drill."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
import time

REPO = "MVPuknowme-aura-core/Skygrid"
DRILL = "skygrid-auto-drill"


def now():
    return datetime.now(timezone.utc).isoformat()


def aws_status(data):
    if not isinstance(data, dict) or data.get("failures") or not isinstance(data.get("services"), list) or len(data["services"]) != 1:
        return "unknown", "resource_unverified"
    service = data["services"][0]
    if not isinstance(service, dict):
        return "unknown", "invalid_response"
    state = service.get("status")
    desired, running, pending = (service.get(key) for key in ("desiredCount", "runningCount", "pendingCount"))
    if any(type(n) is not int or n < 0 for n in (desired, running, pending)):
        return "unknown", "invalid_counts"
    if state in {"INACTIVE", "DRAINING"} or (state == "ACTIVE" and running == 0):
        return "down", "no_running_capacity"
    if state != "ACTIVE":
        return "unknown", "unrecognized_service_state"
    deployments = service.get("deployments")
    if not isinstance(deployments, list) or not deployments or not all(isinstance(d, dict) for d in deployments):
        return "unknown", "deployment_unverified"
    stable = (len(deployments) == 1 and deployments[0].get("status") == "PRIMARY"
              and deployments[0].get("rolloutState") in (None, "COMPLETED"))
    if desired > 0 and running == desired and pending == 0 and stable:
        return "healthy", "active_stable_capacity"
    return "degraded", "capacity_or_deployment_unstable"


def azure_status(data):
    if not isinstance(data, dict):
        return "unknown", "invalid_response"
    state, enabled, availability = (data.get(key) for key in ("state", "enabled", "availabilityState"))
    if state in {"Stopped", "Stopping"} or enabled is False:
        return "down", "app_not_running"
    if state != "Running" or enabled is not True:
        return "unknown", "app_state_unverified"
    if availability == "Normal":
        return "healthy", "running_management_available"
    if availability in {"Limited", "DisasterRecoveryMode"}:
        return "degraded", "management_availability_limited"
    return "unknown", "availability_unverified"


def provider_command(provider, env):
    if provider == "aws_ecs":
        names = ("DRILL_AWS_REGION", "DRILL_AWS_CLUSTER", "DRILL_AWS_SERVICE")
        if not all(env.get(n) for n in names):
            return None, "not_configured"
        if env.get("DRILL_AWS_AUTH") != "success":
            return None, "authentication_not_verified"
        region, cluster, service = (env[n] for n in names)
        return ["aws", "ecs", "describe-services", "--region", region, "--cluster", cluster,
                "--services", service, "--output", "json", "--no-cli-pager",
                "--cli-connect-timeout", "8", "--cli-read-timeout", "8",
                "--query", "{services:services[].{status:status,desiredCount:desiredCount,runningCount:runningCount,pendingCount:pendingCount,deployments:deployments[].{status:status,rolloutState:rolloutState}},failures:failures[].reason}"], "configured"
    if provider == "azure_app_service":
        names = ("DRILL_AZURE_RESOURCE_GROUP", "DRILL_AZURE_APP_NAME")
        if not all(env.get(n) for n in names):
            return None, "not_configured"
        if env.get("DRILL_AZURE_AUTH") != "success":
            return None, "authentication_not_verified"
        group, app = (env[n] for n in names)
        return ["az", "webapp", "show", "--resource-group", group, "--name", app,
                "--query", "{state:state,enabled:enabled,availabilityState:availabilityState}",
                "--only-show-errors", "--output", "json"], "configured"
    raise ValueError("unsupported provider")


def probe(provider, env):
    started_at = now()
    started = time.monotonic()
    command, reason = provider_command(provider, env)
    status = "unknown"
    elapsed = None
    if command:
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=25, check=False)
            if result.returncode == 0:
                data = json.loads(result.stdout)
                status, reason = (aws_status if provider == "aws_ecs" else azure_status)(data)
            else:
                reason = "provider_query_failed"
        except subprocess.TimeoutExpired:
            reason = "provider_query_timeout"
        except (OSError, ValueError, TypeError):
            reason = "provider_response_unverified"
        elapsed = round(time.monotonic() - started, 3)
    # No raw provider responses, resource identifiers, credentials, or CLI errors in public telemetry.
    return {"provider": provider, "started_at": started_at, "ended_at": now(),
            "status": status, "reason": reason, "time_total_seconds": elapsed}


def aggregate(samples):
    statuses = [s["status"] for s in samples]
    if not statuses or "unknown" in statuses:
        return "unknown"
    if all(s == "healthy" for s in statuses):
        return "healthy"
    if all(s == "down" for s in statuses):
        return "down"
    return "degraded"


def recommend(primary, fallback, simulate):
    # Unknown evidence never proves a primary outage or a usable standby.
    if primary == "unknown":
        return "manual_review"
    if simulate:
        return "fallback" if primary == fallback == "healthy" else "manual_review"
    if primary == "healthy":
        return "primary"
    if primary in {"down", "degraded"} and fallback == "healthy":
        return "fallback"
    return "manual_review"


def main():
    env = os.environ
    if env.get("GITHUB_REPOSITORY", REPO) != REPO:
        raise SystemExit("Wrong repository boundary")
    simulate_value = env.get("SIMULATE_FAILURE", "false")
    if simulate_value not in {"true", "false"}:
        raise SystemExit("Invalid SIMULATE_FAILURE value")
    simulate = simulate_value == "true"
    drill_id = env.get("DRILL_ID", datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", drill_id):
        raise SystemExit("Invalid drill ID")
    started_at = now()
    observations = {"aws_ecs": [], "azure_app_service": []}
    for index in range(3):
        for provider in observations:
            observations[provider].append(probe(provider, env))
        if index < 2:
            time.sleep(1)
    primary = aggregate(observations["aws_ecs"])
    fallback = aggregate(observations["azure_app_service"])
    selected = recommend(primary, fallback, simulate)
    readiness = "standby_verified_control_plane" if fallback == "healthy" and primary != "unknown" else "hold"
    if simulate and selected != "fallback":
        readiness = "hold"
    report = {
        "drill_name": DRILL, "drill_id": drill_id, "repo_boundary": REPO,
        "started_at": started_at, "ended_at": now(),
        "mode": "advisory_simulation" if simulate else "advisory_observation",
        "simulate_failure": simulate,
        "primary_provider": "aws_ecs", "fallback_provider": "azure_app_service",
        "primary_status": primary, "fallback_status": fallback,
        "selected_route": selected, "readiness": readiness,
        "operator_decision": "auto-drill-no-live-handoff",
        "proof_scope": "provider control-plane status only; not application or end-to-end failover",
        "network_assist_ledger": {
            "service_assisted": "SKYGRID provider readiness",
            "assist_type": "read_only_provider_check_and_advisory_recommendation",
            "billable": False, "currency_generated": "0.00", "currency": "USD",
            "proof_level": "control_plane_telemetry_only"
        },
        "baseline_primary": observations["aws_ecs"],
        "baseline_fallback": observations["azure_app_service"],
    }
    outdir = Path(env.get("OUT_DIR", "drill-reports"))
    outdir.mkdir(parents=True, exist_ok=True)
    json_path = outdir / f"{DRILL}-{drill_id}.json"
    encoded = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode()
    json_path.write_bytes(encoded)
    digest = hashlib.sha256(encoded).hexdigest()
    json_path.with_suffix(".sha256").write_text(f"{digest}  {json_path.name}\n", encoding="utf-8")
    json_path.with_suffix(".md").write_text(
        f"# SKYGRID provider failover drill\n\n"
        f"- Drill ID: {drill_id}\n- Mode: {report['mode']}\n"
        f"- AWS ECS: {primary}\n- Azure App Service: {fallback}\n"
        f"- Advisory route: {selected}\n- Readiness: {readiness}\n"
        f"- JSON SHA-256: {digest}\n\n"
        "Provider control-plane evidence only. No traffic switching, deployment, provisioning, "
        "billing, or end-to-end failover verification.\n", encoding="utf-8")
    output = env.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"readiness={readiness}\n")
    print(f"Provider drill: AWS={primary}, Azure={fallback}, recommendation={selected}, readiness={readiness}")


if __name__ == "__main__":
    main()

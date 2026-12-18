# SKYGRID communications failover ladder

Separate local communications from AWS/Azure compute-provider readiness. The default preferred link order is:

1. Cellular (e.g. LTE/5G), using authorized verified carrier connections.
2. Authorized Wi-Fi mesh (confirmed mesh path, not merely Wi-Fi association).
3. ISP links (prefer verified independent physical access paths; multiple ISPs may be listed).
4. LoRaWAN (small emergency telemetry only).
5. Satellite.
6. Bluetooth mesh, where authorized (small emergency telemetry only).

Eligibility comes first: a route must be explicitly authorized, have an authenticated receipt and a verified path, and achieve at least 95% delivery in a sample of at least 3 observations no older than 15 minutes. Within each transport class, higher measured delivery ratio wins, then lower median latency. These thresholds are configurable only by code review; they are preliminary readiness criteria, not statistical proof of reliability.

MQTT is a messaging overlay over an eligible transport, not another transport. MQTT over an IP link, or through a LoRaWAN gateway/network-server bridge, may be tested, but an authenticated collector must attest actual synthetic message delivery if the route requires MQTT. A broker connection alone is insufficient. LoRaWAN and Bluetooth mesh are never eligible for full-data workloads.

The workflow evaluates this ladder **separately** from AWS and Azure. It does not equate reachable cloud compute with reachable edge connectivity. Neither job activates services, switches routes, broadcasts on radios, scans networks, or provisions capacity.

## Evidence setup

Hosted GitHub runners do not share the local Wi-Fi/radio/ISP hardware. Supply actual observations from a trusted, authorized local collector or network telemetry system. This PR adds the evaluator and tests, not the local collector, hardware driver, automatic evidence uploader, or any provider credentials.

Set the Actions secrets `DRILL_EDGE_POLICY`, `DRILL_EDGE_EVIDENCE` and `DRILL_EDGE_HMAC_KEY`. The key should be random, at least 32 bytes long, and dedicated to this collector. Keep it out of reports. Evidence must be refreshed by your authorized collector for each drill; the freshness gate rejects stale data. A local operator can run the same evaluator with `DRILL_EDGE_POLICY_FILE`, `DRILL_EDGE_EVIDENCE_FILE` and the secret key injected by an approved secret manager. Do not place the key in source control or shell history.

Example policy (synthetic, no actual devices or network targets):

```json
{
  "site": "pilot-local",
  "workload": "emergency_telemetry",
  "routes": [
    {"id":"cell-a","transport":"cellular","authorized":true,"full_data_approved":true},
    {"id":"mesh-a","transport":"wifi_mesh","authorized":true,"mqtt_required":true},
    {"id":"isp-a","transport":"isp","authorized":true,"full_data_approved":true},
    {"id":"lora-a","transport":"lorawan","authorized":true}
  ]
}
```

Collector envelope schema (example fields, **not a live receipt**):

```json
{
  "payload": {
    "schema": 1,
    "site": "pilot-local",
    "workload": "emergency_telemetry",
    "issued_at": "2026-12-18T12:00:00Z",
    "routes": [
      {"id":"mesh-a","transport":"wifi_mesh","observed_at":"2026-12-18T12:00:00Z",
       "path_verified":true,"mesh_verified":true,"mqtt_delivery_verified":true,
       "sent":20,"delivered":20,"median_latency_ms":25}
    ]
  },
  "hmac_sha256": "COLLECTOR_HMAC_HEX"
}
```

HMAC covers only the canonical payload encoded as UTF-8 JSON with sorted keys, compact separators, ASCII escaping, and no nonfinite numbers; use HMAC-SHA256. A trusted collector must derive its observations from approved synthetic delivery tests at the actual destination with the transport explicitly identified, not merely from interface status, and must demonstrate the same workload profile. It must respect radio duty cycles, access restrictions, and consent; this evaluator does not transmit probes. HMAC proves receipt integrity and shared-key possession, not that an untrusted collector told the truth. Rotate the key if exposed.

The report uses an ordinal route index, transport class, delivery metrics and evidence digest without publishing route IDs, site names, IPs or credentials. A missing, stale, tampered or unsuitable receipt yields HOLD, so a successful offline unit test is never mistaken for field delivery proof.

## Operation

- Scheduled runs evaluate fresh evidence each hour; PR runs are offline and credential-free.
- Manual simulation excludes the best verified route from recommendation and tries the next verified eligible route. If none exists, HOLD.
- A real outage is recorded from received observations rather than from forced failure.
- Never pipe production traffic into the selected route from this workflow. Policy, destination, workload compatibility and an operator-approved live handoff remain separate.

Sources: https://mqtt.org/ and https://lora-alliance.org/lorawan-for-developers/.

# SKYGRID provider failover readiness drill

The Auto Drill observes actual configured cloud resources using the providers' management APIs rather than checking whether arbitrary public websites resolve. AWS ECS is the primary; Azure App Service is the configurable standby adapter. Azure is an assumed standby type; no Azure app has been created or identified by this change.

## Configure scoped read-only identities before enabling live evidence

Repository variables (GitHub Settings > Secrets and variables > Actions):

- `DRILL_AWS_REGION`: default `us-east-1`
- `DRILL_AWS_CLUSTER`: default `skygrid-cluster`
- `DRILL_AWS_SERVICE`: default `skygrid-service`
- `DRILL_AZURE_RESOURCE_GROUP`: the authorized standby's actual resource group
- `DRILL_AZURE_APP_NAME`: the authorized standby's actual App Service name

Repository secrets:

- `DRILL_AWS_ROLE_ARN`: dedicated AWS GitHub OIDC role with only `ecs:DescribeServices` scoped to the target ECS service. Do not reuse a deployment role.
- `DRILL_AZURE_CLIENT_ID`, `DRILL_AZURE_TENANT_ID`, `DRILL_AZURE_SUBSCRIPTION_ID`: Azure federated identity with Reader access scoped to the actual standby resource.

Restrict each federated trust relationship to this repository's main branch. Do not enable deployment or traffic-management permissions. Never put credentials into reports. No static access keys are used.

## Run

After configuration and review, dispatch **SkyGrid Auto Drill** on main with `simulate_failure=false` for a read-only observation or `simulate_failure=true` for a hypothetical primary failure. Scheduled runs observe actual control-plane state hourly at minute 17. PRs run credential-free regression tests only.

The drill requires three consistent healthy observations for a healthy provider. Authentication, query, or configuration errors produce `unknown`, never an inferred outage. A simulated failover recommends the standby only when both baselines are healthy. An observed degraded/down primary can recommend a healthy standby; otherwise ambiguous or unusable routes are held. A missing/unverified standby makes the workflow fail its readiness gate while preserving sanitized evidence.

The artifact includes JSON and Markdown evidence and a SHA-256 digest (integrity checksum, not a signature or an authorized PNPK receipt). The dashboard reports provider management-plane status and API response time, not application latency. It contains no resource IDs, raw cloud responses, or secret values.

Control-plane evidence is not proof that the standby serves equivalent data, is an authorized production destination, has spare capacity, or has passed an end-to-end continuity drill. This workflow performs no failover, deployment, provisioning, DNS change, financial action, or service activation.

References:
- AWS ECS stability: https://docs.aws.amazon.com/cli/latest/reference/ecs/wait/services-stable.html
- Azure App Service query: https://learn.microsoft.com/en-us/cli/azure/webapp#az-webapp-show
- Azure GitHub OIDC: https://learn.microsoft.com/azure/developer/github/connect-from-azure-openid-connect

## Edge communications

See [the communications failover ladder](edge-link-drill.md) for the separate cellular-first, Wi-Fi mesh, ISP, LoRaWAN, satellite and Bluetooth mesh readiness check. Cloud readiness does not establish local link readiness.

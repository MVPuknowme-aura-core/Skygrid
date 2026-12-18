# SkyGrid Airtable Routing Map

This document defines the source route for the SkyGrid Airtable sync. The IDs below are recorded configuration, not evidence of a successful live API request.

## Current base and allowed tables

Base name: `Skygrid IT Project Tracker`  
Base ID: `appg4cfKNcNqOtOdd`

| Table | Table ID | Purpose |
|---|---|---|
| Projects | `tblqpwPkbnNPFx2js` | Central project hub for project status, priority, deadlines, owners, and completion. |
| Tasks | `tblMOg5MmjSN5JFxv` | Task tracking linked to projects, milestones, dependencies, and assignees. |
| Team Members | `tblHpP3nnaXfwVxMk` | Directory of team members, roles, emails, availability, and assignments. |
| Milestones | `tblM2FiIZA7qfTOjC` | Major project milestones, due dates, owners, status, and completion. |
| Phenomena Log | `tblvLH5Oq0PuxTlnd` | Structured observation log for research notes and evidence-backed observations. |

`scripts/airtable_sync.py` accepts only this base and these table names or IDs. It resolves names to the recorded stable IDs before making a request. The workflow defaults to the Projects table ID. A new base or table requires an explicit routing-map and script update; it must not silently select another dataset.

## GitHub Actions configuration

Configure values in `MVPuknowme-aura-core/Skygrid`, not the separate `MVPuknowme/Aura-core` repository.

| Name | GitHub setting | Value or requirement |
|---|---|---|
| `AIRTABLE_API_KEY` | Actions **secret**, or `production` environment secret | Airtable personal access token with `data.records:read` and access to the intended base. The legacy variable name does not mean a legacy API key is supported. |
| `AIRTABLE_BASE_ID` | Actions **secret**, or `production` environment secret | `appg4cfKNcNqOtOdd` |
| `AIRTABLE_TABLE` | Actions **variable**, or `production` environment variable | Optional; defaults to `tblqpwPkbnNPFx2js`. Use one of the recorded table IDs or names. Do not configure only a secret with this name: the workflow reads `vars.AIRTABLE_TABLE`. |
| `AWS_ROLE_ARN` | Actions **secret**, or `production` environment secret | IAM role ARN for the explicitly requested Beanstalk deployment. `AWS_ROLE` remains a fallback for existing configuration. |

The sync job references the `production` environment, matching the repository's other deployment workflow. Existing environment protection rules remain applicable. Confirm that the environment is configured as intended; merely naming it in YAML does not establish a required-reviewer rule. Environment secrets are available only to a job using that environment. Organization secrets must grant this repository access.

For AWS OIDC, confirm the trust policy permits the `production` environment subject for this exact repository and the `sts.amazonaws.com` audience. A policy allowing only `refs/heads/main` may need an authorized update when using an environment. No secrets or trust policies are created or changed by this repair.

## Why the archived run failed

The September 26, 2026 run had empty `AIRTABLE_API_KEY` and `AIRTABLE_BASE_ID` values and attempted `Table 1`. It then received HTTP 404. Empty values prove they were unavailable to that job; they do not establish whether settings were absent, misnamed, or scoped elsewhere.

`Table 1` also conflicts with the documented routing map. Adding a token and base ID alone does not correct that table selection.

The Projects endpoint is:

```text
https://api.airtable.com/v0/appg4cfKNcNqOtOdd/tblqpwPkbnNPFx2js
```

## Sync behavior

The exporter validates configuration before network access, fetches every page within explicit size and time limits, validates the response and record structure, rejects duplicate record IDs and repeated cursors, and retries only eligible transient failures. HTTP 429 uses Airtable's documented minimum 30-second wait. Retries and overall work are bounded. Authentication, access, and missing-resource errors require configuration correction rather than unlimited retries.

A complete export is written through a unique temporary file and atomic replacement. A failure never publishes a partially retrieved replacement. Local use preserves an existing complete output on failure; callers must honor the nonzero exit status and must not treat an older file as fresh success.

The workflow keeps the raw export under the runner's temporary directory and removes it at the end of the job. It is not uploaded as an Actions artifact, committed, included in the deployment ZIP, or copied to `public/`. Local exports are ignored by Git.

Output is `{"records": [...]}`. The success message reports how many records were fetched. It does not assert that their contents are true, that pagination provides a transactionally consistent snapshot, or that PNPK authorization or a proof receipt has been validated. Empty field dictionaries and an empty table are valid API results.

## Test and deployment behavior

- Pull requests run offline regression tests without Airtable or AWS secrets.
- Relevant pushes to `main` run tests and sync under the `production` environment. They do not invoke AWS deployment.
- Manual runs default to sync only. To request deployment, select `main` and enable `deploy_to_beanstalk` after verifying the intended AWS account, role, environment, and source package.
- The deployment steps run only after tests and sync succeed. A failed sync prevents AWS credential configuration and deployment.
- Deployment uses the already existing `skygrid` application and `skygrid-env` environment in `us-east-1`, and the action's existing default Beanstalk S3 bucket. Application, environment, and bucket auto-creation are explicitly disabled. This requires those resources to exist and the assumed role to have the needed permissions.
- A source package is built from committed `Dockerfile` and `public/` only. It excludes Git metadata, private exports, credentials, and other workspace files. The existing Beanstalk environment must use a compatible Docker platform.
- The version label includes commit SHA, workflow run ID, and run attempt. Reusing an earlier application version is disabled.
- The sync/deploy job prevents concurrent runs in its concurrency group and has a job timeout. Action health waits do not prove that external data was consumed by the application.

The existing Dockerfile serves `public/` with nginx. It does not consume `airtable.json`. A future data consumer needs an explicitly approved private storage or API path and a reviewed schema. Moving a full export into the public directory is not an acceptable shortcut. Airtable returns hidden view fields unless an explicit field selection is used; any future publication must deliberately select permitted fields.

This workflow is separate from `.github/workflows/deploy-skygrid.yml` (ECR/ECS). Its guardrails do not change that other workflow's resource-creation behavior.

## Offline validation

Run without credentials or a live Airtable connection:

```bash
python3 -m unittest discover -s tests -p 'test_airtable_sync.py' -v
```

For an authorized local sync with environment values already configured:

```bash
python3 scripts/airtable_sync.py --output /approved/private/path/airtable.json
```

A live read of the configured base and an explicitly requested deployment still require separate verification. Passing synthetic tests does not establish those outcomes.

## References

- [Airtable list records: pagination, fields, and token scope](https://airtable.com/developers/web/api/list-records)
- [Airtable personal access tokens](https://support.airtable.com/articles/9934989703-creating-personal-access-tokens)
- [Airtable API limits and retry guidance](https://support.airtable.com/articles/7735693959-managing-api-call-limits-in-airtable)
- [GitHub Actions secrets](https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets)
- [GitHub environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)
- [Pinned Beanstalk action inputs](https://github.com/aws-actions/aws-elasticbeanstalk-deploy/blob/dd5ddd5ba6d4ed614a60db58881028eddb7652cb/action.yml)


#!/usr/bin/env python3
"""Resolve explicitly authorized workflow operations without cloud access."""
import os
import sys

REPOSITORY = "MVPuknowme-aura-core/Skygrid"
REF = "refs/heads/main"
CONFIRMATION = "DEPLOY SKYGRID BEANSTALK"


def _flag(value):
    if value in ("", "false"):
        return False
    if value == "true":
        return True
    raise ValueError("Invalid Boolean workflow input.")


def authorize(event, repo, ref, sync_input="", deploy_input="", confirmation=""):
    """Return (sync_allowed, deploy_allowed); invalid live requests fail closed."""
    if event != "workflow_dispatch":
        return False, False
    sync = _flag(sync_input)
    deploy = _flag(deploy_input)
    if not (sync or deploy):
        return False, False
    if repo != REPOSITORY or ref != REF:
        raise ValueError("Live requests require the canonical repository and main.")
    if deploy and not sync:
        raise ValueError("Deployment requires an explicit live Airtable sync request.")
    if deploy and confirmation != CONFIRMATION:
        raise ValueError("Deployment requires the exact confirmation phrase.")
    return sync, deploy


def main():
    try:
        sync, deploy = authorize(
            os.environ.get("GITHUB_EVENT_NAME", ""),
            os.environ.get("GITHUB_REPOSITORY", ""),
            os.environ.get("GITHUB_REF", ""),
            os.environ.get("REQUEST_SYNC", ""),
            os.environ.get("REQUEST_DEPLOY", ""),
            os.environ.get("DEPLOY_CONFIRMATION", ""),
        )
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"sync_allowed={str(sync).lower()}\ndeploy_allowed={str(deploy).lower()}\n")
        print(f"Authorization: sync={sync}, deploy={deploy}. Environment approval is separate.")
        return 0
    except (ValueError, KeyError, OSError) as exc:
        print("::error title=Live operation gate denied::" +
              (str(exc) if isinstance(exc, ValueError) else "Unable to record authorization."), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

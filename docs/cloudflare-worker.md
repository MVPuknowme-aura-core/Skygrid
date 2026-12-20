# Cloudflare Worker build

The Worker for this repository is `skygrid`. Its entry point is
`workers/skygrid-edge-worker.js`. Run the following checks at the repository
root with Node 24. They require no account credentials and publish nothing.

```sh
npm ci --ignore-scripts
npm test
npm run build
npx --no-install wrangler versions upload --dry-run
```

## Workers Builds settings

| Setting | Value |
| --- | --- |
| Git repository | `MVPuknowme-aura-core/Skygrid` |
| Worker | `skygrid` |
| Root directory | Repository root |
| Build command | `npm run build` |
| Runtime binding | `SKYGRID_UPSTREAM` set to an approved HTTPS origin |
| Production branch | `main` |

In **Settings → Build**, enter only `npm run build` in **Build command**.
If the log says `export: {: bad variable name`, the shell is trying to run
Worker source code. Keep `export default` in the JavaScript entry file.
Changing the Wrangler config alone cannot clear a saved dashboard command.

The build command checks and bundles the Worker locally. Use Cloudflare's
separate preview and production steps for authorized releases. Keep origin
values out of source control, preview logs and build commands. Configure each
environment separately. A valid origin has no credentials, query, fragment
or non-root path and must not point back to the Worker.

Cloudflare can [override the Worker name in builds](https://developers.cloudflare.com/workers/ci-cd/builds/troubleshoot/).
The Wrangler build hook rejects a different target and a missing name in
Workers Builds. Do not override the provider's target variable to force a match.

The [Aura-Core Worker](https://github.com/MVPuknowme/Aura-core/blob/696c2e6b3d04c5dfe6ac38d5da557cec430ea6d2/cloudflare/skygrid-edge-worker/wrangler.toml)
uses the name `mute-thunder-aa20` and the D1 binding `MY_DB`. If that Worker
also builds this repository, check its Git connection with the owner before
changing it. Keep the Worker, database and custom domains intact.

## Health and release checks

- Without a valid origin, requests return 503 except for CORS preflight.
- With a configured origin, `GET /health` reports Worker configuration only.
  A successful build or health response cannot prove origin reachability.
- Check a known read-only route through the authorized preview and confirm
  the expected response from the intended origin before any production change.
- Only GET and HEAD retry transient errors. A failed write requires review
  before resubmission.

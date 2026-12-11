# GitHub label sync webhook

This dependency-free Cloudflare Worker requests a targeted run of the existing
central label-sync workflow. It does not store the label definitions or receive
the label-sync GitHub App's private key.

## Owner setup (manual; no deployment is triggered by repository CI)

1. In the intended Cloudflare account (e.g. Webhook), create/deploy
   `github-label-sync`. Use `src/index.mjs` as a Worker module or run
   `npx wrangler deploy` from this directory after selecting the correct account.
   Do not deploy using an unrelated account. The checked-in configuration uses
   workers.dev; no custom domain, KV, D1, or Queue is needed.
2. In the Worker's Settings > Variables and Secrets, configure:
   - Secret `GITHUB_WEBHOOK_SECRET`: generate a random value (e.g.
     `openssl rand -hex 32`); use the same value in GitHub App settings.
   - Secret `GITHUB_DISPATCH_TOKEN`: fine-grained PAT with repository access
     restricted to `yohi/.github`, Actions: read and write, Metadata: read.
     Choose an expiration and rotate it before expiration. No other write
     permissions are needed. This permission is repository-scoped, not
     workflow-scoped; protect the token accordingly.
   - Text variable `GITHUB_INSTALLATION_ID`: numeric ID of the existing
     yohi-label-sync App installation (not the App ID or Client ID). It can be
     obtained from the URL under GitHub Settings > Applications >
     Installed GitHub Apps > Configure.
3. Merge this PR before enabling the webhook. The master workflow must accept
   the new repository_ids input. Existing app client ID and private key remain
   in GitHub Actions; do not copy them to Cloudflare.
4. In the existing GitHub App settings, enable Webhook, enter
   `https://<worker-url>/github/webhook`, configure the matching secret, keep
   TLS verification enabled, and subscribe to Repository events. Installation
   repository events are delivered to the App as well. Verify the installation
   is configured for all intended repositories. If the App already has a
   webhook URL, do not replace it until its existing consumers are accounted for.
5. Verify a signed ping (200), then create a disposable repository when
   explicitly ready for a live test. Confirm the delivery returned 202, the
   central workflow completed, and only the new repository was reconciled.
   A 202 means dispatch accepted, not labels created.

## Operation

Only repository/created and installation_repositories/added are accepted for
dispatch after raw-body HMAC verification, installation ID validation and
owner validation. The dispatch URL and ref are fixed; no payload-controlled
URLs or commands are executed. Only IDs from the signed payload are sent.
The workflow rechecks membership using the existing installation token before
writing any labels. Unknown IDs fail closed. Archived/disabled repos are skipped.
The receiver bounds the body to 1 MiB and the outbound call to seven seconds.
Large events, failures and delayed installation membership converge via the
unchanged daily full sync. No persistent deduplication is used: duplicate
deliveries may start redundant runs; label reconciliation is idempotent.
The existing concurrency group serializes writes, but GitHub may replace
pending runs under contention. Daily full sync is the recovery path.
GitHub does not automatically retry failed webhook deliveries; inspect delivery
history and manually redeliver if appropriate.

Disable the webhook to roll back the immediate path; daily full sync continues.
Do not expose the PAT, secret, or private repository payloads in logs or commits.

## Offline tests

```sh
node --test tests/*.test.mjs
```

Node 24 is used in CI. Tests use mocked dispatch requests and do not contact GitHub.
Cloudflare deployment, real App deliveries and actual label writes require owner
setup and live verification.

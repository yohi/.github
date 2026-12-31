# Phase 2 service management

`scripts/services.py` is the online, read-mostly companion to the offline workflow migration CLI in `scripts/cli.py`. It inspects one `OWNER/REPOSITORY` at a time, recommends optional integrations, creates an approval-bound CodeQL Default Setup plan, and verifies observed state. It never installs Apps, changes secrets or variables, imports SonarQube Cloud projects, edits workflows, or changes required checks. Only an explicitly approved CodeQL plan can issue a remote write.

## Commands

Run from the copied `skills/shared-ci-cd` directory or replace the relative script path with its absolute path. `uv run --script` uses the script's pinned `PyYAML==6.0.3` for safe structural workflow parsing. GitHub API inspection does not contact Codecov or SonarQube Cloud. An explicit `--service codecov` or `--service sonarcloud` opts into only that service's read API; `inspect --external` opts into both. `verify --service <service>` opts into the selected service. This boundary is important for private repositories:

```bash
uv run --script scripts/services.py inspect --repo yohi/example
uv run --script scripts/services.py inspect --repo yohi/example --service sonarcloud --format text
uv run --script scripts/services.py inspect --repo yohi/example --external
uv run --script scripts/services.py inspect --repo yohi/private-repository \
  --service codecov --allow-private-external
uv run --script scripts/services.py recommend --repo yohi/example --free-only
uv run --script scripts/services.py plan --repo yohi/example --service codeql --mode default --output /tmp/codeql-plan.json
uv run --script scripts/services.py apply --repo yohi/example --plan /tmp/codeql-plan.json --approve APPROVED_PLAN_DIGEST
uv run --script scripts/services.py verify --repo yohi/example --service codeql
```

JSON is the default output; `--format text` prints a human-readable summary. Exit codes are `0` for a complete read or a revalidated `NO_CHANGE`, `2` for a rejected/failed operation, and `3` for a partial result, pending/blocked state, unconfirmed/failed selected-service verification, or manual setup guide. A manual guide is not an API execution failure. API authentication and rate-limit errors are reported without raw headers or response bodies.

`gh` must already be authenticated for GitHub API calls. The CLI does not request or print its token. The API host is restricted to `github.com`. Set `CODECOV_API_TOKEN` and/or `SONARCLOUD_API_TOKEN` in the local environment to enable their selected read-only API inspections. These are service API credentials, not GitHub Actions upload secrets. SonarQube Cloud defaults to the EU host `sonarcloud.io`; set `SONARCLOUD_API_HOST` to the documented regional host `sonarqube.us` or `sonarqube.au` when appropriate. Other hosts are rejected. Do not paste credentials into chat, a plan, or a repository file.

For a non-public repository, selected external API calls are blocked unless `--allow-private-external` is also supplied. That flag explicitly authorizes sending the repository identifier to the selected provider API; it does not approve a service configuration change.

## Evidence and states

Configuration state, workflow presence, analysis execution and quality-gate result are separate fields. A workflow reference is not proof that an external project is registered; a present secret name is not proof that its value works; and an API acceptance is not proof of analysis completion.

The state vocabulary is `ENABLED`, `DISABLED`, `NOT_CONFIGURED`, `PENDING`, `UNKNOWN`, `NOT_APPLICABLE`, `MANUAL_REQUIRED`, `BLOCKED`, and `NO_CHANGE`. Analysis results use `PASS`, `FAIL`, `PENDING`, `NOT_RUN`, `UNKNOWN`, and `NOT_APPLICABLE`. `UNKNOWN` is never converted to `NOT_CONFIGURED`.

The CLI inspects GitHub workflows, repository metadata, repository-level Actions Secret names, repository Variables, and visible GitHub App installations. Secret values are never requested. A repository-level Secret name missing from the list does not prove that an organization/environment secret is absent or available; effective scope remains `UNKNOWN`. A GitHub App not visible to the authenticated user is `UNKNOWN`, not “not installed.” Workflow and API errors are returned as partial results so an unavailable service does not stop independent inspection.

## Service policy

`service-policy.json` is the machine-readable policy source:

- Explicit opt-in and free-only are defaults. Recommendations do not authorize an external change.
- Semgrep Community Edition and Trivy OSS remain optional reusable workflows; SARIF upload is separately opt-in. Public-repository eligibility can be reported; private-repository entitlement is `UNKNOWN`.
- Snyk is conditional, Node-focused, and requires `SNYK_TOKEN`; avoid unconditional overlap with Dependabot or Trivy.
- GitHub CodeQL Default Setup is the preferred new Code Scanning integration only where entitlement is confirmed. An existing Advanced Setup is preserved; migration is never automatic. Unknown or ineligible repositories are conditional/not applicable, not `PREFERRED`.
- Codecov registration, upload-secret presence and coverage results are independent. Its API access token is distinct from `CODECOV_TOKEN`.
- SonarQube Cloud Automatic Analysis remains the baseline. A project import or analysis-mode change is not automated.
- No paid feature, service contract, app installation, bulk change, Secret write, or Variable write is performed.

## CodeQL Plan / Apply / Verify

`plan` captures repository full name, numeric ID, owner, visibility, current and target setup, API payload, required access, eligibility, creation/expiry timestamps, preconditions and residual risks. The digest covers the canonical plan body; it detects modification but is not human approval. Plan files contain no access tokens or Secret values.

Every `.yml`/`.yaml` workflow must be retrieved and parse as a structurally supported Actions workflow before the CLI claims Advanced Setup is absent. YAML is parsed with the pinned safe loader; duplicate keys, merge keys, invalid structure, unreadable content, and unsupported/dynamic `uses` references fail closed. Direct CodeQL references or a direct `codeql` command are positive Advanced Setup evidence. Other `uses` references (including arbitrary reusable-workflow and composite-action names) and non-CodeQL `run` commands are not recursively executed or assumed harmless; absent trusted evidence, they yield `UNKNOWN` and block planning/application.

The current default query payload is:

```json
{
  "state": "configured",
  "query_suite": "default"
}
```

Disable uses `{"state":"not-configured"}`. Existing state returns `NO_CHANGE` only after rechecking repository identity and current setup. Applying requires a consistent creation/expiry window and the exact digest after Human Owner approval. Immediately before the PATCH, the CLI rechecks expiry, identity and visibility, current Default Setup state, Advanced Setup evidence, entitlement, branch required checks, and each ruleset's detail response against its paginated list summary and ID. Parent rulesets are requested explicitly; incomplete or inaccessible inherited/detail data is `UNKNOWN`. Ambiguous branch-protection 404s are `UNKNOWN`. Disable is conservatively blocked when any branch-required check exists or an active ruleset contains required-status-check or code-scanning rules, because a CodeQL dependency cannot be excluded. Apply repeats this safety check even when a plan digest is valid. It never changes required checks or rulesets. An unknown entitlement, inaccessible protection/ruleset state, stale identity/state, expiry, or detected/unconfirmed Advanced Setup fails closed. HTTP 202 is `PENDING`; run `verify` later rather than polling indefinitely.

The GitHub Code Scanning analyses response exposes ref, commit, tool, category, and error fields, but does not establish whether a matching CodeQL row was produced by the current Default Setup or Advanced Setup. Matching rows are reported individually (including observed error state); overall Default Setup analysis remains `UNKNOWN` with a provenance hold. The CLI does not infer provenance from category or analysis key. `verify --service codeql` exits nonzero for unconfirmed, failed, pending, or blocked verification; errors from unselected services do not determine the selected-service result.

Codecov registration and a returned coverage report do not by themselves establish a successful coverage result. When coverage result is `UNKNOWN`, `FAIL`, or otherwise not confirmed as `PASS`, selected-service verification remains partial/nonzero. If workflow inventory is unavailable, workflow presence and execution are explicitly `UNKNOWN`, not absent or `NOT_RUN`.

GitHub's REST API currently documents `GET` and `PATCH /repos/{owner}/{repo}/code-scanning/default-setup`. Classic PATs need `repo` for public/private access or `public_repo` for public-only access. For fine-grained credentials, use the API's `X-Accepted-GitHub-Permissions` response and grant only the required access. This CLI does not change credentials or required checks. Public repositories are treated as eligible; personal private repositories are `NOT_APPLICABLE`; organization-private entitlement is `UNKNOWN` and blocks enabling.

## Codecov OIDC

The current `common-codecov` reusable workflow pins `codecov/codecov-action` at `303a32d7a59b442fa8d48b6a1cc6825c09c847a5`. The upstream README at that exact revision documents `use_oidc: true` and requires `id-token: write`. The current caller contract has token authentication and does not grant the OIDC permission. OIDC therefore remains `HOLD_CALLER_PERMISSION`: this MVP does not widen token permissions or rewrite the reusable workflow. The existing upload-token path is unchanged. OIDC must not be inferred from Codecov's repository `active` property.

## SonarQube Cloud

When `SONARCLOUD_API_TOKEN` is present, the CLI uses the documented project-search read endpoint to look for an exact repository-name candidate. The search does not prove the GitHub repository binding, so even an exact name match remains `UNKNOWN`; the candidate key is not used to claim analysis, Quality Gate, or binding state. It does not synthesize project or organization keys.

The supported read-only public API does not establish GitHub App repository access, repository binding, or Automatic Analysis mode in every case. The CLI does not call undocumented browser endpoints or the documented Automatic Analysis activation write endpoint. Quality Gate/analysis retrieval remains `UNKNOWN` unless a future official read API can bind the project identity to this repository. It emits a scoped manual guide when project import, App access, authentication, or analysis mode needs confirmation:

```text
Service: sonarcloud
Repository: yohi/example
Status: MANUAL_REQUIRED
Reason: A same-name project candidate exists, but its repository binding and Automatic Analysis could not be confirmed.
Configuration URL: https://sonarcloud.io/
Documentation URL: https://docs.sonarsource.com/sonarqube-cloud/
Required steps:
  1. Open SonarQube Cloud and locate the project bound to yohi/example.
  2. Review the GitHub repository binding and the Analysis Method for that project.
  3. Keep Automatic Analysis as the baseline unless the Owner explicitly approved the CI-based exception.
Verification: uv run --script scripts/services.py verify --repo yohi/example --service sonarcloud
Impact: Project registration and analysis availability remain unconfirmed.
```

No project-specific dashboard URL is generated unless the exact project key was returned by the official search API; the safe entry point is used otherwise. A manual setup state blocks only SonarQube Cloud work, not unrelated services.

## Official references

- [GitHub Code Scanning REST API](https://docs.github.com/en/rest/code-scanning/code-scanning)
- [GitHub repository rules REST API](https://docs.github.com/en/rest/repos/rules)
- [GitHub Actions secrets REST API](https://docs.github.com/en/rest/actions/secrets)
- [GitHub Actions variables REST API](https://docs.github.com/en/rest/actions/variables)
- [Codecov API: authentication](https://docs.codecov.com/reference/overview)
- [Codecov API: repository detail](https://docs.codecov.com/reference/repos_retrieve)
- [Codecov tokens and upload authentication](https://docs.codecov.com/docs/codecov-tokens)
- [Codecov Action at the pinned revision](https://github.com/codecov/codecov-action/tree/303a32d7a59b442fa8d48b6a1cc6825c09c847a5)
- [SonarQube Cloud Web API](https://docs.sonarsource.com/sonarqube-cloud/appendices/web-api)
- [SonarQube Cloud API reference](https://api-docs.sonarsource.com/content/cloud)

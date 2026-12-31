# Shared CI/CD workflow guide

[日本語](common-ci-cd.ja.md) · [Adoption guide](shared-ci-cd-adoption.md) · [Templates](../templates/README.md)

This guide describes the 31 `common-*` reusable workflows (Phases 1–5). The [workflow definitions](../.github/workflows/) are authoritative for events, permissions, inputs, outputs and runtime behavior. The [adoption skill](../skills/shared-ci-cd/SKILL.md) can extract these contracts for an approved commit. See [CLI usage](../skills/shared-ci-cd/references/usage.md) for the catalog command. The two common self-test/smoke workflows, OCR integration and label controller are not reusable catalog entries.

## Adoption contract

Replace every `REF` in a template with a verified, Owner-approved full 40-character commit SHA from the merged central repository. Configure events, branch filters, permissions, required checks, service eligibility, variables and secrets in the caller; none are automatically inherited. Prefer the adoption skill for a read-only pilot; only Phase 1 and Phase 4 (17 workflows) are eligible for automated caller generation. The other 14 require manual integration. Existing CI semantics and required check contexts must be preserved or explicitly migrated.

## Phase 1 — Baseline

| Workflow | Purpose |
| --- | --- |
| common-baseline | Aggregate the following four parallel checks |
| common-git-diff | Check whitespace in the relevant Git diff |
| common-actionlint | Lint GitHub Actions workflow syntax |
| common-zizmor | Offline workflow security analysis |
| common-gitleaks | Full-history redacted secret scan |

Use the aggregate or individual components, not both for the same checks. Caller permissions are `contents: read`. Do not use this group with `pull_request_target`. Existing history findings on first adoption require individual judgment. Dependabot is a separate [configuration template](../templates/dependabot.yml); merge the GitHub Actions ecosystem entry into the target's existing configuration rather than replacing language-specific entries.

## Phase 2 — Security and coverage

| Workflow | Contract | Origin |
| --- | --- | --- |
| common-semgrep | Public p/default rules; upload_sarif=false by default | justice |
| common-trivy | Filesystem scan, HIGH/CRITICAL vulnerability/misconfiguration, upload_sarif=false | sibyl |
| common-snyk | Node package_file; SNYK_TOKEN; default-branch push only | justice |
| common-codeql | Choose language and build_mode according to supported language | sibyl |
| common-codecov | Same-run coverage-report artifact; report_file; CODECOV_TOKEN; default-branch push, trusted PR opt-in | justice |
| common-sonarcloud | Coverage import by default; optional static-only analysis; SONAR_TOKEN; default-branch push, trusted PR opt-in; exception to the Automatic Analysis baseline | justice |

Coverage generation belongs to the caller. Both coverage consumers must depend on the successful same-run coverage job via needs. Set the language-specific coverage path in sonar-project.properties to .common-coverage/<report_file> when importing coverage. Pass named secrets individually, not via secrets: inherit; never supply secrets to fork PRs.

### Coverage and static analysis responsibilities

Codecov is the preferred authority for patch/project coverage and uncovered lines; SonarCloud is the authority for static analysis (reliability, security, maintainability and duplication). Sonar may still display the same coverage data. Do not enforce duplicate coverage gates: preserve existing required checks and Sonar Quality Gate conditions until the Owner approves a migration. If the Sonar plan or existing gate requires coverage, leave it authoritative for enforcement and keep Codecov advisory. Use [codecov.yml.example](../templates/codecov.yml.example) for an initial informational patch target of 80% and no project decrease; do not automatically make those checks required. Service plan eligibility and existing policies must be checked before adoption.

### SonarCloud analysis method

SonarCloud Automatic Analysis (the `sonarqubecloud` GitHub App) is the baseline analysis method for `yohi/*` repositories. Pushes to the default branch and pull requests create the `SonarCloud Code Analysis` check without CI workflow steps, `sonar-project.properties`, or `SONAR_TOKEN`. Do not add `common-sonarcloud` or `sonarqube-scan-action` to a repository that uses Automatic Analysis. The two methods are mutually exclusive: SonarQube Cloud rejects Automatic Analysis when `sonar-project.properties` is present, and running both sends duplicate analyses and makes the CI-based analysis fail. `common-sonarcloud` is an explicit exception only for repositories where the Owner disables Automatic Analysis and requires CI-based scanning, coverage import, or custom scanner settings. Automatic Analysis includes pull requests by default, while the CI exception requires `enable_pull_request: true` with trusted same-repository authors; switching methods changes PR check behavior.

Both coverage consumers (`common-codecov` and `common-sonarcloud`) default to default-branch push only. `enable_pull_request: true` opts in to pull_request events targeting that branch, with matching head/base repository and human PR author association OWNER/MEMBER/COLLABORATOR. No fork PR, bot-authored PR or pull_request_target path. Same-repository contributors with write access are part of the trust boundary: this filter is not a sandbox or independent approval. Enable only where Owner approves PR workflow/source execution, tokens, external transmission and eligible service plans. The caller must test the actual PR head SHA (not GitHub's synthetic merge commit), stage source-sha.txt containing that SHA plus newline beside the report in the same run, and upload only approved coverage data. The consumers check their checkout and the PR artifact marker; this is a producer contract, not a signed attestation. See [PR example](../templates/common-coverage-pr.yml). Keep fork testing secret-free and do not require a status that is intentionally skipped on forks.

For `common-sonarcloud` only (Automatic Analysis disabled): `import_coverage: false` skips report download/validation; configure caller sonar-project.properties without coverage report paths and ensure the existing gate permits this mode. Depend on the appropriate successful analysis/build prerequisite, not a nonexistent coverage job. Default true preserves the existing coverage contract. `wait_for_quality_gate: true` waits for the service gate explicitly; default false preserves asynchronous submission (repository scanner properties may independently request waiting). A successful upload or scan submission is not proof that coverage or Quality Gate passed. Verify the service check for the exact commit; missing/skipped/uncomputed is not PASS. Do not change rulesets, services, secrets or existing gate conditions automatically.

Codecov MCP, if separately approved, is optional read-only evidence for the existing review: look up the PR head SHA, patch coverage and uncovered lines; do not treat absent/stale data as zero coverage or success. No new review stage or MCP credential is required by this integration.

Semgrep and Trivy require caller security-events: write even when upload_sarif is false; enabling upload is a separate opt-in. CodeQL additionally requires actions: read and suitable Code Scanning entitlement. Verify fork-PR permission restrictions and language/build compatibility. External services and rule/DB downloads (including Semgrep, Snyk, SonarCloud, Codecov and Trivy) require appropriate data policy and Owner approval for private repositories. Tool versions may be fixed but dynamic rule registries, DBs, transitive pip dependencies and container tags are not byte-reproducible. Do not treat scan failure as a pass.

### Phase 2 service management CLI

The separate [`services.py` CLI](../skills/shared-ci-cd/references/service-management.md) inspects GitHub workflow evidence, service APIs, App installation visibility, Secret names and repository Variables for one repository. Codecov and SonarQube Cloud API calls require explicit service selection (or `--external`); confirm private-repository data policy first. Its recommendations are not approvals. Unavailable evidence is `UNKNOWN`; workflow presence, service registration, Secret existence, analysis execution and Quality Gate results remain distinct. Existing integrations are preserved.

New Code Scanning should prefer GitHub Native CodeQL Default Setup where eligibility is confirmed. The CLI can prepare a time-limited, identity-bound enable/disable plan; only a Human-Owner-approved digest can apply it. Apply rechecks identity, current state, Advanced Setup evidence, entitlement and readable branch-protection state. It does not change required checks. HTTP 202 means `PENDING`, not successful analysis. Personal private repositories are not applicable to free CodeQL; organization-private entitlement is unknown unless confirmed.

Codecov's API access token is separate from `CODECOV_TOKEN`. The fixed Action revision used by `common-codecov` documents OIDC, but OIDC remains on hold because adding `id-token: write` safely across caller/reusable-workflow permissions needs a separately approved interface change. Token authentication and existing workflow behavior are unchanged.

SonarQube Cloud remains on Automatic Analysis by default. The documented project-search API can return a same-name candidate, but it cannot confirm that candidate's GitHub repository binding; therefore analysis and Quality Gate remain `UNKNOWN`. Project import, binding, analysis-mode changes and non-public endpoints are not automated. A scoped manual guide uses the official entry point instead of guessing a project URL. A SonarCloud manual step does not stop independent service inspection. The service policy and command/credentials contract are documented in the CLI reference above; `services.py` has no dependency on the offline `cli.py`.

## Phase 3 — Release and publication

| Workflow | Contract |
| --- | --- |
| common-release-please | Root manifest Release Please; outputs release_created and tag_name; optional label-driven release PR |
| common-release-version-guard | Same-repository Release Please PR guard; existing tag required; label mode must match |
| common-publish-npm | Verified release/tag and build artifact; owner-scoped GitHub Packages publication |
| common-release-assets | Verified release/tag and build artifact; upload without overwrite |

The normal Release Please release job runs only on default-branch push. With label_driven=true, the separate label-PR job runs on default-branch push or default-branch workflow_dispatch. Dispatch requires exactly one existing same-repository release-please-- PR targeting the default branch, write/maintain/admin permissions for the original and rerun actors and release-label actors, and a valid label selection. It rejects stale default-branch SHAs and never checks out or executes PR-head code. Dispatch does not create a tag or release. Initial bootstrap without a comparison tag requires individual handling. With an existing tag, use push to create the Release PR, apply all desired release labels, then select the default branch in Actions / Run workflow. Set label_driven=true in the guard as well. After GITHUB_TOKEN creates or updates the PR, a user with write access must select Approve workflows to run when requested; merge only after required checks on the latest head pass. Pending approval, skipped and unexecuted checks are not PASS. The caller Owner configures PR creation permission. Migrate existing pull_request_target callers to dispatch in the same change as the new shared pin; adapt caller-specific bootstrap/job conditions too. Old pins are not changed automatically. Preserve guard check names and required-check settings; a GitHub App/PAT or policy relaxation requires separate approval. Embedded policy originates from justice e600b2522596918c9eded117050b40060302a715. API checks cannot make external updates atomic; verify the final labels, head and guard before merge.

For label-driven release adoption, provision the seven fixed release labels for the individual target using the [opt-in label sync procedure](repository-label-sync.md#opt-in-release-labels). This is an explicit, authorized integration step; ordinary release callers and new repositories receive no release labels automatically.

Dispatch target binding is intentionally limited to the single root Node strategy, with `include-component-in-tag: false`, a root-only matching package/manifest, default management labels, and `separate-pull-requests` absent or true. Supported config keys are `$schema`, `packages`, `release-type`, `prerelease`, `include-component-in-tag` and `separate-pull-requests` (the last at top level only; root package keys are `release-type`, `prerelease`, `include-component-in-tag`). Other options, plugins, multiple/grouped packages, custom component/labels, missing or symlinked JSON and ambiguous names are refused for dispatch. Release Please v17.6.0 still uses the normalized Node package name for the PR branch even with unprefixed tags. Before executing the write CLI, dispatch re-reads all OPEN PRs across base branches, requires the exact candidate head and owner:head, a unique authorized same-repository/default-base PR number, the default `autorelease: pending` label (no snapshot/snooze/tagged), unchanged authorized release labels and a standard single-release linked-version body. Existing overflow, HTML or unrecognized bodies are rejected. This preflight prevents statically identifiable fallback; it is not an atomic PR-number binding in the upstream CLI. Concurrent changes after the final read remain possible; a newly generated overflow body may use Release Please's ordinary auxiliary notes-branch behavior. The push path and guard are unchanged. See [upstream selection](https://github.com/googleapis/release-please/blob/v17.6.0/src/manifest.ts#L970-L1084), [Node branch generation](https://github.com/googleapis/release-please/blob/v17.6.0/src/strategies/base.ts#L175-L204) and [code-suggester head lookup](https://github.com/googleapis/code-suggester/blob/v5.0.0/src/github/open-pull-request.ts).

Publication and release assets must depend on both a successful release job and trusted build/test job in the same run. Pass tag_name and gate on release_created == 'true'. Supply artifact_name and asset_file. GitHub Packages validates owner scope, root package/manifest/tag agreement, tag commit and registry, and publishes with ignore-scripts. Stable versions use latest and prereleases use next. Existing assets are not overwritten. Do not assume a release created with GITHUB_TOKEN automatically triggers another workflow. Builds remain caller-specific. Release, publish and upload are individually opt-in.

## Phase 4 — Language CI, Docker and offline execution

All jobs target the caller checkout on Linux hosted runners with contents: read, no passed secrets, and no pull_request_target. Commands are executable code: use only reviewed project commands, never assemble them from external input, comments or PR titles. Keep working_directory inside the workspace. For workflows supporting artifacts, supply artifact_name and artifact_path together; paths are workspace-relative. Stage only intended files, never credentials or environment files. CLI path validation is not runtime containment; generated symlinks can escape an intended artifact directory. Preserve OS matrices, native build details, extra SDKs and project-specific E2E in the caller.

| Workflow | Function | Origin |
| --- | --- | --- |
| common-ci-node | npm ci; install scripts opt-in; caller commands | herdr-opencode-child-panes |
| common-ci-bun | Frozen Bun lock; install scripts opt-in | sibyl |
| common-ci-python | Standard Python; optional hash-locked requirements | agent-compass |
| common-ci-python-uv | uv sync --locked; prefer uv run --locked | aws-cost-name-tagger |
| common-ci-rust | cargo fetch --locked; caller cargo test/clippy --locked | justice |
| common-ci-shell | Bash; optional Zsh; caller syntax/tests | Pi |
| common-ci-deno | deno install --frozen; caller tasks | octg |
| common-ci-terraform | fmt/init -backend=false/validate; lockfile required | shared-mfa-terraform |
| common-ci-browser | Locked npm + project-local Playwright Chromium | markview |
| common-ci-test-shards | npm; 1–8 shards; SHARD_INDEX/SHARD_TOTAL; aggregate gate | nexus |
| common-ci-docker | Optional Compose config; build; optional isolated non-root smoke | chatgpt-mcp-tunnel |
| common-ci-offline | Digest-pinned image; network none; read-only; UID 1000 | aws-cost-name-tagger / mcp-bridge-workers |

Terraform provider download and Docker pull/build use network access. Offline means container runtime network isolation, not runner-wide air gap. The isolated command must work with /bin/sh; workspace writes are unavailable and /tmp is writable. Docker/Compose do not pass credentials or the host socket into smoke containers. Image VOLUME declarations can create writable anonymous volumes; inspect the image before relying on strict read-only guarantees. Runner and transitive dependency reproducibility are not guaranteed. Terraform plan/apply, AWS API operations and publication are outside Phase 4.

## Phase 5 — Deployment and distribution

| Workflow | Allowed caller event / contract |
| --- | --- |
| common-deploy-cloudflare | Default-branch push or workflow_dispatch; production environment; same-run artifact; explicit account/worker; exact Wrangler version |
| common-deploy-pages | Default-branch push or workflow_dispatch; github-pages environment; official Pages artifact; page_url output |
| common-deploy-bitbucket | Default-branch workflow_dispatch only; bitbucket-distribution environment; current published tag; non-force atomic branch/tag push |
| common-deploy-health | Default-branch push, workflow_dispatch or schedule; public HTTPS status and optional response SHA-256; no redirects or credentials |

The three deployment/distribution jobs require caller-owned build/test success in the same run via needs and a current default-branch SHA. Stale revisions fail. Environment protection is configured by the caller Owner; it is not automatically enabled. The revision check is not atomic with an external service operation. Health is a read-only probe, not a deployment job; it does not require a payload or freshness API check. A scheduled health check can stand alone; a post-deployment check should depend on the successful deployment.

Cloudflare and Bitbucket require an artifact (default deployment-payload) containing source-sha.txt (GITHUB_SHA plus newline) and payload/ with only approved files. Upload in the same run; explicitly inspect hidden files before enabling include-hidden-files. The SHA marker is a caller contract, not an independent signature. Payload validation rejects symlinks, special files, .git and .gitmodules. Do not include secrets, personal data or build caches. Cloudflare requires a trusted prebuilt Worker/assets and Wrangler config, an explicit existing Worker name and least-privilege account/Worker token. Build hooks and binding changes require approval; vpn-orbit-specific KV/secrets-file/identity approval is not included.

Pages requires an actions/upload-pages-artifact artifact (default github-pages) and caller pages: write plus id-token: write. Bitbucket requires a current published tag and nonempty token/user, preserves remote history and pushes new commit/tag atomically (fails if unsupported); existing tags are rejected. No force push, overwrite, old-release redistribution or marketplace catalog update. Health must use a public HTTPS endpoint without secrets or private URLs. Preview provisioning, D1 migrations, traffic switching/restoration, Deno Deploy and AWS deploy remain project-specific.

## Development and validation

Run from the central repository checkout, with approved local development dependencies. Existing validation paths:

| Suite | Local command / scope |
| --- | --- |
| Common workflow syntax | actionlint .github/workflows/common-*.yml |
| Release policy | node --test tests/common-release/*.test.mjs |
| Embedded policy and release context | python3 -m unittest discover -s tests/common-release -p 'test_*.py' (requires bash, git, jq) |
| Phase 4–5 contracts | uv run --with PyYAML==6.0.3 python -m unittest discover -s tests/common-ci -p 'test_*.py' |
| Adoption skill | uv run --with PyYAML==6.0.3 python -m unittest discover -s tests/shared-ci-cd -v (committed central checkout with expected origin) |
| Label controller | [Local tests](repository-label-sync.md#local-tests) |
| Change hygiene | git diff --check; inspect staged changes separately |

The [common self-test](../.github/workflows/common-workflows-test.yml) runs syntax, release and contract tests. The [CI smoke](../.github/workflows/common-ci-smoke.yml) invokes npm, Python, Shell and two test shards. The [skill self-test](../.github/workflows/shared-ci-cd-skill-test.yml) tests isolated Git fixtures and its workflow syntax. These are not comprehensive consumer runtime verification. Other language/container workflows, external uploads, real release/publish/deploy and Bitbucket server atomic support require individually approved validation. Never trigger a live operation merely to verify an integration. See actual run results for the exact tested revision; a skipped or unrun check is not a pass.

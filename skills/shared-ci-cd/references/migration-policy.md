# Migration policy

## Classification and rollout

ADD: new standalone common caller. REPLACE: explicit one-file replacement of simple read-only workflow after checking equivalence. PRESERVE: retain repo-specific jobs, conditions, runtime matrices, required check identities, artifact contracts and deployment gates. HOLD: unsupported or unverifiable contracts, permissions, service entitlement, write operations and complex integration.

The catalog covers all 31 current reusable workflows; actual interface is extracted from the approved commit rather than duplicated in policy. The four baseline components may be selected individually; do not duplicate the aggregate. Filename signals are only candidates; no choice is automatically approved. Check language/lockfile at the correct working directory, scripts, runtime OS/version and existing CI. For npm use lockfiles, for Python uv use uv.lock, for Rust use Cargo.lock, for Terraform use committed provider lockfiles. Browser needs project-local Playwright; sharding needs compatible tests; offline needs a digest-pinned image and an appropriate shell/test suite. For unsupported OS or special dependencies, preserve existing jobs.

The automatic generator is deliberately limited to baseline and Phase 4 standalone read-only callers. All Phase 2 security/coverage workflows, Phase 3 release workflows and Phase 5 deployments are catalogued and marked HOLD_MANUAL_INTEGRATION. Integrate them manually only within a separate explicit approval, not by altering the generator to bypass permissions. No automated deletion, multi-file transaction, branch protection update, secret access, bulk rollout or release.

## Manual integration checklist

- Security: verify GitHub Code Scanning eligibility, private repo data policy and SARIF permissions. Semgrep/Trivy request security-events: write even when upload is false. Snyk is Node-specific and needs SNYK_TOKEN; its credential-bearing run is default-branch push only.
- Coverage: preserve real coverage generation, upload the same-run artifact and use needs; Codecov/SonarCloud credentials are individual named references, never values or secrets: inherit. Sonar properties must point at the downloaded report when import_coverage is true. Codecov owns coverage analysis, Sonar owns static analysis; preserve existing gates until Owner approves changes. PR opt-in requires trusted same-repository human authors targeting the default branch, explicit credential/data approval, PR-head checkout and source-sha.txt beside the report; no fork or pull_request_target upload. Static-only Sonar requires compatible project properties and Quality Gate. See the [coverage policy](../../../docs/common-ci-cd.md#coverage-and-static-analysis-responsibilities) and templates. No automatic rollout or required-check edits.
- Release: preserve root manifest, package/tag/version contracts, existing tags, label-driven selection, trusted label event restrictions and existing required-check configuration. Publish and assets require release_created and verified build outputs. Never trigger release merely to validate migration.
- Deploy: preserve trusted branch/event, same-run artifact and source SHA, environment protection, explicit account/worker, token permissions, freshness and current published tag. Bitbucket is non-force atomic and manual; confirm server support. No actual deployment for migration validation unless separately authorized.
- Dependabot: copy only the missing GitHub Actions ecosystem stanza from central templates/dependabot.yml; retain existing package ecosystem entries, schedules, groups, reviewers, labels. Never overwrite it wholesale or claim automatic inheritance.
- Existing required checks: reusable workflow job names may differ; verify rulesets/branch protection through an explicitly authorized read before migration. If unavailable, report UNKNOWN; keep existing checks rather than silently removing them.

## Evidence and stop

Validate exact approved diff, relevant unit/contract tests, actionlint if available, actual caller CI if authorized. Check failure is not permission to change unrelated code. Report partial coverage and real service calls not run. A successful plan or static check is not production proof. Stop at the Human Owner decision after the requested task; no independent review loop or automatic follow-on.

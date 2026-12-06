# Caller templates

[Repository home](../README.md) · [Workflow contracts](../docs/common-ci-cd.md) · [Adoption guide](../docs/shared-ci-cd-adoption.md)

Templates are opt-in examples, not automatically installed configuration. Prefer the adoption skill for standalone read-only callers. Replace REF with an approved full central commit SHA, set the target default branch and events, and inspect all permissions, inputs, required checks and secrets names. Never copy all examples wholesale.

| File | Kind | Before use |
| --- | --- | --- |
| [common-baseline.yml](common-baseline.yml) | Standalone read-only | Avoid duplicate baseline component checks |
| [common-ci-node.yml](common-ci-node.yml) | Standalone read-only | Confirm npm lockfile and existing lint/typecheck/test/build scripts |
| [common-ci-shards.yml](common-ci-shards.yml) | Standalone read-only | Confirm test runner sharding support and aggregate check |
| [common-security.yml](common-security.yml) | Manual integration | Set language/build mode, entitlement, security-events/actions permissions and fork handling |
| [common-coverage.yml](common-coverage.yml) | Incomplete example | Default-branch coverage; replace intentionally failing producer; configure services and named tokens |
| [common-coverage-pr.yml](common-coverage-pr.yml) | Incomplete opt-in example | Trusted same-repository PRs; checkout and report must match PR head SHA; review credential/data policy |
| [codecov.yml.example](codecov.yml.example) | Policy example | Merge into caller config after approval; initial advisory patch 80% / project no decrease |
| [common-release.yml](common-release.yml) | Manual integration | Root manifests, default branch, write permissions; opt in to label mode, default-branch dispatch and matching guard; approve bot PR CI when requested |
| [common-release-version-guard.yml](common-release-version-guard.yml) | Manual integration | Existing tag, label mode, required check context |
| [common-publish-jobs.yml](common-publish-jobs.yml) | Job fragment, not a standalone workflow | Merge into caller with release/build outputs; gate on release_created and artifact/tag identity |
| [common-deploy-cloudflare.yml](common-deploy-cloudflare.yml) | Incomplete example | Replace failing build placeholder, stage approved payload, explicit Worker/account, token/environment |
| [common-deploy-pages.yml](common-deploy-pages.yml) | Incomplete example | Replace failing build placeholder, official Pages artifact and environment/permissions |
| [common-deploy-bitbucket.yml](common-deploy-bitbucket.yml) | Incomplete example | Replace failing build placeholder, current published tag, manual dispatch, token/environment and atomic support |
| [dependabot.yml](dependabot.yml) | Configuration fragment | Merge missing github-actions ecosystem into .github/dependabot.yml; retain existing entries |

The intentionally failing placeholders prevent an incomplete example from silently publishing or deploying. Do not remove a placeholder until its actual build/test/artifact contract is implemented. A template is not proof of a working integration or authorization to trigger live operations. Preserve existing workflow-specific behavior and follow the [migration policy](../skills/shared-ci-cd/references/migration-policy.md).

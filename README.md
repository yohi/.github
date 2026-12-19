# Shared GitHub Infrastructure

[日本語](README.ja.md)

Central GitHub configuration, reusable CI/CD workflows, and adoption tooling for repositories owned by `yohi`.

## Get started

| I want to… | Start here |
| --- | --- |
| Add or migrate CI/CD with an AI agent | [Shared CI/CD adoption guide](docs/shared-ci-cd-adoption.md) |
| Call a shared workflow directly | [Common CI/CD contracts](docs/common-ci-cd.md) and [templates](templates/README.md) |
| Update a pinned shared workflow | [Adoption guide](docs/shared-ci-cd-adoption.md#update-and-rollback) |
| Synchronize repository labels | [Repository label sync](docs/repository-label-sync.md) |
| Standardize project documentation | [Documentation Architecture Standard](docs/documentation-architecture.md) |
| Review a PR with a Dot or AI agent | [Shared PR Review Governance (approved SHA opt-in)](review/policy.md) |
| Understand the existing OCR integration | [Legacy OpenCodeReview](docs/open-code-review-setup.md) |

## How to use this repository

For CI/CD adoption, start with the read-only inventory in the [adoption guide](docs/shared-ci-cd-adoption.md). Select an approved merged commit SHA and preserve existing project-specific checks. Review the generated plan and exact diff before applying. A successful first step is a candidate report with no target changes.

Shared workflows are **opt-in**: callers must reference them explicitly. Merely owning a repository under `yohi` does not install its workflows, Dependabot configuration, skills, permissions, secrets or required checks. Label synchronization is a separate central controller scoped to its GitHub App installation.

## Capabilities

| Area | Shared workflows | CLI caller generation |
| --- | ---: | --- |
| Baseline | 5 | Supported |
| Security and coverage | 6 | Manual integration |
| Release and publication | 4 | Manual integration |
| Language CI, containers and isolated tests | 12 | Supported |
| Deployment, distribution and HTTPS health | 4 | Manual integration |
| Total | 31 | 17 eligible / 14 manual |

Eligibility is not approval or compatibility proof. The [shared-ci-cd skill](skills/shared-ci-cd/SKILL.md) and its deterministic CLI extract actual contracts from the approved source commit. See the [migration policy](skills/shared-ci-cd/references/migration-policy.md) for selection rules.

## Security and operational boundaries

- Pin shared workflow references to an explicitly approved full commit SHA. Review the calling repository's permissions, triggers, required checks, external data policy and artifact contracts.
- The adoption CLI generates only standalone read-only callers, one file per approved plan. It does not access secrets, deploy, merge, or change remote Git refs.
- Release, deployment, external scans and publishing require explicit integration and service authorization. Do not use a real deployment to test a migration.
- Legacy OCR is outside the 31-workflow catalog. New adoption is on hold pending its separate trust-boundary review; see the [legacy guide](docs/open-code-review-setup.md).

## Documentation

- [Common CI/CD](docs/common-ci-cd.md)
- [Adoption guide](docs/shared-ci-cd-adoption.md) · [CLI reference](skills/shared-ci-cd/references/usage.md) · [fallback prompt](skills/shared-ci-cd/references/fallback-prompt.md)
- [Template index](templates/README.md)
- [Documentation Architecture Standard](docs/documentation-architecture.md) · [日本語](docs/documentation-architecture.ja.md)
- [Repository label sync](docs/repository-label-sync.md)
- [Legacy OpenCodeReview](docs/open-code-review-setup.md) · [Historical review architecture](docs/ai-code-review-architecture.md)

## Development and validation

Use a feature branch. See [development and validation](docs/common-ci-cd.md#development-and-validation) for the existing self-tests and their limits. The workflow YAML, CLI implementation, catalog policy and label definition remain the authoritative machine-readable contracts. English is canonical for human-facing documentation; Japanese versions are derived translations.

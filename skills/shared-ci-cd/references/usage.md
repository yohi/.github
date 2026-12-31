# CLI usage

Requirements: Python >=3.11, Git, uv (recommended). PyYAML 6.0.3 is pinned in the PEP 723 script metadata. An existing Python environment with that dependency may run python scripts/cli.py instead. actionlint is optional for verify; missing means NOT_AVAILABLE, not PASS.

The skill is portable as a directory; use a separate trusted local checkout of yohi/.github as --source. Verify its SHA against the official merged GitHub branch independently before use. The CLI checks the local origin spelling and exact Git commit but cannot establish remote authenticity. It never fetches, commits, pushes, changes settings, reads secrets, or runs target project commands. Dependency installation by uv and user-directed cloning are separate operations.

From an authorized feature/ or feat/ branch, with an absolute path to the CLI:

    uv run --script /trusted/.github/skills/shared-ci-cd/scripts/cli.py inspect --repo /work/justice
    uv run --script /trusted/.github/skills/shared-ci-cd/scripts/cli.py catalog --source /trusted/.github --source-ref APPROVED_SHA
    uv run --script /trusted/.github/skills/shared-ci-cd/scripts/cli.py recommend --repo /work/justice --source /trusted/.github --source-ref APPROVED_SHA

Replace APPROVED_SHA with the actual 40 lowercase hex SHA. Inspect/recommend/status use committed HEAD, report dirty state, and do not execute target code. Status includes already-referenced central workflows and their actual refs. Candidate evidence is filename-based, not proof of suitability. YAML merge keys (`<<`, including explicit merge tags) are rejected before expansion; affected workflows require PRESERVE/manual integration. Ordinary aliases and quoted literal keys remain supported. If any committed target workflow cannot be parsed (including a merge key), the CLI refuses all plan generation, including ADD; it does not silently skip that file. Preserve the workflow and use an explicitly approved manual integration path or resolve the incompatible YAML in a separate authorized change.

Example spec (adapt to verified project commands; save outside target):

    {
      "path": ".github/workflows/shared-ci.yml",
      "mode": "add",
      "name": "Shared CI",
      "events": ["push", "pull_request"],
      "branches": ["master"],
      "jobs": [
        {"id": "baseline", "workflow": "common-baseline"},
        {"id": "unit", "workflow": "common-ci-bun",
         "inputs": {"bun_version": "1.3.14", "commands": "bun run test"}}
      ]
    }

One caller per plan. Each job has id, workflow, optional name and inputs. Only literal typed inputs; no Actions expressions or secrets. Supported events are push, pull_request, workflow_dispatch. Exact branch names required for push/PR. Only read-only standalone jobs; read catalog for actual supported inputs. Artifact name/path, when allowed, are paired; path must be one explicit workspace-relative path, not a glob or exclusion pattern. Relative path inputs with leading/trailing whitespace (including a BOM) are rejected rather than trimmed; internal spaces are preserved. This validation does not prevent runtime-generated symlinks from pointing outside the workspace; stage and inspect only intended artifact files before upload. Commands are passed to the common workflow for later CI execution; CLI does not execute them. Never use untrusted strings as commands.

    uv run --script /trusted/.github/skills/shared-ci-cd/scripts/cli.py plan --repo /work/justice --source /trusted/.github --source-ref APPROVED_SHA --spec /tmp/spec.json --output /tmp/plan.json
    uv run --script /trusted/.github/skills/shared-ci-cd/scripts/cli.py diff --plan /tmp/plan.json

Review exact plan/diff and obtain Owner approval for its digest before applying:

    uv run --script /trusted/.github/skills/shared-ci-cd/scripts/cli.py apply --plan /tmp/plan.json --approve APPROVED_PLAN_DIGEST
    uv run --script /trusted/.github/skills/shared-ci-cd/scripts/cli.py verify --plan /tmp/plan.json

Plan output uses exclusive creation, outside the target. Do not upload the plan: a replacement diff may contain confidential existing workflow data. apply regenerates the plan from the same target HEAD/branch/root, source SHA and spec, requires clean status, rejects symlinks/hardlinks and ignored-file collisions, checks the patch with git apply, and writes one workflow only. verify compares exact bytes, change scope and whitespace; actionlint is run if installed. Run verify before staging or committing: the target HEAD must still match the plan and the expected workflow must be the only unstaged modification or untracked file. After a commit, inspect the committed diff and CI separately. It never commits or pushes. A digest does not authenticate a Human Owner or substitute for explicit approval. Git patch checks are not atomic compare-and-swap against noncooperating editors; use an isolated worktree and no concurrent writes. Do not run target git repositories with untrusted local Git config/filters or executables.

Replacement: set mode to replace, specify the existing committed file and preserve exact workflow name, trigger structure, job IDs and explicit job names. Complex workflow/job settings, secret mappings, secret-context expressions anywhere in the parsed workflow (including implicit if expressions), and write permissions are rejected. Secret-bearing workflows require PRESERVE/manual integration; the CLI does not evaluate expressions or retrieve secret values. Review every removed step and required-check context manually; CLI cannot prove semantic equivalence. Prefer additive pilot first; never delete a workflow automatically. Simple replacement is explicit, not automatic. For complex migrations use separate Owner-approved manual integration based on the actual contract.

Update: use update instead of plan, with mode replace and equivalent spec for an existing generated caller; only pinned SHA may change in the parsed document. Supply the newly approved source SHA and review the diff. No automatic update PR or branch creation. status is a read-only inventory/recommendation alias.

For Phase 2, 3 and 5 integrations, use the actual central workflow_call contracts and templates in yohi/.github. See migration-policy.md. Human-facing installation and rollback are documented in the central repository's docs/shared-ci-cd-adoption.md; the portable skill does not require that document to run.

## Phase 2 service inspection and management

The workflow migration CLI above stays offline. Use the separate online CLI for remote service state; it requires the existing GitHub CLI login and does not alter workflows:

```bash
uv run --script scripts/services.py inspect --repo yohi/example
uv run --script scripts/services.py recommend --repo yohi/example --free-only
uv run --script scripts/services.py plan --repo yohi/example --service codeql --mode default --output /tmp/codeql-plan.json
uv run --script scripts/services.py apply --repo yohi/example --plan /tmp/codeql-plan.json --approve APPROVED_PLAN_DIGEST
uv run --script scripts/services.py verify --repo yohi/example --service sonarcloud --format text
```

Output is JSON unless `--format text` is selected. Codecov/SonarQube Cloud API calls require `--service` or `--external`; for non-public repositories they additionally require the explicit `--allow-private-external` flag. Only CodeQL Default Setup has a remote write path; review and explicitly approve its exact digest first. API credentials for Codecov/SonarQube Cloud are optional local environment variables and must never be supplied as CLI arguments. Secret values are never read. Full state semantics, scopes, authentication, limits and manual guides are in [Phase 2 service management](service-management.md).

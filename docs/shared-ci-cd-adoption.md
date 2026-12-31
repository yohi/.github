# Shared CI/CD adoption guide

[日本語](shared-ci-cd-adoption.ja.md) · [Workflow guide](common-ci-cd.md)

## First success: read-only recommendations

Requirements: Git, Python 3.11+, uv (or Python with PyYAML 6.0.3), and a trusted local checkout of the target. actionlint is recommended. The CLI needs a separate local checkout of the central repository. The CLI itself does not fetch, but cloning and initial uv dependency installation can use the network.

Choose an explicitly approved merged source SHA; do not automatically approve the latest master or a feature branch. For a new central checkout (choose a new directory):

```bash
git clone https://github.com/yohi/.github.git "$HOME/shared-github-infra"
git -C "$HOME/shared-github-infra" fetch origin master
git -C "$HOME/shared-github-infra" log -1 --format='%H' origin/master
```

Compare the approved SHA with the official merged history. Then set these variables in your shell (replace placeholders):

```bash
SOURCE="$HOME/shared-github-infra"
SOURCE_REF="APPROVED_FULL_COMMIT_SHA"
TARGET="/absolute/path/to/target-repository"

git -C "$SOURCE" merge-base --is-ancestor "$SOURCE_REF" origin/master &&
  git -C "$SOURCE" switch --detach "$SOURCE_REF"
```

If the check or checkout fails, stop. Do not discard local changes or overwrite an existing checkout. Verify the skill itself and catalog policy are from a trusted revision. The CLI's origin check is not remote authentication.

```bash
uv run --script "$SOURCE/skills/shared-ci-cd/scripts/cli.py" recommend \
  --repo "$TARGET" --source "$SOURCE" --source-ref "$SOURCE_REF"
```

Expected: JSON inventory and 31 recommendations, including existing references and HOLD items. No target files are written. Inventory is committed HEAD only; dirty edits are reported but not inspected. This is the direct CLI route; no agent installation is required.

## Install the skill for an agent

Copy the entire `skills/shared-ci-cd` directory from the trusted checkout, not just SKILL.md. Use a user-level location to avoid modifying the target repository merely to install the skill. Select one path per agent, avoiding duplicate skill names. These locations are documented by the respective vendors; actual loading of this skill in your installed versions has not been tested.

| Agent | Example user-level skill directory | Official reference |
| --- | --- | --- |
| OpenCode | ~/.config/opencode/skills/shared-ci-cd (also ~/.agents/skills/shared-ci-cd) | [Skills](https://opencode.ai/docs/skills/) |
| Claude Code | ~/.claude/skills/shared-ci-cd | [Agent Skills](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview) |
| Codex | ~/.agents/skills/shared-ci-cd | [Build skills](https://learn.chatgpt.com/docs/build-skills) |

Example for one selected location; stop if the destination already exists (including symlinks), and review updates separately:

```bash
(
  set -eu
  DEST="$HOME/.agents/skills/shared-ci-cd"
  test ! -e "$DEST" && test ! -L "$DEST" || exit 1
  mkdir -p "$(dirname "$DEST")"
  cp -a "$SOURCE/skills/shared-ci-cd" "$DEST"
)
```

Use the appropriate path from the table for your agent. Confirm the installed agent can discover shared-ci-cd; reload or restart if necessary. In Codex, select the skill with /skills or a $ mention. In other agents, ask to use shared-ci-cd explicitly and confirm the loaded SKILL.md path. If unavailable, use the [fallback prompt](../skills/shared-ci-cd/references/fallback-prompt.md) together with the trusted CLI. Do not grant additional permissions solely to make skill discovery work.

## Plan, approve and apply

Start in the target repository and tell the agent:

> Use shared-ci-cd to inspect this repository and propose a migration to the approved source SHA. Preserve existing checks, classify ADD/REPLACE/PRESERVE/HOLD, show the exact diff and plan digest, and stop before applying.

For the exact spec format and commands, follow the [CLI reference](../skills/shared-ci-cd/references/usage.md). It is the single maintained command reference. Use a clean, authorized feature/ or feat/ branch, a plan outside the target, and an explicitly approved digest. Begin with a single additive baseline or language CI caller; do not duplicate existing checks without a reason.

The catalog covers 31 workflows; 17 standalone read-only callers are eligible for generation, 14 security/coverage/release/deploy workflows require manual integration. [Migration policy](../skills/shared-ci-cd/references/migration-policy.md) defines those boundaries. The generator does not decide whether replacing tests is semantically safe. Any unparseable existing committed workflow (including unsupported YAML merge keys) blocks all plan generation, even ADD. Keep that workflow unchanged; use an explicitly approved manual path, or correct its YAML separately if genuinely necessary. Do not disable the guard.

For Phase 2 service-state inspection, optional recommendations, and an explicitly approved CodeQL Default Setup plan, use the separate online [`services.py` CLI](../skills/shared-ci-cd/references/service-management.md). It does not widen the offline workflow CLI or automatically install Apps, distribute secrets, change variables, import SonarQube Cloud projects, or edit caller workflows. Service registration and analysis state remain distinct from workflow presence.

Apply only after Owner approval. Verify before staging/committing: the verifier expects the same target HEAD and precisely the planned unstaged/untracked file. Validate generated caller CI if separately authorized. Review existing required checks and rulesets; if their state is unknown, preserve existing checks. Commit/push/PR creation are separate permissions; no automatic merge, release or deployment.

## Update and rollback

For a generated caller, use the update command with an equivalent spec (mode replace), a newly approved source SHA and the same plan/diff/approval/apply/verify sequence. The parsed document may change only its central workflow reference SHA. If the contract changed, or a non-generated/complex caller is involved, plan manual integration instead. Update the trusted skill files and source checkout deliberately; do not silently replace a user's existing installed skill.

If adoption causes a regression, stop subsequent rollout. Identify a previously known-good caller commit and source SHA. On a new authorized feature branch, restore the affected caller through a reviewed revert or explicit plan; do not force-push or blindly reset unrelated changes. Verify required-check compatibility and actual CI before merging. Reverting workflow YAML does not undo releases, deployments, package publishing or external side effects; those require separate service-specific recovery.

## Further reading

[CLI reference](../skills/shared-ci-cd/references/usage.md) · [Migration policy](../skills/shared-ci-cd/references/migration-policy.md) · [Templates](../templates/README.md). Report actual verification, residual HOLD items and the Owner decision; do not start additional review cycles automatically.

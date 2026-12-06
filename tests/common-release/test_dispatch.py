import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

WORKFLOWS = Path(".github/workflows")
SHA = "a" * 40
# Shape taken from the observed consumer PR #4 (before merge: pending label),
# including the v17.6.0 component branch despite include-component-in-tag=false.
BRANCH = "release-please--branches--master--components--opencode-tui-compact"
LABELS = ["release: version=0.1.0", "release: alpha"]
BODY = ":robot: I have created a release *beep* *boop*\n---\n\n\n## [0.2.0-alpha.1](https://github.com/example/repo/compare/v0.1.0-alpha.1...v0.2.0-alpha.1) (2026-12-06)\n\n### Features\n\n* feature\n\n---\nThis PR was generated with [Release Please](https://github.com/googleapis/release-please). See [documentation](https://github.com/googleapis/release-please#release-please)."
CONFIG = {"include-component-in-tag": False, "packages": {".": {"release-type": "node", "prerelease": True}}}
PR = {"number": 4, "state": "open", "base": {"ref": "master", "repo": {"full_name": "example/repo"}},
      "head": {"ref": BRANCH, "label": "example:" + BRANCH, "sha": SHA,
               "repo": {"full_name": "example/repo"}},
      "labels": [{"name": label} for label in ["autorelease: pending", *LABELS]], "body": BODY}


def step_script(workflow, name):
    source = (WORKFLOWS / workflow).read_text()
    step = source.split("      - name: " + name + "\n", 1)[1]
    block = step.split("        run: |\n", 1)[1].split("\n      - ", 1)[0]
    return "\n".join(line[10:] for line in block.splitlines())


MOCK = r"""
gh() {
  case "$*" in
    "api repos/example/repo/collaborators/"*"/permission --jq .permission")
      case "$2" in */"$DENIED_ACTOR"/permission) echo read;; *) echo write;; esac ;;
    "api repos/example/repo/git/ref/heads/master --jq .object.sha") echo "$MOCK_HEAD";;
    "api --paginate --method GET repos/example/repo/pulls "*"base=master"*) echo "$MOCK_PRS";;
    "api --paginate --method GET repos/example/repo/pulls "*)
      [[ "${MOCK_ALL_PRS:-}" != API_ERROR ]] || return 1
      printf '%s\n' "${MOCK_ALL_PRS:-$MOCK_PRS}";;
    "api repos/example/repo/issues/4 --jq "*) echo "$MOCK_LABELS";;
    "api --paginate repos/example/repo/issues/4/events --jq "*) echo "$MOCK_EVENTS";;
    "api repos/example/repo/pulls/4 --jq .head.sha") echo "$MOCK_HEAD";;
    *) echo "Unexpected gh: $*" >&2; return 1;;
  esac
}
git() {
  case "$*" in
    "rev-parse HEAD") echo "$GITHUB_SHA";;
    "tag --list v[0-9]*") echo v0.1.0-alpha.1;;
    *) return 1;;
  esac
}
npx() { printf '%s\n' "$@" > "$RUNNER_TEMP/npx-args"; }
export -f gh git npx
"""


class Dispatch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        shutil.copytree("scripts/common-release", self.root / "common-release")
        labels = LABELS
        (self.root / "package.json").write_text(json.dumps({"name": "@example/opencode-tui-compact", "version": "0.1.0-alpha.1"}))
        (self.root / ".release-please-manifest.json").write_text(json.dumps({".": "0.1.0-alpha.1"}))
        (self.root / ".release-please-config.json").write_text(json.dumps(CONFIG))
        self.env = dict(os.environ, RUNNER_TEMP=str(self.root),
                        GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_REPOSITORY="example/repo",
                        GITHUB_REF="refs/heads/master", GITHUB_SHA=SHA,
                        DEFAULT_BRANCH="master", GITHUB_ACTOR="owner",
                        TRIGGERING_ACTOR="owner", GH_TOKEN="fixture-only", MOCK_HEAD=SHA,
                        MOCK_PRS=json.dumps([PR]), MOCK_LABELS=json.dumps(labels),
                        MOCK_EVENTS=json.dumps([{"label": label, "actor": "writer"} for label in labels]),
                        DENIED_ACTOR="nobody", PR_HEAD_SHA=SHA, PR_NUMBER="4", LABEL_DRIVEN="true")

    def run_step(self, workflow, name, **overrides):
        return subprocess.run(["bash", "--noprofile", "--norc", "-c",
                               MOCK + "\n" + step_script(workflow, name)],
                              cwd=self.root, env=dict(self.env, **overrides),
                              text=True, capture_output=True, timeout=10)

    def dispatch(self, **overrides):
        return self.run_step("common-release-please.yml",
                             "Resolve authorized release labels and update release PR", **overrides)

    def test_dispatch_updates_existing_pr_only(self):
        result = self.dispatch()
        self.assertEqual(result.returncode, 0, result.stderr)
        args = (self.root / "npx-args").read_text().splitlines()
        self.assertIn("release-pr", args)
        self.assertNotIn("github-release", args)
        self.assertEqual(args[-2:], ["--release-as", "0.1.0-alpha.2"])

    def test_push_bootstrap_remains_available(self):
        result = self.dispatch(GITHUB_EVENT_NAME="push", MOCK_PRS="[]")
        self.assertEqual(result.returncode, 0, result.stderr)
        args = (self.root / "npx-args").read_text().splitlines()
        self.assertIn("release-pr", args)
        self.assertNotIn("--release-as", args)

    def test_dispatch_rejects_unsafe_or_missing_context(self):
        fork = dict(PR, head=dict(PR["head"], repo={"full_name": "other/repo"}))
        wrong_base = dict(PR, base={"ref": "other"})
        for overrides in (
            {"GITHUB_EVENT_NAME": "pull_request_target"},
            {"GITHUB_REF": "refs/heads/other"},
            {"MOCK_HEAD": "b" * 40},
            {"DENIED_ACTOR": "owner"},
            {"TRIGGERING_ACTOR": "other", "DENIED_ACTOR": "other"},
            {"DENIED_ACTOR": "writer"},
            {"MOCK_PRS": "[]"},
            {"MOCK_PRS": json.dumps([PR, dict(PR, number=5)])},
            {"MOCK_PRS": json.dumps([fork])},
            {"MOCK_PRS": json.dumps([wrong_base])},
            {"MOCK_LABELS": "[]"},
            {"MOCK_LABELS": json.dumps(["release: alpha", "release: beta"])},
        ):
            with self.subTest(overrides=overrides):
                result = self.dispatch(**overrides)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertFalse((self.root / "npx-args").exists())

    def assert_dispatch_denied(self, **overrides):
        marker = self.root / "npx-args"
        marker.unlink(missing_ok=True)
        result = self.dispatch(**overrides)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(marker.exists(), "write command reached")

    def test_dispatch_target_binding(self):
        # Independently fixed expected branch from upstream BranchName and Node strategy.
        prefix_only = dict(PR, head=dict(PR["head"], ref="release-please--branches--master--components--other"))
        missing_pending = dict(PR, labels=[{"name": label} for label in LABELS])
        snoozed = dict(PR, labels=[{"name": label} for label in ["autorelease: snooze", *LABELS]])
        snapshot = dict(PR, labels=[{"name": label} for label in ["autorelease: snapshot", *LABELS]])
        fork = dict(PR, number=5, head=dict(PR["head"], repo={"full_name": "other/repo"}))
        other_base = dict(PR, number=5, base=dict(PR["base"], ref="other"))
        for name, overrides in (
            ("T02 prefix-only", {"MOCK_PRS": json.dumps([prefix_only])}),
            ("T03 missing pending", {"MOCK_PRS": json.dumps([missing_pending])}),
            ("T03 snapshot", {"MOCK_PRS": json.dumps([snapshot])}),
            ("T04 changed PR identity", {"MOCK_ALL_PRS": json.dumps([dict(PR, number=5)])}),
            ("T04 changed selection", {"MOCK_ALL_PRS": json.dumps([dict(PR, labels=[{"name": "autorelease: pending"}, {"name": "release: beta"}])])}),
            ("T05 closed or removed", {"MOCK_ALL_PRS": "[]"}),
            ("T06 exact branch on fork", {"MOCK_ALL_PRS": json.dumps([PR]) + "\n" + json.dumps([fork])}),
            ("T06 same head other base", {"MOCK_ALL_PRS": json.dumps([PR, other_base])}),
            ("T07 snoozed label", {"MOCK_PRS": json.dumps([snoozed])}),
            ("T07 invalid body", {"MOCK_PRS": json.dumps([dict(PR, body="not a release PR")])}),
            ("T07 overflow body", {"MOCK_PRS": json.dumps([dict(PR, body="This release is too large to preview in the pull request body. View the full release notes here: https://github.com/example/repo/blob/notes/release-notes.md")])}),
            ("T08 inventory API failure", {"MOCK_ALL_PRS": "API_ERROR"}),
            ("T08 invalid JSON", {"MOCK_ALL_PRS": "invalid"}),
        ):
            with self.subTest(name=name):
                self.assert_dispatch_denied(**overrides)

    def test_dispatch_rejects_unsupported_config(self):
        config_file = self.root / ".release-please-config.json"
        for config in (
            dict(CONFIG, label="custom: pending"),
            dict(CONFIG, plugins=["node-workspace"]),
            dict(CONFIG, packages={".": CONFIG["packages"]["."], "other": {"release-type": "node"}}),
            dict(CONFIG, **{"separate-pull-requests": False}),
            dict(CONFIG, packages={".": {"release-type": "python"}}),
            dict(CONFIG, packages={".": {"release-type": "node", "component": "other"}}),
        ):
            with self.subTest(config=config):
                config_file.write_text(json.dumps(config))
                self.assert_dispatch_denied()
        config_file.unlink()
        self.assert_dispatch_denied()
        target = self.root / "other-config.json"
        target.write_text(json.dumps(CONFIG))
        config_file.symlink_to(target)
        self.assert_dispatch_denied()
        config_file.unlink()
        config_file.write_text(json.dumps(CONFIG))
        (self.root / "package.json").write_text(json.dumps({"name": "different-component", "version": "0.1.0-alpha.1"}))
        self.assert_dispatch_denied()

    def test_guard_rejects_old_candidate_and_stale_head(self):
        for candidate, head, accepted in (
            ("0.2.0-alpha.1", SHA, False),
            ("0.1.0-alpha.2", SHA, True),
            ("0.1.0-alpha.2", "b" * 40, False),
        ):
            with self.subTest(candidate=candidate, head=head):
                (self.root / "package.json").write_text(json.dumps({"version": candidate}))
                (self.root / ".release-please-manifest.json").write_text(json.dumps({".": candidate}))
                result = self.run_step("common-release-version-guard.yml",
                                       "Validate manifest, tag history and selected release labels",
                                       MOCK_HEAD=head)
                self.assertEqual(result.returncode == 0, accepted, result.stderr)

    def test_event_and_checkout_contract(self):
        source = (WORKFLOWS / "common-release-please.yml").read_text()
        self.assertNotIn("pull_request_target", source)
        release, label = source.split("  label-pr:\n", 1)
        self.assertIn("github.event_name == 'push'", release)
        self.assertNotIn("workflow_dispatch", release)
        self.assertIn("github.event_name == 'workflow_dispatch'", label)
        self.assertIn("github.event.repository.default_branch", label)
        self.assertIn("ref: " + "$" + "{{ github.sha }}", label)


if __name__ == "__main__":
    unittest.main()

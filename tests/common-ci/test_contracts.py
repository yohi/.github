from pathlib import Path
import subprocess
import unittest

import yaml

WORKFLOWS = Path(".github/workflows")


class Contracts(unittest.TestCase):
    def read(self, name):
        return (WORKFLOWS / (name + ".yml")).read_text()

    def test_read_only_ci_and_fixed_actions(self):
        for path in WORKFLOWS.glob("common-ci-*.yml"):
            source = path.read_text()
            self.assertNotIn("secrets:", source, path)
            self.assertNotIn("pull_request_target", source, path)
            self.assert_read_only_and_fixed_actions(source, path)

    def assert_read_only_and_fixed_actions(self, source, path):
        workflow = yaml.safe_load(source)

        def check_permissions(scope):
            if "permissions" not in scope:
                return
            permissions = scope["permissions"]
            if permissions == "read-all":
                return
            self.assertIsInstance(permissions, dict, path)
            for permission, access in permissions.items():
                self.assertIn(access, ("read", "none"), f"{path}: {permission}")

        def check_uses(scope):
            if "uses" not in scope:
                return
            value = scope["uses"]
            self.assertIsInstance(value, str, path)
            if not value.startswith("./"):
                self.assertRegex(value, r"@[0-9a-f]{40}\Z", path)

        check_permissions(workflow)
        for job in workflow["jobs"].values():
            check_permissions(job)
            check_uses(job)
            for step in job.get("steps", []):
                check_uses(step)

    def test_trivy_severity_filter_applies_to_sarif_output(self):
        # Without limit-severities-for-sarif, trivy-action drops `severity` for SARIF
        # and fails on findings of every severity.
        steps = yaml.safe_load(self.read("common-trivy"))["jobs"]["trivy"]["steps"]
        scan = next(step["with"] for step in steps
                    if step.get("uses", "").startswith("aquasecurity/trivy-action@"))
        self.assertEqual(scan["format"], "sarif")
        self.assertEqual(scan["severity"], "HIGH,CRITICAL")
        self.assertIs(scan.get("limit-severities-for-sarif"), True)

    def test_uses_guard_checks_jobs_steps_and_quoted_refs(self):
        sha = "a" * 40
        for value in (f"actions/checkout@{sha}", f"'actions/checkout@{sha}'",
                      f'"actions/checkout@{sha}"', "./local-action"):
            with self.subTest(value=value):
                self.assert_read_only_and_fixed_actions(
                    f"jobs: {{build: {{steps: [{{uses: {value}}}]}}}}", "fixture")
        for value in ("actions/checkout@v4", "'actions/checkout@v4'",
                      '"actions/checkout@v4"', "actions/checkout@" + "a" * 39):
            with self.subTest(value=value), self.assertRaises(AssertionError):
                self.assert_read_only_and_fixed_actions(
                    f"jobs:\n  build:\n    steps:\n      - uses: {value} # comment\n", "fixture")
        for value in (f"owner/repo/.github/workflows/ci.yml@{sha}",
                      "./.github/workflows/ci.yml"):
            self.assert_read_only_and_fixed_actions(
                f"jobs:\n  call:\n    uses: {value}\n", "fixture")
        with self.assertRaises(AssertionError):
            self.assert_read_only_and_fixed_actions(
                "jobs:\n  call:\n    uses: 'owner/repo/.github/workflows/ci.yml@main'\n", "fixture")

    def test_permissions_guard_checks_workflow_and_jobs(self):
        for value in ("read-all", "'read-all'", "{}", '{contents: "read", actions: none}',
                      "\n      contents: read"):
            with self.subTest(value=value):
                self.assert_read_only_and_fixed_actions(
                    f"permissions: {value}\njobs:\n  build: {{}}\n", "fixture")
                self.assert_read_only_and_fixed_actions(
                    f"jobs:\n  build:\n    permissions: {value}\n", "fixture")
        for value in ("write-all", "'write-all'", '{contents: "write"}',
                      "{issues: write}", "\n      packages: write # comment"):
            with self.subTest(value=value):
                with self.assertRaises(AssertionError):
                    self.assert_read_only_and_fixed_actions(
                        f"permissions: {value}\njobs:\n  build: {{}}\n", "fixture")
                with self.assertRaises(AssertionError):
                    self.assert_read_only_and_fixed_actions(
                        f"permissions: read-all\njobs:\n  build:\n    permissions: {value}\n", "fixture")

    def test_isolation_and_deployment_guards(self):
        for name in ("common-ci-docker", "common-ci-offline"):
            source = self.read(name)
            for flag in ("--network none", "--read-only", "--cap-drop ALL", "--user 1000:1000", "no-new-privileges"):
                self.assertIn(flag, source, name)
        self.assertIn("@sha256:", self.read("common-ci-offline"))
        for name in ("common-deploy-cloudflare", "common-deploy-pages", "common-deploy-bitbucket"):
            source = self.read(name)
            self.assertIn("github.event.repository.default_branch", source)
            self.assertIn('[[ "$actual" == "$GITHUB_SHA" ]]', source)
            self.assertIn("cancel-in-progress: false", source)
            self.assertNotIn("pull_request_target", source)
        bitbucket = self.read("common-deploy-bitbucket")
        self.assertIn("git push --atomic", bitbucket)
        self.assertNotIn("git push --force", bitbucket)
        self.assertIn("refusing to overwrite", bitbucket)
        terraform = self.read("common-ci-terraform")
        self.assertIn("-backend=false", terraform)
        self.assertIn("-lockfile=readonly", terraform)
        self.assertNotIn("terraform apply", terraform)
        self.assertNotIn("terraform plan", terraform)

    def test_bitbucket_credentials_fail_closed_before_git(self):
        source = self.read("common-deploy-bitbucket")
        snippet = source.split("      - name: Publish staged files with a non-force atomic branch and tag push\n", 1)[1].split("        run: |\n", 1)[1]
        script = "\n".join(line[10:] for line in snippet.splitlines())
        first_git = 'git check-ref-format --branch "$BB_BRANCH"'
        prefix, separator, _ = script.partition(first_git)
        self.assertEqual(separator, first_git)
        # Execute the actual workflow prefix through its first Git call, mocked locally.
        script = "git() { echo GIT_REACHED; }\n" + prefix + first_git + "\n"
        for token, user in (("dummy-token", "dummy-user"), ("dummy-token", ""),
                            ("", "dummy-user"), ("", "")):
            with self.subTest(token_present=bool(token), user_present=bool(user)):
                result = subprocess.run(
                    ["bash", "--noprofile", "--norc", "-c", script],
                    env={"BB_TOKEN": token, "BB_USER": user, "BB_WORKSPACE": "example",
                         "BB_REPO": "example", "BB_BRANCH": "main"},
                    capture_output=True, text=True, timeout=5,
                )
                if token and user:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "GIT_REACHED\n")
                else:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")

    def test_payload_guard_rejects_mismatch_symlink_and_git(self):
        import tempfile
        import os
        for name in ("common-deploy-cloudflare", "common-deploy-bitbucket"):
            source = self.read(name)
            snippet = source.split("      - name: Validate same-run deployment payload\n", 1)[1].split("        run: |\n", 1)[1].split("\n      - ", 1)[0]
            script = "\n".join(line[10:] for line in snippet.splitlines())
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / "common-deploy-artifact"
                root.mkdir()
                payload = root / "payload"
                payload.mkdir()
                (payload / "file").write_text("fixture")
                marker = root / "source-sha.txt"
                marker.write_text("bad")
                env = dict(os.environ, RUNNER_TEMP=tmp, GITHUB_SHA="expected")
                def run():
                    return subprocess.run(["bash", "-c", script], env=env, capture_output=True).returncode
                self.assertNotEqual(run(), 0, name)
                marker.write_text("expected\n")
                self.assertEqual(run(), 0, name)
                (payload / "link").symlink_to(payload / "file")
                self.assertNotEqual(run(), 0, name)
                (payload / "link").unlink()
                (payload / ".git").mkdir()
                self.assertNotEqual(run(), 0, name)


if __name__ == "__main__":
    unittest.main()

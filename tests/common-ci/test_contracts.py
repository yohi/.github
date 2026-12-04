from pathlib import Path
import re
import subprocess
import unittest

WORKFLOWS = Path(".github/workflows")


class Contracts(unittest.TestCase):
    def read(self, name):
        return (WORKFLOWS / (name + ".yml")).read_text()

    def test_read_only_ci_and_fixed_actions(self):
        for path in WORKFLOWS.glob("common-ci-*.yml"):
            source = path.read_text()
            self.assertNotIn("secrets:", source, path)
            self.assertNotIn("write\n", source, path)
            self.assertNotIn("pull_request_target", source, path)
            for value in re.findall(r"^\s*uses: (\S+)", source, re.M):
                if not value.startswith("./"):
                    self.assertRegex(value, r"@[0-9a-f]{40}$", path)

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

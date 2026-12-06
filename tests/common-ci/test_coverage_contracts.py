from pathlib import Path
import os
import subprocess
import tempfile
import unittest

import yaml


class CoverageContracts(unittest.TestCase):
    def workflow(self, name):
        return yaml.safe_load(Path(f".github/workflows/common-{name}.yml").read_text())

    def test_pr_is_explicit_and_restricted(self):
        for name in ("codecov", "sonarcloud"):
            with self.subTest(name=name):
                wf = self.workflow(name)
                inputs = wf[True]["workflow_call"]["inputs"]
                self.assertIs(inputs["enable_pull_request"]["default"], False)
                job = wf["jobs"][name]
                gate = job["if"]
                for required in (
                    "github.event_name == 'push'",
                    "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)",
                    "inputs.enable_pull_request && github.event_name == 'pull_request'",
                    "github.event.pull_request.head.repo.full_name == github.repository",
                    "github.event.pull_request.base.repo.full_name == github.repository",
                    "github.event.pull_request.base.ref == github.event.repository.default_branch",
                    "github.event.pull_request.user.type == 'User'",
                    "github.event.pull_request.author_association == 'OWNER'",
                    "github.event.pull_request.author_association == 'MEMBER'",
                    "github.event.pull_request.author_association == 'COLLABORATOR'",
                ):
                    self.assertIn(required, gate)
                self.assertNotIn("pull_request_target", gate)
                self.assertEqual(job["permissions"], {"contents": "read"})
                self.assertEqual(wf["permissions"], {"contents": "read"})
                steps = job["steps"]
                self.assertFalse(steps[0]["with"]["persist-credentials"])
                self.assertEqual(steps[0]["with"]["ref"],
                    "${{ github.event_name == 'pull_request' && github.event.pull_request.head.sha || github.sha }}")
                self.assertIn("$(git rev-parse HEAD)", steps[1]["run"])
                for step in steps:
                    if "uses" in step:
                        self.assertRegex(step["uses"], r"@[0-9a-f]{40}$")

    def test_actual_report_guard(self):
        sha = "a" * 40
        for name in ("codecov", "sonarcloud"):
            steps = self.workflow(name)["jobs"][name]["steps"]
            script = next(s["run"] for s in steps if s.get("name") == "Require exact coverage report")
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / ".common-coverage"
                root.mkdir()
                report = root / "lcov.info"
                marker = root / "source-sha.txt"
                def run(event="pull_request", filename="lcov.info"):
                    return subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script],
                        cwd=tmp, env=dict(os.environ, REPORT=filename, EVENT_NAME=event,
                                          EXPECTED_SHA=sha), capture_output=True, timeout=5).returncode
                self.assertNotEqual(run("push"), 0)
                report.write_text("coverage\n")
                self.assertEqual(run("push"), 0)
                self.assertNotEqual(run(), 0)
                marker.write_text("b" * 40 + "\n")
                self.assertNotEqual(run(), 0)
                marker.write_text(sha)
                self.assertNotEqual(run(), 0)
                marker.write_text(sha + "\n")
                self.assertEqual(run(), 0)
                for unsafe in ("../lcov.info", "/etc/passwd", "source-sha.txt", "./source-sha.txt", "bad path"):
                    self.assertNotEqual(run(filename=unsafe), 0)
                report.unlink()
                report.mkdir()
                self.assertNotEqual(run(), 0)
                report.rmdir()
                report.symlink_to(marker)
                self.assertNotEqual(run(), 0)

    def test_sonar_defaults_and_optional_import(self):
        wf = self.workflow("sonarcloud")
        inputs = wf[True]["workflow_call"]["inputs"]
        self.assertIs(inputs["import_coverage"]["default"], True)
        self.assertIs(inputs["wait_for_quality_gate"]["default"], False)
        steps = wf["jobs"]["sonarcloud"]["steps"]
        for step in steps:
            if (step.get("name") in ("Require a clean coverage destination", "Require exact coverage report")
                    or step.get("uses", "").startswith("actions/download-artifact@")):
                self.assertEqual(step["if"], "${{ inputs.import_coverage }}")
        scan = steps[-1]
        self.assertNotIn("if", scan)
        self.assertIn("inputs.wait_for_quality_gate", scan["with"]["args"])

    def test_codecov_attribution_and_advisory_policy(self):
        step = self.workflow("codecov")["jobs"]["codecov"]["steps"][-1]
        self.assertIs(step["with"]["disable_search"], True)
        self.assertIs(step["with"]["fail_ci_if_error"], True)
        self.assertIn("github.event.pull_request.head.sha", step["with"]["override_commit"])
        self.assertIn("github.event.pull_request.number", step["with"]["override_pr"])
        policy = yaml.safe_load(Path("templates/codecov.yml.example").read_text())
        statuses = policy["coverage"]["status"]
        for key in ("patch", "project"):
            self.assertIs(statuses[key]["default"]["informational"], True)
        self.assertEqual(statuses["patch"]["default"]["target"], "80%")
        self.assertEqual(statuses["project"]["default"]["target"], "auto")
        self.assertEqual(statuses["project"]["default"]["threshold"], "0%")


if __name__ == "__main__":
    unittest.main()

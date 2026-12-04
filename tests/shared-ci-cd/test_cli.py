import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skills/shared-ci-cd/scripts/cli.py"
spec = importlib.util.spec_from_file_location("shared_ci_cd", SCRIPT)
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True, stderr=subprocess.DEVNULL).strip()


class Adoption(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ref = git(ROOT, "rev-parse", "HEAD")
        cls.catalog = cli.catalog(cli.trusted_source(ROOT, cls.ref), cls.ref)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "target"
        self.repo.mkdir()
        git(self.repo, "init", "-b", "feature/adoption")
        git(self.repo, "config", "user.name", "fixture")
        git(self.repo, "config", "user.email", "fixture@example.invalid")
        (self.repo / "package.json").write_text('{"scripts":{"test":"node --test"}}\n')
        (self.repo / "package-lock.json").write_text("{}\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-m", "fixture")
        self.spec = {"path": ".github/workflows/shared.yml", "name": "Shared CI",
                     "events": ["push", "pull_request"], "branches": ["master"],
                     "jobs": [{"id": "baseline", "workflow": "common-baseline"},
                              {"id": "test", "workflow": "common-ci-node", "inputs": {"commands": "npm test"}}]}

    def plan(self, **kwargs):
        return cli.make_plan(self.repo, ROOT, self.ref, self.spec, **kwargs)

    def commit_file(self, path, content):
        file = self.repo / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content)
        git(self.repo, "add", path)
        git(self.repo, "commit", "-m", "fixture workflow")
        return file

    def test_catalog_matches_31_workflows_and_actual_contracts(self):
        self.assertEqual(len(self.catalog), 31)
        self.assertEqual(self.catalog["common-ci-node"]["inputs"]["commands"]["required"], True)
        self.assertEqual(self.catalog["common-deploy-bitbucket"]["secrets"], ["BITBUCKET_TOKEN"])
        self.assertEqual(self.catalog["common-deploy-pages"]["permissions"]["id-token"], "write")
        self.assertEqual(self.catalog["common-baseline"]["permissions"], {"contents": "read"})

    def test_inspect_and_candidates_are_read_only(self):
        before = git(self.repo, "rev-parse", "HEAD")
        result = cli.recommendations(self.repo, self.catalog)
        candidates = {x["workflow"]: x["status"] for x in result["recommendations"]}
        self.assertEqual(candidates["common-ci-node"], "CANDIDATE")
        self.assertEqual(candidates["common-deploy-bitbucket"], "HOLD_MANUAL_INTEGRATION")
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), before)

    def test_plan_apply_verify_and_scope(self):
        self.commit_file(".github/workflows/original.yml", "name: Existing\non: push\njobs: {old: {runs-on: ubuntu-latest, steps: [{run: 'true'}]}}\n")
        before = git(self.repo, "rev-parse", "HEAD")
        plan = self.plan()
        self.assertEqual(plan, self.plan())
        self.assertFalse((self.repo / self.spec["path"]).exists())
        with self.assertRaises(cli.Rejected):
            cli.apply_plan(plan, "wrong")
        result = cli.apply_plan(plan, plan["approval_digest"])
        self.assertEqual(result["result"], "APPLIED_LOCAL_ONLY")
        self.assertEqual(cli.verify_plan(plan, run_lint=False)["approved_bytes"], "PASS")
        text = (self.repo / self.spec["path"]).read_text()
        self.assertIn(f"@{self.ref}", text)
        self.assertEqual(cli.parse_yaml(text)["on"]["push"]["branches"], ["master"])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), before)
        self.assertTrue((self.repo / ".github/workflows/original.yml").exists())
        self.assertEqual(cli.recommendations(self.repo, self.catalog)["inventory"]["dirty"], True)
        with self.assertRaises(cli.Rejected):
            cli.apply_plan(plan, plan["approval_digest"])

    def test_stale_head_and_tampered_plan_rejected(self):
        plan = self.plan()
        git(self.repo, "commit", "--allow-empty", "-m", "new head")
        with self.assertRaises(cli.Rejected):
            cli.apply_plan(plan, plan["approval_digest"])
        path = Path(self.temp.name) / "plan.json"
        plan["body"]["spec"]["name"] = "tampered"
        path.write_text(json.dumps(plan))
        with self.assertRaises(cli.Rejected):
            cli.load_plan(path)

    def test_reject_privileged_input_and_duplicate_checks(self):
        for job in (
            {"id": "bad", "workflow": "common-deploy-bitbucket"},
            {"id": "bad", "workflow": "common-semgrep"},
            {"id": "bad", "workflow": "common-ci-node", "inputs": {"commands": 1}},
            {"id": "bad", "workflow": "common-ci-node", "inputs": {"commands": "\x24{{ secrets.X }}"}},
            {"id": "bad", "workflow": "common-ci-node", "inputs": {"commands": "npm test", "working_directory": "../outside"}},
            {"id": "bad", "workflow": "common-ci-offline", "inputs": {"commands": "true", "image": "python:latest"}},
        ):
            with self.subTest(job=job), self.assertRaises(cli.Rejected):
                self.spec["jobs"] = [job]
                self.plan()
        self.spec["jobs"] = [{"id": "all", "workflow": "common-baseline"},
                             {"id": "dup", "workflow": "common-gitleaks"}]
        with self.assertRaises(cli.Rejected):
            self.plan()

    def test_reject_symlink_ignored_collision_and_main(self):
        external = Path(self.temp.name) / "external"
        external.mkdir()
        (self.repo / ".github").symlink_to(external, target_is_directory=True)
        with self.assertRaises(cli.Rejected):
            self.plan()
        (self.repo / ".github").unlink()
        self.commit_file(".gitignore", ".github/\n")
        ignored = self.repo / self.spec["path"]
        ignored.parent.mkdir(parents=True)
        ignored.write_text("do not overwrite")
        with self.assertRaises(cli.Rejected):
            self.plan()
        self.assertEqual(ignored.read_text(), "do not overwrite")
        ignored.unlink()
        with self.assertRaises(cli.Rejected):
            self.plan()
        self.assertFalse(ignored.exists())
        git(self.repo, "branch", "-m", "main")
        with self.assertRaises(cli.Rejected):
            self.plan()

    def test_explicit_simple_replace_and_preserve_complex(self):
        self.spec["mode"] = "replace"
        self.spec["jobs"] = [{"id": "test", "workflow": "common-ci-node", "inputs": {"commands": "npm test"}}]
        self.commit_file(self.spec["path"], "name: Shared CI\non:\n  push:\n    branches: [master]\n  pull_request:\n    branches: [master]\npermissions: {contents: read}\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps: [{run: npm test}]\n")
        plan = self.plan()
        self.assertEqual(cli.apply_plan(plan, plan["approval_digest"])["change_scope"], "PASS")
        git(self.repo, "add", self.spec["path"])
        git(self.repo, "commit", "-m", "caller")
        self.spec["jobs"][0]["id"] = "different"
        with self.assertRaises(cli.Rejected):
            self.plan()
        self.spec["jobs"][0]["id"] = "test"
        self.spec["jobs"][0]["inputs"]["commands"] = "npm run different"
        with self.assertRaises(cli.Rejected):
            self.plan(update=True)

    def test_update_only_changes_approved_source_ref(self):
        self.spec["jobs"] = [{"id": "baseline", "workflow": "common-baseline"}]
        plan = self.plan()
        cli.apply_plan(plan, plan["approval_digest"])
        git(self.repo, "add", self.spec["path"])
        git(self.repo, "commit", "-m", "caller")
        source = Path(self.temp.name) / "central"
        subprocess.run(["git", "clone", "--no-hardlinks", "--quiet", str(ROOT), str(source)],
                       check=True, capture_output=True)
        git(source, "remote", "set-url", "origin", "https://github.com/yohi/.github.git")
        git(source, "config", "user.name", "fixture")
        git(source, "config", "user.email", "fixture@example.invalid")
        git(source, "commit", "--allow-empty", "-m", "new source revision")
        ref = git(source, "rev-parse", "HEAD")
        self.spec["mode"] = "replace"
        updated = cli.make_plan(self.repo, source, ref, self.spec, update=True)
        self.assertEqual(cli.apply_plan(updated, updated["approval_digest"])["approved_bytes"], "PASS")
        self.assertIn("@" + ref, (self.repo / self.spec["path"]).read_text())

    def test_untrusted_yaml_duplicate_and_on_key(self):
        self.assertIn("on", cli.parse_yaml("on: push\njobs: {}\n"))
        with self.assertRaises(cli.Rejected):
            cli.parse_yaml("on: push\non: pull_request\njobs: {}\n")

    def test_new_plan_file_exclusive_and_outside_repo(self):
        plan = self.plan()
        out = Path(self.temp.name) / "plan.json"
        cli.save_new_json(out, plan, self.repo)
        self.assertEqual(cli.load_plan(out), plan)
        with self.assertRaises(FileExistsError):
            cli.save_new_json(out, plan, self.repo)
        with self.assertRaises(cli.Rejected):
            cli.save_new_json(self.repo / "plan.json", plan, self.repo)

if __name__ == "__main__":
    unittest.main()

"""Exercise the actual embedded recovery shell against a local Git repo and fake APIs."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import textwrap
import unittest

WORKFLOW = Path(".github/workflows/common-recover-pending-release.yml")
SCRIPT = textwrap.dedent(WORKFLOW.read_text().split("        run: |\n", 1)[1])

MOCK = r'''#!/usr/bin/env python3
import base64, hashlib, json, os, pathlib, shutil, subprocess, sys
p = pathlib.Path(os.environ["MOCK_STATE"])
s = json.loads(p.read_text())
args = sys.argv[1:]
tool = pathlib.Path(sys.argv[0]).name
def save():
    p.write_text(json.dumps(s))
def emit(v):
    print(json.dumps(v))
def mutate(name):
    s["writes"].append(name)
    save()
def fail():
    sys.exit(1)
if tool == "npm":
    if args[0] == "view":
        if "dist.integrity" in args:
            if s["integrity"] is None:
                emit({"error": {"code": "E404"}})
                fail()
            emit(s["integrity"])
        elif "dist-tags.latest" in args:
            emit(s["latest"])
        else: fail()
    elif args[0] == "publish":
        mutate("publish")
        s["integrity"] = "sha512-" + base64.b64encode(hashlib.sha512(pathlib.Path(args[1]).read_bytes()).digest()).decode()
        s["latest"] = "2.3.0"
        save()
    else: fail()
elif args[:2] == ["release", "create"]:
    mutate("release")
    subprocess.run(["git", "tag", args[2], args[args.index("--target") + 1]], check=True)
    s["release"] = True
    save()
elif args[:2] == ["release", "view"]:
    if not s["release"]: fail()
    if "assets" in args:
        emit({"assets": [{"name": "fixture.tgz"}] if s["asset"] else []})
    else: print("true")
elif args[:2] == ["release", "upload"]:
    mutate("upload")
    if s["fail_upload"]: fail()
    shutil.copyfile(args[3], p.parent / "uploaded.tgz")
    s["asset"] = True
    save()
elif args[:2] == ["release", "download"]:
    if not s["asset"]: fail()
    shutil.copyfile(p.parent / "uploaded.tgz", pathlib.Path(args[args.index("--dir") + 1]) / "fixture.tgz")
elif args[0] == "api":
    endpoint = next(a for a in args if a.startswith("repos/"))
    if "/git/ref/heads/" in endpoint:
        print(s["sha"])
    elif "/collaborators/" in endpoint:
        print("admin")
    elif "/git/ref/tags/" in endpoint:
        emit({"object": {"type": "commit", "sha": subprocess.check_output(["git", "rev-list", "-n", "1", endpoint.rsplit("/", 1)[-1]], text=True).strip()}})
    elif endpoint.endswith("/pulls"):
        emit([s["pr"]] * s["pending_count"])
    elif endpoint.endswith("/pulls/71"):
        emit(s["pr"])
    elif "/issues/71/labels" in endpoint:
        if "POST" in args:
            mutate("label-tagged")
            s["pr"]["labels"].append({"name": "autorelease: tagged"})
            save()
        elif "DELETE" in args:
            mutate("label-pending-delete")
            s["pr"]["labels"] = [l for l in s["pr"]["labels"] if l["name"] != "autorelease: pending"]
            save()
        else:
            emit(s["pr"]["labels"])
    else: fail()
else: fail()
'''


@unittest.skipUnless(all(shutil.which(x) for x in ("git", "node", "jq", "openssl", "bash")), "runner dependencies missing")
class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.run_git("init", "-b", "master")
        self.run_git("config", "user.name", "Fixture")
        self.run_git("config", "user.email", "fixture@example.invalid")
        pkg = {"name": "@fixture/pkg", "version": "2.3.0", "publishConfig": {"registry": "https://npm.pkg.github.com"}}
        (self.repo / "package.json").write_text(json.dumps(pkg))
        (self.repo / ".release-please-manifest.json").write_text(json.dumps({".": "2.3.0"}))
        self.run_git("add", ".")
        self.run_git("commit", "-m", "release")
        old = self.run_git("rev-parse", "HEAD")
        self.run_git("commit", "--allow-empty", "-m", "tested recovery")
        sha = self.run_git("rev-parse", "HEAD")
        package_dir = self.repo / ".common-recovery-artifact"
        package_dir.mkdir()
        self.artifact = package_dir / "fixture.tgz"
        with tarfile.open(self.artifact, "w:gz") as archive:
            raw = json.dumps(pkg).encode()
            entry = tarfile.TarInfo("package/package.json")
            entry.size = len(raw)
            archive.addfile(entry, io.BytesIO(raw))
        self.state_path = self.root / "state.json"
        pr = {
            "number": 71, "merged": True, "merged_at": "2026-01-01T00:00:00Z",
            "merge_commit_sha": old, "title": "chore(master): release 2.3.0",
            "base": {"ref": "master", "repo": {"full_name": "fixture/pkg"}},
            "head": {"ref": "release-please--branches--master--components--pkg", "repo": {"full_name": "fixture/pkg"}},
            "labels": [{"name": "autorelease: pending"}],
        }
        self.set_state({"sha": sha, "pr": pr, "pending_count": 1, "release": False,
                        "asset": False, "integrity": None, "latest": None, "writes": [], "fail_upload": False})
        mock_dir = self.root / "bin"
        mock_dir.mkdir()
        for tool in ("gh", "npm"):
            path = mock_dir / tool
            path.write_text(MOCK)
            path.chmod(0o700)
        runner = self.root / "runner"
        runner.mkdir()
        self.env = dict(os.environ, PATH=f"{mock_dir}:{os.environ['PATH']}", MOCK_STATE=str(self.state_path),
                        GITHUB_SHA=sha, EXPECTED_SHA=sha, GITHUB_REPOSITORY="fixture/pkg",
                        GITHUB_ACTOR="fixture", GITHUB_TRIGGERING_ACTOR="fixture", DEFAULT_BRANCH="master",
                        OWNER="fixture", VERSION="2.3.0", FILE="fixture.tgz",
                        DIGEST=hashlib.sha256(self.artifact.read_bytes()).hexdigest(), RUNNER_TEMP=str(runner))

    def run_git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, stderr=subprocess.DEVNULL, text=True).strip()

    def state(self):
        return json.loads(self.state_path.read_text())

    def set_state(self, value):
        self.state_path.write_text(json.dumps(value))

    def run_recovery(self):
        # Failed-job retry uses a fresh runner temp but the exact same artifact.
        asset_dir = Path(self.env["RUNNER_TEMP"]) / "recovered-asset"
        if asset_dir.exists():
            shutil.rmtree(asset_dir)
        return subprocess.run(["bash", "-c", SCRIPT], cwd=self.repo, env=self.env, capture_output=True, text=True)

    def test_shell_syntax(self):
        result = subprocess.run(["bash", "-n"], input=SCRIPT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_success(self):
        result = self.run_recovery()
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(self.state()["writes"], ["release", "publish", "upload", "label-tagged", "label-pending-delete"])
        self.assertEqual(self.run_git("rev-list", "-n", "1", "v2.3.0"), self.env["EXPECTED_SHA"])

    def test_wrong_sha_or_digest_never_writes(self):
        for key in ("EXPECTED_SHA", "DIGEST"):
            with self.subTest(key=key):
                previous = self.env[key]
                self.env[key] = "0" * len(previous)
                self.assertNotEqual(self.run_recovery().returncode, 0)
                self.assertEqual(self.state()["writes"], [])
                self.env[key] = previous

    def test_ambiguous_pending_never_writes(self):
        s = self.state()
        s["pending_count"] = 2
        self.set_state(s)
        self.assertNotEqual(self.run_recovery().returncode, 0)
        self.assertEqual(self.state()["writes"], [])

    def test_resume_after_upload_failure_without_republishing(self):
        s = self.state()
        s["fail_upload"] = True
        self.set_state(s)
        self.assertNotEqual(self.run_recovery().returncode, 0)
        self.assertEqual(self.state()["writes"], ["release", "publish", "upload"])
        s = self.state()
        s["fail_upload"] = False
        self.set_state(s)
        result = self.run_recovery()
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(self.state()["writes"], ["release", "publish", "upload", "upload", "label-tagged", "label-pending-delete"])

    def test_registry_conflict_never_overwrites(self):
        self.run_git("tag", "v2.3.0")
        s = self.state()
        s.update(release=True, integrity="sha512-conflict")
        self.set_state(s)
        self.assertNotEqual(self.run_recovery().returncode, 0)
        self.assertEqual(self.state()["writes"], [])

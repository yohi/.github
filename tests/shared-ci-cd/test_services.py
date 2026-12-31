import base64
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "skills/shared-ci-cd/scripts/services.py"
spec = importlib.util.spec_from_file_location("shared_ci_cd_services", SCRIPT)
services = importlib.util.module_from_spec(spec)
spec.loader.exec_module(services)


class FakeAPI:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def request(self, path, method="GET", body=None):
        self.calls.append((path, method, body))
        key = (method, path)
        if key in self.responses:
            value = self.responses[key]
        else:
            value = self.responses.get(path)
        if isinstance(value, Exception):
            raise value
        if value is None:
            raise AssertionError(f"Unexpected API call: {method} {path}")
        return value


class ServiceManagement(unittest.TestCase):
    def test_repository_names_are_validated_before_api_use(self):
        self.assertEqual(services.parse_repository("yohi/example"), ("yohi", "example"))
        for value in (
            "../example",
            "yohi/example;touch",
            "yohi/example?x=1",
            "https://github.com/yohi/example",
            "yohi/",
        ):
            with self.subTest(value=value), self.assertRaises(services.Rejected):
                services.parse_repository(value)

    def test_workflow_evidence_does_not_claim_service_configuration(self):
        workflows = [
            {
                "path": ".github/workflows/security.yml",
                "refs": ["yohi/.github/.github/workflows/common-semgrep.yml@abc"],
            }
        ]
        result = services.workflow_state("semgrep", workflows)
        self.assertEqual(result["configuration"], "UNKNOWN")
        self.assertEqual(result["workflow"], "ENABLED")
        self.assertEqual(result["workflow_evidence"], [".github/workflows/security.yml"])

    def test_workflow_comments_do_not_count_as_service_installations(self):
        workflows = [{
            "path": ".github/workflows/test.yml",
            "text": "# uses: github/codeql-action/init@v4\n"
                    "# common-codeql is mentioned in this comment only\n"
                    "name: tests\njobs:\n  test:\n    steps:\n      - run: echo safe\n",
        }]
        self.assertEqual(services.workflow_state("codeql", workflows)["workflow"], "DISABLED")
        self.assertFalse(services.has_advanced_codeql(workflows))
        self.assertEqual(services.advanced_setup_state(workflows), "UNKNOWN")

    def test_common_codeql_reference_is_advanced_setup_evidence(self):
        workflows = [{
            "path": ".github/workflows/codeql.yml",
            "text": "jobs:\n  analyze:\n    uses: yohi/.github/.github/workflows/common-codeql.yml@abc\n",
        }]
        self.assertTrue(services.has_advanced_codeql(workflows))

    def test_workflow_uses_extracts_step_actions_and_reusable_jobs(self):
        workflow = [{
            "path": ".github/workflows/codeql.yml",
            "text": "name: CodeQL\non: push\njobs:\n"
                    "  analyze:\n    uses: yohi/.github/.github/workflows/common-codeql.yml@abc\n"
                    "  scan:\n    steps:\n"
                    "      - uses: github/codeql-action/init@v4\n"
                    "      - run: echo done\n",
        }]
        self.assertEqual(
            services.workflow_uses(workflow[0]["text"]),
            [
                "yohi/.github/.github/workflows/common-codeql.yml@abc",
                "github/codeql-action/init@v4",
            ],
        )
        self.assertTrue(services.has_advanced_codeql(workflow))

    def test_indirect_reusable_and_composite_references_are_unknown_not_absent(self):
        for reference in (
            "someone/ci/.github/workflows/security.yml@v1",
            "./.github/actions/security-wrapper",
        ):
            workflow = [{
                "path": ".github/workflows/ci.yml",
                "text": f"jobs:\n  scan:\n    uses: {reference}\n",
            }]
            with self.subTest(reference=reference):
                self.assertEqual(services.advanced_setup_state(workflow), "UNKNOWN")

    def test_advanced_setup_state_preserves_direct_positive_and_clear_negative(self):
        direct = [{"path": ".github/workflows/codeql.yml",
                   "text": "jobs:\n  scan:\n    steps:\n"
                           "      - uses: github/codeql-action/init@v4\n"}]
        clear = [{"path": ".github/workflows/test.yml",
                  "text": "jobs:\n  test:\n    steps: []\n"}]
        self.assertEqual(services.advanced_setup_state(direct), "ENABLED")
        self.assertEqual(services.advanced_setup_state(clear), "UNKNOWN")

    def test_empty_workflow_inventory_is_unknown_for_external_codeql(self):
        api = FakeAPI({
            "/repos/yohi/example/contents/.github/workflows?ref=main":
                ([{"type": "file", "name": "README.md",
                   "path": ".github/workflows/README.md"}], {}, 200),
        })
        workflows, inventory_state = services.workflow_inventory(api, "yohi", "example", "main")
        self.assertEqual(inventory_state, "NOT_CONFIGURED")
        self.assertEqual(workflows, [])
        self.assertEqual(services.advanced_setup_state(workflows), "UNKNOWN")
        self.assertEqual(len(api.calls), 1)

    def test_workflow_inventory_rejects_truncated_directory_at_1000_entries(self):
        entries = [{"type": "file", "name": f"{index}.yml",
                    "path": f".github/workflows/{index}.yml"} for index in range(1000)]
        api = FakeAPI({
            "/repos/yohi/example/contents/.github/workflows?ref=main": (entries, {}, 200),
        })
        with self.assertRaisesRegex(services.Rejected, "(?i)(complete|1000|tree)"):
            services.workflow_inventory(api, "yohi", "example", "main")

    def test_codeql_plan_holds_remote_mutations_even_with_no_local_workflow(self):
        plan = services.create_codeql_plan(
            {"id": 7, "full_name": "yohi/example", "owner": "yohi", "visibility": "public"},
            {"state": "not-configured"}, "configured", False, "ENABLED",
            now=1_800_000_000,
            required_checks_snapshot={
                "state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                "branch_required_checks": {"contexts": [], "checks": []}, "rulesets": [],
            },
        )
        self.assertEqual(plan["body"]["operation"], "BLOCKED")
        self.assertIn("hold", plan["body"]["operation_reason"].lower())

    def test_codeql_plan_blocks_when_inventory_contains_only_non_workflow_files(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/contents/.github/workflows?ref=main":
                ([{"type": "file", "name": "README.md",
                   "path": ".github/workflows/README.md"}], {}, 200),
            "/repos/yohi/example/code-scanning/default-setup": ({"state": "not-configured"}, {}, 200),
            "/repos/yohi/example/branches/main/protection/required_status_checks":
                ({"contexts": [], "checks": []}, {}, 200),
            "/repos/yohi/example/rulesets?includes_parents=true&per_page=100&page=1": ([], {}, 200),
        })
        plan = services.codeql_plan("yohi/example", api, "configured")
        self.assertEqual(plan["body"]["advanced_setup_state"], "UNKNOWN")
        self.assertEqual(plan["body"]["operation"], "BLOCKED")
        self.assertFalse(any(method == "PATCH" for _, method, _ in api.calls))

    def test_recomputed_digest_cannot_release_old_apply_plan_from_write_hold(self):
        plan = services.create_codeql_plan(
            {"id": 7, "full_name": "yohi/example", "owner": "yohi", "visibility": "public"},
            {"state": "not-configured"}, "configured", False, "ENABLED",
            now=1_800_000_000,
            required_checks_snapshot={
                "state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                "branch_required_checks": {"contexts": [], "checks": []}, "rulesets": [],
            },
        )
        plan["body"]["operation"] = "APPLY"
        plan["body"]["operation_reason"] = None
        plan["digest"] = services.plan_digest(plan["body"])
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/code-scanning/default-setup": ({"state": "not-configured"}, {}, 200),
        })
        with self.assertRaisesRegex(services.Rejected, "hold"):
            services.apply_codeql_plan(plan, plan["digest"], api, now=1_800_000_001)
        self.assertEqual([call[1] for call in api.calls], ["GET", "GET"])

    def test_external_run_and_direct_codeql_command_are_not_mistaken_for_absence(self):
        external = [{"path": ".github/workflows/ci.yml",
                     "text": "jobs:\n  scan:\n    steps:\n      - run: ./scripts/security.sh\n"}]
        direct = [{"path": ".github/workflows/ci.yml",
                   "text": "jobs:\n  scan:\n    steps:\n      - run: codeql database analyze db\n"}]
        self.assertEqual(services.advanced_setup_state(external), "UNKNOWN")
        self.assertEqual(services.advanced_setup_state(direct), "ENABLED")

    def test_workflow_inventory_rejects_unparseable_workflow(self):
        api = FakeAPI({
            "/repos/yohi/example/contents/.github/workflows?ref=main":
                ([{"type": "file", "name": "codeql.yml",
                   "path": ".github/workflows/codeql.yml"}], {}, 200),
            "/repos/yohi/example/contents/.github/workflows/codeql.yml?ref=main":
                ({"encoding": "base64", "content": "bmFtZTogWw=="}, {}, 200),
        })
        with self.assertRaisesRegex(services.Rejected, "(?i)workflow"):
            services.workflow_inventory(api, "yohi", "example", "main")

    def test_workflow_uses_rejects_duplicate_and_merge_keys(self):
        for text in (
            "jobs:\n  scan: {steps: []}\njobs:\n  alternate: {steps: []}\n",
            "defaults: &shared {runs-on: ubuntu-latest}\njobs:\n  scan:\n    <<: *shared\n    steps: []\n",
        ):
            with self.subTest(text=text), self.assertRaises(services.Rejected):
                services.workflow_uses(text)

    def test_workflow_uses_rejects_unsupported_job_and_step_shapes(self):
        for text in (
            "jobs:\n  scan: {}\n",
            "jobs:\n  scan:\n    steps:\n      - name: no execution\n",
        ):
            with self.subTest(text=text), self.assertRaises(services.Rejected):
                services.workflow_uses(text)

    def test_workflow_inventory_404_does_not_prove_advanced_setup_absent(self):
        api = FakeAPI({
            "/repos/yohi/example/contents/.github/workflows?ref=main":
                services.APIError(404),
        })
        with self.assertRaisesRegex(services.Rejected, "(?i)workflow"):
            services.workflow_inventory(api, "yohi", "example", "main")

    def test_codeql_plan_rejects_incomplete_workflow_inventory(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/contents/.github/workflows?ref=main":
                services.APIError(403),
        })
        with self.assertRaises(services.APIError):
            services.codeql_plan("yohi/example", api, "configured")
        self.assertFalse(any(method == "PATCH" for _, method, _ in api.calls))

    def test_codeql_apply_rejects_incomplete_workflow_inventory_without_patch(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        checks = {"state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                  "branch_required_checks": {"contexts": [], "checks": []}, "rulesets": []}
        plan = services.create_codeql_plan(repository, {"state": "not-configured"}, "configured",
                                           False, "ENABLED", now=1_800_000_000,
                                           required_checks_snapshot=checks)
        api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/code-scanning/default-setup": ({"state": "not-configured"}, {}, 200),
            "/repos/yohi/example/contents/.github/workflows?ref=main":
                services.APIError(403),
        })
        with self.assertRaisesRegex(services.Rejected, "blocked"):
            services.apply_codeql_plan(plan, plan["digest"], api, now=1_800_000_001)
        self.assertFalse(api.calls)

    def test_codeql_apply_rejects_indirect_reusable_workflow_without_patch(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        checks = {"state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                  "branch_required_checks": {"contexts": [], "checks": []}, "rulesets": []}
        plan = services.create_codeql_plan(
            repository, {"state": "not-configured"}, "configured", False, "ENABLED",
            now=1_800_000_000, required_checks_snapshot=checks,
        )
        workflow = "jobs:\n  scan:\n    uses: someone/ci/.github/workflows/security.yml@v1\n"
        content = base64.b64encode(workflow.encode()).decode()
        api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/code-scanning/default-setup":
                ({"state": "not-configured"}, {}, 200),
            "/repos/yohi/example/contents/.github/workflows?ref=main":
                ([{"type": "file", "name": "ci.yml", "path": ".github/workflows/ci.yml"}], {}, 200),
            "/repos/yohi/example/contents/.github/workflows/ci.yml?ref=main":
                ({"encoding": "base64", "content": content}, {}, 200),
        })
        with self.assertRaisesRegex(services.Rejected, "blocked"):
            services.apply_codeql_plan(plan, plan["digest"], api, now=1_800_000_001)
        self.assertFalse(any(method == "PATCH" for _, method, _ in api.calls))

    def test_inspection_marks_advanced_setup_unknown_when_workflows_are_unavailable(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"type": "Organization"}}
        api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/contents/.github/workflows?ref=main":
                services.APIError(403),
            "/repos/yohi/example/actions/secrets?per_page=100&page=1": ({"secrets": []}, {}, 200),
            "/repos/yohi/example/actions/variables?per_page=100&page=1": ({"variables": []}, {}, 200),
            "/repos/yohi/example/contents/codecov.yml?ref=main": services.APIError(404),
            "/user/installations?per_page=100&page=1": ({"installations": []}, {}, 200),
            "/repos/yohi/example/code-scanning/default-setup":
                ({"state": "configured", "query_suite": "default"}, {}, 200),
            "/repos/yohi/example/commits/main": ({"sha": "head-sha"}, {}, 200),
            "/repos/yohi/example/code-scanning/analyses?per_page=100&page=1": ([], {}, 200),
        })
        result = services.inspect_repository("yohi/example", api, env={})
        self.assertEqual(result["services"]["codeql"]["advanced_setup"], "UNKNOWN")
        for name in ("semgrep", "trivy", "snyk", "codecov"):
            with self.subTest(service=name):
                service = result["services"][name]
                self.assertEqual(service["workflow"], "UNKNOWN")
                self.assertEqual(service["configuration"], "UNKNOWN")
                self.assertEqual(service["reason_code"], "WORKFLOW_INVENTORY_UNAVAILABLE")
        self.assertEqual(result["services"]["semgrep"]["sarif_upload"], "UNKNOWN")
        self.assertEqual(result["services"]["trivy"]["sarif_upload"], "UNKNOWN")
        self.assertEqual(result["services"]["codecov"]["oidc"]["workflow_opt_in"], "UNKNOWN")

    def test_selected_inspection_status_ignores_unselected_service_unknown(self):
        inspection = {"repository": "yohi/example", "status": "PARTIAL",
                      "services": {
                          "semgrep": {"configuration": "NOT_CONFIGURED", "workflow": "DISABLED"},
                          "sonarcloud": {"configuration": "UNKNOWN"},
                      }}
        result = services.select_service(inspection, "semgrep")
        self.assertEqual(result["status"], "COMPLETE")

    def test_workflow_option_must_be_in_target_job_or_step_with_mapping(self):
        markers = ["semgrep/semgrep-action"]
        valid = """jobs:
  scan:
    steps:
      - uses: semgrep/semgrep-action@v1
        with:
          upload_sarif: true
"""
        unrelated_job = """jobs:
  scan:
    steps:
      - uses: semgrep/semgrep-action@v1
  other:
    steps:
      - uses: example/action@v1
        with:
          upload_sarif: true
"""
        run_example = """jobs:
  scan:
    steps:
      - uses: semgrep/semgrep-action@v1
        run: "with: upload_sarif: true"
"""
        self.assertTrue(services.workflow_option_enabled(valid, markers, "upload_sarif"))
        self.assertFalse(services.workflow_option_enabled(unrelated_job, markers, "upload_sarif"))
        self.assertFalse(services.workflow_option_enabled(run_example, markers, "upload_sarif"))

    def test_human_output_includes_github_app_service_manual_guides(self):
        guide = {"status": "MANUAL_REQUIRED", "reason": "Check app access.",
                 "configuration_url": "https://github.com/settings/installations",
                 "steps": ["Review repository access."], "verification_command": "verify",
                 "impact": ["Service may be unavailable."]}
        rendered = services.human_output({"repository": "yohi/example", "status": "PARTIAL",
                                          "services": {"github_app": {"services": {
                                              "sonarqubecloud": {"state": "UNKNOWN",
                                                                 "manual_guide": guide}}}}})
        self.assertIn("Service: sonarqubecloud", rendered)
        self.assertIn("Review repository access.", rendered)

    def test_ruleset_snapshot_preserves_full_rules_and_conditions(self):
        ruleset = {
            "id": 17,
            "name": "scan",
            "source": "yohi",
            "source_type": "Repository",
            "enforcement": "active",
            "target": "branch",
            "conditions": {"ref_name": {"include": ["refs/heads/main"], "exclude": []}},
            "rules": [
                {"type": "code_scanning", "parameters": {"code_scanning_tools": [{"tool": "CodeQL"}]}},
                {"type": "creation"},
            ],
        }
        api = FakeAPI({
            "/repos/yohi/example/branches/main/protection/required_status_checks":
                ({"contexts": [], "checks": []}, {}, 200),
            "/repos/yohi/example/rulesets?includes_parents=true&per_page=100&page=1":
                ([{"id": 17, "name": "scan", "source": "yohi", "source_type": "Repository",
                   "enforcement": "active", "target": "branch"}], {}, 200),
            "/repos/yohi/example/rulesets/17?includes_parents=true":
                (ruleset, {}, 200),
        })
        snapshot = services.read_required_checks_snapshot(api, "yohi", "example", "main")
        self.assertEqual(snapshot["rulesets"][0]["conditions"], ruleset["conditions"])
        self.assertEqual(snapshot["rulesets"][0]["rules"], ruleset["rules"])

    def test_ruleset_detail_failure_or_id_mismatch_keeps_snapshot_unknown(self):
        summary = {"id": 17, "name": "scan", "source": "yohi", "source_type": "Organization",
                   "enforcement": "active", "target": "branch"}
        for detail in (services.APIError(403), {"id": 18, "enforcement": "active",
                                               "target": "branch", "conditions": {}, "rules": []}):
            api = FakeAPI({
                "/repos/yohi/example/branches/main/protection/required_status_checks":
                    ({"contexts": [], "checks": []}, {}, 200),
                "/repos/yohi/example/rulesets?includes_parents=true&per_page=100&page=1":
                    ([summary], {}, 200),
                "/repos/yohi/example/rulesets/17?includes_parents=true":
                    detail if isinstance(detail, Exception) else (detail, {}, 200),
            })
            snapshot = services.read_required_checks_snapshot(api, "yohi", "example", "main")
            with self.subTest(detail=detail):
                self.assertEqual(snapshot["state"], "UNKNOWN")
                self.assertIsNone(snapshot["rulesets"])

    def test_ruleset_summary_and_detail_conflict_keeps_snapshot_unknown(self):
        summary = {"id": 17, "name": "scan", "source": "yohi", "source_type": "Repository",
                   "enforcement": "active", "target": "branch", "conditions": {},
                   "rules": [{"type": "creation"}]}
        detail = {**summary, "conditions": {"ref_name": {"include": ["refs/heads/main"], "exclude": []}}}
        api = FakeAPI({
            "/repos/yohi/example/branches/main/protection/required_status_checks":
                ({"contexts": [], "checks": []}, {}, 200),
            "/repos/yohi/example/rulesets?includes_parents=true&per_page=100&page=1":
                ([summary], {}, 200),
            "/repos/yohi/example/rulesets/17?includes_parents=true": (detail, {}, 200),
        })
        snapshot = services.read_required_checks_snapshot(api, "yohi", "example", "main")
        self.assertEqual(snapshot["state"], "UNKNOWN")
        self.assertIsNone(snapshot["rulesets"])

    def test_ambiguous_branch_protection_404_keeps_snapshot_unknown(self):
        api = FakeAPI({
            "/repos/yohi/example/branches/main/protection/required_status_checks":
                services.APIError(404),
            "/repos/yohi/example/rulesets?includes_parents=true&per_page=100&page=1":
                ([], {}, 200),
        })
        snapshot = services.read_required_checks_snapshot(api, "yohi", "example", "main")
        self.assertEqual(snapshot["state"], "UNKNOWN")

    def test_malformed_ruleset_keeps_required_check_snapshot_unknown(self):
        api = FakeAPI({
            "/repos/yohi/example/branches/main/protection/required_status_checks":
                ({"contexts": [], "checks": []}, {}, 200),
            "/repos/yohi/example/rulesets?includes_parents=true&per_page=100&page=1":
                ([{"id": 17, "enforcement": "active", "target": "branch", "rules": []}], {}, 200),
        })
        snapshot = services.read_required_checks_snapshot(api, "yohi", "example", "main")
        self.assertEqual(snapshot["state"], "UNKNOWN")
        self.assertIsNone(snapshot["rulesets"])

    def test_ruleset_permission_failure_keeps_snapshot_unknown(self):
        api = FakeAPI({
            "/repos/yohi/example/branches/main/protection/required_status_checks":
                ({"contexts": [], "checks": []}, {}, 200),
            "/repos/yohi/example/rulesets?includes_parents=true&per_page=100&page=1":
                services.APIError(403),
        })
        snapshot = services.read_required_checks_snapshot(api, "yohi", "example", "main")
        self.assertEqual(snapshot["state"], "UNKNOWN")
        self.assertIsNone(snapshot["rulesets"])

    def test_unknown_rulesets_are_treated_as_possible_codeql_requirement(self):
        snapshot = {
            "branch_required_checks": {"contexts": [], "checks": []},
            "rulesets": None,
        }

        self.assertTrue(services.has_possible_codeql_requirement(snapshot))

    def test_codeql_disable_is_blocked_when_required_checks_might_depend_on_codeql(self):
        repository = {"id": 7, "full_name": "yohi/example", "owner": "yohi", "visibility": "public"}
        snapshot = {"state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                    "branch_required_checks": {"contexts": ["CodeQL / Analyze"], "checks": []},
                    "rulesets": []}
        plan = services.create_codeql_plan(
            repository, {"state": "configured", "query_suite": "default"},
            "not-configured", False, "ENABLED", now=1_800_000_000,
            required_checks_snapshot=snapshot,
        )
        self.assertEqual(plan["body"]["operation"], "BLOCKED")
        self.assertIn("required", plan["body"]["operation_reason"].lower())

    def test_codeql_disable_is_blocked_for_active_ruleset_scanning_requirement(self):
        repository = {"id": 7, "full_name": "yohi/example", "owner": "yohi", "visibility": "public"}
        snapshot = {"state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                    "branch_required_checks": {"contexts": [], "checks": []},
                    "rulesets": [{"id": 17, "enforcement": "active", "target": "branch",
                                  "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"]}},
                                  "rules": [{"type": "code_scanning",
                                             "parameters": {"code_scanning_tools": [{"tool": "CodeQL"}]}}],
                                  "required_checks": []}]}
        plan = services.create_codeql_plan(
            repository, {"state": "configured", "query_suite": "default"},
            "not-configured", False, "ENABLED", now=1_800_000_000,
            required_checks_snapshot=snapshot,
        )
        self.assertEqual(plan["body"]["operation"], "BLOCKED")

    def test_codeql_disable_is_blocked_when_active_ruleset_check_shape_is_unknown(self):
        repository = {"id": 7, "full_name": "yohi/example", "owner": "yohi", "visibility": "public"}
        snapshot = {"state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                    "branch_required_checks": {"contexts": [], "checks": []},
                    "rulesets": [{"id": 17, "enforcement": "active", "target": "branch",
                                  "conditions": {}, "rules": [{"type": "required_status_checks"}]}]}
        plan = services.create_codeql_plan(
            repository, {"state": "configured", "query_suite": "default"},
            "not-configured", False, "ENABLED", now=1_800_000_000,
            required_checks_snapshot=snapshot,
        )
        self.assertEqual(plan["body"]["operation"], "BLOCKED")

    def test_codeql_apply_hold_rejects_mutation_before_ruleset_write(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        original_ruleset = {
            "id": 17, "name": "rules", "source": "yohi", "source_type": "Repository",
            "enforcement": "active", "target": "branch",
            "conditions": {"ref_name": {"include": ["refs/heads/main"], "exclude": []}},
            "rules": [{"type": "creation"}],
        }
        snapshot_api = FakeAPI({
            "/repos/yohi/example/branches/main/protection/required_status_checks":
                ({"contexts": [], "checks": []}, {}, 200),
            "/repos/yohi/example/rulesets?includes_parents=true&per_page=100&page=1":
                ([{key: original_ruleset[key] for key in
                   ("id", "name", "source", "source_type", "enforcement", "target")}], {}, 200),
            "/repos/yohi/example/rulesets/17?includes_parents=true": (original_ruleset, {}, 200),
        })
        snapshot = services.read_required_checks_snapshot(snapshot_api, "yohi", "example", "main")
        plan = services.create_codeql_plan(
            repository, {"state": "not-configured"}, "configured", False, "ENABLED",
            now=1_800_000_000, required_checks_snapshot=snapshot,
        )
        changed_ruleset = {
            **original_ruleset,
            "conditions": {"ref_name": {"include": ["refs/heads/release"], "exclude": []}},
        }
        api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/code-scanning/default-setup": ({"state": "not-configured"}, {}, 200),
            "/repos/yohi/example/contents/.github/workflows?ref=main": ([], {}, 200),
            "/repos/yohi/example/branches/main/protection/required_status_checks":
                ({"contexts": [], "checks": []}, {}, 200),
            "/repos/yohi/example/rulesets?includes_parents=true&per_page=100&page=1":
                ([{key: changed_ruleset[key] for key in
                   ("id", "name", "source", "source_type", "enforcement", "target")}], {}, 200),
            "/repos/yohi/example/rulesets/17?includes_parents=true": (changed_ruleset, {}, 200),
        })
        with self.assertRaisesRegex(services.Rejected, "blocked"):
            services.apply_codeql_plan(plan, plan["digest"], api, now=1_800_000_001)
        self.assertFalse(any(method == "PATCH" for _, method, _ in api.calls))

    def test_codeql_disable_plan_is_held_even_with_complete_empty_required_checks(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        snapshot = {"state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                    "branch_required_checks": {"contexts": [], "checks": []}, "rulesets": []}
        plan = services.create_codeql_plan(
            repository, {"state": "configured", "query_suite": "default"},
            "not-configured", False, "ENABLED", now=1_800_000_000,
            required_checks_snapshot=snapshot,
        )
        self.assertEqual(plan["body"]["operation"], "BLOCKED")
        self.assertIn("hold", plan["body"]["operation_reason"].lower())
        api = FakeAPI({})
        with self.assertRaisesRegex(services.Rejected, "blocked"):
            services.apply_codeql_plan(plan, plan["digest"], api, now=1_800_000_001)
        self.assertFalse(api.calls)

    def test_approved_digest_cannot_override_required_check_disable_hold(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        checks = {"state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                  "branch_required_checks": {"contexts": ["CodeQL"], "checks": []}, "rulesets": []}
        plan = services.create_codeql_plan(
            repository, {"state": "configured", "query_suite": "default"},
            "not-configured", False, "ENABLED", now=1_800_000_000,
            required_checks_snapshot=checks,
        )
        plan["body"]["operation"] = "APPLY"
        plan["body"]["operation_reason"] = None
        plan["digest"] = services.plan_digest(plan["body"])
        api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/code-scanning/default-setup":
                ({"state": "configured", "query_suite": "default"}, {}, 200),
            "/repos/yohi/example/contents/.github/workflows?ref=main":
                ([], {}, 200),
            "/repos/yohi/example/branches/main/protection/required_status_checks":
                ({"contexts": ["CodeQL"], "checks": []}, {}, 200),
            "/repos/yohi/example/rulesets?includes_parents=true&per_page=100&page=1": ([], {}, 200),
        })
        with self.assertRaisesRegex(services.Rejected, "hold"):
            services.apply_codeql_plan(plan, plan["digest"], api, now=1_800_000_001)
        self.assertFalse(any(method == "PATCH" for _, method, _ in api.calls))

    def test_blocked_codeql_disable_plan_cannot_issue_patch(self):
        repository = {"id": 7, "full_name": "yohi/example", "owner": "yohi", "visibility": "public"}
        snapshot = {"state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                    "branch_required_checks": {"contexts": ["CodeQL"], "checks": []}, "rulesets": []}
        plan = services.create_codeql_plan(
            repository, {"state": "configured", "query_suite": "default"},
            "not-configured", False, "ENABLED", now=1_800_000_000,
            required_checks_snapshot=snapshot,
        )
        api = FakeAPI({})
        with self.assertRaisesRegex(services.Rejected, "blocked"):
            services.apply_codeql_plan(plan, plan["digest"], api, now=1_800_000_001)
        self.assertFalse(api.calls)

    def test_codeql_plan_rejects_inconsistent_creation_and_expiry_timestamps(self):
        repository = {"id": 7, "full_name": "yohi/example", "owner": "yohi", "visibility": "public"}
        plan = services.create_codeql_plan(
            repository, {"state": "not-configured"}, "configured", False, "ENABLED",
            now=1_800_000_000,
        )
        plan["body"]["expires_at"] += 1
        plan["digest"] = services.plan_digest(plan["body"])
        with self.assertRaisesRegex(services.Rejected, "expiry"):
            services.apply_codeql_plan(plan, plan["digest"], FakeAPI({}), now=1_800_000_001)

    def test_codeql_apply_mutation_hold_prevents_patch(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        checks = {"state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                  "branch_required_checks": {"contexts": [], "checks": []}, "rulesets": []}
        plan = services.create_codeql_plan(
            repository, {"state": "not-configured"}, "configured", False, "ENABLED",
            now=1_800_000_000, required_checks_snapshot=checks,
        )
        api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/code-scanning/default-setup": ({"state": "not-configured"}, {}, 200),
            "/repos/yohi/example/contents/.github/workflows?ref=main": ([], {}, 200),
            "/repos/yohi/example/branches/main/protection/required_status_checks":
                ({"contexts": [], "checks": []}, {}, 200),
            "/repos/yohi/example/rulesets?includes_parents=true&per_page=100&page=1": ([], {}, 200),
        })
        with self.assertRaisesRegex(services.Rejected, "blocked"):
            services.apply_codeql_plan(
                plan, plan["digest"], api, now=1_800_000_001
            )
        self.assertFalse(api.calls)

    def test_codeql_no_change_rechecks_identity_and_current_state(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        plan = services.create_codeql_plan(
            repository, {"state": "configured", "query_suite": "default"},
            "configured", False, "UNKNOWN", now=1_800_000_000,
        )
        api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/code-scanning/default-setup":
                ({"state": "configured", "query_suite": "default"}, {}, 200),
        })
        result = services.apply_codeql_plan(
            plan, plan["digest"], api, now=1_800_000_001, expected_repository="yohi/example"
        )
        self.assertEqual(result["result"], "NO_CHANGE")
        self.assertEqual(len(api.calls), 2)
        self.assertFalse(any(method == "PATCH" for _, method, _ in api.calls))

    def test_codeql_no_change_rejects_stale_state(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        plan = services.create_codeql_plan(
            repository, {"state": "configured", "query_suite": "default"},
            "configured", False, "UNKNOWN", now=1_800_000_000,
        )
        api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/code-scanning/default-setup": ({"state": "not-configured"}, {}, 200),
        })
        with self.assertRaisesRegex(services.Rejected, "state changed"):
            services.apply_codeql_plan(plan, plan["digest"], api, now=1_800_000_001)
        self.assertFalse(any(method == "PATCH" for _, method, _ in api.calls))

    def test_codeql_analysis_pass_requires_matching_tool_ref_and_head_commit(self):
        api = FakeAPI({
            "/repos/yohi/example/commits/main":
                ({"sha": "head-sha"}, {}, 200),
            "/repos/yohi/example/code-scanning/analyses?per_page=100&page=1":
                ([{"tool": {"name": "CodeQL"}, "ref": "refs/heads/main",
                   "commit_sha": "head-sha", "error": None, "created_at": "now"}], {}, 200),
        })
        result = services.codeql_analysis_state(api, "yohi", "example", "main")
        self.assertEqual(result["state"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "ANALYSIS_PROVENANCE_UNAVAILABLE")
        self.assertEqual(result["observed_analyses"][0]["commit_sha"], "head-sha")

    def test_codeql_analysis_aggregates_multiple_current_rows_without_hiding_failure(self):
        rows = [
            {"tool": {"name": "CodeQL"}, "ref": "refs/heads/main",
             "commit_sha": "head-sha", "error": "", "category": "language:python"},
            {"tool": {"name": "CodeQL"}, "ref": "refs/heads/main",
             "commit_sha": "head-sha", "error": "database failed", "category": "language:go"},
        ]
        api = FakeAPI({
            "/repos/yohi/example/commits/main": ({"sha": "head-sha"}, {}, 200),
            "/repos/yohi/example/code-scanning/analyses?per_page=100&page=1": (rows, {}, 200),
        })
        result = services.codeql_analysis_state(api, "yohi", "example", "main")
        self.assertEqual(result["state"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "ANALYSIS_PROVENANCE_UNAVAILABLE")
        self.assertEqual([row["state"] for row in result["observed_analyses"]], ["PASS", "FAIL"])


    def test_codeql_analysis_ignores_other_tools_and_stale_commits(self):
        for row in (
            {"tool": {"name": "Other"}, "ref": "refs/heads/main", "commit_sha": "head-sha", "error": None},
            {"tool": {"name": "CodeQL"}, "ref": "refs/heads/main", "commit_sha": "old-sha", "error": None},
        ):
            with self.subTest(row=row):
                api = FakeAPI({
                    "/repos/yohi/example/commits/main": ({"sha": "head-sha"}, {}, 200),
                    "/repos/yohi/example/code-scanning/analyses?per_page=100&page=1": ([row], {}, 200),
                })
                result = services.codeql_analysis_state(api, "yohi", "example", "main")
                self.assertEqual(result["state"], "UNKNOWN")
                self.assertEqual(result["reason_code"], "NO_CURRENT_CODEQL_ANALYSIS")

    def test_codeql_analysis_error_is_fail_not_pass(self):
        api = FakeAPI({
            "/repos/yohi/example/commits/main": ({"sha": "head-sha"}, {}, 200),
            "/repos/yohi/example/code-scanning/analyses?per_page=100&page=1":
                ([{"tool": {"name": "CodeQL"}, "ref": "refs/heads/main",
                   "commit_sha": "head-sha", "error": "database initialization failed"}], {}, 200),
        })
        result = services.codeql_analysis_state(api, "yohi", "example", "main")
        self.assertEqual(result["state"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "ANALYSIS_PROVENANCE_UNAVAILABLE")
        self.assertEqual(result["observed_analyses"][0]["state"], "FAIL")

    def test_codeql_analysis_permission_error_remains_unknown(self):
        metadata = {"visibility": "public", "default_branch": "main",
                    "owner": {"type": "Organization"}}
        api = FakeAPI({
            "/repos/yohi/example/code-scanning/default-setup":
                ({"state": "configured", "query_suite": "default"}, {}, 200),
            "/repos/yohi/example/commits/main": services.APIError(403),
        })
        result = services._inspect_codeql(metadata, api, "yohi", "example", [])
        self.assertEqual(result["analysis"]["state"], "UNKNOWN")
        self.assertEqual(services.service_verification_status(result), "PARTIAL")

    def test_verify_status_is_scoped_to_selected_service(self):
        inspection = {
            "status": "PARTIAL",
            "services": {
                "semgrep": {"configuration": "NOT_CONFIGURED", "workflow": "DISABLED"},
                "codeql": {"configuration": "UNKNOWN", "reason_code": "API_UNAVAILABLE"},
            },
        }
        with patch.object(services, "inspect_repository", return_value=inspection):
            result = services.verify("yohi/example", FakeAPI({}), "semgrep")
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(result["result"]["configuration"], "NOT_CONFIGURED")
        self.assertEqual(
            services.service_verification_status(
                {"configuration": "ENABLED", "analysis": {"state": "UNKNOWN"}}
            ),
            "PARTIAL",
        )
        self.assertEqual(
            services.service_verification_status(
                {"configuration": "ENABLED", "coverage": {"state": "ENABLED", "result": "UNKNOWN"}}
            ),
            "PARTIAL",
        )

    def test_selected_codecov_unknown_coverage_is_partial_but_unrelated_failure_isolated(self):
        inspection = {"status": "PARTIAL", "services": {
            "codecov": {"configuration": "ENABLED", "workflow": "ENABLED",
                        "coverage": {"state": "ENABLED", "result": "UNKNOWN"}},
            "codeql": {"configuration": "UNKNOWN"},
        }}
        with patch.object(services, "inspect_repository", return_value=inspection):
            result = services.verify("yohi/example", FakeAPI({}), "codecov")
        self.assertEqual(result["status"], "PARTIAL")

    def test_selected_unconfigured_codecov_is_complete_when_read_is_confirmed(self):
        inspection = {"status": "PARTIAL", "services": {
            "codecov": {"configuration": "NOT_CONFIGURED", "workflow": "DISABLED",
                        "execution": {"state": "NOT_RUN"}},
            "codeql": {"configuration": "UNKNOWN"},
        }}
        with patch.object(services, "inspect_repository", return_value=inspection):
            result = services.verify("yohi/example", FakeAPI({}), "codecov")
        self.assertEqual(result["status"], "COMPLETE")

    def test_unavailable_workflow_inventory_marks_codecov_workflow_and_execution_unknown(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"type": "Organization"}}
        api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/contents/.github/workflows?ref=main":
                services.APIError(403),
            "/repos/yohi/example/actions/secrets?per_page=100&page=1": ({"secrets": []}, {}, 200),
            "/repos/yohi/example/actions/variables?per_page=100&page=1": ({"variables": []}, {}, 200),
            "/repos/yohi/example/contents/codecov.yml?ref=main": services.APIError(404),
            "/user/installations?per_page=100&page=1": ({"installations": []}, {}, 200),
            "/repos/yohi/example/code-scanning/default-setup": ({"state": "not-configured"}, {}, 200),
        })
        result = services.inspect_repository("yohi/example", api, env={})
        codecov = result["services"]["codecov"]
        self.assertEqual(codecov["workflow"], "UNKNOWN")
        self.assertEqual(codecov["execution"]["state"], "UNKNOWN")

    def test_present_workflow_execution_starts_unknown_until_history_is_checked(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"type": "Organization"}}
        workflow = {
            "path": ".github/workflows/security.yml",
            "text": "jobs:\n  scan:\n    steps:\n"
                    "      - uses: semgrep/semgrep-action@v1\n",
        }
        api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/contents/codecov.yml?ref=main": services.APIError(404),
        })
        with patch.object(services, "workflow_inventory", return_value=([workflow], "ENABLED")), \
                patch.object(services, "_secret_presence", return_value={"state": "UNKNOWN"}), \
                patch.object(services, "inspect_github_apps", return_value={"services": {}}), \
                patch.object(services, "list_secret_names", return_value=[]), \
                patch.object(services, "list_variables", return_value=[]), \
                patch.object(services, "_inspect_codeql", return_value={"configuration": "UNKNOWN"}), \
                patch.object(services, "_inspect_sonar", return_value={"configuration": "UNKNOWN"}), \
                patch.object(services, "_inspect_codecov", return_value={"configuration": "UNKNOWN"}):
            result = services.inspect_repository("yohi/example", api, env={})
        self.assertEqual(result["services"]["semgrep"]["workflow"], "ENABLED")
        self.assertEqual(result["services"]["semgrep"]["execution"]["state"], "UNKNOWN")

    def test_verify_partial_status_returns_nonzero_cli_exit(self):
        result = {"repository": "yohi/example", "service": "codeql", "status": "PARTIAL",
                  "result": {"configuration": "ENABLED",
                             "analysis": {"state": "UNKNOWN", "reason_code": "ANALYSIS_UNCONFIRMED"}}}
        output = io.StringIO()
        with patch.object(services, "GitHubAPI", return_value=FakeAPI({})), \
                patch.object(services, "verify", return_value=result), \
                contextlib.redirect_stdout(output):
            code = services.main(["verify", "--repo", "yohi/example", "--service", "codeql"])
        self.assertEqual(code, 3)

    def test_missing_workflow_is_not_configured_not_unknown(self):
        result = services.workflow_state("trivy", [])
        self.assertEqual(result["configuration"], "NOT_CONFIGURED")
        self.assertEqual(result["workflow"], "DISABLED")

    def test_service_scoped_recommendation_returns_only_requested_service(self):
        inspection = {"repository": "yohi/example", "services": {
            name: {"configuration": "UNKNOWN"} for name in services.SERVICE_NAMES
        }}
        result = services.recommendations(inspection, service="codeql")
        self.assertEqual([item["service"] for item in result["recommendations"]], ["codeql"])

    def test_free_only_recommendation_uses_policy_default_for_each_service(self):
        inspection = {"repository": "yohi/example", "services": {
            name: {"configuration": "NOT_CONFIGURED"} for name in services.SERVICE_NAMES
        }}
        result = services.recommendations(inspection)
        self.assertTrue(result["free_only"])
        self.assertEqual({item["mode"] for item in result["recommendations"]}, {"FREE_ONLY"})

    def test_codeql_unknown_or_ineligible_entitlement_is_not_preferred(self):
        for eligibility, expected in (("UNKNOWN", "CONDITIONAL"), ("NOT_APPLICABLE", "NOT_APPLICABLE")):
            with self.subTest(eligibility=eligibility):
                inspection = {"repository": "yohi/example", "services": {
                    "codeql": {"configuration": "NOT_CONFIGURED", "eligibility": eligibility},
                }}
                result = services.recommendations(inspection, service="codeql")
                self.assertEqual(result["recommendations"][0]["recommendation"], expected)
                self.assertEqual(result["recommendations"][0]["mode"], "FREE_ONLY")

    def test_sonar_guide_is_specific_and_avoids_guessed_project_url(self):
        guide = services.manual_guide(
            repository="yohi/example",
            service="sonarcloud",
            state="MANUAL_REQUIRED",
            reason_code="PROJECT_NOT_IMPORTED",
            reason="Project import is required.",
            configuration_url="https://sonarcloud.io/",
            steps=["Sign in to SonarQube Cloud.", "Import yohi/example."],
            impact=["SonarCloud analysis is not yet available."],
        )
        self.assertEqual(guide["configuration_url"], "https://sonarcloud.io/")
        self.assertNotIn("project_key", guide)
        self.assertIn("uv run --script scripts/services.py verify", guide["verification_command"])
        self.assertEqual(guide["steps"][1], "Import yohi/example.")

    def test_sonar_unknown_binding_guide_has_concrete_safe_steps(self):
        guide = services.sonar_manual_guide(
            "yohi/example",
            {"configuration": "UNKNOWN", "reason_code": "PROJECT_BINDING_UNKNOWN",
             "candidate_project_key": "org_example"},
        )
        self.assertEqual(guide["configuration_url"], "https://sonarcloud.io/")
        self.assertEqual(len(guide["steps"]), 3)
        self.assertIn("binding", guide["steps"][1].lower())
        self.assertIn("analysis method", guide["steps"][2].lower())
        self.assertIn("--service sonarcloud", guide["verification_command"])

    def test_sonar_manual_guide_uses_selected_regional_host(self):
        guide = services.sonar_manual_guide(
            "yohi/example", {"configuration": "UNKNOWN", "reason_code": "API_UNAVAILABLE"},
            host="sonarqube.us",
        )
        self.assertTrue(guide["configuration_url"].startswith("https://sonarqube.us/"))
        self.assertTrue(guide["documentation_url"].startswith("https://sonarqube.us/"))

    def test_sonar_inspection_uses_host_for_guides_with_or_without_token(self):
        for env in ({"SONARCLOUD_API_HOST": "sonarqube.us"},
                    {"SONARCLOUD_API_HOST": "sonarqube.us", "SONARCLOUD_API_TOKEN": "test-token"}):
            with self.subTest(token=bool(env.get("SONARCLOUD_API_TOKEN"))), \
                    patch.object(services, "_read_public_json", return_value={"components": []}):
                result = services._inspect_sonar("yohi/example", env)
            self.assertTrue(result["manual_guide"]["configuration_url"].startswith(
                "https://sonarqube.us/"))

    def test_sonar_ambiguous_project_guide_still_checks_binding_and_method(self):
        guide = services.sonar_manual_guide(
            "yohi/example",
            {"configuration": "UNKNOWN", "reason_code": "AMBIGUOUS_PROJECT_MATCH"},
        )
        self.assertEqual(guide["reason_code"], "AMBIGUOUS_PROJECT_MATCH")
        self.assertIn("binding", guide["steps"][1].lower())
        self.assertIn("analysis method", guide["steps"][2].lower())

    def test_sonarqubecloud_app_alias_generates_supported_verify_command(self):
        guide = services.manual_guide(
            "yohi/example", "sonarqubecloud", "MANUAL_REQUIRED", "APP_ACCESS_UNKNOWN",
            "Review App access.", "https://github.com/settings/installations",
            ["Review repository access."], ["App synchronization may be unavailable."],
        )
        self.assertEqual(guide["service"], "sonarcloud")
        self.assertEqual(guide["blocking_scope"], ["sonarcloud"])
        self.assertIn("--service sonarcloud", guide["verification_command"])
        self.assertNotIn("--service sonarqubecloud", guide["verification_command"])

    def test_human_and_json_sonar_guidance_share_required_fields(self):
        guide = services.manual_guide(
            "yohi/example", "sonarcloud", "MANUAL_REQUIRED", "PROJECT_BINDING_UNKNOWN",
            "Binding needs confirmation.", "https://sonarcloud.io/",
            ["Review the project binding."], ["SonarCloud only."],
            "https://docs.sonarsource.com/sonarqube-cloud/",
        )
        result = {"repository": "yohi/example", "service": "sonarcloud",
                  "result": {"configuration": "UNKNOWN", "manual_guide": guide}}
        rendered = services.human_output(result)
        self.assertIn(guide["configuration_url"], rendered)
        self.assertIn(guide["documentation_url"], rendered)
        self.assertIn(guide["verification_command"], rendered)
        self.assertIn(guide["steps"][0], rendered)
        self.assertEqual(json.loads(json.dumps(guide))["impact"], guide["impact"])

    def test_configured_sonar_project_has_no_manual_guide(self):
        self.assertIsNone(
            services.sonar_manual_guide(
                "yohi/example",
                {"configuration": "ENABLED", "analysis": "ENABLED", "project_key": "org_example"},
            )
        )

    def test_plan_digest_covers_identity_and_payload(self):
        plan = services.create_codeql_plan(
            repository={"full_name": "yohi/example", "id": 77, "owner": "yohi", "visibility": "public"},
            current={"state": "not-configured"},
            target="configured",
            advanced_setup=False,
            entitlement="ENABLED",
            now=1_800_000_000,
        )
        self.assertEqual(plan["body"]["schema_version"], 1)
        self.assertEqual(plan["body"]["service"], "codeql")
        self.assertEqual(plan["body"]["payload"], {"state": "configured", "query_suite": "default"})
        self.assertEqual(plan["digest"], services.plan_digest(plan["body"]))
        plan["body"]["repository"]["id"] = 78
        self.assertNotEqual(plan["digest"], services.plan_digest(plan["body"]))

    def test_plan_json_rejects_duplicate_keys_and_oversize_files(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            path.write_text('{"body": {}, "body": {}, "digest": "x"}', encoding="utf-8")
            with self.assertRaisesRegex(services.Rejected, "Duplicate JSON key"):
                services.load_json(path)
            path.write_bytes(b" " * (services.MAX_PLAN_FILE + 1))
            with self.assertRaisesRegex(services.Rejected, "too large"):
                services.load_json(path)

    def test_no_change_plan_and_advanced_setup_fail_closed(self):
        common = {
            "repository": {"full_name": "yohi/example", "id": 77, "owner": "yohi", "visibility": "public"},
            "current": {"state": "configured", "query_suite": "default"},
            "target": "configured",
            "advanced_setup": False,
            "entitlement": "ENABLED",
            "now": 1_800_000_000,
        }
        plan = services.create_codeql_plan(**common)
        self.assertEqual(plan["body"]["operation"], "NO_CHANGE")
        held = services.create_codeql_plan(
            **{**common, "target": "not-configured", "advanced_setup": True}
        )
        self.assertEqual(held["body"]["operation"], "BLOCKED")

    def test_private_personal_repository_is_not_applicable(self):
        plan = services.create_codeql_plan(
            repository={"full_name": "alice/example", "id": 90, "owner": "alice", "type": "User", "visibility": "private"},
            current={"state": "not-configured"},
            target="configured",
            advanced_setup=False,
            entitlement="UNKNOWN",
            now=1_800_000_000,
        )
        self.assertEqual(plan["body"]["operation"], "BLOCKED")
        self.assertEqual(plan["body"]["eligibility"], "UNKNOWN")

    def test_secret_presence_only_returns_names_not_values(self):
        api = FakeAPI({
            "/repos/yohi/example/actions/secrets?per_page=100&page=1":
                ({"secrets": [{"name": "SNYK_TOKEN", "value": "must-never-be-read"}]}, {}, 200),
        })
        self.assertEqual(services.list_secret_names(api, "yohi", "example"), ["SNYK_TOKEN"])
        self.assertNotIn("must-never-be-read", json.dumps(api.calls))

    def test_missing_repository_secret_does_not_claim_all_scopes_missing(self):
        api = FakeAPI({
            "/repos/yohi/example/actions/secrets?per_page=100&page=1": ({"secrets": []}, {}, 200),
        })
        result = services._secret_presence(api, "yohi", "example", "SNYK_TOKEN")
        self.assertEqual(result["repository_level"], "NOT_CONFIGURED")
        self.assertEqual(result["state"], "UNKNOWN")
        self.assertEqual(result["other_scopes"], "UNKNOWN")
        self.assertFalse(result["value_read"])

    def test_pagination_uses_next_page_and_preserves_names(self):
        first = [{"name": f"SECRET_{index}"} for index in range(100)]
        second = [{"name": "SNYK_TOKEN"}]
        api = FakeAPI({
            "/repos/yohi/example/actions/secrets?per_page=100&page=1": ({"secrets": first}, {}, 200),
            "/repos/yohi/example/actions/secrets?per_page=100&page=2": ({"secrets": second}, {}, 200),
        })
        names = services.list_secret_names(api, "yohi", "example")
        self.assertEqual(len(names), 101)
        self.assertEqual(api.calls[-1][0].rsplit("=", 1)[-1], "2")

    def test_github_api_error_does_not_echo_stderr_or_credentials(self):
        process = subprocess.CompletedProcess(
            ["gh", "api"], 1, b"", b"gh: HTTP 401: private-token-value"
        )
        with patch.object(services.subprocess, "run", return_value=process):
            with self.assertRaises(services.APIError) as raised:
                services.GitHubAPI().request("/repos/yohi/example")
        self.assertEqual(raised.exception.status, 401)
        self.assertNotIn("private-token-value", str(raised.exception))

    def test_github_api_rate_limit_is_distinct_from_permission_denial(self):
        process = subprocess.CompletedProcess(
            ["gh", "api"], 1, b"", b"gh: HTTP 403: API rate limit exceeded"
        )
        with patch.object(services.subprocess, "run", return_value=process):
            with self.assertRaises(services.APIError) as raised:
                services.GitHubAPI().request("/repos/yohi/example")
        self.assertTrue(raised.exception.rate_limited)
        self.assertNotIn("rate limit exceeded", str(raised.exception))

    def test_github_api_timeout_is_reported_without_raw_error(self):
        with patch.object(services.subprocess, "run",
                          side_effect=subprocess.TimeoutExpired(["gh", "api"], 30, "credential")):
            with self.assertRaises(services.Rejected) as raised:
                services.GitHubAPI().request("/repos/yohi/example")
        self.assertIn("timed out", str(raised.exception))
        self.assertNotIn("credential", str(raised.exception))
    def test_non_github_cli_host_is_rejected_before_api_call(self):
        with patch.dict("os.environ", {"GH_HOST": "github.example.invalid"}):
            with patch.object(services.subprocess, "run") as run:
                with self.assertRaisesRegex(services.Rejected, "official github.com"):
                    services.GitHubAPI().request("/repos/yohi/example")
                run.assert_not_called()

    def test_external_service_host_allowlist_rejects_untrusted_host(self):
        with self.assertRaisesRegex(services.Rejected, "Unapproved service API host"):
            services._read_public_json("evil.example.invalid", "/api/test", "never-output")

    def test_github_app_target_access_is_reported_only_when_visible(self):
        api = FakeAPI({
            "/user/installations?per_page=100&page=1": (
                {"installations": [{"id": 9, "app_slug": "codecov", "repository_selection": "selected"}]}, {}, 200
            ),
            "/user/installations/9/repositories?per_page=100&page=1": (
                {"repositories": [{"full_name": "yohi/example"}]}, {}, 200
            ),
        })
        result = services.inspect_github_apps(api, "yohi/example")
        self.assertEqual(result["services"]["codecov"]["state"], "ENABLED")
        self.assertEqual(result["services"]["sonarqubecloud"]["state"], "UNKNOWN")

    def test_github_app_installations_aggregate_access_without_later_overwrite(self):
        installations = [
            {"id": 9, "app_slug": "codecov", "repository_selection": "selected"},
            {"id": 10, "app_slug": "codecov", "repository_selection": "all"},
        ]
        for ordered_installations in (installations, list(reversed(installations))):
            responses = {
                "/user/installations?per_page=100&page=1": (
                    {"installations": ordered_installations}, {}, 200
                ),
                "/user/installations/9/repositories?per_page=100&page=1": (
                    {"repositories": [{"full_name": "yohi/example"}]}, {}, 200
                ),
                "/user/installations/10/repositories?per_page=100&page=1": (
                    {"repositories": [{"full_name": "other/repository"}]}, {}, 200
                ),
            }
            result = services.inspect_github_apps(FakeAPI(responses), "yohi/example")
            self.assertEqual(result["state"], "ENABLED")
            self.assertEqual(result["services"]["codecov"]["state"], "ENABLED")
            self.assertEqual(result["services"]["codecov"]["installation_id"], 9)

    def test_inspection_keeps_auth_failure_unknown_and_partial(self):
        api = FakeAPI({
            "/repos/yohi/example": ({"id": 7, "full_name": "yohi/example", "default_branch": "main",
                                     "visibility": "public", "owner": {"type": "Organization"}}, {}, 200),
            "/repos/yohi/example/contents/.github/workflows?ref=main": services.APIError(403),
            "/repos/yohi/example/actions/secrets?per_page=100&page=1": services.APIError(403),
            "/repos/yohi/example/actions/variables?per_page=100&page=1": services.APIError(403),
            "/repos/yohi/example/code-scanning/default-setup": services.APIError(404),
            "/repos/yohi/example/contents/codecov.yml?ref=main": services.APIError(404),
            "/user/installations?per_page=100&page=1": ({"installations": []}, {}, 200),
        })
        result = services.inspect_repository("yohi/example", api, env={})
        self.assertEqual(result["status"], "PARTIAL")
        self.assertEqual(result["services"]["semgrep"]["configuration"], "UNKNOWN")
        self.assertEqual(result["services"]["codeql"]["configuration"], "UNKNOWN")
        self.assertFalse(result["services"]["secrets"]["names"])

    def test_external_service_apis_require_explicit_opt_in(self):
        repo = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                "visibility": "public", "owner": {"type": "Organization"}}
        api = FakeAPI({
            "/repos/yohi/example": (repo, {}, 200),
            "/repos/yohi/example/contents/.github/workflows?ref=main": ([], {}, 200),
            "/repos/yohi/example/actions/secrets?per_page=100&page=1": ({"secrets": []}, {}, 200),
            "/repos/yohi/example/actions/variables?per_page=100&page=1": ({"variables": []}, {}, 200),
            "/repos/yohi/example/contents/codecov.yml?ref=main": services.APIError(404),
            "/user/installations?per_page=100&page=1": ({"installations": []}, {}, 200),
            "/repos/yohi/example/code-scanning/default-setup":
                ({"state": "not-configured"}, {}, 200),
        })
        with patch.object(services, "_inspect_codecov") as codecov, \
                patch.object(services, "_inspect_sonar") as sonar:
            services.inspect_repository("yohi/example", api, env={})
        codecov.assert_not_called()
        sonar.assert_not_called()

    def test_private_repository_external_inspection_requires_separate_approval(self):
        repo = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                "visibility": "private", "owner": {"type": "Organization"}}
        api = FakeAPI({
            "/repos/yohi/example": (repo, {}, 200),
            "/repos/yohi/example/contents/.github/workflows?ref=main": ([], {}, 200),
            "/repos/yohi/example/actions/secrets?per_page=100&page=1": ({"secrets": []}, {}, 200),
            "/repos/yohi/example/actions/variables?per_page=100&page=1": ({"variables": []}, {}, 200),
            "/repos/yohi/example/contents/codecov.yml?ref=main": services.APIError(404),
            "/user/installations?per_page=100&page=1": ({"installations": []}, {}, 200),
            "/repos/yohi/example/code-scanning/default-setup":
                ({"state": "not-configured"}, {}, 200),
        })
        with patch.object(services, "_inspect_codecov") as codecov, \
                patch.object(services, "_inspect_sonar") as sonar:
            blocked = services.inspect_repository(
                "yohi/example", api, env={}, external_services={"codecov", "sonarcloud"}
            )
            self.assertEqual(
                blocked["services"]["codecov"]["reason_code"],
                "PRIVATE_DATA_POLICY_APPROVAL_REQUIRED",
            )
            self.assertEqual(
                blocked["services"]["sonarcloud"]["external_inspection"], "BLOCKED"
            )
            codecov.assert_not_called()
            sonar.assert_not_called()
            services.inspect_repository(
                "yohi/example", api, env={}, external_services={"codecov", "sonarcloud"},
                allow_private_external=True,
            )
        codecov.assert_called_once()
        sonar.assert_called_once()

    def test_codeql_mutating_mock_apply_is_held_before_api_call(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        checks = {"state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                  "branch_required_checks": {"contexts": [], "checks": []}, "rulesets": []}
        plan = services.create_codeql_plan(repository, {"state": "not-configured"}, "configured",
                                           False, "ENABLED", now=1_800_000_000,
                                           required_checks_snapshot=checks)
        api = FakeAPI({})
        with self.assertRaisesRegex(services.Rejected, "blocked"):
            services.apply_codeql_plan(plan, plan["digest"], api, now=1_800_000_001)
        self.assertFalse(api.calls)

    def test_codeql_apply_rejects_unapproved_or_stale_plan_without_patch(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        checks = {"state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                  "branch_required_checks": {"contexts": [], "checks": []}, "rulesets": []}
        plan = services.create_codeql_plan(repository, {"state": "not-configured"}, "configured",
                                           False, "ENABLED", now=1_800_000_000,
                                           required_checks_snapshot=checks)
        api = FakeAPI({})
        with self.assertRaisesRegex(services.Rejected, "approved"):
            services.apply_codeql_plan(plan, "wrong", api, now=1_800_000_001)
        self.assertFalse(api.calls)
        plan["body"]["operation"] = "APPLY"
        plan["body"]["operation_reason"] = None
        plan["digest"] = services.plan_digest(plan["body"])
        stale_api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/code-scanning/default-setup": ({"state": "configured"}, {}, 200),
        })
        with self.assertRaisesRegex(services.Rejected, "state changed"):
            services.apply_codeql_plan(plan, plan["digest"], stale_api, now=1_800_000_001)
        self.assertEqual(len(stale_api.calls), 2)

    def test_codeql_apply_rejects_cli_repository_mismatch_before_api_call(self):
        repository = {"id": 7, "full_name": "yohi/example", "owner": "yohi",
                      "visibility": "public"}
        plan = services.create_codeql_plan(
            repository, {"state": "not-configured"}, "configured", False, "ENABLED",
            now=1_800_000_000,
        )
        api = FakeAPI({})
        with self.assertRaisesRegex(services.Rejected, "does not match"):
            services.apply_codeql_plan(
                plan, plan["digest"], api, now=1_800_000_001,
                expected_repository="yohi/another",
            )
        self.assertFalse(api.calls)

    def test_repository_identity_and_apply_repo_comparison_are_case_insensitive(self):
        metadata = {"full_name": "Yohi/Example", "default_branch": "main",
                    "visibility": "public", "id": 7, "owner": {"login": "Yohi"}}
        plan = services.create_codeql_plan(
            {"id": 7, "full_name": "Yohi/Example", "owner": "Yohi", "visibility": "public"},
            {"state": "configured", "query_suite": "default"}, "configured", False, "ENABLED",
            now=1_800_000_000,
        )
        result = services.apply_codeql_plan(
            plan, plan["digest"],
            FakeAPI({"/repos/Yohi/Example": (metadata, {}, 200),
                     "/repos/Yohi/Example/code-scanning/default-setup":
                         ({"state": "configured", "query_suite": "default"}, {}, 200)}),
            now=1_800_000_001, expected_repository="yohi/example",
        )
        self.assertEqual(result["result"], "NO_CHANGE")

    def test_repository_identity_check_accepts_case_only_difference(self):
        metadata = {"full_name": "Yohi/Example", "default_branch": "main",
                    "visibility": "public", "id": 7, "owner": {"login": "Yohi"}}
        with patch.object(services, "gh_api_json", return_value=metadata), \
                patch.object(services, "workflow_inventory", return_value=([], "NOT_CONFIGURED")), \
                patch.object(services, "_secret_presence", return_value={"state": "UNKNOWN"}), \
                patch.object(services, "inspect_github_apps", return_value={"services": {}}), \
                patch.object(services, "list_secret_names", return_value=[]), \
                patch.object(services, "list_variables", return_value=[]), \
                patch.object(services, "_inspect_codeql", return_value={"configuration": "UNKNOWN"}), \
                patch.object(services, "_inspect_sonar", return_value={"configuration": "UNKNOWN"}), \
                patch.object(services, "_inspect_codecov", return_value={"configuration": "UNKNOWN"}):
            result = services.inspect_repository("yohi/example", FakeAPI({
                "/repos/yohi/example/contents/codecov.yml?ref=main": services.APIError(404),
            }), env={})
        self.assertEqual(result["repository"], "yohi/example")

    def test_codeql_plan_accepts_case_only_repository_name_difference(self):
        metadata = {"full_name": "Yohi/Example", "default_branch": "main",
                    "visibility": "public", "id": 7, "owner": {"login": "Yohi"}}
        with patch.object(services, "gh_api_json", return_value=metadata), \
                patch.object(services, "workflow_inventory", return_value=([], "NOT_CONFIGURED")), \
                patch.object(services, "read_required_checks_snapshot", return_value={"state": "UNKNOWN"}), \
                patch.object(services, "create_codeql_plan", return_value={"operation": "BLOCKED"}) as create:
            result = services.codeql_plan("yohi/example", FakeAPI({
                "/repos/yohi/example/code-scanning/default-setup":
                    ({"state": "not-configured"}, {}, 200),
            }), "configured")
        self.assertEqual(result, {"operation": "BLOCKED"})
        self.assertEqual(create.call_args.args[0]["full_name"], "Yohi/Example")

    def test_apply_rejects_non_mapping_plan_body_and_repository(self):
        for body in ([], {"repository": []}):
            plan = {"body": body, "digest": services.plan_digest(body)}
            with self.subTest(body=body), self.assertRaises(services.Rejected):
                services.apply_codeql_plan(plan, plan["digest"], FakeAPI({}), now=1_800_000_001,
                                           expected_repository="yohi/example")

    def test_codeql_apply_rejects_expired_and_identity_changed_plans(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        checks = {"state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                  "branch_required_checks": {"contexts": [], "checks": []}, "rulesets": []}
        plan = services.create_codeql_plan(repository, {"state": "not-configured"}, "configured",
                                           False, "ENABLED", now=1_800_000_000,
                                           required_checks_snapshot=checks)
        api = FakeAPI({})
        with self.assertRaisesRegex(services.Rejected, "expired"):
            services.apply_codeql_plan(plan, plan["digest"], api, now=plan["body"]["expires_at"] + 1)
        changed = {**repository, "id": 8}
        plan["body"]["operation"] = "APPLY"
        plan["body"]["operation_reason"] = None
        plan["digest"] = services.plan_digest(plan["body"])
        api = FakeAPI({
            "/repos/yohi/example": (changed, {}, 200),
        })
        with self.assertRaisesRegex(services.Rejected, "identity changed"):
            services.apply_codeql_plan(plan, plan["digest"], api, now=1_800_000_001)

    def test_codeql_disable_plan_and_no_change_are_idempotent(self):
        repository = {"id": 7, "full_name": "yohi/example", "owner": "yohi",
                      "visibility": "public"}
        disable = services.create_codeql_plan(
            repository, {"state": "configured", "query_suite": "default"},
            "not-configured", False, "ENABLED", now=1_800_000_000,
            required_checks_snapshot={
                "state": "ENABLED", "branch": "main", "branch_protection": "ENABLED",
                "branch_required_checks": {"contexts": [], "checks": []}, "rulesets": [],
            },
        )
        self.assertEqual(disable["body"]["payload"], {"state": "not-configured"})
        self.assertEqual(disable["body"]["operation"], "BLOCKED")
        self.assertIn("hold", disable["body"]["operation_reason"].lower())
        no_change = services.create_codeql_plan(
            repository, {"state": "configured", "query_suite": "default"},
            "configured", False, "UNKNOWN", now=1_800_000_000,
        )
        self.assertEqual(no_change["body"]["operation"], "NO_CHANGE")

    def test_codeql_invalid_setup_response_is_unknown(self):
        result = services._inspect_codeql(
            {"visibility": "public", "owner": {"type": "Organization"}},
            FakeAPI({"/repos/yohi/example/code-scanning/default-setup":
                     ({"unexpected": "shape"}, {}, 200)}),
            "yohi", "example", [],
        )
        self.assertEqual(result["configuration"], "UNKNOWN")

    def test_sonar_search_does_not_invent_project_key_or_dashboard_link(self):
        # Without a confirmed project search result, only the official entry point is emitted.
        result = services.sonar_manual_guide(
            "yohi/example", {"configuration": "UNKNOWN", "reason_code": "API_UNAVAILABLE"}
        )
        self.assertEqual(result["configuration_url"], "https://sonarcloud.io/")
        self.assertEqual(result["documentation_url"], "https://sonarcloud.io/")
        self.assertNotIn("project_key", result)

    def test_sonar_name_candidate_does_not_prove_repository_binding(self):
        with patch.object(services, "_read_public_json", return_value={
            "components": [{"name": "example", "key": "org_example"}],
        }) as search:
            result = services._inspect_sonar(
                "yohi/example", {"SONARCLOUD_API_TOKEN": "local-secret"}
            )
        self.assertEqual(result["configuration"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "PROJECT_BINDING_UNKNOWN")
        self.assertEqual(result["candidate_project_key"], "org_example")
        self.assertNotIn("local-secret", json.dumps(result))
        search.assert_called_once()

    def test_sonar_project_search_miss_is_unknown_not_not_configured(self):
        with patch.object(services, "_read_public_json", return_value={"components": []}):
            result = services._inspect_sonar(
                "yohi/example", {"SONARCLOUD_API_TOKEN": "local-secret"}
            )
        self.assertEqual(result["configuration"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "PROJECT_BINDING_UNKNOWN")


if __name__ == "__main__":
    unittest.main()

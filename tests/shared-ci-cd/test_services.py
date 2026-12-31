import importlib.util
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

    def test_common_codeql_reference_is_advanced_setup_evidence(self):
        workflows = [{
            "path": ".github/workflows/codeql.yml",
            "text": "jobs:\n  analyze:\n    uses: yohi/.github/.github/workflows/common-codeql.yml@abc\n",
        }]
        self.assertTrue(services.has_advanced_codeql(workflows))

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
        with self.assertRaises(services.Rejected):
            services.create_codeql_plan(**{**common, "target": "not-configured", "advanced_setup": True})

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

    def test_inspection_keeps_auth_failure_unknown_and_partial(self):
        api = FakeAPI({
            "/repos/yohi/example": ({"id": 7, "full_name": "yohi/example", "default_branch": "main",
                                     "visibility": "public", "owner": {"type": "Organization"}}, {}, 200),
            "/repos/yohi/example/contents/.github/workflows?ref=main&per_page=100&page=1": services.APIError(403),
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
            "/repos/yohi/example/contents/.github/workflows?ref=main&per_page=100&page=1": ([], {}, 200),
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
            "/repos/yohi/example/contents/.github/workflows?ref=main&per_page=100&page=1": ([], {}, 200),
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

    def test_codeql_approved_mock_apply_returns_pending_for_202(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        checks = {"state": "ENABLED", "branch": "main", "branch_protection": "NOT_CONFIGURED",
                  "branch_required_checks": None, "rulesets": []}
        plan = services.create_codeql_plan(repository, {"state": "not-configured"}, "configured",
                                           False, "ENABLED", now=1_800_000_000,
                                           required_checks_snapshot=checks)
        api = FakeAPI({
            "/repos/yohi/example": (repository, {}, 200),
            "/repos/yohi/example/code-scanning/default-setup": ({"state": "not-configured"}, {}, 200),
            "/repos/yohi/example/contents/.github/workflows?ref=main&per_page=100&page=1": ([], {}, 200),
            "/repos/yohi/example/branches/main/protection/required_status_checks": services.APIError(404),
            "/repos/yohi/example/rulesets?includes_parents=true&per_page=100&page=1": ([], {}, 200),
            ("PATCH", "/repos/yohi/example/code-scanning/default-setup"):
                (None, {}, 202),
        })
        result = services.apply_codeql_plan(plan, plan["digest"], api, now=1_800_000_001)
        self.assertEqual(result, {"result": "PENDING", "configuration": "PENDING"})
        self.assertEqual(api.calls[-1][2], {"state": "configured", "query_suite": "default"})

    def test_codeql_apply_rejects_unapproved_or_stale_plan_without_patch(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        plan = services.create_codeql_plan(repository, {"state": "not-configured"}, "configured",
                                           False, "ENABLED", now=1_800_000_000)
        api = FakeAPI({})
        with self.assertRaisesRegex(services.Rejected, "approved"):
            services.apply_codeql_plan(plan, "wrong", api, now=1_800_000_001)
        self.assertFalse(api.calls)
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

    def test_codeql_apply_rejects_expired_and_identity_changed_plans(self):
        repository = {"id": 7, "full_name": "yohi/example", "default_branch": "main",
                      "visibility": "public", "owner": {"login": "yohi", "type": "Organization"}}
        plan = services.create_codeql_plan(repository, {"state": "not-configured"}, "configured",
                                           False, "ENABLED", now=1_800_000_000)
        api = FakeAPI({})
        with self.assertRaisesRegex(services.Rejected, "expired"):
            services.apply_codeql_plan(plan, plan["digest"], api, now=plan["body"]["expires_at"] + 1)
        changed = {**repository, "id": 8}
        api = FakeAPI({"/repos/yohi/example": (changed, {}, 200)})
        with self.assertRaisesRegex(services.Rejected, "identity changed"):
            services.apply_codeql_plan(plan, plan["digest"], api, now=1_800_000_001)

    def test_codeql_disable_plan_and_no_change_are_idempotent(self):
        repository = {"id": 7, "full_name": "yohi/example", "owner": "yohi",
                      "visibility": "public"}
        disable = services.create_codeql_plan(
            repository, {"state": "configured", "query_suite": "default"},
            "not-configured", False, "ENABLED", now=1_800_000_000,
        )
        self.assertEqual(disable["body"]["payload"], {"state": "not-configured"})
        self.assertEqual(disable["body"]["operation"], "APPLY")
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
        self.assertEqual(result["documentation_url"], "https://docs.sonarsource.com/sonarqube-cloud/")
        self.assertNotIn("project_key", result)

    def test_sonar_name_candidate_does_not_prove_repository_binding(self):
        with patch.object(services, "_read_public_json", return_value={
            "components": [{"name": "example", "key": "org_example"}],
        }) as search:
            result = services._inspect_sonar(
                "yohi/example", {"SONARCLOUD_API_TOKEN": "local-secret"}, workflows=[]
            )
        self.assertEqual(result["configuration"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "PROJECT_BINDING_UNKNOWN")
        self.assertEqual(result["candidate_project_key"], "org_example")
        self.assertNotIn("local-secret", json.dumps(result))
        search.assert_called_once()

    def test_sonar_project_search_miss_is_unknown_not_not_configured(self):
        with patch.object(services, "_read_public_json", return_value={"components": []}):
            result = services._inspect_sonar(
                "yohi/example", {"SONARCLOUD_API_TOKEN": "local-secret"}, workflows=[]
            )
        self.assertEqual(result["configuration"], "UNKNOWN")
        self.assertEqual(result["reason_code"], "PROJECT_BINDING_UNKNOWN")


if __name__ == "__main__":
    unittest.main()

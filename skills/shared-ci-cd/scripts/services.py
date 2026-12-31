# /// script
# requires-python = ">=3.11"
# dependencies = ["PyYAML==6.0.3"]
# ///
"""Inspect and manage explicitly selected shared CI/CD service integrations."""

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import quote

import yaml

SCRIPT_DIR = Path(__file__).resolve().parent
POLICY_PATH = SCRIPT_DIR.parent / "references/service-policy.json"
REPO_NAME = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
SERVICE_NAMES = ("semgrep", "trivy", "snyk", "codeql", "codecov", "sonarcloud")
PLAN_TTL_SECONDS = 900
MAX_PAGES = 50
CODEQL_MUTATIONS_HOLD = True
MAX_API_RESPONSE = 4 * 1024 * 1024
MAX_PLAN_FILE = 2 * 1024 * 1024
MAX_WORKFLOW_FILE = 1_000_000


class Rejected(ValueError):
    pass


class APIError(Rejected):
    def __init__(self, status, retry_after=None, rate_limited=False):
        self.status = status
        self.retry_after = retry_after
        self.rate_limited = rate_limited
        super().__init__(f"API request failed ({status})")


def require(condition, message):
    if not condition:
        raise Rejected(message)


def parse_repository(value):
    require(isinstance(value, str) and value.count("/") == 1, "Repository must be OWNER/REPOSITORY")
    owner, name = value.split("/")
    require(REPO_NAME.fullmatch(owner) and REPO_NAME.fullmatch(name) and
            owner not in (".", "..") and name not in (".", ".."),
            "Invalid GitHub repository name")
    return owner, name


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def plan_digest(body):
    return hashlib.sha256(canonical(body)).hexdigest()


class WorkflowLoader(yaml.SafeLoader):
    def flatten_mapping(self, node):
        require(not any(key.tag == "tag:yaml.org,2002:merge" for key, _ in node.value),
                "Workflow YAML merge keys are unsupported")
        super().flatten_mapping(node)


WorkflowLoader.yaml_implicit_resolvers = {
    key: [(tag, rule) for tag, rule in rules if tag != "tag:yaml.org,2002:bool"]
    for key, rules in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
WorkflowLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|false|True|False|TRUE|FALSE)$"),
    list("tTfF"),
)


def unique_workflow_mapping(loader, node):
    loader.flatten_mapping(node)
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=False)
        require(isinstance(key, (str, int, bool)), "Unsupported workflow YAML mapping key")
        require(key not in result, "Duplicate workflow YAML mapping key")
        result[key] = loader.construct_object(value_node, deep=False)
    return result


WorkflowLoader.add_constructor("tag:yaml.org,2002:map", unique_workflow_mapping)


def workflow_uses(text):
    require(isinstance(text, str) and len(text.encode("utf-8")) <= MAX_WORKFLOW_FILE,
            "Workflow file missing or too large")
    try:
        workflow = yaml.load(text, Loader=WorkflowLoader)
    except (yaml.YAMLError, UnicodeError, RecursionError):
        raise Rejected("Workflow YAML is invalid or unsupported") from None
    require(isinstance(workflow, dict), "Workflow YAML root is not a mapping")
    jobs = workflow.get("jobs")
    require(isinstance(jobs, dict) and jobs, "Workflow jobs mapping is unavailable")
    references = []
    for job in jobs.values():
        require(isinstance(job, dict), "Workflow job structure is unsupported")
        require(("uses" in job) != ("steps" in job),
                "Workflow job must use either a reusable workflow or steps")
        if "uses" in job:
            reference = job["uses"]
            require(isinstance(reference, str) and "${{" not in reference,
                    "Workflow reusable-job reference is unavailable")
            references.append(reference)
        steps = job.get("steps", [])
        require(isinstance(steps, list), "Workflow steps structure is unsupported")
        for step in steps:
            require(isinstance(step, dict), "Workflow step structure is unsupported")
            if "uses" in step:
                require("run" not in step, "Workflow step mixes run and uses")
                reference = step["uses"]
                require(isinstance(reference, str) and "${{" not in reference,
                        "Workflow action reference is unavailable")
                references.append(reference)
            else:
                require(isinstance(step.get("run"), str), "Workflow step execution is unavailable")
    return references


def read_policy():
    return json.loads(POLICY_PATH.read_text(encoding="utf-8"))


class GitHubAPI:
    """Use the user's existing gh auth without exposing its token to argv or output."""

    def request(self, path, method="GET", body=None):
        require(path.startswith("/") and not path.startswith("//"), "Invalid GitHub API path")
        require(method in ("GET", "PATCH"), "Unsupported GitHub API method")
        require(os.environ.get("GH_HOST", "github.com").casefold() == "github.com",
                "Only the official github.com API host is supported")
        cmd = ["gh", "api", "--hostname", "github.com", "--include", "--method", method, path,
               "-H", "Accept: application/vnd.github+json",
               "-H", "X-GitHub-Api-Version: 2022-11-28"]
        if body is not None:
            cmd.extend(["--input", "-"])
        try:
            result = subprocess.run(cmd, input=canonical(body) if body is not None else None,
                                    capture_output=True, timeout=30, check=False)
        except FileNotFoundError:
            raise Rejected("GitHub CLI (gh) is required; install it and authenticate with gh auth login") from None
        except subprocess.TimeoutExpired:
            raise Rejected("GitHub API request timed out") from None
        if result.returncode:
            match = re.search(rb"HTTP\s+(\d{3})", result.stderr, re.IGNORECASE)
            status = int(match.group(1)) if match else 0
            if status == 429 or status == 403 and b"rate limit" in result.stderr.lower():
                raise APIError(status or 429, "Rate limited; retry after the reset interval", rate_limited=True)
            raise APIError(status)
        raw = result.stdout
        require(len(raw) <= MAX_API_RESPONSE, "GitHub API response exceeds size limit")
        head, separator, payload = raw.partition(b"\r\n\r\n")
        if not separator:
            head, separator, payload = raw.partition(b"\n\n")
        require(bool(separator), "GitHub CLI returned an invalid response")
        status_match = re.match(rb"HTTP/\S+\s+(\d{3})", head)
        require(status_match is not None, "GitHub CLI returned an invalid status line")
        status = int(status_match.group(1))
        if status >= 400:
            raise APIError(status)
        headers = {}
        for line in head.splitlines()[1:]:
            key, colon, value = line.partition(b":")
            if colon:
                headers[key.decode("ascii", "ignore").lower()] = value.decode("ascii", "ignore").strip()
        if not payload.strip():
            return None, headers, status
        try:
            return json.loads(payload), headers, status
        except (UnicodeError, ValueError):
            raise Rejected("GitHub API returned invalid JSON") from None


def paginated(api, path):
    values = []
    for page in range(1, MAX_PAGES + 1):
        separator = "&" if "?" in path else "?"
        payload, headers, _ = api.request(f"{path}{separator}per_page=100&page={page}")
        if isinstance(payload, list):
            values.extend(payload)
            if len(payload) < 100 or headers.get("link") and 'rel="next"' not in headers["link"]:
                return values
            continue
        require(isinstance(payload, dict), "GitHub API returned an invalid paginated response")
        items = payload.get("secrets", payload.get("variables", payload.get("installations",
                           payload.get("repositories", payload.get("items")))))
        require(isinstance(items, list), "GitHub API response did not contain a list")
        values.extend(items)
        if len(items) < 100:
            return values
        if headers.get("link") and 'rel="next"' not in headers["link"]:
            return values
    raise Rejected("GitHub API pagination limit reached")


def workflow_inventory(api, owner, repo, default_branch):
    path = f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/contents/.github/workflows?ref={quote(default_branch, safe='')}"
    try:
        entries, _, _ = api.request(path)
    except APIError as error:
        if error.status == 404:
            raise Rejected("Workflow inventory is unavailable (HTTP 404)") from None
        raise
    require(isinstance(entries, list), "Workflow directory response is invalid")
    require(len(entries) < 1000,
            "Workflow directory may be truncated at 1000 entries; complete inventory is unknown")
    found = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise Rejected("Workflow inventory entry is invalid")
        name = entry.get("name", "")
        if not isinstance(name, str) or not name.endswith((".yml", ".yaml")):
            continue
        require(entry.get("type") == "file", "Workflow file type is unsupported")
        item_path = entry.get("path")
        require(isinstance(item_path, str) and item_path.startswith(".github/workflows/"), "Invalid workflow path")
        content, _, _ = api.request(f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/contents/{quote(item_path, safe='/')}?ref={quote(default_branch, safe='')}")
        require(isinstance(content, dict) and content.get("encoding") == "base64" and
                isinstance(content.get("content"), str), "Workflow content is unavailable")
        try:
            encoded = re.sub(r"\s+", "", content["content"])
            text = base64.b64decode(encoded, validate=True).decode("utf-8")
        except (ValueError, UnicodeError):
            raise Rejected("Workflow content is invalid") from None
        references = workflow_uses(text)
        found.append({"path": item_path, "text": text, "refs": references})
    return found, "ENABLED" if found else "NOT_CONFIGURED"


def workflow_state(service, workflows):
    policy = read_policy()["services"][service]
    references = []
    for workflow in workflows:
        refs = workflow["refs"] if "refs" in workflow else workflow_uses(workflow.get("text", ""))
        if any(marker in ref for marker in policy.get("workflow_markers", []) for ref in refs):
            references.append(workflow["path"])
    workflow_status = "ENABLED" if references else "DISABLED"
    return {
        "workflow": workflow_status,
        "workflow_evidence": references,
        "configuration": "UNKNOWN" if references else "NOT_CONFIGURED",
        "reason_code": "WORKFLOW_PRESENT_CONFIGURATION_UNVERIFIED" if references else "WORKFLOW_NOT_FOUND",
    }


def workflow_option_enabled(text, markers, option):
    document = yaml.load(text, Loader=WorkflowLoader)
    jobs = document.get("jobs", {}) if isinstance(document, dict) else {}
    for job in jobs.values() if isinstance(jobs, dict) else ():
        if not isinstance(job, dict):
            continue
        job_reference = job.get("uses")
        if isinstance(job_reference, str) and any(marker in job_reference for marker in markers):
            settings = job.get("with")
            if isinstance(settings, dict) and settings.get(option) is True:
                return True
        steps = job.get("steps", [])
        if not isinstance(steps, list):
            continue
        for step in steps:
            if not isinstance(step, dict):
                continue
            reference = step.get("uses")
            settings = step.get("with")
            if (isinstance(reference, str) and any(marker in reference for marker in markers)
                    and isinstance(settings, dict) and settings.get(option) is True):
                return True
    return False


def manual_guide(repository, service, state, reason_code, reason, configuration_url,
                  steps, impact, documentation_url=None):
    owner, repo = parse_repository(repository)
    del owner, repo
    service = "sonarcloud" if service == "sonarqubecloud" else service
    return {
        "service": service,
        "repository": repository,
        "status": state,
        "reason_code": reason_code,
        "reason": reason,
        "configuration_url": configuration_url,
        "documentation_url": documentation_url,
        "steps": steps,
        "verification_command": f"uv run --script scripts/services.py verify --repo {repository} --service {service}",
        "blocking_scope": [service],
        "impact": impact,
    }


def _read_public_json(host, path, token, *, limit=2_000_000):
    """Read JSON only from the exact official HTTPS host; never follow redirects."""
    from urllib.error import HTTPError, URLError
    from urllib.request import HTTPRedirectHandler, Request, build_opener

    require(host in ("sonarcloud.io", "sonarqube.us", "sonarqube.au", "api.codecov.io"),
            "Unapproved service API host")
    require(path.startswith("/") and not path.startswith("//"), "Invalid service API path")

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, request, response, code, message, headers, new_url):
            return None

    request = Request(f"https://{host}{path}", headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/json",
        "User-Agent": "yohi-shared-ci-cd-service-management",
    })
    try:
        with build_opener(NoRedirect).open(request, timeout=15) as response:
            require(response.geturl() == f"https://{host}{path}", "Unexpected API response URL")
            data = response.read(limit + 1)
            require(len(data) <= limit, "Service API response exceeds size limit")
            result = json.loads(data)
            require(isinstance(result, (dict, list)), "Service API returned invalid JSON")
            return result
    except HTTPError as error:
        raise APIError(error.code, rate_limited=error.code == 429) from None
    except (URLError, TimeoutError, OSError, ValueError, UnicodeError):
        raise Rejected("Official service API request failed or returned invalid JSON") from None


def sonar_manual_guide(repository, sonar, host="sonarcloud.io"):
    status = sonar.get("configuration", "UNKNOWN")
    if status == "ENABLED" and sonar.get("analysis") in ("ENABLED", "PENDING"):
        return None
    if status == "PENDING":
        return None
    if status == "BLOCKED":
        reason_code = sonar.get("reason_code", "FREE_TIER_LIMIT")
        reason = sonar.get("reason", "The available plan or permissions do not allow this operation.")
        steps = ["Review the account plan and repository eligibility in SonarQube Cloud."]
        url = f"https://{host}/"
        impact = ["SonarQube Cloud analysis remains unavailable; independent services can continue."]
    elif status == "NOT_CONFIGURED":
        reason_code = "PROJECT_NOT_IMPORTED"
        reason = "Project import is required."
        steps = [
            "Sign in to SonarQube Cloud.",
            "Select Analyze new project.",
            "Select the appropriate organization.",
            f"Select {repository}.",
            "Complete the import and confirm Automatic Analysis when supported.",
        ]
        url = f"https://{host}/"
        impact = ["SonarQube Cloud analysis is not yet available; independent services are unaffected."]
    elif status == "ENABLED":
        reason_code = "ANALYSIS_METHOD_UNKNOWN"
        reason = "The project is registered, but Automatic Analysis and repository binding could not be confirmed."
        steps = [
            "Open SonarQube Cloud and select the confirmed project from the project list.",
            "Review the GitHub repository binding and the Analysis Method for this project.",
            "Keep Automatic Analysis as the baseline unless the Owner explicitly approved the CI-based exception.",
        ]
        url = f"https://{host}/"
        impact = ["Project registration is confirmed; analysis availability is unknown."]
    elif sonar.get("reason_code") in ("PROJECT_BINDING_UNKNOWN", "AMBIGUOUS_PROJECT_MATCH"):
        reason_code = sonar["reason_code"]
        reason = sonar.get(
            "reason",
            "A same-name project candidate does not confirm this repository's project binding.",
        )
        steps = [
            f"Open SonarQube Cloud and locate the project bound to {repository}; do not rely on a same-name match alone.",
            f"Confirm the project's GitHub repository binding is exactly {repository}.",
            "Review the Analysis Method and keep Automatic Analysis as the baseline unless the Owner approved the CI-based exception.",
        ]
        url = f"https://{host}/"
        impact = ["Project registration and analysis availability remain unconfirmed."]
    elif sonar.get("reason_code") == "APP_ACCESS_UNKNOWN":
        reason_code = "APP_ACCESS_UNKNOWN"
        reason = "The available API evidence cannot confirm the GitHub App repository grant."
        steps = ["Review the installed SonarQube Cloud GitHub App and its selected repository access."]
        url = f"https://{host}/"
        impact = ["SonarQube Cloud synchronization may be unavailable; independent services are unaffected."]
    elif sonar.get("reason_code") == "AUTH_REQUIRED":
        reason_code = "AUTH_REQUIRED"
        reason = "A local SonarQube Cloud read-only API token is not configured."
        steps = [
            "Create or select a least-privilege SonarQube Cloud API token in the service account settings.",
            "Set SONARCLOUD_API_TOKEN in the local shell environment; do not paste it into chat or a repository.",
            f"Run the verification command for {repository}.",
        ]
        url = f"https://{host}/account/security/"
        impact = ["SonarQube Cloud API state remains unknown; no workflow or other service is blocked."]
    else:
        reason_code = sonar.get("reason_code", "STATE_UNKNOWN")
        reason = sonar.get("reason", "The current project state could not be confirmed.")
        steps = ["Open SonarQube Cloud and inspect the organization and project settings for this repository."]
        url = f"https://{host}/"
        impact = ["Only SonarQube Cloud status is unknown; independent services can continue."]
    return manual_guide(
        repository, "sonarcloud", "MANUAL_REQUIRED", reason_code, reason, url, steps, impact,
        f"https://{host}/",
    )


def codeql_eligibility(repository):
    visibility = repository.get("visibility")
    owner = repository.get("owner") or {}
    owner_type = owner.get("type") if isinstance(owner, dict) else repository.get("type")
    if visibility == "public":
        return "ENABLED"
    if visibility == "private" and owner_type == "Organization":
        return "UNKNOWN"
    if visibility == "private" and owner_type == "User":
        return "NOT_APPLICABLE"
    return "UNKNOWN"


def has_advanced_codeql(workflows):
    return any(
        any("common-codeql" in ref or "github/codeql-action/" in ref
            for ref in workflow_uses(item.get("text", "")))
        for item in workflows
    )


def advanced_setup_state(workflows):
    references = [
        reference
        for item in workflows
        for reference in workflow_uses(item.get("text", ""))
    ]
    if any("common-codeql" in ref or "github/codeql-action/" in ref for ref in references):
        return "ENABLED"
    run_commands = []
    for item in workflows:
        document = yaml.load(item.get("text", ""), Loader=WorkflowLoader)
        jobs = document.get("jobs", {}) if isinstance(document, dict) else {}
        for job in jobs.values() if isinstance(jobs, dict) else ():
            if isinstance(job, dict) and isinstance(job.get("steps"), list):
                run_commands.extend(
                    step["run"] for step in job["steps"]
                    if isinstance(step, dict) and isinstance(step.get("run"), str)
                )
    if any(re.search(r"(?i)(?:^|[;&|\s])codeql(?:[\s;&|]|$)", command)
           for command in run_commands):
        return "ENABLED"
    if run_commands:
        return "UNKNOWN"
    # A reusable workflow or action can delegate CodeQL to an arbitrary name.
    # Without resolving or executing external code, absence cannot be established.
    if references:
        return "UNKNOWN"
    # Local workflow inventory cannot exclude analyses uploaded by external CI.
    return "UNKNOWN"


def create_codeql_plan(repository, current, target, advanced_setup, entitlement, now=None,
                       required_checks_snapshot=None):
    require(target in ("configured", "not-configured"), "Invalid CodeQL target state")
    full_name = repository.get("full_name")
    repo_id = repository.get("id")
    raw_owner = repository.get("owner") or {}
    owner = raw_owner.get("login") if isinstance(raw_owner, dict) else raw_owner
    visibility = repository.get("visibility")
    require(isinstance(full_name, str) and isinstance(repo_id, int) and isinstance(owner, str),
            "Repository identity is incomplete")
    require(current.get("state") in ("configured", "not-configured"), "CodeQL state is unknown; refusing plan")
    advanced_state = (
        advanced_setup if advanced_setup in ("ENABLED", "NOT_CONFIGURED", "UNKNOWN")
        else "ENABLED" if advanced_setup else "NOT_CONFIGURED"
    )
    required_checks_snapshot = required_checks_snapshot or {"state": "UNKNOWN"}
    if current.get("state") == target:
        operation = "NO_CHANGE"
        operation_reason = "Current CodeQL Default Setup already matches the target."
    elif advanced_state != "NOT_CONFIGURED":
        operation = "BLOCKED"
        operation_reason = "Advanced Setup is detected or unconfirmed; preserve it and hold this plan."
    elif target == "configured" and entitlement != "ENABLED":
        operation = "BLOCKED"
        operation_reason = "CodeQL entitlement is not confirmed."
    elif required_checks_snapshot.get("state") != "ENABLED":
        operation = "BLOCKED"
        operation_reason = "Required-check and ruleset state is not fully confirmed."
    elif target == "not-configured" and has_possible_codeql_requirement(required_checks_snapshot):
        operation = "BLOCKED"
        operation_reason = "Existing required checks or scanning rules may depend on CodeQL."
    elif CODEQL_MUTATIONS_HOLD:
        operation = "BLOCKED"
        operation_reason = "CodeQL remote setup mutations are on hold while read-only Phase 2 verification is completed."
    else:
        operation = "APPLY"
        operation_reason = None
    now = int(time.time()) if now is None else int(now)
    payload = ({"state": "configured", "query_suite": "default"} if target == "configured"
               else {"state": "not-configured"})
    body = {
        "schema_version": 1,
        "repository": {"full_name": full_name, "id": repo_id, "owner": owner, "visibility": visibility},
        "service": "codeql",
        "current": current,
        "target": target,
        "operation": operation,
        "operation_reason": operation_reason,
        "payload": payload,
        "change": {"before": current, "after": payload},
        "diff": {"endpoint": "/code-scanning/default-setup",
                 "before": {"state": current["state"]}, "after": payload},
        "api": "PATCH /repos/{owner}/{repo}/code-scanning/default-setup",
        "required_permissions": [
            "Repository metadata: read.",
            "For classic PAT, repo for private/public repositories or public_repo for public repositories.",
            "For fine-grained credentials, confirm the permission named in X-Accepted-GitHub-Permissions.",
        ],
        "eligibility": entitlement,
        "created_at": now,
        "expires_at": now + PLAN_TTL_SECONDS,
        "advanced_setup_detected": advanced_state == "ENABLED",
        "advanced_setup_state": advanced_state,
        "required_checks": {
            "configuration_change": "ADDITIVE_ONLY",
            "existing_required_checks_modified": False,
            "snapshot": required_checks_snapshot,
        },
        "preconditions": [
            "Repository identity and current Default Setup state remain unchanged.",
            "Repository entitlement is confirmed and no Advanced Setup is present.",
            "Existing checks and branch protection are preserved; Owner reviews any new check context.",
        ],
        "residual_risks": [
            "GitHub may accept the request asynchronously; HTTP 202 is PENDING, not completion.",
            "Default Setup can add analysis checks; this plan does not modify required checks.",
        ],
    }
    return {"body": body, "digest": plan_digest(body)}


def save_json(path, value):
    with Path(path).open("x", encoding="utf-8") as output:
        json.dump(value, output, indent=2, ensure_ascii=False, allow_nan=False)
        output.write("\n")


def load_json(path):
    path = Path(path)
    require(path.is_file() and path.stat().st_size <= MAX_PLAN_FILE, "Plan file missing or too large")
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_json)


def unique_json(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON key in plan")
        result[key] = value
    return result


def gh_api_json(api, path):
    payload, _, _ = api.request(path)
    return payload


def list_secret_names(api, owner, repo):
    return sorted(item["name"] for item in paginated(
        api, f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/actions/secrets"
    ) if isinstance(item, dict) and isinstance(item.get("name"), str))


def list_variables(api, owner, repo):
    return sorted(item["name"] for item in paginated(
        api, f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/actions/variables"
    ) if isinstance(item, dict) and isinstance(item.get("name"), str))


def inspect_github_apps(api, repository):
    owner, repo = parse_repository(repository)
    try:
        installations = paginated(api, "/user/installations")
    except (APIError, Rejected, OSError, ValueError, TypeError) as error:
        status = error.status if isinstance(error, APIError) else "unknown"
        return {
            "state": "UNKNOWN",
            "reason_code": "INSTALLATION_LIST_UNAVAILABLE",
            "reason": f"Authenticated user installation list unavailable (HTTP {status}).",
            "services": {slug: {"state": "UNKNOWN"} for slug in ("codecov", "sonarqubecloud")},
        }
    target = f"{owner}/{repo}".casefold()
    result = {}
    known_slugs = {"codecov", "sonarqubecloud"}

    def record_installation(slug, candidate):
        current = result.get(slug)
        candidate_state = candidate["state"]
        current_state = current["state"] if current is not None else None
        if (current is None or candidate_state == "ENABLED"
                or (current_state != "ENABLED" and candidate_state == "UNKNOWN")):
            result[slug] = candidate

    for installation in installations:
        if not isinstance(installation, dict) or installation.get("app_slug") not in known_slugs:
            continue
        slug = installation["app_slug"]
        installation_id = installation.get("id")
        if not isinstance(installation_id, int):
            record_installation(
                slug, {"state": "UNKNOWN", "reason_code": "INSTALLATION_ID_UNAVAILABLE"}
            )
            continue
        path = f"/user/installations/{installation_id}/repositories"
        try:
            repositories = paginated(api, path)
            names = [item.get("full_name", "").casefold() for item in repositories if isinstance(item, dict)]
            has_access = target in names
            record_installation(slug, {
                "state": "ENABLED" if has_access else "NOT_CONFIGURED",
                "app_slug": slug,
                "installation_id": installation_id,
                "repository_selection": installation.get("repository_selection", "UNKNOWN"),
                "target_repository_access": has_access,
            })
        except (APIError, Rejected, OSError, ValueError, TypeError) as error:
            status = error.status if isinstance(error, APIError) else "unknown"
            record_installation(slug, {
                "state": "UNKNOWN",
                "reason_code": "INSTALLATION_REPOSITORIES_UNAVAILABLE",
                "reason": f"Installation repository scope unavailable (HTTP {status}).",
            })
    for slug in known_slugs:
        result.setdefault(slug, {
            "state": "UNKNOWN",
            "reason_code": "INSTALLATION_NOT_VISIBLE",
            "reason": "No matching installation was visible to this authentication; absence is not proof of non-installation.",
        })
    return {"state": "ENABLED" if any(item["state"] == "ENABLED" for item in result.values()) else "UNKNOWN",
            "services": result}


def _safe_api_result(call, reason):
    try:
        return call(), None
    except APIError as error:
        if error.status in (401, 403):
            return None, {"state": "UNKNOWN", "reason_code": "AUTHORIZATION_INSUFFICIENT",
                          "reason": f"{reason}; GitHub API returned HTTP {error.status}."}
        if error.status == 404:
            return None, {"state": "UNKNOWN", "reason_code": "NOT_VISIBLE_OR_NOT_FOUND",
                          "reason": f"{reason}; the API did not expose the resource."}
        return None, {"state": "UNKNOWN", "reason_code": "API_UNAVAILABLE",
                      "reason": f"{reason}; GitHub API returned HTTP {error.status or 'unknown'}."}
    except (Rejected, OSError, ValueError, TypeError, KeyError):
        return None, {"state": "UNKNOWN", "reason_code": "API_UNAVAILABLE", "reason": reason}


def inspect_repository(repository, api, env=None, *, external_services=(),
                       allow_private_external=False):
    env = os.environ if env is None else env
    if external_services is True:
        external_services = {"codecov", "sonarcloud"}
    else:
        external_services = set(external_services)
    owner, repo = parse_repository(repository)
    encoded_owner, encoded_repo = quote(owner, safe=""), quote(repo, safe="")
    metadata, meta_error = _safe_api_result(
        lambda: gh_api_json(api, f"/repos/{encoded_owner}/{encoded_repo}"),
        "Repository metadata could not be read",
    )
    if meta_error:
        return {"repository": repository, "status": "PARTIAL", "services": {
            name: {"configuration": "UNKNOWN", "reason_code": meta_error["reason_code"],
                   "reason": meta_error["reason"]} for name in SERVICE_NAMES
        }, "errors": [meta_error]}
    require(isinstance(metadata, dict) and isinstance(metadata.get("full_name"), str) and
            metadata["full_name"].casefold() == repository.casefold(),
            "GitHub returned an unexpected repository identity")
    default_branch = metadata.get("default_branch")
    require(isinstance(default_branch, str) and default_branch, "Default branch is not available")
    private_external_blocked = (
        metadata.get("visibility") != "public" and bool(external_services) and not allow_private_external
    )
    workflows, workflow_error = _safe_api_result(
        lambda: workflow_inventory(api, owner, repo, default_branch),
        "Workflow inventory could not be read",
    )
    workflow_files = workflows[0] if workflows else []
    results = {}
    for name in ("semgrep", "trivy", "snyk", "codeql", "codecov"):
        result = workflow_state(name, workflow_files)
        result["execution"] = {
            "state": "UNKNOWN" if result["workflow"] == "ENABLED" else "NOT_RUN"
        }
        result["quality_gate"] = {"state": "NOT_APPLICABLE"}
        if name in ("semgrep", "trivy"):
            result["sarif_upload_eligibility"] = (
                "ENABLED" if metadata.get("visibility") == "public" else "UNKNOWN"
            )
            markers = read_policy()["services"][name].get("workflow_markers", [])
            result["sarif_upload"] = "ENABLED" if any(
                workflow_option_enabled(item["text"], markers, "upload_sarif")
                for item in workflow_files
            ) else "DISABLED"
        results[name] = result
    results["snyk"]["secret"] = _secret_presence(api, owner, repo, "SNYK_TOKEN")
    if results["snyk"]["secret"].get("repository_level") == "NOT_CONFIGURED" and results["snyk"]["workflow"] == "ENABLED":
        results["snyk"]["manual_guide"] = manual_guide(
            repository, "snyk", "MANUAL_REQUIRED", "SECRET_SCOPE_UNCONFIRMED",
            "SNYK_TOKEN is absent from repository-level secret names; organization and environment scopes were not confirmed.",
            f"https://github.com/{quote(owner, safe='')}/{quote(repo, safe='')}/settings/secrets/actions",
            [
                "Open the repository Settings page and select Secrets and variables, then Actions.",
                "Check whether SNYK_TOKEN is already provided by an authorized organization or environment secret.",
                "If no approved scope provides it, create the repository secret using a Snyk credential from the service UI.",
                "Do not put the token in a workflow file or share its value in chat.",
            ],
            ["Snyk workflow execution remains unavailable until the secret is configured."],
            "https://docs.snyk.io/",
        )
    codecov_workflow = results["codecov"]
    codecov_external = (
        {"configuration": "UNKNOWN", "external_inspection": "BLOCKED",
         "reason_code": "PRIVATE_DATA_POLICY_APPROVAL_REQUIRED",
         "reason": "Private-repository transfer requires --allow-private-external."}
        if private_external_blocked else
        _inspect_codecov(repository, env) if "codecov" in external_services else
        {"configuration": "UNKNOWN", "reason_code": "EXPLICIT_OPT_IN_REQUIRED",
         "reason": "No Codecov API request was made; select --service codecov or --external."}
    )
    results["codecov"] = {
        **codecov_external,
        "workflow": codecov_workflow["workflow"],
        "workflow_evidence": codecov_workflow["workflow_evidence"],
        "execution": codecov_workflow["execution"],
        "secret": _secret_presence(api, owner, repo, "CODECOV_TOKEN"),
        "oidc": {
            "compatibility": "VERIFIED_ACTION_ONLY",
            "verified_action_sha": read_policy()["services"]["codecov"]["oidc"]["verified_action_sha"],
            "implementation": "HOLD_CALLER_PERMISSION",
            "workflow_opt_in": "ENABLED" if any(
                workflow_option_enabled(
                    item["text"], read_policy()["services"]["codecov"]["workflow_markers"], "use_oidc"
                )
                for item in workflow_files
            ) else "DISABLED",
            "pinned_action": next((
                ref.split("@", 1)[1]
                for item in workflow_files
                for ref in workflow_uses(item["text"])
                if ref.startswith("codecov/codecov-action@")
            ), "UNKNOWN"),
            "reason": "The pinned Action supports OIDC; enabling id-token: write across existing token-mode callers is not safe for this MVP.",
        },
    }
    if results["codecov"]["secret"].get("repository_level") == "NOT_CONFIGURED" and results["codecov"]["workflow"] == "ENABLED":
        results["codecov"]["manual_guide"] = manual_guide(
            repository, "codecov", "MANUAL_REQUIRED", "UPLOAD_SECRET_SCOPE_UNCONFIRMED",
            "CODECOV_TOKEN is absent from repository-level secret names; organization and environment scopes were not confirmed.",
            f"https://github.com/{quote(owner, safe='')}/{quote(repo, safe='')}/settings/secrets/actions",
            [
                "Open the repository Settings page and select Secrets and variables, then Actions.",
                "Check whether CODECOV_TOKEN is already provided by an authorized organization or environment secret.",
                "If no approved scope provides it, add CODECOV_TOKEN using the repository upload token from Codecov.",
                "Keep the token value out of workflow files and chat.",
            ],
            ["Coverage upload is unavailable until upload authentication is configured."],
            "https://docs.codecov.com/docs/codecov-tokens",
        )
    if "manual_guide" not in results["codecov"] and results["codecov"].get("reason_code") == "API_AUTH_REQUIRED":
        results["codecov"]["manual_guide"] = manual_guide(
            repository, "codecov", "MANUAL_REQUIRED", "API_AUTH_REQUIRED",
            "The Codecov API access token is not configured for read-only inspection.",
            "https://app.codecov.io/",
            [
                "Create a read-only Codecov API access token in your Codecov user settings.",
                "Set CODECOV_API_TOKEN in the local shell environment for this CLI.",
                "Do not use a repository upload token as the API access token or share either value in chat.",
            ],
            ["Codecov registration and coverage state remain UNKNOWN; independent services are unaffected."],
            "https://docs.codecov.com/reference/overview",
        )
    config_path = f"/repos/{encoded_owner}/{encoded_repo}/contents/codecov.yml?ref={quote(default_branch, safe='')}"
    try:
        api.request(config_path)
        results["codecov"]["config_file"] = "codecov.yml"
    except APIError as error:
        results["codecov"]["config_file"] = "NOT_CONFIGURED" if error.status == 404 else "UNKNOWN"
    except Rejected:
        results["codecov"]["config_file"] = "UNKNOWN"
    results["sonarcloud"] = (
        {"configuration": "UNKNOWN", "external_inspection": "BLOCKED",
         "reason_code": "PRIVATE_DATA_POLICY_APPROVAL_REQUIRED",
         "reason": "Private-repository transfer requires --allow-private-external."}
        if private_external_blocked else
        _inspect_sonar(repository, env)
        if "sonarcloud" in external_services else
        {"configuration": "UNKNOWN", "reason_code": "EXPLICIT_OPT_IN_REQUIRED",
         "reason": "No SonarQube Cloud API request was made; select --service sonarcloud or --external."}
    )
    results["codeql"] = _inspect_codeql(metadata, api, owner, repo, workflow_files)
    if workflow_error:
        results["codeql"]["advanced_setup"] = "UNKNOWN"
    results["github_app"] = inspect_github_apps(api, repository)
    for service in ("codecov", "sonarqubecloud"):
        app_state = results["github_app"]["services"].get(service, {})
        if app_state.get("state") == "UNKNOWN":
            app_state["manual_guide"] = manual_guide(
                repository, service, "MANUAL_REQUIRED", "APP_ACCESS_UNKNOWN",
                "The authenticated GitHub API could not confirm this App's selected repository access.",
                "https://github.com/settings/installations",
                [
                    f"Open the installed {service} GitHub App.",
                    f"Review whether {repository} is included in the selected repository access.",
                    "Do not grant access to all repositories unless the Owner explicitly approves it.",
                ],
                ["Only this service's GitHub synchronization may be unavailable."],
            )
    secrets, secret_error = _safe_api_result(
        lambda: list_secret_names(api, owner, repo),
        "Secret names could not be listed; values were not requested",
    )
    variables, variable_error = _safe_api_result(
        lambda: list_variables(api, owner, repo),
        "Repository variables could not be listed",
    )
    results["secrets"] = {"state": "ENABLED" if secrets is not None else "UNKNOWN",
                          "names": secrets or [], "values_read": False, "error": secret_error}
    results["variables"] = {"state": "ENABLED" if variables is not None else "UNKNOWN",
                            "names": variables or [], "write_supported": False, "error": variable_error}
    if workflow_error:
        for value in results.values():
            if isinstance(value, dict) and value.get("workflow") in ("ENABLED", "DISABLED"):
                value["configuration"] = "UNKNOWN"
                value["reason_code"] = "WORKFLOW_INVENTORY_UNAVAILABLE"
                value["workflow"] = "UNKNOWN"
                if isinstance(value.get("execution"), dict):
                    value["execution"] = {"state": "UNKNOWN",
                                          "reason_code": "WORKFLOW_INVENTORY_UNAVAILABLE"}
        for name in ("semgrep", "trivy"):
            if name in results:
                results[name]["sarif_upload"] = "UNKNOWN"
        if isinstance(results.get("codecov", {}).get("oidc"), dict):
            results["codecov"]["oidc"]["workflow_opt_in"] = "UNKNOWN"
        results["workflow_inventory_error"] = workflow_error
    return {
        "repository": repository,
        "repository_id": metadata["id"],
        "visibility": metadata.get("visibility", "UNKNOWN"),
        "owner_type": (metadata.get("owner") or {}).get("type", "UNKNOWN"),
        "status": "PARTIAL" if any(
            isinstance(value, dict) and value.get("configuration") == "UNKNOWN" for value in results.values()
        ) else "COMPLETE",
        "services": results,
        "errors": [item for item in (workflow_error, secret_error, variable_error) if item],
    }


def _secret_presence(api, owner, repo, name):
    try:
        names = list_secret_names(api, owner, repo)
    except (APIError, Rejected, OSError, ValueError, TypeError) as error:
        status = error.status if isinstance(error, APIError) else "unknown"
        return {"state": "UNKNOWN", "reason_code": "SECRET_NAMES_UNAVAILABLE",
                "reason": f"GitHub secret names unavailable (HTTP {status})."}
    if name in names:
        return {"state": "ENABLED", "repository_level": "ENABLED", "name": name,
                "value_read": False, "validity": "UNKNOWN"}
    return {"state": "UNKNOWN", "repository_level": "NOT_CONFIGURED", "name": name,
            "other_scopes": "UNKNOWN", "reason_code": "OTHER_SECRET_SCOPES_NOT_INSPECTED",
            "reason": "Organization/environment secret scope and Actions access were not confirmed.",
            "value_read": False, "validity": "UNKNOWN"}


def _inspect_codeql(metadata, api, owner, repo, workflows):
    advanced = advanced_setup_state(workflows)
    try:
        current, _, status = api.request(
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/code-scanning/default-setup"
        )
        if status == 202:
            return {"configuration": "PENDING", "advanced_setup": advanced, "setup": current}
        require(isinstance(current, dict) and current.get("state") in ("configured", "not-configured"),
                "CodeQL API response is invalid")
        analysis = {"state": "UNKNOWN"}
        if current["state"] == "configured":
            try:
                branch = metadata.get("default_branch")
                require(isinstance(branch, str) and branch, "Default branch is unavailable")
                analysis = codeql_analysis_state(api, owner, repo, branch)
            except APIError as error:
                analysis = {"state": "UNKNOWN", "reason_code": "ANALYSIS_API_UNAVAILABLE",
                            "http_status": error.status}
            except (Rejected, OSError, ValueError, TypeError):
                analysis = {"state": "UNKNOWN", "reason_code": "ANALYSIS_EVIDENCE_INVALID"}
        return {"configuration": "ENABLED" if current["state"] == "configured" else "NOT_CONFIGURED",
                "advanced_setup": advanced, "setup": current, "eligibility": codeql_eligibility(metadata),
                "analysis": analysis}
    except (APIError, Rejected, OSError, ValueError, TypeError) as error:
        if isinstance(error, APIError) and error.status == 404:
            return {"configuration": "UNKNOWN", "advanced_setup": advanced,
                    "reason_code": "ENDPOINT_NOT_AVAILABLE", "reason": "Default Setup state is not exposed."}
        status = error.status if isinstance(error, APIError) else "unknown"
        return {"configuration": "UNKNOWN", "advanced_setup": advanced,
                "reason_code": "AUTH_OR_ENTITLEMENT_UNKNOWN",
                "reason": f"Default Setup state could not be confirmed (HTTP {status})."}


def codeql_analysis_state(api, owner, repo, default_branch):
    encoded_owner, encoded_repo = quote(owner, safe=""), quote(repo, safe="")
    branch = quote(default_branch, safe="")
    commit, _, _ = api.request(f"/repos/{encoded_owner}/{encoded_repo}/commits/{branch}")
    require(isinstance(commit, dict) and isinstance(commit.get("sha"), str) and commit["sha"],
            "Default-branch commit identity is unavailable")
    head_sha = commit["sha"]
    rows = paginated(
        api, f"/repos/{encoded_owner}/{encoded_repo}/code-scanning/analyses"
    )
    ref = f"refs/heads/{default_branch}"
    matching_ref_head = [
        row for row in rows
        if isinstance(row, dict) and row.get("ref") == ref and row.get("commit_sha") == head_sha
    ]
    codeql_rows = [
        row for row in matching_ref_head
        if isinstance(row.get("tool"), dict) and
        isinstance(row["tool"].get("name"), str) and
        row["tool"]["name"].casefold() == "codeql"
    ]
    if not codeql_rows:
        return {"state": "UNKNOWN", "reason_code": "NO_CURRENT_CODEQL_ANALYSIS",
                "expected_tool": "CodeQL", "expected_ref": ref, "expected_commit_sha": head_sha}
    observed = []
    for row in codeql_rows:
        error = row.get("error")
        if not isinstance(error, str):
            row_state = "UNKNOWN"
        elif error:
            row_state = "FAIL"
        else:
            row_state = "PASS"
        observed.append({
            "state": row_state,
            "tool": row["tool"]["name"],
            "ref": row["ref"],
            "commit_sha": row["commit_sha"],
            "category": row.get("category", "UNKNOWN"),
            "analysis_key": row.get("analysis_key", "UNKNOWN"),
            "error_present": bool(error) if isinstance(error, str) else "UNKNOWN",
            "created_at": row.get("created_at"),
        })
    return {
        "state": "UNKNOWN",
        "reason_code": "ANALYSIS_PROVENANCE_UNAVAILABLE",
        "reason": "The Code Scanning analysis response does not prove execution by the current Default Setup.",
        "expected_tool": "CodeQL",
        "expected_ref": ref,
        "expected_commit_sha": head_sha,
        "observed_analyses": observed,
    }


def _inspect_sonar(repository, env):
    # Avoid asserting App/project state without a confirmed public response.
    key = "SONARCLOUD_API_TOKEN"
    host = env.get("SONARCLOUD_API_HOST", "sonarcloud.io")
    require(host in ("sonarcloud.io", "sonarqube.us", "sonarqube.au"),
            "Unapproved SonarQube Cloud host")
    if not env.get(key):
        result = {"configuration": "UNKNOWN", "reason_code": "AUTH_REQUIRED",
                  "reason": f"Set {key} in the local environment to enable read-only API inspection.",
                  "authentication": "NOT_CONFIGURED"}
        return {**result, "manual_guide": sonar_manual_guide(repository, result, host)}
    try:
        _, repo_name = parse_repository(repository)
        data = _read_public_json(
            host, "/api/projects/search?q=" + quote(repo_name, safe=""), env[key]
        )
        components = data.get("components", []) if isinstance(data, dict) else []
        matches = [item for item in components if isinstance(item, dict) and item.get("name") == repo_name]
        if len(matches) > 1:
            result = {"configuration": "UNKNOWN", "reason_code": "AMBIGUOUS_PROJECT_MATCH",
                      "reason": "Multiple projects match; no project identity was selected."}
        elif not matches:
            result = {"configuration": "UNKNOWN", "reason_code": "PROJECT_BINDING_UNKNOWN",
                      "reason": "No exact-name candidate is visible; project registration and repository binding remain unconfirmed."}
        else:
            project = matches[0]
            project_key = project.get("key")
            result = {"configuration": "UNKNOWN", "reason_code": "PROJECT_BINDING_UNKNOWN",
                      "candidate_project_key": project_key if isinstance(project_key, str) else None,
                      "analysis": "UNKNOWN", "quality_gate": "UNKNOWN",
                      "github_app": "UNKNOWN",
                      "reason": "A name match is only a candidate; public API evidence did not confirm this repository's binding."}
    except APIError as error:
        code = "RATE_LIMITED" if error.rate_limited else "AUTHORIZATION_INSUFFICIENT" if error.status in (401, 403) else "API_UNAVAILABLE"
        result = {"configuration": "UNKNOWN", "reason_code": code,
                  "reason": f"SonarQube Cloud project state could not be confirmed (HTTP {error.status})."}
    except Rejected:
        result = {"configuration": "UNKNOWN", "reason_code": "API_UNAVAILABLE",
                  "reason": "SonarQube Cloud project state could not be confirmed."}
    return {**result, "authentication": "CONFIGURED",
            "manual_guide": sonar_manual_guide(repository, result, host)}


def _inspect_codecov(repository, env):
    owner, repo = parse_repository(repository)
    token = env.get("CODECOV_API_TOKEN")
    if not token:
        return {
            "configuration": "UNKNOWN",
            "reason_code": "API_AUTH_REQUIRED",
            "reason": "A Codecov API access token is not configured; repository registration cannot be confirmed.",
            "api_authentication": "NOT_CONFIGURED",
            "upload_token": {"state": "UNKNOWN", "value_read": False, "validity": "UNKNOWN"},
            "coverage": {"state": "UNKNOWN"},
            "oidc": {"compatibility": "HOLD", "reason": "Pinned Action compatibility is not verified by this CLI."},
        }
    base = f"/api/v2/github/{quote(owner, safe='')}/repos/{quote(repo, safe='')}/"
    try:
        data = _read_public_json("api.codecov.io", base, token)
        try:
            report = _read_public_json("api.codecov.io", base + "report/", token)
        except Rejected:
            report = None
        active = data.get("active") if isinstance(data, dict) else None
        configuration = "ENABLED" if isinstance(data, dict) else "UNKNOWN"
        coverage = {"state": "ENABLED" if isinstance(report, dict) else "UNKNOWN",
                    "result": "UNKNOWN"}
        if isinstance(report, dict):
            coverage["commit"] = report.get("commitid") or report.get("commit")
            coverage["totals"] = report.get("totals")
        return {
            "configuration": configuration,
            "reason_code": "CODECOV_REPOSITORY_VISIBLE",
            "repository_active": active if isinstance(active, bool) else "UNKNOWN",
            "active_is_upload_evidence": False,
            "api_authentication": "CONFIGURED",
            "upload_token": {"state": "UNKNOWN", "value_read": False, "validity": "UNKNOWN"},
            "coverage": coverage,
            "github_app": {"state": "UNKNOWN", "reason_code": "APP_ACCESS_NOT_INFERRED"},
            "oidc": {"compatibility": "HOLD", "reason": "Pinned Action compatibility is not verified by this CLI."},
        }
    except APIError as error:
        code = "RATE_LIMITED" if error.rate_limited else "AUTHORIZATION_INSUFFICIENT" if error.status in (401, 403) else "API_UNAVAILABLE"
        return {
            "configuration": "UNKNOWN",
            "reason_code": code,
            "reason": f"Codecov API state could not be confirmed (HTTP {error.status}).",
            "api_authentication": "UNKNOWN",
            "upload_token": {"state": "UNKNOWN", "value_read": False, "validity": "UNKNOWN"},
            "coverage": {"state": "UNKNOWN"},
            "oidc": {"compatibility": "HOLD", "reason": "Pinned Action compatibility is not verified by this CLI."},
        }
    except Rejected:
        return {
            "configuration": "UNKNOWN",
            "reason_code": "API_UNAVAILABLE",
            "reason": "Codecov API state could not be confirmed.",
            "api_authentication": "UNKNOWN",
            "upload_token": {"state": "UNKNOWN", "value_read": False, "validity": "UNKNOWN"},
            "coverage": {"state": "UNKNOWN"},
            "oidc": {"compatibility": "HOLD", "reason": "Pinned Action compatibility is not verified by this CLI."},
        }


def recommendations(inspection, free_only=True, service=None):
    if service is not None:
        require(service in SERVICE_NAMES, "Unknown service")
    policy = read_policy()
    defaults = policy.get("defaults", {})
    result = []
    for name in SERVICE_NAMES:
        if service is not None and name != service:
            continue
        spec = policy["services"][name]
        observed = inspection["services"].get(name, {})
        status = observed.get("configuration", "UNKNOWN")
        recommended = spec["recommendation"]
        if name == "snyk" and not observed.get("workflow_evidence"):
            recommended = "CONDITIONAL"
        if name == "sonarcloud" and status == "UNKNOWN":
            recommended = "CONDITIONAL"
        if name == "codeql":
            eligibility = observed.get("eligibility", "UNKNOWN")
            if eligibility == "NOT_APPLICABLE":
                recommended = "NOT_APPLICABLE"
            elif eligibility != "ENABLED":
                recommended = "CONDITIONAL"
        effective_free_only = (
            free_only and defaults.get("free_only", False)
        ) or spec.get("paid_features", defaults.get("paid_features")) == "BLOCK"
        mode = "FREE_ONLY" if effective_free_only else "STANDARD"
        result.append({"service": name, "configuration": status,
                       "recommendation": recommended, "mode": mode,
                       "reason": spec["recommendation_reason"]})
    return {"repository": inspection["repository"], "free_only": free_only, "recommendations": result,
            "note": "Recommendations are not approval to change remote settings."}


def select_service(inspection, service):
    if service is None:
        return inspection
    require(service in SERVICE_NAMES, "Unknown service")
    selected = inspection.get("services", {}).get(service, {"configuration": "UNKNOWN"})
    return {
        "repository": inspection["repository"],
        "repository_id": inspection.get("repository_id"),
        "visibility": inspection.get("visibility", "UNKNOWN"),
        "status": service_verification_status(selected),
        "services": {service: selected},
        "errors": inspection.get("errors", []),
    }


def codeql_plan(repository, api, target):
    owner, repo = parse_repository(repository)
    metadata = gh_api_json(api, f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}")
    require(isinstance(metadata, dict) and isinstance(metadata.get("full_name"), str) and
            metadata["full_name"].casefold() == repository.casefold(),
            "GitHub returned an unexpected repository identity")
    workflow_files, _ = workflow_inventory(api, owner, repo, metadata["default_branch"])
    current, _, status = api.request(
        f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/code-scanning/default-setup"
    )
    require(status != 202, "CodeQL setup request is pending; wait for a normal later verify")
    advanced = advanced_setup_state(workflow_files)
    checks = read_required_checks_snapshot(api, owner, repo, metadata["default_branch"])
    return create_codeql_plan(metadata, current, target, advanced, codeql_eligibility(metadata),
                              required_checks_snapshot=checks)


def read_required_checks_snapshot(api, owner, repo, branch):
    encoded_owner, encoded_repo, encoded_branch = (
        quote(owner, safe=""), quote(repo, safe=""), quote(branch, safe="")
    )
    branch_state = "UNKNOWN"
    branch_checks = None
    try:
        response, _, status = api.request(
            f"/repos/{encoded_owner}/{encoded_repo}/branches/{encoded_branch}/protection/required_status_checks"
        )
        if status == 200 and isinstance(response, dict):
            contexts = response.get("contexts")
            checks = response.get("checks")
            require(isinstance(contexts, list) and isinstance(checks, list),
                    "Branch required-check response is invalid")
            require(all(isinstance(item, str) for item in contexts) and
                    all(isinstance(item, dict) and isinstance(item.get("context"), str)
                        for item in checks),
                    "Branch required-check entries are invalid")
            branch_checks = {"contexts": sorted(set(item for item in contexts if isinstance(item, str))),
                             "checks": sorted(
                                 [{"context": item.get("context"), "app_id": item.get("app_id")}
                                  for item in checks],
                                 key=lambda item: (str(item["context"]), str(item["app_id"])),
                             )}
            branch_state = "ENABLED"
    except APIError:
        pass
    except (Rejected, OSError, ValueError, TypeError):
        pass
    try:
        ruleset_summaries = paginated(
            api, f"/repos/{encoded_owner}/{encoded_repo}/rulesets?includes_parents=true"
        )
        normalized = []
        for summary in ruleset_summaries:
            require(isinstance(summary, dict) and type(summary.get("id")) is int and
                    summary.get("enforcement") in ("active", "evaluate", "disabled") and
                    isinstance(summary.get("target"), str) and
                    isinstance(summary.get("source"), str) and
                    isinstance(summary.get("source_type"), str),
                    "Ruleset list summary is incomplete")
            detail, _, detail_status = api.request(
                f"/repos/{encoded_owner}/{encoded_repo}/rulesets/{summary['id']}?includes_parents=true"
            )
            require(detail_status == 200 and isinstance(detail, dict) and
                    type(detail.get("id")) is int and detail["id"] == summary["id"] and
                    detail.get("enforcement") == summary["enforcement"] and
                    detail.get("target") == summary["target"] and
                    detail.get("source") == summary["source"] and
                    detail.get("source_type") == summary["source_type"] and
                    isinstance(detail.get("conditions"), dict) and
                    isinstance(detail.get("rules"), list),
                    "Ruleset snapshot is incomplete")
            require(
                ("conditions" not in summary or summary["conditions"] == detail["conditions"]) and
                ("rules" not in summary or summary["rules"] == detail["rules"]),
                "Ruleset list and detail responses conflict",
            )
            require(all(isinstance(rule, dict) and isinstance(rule.get("type"), str)
                        for rule in detail["rules"]),
                    "Ruleset rules are incomplete")
            normalized.append(detail)
        return {"state": "ENABLED" if branch_state == "ENABLED" else "UNKNOWN",
                "branch": branch, "branch_protection": branch_state,
                "branch_required_checks": branch_checks, "rulesets": sorted(normalized, key=lambda item: str(item["id"]))}
    except (APIError, Rejected, OSError, ValueError, TypeError):
        return {"state": "UNKNOWN", "branch": branch, "branch_protection": branch_state,
                "branch_required_checks": branch_checks, "rulesets": None}


def has_possible_codeql_requirement(snapshot):
    branch_checks = snapshot.get("branch_required_checks")
    if not isinstance(branch_checks, dict) or branch_checks.get("contexts") or branch_checks.get("checks"):
        return True
    rulesets = snapshot.get("rulesets", [])
    if not isinstance(rulesets, list):
        return True
    for ruleset in rulesets:
        if ruleset.get("enforcement") != "active":
            continue
        for rule in ruleset.get("rules", []):
            if rule.get("type") == "code_scanning":
                return True
            if rule.get("type") == "required_status_checks":
                params = rule.get("parameters")
                required = params.get("required_status_checks") if isinstance(params, dict) else None
                if not isinstance(required, list) or required:
                    return True
    return False


def validate_plan_time(body, now):
    created_at = body.get("created_at")
    expires_at = body.get("expires_at")
    require(type(created_at) is int and type(expires_at) is int and created_at >= 0 and
            expires_at == created_at + PLAN_TTL_SECONDS,
            "Plan creation and expiry timestamps are inconsistent")
    require(created_at <= now <= expires_at, "Plan expired or is not yet valid; regenerate it")


def current_codeql_state(body, api):
    owner, repo = parse_repository(body["repository"]["full_name"])
    metadata = gh_api_json(api, f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}")
    require(isinstance(metadata, dict) and
            metadata.get("id") == body["repository"]["id"] and
            metadata.get("full_name") == body["repository"]["full_name"] and
            metadata.get("visibility") == body["repository"]["visibility"] and
            ((metadata.get("owner") or {}).get("login") if isinstance(metadata.get("owner"), dict)
             else metadata.get("owner")) == body["repository"]["owner"] and
            isinstance(metadata.get("default_branch"), str) and metadata["default_branch"],
            "Repository identity changed or is incomplete; regenerate the plan")
    current, _, status = api.request(
        f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/code-scanning/default-setup"
    )
    require(status != 202, "CodeQL setup request is pending; verify later")
    require(isinstance(current, dict) and
            current.get("state") == body["current"].get("state") and
            current.get("query_suite") == body["current"].get("query_suite"),
            "CodeQL state changed; regenerate the plan")
    return owner, repo, metadata, current


def apply_codeql_plan(plan, approval, api, now=None, expected_repository=None, clock=None):
    require(isinstance(plan, dict) and set(plan) == {"body", "digest"}, "Invalid CodeQL plan")
    body = plan["body"]
    require(isinstance(body, dict), "Invalid CodeQL plan body")
    repo_identity = body.get("repository")
    require(isinstance(repo_identity, dict), "Invalid plan repository")
    require(plan["digest"] == plan_digest(body), "Plan digest mismatch")
    require(approval == plan["digest"], "Explicit approved plan digest required")
    require(body.get("schema_version") == 1 and body.get("service") == "codeql",
            "Unsupported service plan")
    if expected_repository is not None:
        full_name = repo_identity.get("full_name")
        require(isinstance(full_name, str) and isinstance(expected_repository, str) and
                full_name.casefold() == expected_repository.casefold(),
                "Plan repository does not match --repo")
    require(body.get("target") in ("configured", "not-configured") and
            body.get("payload") == ({"state": "configured", "query_suite": "default"}
                                    if body.get("target") == "configured"
                                    else {"state": "not-configured"}),
            "Invalid CodeQL plan payload")
    clock = time.time if clock is None else clock
    current_time = lambda: int(clock() if now is None else now)
    validate_plan_time(body, current_time())
    require(isinstance(body.get("current"), dict) and
            body["current"].get("state") in ("configured", "not-configured"),
            "Invalid CodeQL plan current state")
    if body["target"] == body["current"]["state"]:
        require(body.get("operation") == "NO_CHANGE",
                "Only read-only NO_CHANGE verification is currently allowed")
        current_codeql_state(body, api)
        validate_plan_time(body, current_time())
        return {"result": "NO_CHANGE", "configuration": body["current"]["state"]}
    require(body.get("operation") == "APPLY",
            "Plan is blocked and cannot be applied")
    owner, repo, metadata, _ = current_codeql_state(body, api)
    require(not CODEQL_MUTATIONS_HOLD,
            "CodeQL remote setup mutations are on hold; no change was made")
    workflows, _ = workflow_inventory(api, owner, repo, metadata["default_branch"])
    advanced = advanced_setup_state(workflows)
    require(advanced == "NOT_CONFIGURED" and not body.get("advanced_setup_detected"),
            "Advanced Setup is detected or unconfirmed; no change was made")
    checks = read_required_checks_snapshot(api, owner, repo, metadata["default_branch"])
    require(body["required_checks"]["snapshot"].get("state") == "ENABLED" and
            checks == body["required_checks"]["snapshot"],
            "Required-check or ruleset state is unknown or changed; no change was made")
    require(
        body["target"] != "not-configured" or not has_possible_codeql_requirement(checks),
        "Existing required checks or scanning rules may depend on CodeQL; no change was made",
    )
    require(codeql_eligibility(metadata) == body["eligibility"] == "ENABLED",
            "CodeQL entitlement is not confirmed; no change was made")
    validate_plan_time(body, current_time())
    _, _, response_status = api.request(
        f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/code-scanning/default-setup",
        method="PATCH", body=body["payload"],
    )
    if response_status == 202:
        return {"result": "PENDING", "configuration": "PENDING"}
    if response_status not in (200, 201):
        raise Rejected("CodeQL API did not confirm the configuration update")
    return {"result": "ACCEPTED", "configuration": "PENDING",
            "note": "A later verify is required; acceptance is not analysis success."}


def verify(repository, api, service, allow_private_external=False):
    external = {service} if service in ("codecov", "sonarcloud") else set()
    inspected = inspect_repository(repository, api, external_services=external,
                                   allow_private_external=allow_private_external)
    if service:
        result = inspected["services"].get(service, {"configuration": "UNKNOWN"})
        return {"repository": repository, "service": service,
                "status": service_verification_status(result), "result": result}
    return inspected


def service_verification_status(result):
    if not isinstance(result, dict):
        return "PARTIAL"
    if result.get("configuration", "UNKNOWN") in ("UNKNOWN", "BLOCKED", "PENDING"):
        return "PARTIAL"
    if result.get("advanced_setup") == "UNKNOWN" or has_manual_guidance(result):
        return "PARTIAL"
    if result.get("workflow") == "UNKNOWN":
        return "PARTIAL"
    execution = result.get("execution")
    if isinstance(execution, dict) and execution.get("state") == "UNKNOWN":
        return "PARTIAL"
    secret = result.get("secret")
    if result.get("workflow") == "ENABLED" and isinstance(secret, dict) and secret.get("state") == "UNKNOWN":
        return "PARTIAL"
    analysis = result.get("analysis")
    if result.get("configuration") == "ENABLED" and isinstance(analysis, dict) and analysis.get("state") != "PASS":
        return "PARTIAL"
    quality_gate = result.get("quality_gate")
    if isinstance(quality_gate, dict) and quality_gate.get("state") in ("UNKNOWN", "BLOCKED", "PENDING", "FAIL"):
        return "PARTIAL"
    if isinstance(quality_gate, str) and quality_gate in ("UNKNOWN", "BLOCKED", "PENDING", "FAIL"):
        return "PARTIAL"
    coverage = result.get("coverage")
    if result.get("configuration") == "ENABLED" and isinstance(coverage, dict):
        if coverage.get("state") != "ENABLED" or coverage.get("result") != "PASS":
            return "PARTIAL"
    return "COMPLETE"


def human_output(result):
    def guide_lines(guide):
        return [
            f"  Manual setup: {guide['status']}",
            f"  Reason: {guide['reason']}",
            f"  Configuration URL: {guide['configuration_url']}",
            f"  Documentation URL: {guide.get('documentation_url') or 'UNKNOWN'}",
            "  Required steps:",
            *(f"    {index}. {step}" for index, step in enumerate(guide["steps"], 1)),
            f"  Verification: {guide['verification_command']}",
            f"  Impact: {' '.join(guide['impact'])}",
        ]

    lines = []
    repository = result.get("repository")
    if repository:
        lines.append(f"Repository: {repository}")
    if "services" in result:
        lines.append(f"Status: {result.get('status', 'UNKNOWN')}")
        for name, value in result["services"].items():
            if not isinstance(value, dict) or name in ("secrets", "variables", "github_app"):
                continue
            state = value.get("configuration", value.get("state", "UNKNOWN"))
            lines.append(f"\nService: {name}")
            lines.append(f"  Configuration: {state}")
            if value.get("workflow"):
                lines.append(f"  Workflow: {value['workflow']}")
            if value.get("reason"):
                lines.append(f"  Reason: {value['reason']}")
            guide = value.get("manual_guide")
            if isinstance(guide, dict):
                lines.extend(guide_lines(guide))
        github_app = result["services"].get("github_app")
        app_services = github_app.get("services") if isinstance(github_app, dict) else None
        if isinstance(app_services, dict):
            for name, value in app_services.items():
                guide = value.get("manual_guide") if isinstance(value, dict) else None
                if isinstance(guide, dict):
                    lines.append(f"\nService: {name}")
                    lines.extend(guide_lines(guide))
    elif "service" in result and isinstance(result.get("result"), dict):
        value = result["result"]
        lines.extend([
            f"Service: {result['service']}",
            f"Repository: {repository}",
            f"Configuration: {value.get('configuration', 'UNKNOWN')}",
        ])
        if value.get("reason"):
            lines.append(f"Reason: {value['reason']}")
        if isinstance(value.get("manual_guide"), dict):
            lines.extend(guide_lines(value["manual_guide"]))
        if isinstance(value.get("analysis"), dict):
            lines.append(f"Analysis: {value['analysis'].get('state', 'UNKNOWN')}")
        if isinstance(value.get("quality_gate"), str):
            lines.append(f"Quality Gate: {value['quality_gate']}")
    elif "recommendations" in result:
        lines.append(f"Recommendations for {repository} (free-only={result.get('free_only')}):")
        for item in result["recommendations"]:
            lines.append(f"  {item['service']}: {item['recommendation']} "
                         f"(configuration={item['configuration']}; {item['mode']})")
    elif "body" in result and "digest" in result:
        body = result["body"]
        lines.extend([
            f"Service: CodeQL",
            f"Repository: {body['repository']['full_name']}",
            f"Operation: {body['operation']}",
            f"Current: {body['current'].get('state', 'UNKNOWN')}",
            f"Target: {body['target']}",
            f"Plan digest: {result['digest']}",
            f"Expires: {body['expires_at']}",
            "No external write was performed.",
        ])
    elif "result" in result:
        lines.append(f"Result: {result['result']}")
        if result.get("configuration"):
            lines.append(f"Configuration: {result['configuration']}")
        if result.get("note"):
            lines.append(f"Note: {result['note']}")
    else:
        lines.append(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
    return "\n".join(lines)


def has_manual_guidance(value):
    if isinstance(value, dict):
        if value.get("status") == "MANUAL_REQUIRED":
            return True
        return any(has_manual_guidance(item) for item in value.values())
    if isinstance(value, list):
        return any(has_manual_guidance(item) for item in value)
    return False


def has_pending_state(value):
    if isinstance(value, dict):
        if value.get("configuration") == "PENDING" or value.get("state") == "PENDING":
            return True
        return any(has_pending_state(item) for item in value.values())
    if isinstance(value, list):
        return any(has_pending_state(item) for item in value)
    return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("inspect", "recommend", "plan", "apply", "verify"):
        child = sub.add_parser(command)
        child.add_argument("--repo", required=True, help="GitHub OWNER/REPOSITORY")
        child.add_argument("--format", choices=("json", "text"), default="json")
        if command in ("inspect", "recommend", "plan", "verify"):
            child.add_argument("--service", choices=SERVICE_NAMES,
                               required=command == "plan")
        if command == "recommend":
            child.add_argument("--free-only", action="store_true", default=True)
        if command == "inspect":
            child.add_argument("--external", action="store_true",
                               help="Explicitly allow read-only Codecov and SonarQube Cloud API requests")
        if command in ("inspect", "verify"):
            child.add_argument("--allow-private-external", action="store_true",
                               help="Explicitly approve sending the repository identifier to selected external APIs")
        if command == "plan":
            child.add_argument("--mode", choices=("default", "disabled"), default="default")
            child.add_argument("--output")
        if command == "apply":
            child.add_argument("--plan", required=True)
            child.add_argument("--approve", required=True)
    args = parser.parse_args(argv)
    api = GitHubAPI()
    try:
        if args.command == "inspect":
            selected_external = (
                {"codecov", "sonarcloud"} if args.external else
                {args.service} if args.service in ("codecov", "sonarcloud") else set()
            )
            result = select_service(
                inspect_repository(args.repo, api, external_services=selected_external,
                                   allow_private_external=args.allow_private_external), args.service
            )
        elif args.command == "recommend":
            result = recommendations(inspect_repository(args.repo, api), args.free_only, args.service)
        elif args.command == "plan":
            require(args.service == "codeql", "Only CodeQL Default Setup supports external changes")
            target = "not-configured" if args.mode == "disabled" else "configured"
            result = codeql_plan(args.repo, api, target)
            if args.output:
                save_json(args.output, result)
                result = {"plan": args.output, "digest": result["digest"], "operation": result["body"]["operation"]}
        elif args.command == "apply":
            result = apply_codeql_plan(load_json(args.plan), args.approve, api,
                                       expected_repository=args.repo)
        else:
            result = verify(args.repo, api, args.service, args.allow_private_external)
        if args.format == "text":
            print(human_output(result))
        else:
            print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
        if isinstance(result, dict):
            operation = result.get("operation")
            if isinstance(result.get("body"), dict):
                operation = result["body"].get("operation")
            if result.get("status") == "PARTIAL" or result.get("result") == "PENDING" or operation == "BLOCKED" or \
                    has_pending_state(result) or has_manual_guidance(result):
                return 3
        return 0
    except (Rejected, APIError, OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired) as error:
        if isinstance(error, APIError) and error.rate_limited:
            message = "API rate limit reached; retry after the reset interval."
        elif isinstance(error, APIError):
            message = {
                401: "GitHub CLI authentication is missing or expired; run gh auth login locally.",
                403: "GitHub denied access; confirm repository access, Code Scanning entitlement, and API permissions.",
                404: "GitHub did not expose this resource; it may be absent or inaccessible.",
                429: "GitHub API rate limit reached; retry after the reset interval.",
            }.get(error.status, str(error))
        elif isinstance(error, Rejected):
            message = str(error)
        else:
            message = type(error).__name__
        print("STOP: " + message, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

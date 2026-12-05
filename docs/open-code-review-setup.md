# Legacy OpenCodeReview integration

[Repository home](../README.md)

> **New adoption: HOLD.** This page describes the existing integration, not a recommended new setup. It is outside the shared CI/CD catalog. Do not copy or enable the legacy caller in a new repository until its trust boundary and data-handling policy have been separately reviewed and authorized.

## Current contract

[ocr-review.yml](../.github/workflows/ocr-review.yml) is a reusable workflow; [caller-example.yml](../.github/workflows/caller-example.yml) is the historical caller and is also a live workflow in this repository. Neither is changed by this documentation.

| Area | Current implementation |
| --- | --- |
| Inputs | base-ref, head-ref, pr-number, pr-title, concurrency (5), ocr-version (latest), tooling-ref (master) |
| Named secrets | OCR_LLM_URL, OCR_LLM_AUTH_TOKEN, OCR_LLM_MODEL |
| Optional variable | OCR_LLM_USE_ANTHROPIC (default false) |
| Permissions | contents: read, pull-requests: write, issues: write |
| Review runtime | Node 20; installs OpenCodeReview CLI; sends review data to configured LLM |
| Comment poster | Downloaded from tooling-ref of the central repo |
| Failure diagnostics | ocr-debug-logs artifact with OCR output/stderr when available |

The existing caller references @master and triggers on pull_request_target and matching issue comments. The called workflow checks out the PR head SHA when available, uses LLM credentials, and posts comments with GitHub token permissions. It does not implement a complete PR-comment authorization or issue_comment PR-ref resolution in the inspected code. Do not assume manual comment re-review works or that arbitrary PRs are trusted. Existing startup failures are not diagnosed by this guide.

## Operating boundary

Before extending or enabling OCR, verify trusted event and contributor scope, authorization for comment-driven execution, correct PR identity/ref resolution, credential isolation, checkout behavior, output handling, and pinned workflow/tooling/package references. Treat repository diffs and review output as untrusted. Check LLM provider data policy before sending private code or sensitive diffs. Do not print secret values, upload raw diagnostics without inspecting them, or grant unrelated write permissions. The checked-in implementation still uses mutable references/defaults; a documentation change does not harden it. No leak or exploit has been established by this static inspection.

For an existing deployment, retain only explicitly approved use, monitor actual results and disable unsafe operation if its trust assumptions cannot be established. Do not change required checks blindly; a comment-producing workflow is not by itself a code-quality gate. Do not run OCR merely to validate the new shared CI/CD migration. A separate authorized remediation would be needed before broader rollout.

## Historical setup

The original Japanese setup guide, including the historical configuration and troubleshooting examples, is retained at the [previous revision](https://github.com/yohi/.github/blob/c30998b36acf00a4d7c4bed5ff2cf2b3ae6b3c25/docs/OPEN_CODE_REVIEW_SETUP.md). It is historical reference, not an executable instruction set. Current input and permission definitions are authoritative in the workflow YAML. The [historical review architecture](ai-code-review-architecture.md) is also not a current deployment policy.

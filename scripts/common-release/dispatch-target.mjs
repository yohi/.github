import { lstatSync, readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { resolve } from "node:path";
import { parseSemVer } from "./release-version-guard.mjs";

// Conservative subset of release-please v17.6.0 (manifest.ts: parseConfig,
// buildPullRequests, findOpenReleasePullRequests, createOrUpdatePullRequest;
// strategies/base.ts, strategies/node.ts, util/pull-request-{body,overflow-handler}.ts).
// Only the single root Node strategy with default management labels and body
// format is supported. Reject unknown config rather than guessing a branch.
class DispatchError extends Error {}

function assert(condition, message) {
  if (!condition) throw new DispatchError(message);
}

function hasOnlyKeys(value, keys) {
  return value !== null && typeof value === "object" && !Array.isArray(value) &&
    Object.keys(value).every((key) => keys.includes(key));
}

function candidateBranch(config, manifest, pkg, base) {
  assert(hasOnlyKeys(config, ["$schema", "packages", "release-type", "prerelease", "include-component-in-tag", "separate-pull-requests"]),
    "Unsupported dispatch config (single root Node, default labels, no plugins)");
  assert(hasOnlyKeys(config.packages, ["."]) && Object.hasOwn(config.packages, "."), "Dispatch requires a single root package");
  const root = config.packages["."];
  assert(hasOnlyKeys(root, ["release-type", "prerelease", "include-component-in-tag"]), "Unsupported root package config");
  assert((root["release-type"] ?? config["release-type"] ?? "node") === "node" &&
    (root["include-component-in-tag"] ?? config["include-component-in-tag"]) === false &&
    (config["separate-pull-requests"] === undefined || config["separate-pull-requests"] === true),
    "Dispatch requires the standalone root Node strategy with unprefixed tags");
  for (const value of [config.prerelease, root.prerelease]) {
    assert(value === undefined || typeof value === "boolean", "Invalid prerelease config");
  }
  assert(hasOnlyKeys(manifest, ["."]) && Object.hasOwn(manifest, ".") && pkg?.version === manifest["."], "Invalid root package/manifest");
  parseSemVer(pkg.version);
  assert(typeof pkg.name === "string" && /^(?:@[a-z0-9_-]+\/)?[a-z0-9][a-z0-9._-]*$/.test(pkg.name), "Unsupported Node package name");
  assert(typeof base === "string" && /^[A-Za-z0-9][A-Za-z0-9._/-]*$/.test(base), "Unsupported default branch");
  const component = pkg.name.startsWith("@") ? pkg.name.split("/")[1] : pkg.name;
  // BaseStrategy.getBranchComponent() is independent of includeComponentInTag.
  assert(!/--(?:components|groups)--/.test(base) && !/--(?:components|groups)--/.test(component), "Ambiguous branch component");
  return `release-please--branches--${base}--components--${component}`;
}

const HEADER = ":robot: I have created a release *beep* *boop*";
const FOOTER = "This PR was generated with [Release Please](https://github.com/googleapis/release-please). See [documentation](https://github.com/googleapis/release-please#release-please).";

function assertRecognizableBody(body) {
  assert(typeof body === "string" && body.length <= 65536 && !body.includes("<") &&
    !body.includes("This release is too large to preview in the pull request body. View the full release notes here:"),
    "Dispatch does not support overflow or HTML release PR bodies");
  const parts = body.trim().replace(/\r\n/g, "\n").split(/^---$/m);
  assert(parts.length === 3 && parts[0].trim() === HEADER && parts[2].trim() === FOOTER,
    "Unrecognized standard Release Please body");
  const heading = /^## \[([^\]\n]+)\]\(https:\/\/[^)\n]+\)(?: \(\d{4}-\d{2}-\d{2}\))?(?:\n|$)/.exec(parts[1].trim());
  assert(heading !== null, "Unrecognized Release Please version heading");
  // A plain, valid linked version heading and two delimiters form a strict
  // subset of PullRequestBody.parse's single-release recognition grammar.
  parseSemVer(heading[1]);
}

export function validateDispatchTarget({ config, manifest, pkg, prs, repository, base, number, authorizedLabels }) {
  const branch = candidateBranch(config, manifest, pkg, base);
  assert(typeof repository === "string" && /^[^/]+\/[^/]+$/.test(repository), "Invalid repository identity");
  assert(Number.isSafeInteger(number) && number > 0 && Array.isArray(prs), "Invalid PR identity or inventory");
  // Query ALL open PRs, not just the default base: Release Please compares
  // branch names and code-suggester may select by owner:head without base.
  assert(prs.every((pr) => Number.isSafeInteger(pr?.number) && pr.state === "open" &&
    typeof pr.base?.ref === "string" && typeof pr.head?.ref === "string"), "Incomplete open PR inventory");
  const matches = prs.filter((pr) => pr.head.ref === branch);
  assert(matches.length === 1 && matches[0].number === number, "Release Please candidate does not identify the authorized PR uniquely");
  const pr = matches[0];
  const scoped = prs.filter((item) => item.base.ref === base && item.head.repo?.full_name === repository && item.head.ref.startsWith("release-please--"));
  assert(scoped.length === 1 && scoped[0].number === number, "Ambiguous scoped release PR inventory");
  assert(pr.base.ref === base && pr.base.repo?.full_name === repository && pr.head.repo?.full_name === repository &&
    pr.head.label === `${repository.split("/")[0]}:${branch}` && /^[0-9a-f]{40}$/.test(pr.head.sha ?? ""), "Release PR scope mismatch");
  assert(Array.isArray(pr.labels) && pr.labels.every((label) => typeof label?.name === "string"), "Missing PR labels");
  const labels = pr.labels.map((label) => label.name);
  assert(labels.includes("autorelease: pending") && !labels.some((label) => ["autorelease: snapshot", "autorelease: snooze", "autorelease: tagged"].includes(label)),
    "Release PR must have the default pending management label only");
  assert(Array.isArray(authorizedLabels) && authorizedLabels.every((label) => typeof label === "string"), "Missing authorized labels");
  const selection = (items) => items.filter((label) => label.startsWith("release:")).sort();
  const expected = selection(authorizedLabels);
  assert(expected.length > 0 && JSON.stringify(selection(labels)) === JSON.stringify(expected), "Release labels changed after authorization");
  assertRecognizableBody(pr.body);
  return pr.number;
}

function main() {
  const [number, inventory, labels] = process.argv.slice(2);
  const readJson = (path) => {
    assert(lstatSync(path).isFile(), "Dispatch requires regular JSON files");
    return JSON.parse(readFileSync(path, "utf8"));
  };
  validateDispatchTarget({
    config: readJson(".release-please-config.json"),
    manifest: readJson(".release-please-manifest.json"),
    pkg: readJson("package.json"),
    prs: readJson(inventory),
    repository: process.env.GITHUB_REPOSITORY,
    base: process.env.DEFAULT_BRANCH,
    number: Number(number),
    authorizedLabels: readJson(labels),
  });
}

if (process.argv[1] !== undefined && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  try { main(); } catch (error) {
    // Do not echo untrusted PR bodies or raw API/config errors to workflow logs.
    console.error(error instanceof DispatchError ? error.message : "Dispatch target binding failed");
    process.exitCode = 1;
  }
}

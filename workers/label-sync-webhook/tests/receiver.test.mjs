import { test } from "node:test";
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { handle } from "../src/index.mjs";

const env = {
  GITHUB_WEBHOOK_SECRET: "test-secret",
  GITHUB_DISPATCH_TOKEN: "test-token",
  GITHUB_INSTALLATION_ID: "42",
};
const repo = (id, full_name = "yohi/test") => ({ id, full_name });
const created = { action: "created", installation: { id: 42 }, repository: repo(123) };
const request = (event, payload, signature, url = "https://worker.test/github/webhook") => {
  const body = typeof payload === "string" ? payload : JSON.stringify(payload);
  return new Request(url, {
    method: "POST",
    headers: {
      "X-GitHub-Event": event,
      "X-Hub-Signature-256": signature ?? "sha256=" + createHmac("sha256", env.GITHUB_WEBHOOK_SECRET).update(body).digest("hex"),
    },
    body,
  });
};
const setup = (status = 204) => {
  const calls = [];
  return { calls, send: async (url, options) => {
    calls.push({ url, options });
    return { status };
  } };
};

test("signed created event dispatches only its repository ID", async () => {
  const { calls, send } = setup();
  assert.equal((await handle(request("repository", created), env, send)).status, 202);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "https://api.github.com/repos/yohi/.github/actions/workflows/sync-labels.yml/dispatches");
  assert.deepEqual(JSON.parse(calls[0].options.body), {
    ref: "master", inputs: { dry_run: false, repository_ids: "123" },
  });
  assert.equal(calls[0].options.headers.Authorization, "Bearer test-token");
  assert.equal(calls[0].options.redirect, "error");
});

test("installation added uses only unique IDs", async () => {
  const { calls, send } = setup(200);
  const payload = { action: "added", installation: { id: 42 }, repositories_added: [repo(1), repo(2), repo(1)] };
  assert.equal((await handle(request("installation_repositories", payload), env, send)).status, 202);
  assert.equal(JSON.parse(calls[0].options.body).inputs.repository_ids, "1,2");
});

test("invalid signature, installation, owner and repository ID do not dispatch", async () => {
  const { calls, send } = setup();
  const wrongSignature = "sha256=" + "a".repeat(64);
  assert.equal((await handle(request("repository", created, wrongSignature), env, send)).status, 401);
  assert.equal((await handle(request("repository", { ...created, installation: { id: 43 } }), env, send)).status, 403);
  assert.equal((await handle(request("repository", { ...created, repository: repo(123, "other/test") }), env, send)).status, 400);
  assert.equal((await handle(request("repository", { ...created, repository: repo("123") }), env, send)).status, 400);
  assert.equal(calls.length, 0);
});

test("ping and unrelated events do not dispatch", async () => {
  const { calls, send } = setup();
  for (const [event, payload] of [
    ["ping", {}], ["push", {}], ["repository", { ...created, action: "deleted" }],
    ["installation_repositories", { action: "removed" }],
    ["installation_repositories", { action: "added", installation: { id: 42 }, repositories_added: [] }],
  ]) {
    assert.equal((await handle(request(event, payload), env, send)).status, 200);
  }
  assert.equal(calls.length, 0);
});

test("invalid JSON, oversized input, missing config and invalid route fail without dispatch", async () => {
  const { calls, send } = setup();
  assert.equal((await handle(request("repository", "{"), env, send)).status, 400);
  assert.equal((await handle(request("repository", "x".repeat(1024 * 1024 + 1)), env, send)).status, 413);
  assert.equal((await handle(request("repository", created), { ...env, GITHUB_DISPATCH_TOKEN: "" }, send)).status, 503);
  assert.equal((await handle(request("repository", created, undefined, "https://worker.test/"), env, send)).status, 404);
  assert.equal((await handle(new Request("https://worker.test/github/webhook"), env, send)).status, 405);
  assert.equal(calls.length, 0);
});

test("dispatch failures are surfaced, not acknowledged as success", async () => {
  const { send } = setup(403);
  assert.equal((await handle(request("repository", created), env, send)).status, 502);
  assert.equal((await handle(request("repository", created), env, async () => { throw new Error("network"); })).status, 502);
});

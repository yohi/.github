const OWNER = "yohi";
const DISPATCH_URL = "https://api.github.com/repos/yohi/.github/actions/workflows/sync-labels.yml/dispatches";
const MAX_BODY_BYTES = 1024 * 1024;

function reply(status, message) {
  return new Response(message, {
    status,
    headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" },
  });
}

async function readBody(request) {
  if (Number(request.headers.get("content-length")) > MAX_BODY_BYTES) return null;
  if (!request.body) return new Uint8Array();
  const reader = request.body.getReader();
  const chunks = [];
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > MAX_BODY_BYTES) {
        await reader.cancel();
        return null;
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const body = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    body.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return body;
}

async function signatureValid(secret, header, body) {
  if (!/^sha256=[0-9a-f]{64}$/.test(header ?? "")) return false;
  const key = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" }, false, ["verify"],
  );
  const signature = Uint8Array.from(header.slice(7).match(/../g), (hex) => parseInt(hex, 16));
  return crypto.subtle.verify("HMAC", key, signature, body);
}

function repositoryIds(event, payload) {
  let repos;
  if (event === "repository" && payload.action === "created") {
    repos = [payload.repository];
  } else if (event === "installation_repositories" && payload.action === "added") {
    if (!Array.isArray(payload.repositories_added)) throw new Error("invalid repositories_added");
    repos = payload.repositories_added;
  } else {
    return [];
  }
  const ids = new Set();
  for (const repo of repos) {
    if (!repo || typeof repo.full_name !== "string" ||
        !/^yohi\/[A-Za-z0-9_.-]+$/i.test(repo.full_name) ||
        !Number.isSafeInteger(repo.id) || repo.id <= 0) {
      throw new Error("invalid repository");
    }
    if (repo.full_name.split("/")[0].toLowerCase() !== OWNER) throw new Error("invalid owner");
    ids.add(repo.id);
  }
  return [...ids];
}

export async function handle(request, env, send = fetch) {
  if (new URL(request.url).pathname !== "/github/webhook") return reply(404, "Not found");
  if (request.method !== "POST") return reply(405, "Method not allowed");
  if (!env.GITHUB_WEBHOOK_SECRET) return reply(503, "Receiver not configured");
  let body;
  try {
    body = await readBody(request);
  } catch {
    return reply(400, "Invalid body");
  }
  if (body === null) return reply(413, "Payload too large");
  if (!await signatureValid(env.GITHUB_WEBHOOK_SECRET, request.headers.get("X-Hub-Signature-256"), body)) {
    return reply(401, "Invalid signature");
  }

  const event = request.headers.get("X-GitHub-Event");
  if (event === "ping") return reply(200, "pong");
  if (event !== "repository" && event !== "installation_repositories") return reply(200, "Ignored");

  let payload;
  try {
    payload = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(body));
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) throw new Error();
  } catch {
    return reply(400, "Invalid payload");
  }
  if ((event === "repository" && payload.action !== "created") ||
      (event === "installation_repositories" && payload.action !== "added")) {
    return reply(200, "Ignored");
  }
  if (!env.GITHUB_DISPATCH_TOKEN || !/^[1-9][0-9]*$/.test(env.GITHUB_INSTALLATION_ID ?? "")) {
    return reply(503, "Receiver not configured");
  }
  if (!Number.isSafeInteger(payload.installation?.id) ||
      String(payload.installation.id) !== env.GITHUB_INSTALLATION_ID) {
    return reply(403, "Unexpected installation");
  }

  let ids;
  try {
    ids = repositoryIds(event, payload);
  } catch {
    return reply(400, "Invalid repository payload");
  }
  if (!ids.length) return reply(200, "Ignored");
  const repository_ids = ids.join(",");
  if (repository_ids.length > 60000) return reply(413, "Too many repositories");

  try {
    const result = await send(DISPATCH_URL, {
      method: "POST",
      redirect: "error",
      signal: AbortSignal.timeout(7000),
      headers: {
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + env.GITHUB_DISPATCH_TOKEN,
        "Content-Type": "application/json",
        "User-Agent": "yohi-label-sync-webhook",
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify({ ref: "master", inputs: { dry_run: false, repository_ids } }),
    });
    if (result.status !== 200 && result.status !== 204) {
      console.error("Workflow dispatch failed: HTTP", result.status);
      return reply(502, "Workflow dispatch failed");
    }
    return reply(202, "Workflow dispatch accepted");
  } catch {
    console.error("Workflow dispatch failed: network or timeout");
    return reply(502, "Workflow dispatch failed");
  }
}

export default {
  fetch(request, env) {
    return handle(request, env);
  },
};

import { randomBytes } from "node:crypto";
import { validateDirectorySnapshot, validateManifest } from "./contract.mjs";
import { CONTRACT_VERSION, signHeaders } from "./signing.mjs";

export async function runPluginContractCheck({
  url,
  pluginId,
  sharedSecret,
  username,
  password,
  badPassword,
  domainIds = [],
  fetchImpl = globalThis.fetch,
}) {
  const baseUrl = String(url || "").replace(/\/+$/, "");
  if (!baseUrl) throw new Error("--url is required");
  if (!pluginId) throw new Error("--plugin-id is required");
  if (!sharedSecret) throw new Error("--secret is required");

  const checks = [];
  const pass = (name, detail = "") => checks.push({ name, ok: true, detail });
  const fail = (name, detail) => checks.push({ name, ok: false, detail });

  // 1. /health
  try {
    const res = await fetchImpl(`${baseUrl}/health`);
    if (res.status === 200) pass("health", "GET /health -> 200");
    else fail("health", `Expected 200, got ${res.status}`);
  } catch (e) {
    fail("health", `Request failed: ${e.message}`);
    return { ok: false, checks };
  }

  // 2. Unsigned /v1/manifest MUST return 401
  const unsigned = await fetchImpl(`${baseUrl}/v1/manifest`);
  if (unsigned.status === 401) pass("manifest.unsigned_rejected", "Unsigned GET /v1/manifest -> 401");
  else fail("manifest.unsigned_rejected", `Expected 401, got ${unsigned.status}`);

  // 3. Tampered signature MUST return 401
  const badSigHeaders = signHeaders({
    pluginId,
    sharedSecret: `${sharedSecret}-wrong`,
    method: "GET",
    pathAndQuery: "/v1/manifest",
  });
  const tampered = await fetchImpl(`${baseUrl}/v1/manifest`, { headers: badSigHeaders });
  if (tampered.status === 401) pass("manifest.tampered_rejected", "Tampered signature -> 401");
  else fail("manifest.tampered_rejected", `Expected 401, got ${tampered.status}`);

  // 4. Stale timestamp (>300s) MUST return 401
  const staleHeaders = signHeaders({
    pluginId,
    sharedSecret,
    method: "GET",
    pathAndQuery: "/v1/manifest",
    nowEpochSeconds: Math.floor(Date.now() / 1000) - 600,
  });
  const stale = await fetchImpl(`${baseUrl}/v1/manifest`, { headers: staleHeaders });
  if (stale.status === 401) pass("manifest.stale_rejected", "Stale timestamp (-600s) -> 401");
  else fail("manifest.stale_rejected", `Expected 401, got ${stale.status}`);

  // 5. Valid signed /v1/manifest + replay rejection
  const fixedNonce = randomBytes(16).toString("hex");
  const validManifestHeaders = signHeaders({
    pluginId,
    sharedSecret,
    method: "GET",
    pathAndQuery: "/v1/manifest",
    nonce: fixedNonce,
  });
  const manifestRes = await fetchImpl(`${baseUrl}/v1/manifest`, { headers: validManifestHeaders });
  let manifest = null;
  if (manifestRes.status !== 200) {
    fail("manifest.signed_valid", `Expected 200, got ${manifestRes.status}`);
  } else {
    try {
      manifest = await manifestRes.json();
      validateManifest(manifest, pluginId);
      pass("manifest.signed_valid", `Valid v1 manifest (capabilities=${manifest.capabilities.join(",")})`);
    } catch (e) {
      fail("manifest.signed_valid", e.message);
    }
  }

  const replay = await fetchImpl(`${baseUrl}/v1/manifest`, { headers: validManifestHeaders });
  if (replay.status === 401) pass("manifest.replay_rejected", "Replayed nonce -> 401");
  else fail("manifest.replay_rejected", `Expected 401 on replayed nonce, got ${replay.status}`);

  // 6. Optional password auth checks
  if (manifest?.capabilities?.includes("password") && username && password) {
    const bodyBytes = Buffer.from(
      JSON.stringify({
        contractVersion: CONTRACT_VERSION,
        requestId: "check-pwd-valid",
        username,
        password,
        clientContext: { locale: "zh-CN" },
      }),
      "utf8"
    );
    const headers = {
      "Content-Type": "application/json",
      ...signHeaders({ pluginId, sharedSecret, method: "POST", pathAndQuery: "/v1/auth/password", rawBody: bodyBytes }),
    };
    const res = await fetchImpl(`${baseUrl}/v1/auth/password`, { method: "POST", headers, body: bodyBytes });
    const data = await res.json().catch(() => ({}));
    if (res.status === 200 && data.contractVersion === "v1" && data.authenticated === true && data.identity?.loginCode) {
      pass("password.valid_credentials", `Authenticated loginCode=${data.identity.loginCode}`);
    } else {
      fail("password.valid_credentials", `HTTP ${res.status}: ${JSON.stringify(data)}`);
    }
  }

  if (manifest?.capabilities?.includes("password") && username && badPassword) {
    const bodyBytes = Buffer.from(
      JSON.stringify({
        contractVersion: CONTRACT_VERSION,
        requestId: "check-pwd-invalid",
        username,
        password: badPassword,
        clientContext: { locale: "zh-CN" },
      }),
      "utf8"
    );
    const headers = {
      "Content-Type": "application/json",
      ...signHeaders({ pluginId, sharedSecret, method: "POST", pathAndQuery: "/v1/auth/password", rawBody: bodyBytes }),
    };
    const res = await fetchImpl(`${baseUrl}/v1/auth/password`, { method: "POST", headers, body: bodyBytes });
    const data = await res.json().catch(() => ({}));
    if (res.status === 200 && data.contractVersion === "v1" && data.authenticated === false) {
      pass("password.invalid_credentials", `Rejected bad password cleanly with HTTP 200 authenticated=false`);
    } else {
      fail("password.invalid_credentials", `Expected HTTP 200 authenticated=false, got HTTP ${res.status}: ${JSON.stringify(data)}`);
    }
  }

  // 7. Optional directory snapshot check
  if (manifest?.capabilities?.includes("directory") && domainIds.length > 0) {
    const bodyBytes = Buffer.from(
      JSON.stringify({
        contractVersion: CONTRACT_VERSION,
        requestId: "check-dir-snapshot",
        targetDomainIds: domainIds,
      }),
      "utf8"
    );
    const headers = {
      "Content-Type": "application/json",
      ...signHeaders({
        pluginId,
        sharedSecret,
        method: "POST",
        pathAndQuery: "/v1/directory/snapshot",
        rawBody: bodyBytes,
      }),
    };
    const res = await fetchImpl(`${baseUrl}/v1/directory/snapshot`, { method: "POST", headers, body: bodyBytes });
    if (res.status !== 200) {
      fail("directory.snapshot", `Expected 200, got ${res.status}: ${await res.text()}`);
    } else {
      try {
        const snapshot = await res.json();
        validateDirectorySnapshot(snapshot, domainIds);
        const totalMembers = snapshot.domains.reduce((sum, d) => sum + (d.members?.length ?? 0), 0);
        pass("directory.snapshot", `Valid snapshot (${snapshot.domains.length} domains, ${totalMembers} members)`);
      } catch (e) {
        fail("directory.snapshot", e.message);
      }
    }
  }

  return { ok: checks.every((c) => c.ok), checks, manifest };
}

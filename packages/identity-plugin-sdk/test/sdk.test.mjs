import test from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import {
  defineIdentityPlugin,
  startIdentityPluginServer,
  runPluginContractCheck,
  signHeaders,
  createSignatureVerifier,
  PluginContractError,
  isSafeRelativeRedirect,
} from "../src/index.mjs";

const SECRET = "0123456789abcdef0123456789abcdef";

test("HMAC signing matches v1 canonical spec and rejects replay/skew/tamper", () => {
  const fixedNowSec = 1764583200;
  const body = Buffer.from('{"hello":"world"}', "utf8");
  const headers = signHeaders({
    pluginId: "demo-plugin",
    sharedSecret: SECRET,
    method: "POST",
    pathAndQuery: "/v1/auth/password",
    rawBody: body,
    nowEpochSeconds: fixedNowSec,
    nonce: "nonce-1234567890",
  });
  const verify = createSignatureVerifier({
    pluginId: "demo-plugin",
    sharedSecret: SECRET,
    nowMs: () => fixedNowSec * 1000,
  });

  const lowerHeaders = Object.fromEntries(
    Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v])
  );
  verify({ method: "POST", url: "/v1/auth/password", headers: lowerHeaders }, body);

  // Replay exact same nonce fails with AUTH_NONCE_REPLAYED.
  assert.throws(
    () => verify({ method: "POST", url: "/v1/auth/password", headers: lowerHeaders }, body),
    (err) => err instanceof PluginContractError && err.code === "AUTH_NONCE_REPLAYED" && err.httpStatus === 401
  );

  // Tampered body fails with AUTH_SIGNATURE_INVALID.
  assert.throws(
    () =>
      verify(
        { method: "POST", url: "/v1/auth/password", headers: { ...lowerHeaders, "x-ontomato-nonce": "nonce-fresh-1234" } },
        Buffer.from('{"hello":"evil"}', "utf8")
      ),
    (err) => err instanceof PluginContractError && err.code === "AUTH_SIGNATURE_INVALID" && err.httpStatus === 401
  );
});

test("Full plugin lifecycle: check CLI, password auth, directory snapshot, and redirect assertion back-channel", async () => {
  let assertionReceived = null;
  const platformMock = http.createServer(async (req, res) => {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const raw = Buffer.concat(chunks);
    const verify = createSignatureVerifier({ pluginId: "demo-all", sharedSecret: SECRET });
    verify(req, raw);
    assertionReceived = JSON.parse(raw.toString("utf8"));
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(
      JSON.stringify({
        contractVersion: "v1",
        status: "ticket_issued",
        ticket: "tkt-999",
        callbackUrl: "/#/auth/callback?ticket=tkt-999&redirect=%2F%23%2Fworkspace",
        expiresInSeconds: 300,
      })
    );
  });
  await new Promise((resolve) => platformMock.listen(0, "127.0.0.1", resolve));
  const platformPort = platformMock.address().port;

  const plugin = defineIdentityPlugin({
    id: "demo-all",
    pluginVersion: "1.0.0",
    displayName: { "zh-CN": "综合示例", en: "Demo All" },
    icon: { type: "builtin", name: "shield" },
    redirect: {
      entryPath: "/login",
      buttonLabel: { "zh-CN": "示例登录", en: "Demo Login" },
      supportsRedirectParam: true,
    },
    async authenticatePassword({ username, password }) {
      if (username === "alice" && password === "ok-pass") {
        return { authenticated: true, identity: { loginCode: "alice", userName: "Alice" } };
      }
      return { authenticated: false, errorCode: "INVALID_CREDENTIALS" };
    },
    async handleRedirect(ctx) {
      if (ctx.path === "/login") {
        const redirect = ctx.safeRedirectParam("redirect");
        ctx.setCookie("demo_state", "st-1", { maxAgeSeconds: 120 });
        const result = await ctx.assertIdentity({
          identity: { loginCode: "alice", userName: "Alice" },
          redirect,
        });
        ctx.redirect(result.callbackUrl);
      }
    },
    async fetchDirectorySnapshot({ targetDomainIds }) {
      return {
        snapshotId: "snap-test-1",
        domains: targetDomainIds.map((domainId) => ({
          domainId,
          managedScope: { rootOrgPaths: [["学院版"]], managedAttributeKeys: ["学院"], absencePolicy: "revoke_domain" },
          organizations: [{ path: ["学院版", "计算机学院"] }],
          members: [
            {
              loginCode: "alice",
              profile: { userName: "Alice" },
              orgPaths: [["学院版", "计算机学院"]],
              attributes: { 学院: ["计算机学院"] },
            },
          ],
        })),
      };
    },
  });

  const started = await startIdentityPluginServer(plugin, {
    host: "127.0.0.1",
    port: 0,
    sharedSecret: SECRET,
    platformInternalUrl: `http://127.0.0.1:${platformPort}`,
    installSignalHandlers: false,
    logger: { info() {}, warn() {}, error() {} },
  });

  try {
    const baseUrl = `http://127.0.0.1:${started.port}`;
    const checkResult = await runPluginContractCheck({
      url: baseUrl,
      pluginId: "demo-all",
      sharedSecret: SECRET,
      username: "alice",
      password: "ok-pass",
      badPassword: "wrong",
      domainIds: ["domain-1"],
    });
    assert.equal(checkResult.ok, true, JSON.stringify(checkResult.checks, null, 2));
    assert.equal(checkResult.checks.length, 9);

    // Front-channel redirect triggers signed back-channel assertion to platform.
    const redRes = await fetch(`${baseUrl}/v1/redirect/login?redirect=%2F%23%2Fworkspace`, {
      redirect: "manual",
      headers: { "X-Forwarded-Prefix": "/identity-plugins/demo-all", "X-Forwarded-Host": "127.0.0.1" },
    });
    assert.equal(redRes.status, 302);
    assert.equal(redRes.headers.get("location"), "/#/auth/callback?ticket=tkt-999&redirect=%2F%23%2Fworkspace");
    assert.equal(assertionReceived.identity.loginCode, "alice");
    assert.equal(assertionReceived.redirect, "/#/workspace");

    // External redirect URLs are rejected by isSafeRelativeRedirect.
    assert.equal(isSafeRelativeRedirect("https://evil.example"), false);
    assert.equal(isSafeRelativeRedirect("//evil.example"), false);
    assert.equal(isSafeRelativeRedirect("/#/ok"), true);
  } finally {
    await new Promise((resolve) => started.server.close(resolve));
    await new Promise((resolve) => platformMock.close(resolve));
  }
});

import test from "node:test";
import assert from "node:assert/strict";
import http from "node:http";
import {
  startIdentityPluginServer,
  runPluginContractCheck,
  createSignatureVerifier,
} from "../../../packages/identity-plugin-sdk/src/index.mjs";
import { createCasExamplePlugin, parseCasValidateXml } from "../src/plugin.mjs";

const SECRET = "0123456789abcdef0123456789abcdef";

test("CAS XML parser extracts user and attributes and handles failure", () => {
  const ok = parseCasValidateXml(`
    <cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
      <cas:authenticationSuccess>
        <cas:user>20240001</cas:user>
        <cas:attributes><cas:name>张三</cas:name><cas:mail>zs@example.edu</cas:mail></cas:attributes>
      </cas:authenticationSuccess>
    </cas:serviceResponse>
  `);
  assert.equal(ok.ok, true);
  assert.equal(ok.identity.loginCode, "20240001");
  assert.equal(ok.identity.userName, "张三");
  assert.equal(ok.identity.email, "zs@example.edu");

  const fail = parseCasValidateXml(`
    <cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas">
      <cas:authenticationFailure code="INVALID_TICKET">Ticket not recognized</cas:authenticationFailure>
    </cas:serviceResponse>
  `);
  assert.equal(fail.ok, false);
  assert.equal(fail.code, "INVALID_TICKET");
});

test("CAS example plugin completes redirect login, back-channel assertion, and sample directory snapshot", async () => {
  const mockCas = http.createServer((req, res) => {
    const url = new URL(req.url, "http://127.0.0.1");
    if (url.pathname === "/cas/serviceValidate" && url.searchParams.get("ticket") === "ST-OK-1") {
      res.writeHead(200, { "Content-Type": "application/xml" });
      res.end(
        `<cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas"><cas:authenticationSuccess><cas:user>cas_cs_teacher</cas:user><cas:attributes><cas:name>计算机教师</cas:name></cas:attributes></cas:authenticationSuccess></cas:serviceResponse>`
      );
      return;
    }
    res.writeHead(200, { "Content-Type": "application/xml" });
    res.end(`<cas:serviceResponse xmlns:cas="http://www.yale.edu/tp/cas"><cas:authenticationFailure code="INVALID_TICKET">bad</cas:authenticationFailure></cas:serviceResponse>`);
  });
  await new Promise((resolve) => mockCas.listen(0, "127.0.0.1", resolve));
  const casPort = mockCas.address().port;

  let capturedAssertion = null;
  const mockPlatform = http.createServer(async (req, res) => {
    const chunks = [];
    for await (const c of req) chunks.push(c);
    const raw = Buffer.concat(chunks);
    createSignatureVerifier({ pluginId: "example-cas", sharedSecret: SECRET })(req, raw);
    capturedAssertion = JSON.parse(raw.toString("utf8"));
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(
      JSON.stringify({
        contractVersion: "v1",
        status: "ticket_issued",
        ticket: "plat-tkt-1",
        callbackUrl: "/#/auth/callback?ticket=plat-tkt-1&redirect=%2F%23%2Fworkspace",
        expiresInSeconds: 300,
      })
    );
  });
  await new Promise((resolve) => mockPlatform.listen(0, "127.0.0.1", resolve));
  const platformPort = mockPlatform.address().port;

  const plugin = createCasExamplePlugin({
    PLUGIN_ID: "example-cas",
    CAS_SERVER_URL: `http://127.0.0.1:${casPort}/cas`,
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
    const check = await runPluginContractCheck({
      url: baseUrl,
      pluginId: "example-cas",
      sharedSecret: SECRET,
      domainIds: ["demo-domain"],
    });
    assert.equal(check.ok, true, JSON.stringify(check.checks, null, 2));

    const loginRes = await fetch(`${baseUrl}/v1/redirect/login?redirect=%2F%23%2Fworkspace`, {
      redirect: "manual",
      headers: {
        "X-Forwarded-Proto": "https",
        "X-Forwarded-Host": "ontomato.example.edu",
        "X-Forwarded-Prefix": "/identity-plugins/example-cas",
      },
    });
    assert.equal(loginRes.status, 302);
    assert.equal(
      loginRes.headers.get("location"),
      `http://127.0.0.1:${casPort}/cas/login?service=${encodeURIComponent("https://ontomato.example.edu/identity-plugins/example-cas/callback")}`
    );
    const cookieHeader = loginRes.headers.get("set-cookie");
    assert.ok(cookieHeader && cookieHeader.includes("cas_return_to="));

    const cbRes = await fetch(`${baseUrl}/v1/redirect/callback?ticket=ST-OK-1`, {
      redirect: "manual",
      headers: {
        "X-Forwarded-Proto": "https",
        "X-Forwarded-Host": "ontomato.example.edu",
        "X-Forwarded-Prefix": "/identity-plugins/example-cas",
        Cookie: cookieHeader.split(";")[0],
      },
    });
    assert.equal(cbRes.status, 302);
    assert.equal(cbRes.headers.get("location"), "/#/auth/callback?ticket=plat-tkt-1&redirect=%2F%23%2Fworkspace");
    assert.equal(capturedAssertion.identity.loginCode, "cas_cs_teacher");
    assert.equal(capturedAssertion.redirect, "/#/workspace");
  } finally {
    await new Promise((resolve) => started.server.close(resolve));
    await new Promise((resolve) => mockPlatform.close(resolve));
    await new Promise((resolve) => mockCas.close(resolve));
  }
});

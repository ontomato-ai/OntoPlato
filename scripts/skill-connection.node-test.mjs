import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import crypto from "node:crypto";
import { createServer } from "node:http";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

import {
  authenticateWithSso,
  encryptRsaPkcs1,
  inferDefaultLanguage,
  isPlatformCallbackMode,
  loadApplicationYml,
  parseApplicationYml,
  resolveConnection,
  resolveExternalUrls,
  toPublicKeyPem,
} from "../packages/skill-scripts/src/shared/connection.mjs";
import {
  analystCommand,
  ontologyQueryCommand,
  sendAgentCommand,
  resolveConnection as reexportedResolveConnection,
  isPlatformCallbackMode as reexportedIsPlatformCallbackMode,
} from "../packages/skill-scripts/src/shared/client.mjs";
import { generationCommand } from "../packages/skill-scripts/src/shared/generation.mjs";
import { Client as DomainConfigClient } from "../packages/skill-scripts/src/entries/domain-config.mjs";

const exec = promisify(execFile);
const ONTOMATO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const SRC_ROOT = path.join(ONTOMATO_ROOT, "packages/skill-scripts/src");

async function withTempDir(prefix, fn) {
  const dir = await mkdtemp(path.join(os.tmpdir(), prefix));
  try {
    return await fn(dir);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

async function withServer(handler, fn) {
  const requests = [];
  const server = createServer(async (req, res) => {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    let body;
    if (raw) {
      try {
        body = JSON.parse(raw);
      } catch {
        body = raw;
      }
    }
    const request = { method: req.method, url: req.url, headers: req.headers, body };
    requests.push(request);
    await handler(request, res);
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    return await fn({ base, requests });
  } finally {
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  }
}

function jsonReply(res, status, value) {
  res.writeHead(status, { "content-type": "application/json" });
  res.end(typeof value === "string" ? value : JSON.stringify(value));
}

test("parseApplicationYml and loadApplicationYml prefer cwd > skillDir > skillsRoot and strip quotes", async () => {
  const parsed = parseApplicationYml("# comment\nenvUrl: \"http://example.com\"\nuser: 'alice'\n");
  assert.deepEqual(parsed, { envUrl: "http://example.com", user: "alice" });
  assert.throws(() => parseApplicationYml("invalid-line"), /key: value/);

  await withTempDir("skill-conn-yml-", async (dir) => {
    const cwdDir = path.join(dir, "cwd");
    const skillsRoot = path.join(dir, "skills");
    const skillDir = path.join(skillsRoot, "ontoplato-query");
    await mkdir(cwdDir, { recursive: true });
    await mkdir(skillDir, { recursive: true });
    await writeFile(path.join(skillsRoot, "application.yml"), "envUrl: http://root.invalid\napiKey: root-key\n");
    assert.deepEqual(loadApplicationYml({ cwd: cwdDir, skillDir }), {
      envUrl: "http://root.invalid",
      apiKey: "root-key",
    });
    await writeFile(path.join(skillDir, "application.yml"), "envUrl: http://skill.invalid\ntk: skill-tk\n");
    assert.deepEqual(loadApplicationYml({ cwd: cwdDir, skillDir }), {
      envUrl: "http://skill.invalid",
      tk: "skill-tk",
    });
    await writeFile(path.join(cwdDir, "application.yml"), "envUrl: http://cwd.invalid\ntk: cwd-tk\n");
    assert.deepEqual(loadApplicationYml({ cwd: cwdDir, skillDir }), {
      envUrl: "http://cwd.invalid",
      tk: "cwd-tk",
    });
  });
});

test("authenticateWithSso encrypts with RSA PKCS#1 v1.5, retries AUTH_KEY_EXPIRED, and supports domain selection", async () => {
  const { publicKey, privateKey } = crypto.generateKeyPairSync("rsa", {
    modulusLength: 1024,
    publicKeyEncoding: { type: "spki", format: "pem" },
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
  });
  const rawBody = publicKey
    .replace(/-----BEGIN PUBLIC KEY-----/u, "")
    .replace(/-----END PUBLIC KEY-----/u, "")
    .trim();
  assert.ok(toPublicKeyPem(rawBody).includes("BEGIN PUBLIC KEY"));
  const cipher = encryptRsaPkcs1("secret-pass", toPublicKeyPem(rawBody));
  const plain = crypto
    .privateDecrypt({ key: privateKey, padding: crypto.constants.RSA_PKCS1_PADDING }, Buffer.from(cipher, "base64"))
    .toString("utf8");
  assert.equal(plain, "secret-pass");

  let loginCalls = 0;
  await withServer((req, res) => {
    if (req.url === "/api/data-query/sso/publicKey?purpose=login") {
      jsonReply(res, 200, { success: true, data: { publicKey: rawBody } });
      return;
    }
    if (req.url === "/api/data-query/sso/doLogin") {
      loginCalls += 1;
      const decryptedUser = crypto
        .privateDecrypt({ key: privateKey, padding: crypto.constants.RSA_PKCS1_PADDING }, Buffer.from(req.body.loginCode, "base64"))
        .toString("utf8");
      const decryptedPass = crypto
        .privateDecrypt({ key: privateKey, padding: crypto.constants.RSA_PKCS1_PADDING }, Buffer.from(req.body.password, "base64"))
        .toString("utf8");
      assert.equal(decryptedUser, "alice");
      assert.equal(decryptedPass, "s3cr3t");
      if (loginCalls === 1) {
        jsonReply(res, 200, { success: false, data: "AUTH_KEY_EXPIRED", message: "expired" });
        return;
      }
      if (!req.body.domainId) {
        jsonReply(res, 200, { success: true, data: { requiresDomainSelection: true, domains: [{ id: "d1" }] } });
        return;
      }
      jsonReply(res, 200, { success: true, data: { tk: "sso-token-123" } });
      return;
    }
    jsonReply(res, 404, { success: false });
  }, async ({ base }) => {
    const res = await authenticateWithSso({
      envUrl: base,
      user: "alice",
      password: "s3cr3t",
      domainId: "d1",
    });
    assert.deepEqual(res, { tk: "sso-token-123" });
    assert.equal(loginCalls, 2);

    const domains = await authenticateWithSso(
      { envUrl: base, user: "alice", password: "s3cr3t" },
      { allowDomainSelection: true },
    );
    assert.deepEqual(domains, { requiresDomainSelection: true, domains: [{ id: "d1" }] });

    await assert.rejects(
      authenticateWithSso({ envUrl: base, user: "alice", password: "s3cr3t" }),
      /Set domainId in application\.yml/,
    );
  });
});

test("resolveConnection follows strict priority: callback > external env (API_KEY > TK) > application.yml", async () => {
  await withTempDir("skill-conn-prio-", async (dir) => {
    await writeFile(
      path.join(dir, "application.yml"),
      "envUrl: http://file.invalid\napiKey: file-api-key\ntk: file-tk\npraxisUrl: http://file-praxis.invalid\n",
    );

    // 1. Callback mode ignores external credentials and application.yml.
    const cbOntology = await resolveConnection("ontology", {
      cwd: dir,
      env: {
        ONTOMATO_ONTOLOGY_URL: "http://cb.invalid/ontology",
        ONTOMATO_EXECUTION_CALLBACK: "cb-secret",
        ONTOMATO_RUN_ID: "run-1",
        ONTOMATO_SESSION_ID: "sess-1",
        ONTOMATO_API_KEY: "should-ignore-key",
        ONTOMATO_TK: "should-ignore-tk",
      },
    });
    assert.equal(cbOntology.mode, "callback");
    assert.equal(cbOntology.baseUrl, "http://cb.invalid/ontology");
    assert.equal(cbOntology.headers["X-Ontomato-Callback-Credential"], "cb-secret");
    assert.equal(cbOntology.headers["X-Ontomato-Run-Id"], "run-1");
    assert.equal(cbOntology.headers["X-Ontomato-Session-Id"], "sess-1");
    assert.equal(cbOntology.headers["X-API-Key"], undefined);
    assert.equal(cbOntology.headers.tk, undefined);

    // 1b. Agent callback mode uses ONTOMATO_AGENT_CALLBACK and omits run/session headers.
    const cbAgent = await resolveConnection("agent", {
      cwd: dir,
      env: {
        ONTOMATO_AGENT_COMMAND_URL: "http://cb.invalid/commands",
        ONTOMATO_AGENT_CALLBACK: "agent-secret",
        ONTOMATO_EXECUTION_CALLBACK: "other-secret",
        ONTOMATO_RUN_ID: "run-1",
        ONTOMATO_SESSION_ID: "sess-1",
        ONTOMATO_TK: "should-ignore-tk",
      },
    });
    assert.equal(cbAgent.mode, "callback");
    assert.equal(cbAgent.baseUrl, "http://cb.invalid/commands");
    assert.equal(cbAgent.headers["X-Ontomato-Callback-Credential"], "agent-secret");
    assert.equal(cbAgent.headers["X-Ontomato-Run-Id"], undefined);
    assert.equal(cbAgent.headers["X-Ontomato-Session-Id"], undefined);
    assert.equal(cbAgent.headers.tk, undefined);

    // 2. External env vars beat application.yml, and ONTOMATO_API_KEY beats ONTOMATO_TK.
    const extKey = await resolveConnection("ontology", {
      cwd: dir,
      env: {
        ONTOMATO_URL: "http://env.invalid",
        ONTOMATO_API_KEY: "env-key",
        ONTOMATO_TK: "env-tk",
      },
    });
    assert.equal(extKey.mode, "external");
    assert.equal(extKey.baseUrl, "http://env.invalid/api/data-query");
    assert.equal(extKey.headers["X-API-Key"], "env-key");
    assert.equal(extKey.headers.tk, undefined);

    // Env ONTOMATO_TK beats application.yml apiKey!
    const extTk = await resolveConnection("ontology", {
      cwd: dir,
      env: {
        ONTOMATO_URL: "http://env.invalid",
        ONTOMATO_TK: "env-tk",
      },
    });
    assert.equal(extTk.headers.tk, "env-tk");
    assert.equal(extTk.headers["X-API-Key"], undefined);

    // 3. Fallback to application.yml when env vars are absent.
    const fileConn = await resolveConnection("praxis", { cwd: dir, env: {} });
    assert.equal(fileConn.mode, "external");
    assert.equal(fileConn.baseUrl, "http://file-praxis.invalid");
    assert.equal(fileConn.headers["X-API-Key"], "file-api-key");

    // ONTOMATO_PRAXIS_URL overrides derived praxis URL.
    const praxisOverride = await resolveConnection("praxis", {
      cwd: dir,
      env: {
        ONTOMATO_URL: "http://env.invalid",
        ONTOMATO_PRAXIS_URL: "http://custom-praxis.invalid/api/praxis/",
        ONTOMATO_API_KEY: "env-key",
      },
    });
    assert.equal(praxisOverride.baseUrl, "http://custom-praxis.invalid/api/praxis");
  });
});

test("workbench channel distinguishes service root normal turn from callback path", async () => {
  const runId = "00000000-0000-4000-8000-000000000002";

  // Service root with user tk + panel callback credential -> external mode (no callback header).
  const normalTurn = await resolveConnection("workbench", {
    cwd: "",
    env: {
      ONTOMATO_WORKBENCH_URL: "http://127.0.0.1:3000",
      ONTOMATO_TK: "user-tk",
      ONTOMATO_EXECUTION_CALLBACK: "wbc1.panel-only",
      ONTOMATO_RUN_ID: runId,
    },
    defaultLanguage: null,
  });
  assert.equal(normalTurn.mode, "external");
  assert.equal(normalTurn.headers.tk, "user-tk");
  assert.equal(normalTurn.headers["X-Ontomato-Callback-Credential"], undefined);
  assert.equal(normalTurn.headers["X-Ontomato-Run-Id"], runId);
  assert.equal(normalTurn.headers["Accept-Language"], undefined);

  // Execution callback path ignores stale user tk/apiKey.
  const bgTurn = await resolveConnection("workbench", {
    cwd: "",
    env: {
      ONTOMATO_WORKBENCH_URL: `http://127.0.0.1:3000/api/assistant/executions/${runId}/workbench`,
      ONTOMATO_TK: "stale-tk",
      ONTOMATO_API_KEY: "stale-key",
      ONTOMATO_EXECUTION_CALLBACK: "cb-secret",
      ONTOMATO_RUN_ID: runId,
    },
  });
  assert.equal(bgTurn.mode, "callback");
  assert.equal(bgTurn.headers["X-Ontomato-Callback-Credential"], "cb-secret");
  assert.equal(bgTurn.headers["X-Ontomato-Run-Id"], runId);
  assert.equal(bgTurn.headers.tk, undefined);
  assert.equal(bgTurn.headers["X-API-Key"], undefined);

  // Business callback relay path also resolves as callback mode.
  assert.equal(
    isPlatformCallbackMode("workbench", {
      ONTOMATO_WORKBENCH_URL: "http://127.0.0.1:8080/v1/channel/hosts/h/domains/d/sessions/s/business/workbench",
      ONTOMATO_EXECUTION_CALLBACK: "relay-secret",
      ONTOMATO_TK: "relay-secret",
    }),
    true,
  );
});

test("platform-only channels reject outside callback mode with clear English errors", async () => {
  for (const [channel, expectedEnv] of [
    ["knowledge-submit", /ONTOMATO_KNOWLEDGE_SUBMIT_URL/],
    ["page-control", /ONTOMATO_PANEL_OPERATIONS_URL/],
    ["generation", /ONTOMATO_GENERATION_URL/],
    ["authoring", /ONTOMATO_AUTHORING_URL/],
  ]) {
    await assert.rejects(
      resolveConnection(channel, { cwd: "", env: { ONTOMATO_URL: "http://example.com", ONTOMATO_API_KEY: "k" } }),
      (error) => {
        assert.match(error.message, expectedEnv);
        assert.doesNotMatch(error.message, /\bOntomato\b/);
        return true;
      },
    );
  }
});

test("shared/client.mjs re-exports connection helpers and handles platform/external agent commands", async () => {
  assert.equal(reexportedResolveConnection, resolveConnection);
  assert.equal(reexportedIsPlatformCallbackMode, isPlatformCallbackMode);

  await withServer((req, res) => {
    if (req.url === "/commands") {
      jsonReply(res, 200, { taskId: "t-1", status: "starting" });
    } else if (req.url === "/ontology/query/overview") {
      jsonReply(res, 200, { description: "desc", classes: ["Order"] });
    } else if (req.url === "/action/queryList") {
      jsonReply(res, 200, { data: [{ id: "act-1", name: "Approve", status: "PUBLISHED", target: "Order" }] });
    } else {
      jsonReply(res, 404, { error: "Unexpected " + req.url });
    }
  }, async ({ base, requests }) => {
    const saved = {
      ONTOMATO_AGENT_COMMAND_URL: process.env.ONTOMATO_AGENT_COMMAND_URL,
      ONTOMATO_AGENT_CALLBACK: process.env.ONTOMATO_AGENT_CALLBACK,
      ONTOMATO_EXECUTION_CALLBACK: process.env.ONTOMATO_EXECUTION_CALLBACK,
      ONTOMATO_RUN_ID: process.env.ONTOMATO_RUN_ID,
    };
    process.env.ONTOMATO_AGENT_COMMAND_URL = `${base}/commands`;
    process.env.ONTOMATO_AGENT_CALLBACK = "agent-secret";
    process.env.ONTOMATO_EXECUTION_CALLBACK = "wrong-secret";
    process.env.ONTOMATO_RUN_ID = "run-should-omit";
    try {
      const res = await sendAgentCommand({ op: "list" }, { headers: { "X-Extra": "ignored" } });
      assert.equal(res.taskId, "t-1");
      assert.equal(requests[0].headers["x-ontomato-callback-credential"], "agent-secret");
      assert.equal(requests[0].headers["x-ontomato-run-id"], undefined);
      assert.equal(requests[0].headers["x-extra"], undefined);
    } finally {
      for (const [k, v] of Object.entries(saved)) {
        if (v === undefined) delete process.env[k];
        else process.env[k] = v;
      }
    }

    const printed = [];
    await ontologyQueryCommand({ ontologyUrl: base }, ["classes"], { tk: "ext-tk" }, (v) => printed.push(v));
    assert.deepEqual(printed, [["Order"]]);
    assert.equal(requests[1].headers.tk, "ext-tk");

    const origLog = console.log;
    const logs = [];
    console.log = (s) => logs.push(s);
    try {
      await analystCommand({ ontologyUrl: base }, ["actions"], { "X-API-Key": "ext-key" });
    } finally {
      console.log = origLog;
    }
    assert.equal(JSON.parse(logs[0]).count, 1);
    assert.equal(requests[2].headers["x-api-key"], "ext-key");
  });
});

test("shared/generation.mjs uses connection.mjs callback resolution", async () => {
  const env = { ONTOMATO_GENERATION_URL: "http://gen.invalid/g", ONTOMATO_EXECUTION_CALLBACK: "gen-cb" };
  const result = await generationCommand(["helpers"], env, async (url, options) => {
    assert.equal(options.headers["X-Ontomato-Callback-Credential"], "gen-cb");
    assert.equal(options.headers["X-Ontomato-Run-Id"], undefined);
    if (url.endsWith("/runtime-context")) return Response.json({ runId: "r-1" });
    assert.equal(url, "http://gen.invalid/g/r-1/helpers");
    return Response.json({ markdown: "# helpers" });
  });
  assert.equal(result.markdown, "# helpers");
  await assert.rejects(generationCommand(["helpers"], {}), /ONTOMATO_GENERATION_URL/);
});

test("entries/domain-config.mjs Client authenticates via connection.mjs RSA SSO", async () => {
  const { publicKey, privateKey } = crypto.generateKeyPairSync("rsa", {
    modulusLength: 1024,
    publicKeyEncoding: { type: "spki", format: "pem" },
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
  });
  const savedPass = process.env.TEST_DC_PASS;
  process.env.TEST_DC_PASS = "dc-secret";
  try {
    await withServer((req, res) => {
      if (req.url === "/api/data-query/sso/publicKey?purpose=login") {
        jsonReply(res, 200, { success: true, data: { publicKey } });
      } else if (req.url === "/api/data-query/sso/doLogin") {
        const user = crypto
          .privateDecrypt({ key: privateKey, padding: crypto.constants.RSA_PKCS1_PADDING }, Buffer.from(req.body.loginCode, "base64"))
          .toString("utf8");
        assert.equal(user, "admin");
        jsonReply(res, 200, { success: true, data: { tk: "dc-token" } });
      } else if (req.url === "/api/data-query/domain-config/metadata") {
        assert.equal(req.headers.tk, "dc-token");
        jsonReply(res, 200, { success: true, data: { userId: "u1", domainId: "d1", productVersion: "5.0.0" } });
      } else {
        jsonReply(res, 404, { success: false });
      }
    }, async ({ base }) => {
      const client = new DomainConfigClient({
        url: base,
        loginCode: "admin",
        passwordEnv: "TEST_DC_PASS",
        domainId: "d1",
      });
      await client.domain();
      assert.equal(client.productVersion, "5.0.0");
      assert.equal(client.user.domainId, "d1");
    });
  } finally {
    if (savedPass === undefined) delete process.env.TEST_DC_PASS;
    else process.env.TEST_DC_PASS = savedPass;
  }
});

test("entry scripts work directly from src/ across callback and external modes", async () => {
  await withServer((req, res) => {
    if (req.url === "/ontology/query/metrics/recall") {
      jsonReply(res, 200, { items: [{ id: "m1" }] });
    } else if (req.url === "/api/assistant/agent-definitions") {
      jsonReply(res, 200, { agents: [{ id: "a1", name: "A" }], nextCursor: null });
    } else if (req.url === "/api/assistant/executions/run-1/workbench/api/assistant/agent-definitions") {
      jsonReply(res, 200, { agents: [{ id: "a2", name: "B" }], nextCursor: null });
    } else if (req.url === "/diagnosisEvidence/health" || req.url === "/api/observe/evidence/health") {
      jsonReply(res, 200, { ok: true });
    } else if (req.url === "/read") {
      jsonReply(res, 200, { status: "ready", received: req.body });
    } else if (req.url === "/submit") {
      jsonReply(res, 200, { submitted: req.body });
    } else if (req.url === "/window") {
      jsonReply(res, 200, { id: "g1", sessionId: "s1", runId: "r1", expiresAt: "2099-01-01T00:00:00Z" });
    } else if (req.url === "/ontology/ai/knowledge-governance/g1/runs/r1/actions/read_work_record") {
      jsonReply(res, 200, { saved: true });
    } else if (req.url === "/retrieval-cb") {
      jsonReply(res, 200, { id: "ret-1", sessionId: "s1", runId: "r1" });
    } else if (req.url === "/user/getCur") {
      jsonReply(res, 200, { success: true, data: { id: "u1", loginCode: "alice", userName: "Alice", domainId: "d1" } });
    } else if (req.url === "/praxis/runs?limit=1&domainId=d1" || req.url === "/praxis/runs?limit=1") {
      jsonReply(res, 200, [{ id: "pr-1" }]);
    } else if (req.url === "/admin/getSchema") {
      jsonReply(res, 200, { success: true, data: { classDef: [] } });
    } else if (req.url === "/action/queryList") {
      jsonReply(res, 200, { data: [] });
    } else {
      jsonReply(res, 404, { error: "Unexpected " + req.url });
    }
  }, async ({ base, requests }) => {
    await withTempDir("skill-entries-src-", async (cwd) => {
      const baseEnv = { PATH: process.env.PATH ?? "" };

      // 1. entries/ontology-query.mjs
      const oq = await exec(process.execPath, [path.join(SRC_ROOT, "entries/ontology-query.mjs"), "recall-metrics", "Sales?"], {
        cwd,
        env: { ...baseEnv, ONTOMATO_ONTOLOGY_URL: base, ONTOMATO_API_KEY: "k-oq" },
      });
      assert.deepEqual(JSON.parse(oq.stdout), { items: [{ id: "m1" }] });
      assert.equal(requests.at(-1).headers["x-api-key"], "k-oq");

      // 2. entries/agent-builder.mjs (service root vs callback base)
      const abRoot = await exec(process.execPath, [path.join(SRC_ROOT, "entries/agent-builder.mjs"), "list"], {
        cwd,
        env: {
          ...baseEnv,
          ONTOMATO_SKILL_SCENARIO: "platform",
          ONTOMATO_WORKBENCH_URL: base,
          ONTOMATO_EXECUTION_CALLBACK: "wbc1-panel",
          ONTOMATO_RUN_ID: "run-1",
          ONTOMATO_TK: "user-tk",
        },
      });
      assert.equal(JSON.parse(abRoot.stdout).agents[0].id, "a1");
      assert.equal(requests.at(-1).headers.tk, "user-tk");
      assert.equal(requests.at(-1).headers["x-ontomato-callback-credential"], undefined);

      const abCb = await exec(process.execPath, [path.join(SRC_ROOT, "entries/agent-builder.mjs"), "list"], {
        cwd,
        env: {
          ...baseEnv,
          ONTOMATO_SKILL_SCENARIO: "platform",
          ONTOMATO_WORKBENCH_URL: `${base}/api/assistant/executions/run-1/workbench`,
          ONTOMATO_EXECUTION_CALLBACK: "wbc1-run",
          ONTOMATO_RUN_ID: "run-1",
          ONTOMATO_TK: "stale-tk",
        },
      });
      assert.equal(JSON.parse(abCb.stdout).agents[0].id, "a2");
      assert.equal(requests.at(-1).headers["x-ontomato-callback-credential"], "wbc1-run");
      assert.equal(requests.at(-1).headers.tk, undefined);

      // 3. entries/ops-diagnosis.mjs (platform callback & external)
      await exec(process.execPath, [path.join(SRC_ROOT, "entries/ops-diagnosis.mjs"), "health", "{}"], {
        cwd,
        env: {
          ...baseEnv,
          ONTOMATO_SKILL_SCENARIO: "platform",
          ONTOMATO_DIAGNOSIS_EVIDENCE_URL: `${base}/diagnosisEvidence`,
          ONTOMATO_EXECUTION_CALLBACK: "ops-cb",
          ONTOMATO_TK: "ops-cb",
          ONTOMATO_SESSION_ID: "sess-ops",
        },
      });
      assert.equal(requests.at(-1).url, "/diagnosisEvidence/health");
      assert.equal(requests.at(-1).headers["x-ontomato-callback-credential"], "ops-cb");
      assert.equal(requests.at(-1).headers.tk, undefined);

      await exec(process.execPath, [path.join(SRC_ROOT, "entries/ops-diagnosis.mjs"), "health", "{}"], {
        cwd,
        env: { ...baseEnv, ONTOMATO_WORKBENCH_URL: base, ONTOMATO_TK: "ext-ops-tk" },
      });
      assert.equal(requests.at(-1).url, "/api/observe/evidence/health");
      assert.equal(requests.at(-1).headers.tk, "ext-ops-tk");

      // 4. entries/page-operator.mjs
      const po = await exec(
        process.execPath,
        [path.join(SRC_ROOT, "entries/page-operator.mjs"), "read", JSON.stringify({ dataName: "rows" })],
        {
          cwd,
          env: {
            ...baseEnv,
            ONTOMATO_PANEL_OPERATIONS_URL: base,
            ONTOMATO_EXECUTION_CALLBACK: "po-cb",
            ONTOMATO_RUN_ID: "run-po",
          },
        },
      );
      assert.deepEqual(JSON.parse(po.stdout).received, { dataName: "rows", inputs: {} });
      assert.equal(requests.at(-1).headers["x-ontomato-callback-credential"], "po-cb");
      assert.equal(requests.at(-1).headers["x-ontomato-run-id"], "run-po");

      // 5. entries/knowledge-submit.mjs
      const ks = await exec(
        process.execPath,
        [path.join(SRC_ROOT, "entries/knowledge-submit.mjs"), "submit", JSON.stringify({ title: "T" })],
        {
          cwd,
          env: { ...baseEnv, ONTOMATO_KNOWLEDGE_SUBMIT_URL: `${base}/submit`, ONTOMATO_EXECUTION_CALLBACK: "ks-cb" },
        },
      );
      assert.deepEqual(JSON.parse(ks.stdout).submitted, { title: "T" });
      assert.equal(requests.at(-1).headers["x-ontomato-callback-credential"], "ks-cb");

      await assert.rejects(
        exec(process.execPath, [path.join(SRC_ROOT, "entries/knowledge-submit.mjs"), "submit", "{}"], {
          cwd,
          env: baseEnv,
        }),
        (error) => /ONTOMATO_KNOWLEDGE_SUBMIT_URL/.test(error.stderr),
      );

      // 6. entries/knowledge-governance.mjs (platform window)
      const kg = await exec(
        process.execPath,
        [path.join(SRC_ROOT, "entries/knowledge-governance.mjs"), "read-work-record"],
        {
          cwd,
          env: {
            ...baseEnv,
            ONTOMATO_ONTOLOGY_URL: base,
            ONTOMATO_GOVERNANCE_WINDOW_URL: `${base}/window`,
            ONTOMATO_EXECUTION_CALLBACK: "kg-cb",
          },
        },
      );
      assert.deepEqual(JSON.parse(kg.stdout), { saved: true });
      assert.equal(requests.at(-1).headers["x-ontomato-callback-credential"], "kg-cb");
      assert.equal(requests.at(-1).headers.tk, undefined);

      // 7. entries/data-retrieval-dataset.mjs (callback begin)
      const qFile = path.join(cwd, "q.json");
      await writeFile(qFile, JSON.stringify({ question: "Top 5" }));
      const dr = await exec(
        process.execPath,
        [path.join(SRC_ROOT, "entries/data-retrieval-dataset.mjs"), "begin", qFile],
        {
          cwd,
          env: {
            ...baseEnv,
            ONTOMATO_RETRIEVAL_CALLBACK_URL: `${base}/retrieval-cb`,
            ONTOMATO_EXECUTION_CALLBACK: "dr-cb",
          },
        },
      );
      assert.equal(JSON.parse(dr.stdout).id, "ret-1");
      assert.equal(requests.at(-1).headers["x-ontomato-callback-credential"], "dr-cb");
      assert.equal(requests.at(-1).body.operation, "begin");

      // 8. entries/analyst.mjs & entries/model-builder.mjs
      const an = await exec(process.execPath, [path.join(SRC_ROOT, "entries/analyst.mjs"), "actions"], {
        cwd,
        env: { ...baseEnv, ONTOMATO_ONTOLOGY_URL: base, ONTOMATO_API_KEY: "an-key" },
      });
      assert.equal(JSON.parse(an.stdout).count, 0);
      assert.equal(requests.at(-1).headers["x-api-key"], "an-key");

      const mb = await exec(process.execPath, [path.join(SRC_ROOT, "entries/model-builder.mjs"), "get-ontomap"], {
        cwd,
        env: { ...baseEnv, ONTOMATO_ONTOLOGY_URL: base, ONTOMATO_API_KEY: "mb-key" },
      });
      assert.deepEqual(JSON.parse(mb.stdout), { classDef: [] });
      assert.equal(requests.at(-1).headers["x-api-key"], "mb-key");

      // 9. entries/workflow-admin.mjs & entries/workflow-operator.mjs (dry-run + live callback + ONTOMATO_PRAXIS_URL)
      const waDry = await exec(
        process.execPath,
        [path.join(SRC_ROOT, "entries/workflow-admin.mjs"), "domain-praxis-check", "d1", "--dry-run"],
        {
          cwd,
          env: {
            ...baseEnv,
            ONTOMATO_ONTOLOGY_URL: "http://127.0.0.1:1/api/data-query",
            ONTOMATO_PRAXIS_URL: "http://praxis.example.com/api/praxis",
          },
        },
      );
      assert.match(waDry.stdout, /"praxis": "http:\/\/praxis\.example\.com\/api\/praxis\/runs\?limit=1"/);

      const waCb = await exec(process.execPath, [path.join(SRC_ROOT, "entries/workflow-admin.mjs"), "me"], {
        cwd,
        env: {
          ...baseEnv,
          ONTOMATO_ONTOLOGY_URL: base,
          ONTOMATO_EXECUTION_CALLBACK: "wa-cb",
          ONTOMATO_TK: "ignored-tk",
        },
      });
      assert.equal(JSON.parse(waCb.stdout).loginCode, "alice");
      assert.equal(requests.at(-1).headers["x-ontomato-callback-credential"], "wa-cb");
      assert.equal(requests.at(-1).headers.tk, undefined);

      const woPraxis = await exec(
        process.execPath,
        [path.join(SRC_ROOT, "entries/workflow-operator.mjs"), "praxis-health"],
        {
          cwd,
          env: {
            ...baseEnv,
            ONTOMATO_ONTOLOGY_URL: base,
            ONTOMATO_PRAXIS_URL: `${base}/praxis`,
            ONTOMATO_API_KEY: "wo-key",
          },
        },
      );
      assert.equal(JSON.parse(woPraxis.stdout).ok, true);
      assert.equal(requests.at(-1).headers["x-api-key"], "wo-key");
      assert.equal(requests.at(-1).url, "/praxis/runs?limit=1&domainId=d1");
    });
  });
});

test("all modified skill-scripts source files pass node --check syntax validation", async () => {
  const files = [
    "shared/connection.mjs",
    "shared/client.mjs",
    "shared/generation.mjs",
    "shared/http-error.mjs",
    "app-builder/ontomato.mjs",
    "dashboard/cli.mjs",
    "entries/agent-builder.mjs",
    "entries/analyst.mjs",
    "entries/app-builder-cli.mjs",
    "entries/capability-builder.mjs",
    "entries/capability-cli.mjs",
    "entries/data-retrieval-dataset.mjs",
    "entries/domain-config.mjs",
    "entries/feedback.mjs",
    "entries/knowledge-governance.mjs",
    "entries/knowledge-submit.mjs",
    "entries/model-builder.mjs",
    "entries/ontology-query.mjs",
    "entries/ops-diagnosis.mjs",
    "entries/page-operator.mjs",
    "entries/permission.mjs",
    "entries/workflow-admin.mjs",
    "entries/workflow-operator.mjs",
  ];
  for (const rel of files) {
    const full = path.join(SRC_ROOT, rel);
    assert.ok((await readFile(full, "utf8")).length > 0, rel);
    await exec(process.execPath, ["--check", full]);
  }
});

test("resolveExternalUrls derives ontologyUrl and praxisUrl consistently", () => {
  const fromRoot = resolveExternalUrls({
    cwd: "",
    env: { ONTOMATO_URL: "http://platform.example.com/" },
  });
  assert.equal(fromRoot.envUrl, "http://platform.example.com");
  assert.equal(fromRoot.ontologyUrl, "http://platform.example.com/api/data-query");
  assert.equal(fromRoot.praxisUrl, "http://platform.example.com/api/praxis");

  const fromOntologyOnly = resolveExternalUrls({
    cwd: "",
    env: { ONTOMATO_ONTOLOGY_URL: "http://host.example.com/api/data-query/" },
  });
  assert.equal(fromOntologyOnly.ontologyUrl, "http://host.example.com/api/data-query");
  assert.equal(fromOntologyOnly.praxisUrl, "http://host.example.com/api/praxis");

  const fromYmlWorkbench = resolveExternalUrls({
    cwd: "",
    env: {},
    fileCfg: { envUrl: "http://front.example.com/", workbenchUrl: "http://wb.example.com/" },
  });
  assert.equal(fromYmlWorkbench.workbenchUrl, "http://wb.example.com");
  assert.equal(fromYmlWorkbench.envUrl, "http://wb.example.com");
  assert.equal(fromYmlWorkbench.ontologyUrl, "http://front.example.com/api/data-query");
});

test("agent-builder create sends a UUID idempotency key and update passes engine through", async () => {
  const stored = {
    id: "a1", name: "A", description: "", icon: null, enabled: true, systemPrompt: "p",
    engine: "codex", modelSelection: { modelId: null }, classNames: [], enabledMcpServiceIds: [],
  };
  await withServer((req, res) => {
    if (req.method === "GET") jsonReply(res, 200, stored);
    else jsonReply(res, req.method === "POST" ? 201 : 200, req.body);
  }, async ({ base, requests }) => {
    await withTempDir("skill-agent-builder-", async (cwd) => {
      const run = (...args) => exec(process.execPath, [path.join(SRC_ROOT, "entries/agent-builder.mjs"), ...args], {
        cwd,
        env: { PATH: process.env.PATH ?? "", ONTOMATO_URL: base, ONTOMATO_TK: "tk" },
      });

      await run("create", JSON.stringify({ name: "A", engine: "echo", skills: [] }));
      const create = requests.at(-1);
      assert.equal(create.method, "POST");
      assert.equal(create.url, "/api/assistant/agent-definitions");
      assert.match(create.headers["idempotency-key"], /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
      assert.equal(create.body.engine, "echo");

      await run("update", "a1", JSON.stringify({ engine: null }));
      assert.equal(requests.at(-1).method, "PUT");
      assert.equal(requests.at(-1).url, "/api/assistant/agent-definitions/a1");
      assert.equal(requests.at(-1).body.engine, null);
    });
  });
});

test("workflow-admin and workflow-operator read @file.json payloads in dry-run", async () => {
  await withTempDir("skill-conn-wf-", async (tmp) => {
    const payloadFile = path.join(tmp, "payload.json");
    await writeFile(payloadFile, JSON.stringify({ name: "Leave", runClassName: "leave_request", steps: [] }), "utf8");
    const dslFile = path.join(tmp, "dsl.json");
    await writeFile(dslFile, JSON.stringify({ answer: { steps: [] } }), "utf8");

    const wfDry = await exec(
      process.execPath,
      [path.join(SRC_ROOT, "entries/workflow-admin.mjs"), "wf-save", `@${payloadFile}`, "--dry-run"],
      { cwd: tmp, env: { ...process.env, ONTOMATO_URL: "http://host.example.com" } },
    );
    assert.match(wfDry.stdout, /"dryRun":\s*true/);
    assert.match(wfDry.stdout, /"path":\s*"\/workflow\/save"/);
    assert.match(wfDry.stdout, /"runClassName":\s*"leave_request"/);

    const opDry = await exec(
      process.execPath,
      [path.join(SRC_ROOT, "entries/workflow-operator.mjs"), "dsl", `@${dslFile}`, "--dry-run"],
      { cwd: tmp, env: { ...process.env, ONTOMATO_URL: "http://host.example.com" } },
    );
    assert.match(opDry.stdout, /"dryRun":\s*true/);
    assert.match(opDry.stdout, /"steps":\s*\[\]/);
  });
});

test("inferDefaultLanguage follows the skill language directory and falls back to en", async () => {
  assert.equal(inferDefaultLanguage(), "en");
  assert.equal(inferDefaultLanguage({ skillDir: "/app/skills/zh/ontoplato-query" }), "zh-CN");
  assert.equal(inferDefaultLanguage({ skillDir: "/app/skills/en/ontoplato-query" }), "en");
  assert.equal(inferDefaultLanguage({ skillDir: "/Users/alice/.claude/skills/ontoplato-query" }), "en");

  const zhConn = await resolveConnection("ontology", {
    env: { ONTOMATO_URL: "http://host.example.com", ONTOMATO_API_KEY: "k" },
    cwd: "",
    skillDir: "/app/skills/zh/ontoplato-query",
  });
  assert.equal(zhConn.headers["Accept-Language"], "zh-CN");

  const enConn = await resolveConnection("ontology", {
    env: { ONTOMATO_URL: "http://host.example.com", ONTOMATO_API_KEY: "k" },
    cwd: "",
    skillDir: "/app/skills/en/ontoplato-query",
  });
  assert.equal(enConn.headers["Accept-Language"], "en");

  const unknownConn = await resolveConnection("ontology", {
    env: { ONTOMATO_URL: "http://host.example.com", ONTOMATO_API_KEY: "k" },
    cwd: "",
    skillDir: "/tmp/custom-skills/ontoplato-query",
  });
  assert.equal(unknownConn.headers["Accept-Language"], "en");

  const overrideConn = await resolveConnection("ontology", {
    env: { ONTOMATO_URL: "http://host.example.com", ONTOMATO_API_KEY: "k", ONTOMATO_LANGUAGE: "ja" },
    cwd: "",
    skillDir: "/app/skills/zh/ontoplato-query",
  });
  assert.equal(overrideConn.headers["Accept-Language"], "ja");

  await withServer((req, res) => {
    jsonReply(res, 200, { success: true, data: { objectClasses: [] } });
  }, async ({ base, requests }) => {
    const repoRoot = ONTOMATO_ROOT;
    await exec(
      process.execPath,
      [path.join(repoRoot, "skills/zh/ontoplato-query/scripts/ontomato.mjs"), "classes"],
      { env: { PATH: process.env.PATH, ONTOMATO_URL: base, ONTOMATO_API_KEY: "k" } },
    );
    assert.equal(requests.at(-1).headers["accept-language"], "zh-CN");

    await exec(
      process.execPath,
      [path.join(repoRoot, "skills/en/ontoplato-query/scripts/ontomato.mjs"), "classes"],
      { env: { PATH: process.env.PATH, ONTOMATO_URL: base, ONTOMATO_API_KEY: "k" } },
    );
    assert.equal(requests.at(-1).headers["accept-language"], "en");
  });
});

test("workflow-operator inbox enriches Praxis WorkItems over workbench callback and omits pending", async () => {
  let inboxItems = [
    {
      kind: "workItem",
      runId: "run-1",
      workItemId: "wi-1",
      nodeInstanceId: "ni-1",
      nodeId: "admin-approval",
      actor: "alice",
      performer: "human",
      input: { purpose: "demo-approval" },
    },
    {
      kind: "workItem",
      runId: "run-1",
      workItemId: "wi-2",
      nodeInstanceId: "ni-2",
      nodeId: "post-check",
      actor: "alice",
      performer: "human",
      input: {},
    },
  ];
  await withServer((req, res) => {
    if (req.url === "/business/ontology/user/getCur") {
      return jsonReply(res, 200, { success: true, data: { id: "u1", loginCode: "alice", domainId: "d1" } });
    }
    if (req.url === "/business/workbench/api/praxis/inbox?assignee=alice") {
      return jsonReply(res, 200, inboxItems);
    }
    if (req.url === "/business/workbench/api/praxis/runs/run-1") {
      return jsonReply(res, 200, {
        id: "run-1",
        status: "waiting",
        templateRef: "workflow:wf-1",
        requester: "bob",
        actsOn: [],
        model: {
          nodes: [
            { id: "admin-approval", name: "Admin Approval" },
            { id: "post-check", title: "Post Check" },
          ],
        },
      });
    }
    if (req.url === "/business/ontology/workflow/query") {
      return jsonReply(res, 200, { success: true, data: [{ id: "wf-1", name: "Demo Approval Flow" }] });
    }
    if (req.url === "/business/workbench/api/praxis/runs/run-1/work-items/wi-1/decide") {
      return jsonReply(res, 200, { ok: true, received: req.body });
    }
    return jsonReply(res, 404, { success: false, error: `unexpected ${req.url}` });
  }, async ({ base, requests }) => {
    const callbackEnv = {
      PATH: process.env.PATH,
      ONTOMATO_URL: `${base}/business/workbench`,
      ONTOMATO_WORKBENCH_URL: `${base}/business/workbench`,
      ONTOMATO_ONTOLOGY_URL: `${base}/business/ontology`,
      ONTOMATO_EXECUTION_CALLBACK: "cb-secret",
      ONTOMATO_RUN_ID: "agent-run-1",
    };

    const zhClient = path.join(ONTOMATO_ROOT, "skills/zh/ontoplato-workflow-operator/scripts/client.mjs");
    const enClient = path.join(ONTOMATO_ROOT, "skills/en/ontoplato-workflow-operator/scripts/client.mjs");

    // Non-empty inbox: keeps items with actsOn=[], deduplicates run lookup, attaches workflow/node names, never queries metrics.
    const inboxOut = await exec(process.execPath, [zhClient, "inbox"], { env: callbackEnv });
    const parsedInbox = JSON.parse(inboxOut.stdout);
    assert.equal(parsedInbox.length, 2);
    assert.equal(parsedInbox[0].workflowId, "wf-1");
    assert.equal(parsedInbox[0].workflowName, "Demo Approval Flow");
    assert.equal(parsedInbox[0].nodeName, "Admin Approval");
    assert.equal(parsedInbox[0].requester, "bob");
    assert.deepEqual(parsedInbox[0].actsOn, []);
    assert.equal(parsedInbox[0].runStatus, "waiting");
    assert.equal(parsedInbox[1].nodeName, "Post Check");
    assert.equal(requests.filter((r) => r.url === "/business/workbench/api/praxis/runs/run-1").length, 1);
    assert.equal(requests.some((r) => r.url.includes("/metrics/")), false);
    assert.ok(requests.every((r) => r.headers["x-ontomato-callback-credential"] === "cb-secret"));

    // decide-item posts through workbench /api/praxis callback with caller loginCode.
    const decideOut = await exec(
      process.execPath,
      [zhClient, "decide-item", "run-1", "wi-1", "approve", "looks good"],
      { env: callbackEnv },
    );
    const parsedDecide = JSON.parse(decideOut.stdout);
    assert.deepEqual(parsedDecide.received, { verdict: "approve", decider: "alice", comment: "looks good" });

    // Empty inbox makes zero extra run/workflow calls.
    const beforeEmpty = requests.length;
    inboxItems = [];
    const emptyOut = await exec(process.execPath, [enClient, "inbox"], { env: callbackEnv });
    assert.deepEqual(JSON.parse(emptyOut.stdout), []);
    const afterEmptyUrls = requests.slice(beforeEmpty).map((r) => r.url);
    assert.deepEqual(afterEmptyUrls, [
      "/business/ontology/user/getCur",
      "/business/workbench/api/praxis/inbox?assignee=alice",
    ]);

    // Help output omits pending in both languages, and invoking pending fails.
    for (const script of [zhClient, enClient]) {
      const helpOut = await exec(process.execPath, [script, "--help"], { env: { PATH: process.env.PATH } });
      assert.doesNotMatch(helpOut.stdout, /\bpending\b/);
      await assert.rejects(exec(process.execPath, [script, "pending"], { env: callbackEnv }));
    }
  });
});

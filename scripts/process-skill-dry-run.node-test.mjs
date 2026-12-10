import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import http from "node:http";
import { fileURLToPath } from "node:url";
import test from "node:test";

const root = fileURLToPath(new URL("..", import.meta.url));
const client = "skills/zh/ontoplato-workflow-operator/scripts/client.mjs";
const adminClient = "skills/zh/ontoplato-workflow-admin/scripts/client.mjs";

test("process operator run --dry-run never authenticates or executes", () => {
  const result = spawnSync(
    process.execPath,
    [client, "run", "action-not-called", '{"person_id":"person-1"}', "--dry-run"],
    {
      cwd: root,
      encoding: "utf8",
      timeout: 5_000,
      env: {
        ...process.env,
        OA_BASE: "http://127.0.0.1:1",
        OA_AUTH: "http://127.0.0.1:1",
        PRAXIS_BASE: "http://127.0.0.1:1",
        OA_CODE: "must-not-login",
        OA_PASS: "must-not-login",
        OA_DOMAIN: "must-not-login",
      },
    },
  );

  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /"dryRun": true/);
  assert.match(result.stdout, /"path": "\/action\/execute"/);
  assert.match(result.stdout, /"person_id": "person-1"/);
  assert.doesNotMatch(result.stderr, /连不上|登录失败/);
});

test("process admin action-trial --dry-run sends POST /action/trial without authenticating", () => {
  const result = spawnSync(
    process.execPath,
    [
      adminClient,
      "action-trial",
      "act-1",
      '{"sample":{"objDatas":[{"className":"task","rows":[{"id":"t-1"}]}],"relDatas":[],"vectorDatas":[]},"parameters":{"task_id":"t-1"}}',
      "--dry-run",
    ],
    {
      cwd: root,
      encoding: "utf8",
      timeout: 5_000,
      env: {
        ...process.env,
        OA_BASE: "http://127.0.0.1:1",
        OA_AUTH: "http://127.0.0.1:1",
        OA_CODE: "must-not-login",
        OA_PASS: "must-not-login",
        OA_DOMAIN: "must-not-login",
      },
    },
  );

  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /"dryRun": true/);
  assert.match(result.stdout, /"path": "\/action\/trial"/);
  assert.match(result.stdout, /"id": "act-1"/);
  assert.match(result.stdout, /"task_id": "t-1"/);
  assert.doesNotMatch(result.stderr, /连不上|登录失败/);
});

test("process admin domain check --dry-run uses the unified Praxis route", () => {
  const result = spawnSync(
    process.execPath,
    [adminClient, "domain-praxis-check", "domain-a", "--dry-run"],
    {
      cwd: root,
      encoding: "utf8",
      timeout: 5_000,
      env: {
        ...process.env,
        OA_BASE: "http://127.0.0.1:1/api/data-query",
        PRAXIS_BASE: "http://platform.test/api/praxis",
      },
    },
  );

  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /"dryRun": true/);
  assert.match(result.stdout, /"praxis": "http:\/\/platform\.test\/api\/praxis\/runs\?limit=1"/);
  assert.match(result.stdout, /"domainId": "domain-a"/);
  assert.doesNotMatch(result.stderr, /连不上|登录失败/);
});

test("process admin concept component writes stay local in dry-run", () => {
  const result = spawnSync(
    process.execPath,
    [
      adminClient,
      "object-type-create",
      '{"className":"leave_request","primaryKeyName":"id","showName":"请假申请","classDesc":"员工申请"}',
      "--dry-run",
    ],
    {
      cwd: root,
      encoding: "utf8",
      timeout: 5_000,
      env: {
        ...process.env,
        OA_BASE: "http://127.0.0.1:1/api/data-query",
        OA_AUTH: "http://127.0.0.1:1",
      },
    },
  );

  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /"path": "\/ontology\/model\/object-type\/create"/);
  assert.match(result.stdout, /"className": "leave_request"/);
  assert.doesNotMatch(result.stderr, /连不上|登录失败/);
});

test("process admin Praxis multiSource save expands the latest ledger views without authenticating", () => {
  const result = spawnSync(
    process.execPath,
    [
      adminClient,
      "praxis-multisource-save",
      JSON.stringify({
        business: {
          adapterType: "postgresql",
          connection: { url: "jdbc:postgresql://business", user: "business", password: "business" },
        },
        ledger: {
          adapterType: "postgresql",
          connection: { url: "jdbc:postgresql://ledger", user: "reader", password: "reader" },
        },
        businessClasses: ["leave_request"],
      }),
      "--dry-run",
    ],
    {
      cwd: root,
      encoding: "utf8",
      timeout: 5_000,
      env: {
        ...process.env,
        OA_BASE: "http://127.0.0.1:1/api/data-query",
        OA_AUTH: "http://127.0.0.1:1",
      },
    },
  );

  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /"path": "\/businessConfig\/useMultiDataSource"/);
  assert.match(result.stdout, /"id": "business"/);
  assert.match(result.stdout, /"id": "ledger"/);
  assert.match(result.stdout, /"readOnly": true/);
  for (const className of [
    "workflow_run",
    "workflow_case",
    "assignment_request",
    "step_run",
    "approval_decision",
    "model_decision",
    "context_assembly",
  ]) {
    assert.match(result.stdout, new RegExp(`"forOntoMap": "${className}"`));
  }
  assert.doesNotMatch(result.stdout, /"password": "business"/);
  assert.doesNotMatch(result.stdout, /"password": "reader"/);
  assert.doesNotMatch(result.stderr, /连不上|登录失败/);
});

test("process admin Praxis multiSource save with builtin ledger submits builtin=true without credentials", async () => {
  const dryRun = spawnSync(
    process.execPath,
    [
      adminClient,
      "praxis-multisource-save",
      JSON.stringify({
        business: {
          adapterType: "postgresql",
          connection: { url: "jdbc:postgresql://127.0.0.1:5432/business", user: "business", password: "business-secret" },
        },
        ledger: {
          builtin: true,
        },
        businessClasses: ["leave_request"],
      }),
      "--dry-run",
    ],
    {
      cwd: root,
      encoding: "utf8",
      timeout: 5_000,
      env: {
        ...process.env,
        OA_BASE: "http://127.0.0.1:1/api/data-query",
        OA_AUTH: "http://127.0.0.1:1",
      },
    },
  );

  assert.equal(dryRun.status, 0, dryRun.stderr);
  const firstJsonEnd = dryRun.stdout.indexOf("\n}\n{");
  assert.notEqual(firstJsonEnd, -1, dryRun.stdout);
  const dryPayload = JSON.parse(dryRun.stdout.slice(0, firstJsonEnd + 2));
  assert.equal(dryPayload.path, "/businessConfig/useMultiDataSource");
  const dryLedger = dryPayload.body.dataSources.find((source) => source.id === "ledger");
  assert.deepEqual(dryLedger, { id: "ledger", builtin: true });
  assert.doesNotMatch(dryRun.stdout, /praxisLedgerConnection|business-secret/);

  const requests = [];
  const server = http.createServer((req, res) => {
    let body = "";
    req.on("data", (chunk) => { body += chunk; });
    req.on("end", () => {
      requests.push({ method: req.method, url: req.url, body: body ? JSON.parse(body) : null });
      res.setHeader("content-type", "application/json");
      if (req.method === "GET" && req.url === "/user/getCur") {
        res.end(JSON.stringify({ success: true, data: { id: "u-admin", loginCode: "admin", domainId: "d-1" } }));
      } else if (req.method === "POST" && req.url === "/businessConfig/useMultiDataSource") {
        res.end(JSON.stringify({ success: true, data: {} }));
      } else {
        res.statusCode = 404;
        res.end(JSON.stringify({ success: false, message: `Unexpected ${req.method} ${req.url}` }));
      }
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  try {
    const live = await runClientAsync(
      adminClient,
      [
        "praxis-multisource-save",
        JSON.stringify({
          business: {
            adapterType: "postgresql",
            connection: { url: "jdbc:postgresql://127.0.0.1:5432/business", user: "business", password: "business-secret" },
          },
          ledger: {
            builtin: true,
          },
          businessClasses: ["leave_request"],
        }),
      ],
      {
        OA_BASE: `http://127.0.0.1:${port}`,
        ONTOMATO_TK: "test-token",
      },
    );

    assert.equal(live.status, 0, live.stderr);
    const saveRequests = requests.filter((req) => req.url === "/businessConfig/useMultiDataSource");
    assert.equal(saveRequests.length, 1);
    assert.equal(saveRequests[0].method, "POST");
    const sentLedger = saveRequests[0].body.dataSources.find((source) => source.id === "ledger");
    assert.deepEqual(sentLedger, { id: "ledger", builtin: true });
    assert.equal(requests.some((req) => req.url.includes("praxisLedgerConnection")), false);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
});

test("process operator temp-clean --dry-run never authenticates or deletes", () => {
  const result = spawnSync(
    process.execPath,
    [client, "temp-clean", "workflow-temp", "--dry-run"],
    {
      cwd: root,
      encoding: "utf8",
      timeout: 5_000,
      env: {
        ...process.env,
        OA_BASE: "http://127.0.0.1:1",
        OA_AUTH: "http://127.0.0.1:1",
        OA_CODE: "must-not-login",
        OA_PASS: "must-not-login",
        OA_DOMAIN: "must-not-login",
      },
    },
  );

  assert.equal(result.status, 0, result.stderr);
  assert.match(result.stdout, /"dryRun": true/);
  assert.match(result.stdout, /"path": "\/workflow\/deactivate"/);
  assert.match(result.stdout, /"path": "\/workflow\/delete"/);
  assert.doesNotMatch(result.stderr, /连不上|登录失败/);
});

test("English workflow CLI packages emit English help and errors without legacy Ontomato branding", () => {
  for (const scriptPath of [
    "skills/en/ontoplato-workflow-admin/scripts/client.mjs",
    "skills/en/ontoplato-workflow-operator/scripts/client.mjs",
  ]) {
    const help = spawnSync(process.execPath, [scriptPath], { cwd: root, encoding: "utf8", timeout: 5_000 });
    assert.equal(help.status, 0, help.stderr);
    assert.match(help.stdout, /OntoPlato Workflow/);
    assert.doesNotMatch(help.stdout, /[\u4e00-\u9fff]/, `Unexpected Chinese in ${scriptPath} help`);
    assert.doesNotMatch(help.stdout, /\bOntomato\b/, `Unexpected legacy Ontomato brand in ${scriptPath} help`);

    const err = spawnSync(process.execPath, [scriptPath, "dsl"], { cwd: root, encoding: "utf8", timeout: 5_000 });
    if (scriptPath.includes("operator")) {
      assert.notEqual(err.status, 0);
      assert.match(err.stderr, /Usage:/);
      assert.doesNotMatch(err.stderr, /[\u4e00-\u9fff]/);
    }
  }
});

function runClientAsync(scriptPath, args, env) {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [scriptPath, ...args], {
      cwd: root,
      env: { ...process.env, ...env },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.on("error", reject);
    child.on("close", (status) => resolve({ status, stdout, stderr }));
  });
}

test("process admin verify checks actual generated workflow MetricViews instead of unpersisted activationNotes", async () => {
  let publishedMetrics = [];
  const server = http.createServer((req, res) => {
    let body = "";
    req.on("data", (chunk) => { body += chunk; });
    req.on("end", () => {
      res.setHeader("content-type", "application/json");
      if (req.url === "/user/getCur") {
        res.end(JSON.stringify({ success: true, data: { id: "u-admin", loginCode: "admin", domainId: "d-1" } }));
      } else if (req.url === "/workflow/query") {
        res.end(JSON.stringify({
          success: true,
          data: {
            id: "wf-1",
            status: "ACTIVE",
            version: 1,
            activationNotes: null,
            runContract: { className: "leave_request", stepField: "node", statusField: "status", statusOpen: ["open"] },
            definition: {
              schema: "ontomato.workflow.v2",
              startNode: "s1",
              nodes: [{
                kind: "task",
                id: "s1",
                capability: "action:act-1",
                performer: "human",
                executionIdentity: "actor",
                completionPolicy: "singleImmediate",
                actor: {
                  eligible: { kind: "role", roleCode: "APPROVER" },
                  expansion: { kind: "none" },
                  multiplicity: "single",
                  dispatch: "claim",
                  selector: { kind: "none" },
                  timing: "onEnter",
                },
              }],
              transitions: [],
            },
            steps: [{ stepNo: 1, roleCode: "APPROVER", actionId: "act-1", invocationMode: "manual" }],
          },
        }));
      } else if (req.url === "/workflow/grants") {
        res.end(JSON.stringify({ success: true, data: [{ roleCode: "APPROVER", inForce: true }] }));
      } else if (req.url === "/workflow/subjects") {
        res.end(JSON.stringify({ success: true, data: [{ id: "u-1", roleIds: ["r-1"] }] }));
      } else if (req.url === "/role/getRoleInfoPage") {
        res.end(JSON.stringify({ success: true, data: { records: [{ id: "r-1", roleName: "APPROVER" }] } }));
      } else if (req.url === "/metricView/queryList") {
        res.end(JSON.stringify({ success: true, data: publishedMetrics }));
      } else {
        res.statusCode = 404;
        res.end(JSON.stringify({ success: false, message: `Unexpected path ${req.url} (${body})` }));
      }
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const { port } = server.address();
  const baseEnv = {
    OA_BASE: `http://127.0.0.1:${port}`,
    ONTOMATO_TK: "test-token",
  };

  try {
    // Missing generated MetricViews must fail verify even though activationNotes on /workflow/query is null
    publishedMetrics = [];
    const missing = await runClientAsync(adminClient, ["verify", "wf-1"], baseEnv);
    assert.equal(missing.status, 0, missing.stderr);
    const missingJson = JSON.parse(missing.stdout);
    assert.equal(missingJson.ok, false);
    assert.equal(missingJson.checks.find((c) => c.check === "workflow pending MetricView generated")?.ok, false);
    assert.equal(missingJson.checks.find((c) => c.check === "workflow detail MetricView generated")?.ok, false);

    // Both generated pending and detail MetricViews present for active version passes verify
    publishedMetrics = [
      { id: "mv-pending", workflowSource: { workflowId: "wf-1", version: 1, purpose: "pending" } },
      { id: "mv-detail", workflowSource: { workflowId: "wf-1", version: 1, purpose: "detail" } },
    ];
    const ready = await runClientAsync(adminClient, ["verify", "wf-1"], baseEnv);
    assert.equal(ready.status, 0, ready.stderr);
    const readyJson = JSON.parse(ready.stdout);
    assert.equal(readyJson.ok, true, ready.stdout);
    assert.equal(readyJson.checks.find((c) => c.check === "workflow pending MetricView generated")?.value, "mv-pending");
    assert.equal(readyJson.checks.find((c) => c.check === "workflow detail MetricView generated")?.value, "mv-detail");
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
});

test("process admin metric-set-status sends the first-publication audience", async () => {
  const requests = [];
  const server = http.createServer((req, res) => {
    let body = "";
    req.on("data", (chunk) => { body += chunk; });
    req.on("end", () => {
      res.setHeader("content-type", "application/json");
      if (req.url === "/user/getCur") {
        res.end(JSON.stringify({ success: true, data: { id: "u-admin", loginCode: "admin", domainId: "d-1" } }));
        return;
      }
      const request = JSON.parse(body);
      requests.push({ path: req.url, body: request });
      const item = request.publicationAccess
        ? { id: "mv-1", outcome: "success", data: { id: "mv-1", status: "PUBLISHED" } }
        : { id: "mv-1", outcome: "refusal", code: "FIRST_PUBLICATION_AUDIENCE_REQUIRED", error: { message: "Choose who can use this definition on first publication." } };
      res.end(JSON.stringify({ success: true, data: { items: [item] } }));
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const env = { OA_BASE: `http://127.0.0.1:${server.address().port}`, ONTOMATO_TK: "test-token" };
  const run = (...args) => runClientAsync(adminClient, ["metric-set-status", "mv-1", "PUBLISHED", ...args], env);

  try {
    const refused = await run();
    assert.notEqual(refused.status, 0);
    assert.match(refused.stderr, /FIRST_PUBLICATION_AUDIENCE_REQUIRED/);
    const domain = await run("--access", "domain");
    assert.equal(domain.status, 0, domain.stderr);
    assert.equal(JSON.parse(domain.stdout).status, "PUBLISHED");
    const policy = await run("--access", "policy:p-1");
    assert.equal(policy.status, 0, policy.stderr);
    const invalid = await run("--access", "private");
    assert.notEqual(invalid.status, 0);
    assert.match(invalid.stderr, /--access/);
    assert.deepEqual(requests, [
      { path: "/metricView/setStatus", body: { ids: ["mv-1"], status: "PUBLISHED" } },
      { path: "/metricView/setStatus", body: { ids: ["mv-1"], status: "PUBLISHED", publicationAccess: { kind: "domain" } } },
      { path: "/metricView/setStatus", body: { ids: ["mv-1"], status: "PUBLISHED", publicationAccess: { kind: "policy", policyId: "p-1" } } },
    ]);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
});

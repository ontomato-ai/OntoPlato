import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { generateKeyPairSync } from "node:crypto";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { promisify } from "node:util";
import test from "node:test";
import {
  assertResponseOk,
  errorBody,
  readJsonResponse,
} from "../packages/skill-scripts/src/shared/http-error.mjs";

const exec = promisify(execFile);
const problem = {
  code: "MANAGEMENT_FORBIDDEN",
  message: "请向域管理员申请权限",
  params: { operation: "roles.save", operationLabel: "保存角色" },
  detail: "Missing management grant",
  fieldErrors: [{ field: "/role", code: "required", params: { required: true } }],
};
const headers = { "X-Correlation-Id": "request-fixture" };
const denial = { status: 403, ...problem, correlationId: headers["X-Correlation-Id"] };

test("decodes direct and enveloped platform errors without losing fields", async () => {
  for (const payload of [problem, { success: false, error: problem }]) {
    await assert.rejects(readJsonResponse(Response.json(payload, { status: 403, headers })), error => {
      assert.equal(error.code, problem.code);
      assert.deepEqual(errorBody(error), denial);
      return true;
    });
  }

  const body = { ...problem, correlationId: "correlation-from-owner" };
  await assert.rejects(readJsonResponse(Response.json({ success: false, error: body }, { headers })), error => {
    assert.deepEqual(errorBody(error), { status: 200, ...body });
    return true;
  });
});

test("decodes a legacy Java R refusal and keeps its HTTP status separate from its numeric code", async () => {
  const payload = { success: false, code: 403, message: "没有权限", data: null };
  await assert.rejects(readJsonResponse(Response.json(payload, { headers })), error => {
    assert.deepEqual(errorBody(error), {
      status: 200, code: "HTTP_403", message: payload.message, correlationId: headers["X-Correlation-Id"],
    });
    return true;
  });
  const success = { success: true, code: 200, message: null, data: { id: "result" } };
  assert.deepEqual(await readJsonResponse(Response.json(success)), success);
});

test("preserves gateway HTML and plain text diagnostics without throwing SyntaxError", async () => {
  for (const [status, code, detail] of [
    [502, "UPSTREAM_UNAVAILABLE", "<html><title>Bad Gateway</title></html>"],
    [504, "GATEWAY_TIMEOUT", "Upstream deadline exceeded"],
    [200, "INVALID_RESPONSE", "<html><title>Sign in</title></html>"],
  ]) {
    await assert.rejects(readJsonResponse(new Response(detail, { status, headers })), error => {
      assert.deepEqual(errorBody(error), { status, code, detail, correlationId: headers["X-Correlation-Id"] });
      return true;
    });
  }
});

test("decodes legacy 5xx message text as detail and normalizes structured HTTP 504 errors", async () => {
  const message = "The upstream job did not report completion";
  for (const [status, payload, expected] of [
    [502, { error: { code: "JOB_STATUS_UNKNOWN", message } }, { code: "JOB_STATUS_UNKNOWN", detail: message }],
    [504, { success: false, error: { ...problem, message } }, {
      code: "GATEWAY_TIMEOUT", params: problem.params, fieldErrors: problem.fieldErrors, detail: `${message}\n${problem.detail}`,
    }],
  ]) {
    await assert.rejects(readJsonResponse(Response.json(payload, { status, headers })), error => {
      assert.deepEqual(errorBody(error), { status, ...expected, correlationId: denial.correlationId });
      return true;
    });
  }
});

test("returns 204 without reading a body and leaves successful file and event streams untouched", async () => {
  const empty = new Response(null, { status: 204 });
  empty.text = () => assert.fail("204 has no body");
  assert.equal(await readJsonResponse(empty), null);

  const bytes = Uint8Array.of(0, 255, 127);
  const file = new Response(bytes, { headers: { "content-type": "application/octet-stream" } });
  file.text = () => assert.fail("Binary files must not be decoded as text");
  await assertResponseOk(file);
  assert.deepEqual(new Uint8Array(await file.arrayBuffer()), bytes);

  const frame = new TextEncoder().encode("data: {\"type\":\"snapshot\"}\n\n");
  const stream = new Response(new ReadableStream({
    start(controller) { controller.enqueue(frame); },
  }), { headers: { "content-type": "text/event-stream" } });
  stream.text = () => assert.fail("SSE readers must not wait for the whole body");
  await assertResponseOk(stream);
  const reader = stream.body.getReader();
  assert.deepEqual((await reader.read()).value, frame);
  await reader.cancel();
});

async function fixture(t, script, options = {}) {
  const cwd = await mkdtemp(join(tmpdir(), "ontoplato-skill-http-"));
  t.after(() => rm(cwd, { recursive: true, force: true }));
  await mkdir(join(cwd, "work"));
  await writeFile(join(cwd, "work/.governance-run.json"), '{"id":"governance-fixture"}');
  await writeFile(join(cwd, "question.json"), '{"question":"Example question"}');
  await writeFile(join(cwd, "domain.json"), JSON.stringify({
    url: "https://platform.example.com", loginCode: "fixture-user", passwordEnv: "SKILL_FIXTURE_PASSWORD",
  }));
  if (options.application) await writeFile(join(cwd, "application.yml"), options.application);
  for (const [relativePath, content] of Object.entries(options.files ?? {})) {
    const target = join(cwd, relativePath);
    await mkdir(join(target, ".."), { recursive: true });
    await writeFile(target, content);
  }
  const env = {
    PATH: process.env.PATH,
    SKILL_FIXTURE_PASSWORD: "fixture-password",
    ONTOMATO_URL: "https://platform.example.com",
    ONTOMATO_TK: "fixture-token",
    ONTOMATO_EXECUTION_CALLBACK: "fixture-callback",
    ONTOMATO_RUN_ID: "fixture-run",
    ONTOMATO_PANEL_OPERATIONS_URL: "https://platform.example.com/pages",
    ONTOMATO_KNOWLEDGE_SUBMIT_URL: "https://platform.example.com/submit",
    ONTOMATO_GENERATION_URL: "https://platform.example.com/generation",
    ONTOMATO_FEEDBACK_ENDPOINT: "https://platform.example.com/events",
    ...options.env,
  };
  const preload = join(cwd, "fetch.mjs");
  await writeFile(preload, `
    globalThis.fetch = async (url, request) => {
      const { hostname, pathname } = new URL(url);
      if (hostname !== "platform.example.com") throw new Error("Unexpected fetch: " + url);
      if (pathname.endsWith("/user/getCur"))
        return Response.json({ success: true, data: { id: "fixture-user", domainId: "domain-fixture" } });
      ${options.response ?? `return Response.json(${JSON.stringify({ success: false, error: problem })},
        { status: 403, headers: ${JSON.stringify(headers)} });`}
    };
  `);
  const entry = resolve("skills/en", script);
  const run = (...args) => exec(process.execPath, ["--import", preload, entry, ...args], { cwd, env });
  return Object.assign(run, { cwd });
}

const cases = [
  ["ontoplato-agent-builder/scripts/page.mjs", "list"],
  ["ontoplato-analyst/scripts/ontomato.mjs", "actions"],
  ["ontoplato-app-builder/scripts/ontomato.mjs", "sdk", "icons"],
  ["ontoplato-capability-builder/scripts/generation.mjs", "helpers"],
  ["ontoplato-capability-builder/scripts/capability.mjs", "action", "trial", "fixture-action"],
  ["ontoplato-data-retrieval/scripts/dataset.mjs", "begin", "question.json"],
  ["ontoplato-domain-config/scripts/domain-config.mjs", "domains", "domain.json"],
  ["ontoplato-feedback/scripts/submit.mjs", "submit", JSON.stringify({ situation: "A", want: "B", why: "C", productVersion: "fixture", reporterName: null })],
  ["ontoplato-knowledge-governance/scripts/governance.mjs", "close"],
  ["ontoplato-knowledge-submit/scripts/submit.mjs", "submit", "{}"],
  ["ontoplato-model-builder/scripts/ontomato.mjs", "list-datasources"],
  ["ontoplato-ops-diagnosis/scripts/ops.mjs", "health"],
  ["ontoplato-page-operator/scripts/client.mjs", "catalog"],
  ["ontoplato-panel-builder/scripts/ontomato.mjs", "sdk", "current"],
  ["ontoplato-permission/scripts/permission.mjs", "operations"],
  ["ontoplato-query/scripts/ontomato.mjs", "recall-metrics", "Example question"],
  ["ontoplato-workflow-admin/scripts/client.mjs", "business-config"],
  ["ontoplato-workflow-admin/scripts/client.mjs", "wf-query"],
  ["ontoplato-workflow-operator/scripts/client.mjs", "ping"],
];

for (const [script, ...args] of cases) {
  test(`${script} ${args[0]} emits the platform error on stderr`, async t => {
    const run = await fixture(t, script);
    await assert.rejects(run(...args), error => {
      assert.equal(error.code, 1);
      assert.equal(error.stdout, "");
      assert.deepEqual(JSON.parse(error.stderr), denial);
      return true;
    });
  });
}

test("JSON commands with owner error envelopes reject 2xx responses carrying only an error", async t => {
  const response = `return Response.json({ error: ${JSON.stringify(problem)} }, { headers: ${JSON.stringify(headers)} });`;
  for (const [script, ...args] of [
    ["ontoplato-agent-builder/scripts/page.mjs", "delete", "fixture-agent"],
    ["ontoplato-analyst/scripts/ontomato.mjs", "actions"],
    ["ontoplato-capability-builder/scripts/generation.mjs", "helpers"],
    ["ontoplato-query/scripts/ontomato.mjs", "recall-metrics", "Example question"],
    ["ontoplato-knowledge-submit/scripts/submit.mjs", "submit", "{}"],
    ["ontoplato-workflow-admin/scripts/client.mjs", "wf-delete", "fixture-workflow"],
  ]) {
    const run = await fixture(t, script, { response });
    await assert.rejects(run(...args), error => {
      assert.equal(error.code, 1);
      assert.equal(error.stdout, "");
      assert.deepEqual(JSON.parse(error.stderr), { ...denial, status: 200 });
      return true;
    });
  }
});

test("feedback does not issue a claim link for a 202 failure envelope", async t => {
  for (const payload of [{ error: problem }, { success: false, code: 403, message: problem.message }]) {
    const run = await fixture(t, "ontoplato-feedback/scripts/submit.mjs", {
      response: `return Response.json(${JSON.stringify(payload)}, { status: 202 });`,
    });
    await assert.rejects(run("submit", JSON.stringify({
      situation: "A", want: "B", why: "C", productVersion: "fixture", reporterName: null,
    })), error => {
      assert.equal(error.code, 1);
      assert.equal(error.stdout, "");
      const received = JSON.parse(error.stderr);
      assert.equal(received.status, 202);
      assert.equal(received.code, payload.error?.code ?? "HTTP_403");
      return true;
    });
  }
});

test("the bundled panel CLI preserves application.yml SSO refusals across bundles", async t => {
  const { publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const pem = publicKey.export({ type: "spki", format: "pem" });
  for (const [status, code] of [[401, "SSO_CREDENTIALS_REJECTED"], [403, "SSO_DOMAIN_FORBIDDEN"]]) {
    const loginProblem = { ...problem, code, correlationId: `sso-${status}` };
    const run = await fixture(t, "ontoplato-panel-builder/scripts/ontomato.mjs", {
      application: "envUrl: https://platform.example.com\nuser: fixture-user\npassword: fixture-password\n",
      env: { ONTOMATO_URL: "", ONTOMATO_TK: "", ONTOMATO_EXECUTION_CALLBACK: "" },
      response: `
        if (pathname.endsWith("/sso/publicKey"))
          return Response.json({ success: true, data: { publicKey: ${JSON.stringify(pem)} } });
        if (pathname.endsWith("/sso/doLogin"))
          return Response.json({ success: false, error: ${JSON.stringify(loginProblem)} },
            { status: ${status}, headers: ${JSON.stringify(headers)} });
        throw new Error("Unexpected fetch: " + url);
      `,
    });
    await assert.rejects(run("sdk", "current"), error => {
      assert.equal(error.code, 1);
      assert.equal(error.stdout, "");
      assert.deepEqual(JSON.parse(error.stderr), { status, ...loginProblem });
      return true;
    });
  }
});

test("workflow GET and POST reject a non-success status even when Java reports success", async t => {
  const response = `return Response.json({ success: true, data: [] }, { status: 502 });`;
  for (const [skill, command] of [["workflow-admin", "business-config"], ["workflow-admin", "wf-query"], ["workflow-operator", "ping"]]) {
    const run = await fixture(t, `ontoplato-${skill}/scripts/client.mjs`, { response });
    await assert.rejects(run(command), error => {
      assert.equal(error.code, 1);
      assert.equal(error.stdout, "");
      assert.equal(JSON.parse(error.stderr).status, 502);
      return true;
    });
  }
});

test("workflow run keeps its refusal receipt on stdout and the complete platform error on stderr", async t => {
  const run = await fixture(t, "ontoplato-workflow-operator/scripts/client.mjs");
  await assert.rejects(run("run", "fixture-action"), error => {
    assert.equal(error.code, 2);
    assert.deepEqual(JSON.parse(error.stdout), { ok: false, actionId: "fixture-action", message: problem.message });
    assert.deepEqual(JSON.parse(error.stderr), denial);
    return true;
  });
});

test("Praxis 200 failed run records stay on stdout instead of tripping error envelopes", async t => {
  const failedRun = {
    id: "run-failed-1",
    workflowId: "wf-1",
    status: "failed",
    error: "Approver rejected the request",
    steps: [{ id: "step-1", status: "failed" }],
  };
  const run = await fixture(t, "ontoplato-workflow-operator/scripts/client.mjs", {
    response: `
      if (pathname.endsWith("/user/getCur"))
        return Response.json({ success: true, data: { id: "u1", domainId: "d1" } });
      if (pathname.endsWith("/runs/run-failed-1"))
        return Response.json(${JSON.stringify(failedRun)});
      throw new Error("Unexpected fetch: " + url);
    `,
  });
  const result = await run("run-status", "run-failed-1");
  assert.equal(result.stderr, "");
  assert.deepEqual(JSON.parse(result.stdout), failedRun);
});

test("retrieval terminal failures emit the structured error without reading output content", async t => {
  const jobError = { code: "QUERY_JOB_FAILED", message: "Class Order is outside authorized scope" };
  const statusPayload = { id: "out-1", running: false, dataset: null, error: jobError };

  const runMetric = await fixture(t, "ontoplato-query/scripts/ontomato.mjs", {
    response: `
      if (pathname.endsWith("/skill-runs"))
        return Response.json({ id: "ret-1", runId: "run-1" });
      if (pathname.endsWith("/submit-metric"))
        return Response.json({ id: "out-1" });
      if (pathname.endsWith("/content"))
        throw new Error("Must not request /content after terminal retrieval failure");
      if (pathname.includes("/outputs/"))
        return Response.json(${JSON.stringify(statusPayload)});
      throw new Error("Unexpected fetch: " + url);
    `,
  });
  await assert.rejects(
    runMetric("run-metric", "metric-1", "--revision", "1", "--question", "Check total"),
    error => {
      assert.equal(error.code, 1);
      assert.equal(error.stdout, "");
      assert.deepEqual(JSON.parse(error.stderr), jobError);
      return true;
    },
  );

  for (const command of ["preview", "deliver"]) {
    const runDataset = await fixture(t, "ontoplato-data-retrieval/scripts/dataset.mjs", {
      files: {
        "work/.retrieval-run.json": JSON.stringify({ id: "ret-1", runId: "run-1", sessionId: "sess-1" }),
        "work/query.json": JSON.stringify({ answer: { steps: [] } }),
        "delivery.json": JSON.stringify({ title: "Total" }),
      },
      response: `
        if (pathname.endsWith("/outputs"))
          return Response.json({ id: "out-1" });
        if (pathname.endsWith("/content"))
          throw new Error("Must not request /content after terminal retrieval failure");
        if (pathname.includes("/outputs/"))
          return Response.json(${JSON.stringify(statusPayload)});
        throw new Error("Unexpected fetch: " + url);
      `,
    });
    await assert.rejects(runDataset(command, "work/query.json", "--meta", "@delivery.json"), error => {
      assert.equal(error.code, 1);
      assert.equal(error.stdout, "");
      assert.deepEqual(JSON.parse(error.stderr), jobError);
      return true;
    });
  }
});

test("hosted batch delivery keeps per-table receipts and continues after a permission error", async t => {
  const files = ["work/main.py", "work/query.json"];
  const batch = ["first", "denied", "last"].map(name => ({
    files,
    meta: { title: name, columnLabels: { total: "Total" } },
    params: { name },
    out: `outputs/${name}.dataset.json`,
  }));
  const run = await fixture(t, "ontoplato-data-retrieval/scripts/dataset.mjs", {
    env: { ONTOMATO_RETRIEVAL_CALLBACK_URL: "https://platform.example.com/retrieval-callback" },
    files: {
      "work/main.py": "# ontomato-python:2\n",
      "work/query.json": "{}",
      "work/deliveries.json": JSON.stringify(batch),
    },
    response: `
      const assert = (await import("node:assert/strict")).default;
      if (pathname === "/retrieval-callback") {
        assert.equal(request.headers["X-Ontomato-Callback-Credential"], "fixture-callback");
        return Response.json({ id: "ret-1", runId: "run-1" });
      }
      assert.equal(request.headers.tk, "fixture-token");
      const route = "/api/data-query/ontology/retrievals/ret-1/runs/run-1/outputs";
      globalThis.outputs ??= new Map();
      if (pathname === route) {
        const body = JSON.parse(request.body);
        assert.deepEqual(body.recipe.files.map(file => file.path), ["main.py", "query.json"]);
        assert.deepEqual(body.recipe.columnLabels, { total: "Total" });
        assert.equal(body.recipe.parameters.name, body.title);
        if (body.title === "denied")
          return Response.json(${JSON.stringify(problem)}, { status: 403 });
        const key = request.headers["Idempotency-Key"];
        assert.equal(outputs.has(key), false);
        outputs.set(key, {
          rows: [{ total: body.title === "first" ? 1 : 2 }],
          columns: [{ key: "total" }],
          truncation: null,
          execution: { receiptId: "receipt-" + body.title },
          recipe: { filesSha256: "file-hashes" },
        });
        return Response.json({ id: key });
      }
      assert.ok(pathname.startsWith(route + "/"));
      const [key, operation] = pathname.slice(route.length + 1).split("/");
      assert.ok(outputs.has(key));
      const dataset = outputs.get(key);
      return operation === "content" ? Response.json(dataset) : Response.json({ running: false, dataset });
    `,
  });
  await assert.rejects(run("deliver-batch", "@work/deliveries.json", "--active"), error => {
    assert.equal(error.code, 1);
    assert.equal(error.stderr, "");
    const [first, denied, last] = error.stdout.trim().split("\n").map(line => JSON.parse(line));
    assert.equal(first.receiptId, "receipt-first");
    assert.equal(last.receiptId, "receipt-last");
    assert.deepEqual(denied, {
      path: batch[1].out,
      error: { status: 403, code: problem.code, message: problem.message, params: problem.params },
    });
    return true;
  });
  for (const [name, total] of [["first", 1], ["last", 2]]) {
    const artifact = JSON.parse(await readFile(join(run.cwd, `outputs/${name}.dataset.json`), "utf8"));
    assert.deepEqual(artifact.rows, [{ total }]);
    assert.equal(artifact.execution.receiptId, `receipt-${name}`);
  }
  await assert.rejects(readFile(join(run.cwd, batch[1].out)), { code: "ENOENT" });
});

test("Praxis multisource check reports a domain readiness failure on stdout with exit 2", async t => {
  const run = await fixture(t, "ontoplato-workflow-admin/scripts/client.mjs", {
    response: `return Response.json({ success: true, data: {} });`,
  });
  await assert.rejects(run("praxis-multisource-check"), error => {
    assert.equal(error.code, 2);
    assert.equal(error.stderr, "");
    const receipt = JSON.parse(error.stdout);
    assert.equal(receipt.ok, false);
    assert.ok(receipt.checks.some(check => !check.ok));
    return true;
  });
});

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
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

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import test from "node:test";

const root = fileURLToPath(new URL("..", import.meta.url));
const client = "agent-skills/zh/ontomato-process-operator/client.mjs";
const adminClient = "agent-skills/zh/ontomato-process-admin/client.mjs";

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

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
const read = name => readFileSync(new URL("../" + name, import.meta.url), "utf8");

test("GeWu has one native application, with the preset agent and embedded sync panel", () => {
  const app = JSON.parse(read("packages/data-engine-core/src/main/resources/applications/app-datagov-workbench.json"));
  assert.equal(app.kind, "native");
  assert.equal(app.entry.path, "/metron");
  assert.equal(app.entry.renderer, "panels");
  assert.equal(app.declaration.panelUses.length, 1);
  const [use] = app.declaration.panelUses;
  assert.equal(use.panelId, "builtin-product-datagov-workbench");
  assert.deepEqual(use.defaultAgent, { kind: "preset", agentKind: "gewu-modeling" });
  assert.equal(existsSync(new URL("../applications/data-governance/application.json", import.meta.url)), false);
  for (const panel of ["datagov-workbench", "gewu-data-sync"]) {
    for (const ext of ["json", "html", "mjs"]) {
      assert.doesNotMatch(read("packages/builtin-panels/governance/" + panel + "/panel." + ext),
        /<iframe|datagov-session|datagovSession|localStorage|fetch\s*\(/i);
    }
  }
});

test("the server still resolves the project; no browser exchange, secondary SPA or gateway proxy", () => {
  const server = "packages/workbench-server/src/";
  assert.match(read(server + "services/data-sync/governance-session.ts"), /project_id/);
  assert.doesNotMatch(read(server + "http/create-app.ts"), /datagov-session|createDatagovSessionRouter/);
  assert.doesNotMatch(read("services/data-gov-api/backend/app/main.py"), /fusion_static/);
  assert.doesNotMatch(read("services/data-gov-api/backend/Dockerfile"), /datagov-ui-builder|DATAGOV_UI_DIST/);
  const gateway = read("docker/gateway/nginx.conf.template");
  assert.doesNotMatch(gateway, /datagov_api/);
  assert.match(gateway, /app-datagov-workbench\/\s*\{\s*return 410;/);
});

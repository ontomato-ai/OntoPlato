import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { buildQueryString, formatApiErrorDetail } from "../applications/data-governance/component-package/sync/src/request-bridge.js";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const governanceDir = path.join(root, "applications/data-governance");
const componentDir = path.join(governanceDir, "component-package/sync");

test("data-sync request bridge serializes query values like the original sync API calls", () => {
  assert.equal(
    buildQueryString({ project_id: 1, limit: 20, include_source_tables: false, empty: undefined, nil: null }),
    "?project_id=1&limit=20&include_source_tables=false",
  );
  assert.equal(buildQueryString({ target_ids: [1, 2] }), "?target_ids=1&target_ids=2");
  assert.equal(buildQueryString({ filters: { class: "Order" } }), "?filters=%7B%22class%22%3A%22Order%22%7D");
  assert.equal(buildQueryString({}), "");
});

test("data-sync request bridge keeps the original error detail wording", () => {
  assert.equal(formatApiErrorDetail("准入被拒绝"), "准入被拒绝");
  assert.equal(
    formatApiErrorDetail({ blocker_summary: { user_message: "目标资格 blocked" }, blockers: [{ reason: "stale" }] }),
    "目标资格 blocked",
  );
  assert.equal(
    formatApiErrorDetail({ message: "计划校验失败", blockers: [{ reason: "stale" }, { reason: "target_blocked" }] }),
    "计划校验失败；stale；target_blocked",
  );
});

test("data-sync domain component stays presentation-only: no direct network API calls", () => {
  const source = fs.readFileSync(path.join(componentDir, "component.mjs"), "utf8");
  assert.ok(source.length > 100_000, "built domain component module should be present");
  for (const forbidden of ["fetch(", "XMLHttpRequest", "EventSource", "WebSocket", "/api/"]) {
    assert.equal(source.includes(forbidden), false, `built module must not contain ${forbidden}`);
  }
  const imports = [...source.matchAll(/^import\s[^;]*?from\s*["']([^"']+)["']/gm)].map(match => match[1]);
  assert.deepEqual(imports, ["vue"]);
  assert.match(source, /export\s*\{[\s\S]*?as default[\s\S]*?\};?\s*$/);
});

test("fusion-fix data-sync component, projection, panel and workbench slot stay wired together", () => {
  const component = JSON.parse(fs.readFileSync(path.join(componentDir, "component.json"), "utf8"));
  const projection = JSON.parse(fs.readFileSync(path.join(governanceDir, "projections/datagov-data-sync-state.json"), "utf8"));
  const panel = JSON.parse(fs.readFileSync(path.join(governanceDir, "panels/datagov-data-sync/panel.json"), "utf8"));
  const workbench = JSON.parse(fs.readFileSync(path.join(governanceDir, "panels/datagov-workbench-native/panel.json"), "utf8"));
  const panelHtml = fs.readFileSync(path.join(governanceDir, "panels/datagov-data-sync/panel.html"), "utf8");
  const panelModule = fs.readFileSync(path.join(governanceDir, "panels/datagov-data-sync/panel.mjs"), "utf8");

  assert.equal(projection.componentId, component.declaration.componentId);
  assert.equal(panel.manifest.members.sync.target.projectionId, "datagov-data-sync-state");
  assert.equal(workbench.manifest.members.sync.target.panelId, "datagov-data-sync");
  assert.equal(component.declaration.role, "presentation");
  assert.deepEqual(component.declaration.data, {});
  assert.doesNotMatch(panelHtml, /<iframe/i, "the data-sync slot must not fall back to an iframe");
  assert.match(panelModule, /provide\(['"]gewu\.dataSync\.ops\.v1['"], ops\)/);
  assert.match(panelModule, /mountPanel\(/);
  assert.match(panelModule, /\/api\/datagov-session/);
});

test("data-sync panel stays read-only by default and allows only read-only preflight POSTs", () => {
  const panelModule = fs.readFileSync(path.join(governanceDir, "panels/datagov-data-sync/panel.mjs"), "utf8");
  assert.match(panelModule, /const WRITES_KEY = 'gewu\.dataSync\.writes'/);
  assert.match(panelModule, /function isReadOnlyRequest\(method, path\)/);
  assert.match(panelModule, /READ_ONLY_POST_PATHS = \[/);
  assert.match(panelModule, /当前处于只读联调窗口/);
  assert.match(panelModule, /\\\/v1\\\/application\\\/onn-sync-runs\\\/preflight\$\//);
});

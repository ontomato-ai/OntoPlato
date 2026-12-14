import assert from "node:assert/strict";
import test from "node:test";
import { compare } from "./compare-entry-dependencies.mjs";

test("compares both Workbench tables with Java roots and reports dependency, level and scope changes", async () => {
  const action = { objectType: "ACTION", objectKey: "action", verb: "EXECUTE" };
  const metric = { objectType: "METRIC", objectKey: "metric", verb: "USE" };
  const changedAction = { ...action, scope: { kind: "all" } };
  const changedMetric = { ...metric, verb: "VIEW" };
  const agent = { objectType: "AGENT", objectKey: "agent", verb: "USE" };
  const frame = { objectType: "PANEL", objectKey: "frame", verb: "USE" };
  const onlyWorkbench = { objectType: "PROJECTION", objectKey: "old-projection", verb: "USE" };
  const onlyJava = { objectType: "PROJECTION", objectKey: "new-projection", verb: "USE" };
  const masked = { objectType: "METRIC", objectKey: "unbound-default", verb: "USE" };
  const roots = {
    panelIds: ["panel", "frame"], agentIds: ["agent"],
    boundPanelRoot: { panelId: "panel", alsoUnbound: false },
  };
  const environment = {
    ENTRY_DEPENDENCY_WORKBENCH_DATABASE_URL: "postgresql://db.example.com/workbench",
    ENTRY_DEPENDENCY_WORKBENCH_SCHEMA: "workbench",
    ENTRY_DEPENDENCY_JAVA_URL: "http://data-engine.example.com/data-query/",
    ENTRY_DEPENDENCY_SERVICE_TOKEN: "fixture-token",
    ENTRY_DEPENDENCY_DOMAIN_ID: "domain",
  };
  const report = await compare(environment, {
    open: async () => ({
      async query(sql, params) {
        if (!params) return;
        assert.deepEqual(params, ["domain"]);
        assert.match(sql, /"workbench"\.product_panel_entry_dependencies/u);
        assert.match(sql, /"workbench"\.product_bound_entry_panel_dependencies/u);
        return { rows: [
          { id: "app/changed", bound: true, dependencies: [action, metric, onlyWorkbench] },
          { id: "panel", bound: false, dependencies: [masked] },
          { id: "frame", bound: false, dependencies: [frame] },
        ] };
      },
      async end() {},
    }),
    request: async (url, options) => {
      assert.equal(url, "http://data-engine.example.com/data-query/platform/applications/service/entry-dependencies");
      assert.equal(options.headers["X-Ontomato-Query-Service-Token"], "fixture-token");
      const { domainId, entryKey } = JSON.parse(options.body);
      assert.equal(domainId, "domain");
      const entries = [
        { entryKey: "app/changed", roots, dependencies: [agent, frame, changedAction, changedMetric, onlyJava] },
        { entryKey: "app/equal", roots: { panelIds: ["frame"], agentIds: [] }, dependencies: [frame] },
      ];
      if (entryKey === "app/unavailable") return new Response(null, { status: 404 });
      return Response.json({ success: true, data: { entries: entryKey
        ? entries.filter(entry => entry.entryKey === entryKey)
        : [{ entryKey: "app/changed" }, { entryKey: "app/unavailable" }, { entryKey: "app/equal" }],
      } });
    },
  });
  assert.deepEqual(report, { domainId: "domain", compared: 2, diffs: [{
    entryKey: "app/changed", onlyWorkbench: [onlyWorkbench], onlyJava: [onlyJava],
    changed: [{ workbench: [action], java: [changedAction] }, { workbench: [metric], java: [changedMetric] }],
  }], errors: [{ entryKey: "app/unavailable", status: 404 }] });
});

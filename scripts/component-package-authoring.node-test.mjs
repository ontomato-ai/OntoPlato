import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { createServer } from "node:http";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import test from "node:test";

const repo = fileURLToPath(new URL("../", import.meta.url));
const run = promisify(execFile);
const version = "9.9.9-dev." + "a".repeat(64);

test("offline panel check expands a qualified component from its package declarations", async t => {
  const root = await mkdtemp(join(tmpdir(), "offline-component-package-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const sdk = join(root, "sdk");
  const workspace = join(root, "workspace");
  const release = join(root, "release");
  await Promise.all([sdk, workspace, release].map(directory => mkdir(directory)));
  const json = (directory, file, value) => writeFile(join(directory, file), JSON.stringify(value));
  const packageName = "@example/tools";
  const operation = "triggers.runNow";
  const objectType = "platform:Trigger";
  const item = {
    componentId: packageName + ":ScheduleCards", module: packageName, exportName: "ScheduleCards",
    role: "control", group: "Automation", meaning: "Shows scheduled tasks and starts one.",
    data: { rows: { results: ["panelRecordList"], required: true } },
    operations: [{ name: "runNow", handlerRef: operation }],
    ports: { props: [], events: [], slots: [] },
  };

  await Promise.all([
    json(sdk, "sdk.json", { version, check: "check.mjs", components: "components.json" }),
    json(sdk, "components.json", { version, components: [] }),
    writeFile(join(sdk, "check.mjs"), `export * from ${JSON.stringify(new URL("../packages/contracts/src/panel-check.ts", import.meta.url).href)};`),
    json(release, "package.json", {
      name: packageName, version: "1.0.0", author: "Example",
      ontomato: { components: "components.json", entries: { [packageName]: "index.mjs" } },
    }),
    json(release, "components.json", [item]),
    writeFile(join(release, "index.mjs"), 'throw new Error("The checker must not execute the package");'),
    json(workspace, "registration.json", {
      panels: [{ id: "example", mode: "create", input: { name: "Schedules", description: "", visibility: "domain" } }],
    }),
    json(workspace, "panel.json", { manifest: {
      state: { selected: { type: { kind: "object", objectType } } },
      members: { cards: { component: item.componentId, type: objectType, data: { rows: "list" }, operation, target: "selected" } },
    } }),
    writeFile(join(workspace, "panel.html"), '<div id="app"><projection slot="cards"></projection></div>'),
    writeFile(join(workspace, "panel.mjs"), 'import { mountPanel } from "@ontomato/sdk/panel";\nawait mountPanel({});\n'),
    json(root, "types.json", {
      objectTypes: { [objectType]: {
        reads: { list: { source: "type", parameterMode: "fixed", params: {}, result: "panelRecordList" } },
        operations: [{ id: operation, kind: "action", effect: "write", target: { source: "input", input: "task" }, inputSchema: {}, batch: false }],
      } },
      resultSchemas: { panelRecordList: { type: "array" } },
    }),
  ]);

  const check = () => run(process.execPath, [
    "--import", "./packages/contracts/node_modules/tsx/dist/loader.mjs", "skills/en/ontoplato-panel-builder/scripts/ontomato.mjs",
    "panel", "check", workspace, "--sdk-dir", sdk, "--component-package", release, "--type-table", join(root, "types.json"),
  ], { cwd: repo, env: { ...process.env, ONTOMATO_WORKBENCH_URL: "http://127.0.0.1:1" } });
  assert.deepEqual(JSON.parse((await check()).stdout), { status: "valid", version, typeTableChecked: true, unchecked: [] });

  await json(release, "components.json", [{ ...item, data: { rows: { results: ["panelRecord"], required: true } } }]);
  await assert.rejects(check(), error => error.stderr.includes("does not accept result 'panelRecordList'"));

  await json(release, "components.json", [{ ...item, operations: [{ name: "runNow", handlerRef: "" }] }]);
  await assert.rejects(check(), error => error.stderr.includes("handlerRef"));

  await json(release, "components.json", [{ ...item, componentId: "@example/other:ScheduleCards" }]);
  await assert.rejects(check(), error => error.stderr.includes("Expected component ID prefixed with"));
});

test("offline panel check supports --domain-component-package alongside --component-package, marks unprovided deps unchecked, and blocks unconfirmed import refs", async t => {
  const root = await mkdtemp(join(tmpdir(), "offline-domain-package-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const sdk = join(root, "sdk");
  const appDir = join(root, "app");
  const panelDir = join(appDir, "panels", "report");
  const projectionsDir = join(appDir, "projections");
  const platformPkgDir = join(root, "platform-charts");
  const domainPkgDir = join(root, "domain-charts");
  await Promise.all([sdk, panelDir, projectionsDir, platformPkgDir, domainPkgDir].map(dir => mkdir(dir, { recursive: true })));
  const json = (dir, file, value) => writeFile(join(dir, file), JSON.stringify(value, null, 2));

  const pkgName = "charts";
  const pie = {
    componentId: `${pkgName}:Pie`,
    module: pkgName,
    exportName: "Pie",
    role: "presentation",
    group: "Analytics",
    meaning: "Renders a pie chart from query rows.",
    data: { rows: { results: ["panelRecordQuery"], required: true } },
    ports: { props: [], events: [], slots: [] },
  };
  await Promise.all([
    json(sdk, "sdk.json", { version, check: "check.mjs", components: "components.json" }),
    json(sdk, "components.json", { version, components: [] }),
    writeFile(join(sdk, "check.mjs"), `export * from ${JSON.stringify(new URL("../packages/contracts/src/panel-check.ts", import.meta.url).href)};`),
    json(platformPkgDir, "package.json", {
      name: pkgName, version: "1.0.0", author: "Platform",
      ontomato: { components: "components.json", entries: { [pkgName]: "index.mjs" } },
    }),
    json(platformPkgDir, "components.json", [pie]),
    json(domainPkgDir, "package.json", {
      name: pkgName, version: "2.0.0", author: "Domain Team",
      ontomato: { components: "components.json", entries: { [pkgName]: "index.mjs" } },
    }),
    json(domainPkgDir, "components.json", [pie]),
    json(appDir, "application.json", {
      declaration: { names: { en: "Sales" }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: "/applications/app-sales", renderer: "panels" },
      initialOpenEntryIds: ["main"],
      panelUses: [{ id: "main", pageKey: "app-sales:main", path: "/applications/app-sales/main", names: { en: "Sales" }, panelId: "report" }],
      delivery: { panels: ["report"], projections: ["sales"], packages: ["charts", "domain-package:charts"], agents: [], skills: [] },
    }),
    json(panelDir, "panel.json", {
      name: "Report",
      description: "",
      visibility: "private",
      manifest: {
        state: {},
        members: { sales: { target: { projectionId: "sales" } } },
      },
    }),
    writeFile(join(panelDir, "panel.html"), '<div id="app"><projection slot="sales"></projection></div>'),
    json(projectionsDir, "sales.json", {
      name: "Sales",
      description: "",
      visibility: "private",
      componentId: "charts:Pie",
      inputs: {},
      outputs: {},
      config: {},
      data: { rows: { source: { type: { kind: "ObjectType", id: "Order" } }, read: "query", params: {} } },
    }),
    json(root, "types.json", {
      objectTypes: {
        Order: {
          reads: { query: { source: "type", parameterMode: "fixed", params: {}, result: "panelRecordQuery" } },
        },
      },
      resultSchemas: { panelRecordQuery: { type: "object" } },
    }),
  ]);

  const runCheck = extraArgs => run(process.execPath, [
    "--import", "./packages/contracts/node_modules/tsx/dist/loader.mjs",
    "skills/en/ontoplato-panel-builder/scripts/ontomato.mjs",
    "panel", "check", appDir, "--sdk-dir", sdk, "--type-table", join(root, "types.json"),
    ...extraArgs,
  ], { cwd: repo, env: { ...process.env, ONTOMATO_WORKBENCH_URL: "http://127.0.0.1:1" } });

  // Omitting --domain-component-package must mark domain-package:charts unchecked (never valid).
  const missingDomain = JSON.parse((await runCheck(["--component-package", platformPkgDir])).stdout);
  assert.equal(missingDomain.status, "unchecked");
  assert.ok(missingDomain.unchecked.some(item => item.kind === "component-package" && item.id === "domain-package:charts" && item.source === "domain-package"));

  // Providing both --component-package and --domain-component-package with the same package name passes.
  const bothSupplied = JSON.parse((await runCheck([
    "--component-package", platformPkgDir,
    "--domain-component-package", domainPkgDir,
  ])).stdout);
  assert.deepEqual(bothSupplied, { status: "valid", version, typeTableChecked: true, unchecked: [] });

  // Unconfirmed imported reference in delivery.packages is rejected.
  await json(appDir, "application.json", {
    declaration: { names: { en: "Sales" }, descriptions: {}, icon: "app-window", groups: [] },
    entry: { path: "/applications/app-sales", renderer: "panels" },
    initialOpenEntryIds: ["main"],
    panelUses: [{ id: "main", pageKey: "app-sales:main", path: "/applications/app-sales/main", names: { en: "Sales" }, panelId: "report" }],
    delivery: { panels: ["report"], projections: ["sales"], packages: ["charts", "unconfirmed:domain-package:charts"], agents: [], skills: [] },
  });
  await assert.rejects(
    runCheck(["--component-package", platformPkgDir, "--domain-component-package", domainPkgDir]),
    error => error.stderr.includes("unconfirmed imported reference"),
  );

  // Legitimate platform packages named "unconfirmed" (`unconfirmed:Pie`) and "domain-package" (`domain-package:Pie`) pass without false positives.
  const unconfirmedNamedPkg = join(root, "unconfirmed-pkg");
  const domainNamedPkg = join(root, "domain-named-pkg");
  const edgeAppDir = join(root, "edge-app");
  await Promise.all([
    mkdir(unconfirmedNamedPkg, { recursive: true }),
    mkdir(domainNamedPkg, { recursive: true }),
    mkdir(join(edgeAppDir, "panels/report"), { recursive: true }),
    mkdir(join(edgeAppDir, "projections"), { recursive: true }),
  ]);
  await Promise.all([
    json(unconfirmedNamedPkg, "package.json", {
      name: "unconfirmed", version: "1.0.0", author: "Platform",
      ontomato: { components: "components.json", entries: { "unconfirmed/pie": "pie.js" } },
    }),
    json(unconfirmedNamedPkg, "components.json", [{
      componentId: "unconfirmed:Pie", module: "unconfirmed/pie", exportName: "Pie",
      role: "presentation", meaning: "Platform pie from package named unconfirmed",
      data: { rows: { results: ["panelRecordQuery"], required: true } },
      ports: { props: [], events: [], slots: [] },
    }]),
    json(domainNamedPkg, "package.json", {
      name: "domain-package", version: "1.0.0", author: "Platform",
      ontomato: { components: "components.json", entries: { "domain-package/pie": "pie.js" } },
    }),
    json(domainNamedPkg, "components.json", [{
      componentId: "domain-package:Pie", module: "domain-package/pie", exportName: "Pie",
      role: "presentation", meaning: "Platform pie from package named domain-package",
      data: { rows: { results: ["panelRecordQuery"], required: true } },
      ports: { props: [], events: [], slots: [] },
    }]),
    json(edgeAppDir, "application.json", {
      declaration: { names: { en: "Edge" }, descriptions: {}, icon: "app-window", groups: [] },
      entry: { path: "/applications/app-edge", renderer: "panels" },
      initialOpenEntryIds: ["main"],
      panelUses: [{ id: "main", pageKey: "app-edge:main", path: "/applications/app-edge/main", names: { en: "Edge" }, panelId: "report" }],
      delivery: { panels: ["report"], projections: ["p1", "p2"], packages: ["unconfirmed", "domain-package"], agents: [], skills: [] },
    }),
    json(edgeAppDir, "panels/report/panel.json", {
      name: "Report", description: "", visibility: "domain",
      manifest: {
        components: {},
        state: {},
        members: { p1: { target: { projectionId: "p1" } }, p2: { target: { projectionId: "p2" } } },
      },
    }),
    writeFile(join(edgeAppDir, "panels/report/panel.html"), `<projection slot="p1"></projection><projection slot="p2"></projection>\n`),
    json(edgeAppDir, "projections/p1.json", {
      name: "P1", description: "", visibility: "domain",
      componentId: "unconfirmed:Pie", inputs: {}, outputs: {}, config: {}, operations: {},
      data: { rows: { source: { type: { kind: "ObjectType", id: "Order" } }, read: "query", params: {} } },
    }),
    json(edgeAppDir, "projections/p2.json", {
      name: "P2", description: "", visibility: "domain",
      componentId: "domain-package:Pie", inputs: {}, outputs: {}, config: {}, operations: {},
      data: { rows: { source: { type: { kind: "ObjectType", id: "Order" } }, read: "query", params: {} } },
    }),
  ]);
  const edgeRes = JSON.parse((await run(process.execPath, [
    "--import", "./packages/contracts/node_modules/tsx/dist/loader.mjs",
    "skills/en/ontoplato-panel-builder/scripts/ontomato.mjs",
    "panel", "check", edgeAppDir, "--sdk-dir", sdk, "--type-table", join(root, "types.json"),
    "--component-package", unconfirmedNamedPkg,
    "--component-package", domainNamedPkg,
  ], { cwd: repo, env: { ...process.env, ONTOMATO_WORKBENCH_URL: "http://127.0.0.1:1" } })).stdout);
  assert.deepEqual(edgeRes, { status: "valid", version, typeTableChecked: true, unchecked: [] });
});

test("component list queries GET /api/component-catalogue with search and pagination parameters", async t => {
  const seen = [];
  const server = createServer((req, res) => {
    seen.push({ method: req.method, url: req.url });
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({
      items: [
        {
          source: "platform-package",
          componentId: "charts:Pie",
          packageRef: "charts",
          label: "charts:Pie",
          declaration: { componentId: "charts:Pie", module: "charts", exportName: "Pie", role: "presentation", meaning: "Pie", ports: { props: [], events: [], slots: [] } },
        },
        {
          source: "domain-package",
          componentId: "domain-package:charts:Pie",
          packageRef: "domain-package:charts",
          label: "charts:Pie",
          declaration: { componentId: "charts:Pie", module: "charts", exportName: "Pie", role: "presentation", meaning: "Local pie", ports: { props: [], events: [], slots: [] } },
        },
      ],
      total: 2,
    }));
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  t.after(() => new Promise(resolve => server.close(resolve)));
  const { port } = server.address();

  const result = await run(process.execPath, [
    "skills/en/ontoplato-panel-builder/scripts/ontomato.mjs",
    "component", "list", "--search", "Pie", "--offset", "0", "--limit", "50",
  ], {
    cwd: repo,
    env: {
      ...process.env,
      ONTOMATO_URL: `http://127.0.0.1:${port}`,
      ONTOMATO_API_KEY: "test-key",
    },
  });
  assert.deepEqual(seen, [{ method: "GET", url: "/api/component-catalogue?search=Pie&offset=0&limit=50" }]);
  const payload = JSON.parse(result.stdout);
  assert.equal(payload.total, 2);
  assert.deepEqual(payload.items.map(item => item.componentId), ["charts:Pie", "domain-package:charts:Pie"]);
});

import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile, copyFile, readdir } from "node:fs/promises";
import { join } from "node:path";

const [receiptPath, directory, appId] = process.argv.slice(2);
if (!receiptPath || !directory || !/^app-[a-zA-Z0-9-]+$/.test(appId ?? ""))
  throw new Error("Usage: node assemble.mjs install-receipt.json output-directory app-id");
const receipt = JSON.parse(await readFile(receiptPath, "utf8"));
if (!receipt.domainId || receipt.version !== 1) throw new Error("Expected a Taxis installation receipt");

await mkdir(directory, { recursive: true });
if ((await readdir(directory)).length)
  throw new Error("Choose an empty destination for this application revision");
const path = "/applications/" + appId + "/projects";
const name = "opc-projects";
const panelDirectory = join(directory, "panels", name);
await mkdir(join(directory, "projections"), { recursive: true });
await mkdir(panelDirectory, { recursive: true });
const json = (file, obj) => writeFile(file, JSON.stringify(obj, null, 2) + "\n");
const label = (zh, en) => ({ "zh-CN": zh, en });
await json(join(directory, "application.json"), {
  entry: { path, renderer: "panels" },
  declaration: {
    names: label("OPC 项目协作", "OPC Projects"),
    descriptions: label("目标、工作和成果验收", "Goals, work and acceptance"),
    icon: "app-window",
    groups: [],
  },
  panelUses: [
    {
      id: name,
      pageKey: name,
      panelId: name,
      path,
      pageComposer: "none",
      names: label("项目工作台", "Projects"),
    },
  ],
  initialOpenEntryIds: [],
});
const filters = { kind: "json" };
const table = (key) => "taxis_" + key + "_v1";
const object = (key) => ({ kind: "object", objectType: table(key) });
const state = {
  project: { type: object("project"), deepLink: true },
  plan: { type: object("plan_version") },
  projectFilter: { type: filters },
  planFilter: { type: filters },
};
const members = {};
function idFor(slot) {
  const bytes = createHash("sha256")
    .update("taxis-opc/1/" + receipt.domainId + "/" + appId + "/" + slot)
    .digest();
  bytes[6] = (bytes[6] & 15) | 80;
  bytes[8] = (bytes[8] & 63) | 128;
  return bytes
    .subarray(0, 16)
    .toString("hex")
    .replace(/^(.{8})(.{4})(.{4})(.{4})(.+)$/, "$1-$2-$3-$4-$5");
}
async function projection(slot, component, body, inputs = {}, outputs = {}) {
  const projectionId = idFor(slot);
  await json(join(directory, "projections", projectionId + ".json"), {
    componentId: "@ontomato/sdk:" + component,
    name: "OPC " + slot,
    description: "OPC " + slot,
    visibility: "domain",
    inputs: {},
    outputs: {},
    ...body,
  });
  members[slot] = { target: { projectionId }, inputs, outputs };
}
function query(key, filtered) {
  const id = table(key);
  if (!receipt.classes.includes(id)) throw new Error("Missing " + id);
  return {
    source: { type: { kind: "ObjectType", id } },
    read: "query",
    params: filtered ? { filters: { input: "filters" } } : {},
  };
}
const { lists, fields, goalOptions } = JSON.parse(
  await readFile(new URL("views.json", import.meta.url), "utf8"),
);
const messages = { "zh-CN": {}, en: {} };
for (const [key, zh] of Object.entries(fields)) {
  messages["zh-CN"]["field." + key] = zh;
  messages.en["field." + key] = key.replaceAll("_", " ");
}
for (const [slot, [key, columns]] of Object.entries(lists)) {
  const filter = slot === "projects" ? null : slot === "work" ? "planFilter" : "projectFilter";
  const selection = slot === "projects" ? "project" : slot === "plans" ? "plan" : null;
  const ports = selection ? { selected: object(key) } : {};
  const wire = selection ? { selected: { state: selection } } : {};
  await projection(
    slot,
    "ObjectList",
    {
      inputs: { ...ports, ...(filter ? { filters } : {}) },
      outputs: ports,
      data: { rows: query(key, !!filter) },
      config: {
        layout: "table",
        fallbackToFirst: !!selection,
        columns: columns
          .split(" ")
          .map((key) => ({
            key,
            labelKey: "field." + key,
            minWidth: ["title", "objective", "dependencies", "content"].includes(key) ? 200 : 108,
          })),
      },
    },
    { ...wire, ...(filter ? { filters: { state: filter } } : {}) },
    wire,
  );
}
await projection(
  "graph",
  "RecordGraph",
  {
    inputs: { filters },
    data: { nodes: query("graph", true), edges: query("graph_edge", true) },
    config: {
      edgeEnds: { source: "/producer_plan_work_id", target: "/consumer_plan_work_id" },
      layout: "relations",
      nodeCategory: "/status",
      categories: [
        "planned",
        "assigned",
        "working",
        "reviewing",
        "fulfilled",
        "superseded",
        "draft",
        "proposed",
        "rejected",
      ],
      categoryLabels: {
        planned: "待派发",
        assigned: "已委派",
        working: "执行中",
        reviewing: "验收中",
        fulfilled: "完成",
        superseded: "历史版本",
        draft: "草稿",
        proposed: "待批准",
        rejected: "已退回",
      },
      showCategoryLegend: true,
    },
  },
  { filters: { state: "planFilter" } },
);
const metricId = receipt.metrics[table("goal_evaluation")];
if (!metricId) throw new Error("Missing goal metric");
await projection("metrics", "MetricTable", {
  data: {
    result: {
      source: { object: { literal: { className: "platform:MetricView", primaryKey: metricId } } },
      read: "result",
      params: {},
    },
  },
  config: { allowZoom: true, title: "目标评估" },
});
const operations = JSON.parse(await readFile(new URL("operations.json", import.meta.url), "utf8"));
for (const [command] of Object.entries(operations)) {
  const actionId = receipt.actions[command];
  if (!actionId) throw new Error("Missing action " + command);
  const create = command === "CreateProject";
  await projection(
    command,
    "OperationButton",
    {
      inputs: create ? {} : { target: object("project") },
      operations: {
        apply: {
          operation: { kind: "Action", id: actionId },
          ...(create ? {} : { target: { input: "target" } }),
        },
      },
      config: { operation: "apply" },
    },
    create ? {} : { target: { state: "project" } },
  );
}
await json(join(panelDirectory, "panel.json"), {
  name: "OPC 项目工作台",
  description: "项目规划、执行与成果验收",
  visibility: "domain",
  manifest: { state, members },
  content: { messages },
});
const code = await readFile(new URL("panel.mjs", import.meta.url), "utf8");
await writeFile(
  join(panelDirectory, "panel.mjs"),
  code
    .replace(/\/\* OPERATIONS \*\/\s*\{\}/, () => JSON.stringify(operations, null, 2))
    .replace(/\/\* GOAL_OPTIONS \*\/\s*\{\}/, () => JSON.stringify(goalOptions, null, 2)),
);
for (const file of ["panel.html", "panel.css"])
  await copyFile(new URL(file, import.meta.url), join(panelDirectory, file));

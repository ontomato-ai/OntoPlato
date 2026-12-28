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
const lists = {
  projects: ["project", "title status rev owner_id"],
  goals: ["goal", "objective kind due_at revision active"],
  plans: ["plan_version", "id plan_no status draft_revision content_digest effective_at"],
  work: ["graph", "work_key title assignee reviewer status dependencies criteria"],
  members: ["member_profile", "actor_id role skills load_percent capacity adapter agent_ref"],
  assignments: ["assignment", "id actor_id round status accept_by due_at"],
  deliveries: ["deliverable_revision", "id item_key revision_no submitted_by submitted_at"],
  reviews: ["review", "id title reviewer submitted_by item_key content"],
  issues: ["issue", "id owner_id assignment_id status created_at"],
  messages: ["message", "id sender recipient topic body pending"],
  decisions: ["decision", "actor_id kind verdict subject_id decided_at"],
  evidence: ["evidence", "evidence_key source_version verdict occurred_at valid_until"],
};
const fields = {
  id: "编号",
  title: "名称",
  status: "状态",
  rev: "项目版本",
  owner_id: "负责人",
  objective: "目标",
  kind: "类型",
  due_at: "截止时间",
  revision: "版本",
  active: "生效",
  plan_no: "计划版本",
  draft_revision: "草稿版本",
  content_digest: "计划摘要",
  effective_at: "生效时间",
  work_key: "工作编号",
  assignee: "责任人",
  reviewer: "验收人",
  dependencies: "前置输入",
  criteria: "验收标准",
  actor_id: "成员",
  role: "职责",
  skills: "技能",
  load_percent: "负载 (%)",
  capacity: "并发容量",
  adapter: "执行器",
  agent_ref: "智能体",
  round: "轮次",
  accept_by: "接单期限",
  item_key: "成果项",
  revision_no: "成果版本",
  submitted_by: "提交人",
  submitted_at: "提交时间",
  content: "成果正文",
  assignment_id: "委派编号",
  created_at: "创建时间",
  sender: "发件人",
  recipient: "收件人",
  topic: "主题",
  body: "内容",
  pending: "待回复",
  verdict: "结论",
  subject_id: "对象编号",
  decided_at: "决定时间",
  evidence_key: "证据",
  source_version: "来源版本",
  occurred_at: "发生时间",
  valid_until: "有效期",
};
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
  code.replace(/\/\* OPERATIONS \*\/\s*\{\}/, () => JSON.stringify(operations, null, 2)),
);
for (const file of ["panel.html", "panel.css"])
  await copyFile(new URL(file, import.meta.url), join(panelDirectory, file));

import { text } from "./text";
import { apiPost } from "@ontomato/platform-core/utils/api";
import { randomId } from "@ontomato/contracts/random-id";
import operations from "../../../../../services/taxis/opc/operations.json";
import views from "../../../../../services/taxis/opc/views.json";

export type Row = Record<string, string | number | null> & { id: string };
export type Access = { configured: boolean; installed: boolean; canInstall: boolean; actions: Record<string, string> };
export type Command = keyof typeof operations;

export const commands = operations as Record<Command, [string, string, Record<string, string>]>;
export const titles: Record<string, string> = {
  ...views.fields,
  project_id: "项目 ID",
  goal_id: "目标 ID",
  period_key: "期次",
  on_time: "按时完成",
};
const tables: Record<string, string[]> = {
  ...views.lists,
  edges: ["graph_edge", "producer_plan_work_id consumer_plan_work_id input_slot_key"],
  summary: ["goal_evaluation", "project_id goal_id period_key verdict on_time created_at"],
};
export const columns = (key: string) => tables[key][1].split(" ");

export async function loadAccess(): Promise<Access> {
  return apiPost("/taxis/access", {});
}

export async function install() {
  await apiPost("/taxis/install", {});
}

// Filter in the ontology query before paging. A domain-wide result capped at 200
// rows can otherwise hide a project's work or join unrelated plan versions.
export async function rows(key: string, scope: string, signal: AbortSignal) {
  const [name] = tables[key];
  const variable = "r";
  const field = ["work", "edges"].includes(key) ? "plan_version_id" : "project_id";
  const filtered = !["projects", "summary"].includes(key);
  if (filtered && !scope) return [];
  const object = {
    idx: 0,
    variable,
    class: "taxis_" + name + "_v1",
    ...(filtered ? { conditions: { properties: { field, operator: "=", value: scope } } } : {}),
  };
  const fields = [...new Set(["id", ...columns(key)])].map((field) => ({ variable, field, as: field }));
  const result: Row[] = [];
  const pageSize = 200;
  for (;;) {
    const step = {
      graph: { patterns: [{ objects: [object] }] },
      output: {
        to_user: true,
        fields,
        sort: { fields: [{ variable, field: "id", order: "asc" }] },
        limit: { offset: result.length, count: pageSize },
      },
    };
    const response = await apiPost("/ontology/query/execute-dsl", { dsl: { answer: { steps: [step] } } }, { signal });
    const page = response.data?.[0];
    const records: Row[] = page?.answer;
    if (
      !Array.isArray(records) ||
      response.truncated ||
      page.truncated ||
      records.some((r) => !r.id) ||
      (records.length && result.at(-1)?.id === records.at(-1)?.id)
    ) {
      throw new Error(text("查询结果不完整，请检查本体和字段权限"));
    }
    result.push(...records);
    if (records.length < pageSize) return result;
  }
}

export function payloadFor(command: Command, form: Record<string, string | boolean>) {
  const result: Record<string, unknown> = {};
  for (const [field, raw] of Object.entries(form)) {
    const [name, type] = field.split(":");
    const value = typeof raw === "string" ? raw.trim() : raw;
    if (value === "" && name !== "evidenceKey") throw new Error(text("请填写所有必填项"));
    if (type === "number") {
      if (!Number.isSafeInteger(Number(value))) throw new Error(text("请输入整数"));
      result[name] = Number(value);
    } else if (type === "list") {
      result[name] = String(value)
        .split(/[,，]/)
        .map((item) => item.trim())
        .filter(Boolean);
    } else if (type === "json") {
      try {
        result[name] = JSON.parse(String(value));
      } catch {
        throw new Error(text("请检查工作图 JSON 格式"));
      }
    } else result[name] = value;
  }
  if (command === "CreateProject")
    return {
      projectKey: result.projectKey,
      title: result.title,
      goal: { objective: result.objective, evidenceKey: result.evidenceKey || undefined },
    };
  if (command === "AskMember") result.topic = "question";
  return result;
}

export function commandSender() {
  let previous: { signature: string; id: string } | undefined;
  return async (id: string, command: Command, form: Record<string, string | boolean>, project?: Row) => {
    if (!id) throw new Error(text("当前用户无权执行此操作"));
    if (command !== "CreateProject" && !project?.rev) throw new Error(text("请刷新项目版本"));
    const input = {
      payload: JSON.stringify(payloadFor(command, form)),
      ...(command === "CreateProject" ? {} : { project_id: project!.id, expected_revision: String(project!.rev) }),
    };
    const signature = JSON.stringify([id, input]);
    if (previous?.signature !== signature) previous = { signature, id: randomId() };
    const commandId = previous.id;
    const response = await apiPost("/action/execute", { id, param: { ...input, command_id: commandId } });
    const receipt = JSON.parse(response.data.result).answer;
    if (receipt?.commandId !== commandId || !receipt.projectId) throw new Error(text("操作回执待确认，请刷新项目"));
    previous = undefined;
    return String(receipt.projectId);
  };
}

export function workGraph(work: Row[], links: Row[]) {
  const ids = new Set(work.map((row) => row.id));
  const edges = links
    .map((row) => ({
      id: row.id,
      source: String(row.producer_plan_work_id),
      target: String(row.consumer_plan_work_id),
      tone: "accent" as const,
    }))
    .filter((edge) => ids.has(edge.source) && ids.has(edge.target));
  const parents = new Map<string, string[]>();
  for (const edge of edges) {
    if (!parents.has(edge.target)) parents.set(edge.target, []);
    parents.get(edge.target)!.push(edge.source);
  }
  const levels = new Map<string, number>();
  // Drafts may contain a cycle before proposal. Give those nodes a stable final column.
  const pending = new Set(ids);
  let level = 0;
  while (pending.size) {
    const ready = [...pending].filter((id) => parents.get(id)?.every((p) => levels.has(p)) ?? true);
    for (const id of ready.length ? ready : pending) {
      levels.set(id, level);
      pending.delete(id);
    }
    level++;
  }
  const heights = new Map<number, number>();
  const nodes = work.map((row) => {
    const col = levels.get(row.id)!;
    const line = heights.get(col) ?? 0;
    heights.set(col, line + 1);
    return {
      id: row.id,
      label: [row.work_key, row.title].filter(Boolean).join(" · "),
      title: [row.work_key, row.title].filter(Boolean).join(" · "),
      tone: row.status === "assigned" ? ("accent" as const) : ("default" as const),
      x: col * 205 + 26,
      y: line * 96 + 24,
    };
  });
  const max = Math.max(0, ...heights.values());
  for (const node of nodes) node.y += (max - heights.get(levels.get(node.id)!)!) * 48;
  return { nodes, edges };
}

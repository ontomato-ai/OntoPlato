import { text } from "./text";
import {
  principalDirectoryResponseSchema,
  type PrincipalDirectoryRequest,
} from "@ontomato/contracts/principal-directory";
import { apiPost } from "@ontomato/platform-core/utils/api";
import { randomId } from "@ontomato/contracts/random-id";
import operations from "../../../../../services/taxis/opc/operations.json";
import views from "../../../../../services/taxis/opc/views.json";

export type Row = Record<string, string | number | null> & { id: string };
export type Access = { configured: boolean; installed: boolean; canInstall: boolean; actions: Record<string, string> };
export type Command = keyof typeof operations;
type Action = Command | "RetryExecution" | "RequestDraft" | "AcknowledgeAssignment";

export const commands = operations as Record<Command, [string, string, Record<string, string>]>;
export const titles: Record<string, string> = {
  ...views.fields,
  project_id: "项目",
  work_id: "工作",
  task: "工作",
  subject_id: "决策对象",
  assignment_id: "关联工作",
  sent_at: "发送时间",
  proposer_id: "提议人",
  goal_id: "目标",
  period_key: "期次",
  on_time: "按时完成",
  starts_at: "开始时间",
  ends_at: "结束时间（不含）",
  effect_key: "业务操作",
  review_due_at: "复查期限",
  effect_outcome: "核实结论",
  evidence_ref: "凭据编号",
  resolution: "核实说明",
  review_actor: "复查人",
  review_reason: "复查理由",
  follow_up_at: "下次复查",
  quantity: "贡献数量",
  unit: "计量单位",
};
export type Records = Record<string, Row[]>;
export function returnedAssignments(data: Records) {
  const latest = new Map<string, Row>();
  for (const version of data.deliveries ?? []) {
    if (!version.assignment_id) continue;
    const key = JSON.stringify([version.assignment_id, version.item_key]);
    if (Number(version.revision_no) > Number(latest.get(key)?.revision_no ?? 0)) latest.set(key, version);
  }
  const returned = new Set(
    data.decisions?.filter((d) => d.kind === "acceptance" && d.verdict === "rework").map((d) => d.subject_id),
  );
  return new Set([...latest.values()].filter((v) => returned.has(v.id)).map((v) => String(v.assignment_id)));
}
const tables: Record<string, string[]> = {
  ...views.lists,
  control: [
    "goal_control",
    "criterion evidence_key target_quantity unit late_policy review_actor review_condition follow_up_at risk_at expiry_at",
  ],
  periods: ["goal_period", "goal_id period_key starts_at ends_at"],
  effects: ["effect_review", "title effect_key round owner_id review_due_at"],
  effectDecisions: [
    "effect_decision",
    "title effect_key round effect_outcome evidence_ref resolution actor_id decided_at execution_id can_retry",
  ],
  evaluations: ["goal_evaluation", "goal_id period_key verdict on_time created_at"],
  contributions: ["goal_contribution", "goal_id period_key quantity unit"],
  bindings: ["evidence_binding", "decision_id evidence_id"],
  history: ["graph", "work_key work_id title plan_no plan_status"],
  goalNames: ["goal", "objective project_id"],
  edges: ["graph_edge", "producer_plan_work_id consumer_plan_work_id input_slot_key"],
  summary: ["goal_evaluation", "project_id goal_id period_key verdict on_time created_at"],
};
const extra: Record<string, string[]> = {
  history: ["status", "criteria", "reviewer"],
  control: ["review_reason"],
  projects: ["project_key"],
  plans: ["proposer_id"],
  assignments: ["work_id", "origin_plan_work_id"],
  deliveries: ["work_id", "assignment_id"],
  messages: ["assignment_id", "sent_at"],
  reviews: ["revision_no", "assignment_id", "digest"],
};
const displayed: Record<string, string[]> = {
  effectDecisions: [
    "title",
    "effect_key",
    "round",
    "effect_outcome",
    "evidence_ref",
    "resolution",
    "actor_id",
    "decided_at",
  ],
  plans: ["plan_no", "status", "proposer_id", "draft_revision", "effective_at"],
  assignments: ["task", "actor_id", "round", "status", "accept_by", "due_at"],
  deliveries: ["task", "item_key", "revision_no", "submitted_by", "submitted_at"],
  reviews: ["title", "submitted_by", "revision_no", "item_key", "reviewer", "content"],
  messages: ["assignment_id", "sender", "recipient", "topic", "body", "pending", "sent_at"],
};
export const columns = (key: string) => displayed[key] ?? tables[key][1].split(" ").filter((f) => f !== "id");

export async function directory(request: PrincipalDirectoryRequest, signal: AbortSignal) {
  const response = await apiPost("/platform/identity/principals", request, { signal });
  return principalDirectoryResponseSchema.parse(response).options;
}

export async function resolveMembers(records: Records, signal: AbortSignal) {
  const ids = new Set<string>();
  const fields = [
    "review_actor",
    "owner_id",
    "actor_id",
    "proposer_id",
    "assignee",
    "reviewer",
    "submitted_by",
    "sender",
    "recipient",
  ];
  for (const row of Object.values(records).flat()) {
    for (const field of fields) if (row[field]) ids.add(String(row[field]));
    if (row.verdict && ["reassign", "delegate"].includes(String(row.kind))) ids.add(String(row.verdict));
  }
  const members = new Map<string, string>();
  const requested = [...ids];
  for (let i = 0; i < requested.length; i += 100) {
    const found = await directory({ kind: "member", ids: requested.slice(i, i + 100) }, signal);
    for (const member of found) members.set(member.id, member.name);
  }
  return members;
}

export async function loadAccess(): Promise<Access> {
  return apiPost("/taxis/access", {});
}

export async function install() {
  await apiPost("/taxis/install", {});
}

// Filter in the ontology query before paging. A domain-wide result capped at 200
// rows can otherwise hide a project's work or join unrelated plan versions.
export async function rows(key: string, scope: string, signal: AbortSignal): Promise<Row[]> {
  const base = tables[key][1].split(" ");
  if (extra[key]) {
    try {
      return await queryRows(key, scope, signal, [...base, ...extra[key]]);
    } catch (error) {
      // Field policies can allow the base columns while restricting optional details.
      const status = error instanceof Error && "status" in error ? error.status : undefined;
      if (signal.aborted || (status !== 400 && status !== 403 && status !== 404)) throw error;
    }
  }
  return queryRows(key, scope, signal, base);
}
async function queryRows(key: string, scope: string, signal: AbortSignal, requested: string[]) {
  const [name] = tables[key];
  const variable = "r";
  const field = ["work", "edges"].includes(key) ? "plan_version_id" : "project_id";
  const filtered = !["projects", "summary", "goalNames"].includes(key);
  if (filtered && !scope) return [];
  const object = {
    idx: 0,
    variable,
    class: "taxis_" + name + "_v1",
    ...(filtered ? { conditions: { properties: { field, operator: "=", value: scope } } } : {}),
  };
  const fields = [...new Set(["id", ...requested])].map((field) => ({ variable, field, as: field }));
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

type Form = Record<string, string | boolean>;
export function byPeriod(kind: unknown) {
  return kind === "periodic" || kind === "continuous";
}

export function goalFieldVisible(command: Action, field: string, form: Form) {
  if (command !== "CreateProject" && command !== "ReviseGoal") return true;
  switch (field) {
    case "dueAt":
    case "latePolicy":
      return form.kind === "deadline";
    case "evidenceKey":
      return (
        !byPeriod(form.kind) &&
        (form.criterion === "evidence" ||
          form.criterion === "combined" ||
          (!("criterion" in form) && !!form.evidenceKey))
      );
    case "targetQuantity":
    case "unit":
      return form.criterion === "quantity" || form.criterion === "combined";
    default:
      return true;
  }
}

export function payloadFor(command: Action, form: Form) {
  if (command === "RetryExecution") {
    const { executionId, reason, confirmedNoEffect } = form;
    if (!executionId || typeof reason !== "string" || !reason.trim() || confirmedNoEffect !== true)
      throw new Error(text("请填写所有必填项"));
    return { executionId, reason: reason.trim(), confirmedNoEffect };
  }
  const result: Record<string, unknown> = {};
  for (const [field, raw] of Object.entries(form)) {
    const [name, type] = field.split(":");
    const value = typeof raw === "string" ? raw.trim() : raw;
    if (!goalFieldVisible(command, name, form)) continue;
    if (name === "periodKey" && value === "" && command !== "DefinePeriod") continue;
    if (name === "validUntil" && value === "") continue;
    if (value === "") throw new Error(text("请填写所有必填项"));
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
  if (command === "CreateProject" || command === "ReviseGoal") {
    const { projectKey, title, reason, ...goal } = result;
    if (byPeriod(goal.kind) && !["evidence", "combined"].includes(String(goal.criterion)))
      throw new Error(text("周期和持续目标须按期提供业务证据"));
    if (goal.criterion && (!goal.kind || !goal.objective)) throw new Error(text("请填写所有必填项"));
    if ((goal.criterion === "evidence" || goal.criterion === "combined") && !byPeriod(goal.kind) && !goal.evidenceKey)
      throw new Error(text("请填写所有必填项"));
    if (goal.kind === "deadline" && (!goal.dueAt || !goal.latePolicy)) throw new Error(text("请填写所有必填项"));
    return command === "CreateProject" ? { projectKey, title, goal } : { goal, reason };
  }
  if (command === "AskMember") result.topic = "question";
  if (command === "ResolveIssue" && "outcome" in result) {
    const { issueId, resolution, outcome, evidenceRef } = result;
    if (!issueId || !resolution || !evidenceRef || !["occurred", "not_occurred"].includes(String(outcome)))
      throw new Error(text("请填写所有必填项"));
    return { issueId, resolution, effect: { outcome, evidenceRef } };
  }
  return result;
}

export type CommandReceipt = Record<string, unknown>;
export function commandSender(onReceipt?: (receipt: CommandReceipt) => void) {
  let previous: { signature: string; id: string } | undefined;
  return async (id: string, command: Action, form: Form, project?: Row, turnId?: string) => {
    if (!id) throw new Error(text("当前用户无权执行此操作"));
    if (command !== "CreateProject" && !project?.rev) throw new Error(text("请刷新项目版本"));
    const input = {
      payload: JSON.stringify(payloadFor(command, form)),
      ...(command === "CreateProject" ? {} : { project_id: project!.id, expected_revision: String(project!.rev) }),
    };
    const signature = JSON.stringify([id, input, turnId]);
    if (previous?.signature !== signature) previous = { signature, id: turnId ?? randomId() };
    const commandId = previous.id;
    const response = await apiPost("/action/execute", { id, param: { ...input, command_id: commandId } });
    const receipt = JSON.parse(response.data.result).answer;
    if (receipt?.commandId !== commandId || !receipt.projectId) throw new Error(text("操作回执待确认，请刷新项目"));
    previous = undefined;
    onReceipt?.(receipt);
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

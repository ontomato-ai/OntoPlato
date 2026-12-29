import type { Command, Records, Row } from "./projects";
import { text } from "./text";
import views from "../../../../../services/taxis/opc/views.json";
import { byPeriod } from "./projects";
import { currentWorkbenchLocale } from "@ontomato/platform-core/i18n";

const roles = {
  owner: "项目负责人",
  pm: "项目经理",
  worker: "执行人",
  reviewer: "验收人",
  observer: "观察员",
  coordinator: "协调人",
};
const observations = { satisfied: "已达成", unsatisfied: "未达成", unknown: "待核实" };
const effectOutcomes = { occurred: "已发生", not_occurred: "未发生" };
const labels: Record<string, Record<string, string>> = {
  effect_outcome: effectOutcomes,
  role: roles,
  criterion: views.goalOptions.criterion,
  late_policy: views.goalOptions.latePolicy,
  review_condition: {
    review: "经理复查中",
    wait: "等待复查",
    escalated: "已转负责人",
    limit: "自主额度已用完",
    closure: "待负责人结项",
    approval: "待负责人批准",
    work: "跟进工作进展",
    criteria: "待确认判据",
  },
  status: {
    planning: "规划中",
    active: "生效中",
    paused: "已暂停",
    closed: "已关闭",
    terminated: "已终止",
    draft: "草稿",
    proposed: "待批准",
    rejected: "已退回",
    superseded: "历史版本",
    planned: "待派发",
    assigned: "已委派",
    working: "执行中",
    reviewing: "验收中",
    fulfilled: "已完成",
    cancelled: "已取消",
    issued: "待接单",
    acknowledged: "已接单",
    in_progress: "进行中",
    submitted: "已提交",
    revoked: "已撤销",
    open: "待处理",
  },
  kind: {
    ...views.goalOptions.kind,
    plan: "计划审批",
    goal: "目标评估",
    acceptance: "成果验收",
    goal_change: "目标变更",
    revocation: "撤销验收",
    execution: "工作执行",
    delegate: "委派",
    delegation: "委派",
    reassign: "改派",
    withdraw: "撤回委派",
    autonomy: "自主推进",
    steering: "进度调整",
    coordination: "协调",
  },
  verdict: {
    ...effectOutcomes,
    ...observations,
    approved: "已批准",
    rejected: "已退回",
    accepted: "已通过",
    rework: "退回返工",
    revoked: "已撤销",
    resolved: "已解决",
    issued: "已发出",
    enabled: "已开启",
    disabled: "已停用",
    owner_required: "需负责人批准",
    retry: "重试",
    wait: "等待",
    ask: "提问",
    escalate: "升级处理",
    reassign: "改派",
    replan: "重新规划",
    investigate: "发起调查",
  },
  topic: { question: "提问", supplement: "补充材料", assistance: "请求协助", objection: "异议", reminder: "提醒" },
  pending: { "0": "无需回复", "1": "待回复", true: "待回复", false: "无需回复" },
  active: { "0": "否", "1": "是", true: "是", false: "否" },
  on_time: { "0": "否", "1": "是", true: "是", false: "否" },
};

export function translated(field: string, value: unknown) {
  const group = labels[field];
  if (value === null || value === undefined || value === "") return "—";
  return text(group && Object.hasOwn(group, String(value)) ? group[String(value)] : "其他");
}

const memberFields = [
  "review_actor",
  "actor_id",
  "owner_id",
  "proposer_id",
  "assignee",
  "reviewer",
  "submitted_by",
  "sender",
  "recipient",
];
const dates = [
  "starts_at",
  "ends_at",
  "follow_up_at",
  "review_due_at",
  "risk_at",
  "expiry_at",
  "due_at",
  "effective_at",
  "accept_by",
  "submitted_at",
  "created_at",
  "occurred_at",
  "valid_until",
  "decided_at",
  "sent_at",
];
function timestamp(raw: string) {
  const date = new Date(raw.includes(":") ? raw.replace(" ", "T").replace(/([+-]\d\d)$/, "$1:00") : raw);
  if (!Number.isFinite(date.getTime())) return raw;
  return date.toLocaleString(currentWorkbenchLocale(), { dateStyle: "medium", timeStyle: "short" });
}

export function presentation(data: Records, projects: Row[], members: Map<string, string>) {
  const byId = (rows: Row[] = []) => new Map(rows.map((row) => [row.id, row]));
  const plans = byId(data.plans),
    goals = byId(data.goals ?? data.goalNames),
    deliveries = byId(data.deliveries);
  const projectsById = byId(projects),
    assignments = byId(data.assignments),
    issues = byId(data.issues);
  const history = byId(data.history);
  const latest = new Map<string, Row>();
  for (const row of history.values()) {
    const work = String(row.work_id);
    if (row.work_id && Number(row.plan_no) > Number(latest.get(work)?.plan_no ?? 0)) latest.set(work, row);
  }
  const collisions = new Set<string>(),
    seen = new Set<string>();
  for (const name of members.values()) {
    if (seen.has(name)) collisions.add(name);
    seen.add(name);
  }
  const person = (id: unknown) => {
    if (!id) return "—";
    const name = members.get(String(id));
    if (!name || name === String(id)) return text("成员不可用");
    return collisions.has(name) ? name + " · " + String(id).slice(-6) : name;
  };
  const task = (row?: Row) => {
    if (!row) return text("未关联");
    const link = assignments.get(String(row.assignment_id)) ?? row;
    // An old assignment keeps the title and version it was issued against.
    const node = link.origin_plan_work_id
      ? history.get(String(link.origin_plan_work_id))
      : latest.get(String(link.work_id));
    if (!node) return text("工作") + " · " + person(link.actor_id ?? row.submitted_by ?? row.owner_id ?? row.sender);
    return [node.work_key, node.title].filter(Boolean).join(" · ");
  };
  const issue = (row: Row) =>
    [
      row.assignment_id ? task(row) : text("待处理事项"),
      person(row.owner_id),
      row.created_at && timestamp(String(row.created_at)),
    ]
      .filter(Boolean)
      .join(" · ");
  const subject = (row: Row) => {
    const id = String(row.subject_id);
    const plan = plans.get(id);
    if (plan) return text("计划") + " " + plan.plan_no;
    const delivery = deliveries.get(id);
    if (delivery) return task(delivery) + " · " + text("版本") + " " + delivery.revision_no;
    const assignment = assignments.get(id);
    if (assignment) return task(assignment) + " · " + text("轮次") + " " + assignment.round;
    const item = issues.get(id);
    if (item) return issue(item);
    const work = latest.get(id);
    return goals.get(id)?.objective ?? projectsById.get(id)?.title ?? work?.title ?? translated("kind", row.kind);
  };
  function cell(row: Row, field: string): string {
    const value = row[field];
    if (field === "task") return task(row);
    if (value == null || value === "") return "—";
    if (memberFields.includes(field)) return person(value);
    if (field === "subject_id") return String(subject(row));
    if (field === "project_id") return String(projectsById.get(String(value))?.title ?? text("未关联"));
    if (field === "goal_id") return String(goals.get(String(value))?.objective ?? text("未关联"));
    if (field === "assignment_id") return task(row);
    if (field === "verdict" && ["delegate", "reassign"].includes(String(row.kind))) return person(value);
    if (Object.hasOwn(labels, field)) return translated(field, value);
    if (field === "period_key" && value === "once") return text("单次");
    if (field === "item_key" && value === "result") return text("默认成果");
    if (dates.includes(field)) return timestamp(String(value));
    if (field === "agent_ref" && /^(?:[0-9a-f]{8}-[0-9a-f-]{27}|\d{12,})$/i.test(String(value))) return text("已绑定");
    return String(value);
  }
  return { cell, person, task, issue };
}

export type Choice = { value: string; label: string };
export const formLabels: Record<string, string> = {
  actor: "成员",
  pm: "项目经理",
  recipient: "收件人",
  assignmentId: "工作任务",
  revisionId: "待验收成果",
  messageId: "待回复消息",
  issueId: "待处理事项",
  verdict: "结论",
  draftId: "计划版本",
  planId: "计划版本",
};
export const automaticFields = new Set(["contentDigest", "draftRevision:number", "round:number"]);
export function choices(command: Command, data: Records, display: ReturnType<typeof presentation>, me?: string) {
  const result: Record<string, Choice[]> = {};
  const options = (entries: Record<string, string>) =>
    Object.entries(entries).map(([value, label]) => ({ value, label: text(label) }));
  result.role = options(roles).filter((o) => o.value !== "owner");
  result.verdict = options(observations);
  if (command === "CreateProject" || command === "ReviseGoal") {
    for (const [key, values] of Object.entries(views.goalOptions)) result[key] = options(values);
  }
  const current = data.goals?.find((g) => Number(g.active) === 1);
  if (
    current &&
    byPeriod(current.kind) &&
    ["EvaluateGoal", "RecordContribution"].includes(command) &&
    data.periods?.length
  ) {
    result.periodKey = data.periods
      .filter((row) => row.goal_id === current.id)
      .map((row) => ({
        value: String(row.period_key),
        label: [row.period_key, display.cell(row, "starts_at"), display.cell(row, "ends_at")].join(" · "),
      }));
  }
  const members = (roleFilter: string[], except?: string) => {
    const users = new Map<string, Choice>();
    for (const row of data.members ?? []) {
      const id = String(row.actor_id);
      if (!row.actor_id || id === except || !roleFilter.includes(String(row.role))) continue;
      const label = display.person(id);
      if (label === text("成员不可用")) continue;
      users.set(id, { value: id, label: label + " · " + translated("role", row.role) });
    }
    return [...users.values()];
  };
  const participants = ["worker", "owner", "pm", "reviewer", "coordinator"];
  result.recipient = members(participants, me);
  result.pm = members(["pm"]);
  if (command === "SavePlanDraft") {
    result.workers = members(["owner", "pm", "worker"]);
    result.reviewers = members(["owner", "pm", "reviewer"]);
  }
  const workers = ["worker", "owner", "pm"];
  const allowedRoles = command === "SetRuntimeBinding" ? [...workers, "reviewer"] : participants;
  result.actor = members(command === "ReassignWork" ? workers : allowedRoles);
  result.item = [{ value: "result", label: text("默认成果") }];
  const eligible = (row: Row) => {
    if (command === "StartWork")
      return (!me || row.actor_id === me) && ["issued", "acknowledged"].includes(String(row.status));
    if (command === "SubmitDeliverable")
      return (!me || row.actor_id === me) && ["in_progress", "acknowledged"].includes(String(row.status));
    if (command === "ReportBlocker" && me && row.actor_id !== me) return false;
    return !["closed", "revoked"].includes(String(row.status));
  };
  result.assignmentId = (data.assignments ?? []).filter(eligible).map((row) => ({
    value: row.id,
    label: [
      display.task(row),
      display.person(row.actor_id),
      text("轮次") + " " + row.round,
      translated("status", row.status),
    ].join(" · "),
  }));
  result.revisionId = (data.reviews ?? [])
    .filter((r) => !me || r.reviewer === me)
    .map((row) => ({
      value: row.id,
      label: [
        row.title,
        display.cell(row, "item_key"),
        display.person(row.submitted_by),
        row.revision_no && text("版本") + " " + row.revision_no,
      ]
        .filter(Boolean)
        .join(" · "),
    }));
  result.messageId = (data.messages ?? [])
    .filter((r) => Number(r.pending) === 1 && (!me || r.recipient === me))
    .map((row) => ({
      value: row.id,
      label: [display.person(row.sender), display.cell(row, "sent_at"), row.body].join(" · "),
    }));
  result.issueId = (data.issues ?? [])
    .filter((row) => row.status === "open")
    .map((row) => ({ value: row.id, label: display.issue(row) }));
  for (const key of ["planId", "draftId"]) {
    result[key] = (data.plans ?? [])
      .filter((r) => r.status === (key === "planId" ? "proposed" : "draft"))
      .map((row) => ({
        value: row.id,
        label: text("计划") + " " + row.plan_no + " · " + translated("status", row.status),
      }));
  }
  for (const items of Object.values(result)) {
    const counts = new Map<string, number>();
    for (const item of items) counts.set(item.label, (counts.get(item.label) ?? 0) + 1);
    for (const item of items) if (counts.get(item.label)! > 1) item.label += " · " + item.value.slice(-6);
  }
  return result;
}

export function selectReference(form: Record<string, string | boolean>, key: string, value: string, data: Records) {
  form[key] = value;
  if (key === "kind" && byPeriod(value) && !["combined", "evidence"].includes(String(form.criterion)))
    form.criterion = "";
  if (key === "assignmentId") form["round:number"] = String(data.assignments?.find((a) => a.id === value)?.round ?? "");
  if (key === "planId") form.contentDigest = String(data.plans?.find((p) => p.id === value)?.content_digest ?? "");
  if (key === "draftId")
    form["draftRevision:number"] = String(data.plans?.find((p) => p.id === value)?.draft_revision ?? "");
}

// Only explicit @name references in task actor fields are resolved. Other JSON is user content.
export function planByName(source: string, members: Map<string, string>, roster: Row[]) {
  let plan;
  try {
    plan = JSON.parse(source);
  } catch {
    throw Error(text("请检查工作图 JSON 格式"));
  }
  for (const task of Array.isArray(plan?.tasks) ? plan.tasks : []) {
    for (const field of ["assignee", "reviewer"]) {
      const value = task?.[field];
      if (typeof value !== "string" || !value.startsWith("@")) continue;
      const ids = new Set(
        roster.filter((row) => members.get(String(row.actor_id)) === value.slice(1)).map((row) => row.actor_id),
      );
      if (ids.size !== 1) throw Error(text("工作图中的成员姓名不存在或不唯一"));
      task[field] = [...ids][0];
    }
  }
  return JSON.stringify(plan);
}

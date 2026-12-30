import type { Reply, Suggestion } from "./conversation";
import { memberDefault, projectResources, resourceFor, type Resource } from "./execution";
import { resolveMembers, returnedAssignments, rows, type Row } from "./projects";
import { text } from "./text";

type Context = {
  observations: Record<string, unknown>;
  members?: Row[];
  names?: Map<string, string>;
  resources?: Resource[];
  draftTasks?: number;
};

async function progress(projectId: string, signal: AbortSignal) {
  const [goals, plans] = await Promise.all([rows("goals", projectId, signal), rows("plans", projectId, signal)]);
  const active = plans.find((p) => p.status === "active");
  const latest = plans.sort((a, b) => Number(b.plan_no) - Number(a.plan_no))[0];
  const [work, draft, assignments] = await Promise.all([
    active ? rows("work", active.id, signal) : [],
    latest?.status === "draft" ? rows("work", latest.id, signal) : [],
    rows("assignments", projectId, signal).catch(() => undefined),
  ]);
  const names = await resolveMembers({ work, draft }, signal).catch(() => new Map<string, string>());
  const summarize = (task: Row) => ({
    title: String(task.title).slice(0, 240),
    status: task.status,
    assignee: names.get(String(task.assignee)),
    reviewer: names.get(String(task.reviewer)),
  });
  return {
    goal: goals.find((g) => Number(g.active) === 1)?.objective,
    latestPlan: latest?.status ?? null,
    activePlan: active?.plan_no ?? null,
    total: work.length,
    completed: work.filter((w) => w.status === "fulfilled").length,
    work: work.slice(0, 30).map(summarize),
    savedDraftCount: draft.length,
    draftOnly: draft.slice(0, 20).map(summarize),
    assignments: assignments?.slice(0, 30).map((item) => ({
      title: work.find((w) => w.id === item.origin_plan_work_id)?.title,
      assignee: names.get(String(item.actor_id)),
      status: item.status,
    })) ?? { unavailable: true },
  };
}

async function inbox(projectId: string, actor: string, signal: AbortSignal) {
  const assignments = (await rows("assignments", projectId, signal)).filter(
    (a) => a.actor_id === actor && ["acknowledged", "issued", "in_progress"].includes(String(a.status)),
  );
  if (!assignments.length) return { total: 0, tasks: [] };
  const [graph, deliveries, decisions] = await Promise.all(
    ["history", "deliveries", "decisions"].map((key) => rows(key, projectId, signal).catch(() => undefined)),
  );
  const returned = deliveries && decisions && returnedAssignments({ deliveries, decisions });
  return {
    total: assignments.length,
    tasks: assignments.slice(0, 20).map((task) => ({
      title: graph?.find((w) => w.id === task.origin_plan_work_id)?.title,
      status: task.status,
      due: task.due_at,
      rework: returned?.has(task.id),
    })),
  };
}

// The model selects read names only. IDs, scope and the caller come from the open project.
export async function readProject(
  request: unknown,
  projectId: string,
  actor: string,
  signal: AbortSignal,
  assignment: boolean,
) {
  const context: Context = { observations: {} };
  const tools = {
    async progress() {
      const result = await progress(projectId, signal);
      context.draftTasks = result.savedDraftCount;
      return result;
    },
    inbox: () => inbox(projectId, actor, signal),
    async reviews() {
      const mine = (await rows("reviews", projectId, signal)).filter((r) => r.reviewer === actor);
      return { total: mine.length, titles: mine.slice(0, 20).map((r) => r.title) };
    },
    async team() {
      const members = await rows("members", projectId, signal);
      const names = await resolveMembers({ members }, signal);
      context.members = members;
      context.names = names;
      return {
        total: members.length,
        roles: members.slice(0, 80).map((m) => ({
          name: names.get(String(m.actor_id)),
          me: m.actor_id === actor,
          role: m.role,
          execution: m.adapter && m.agent_ref ? "bound" : "manual",
        })),
      };
    },
    async execution() {
      const { resources } = await projectResources(projectId, "", signal);
      context.resources = resources;
      return { total: resources.length, options: resources.slice(0, 20).map((r) => r.label) };
    },
  };
  if (
    !Array.isArray(request) ||
    request.length > Object.keys(tools).length ||
    request.some((key) => typeof key !== "string" || !Object.hasOwn(tools, key))
  )
    throw Error(text("助手暂时无法回答，请稍后再试。"));
  const selected = new Set(assignment ? [...request, "team", "execution", "progress"] : request);
  await Promise.all(
    Object.entries(tools).map(async ([key, read]) => {
      if (!selected.has(key)) return;
      try {
        context.observations[key] = await read();
      } catch {
        if (signal.aborted) throw signal.reason;
        context.observations[key] = { unavailable: true };
      }
    }),
  );
  return context;
}

export function validateAssignment(suggestion: Suggestion, actor: string, context: Context): Reply {
  const { members, names, resources } = context;
  if (!members || !names) return { response: text("无法核对项目成员，请检查成员查看权限后重试。") };
  const { title, assignee, reviewer } = suggestion;
  if (!title || !assignee || !reviewer)
    return { response: text("请补充工作名称、责任人和验收人。可以说“由我验收”。") };
  const resolve = (name: string) => {
    if (name === "@me" || name === "我") return actor;
    const ids = [...names].filter(([, label]) => name === label);
    return ids.length === 1 ? ids[0][0] : undefined;
  };
  const worker = resolve(assignee);
  const checker = resolve(reviewer);
  if (!worker || !checker) {
    const hint = text("找不到唯一的项目成员。请核对姓名、同名成员或先在组织成员中添加。");
    return { response: [!worker ? assignee : reviewer, hint].join(" · ") };
  }
  if (worker === checker) return { response: text("请先为此项工作安排独立验收人。") };
  const member = members.find((m) => m.actor_id === worker && ["owner", "pm", "worker"].includes(String(m.role)));
  if (!member) return { response: text("责任人需要具有执行人、项目经理或项目负责人职责。") };
  if (!members.some((m) => m.actor_id === checker && ["owner", "pm", "reviewer"].includes(String(m.role))))
    return { response: text("验收人需要具有验收人、项目经理或项目负责人职责。") };
  const execution = memberDefault(member);
  const notes = [text("这是工作图草稿。核对并保存后，还需提出计划，获批后才会派发。")];
  if (context.draftTasks) notes.push(text("已有草稿。此建议会追加工作，请核对原有节点，避免重复。"));
  if ("mode" in execution) notes.push(text("该成员默认由真人办理。"));
  if (!resources) notes.push(text("无法核对执行资源，请检查项目授权。"));
  else if (!resources.some((r) => !r.actor || r.actor === worker))
    notes.push(text("当前项目未查到该成员可选的执行资源。"));
  else if (!("mode" in execution)) {
    const bound = resourceFor(resources.filter((r) => !r.actor || r.actor === worker), execution);
    notes.push(bound ? text("默认执行方式") + " · " + bound.label : text("无法核对执行资源，请检查项目授权。"));
  }
  notes.push(text("派发前请核实成员能否访问项目，以及业务数据能否覆盖任务要求。"));
  return {
    response: notes.join("\n"),
    suggestion: {
      command: "SavePlanDraft",
      title,
      criteria: suggestion.criteria,
      assignee: worker === actor ? "我" : assignee,
      reviewer: checker === actor ? "我" : reviewer,
    },
  };
}

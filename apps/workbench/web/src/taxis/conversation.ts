import { apiPost } from "@ontomato/platform-core/utils/api";
import { EXECUTION_CONTEXT_HEADER } from "@ontomato/contracts/execution-context";
import { TAXIS_PROJECT_AGENT_ID } from "@ontomato/contracts/product-governance";
import { readProject, validateAssignment } from "./project-tools";
import type { Command, Row } from "./projects";
import { rows, returnedAssignments } from "./projects";
import { translated } from "./presentation";
import { isLifecycleCommand } from "./lifecycle";
import { text } from "./text";

export const conversationCommands = [
  "BindRole",
  "SetRuntimeBinding",
  "SavePlanDraft",
  "ProposePlan",
  "ApprovePlan",
  "RejectPlan",
  "StartWork",
  "SubmitDeliverable",
  "AcceptWork",
  "RequestRework",
  "EvaluateGoal",
  "RecordObservation",
  "PauseProject",
  "ResumeProject",
  "TerminateProject",
  "CloseProject",
] as const satisfies readonly Command[];
export type Suggestion = {
  command: (typeof conversationCommands)[number];
  title?: string;
  assignee?: string;
  reviewer?: string;
  criteria?: string;
  reason?: string;
  role?: string;
};
export type Reply = { response: string; suggestion?: Suggestion };
export type Turn = Reply & { id: string; position: number; revision: number; prompt: string; confirmed?: boolean };
export type Thread = { id: string; title: string; updatedAt: string };
export type Agent = { ref: { providerId: string; agentId: string }; name: string };

export function isProjectAgent(agent: Agent) {
  return agent.ref.providerId === "workbench" && agent.ref.agentId === TAXIS_PROJECT_AGENT_ID;
}

export type LocalQuery = "progress" | "reviews" | "inbox";

export function actionPreview(suggestion: Suggestion): Reply {
  return {
    response: isLifecycleCommand(suggestion.command)
      ? text("请核对项目影响，确认后才会生效。")
      : text("请核对下方建议。打开表单后可以修改，确认后才会生效。"),
    suggestion,
  };
}

const channelPath = "/platform/agent-channel/commands";
async function channel(body: object, signal: AbortSignal) {
  const reply = await apiPost(channelPath, body, { signal, headers: { [EXECUTION_CONTEXT_HEADER]: "preview" } });
  return reply.data ?? reply;
}

export async function availableAgents(signal: AbortSignal): Promise<Agent[]> {
  return (await channel({ op: "list" }, signal)).agents;
}

function decode(content: string) {
  try {
    return JSON.parse(content.trim().replace(/^```(?:json)?\s*|\s*```$/gi, ""));
  } catch {
    return null;
  }
}

function parseSuggestion(draft: Partial<Suggestion> | undefined): Suggestion | undefined {
  if (!draft?.command || !conversationCommands.includes(draft.command)) return;
  const suggestion: Suggestion = { command: draft.command };
  for (const key of ["title", "assignee", "reviewer", "criteria", "reason", "role"] as const)
    if (typeof draft[key] === "string" && draft[key].trim()) suggestion[key] = draft[key].trim().slice(0, 2000);
  return suggestion;
}

function parseReply(content: string): Reply {
  const value = decode(content);
  if (!value) return { response: content.slice(0, 4000) };
  const response =
    typeof value?.reply === "string" && value.reply.trim() ? value.reply.slice(0, 4000) : text("请换一种说法。");
  return { response, suggestion: parseSuggestion(value.suggestion) };
}

async function askProject(
  agent: Agent,
  project: Row,
  prompt: string,
  turns: Turn[],
  available: string[],
  signal: AbortSignal,
  actor: string,
): Promise<Reply> {
  const request = {
    project: { title: project.title, status: project.status, owner: actor === project.owner_id },
    prompt,
    history: turns.slice(-6).map((turn) => ({
      question: turn.prompt,
      answer: turn.confirmed ? undefined : turn.response,
      confirmed: turn.confirmed ? turn.suggestion?.command : undefined,
      pending: turn === turns.at(-1) && !turn.confirmed && turn.revision === Number(project.rev)
        ? turn.suggestion : undefined,
    })),
  };
  const choose = JSON.stringify({
    stage: "select",
    ...request,
    available,
    instruction: 'Return a JSON object with intent and read. Choose "query", "dismiss" or a command for the latest request. Read tools: team, progress, execution, inbox, reviews. Use [] for no reads.',
  });
  const selection = decode(await runAgent(agent, project, choose, signal));
  const intent = selection?.intent;
  if (intent === "dismiss") {
    const pending = request.history.at(-1)?.pending;
    return {
      response: pending ? text("已放弃未确认的建议，业务状态没有变化。") : text("当前没有待确认的建议。"),
    };
  }
  if (intent !== "query" && !conversationCommands.includes(intent))
    throw Error(text("助手暂时无法回答，请稍后再试。"));
  if (intent !== "query" && !available.includes(intent))
    return { response: text("当前身份或项目状态无法办理这项操作，请联系项目负责人。") };
  const context = await readProject(selection.read, project.id, actor, signal, intent === "SavePlanDraft");
  const message = JSON.stringify({
    stage: "answer",
    ...request,
    available: intent === "query" ? [] : [intent],
    observations: context.observations,
    instruction: intent === "query"
      ? 'Return {"reply":"..."} only. Use latest observations over history. draftOnly is already saved, not dispatched. Use plain language, no codes.'
      : 'Check the candidate against the request again. Return reply and only include suggestion for a clear request matching the available command.',
  });
  const result = decode(await runAgent(agent, project, message, signal));
  const suggestion = parseSuggestion(result?.suggestion);
  if (intent === "query" || !suggestion) {
    if (typeof result?.reply !== "string" || !result.reply.trim())
      throw Error(text("助手暂时无法回答，请稍后再试。"));
    return { response: result.reply.trim().slice(0, 4000) };
  }
  if (suggestion.command !== intent) throw Error(text("助手暂时无法回答，请稍后再试。"));
  if (intent === "SavePlanDraft") return validateAssignment(suggestion, actor, context);
  const { command, assignee, role, reason, title } = suggestion;
  return actionPreview({
    command,
    ...(command === "BindRole" ? { assignee, role } : {}),
    ...(["RejectPlan", "RequestRework", "AcceptWork", "PauseProject", "TerminateProject"].includes(command)
      ? { reason }
      : {}),
    ...(["StartWork", "SubmitDeliverable"].includes(command) ? { title } : {}),
  });
}

export async function askAgent(
  agent: Agent,
  project: Row,
  prompt: string,
  turns: Turn[],
  available: string[],
  signal: AbortSignal,
  actor?: string,
): Promise<Reply> {
  if (isProjectAgent(agent)) {
    if (!actor) throw Error(text("当前用户无权执行此操作"));
    return askProject(agent, project, prompt, turns, available, signal, actor);
  }
  const message = [
    "Help the user plan this Taxis project in their language. Use only the supplied conversation and project. Do not call tools or perform actions. Never claim a change has been made.",
    "Return JSON {reply:string, suggestion?:{command:string, title?:string, assignee?:string, reviewer?:string, criteria?:string, reason?:string, role?:string}}. Names are display names. SavePlanDraft proposes a single task for confirmation. Omit the suggestion if there is no request to act.",
    JSON.stringify({
      project: project.title,
      status: project.status,
      available,
      history: turns.slice(-6).map((t) => ({ question: t.prompt, answer: t.response, confirmed: !!t.confirmed })),
      prompt,
    }),
  ].join("\n");
  return parseReply(await runAgent(agent, project, message, signal));
}

async function runAgent(agent: Agent, project: Row, message: string, signal: AbortSignal): Promise<string> {
  if (signal.aborted) throw signal.reason;
  const run = await channel(
    { op: "start", agent: agent.ref, title: String(project.title).slice(0, 100), message },
    signal,
  );
  if (!run.taskId) throw Error(text("助手暂时无法回答，请稍后再试。"));
  for (let attempt = 0; attempt < 90; attempt++) {
    if (signal.aborted) throw signal.reason;
    const result = await channel({ op: "read", taskId: run.taskId, view: "result" }, signal);
    if (result.taskId !== run.taskId || ["failed", "cancelled"].includes(result.status)) break;
    if (result.status === "completed" && result.settled && result.content) return result.content;
    await new Promise((resolve) => setTimeout(resolve, 1500));
  }
  throw Error(text("助手暂时无法回答，请稍后再试。"));
}

// The local mode only accepts explicit controls, never chat text.
export async function localQuery(
  project: Row,
  query: LocalQuery,
  actor: string,
  signal: AbortSignal,
): Promise<Reply> {
  if (query === "reviews") {
    const reviews = (await rows("reviews", project.id, signal)).filter((r) => r.reviewer === actor);
    if (!reviews.length) return { response: text("当前没有需要你验收的成果。") };
    return {
      response: [text("待我验收") + " " + reviews.length, ...reviews.slice(0, 8).map((r) => String(r.title))]
        .join("\n")
        .slice(0, 4000),
    };
  }
  if (query === "progress") {
    const goals = await rows("goals", project.id, signal);
    const objective = goals.find((g) => Number(g.active) === 1)?.objective;
    const summary = [String(project.title) + " · " + translated("status", project.status), objective];
    const plans = await rows("plans", project.id, signal);
    const active = plans.find((p) => p.status === "active");
    if (active) {
      const work = await rows("work", active.id, signal);
      summary.push(text("已完成") + " " + work.filter((w) => w.status === "fulfilled").length + " / " + work.length);
      for (const w of work.slice(0, 8)) summary.push(w.title + " · " + translated("status", w.status));
    } else if (plans.length)
      summary.push(
        text("计划") +
          " · " +
          translated("status", plans.sort((a, b) => Number(b.plan_no) - Number(a.plan_no))[0].status),
      );
    else if (project.status === "planning") summary.push(text("还没有计划。请添加成员后安排第一项工作。"));
    return { response: summary.filter(Boolean).join("\n").slice(0, 4000) };
  }
  const tasks = (await rows("assignments", project.id, signal)).filter(
    (a) => a.actor_id === actor && ["acknowledged", "issued", "in_progress"].includes(String(a.status)),
  );
  if (!tasks.length) return { response: text("目前没有需要你接单或提交的工作。") };
  const [graph, deliveries, decisions] = await Promise.all(
    ["history", "deliveries", "decisions"].map((key) => rows(key, project.id, signal).catch(() => [])),
  );
  const returned = returnedAssignments({ deliveries, decisions });
  const first = tasks.find((t) => returned.has(t.id)) ?? tasks[0];
  const task = graph.find((t) => t.id === first.origin_plan_work_id);
  return {
    response: [
      text("待我办理") +
        " " +
        tasks.length +
        " · " +
        (task?.title ?? text("工作")) +
        " · " +
        (returned.has(first.id) ? text("退回返工") : translated("status", first.status)),
      task?.criteria,
      returned.has(first.id) && text("打开办理表单，核对退回意见和上次原稿。"),
    ]
      .filter(Boolean)
      .join("\n")
      .slice(0, 4000),
  };
}

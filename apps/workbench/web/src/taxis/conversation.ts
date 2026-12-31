import { apiPost } from "@ontomato/platform-core/utils/api";
import { EXECUTION_CONTEXT_HEADER } from "@ontomato/contracts/execution-context";
import { TAXIS_PROJECT_AGENT_ID } from "@ontomato/contracts/product-governance";
import { readProject, validateAssignment } from "./project-tools";
import type { Command, Row } from "./projects";
import { rows, returnedAssignments } from "./projects";
import { translated } from "./presentation";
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

const requests: [RegExp, Suggestion["command"]][] = [
  [/终止项目|项目终止|取消项目|项目取消|终止这个项目|terminate (the )?project/i, "TerminateProject"],
  [/暂停项目|项目暂停|先暂停|暂停一下|pause (the )?project/i, "PauseProject"],
  [/恢复项目|项目恢复|恢复推进|接着做|继续推进|resume (the )?project/i, "ResumeProject"],
  [/添加成员|加人|邀请|加入项目|add (a )?member|invite/i, "BindRole"],
  [/执行方式|绑定执行器|设置助手|bind (an? )?agent/i, "SetRuntimeBinding"],
  [/退回计划|拒绝计划|reject plan/i, "RejectPlan"],
  [/批准计划|通过计划|approve (the )?plan/i, "ApprovePlan"],
  [/提交计划|提交审批|提出计划|propose (the )?plan/i, "ProposePlan"],
  [/安排|分配|交给|编排|制定计划|添加工作|assign|plan (a )?task/i, "SavePlanDraft"],
  [/开始工作|接单|开工|start work/i, "StartWork"],
  [/提交成果|提交报告|交付成果|submit (a )?deliverable/i, "SubmitDeliverable"],
  [/退回|返工|要求修改|request rework/i, "RequestRework"],
  [/验收通过|通过验收|同意验收|accept work/i, "AcceptWork"],
  [/登记事实|登记证据|补充证据|补证|record evidence/i, "RecordObservation"],
  [/评估目标|重新评估|重评|evaluate goal/i, "EvaluateGoal"],
  [/完成结项|办结项|正常结项|完成目标.*结项|交付完.*结项|complete (the )?project/i, "CloseProject"],
];
const lifecycle = new Set<Suggestion["command"]>([
  "PauseProject",
  "ResumeProject",
  "TerminateProject",
  "CloseProject",
]);
const abandon =
  /^(?:请)?(?:不要|别|暂不|先不|不用|别再)|^(?:取消|放弃|关闭)(?:刚才|这个|当前|上一条|未确认)?(?:的)?(?:建议|方案|改动|办理|操作|窗口|会话)|^(?:do not|don't|cancel (?:that|the suggestion)|close (?:this|the) (?:window|suggestion))/i;

function assignment(input: string, previous?: Suggestion): Suggestion {
  const change = input.match(/^(责任人|验收人|验收标准|工作名称)(?:改成|改为|换成|是|为|[：:])\s*(.+)$/);
  if (change && previous?.command === "SavePlanDraft") {
    const key: Record<string, string> = {
      责任人: "assignee",
      验收人: "reviewer",
      验收标准: "criteria",
      工作名称: "title",
    };
    return { ...previous, [key[change[1]]]: change[2] };
  }
  const parts = input.split(/[，,；;。]/).map((p) => p.trim());
  const first = parts[0].match(/^(?:请)?(?:把|将)?(.+?)\s*(?:交给|分配给)\s*(.+?)(?:负责|办理|执行)?$/);
  const alternate = parts[0].match(/^(?:请)?(?:安排|让)(.+?)(?:负责|办理|执行)(.+)$/);
  const title = first?.[1] ?? alternate?.[2];
  const assignee = first?.[2] ?? alternate?.[1];
  const reviewer =
    parts[1]?.match(/^(?:由)?(.+?)(?:负责)?验收$/)?.[1] ?? parts[1]?.match(/^验收人[：:是为]?(.+)$/)?.[1];
  const criteria = input.match(/(?:^|[，,；;。])\s*验收标准[：:是为]?\s*([\s\S]+)/)?.[1].trim();
  return {
    command: "SavePlanDraft",
    title: title?.trim(),
    assignee: assignee?.trim(),
    reviewer: reviewer?.trim(),
    criteria,
  };
}

export function interpret(prompt: string, previous?: Suggestion): Suggestion | undefined {
  if (/^(?:请)?(?:不要|别)(?:这个|该)?项目/.test(prompt))
    return { command: "TerminateProject", reason: "项目取消" };
  if (abandon.test(prompt)) return;
  if (
    previous &&
    lifecycle.has(previous.command) &&
    /前置|条件|最后|继续|确认|按这个|就按|可以/.test(prompt) &&
    !/(?:改为|改成|暂停|恢复|终止|结项)/.test(prompt)
  )
    return previous;
  if (
    previous?.command === "SavePlanDraft" &&
    /^(责任人|验收人|工作名称|验收标准)(改成|改为|换成|是|为|[：:])/.test(prompt)
  )
    return assignment(prompt, previous);
  if (/^(?:请)?让.+负责/.test(prompt)) return assignment(prompt);
  const command = requests.find(([re]) => re.test(prompt))?.[1];
  if (!command) return;
  if (command === "SavePlanDraft") return assignment(prompt);
  if (command === "TerminateProject") {
    const reason = prompt.match(/(?:原因|理由)[：:是为]?\s*(.+)/)?.[1]?.trim();
    return { command, reason: reason || "项目取消" };
  }
  if (command === "PauseProject") {
    const reason = prompt.match(/(?:原因|理由)[：:是为]?\s*(.+)/)?.[1]?.trim();
    return { command, reason: reason || "需要暂停项目" };
  }
  if (command === "BindRole") {
    const found = prompt.match(
      /^(?:邀请|添加成员|添加)\s*(.+?)(?:担任|作为|当|加入项目|做)(执行人|项目经理|验收人|协调人|观察员)?$/,
    );
    return { command, assignee: found?.[1], role: found?.[2] };
  }
  if (["RequestRework", "AcceptWork", "RejectPlan"].includes(command))
    return { command, reason: prompt.match(/[：:]\s*(.+)/)?.[1] };
  return { command };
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
    instruction: [
      'Classify only the latest prompt. Return only {"intent":"query","read":["progress"]} with relevant tools.',
      'Use intent "query" for questions, delivery status, abandoning a pending suggestion, closing a window or uncertainty. Explicitly cancelling or terminating the project is TerminateProject, not a query. Pausing is PauseProject, resuming is ResumeProject, and normal completion is CloseProject.',
      'If the prompt only says close the project without saying normal completion or termination, ask one clarification unless a pending lifecycle suggestion already carries the intent. Never act on history alone.',
      'For an explicit action or edit of a pending draft use the exact command as intent. SavePlanDraft needs team, execution, progress.',
      'Read tools: team, progress, execution, inbox, reviews. Use [] if no read is necessary.',
    ].join(" "),
  });
  const selection = decode(await runAgent(agent, project, choose, signal));
  const intent = selection?.intent;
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
      : 'Return {"reply":"...", "suggestion":{"command":"' + intent + '", ...}}. For TerminateProject or PauseProject include a concise reason grounded in the user wording, such as project cancellation. For an explicit project cancellation/termination keep TerminateProject; never turn it into CloseProject. Omit suggestion if more information is needed.',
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
  const lifecycleReason =
    reason || (command === "TerminateProject" ? "项目取消" : command === "PauseProject" ? "需要暂停项目" : undefined);
  return {
    response: text("请核对下方建议。打开表单后可以修改，确认后才会生效。"),
    suggestion: {
      command,
      ...(command === "BindRole" ? { assignee, role } : {}),
      ...(["RejectPlan", "RequestRework", "AcceptWork", "PauseProject", "TerminateProject"].includes(command)
        ? { reason: lifecycleReason }
        : {}),
      ...(["StartWork", "SubmitDeliverable"].includes(command) ? { title } : {}),
    },
  };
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
    const latest = turns.at(-1);
    const previous = latest?.revision === Number(project.rev) && !latest.confirmed ? latest.suggestion : undefined;
    if (abandon.test(prompt) && !/^(?:请)?(?:不要|别)(?:这个|该)?项目/.test(prompt))
      return { response: text("已放弃未确认的建议，业务状态没有变化。") };
    const lifecycleSuggestion = interpret(prompt, previous);
    if (lifecycleSuggestion && lifecycle.has(lifecycleSuggestion.command)) {
      if (!available.includes(lifecycleSuggestion.command))
        return { response: text("当前身份或项目状态无法办理这项操作，请联系项目负责人。") };
      return {
        response: text("请核对下方建议。打开表单后可以修改，确认后才会生效。"),
        suggestion: lifecycleSuggestion,
      };
    }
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

export async function localReply(
  project: Row,
  prompt: string,
  turns: Turn[],
  actor: string,
  signal: AbortSignal,
): Promise<Reply> {
  if (/待我验收|需要我验收|my reviews/i.test(prompt)) {
    const reviews = (await rows("reviews", project.id, signal)).filter((r) => r.reviewer === actor);
    if (!reviews.length) return { response: text("当前没有需要你验收的成果。") };
    return {
      response: [text("待我验收") + " " + reviews.length, ...reviews.slice(0, 8).map((r) => String(r.title))]
        .join("\n")
        .slice(0, 4000),
      suggestion: { command: "AcceptWork" },
    };
  }
  if (/进展|进度|怎么样|什么状态|progress|status/i.test(prompt)) {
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
  const reworkQuestion = /为什么.*(没过|不通过|退回|返工)|退回意见|返工原因|哪里.*改|what.*change|why.*returned/i.test(
    prompt,
  );
  if (reworkQuestion || /待办|我(要|该)做|我的工作|my tasks/i.test(prompt)) {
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
        (returned.has(first.id) || reworkQuestion) && text("打开办理表单，核对退回意见和上次原稿。"),
      ]
        .filter(Boolean)
        .join("\n")
        .slice(0, 4000),
      suggestion: {
        command: first.status === "issued" ? "StartWork" : "SubmitDeliverable",
        title: task?.title ? String(task.title) : undefined,
      },
    };
  }
  const latest = turns.at(-1);
  const previous = latest?.revision === Number(project.rev) && !latest.confirmed ? latest.suggestion : undefined;
  if (abandon.test(prompt) && !/^(?:请)?(?:不要|别)(?:这个|该)?项目/.test(prompt))
    return { response: text("已放弃未确认的建议，业务状态没有变化。") };
  if (
    /(?:关闭|关掉)(?:这个|该)?项目|close (?:the )?project/i.test(prompt) &&
    !/结项|完成|交付|验收|目标|终止|取消|暂停|complete|terminate|cancel|pause/i.test(prompt) &&
    !(previous && lifecycle.has(previous.command))
  )
    return {
      response: text("请确认：是要终止项目并停止后续办理，还是已完成工作、正常结项？"),
    };
  const suggestion = interpret(prompt, previous);
  if (!suggestion)
    return { response: text("我可以查询进度、安排工作或打开办理表单。试试“把用电分析交给陈晓，林越验收”。") };
  return { response: text("请核对下方建议。打开表单后可以修改，确认后才会生效。"), suggestion };
}

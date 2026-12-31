import { byPeriod, returnedAssignments, type Command, type Records, type Row } from "./projects";
import { text } from "./text";

// The platform can grant an action across a domain. Narrow hints to the current project role.
export function projectActions(grants: Record<string, string>, owner: boolean, roles: string[]) {
  if (owner) return grants;
  const available = { ...grants };
  for (const command of [
    "ApprovePlan",
    "RejectPlan",
    "BindRole",
    "SetMemberProfile",
    "SetRuntimeBinding",
    "SetAutonomy",
    "ReviseGoal",
    "DefinePeriod",
    "RecordContribution",
    "PauseProject",
    "ResumeProject",
    "TerminateProject",
    "CloseProject",
  ])
    delete available[command];
  if (!roles.length) return available;
  const manager = roles.includes("pm");
  const coordinator = roles.includes("coordinator");
  if (!manager) {
    for (const command of ["SavePlanDraft", "RequestPlan", "ProposePlan", "ReassignWork"]) delete available[command];
  }
  if (!manager && !coordinator) {
    delete available.ResolveIssue;
    delete available.EvaluateGoal;
  }
  if (!coordinator) delete available.RecordObservation;
  if (!manager && !roles.includes("reviewer")) {
    delete available.AcceptWork;
    delete available.RequestRework;
  }
  if (!manager && !roles.includes("worker")) {
    for (const command of ["StartWork", "SubmitDeliverable", "RequestDraft", "ReportBlocker"])
      delete available[command];
  }
  return available;
}

const roleHelp: Record<string, string> = {
  worker: "负责办理工作、提交成果，收到退回意见后修改。",
  reviewer: "检查别人提交的成果，决定通过或退回修改。",
  pm: "安排工作、跟进进度，计划由项目负责人批准。",
  coordinator: "跟进阻塞和待核实事项，协调解决问题。",
  observer: "查看获准的项目进展。",
};
const criterionHelp: Record<string, string> = {
  delivery: "所有工作通过验收，例如交付一份调研报告。",
  evidence: "还要核实业务结果，例如客户签收或试点获批。",
  quantity: "还要累计到指定数量，例如交付 100 件产品。",
  combined: "既要达到指定数量，又要提供业务证明。",
};
const kindHelp: Record<string, string> = {
  delivery: "一次性交付，完成后可结项。",
  deadline: "按截止时间判断是否准时完成。",
  periodic: "分期考核，例如每月核对一次交付情况。",
  continuous: "持续跟进，分期复查业务结果。",
};

export function optionHint(field: string, value: string) {
  if (field === "role") return text(roleHelp[value] ?? "");
  if (field === "criterion") return text(criterionHelp[value] ?? "");
  if (field === "kind") return text(kindHelp[value] ?? "");
  return "";
}
const issueReasons: Record<string, string> = {
  "overdue:accept": "接单已超时",
  "overdue:delivery": "交付已超时",
  "overdue:deliver": "交付已超时",
  input_revoked: "上游验收已撤销，需要重新核对输入。",
  invalidated_evidence: "原始证据已变更，请核实最新记录。",
  role_revoked: "项目职责已被撤销，请重新安排责任人。",
  workflow_runtime_unavailable: "工作流暂不可用，请检查执行设置。",
  work_runtime_retired: "原执行器已停用，请重新安排工作。",
};
export function issueReason(reason: string) {
  if (reason.startsWith("acceptance_revoked:")) return text("已撤销验收，请复查受影响的工作。");
  if (reason.startsWith("verify_external_effect:")) return text("需要核实外部操作是否已经发生。");
  return Object.hasOwn(issueReasons, reason) ? text(issueReasons[reason]) : reason;
}

export const prompts: Record<string, string> = {
  title: "例如，园区夜间节能试点",
  objective: "写清要交付什么、交给谁、怎样才算完成",
  evidenceKey: "例如，试点验收单",
  sourceId: "例如，验收单编号或签收记录",
  targetQuantity: "例如，100",
  unit: "例如，件、度、万元",
  instruction: "说明希望怎样安排工作和需要遵守的限制",
  content: "写下本次交付的结果和依据，验收人将看到这段正文",
};

export const fieldHelp: Record<string, string> = {
  evidenceKey: "登记事实时按此名称与目标匹配。",
  "sourceVersion:number": "同名证据首次填 1，更正时填写更大的版本号。",
  "capacity:number": "这位成员同时能承担几项工作。",
  "loadPercent:number": "已占用的工作时间比例，填 0 到 100。",
  "initialTaskLimit:number": "允许项目经理在首版计划中自动安排的工作数量。",
  "additionalTaskLimit:number": "后续可自动追加的工作总数。超出额度要请负责人批准。",
};
export interface Guidance {
  heading: string;
  detail: string;
  command?: Command;
  section?: "goals" | "people" | "plan" | "tasks" | "review" | "coordination" | "decisions";
  link?: string;
}

export function nextStep(
  project: Row,
  section: string,
  data: Records,
  actions: Record<string, string>,
  me?: string,
  plan?: Row,
): Guidance | undefined {
  const owner = project.owner_id === me && !!me;
  if (project.status === "closed" || project.status === "terminated") {
    return {
      heading: project.status === "closed" ? "项目已结项" : "项目已终止",
      detail: "在决策记录中查看计划审批、验收和目标评估结果。",
      section: "decisions",
      link: "查看决策记录",
    };
  }
  if (project.status === "paused") return { heading: "项目已暂停", detail: "请联系负责人确认恢复时间。" };
  if (section === "people" || section === "plan" || section === "goals") {
    const members = data.members;
    const workable = members?.some(
      (a) =>
        ["worker", "pm", "owner"].includes(String(a.role)) &&
        members.some((b) => a.actor_id !== b.actor_id && ["owner", "pm", "reviewer"].includes(String(b.role))),
    );
    const current =
      section === "plan"
        ? plan
        : (data.plans?.find((p) => p.status === "proposed" || p.status === "draft") ??
          data.plans?.slice().sort((a, b) => Number(b.plan_no) - Number(a.plan_no))[0]);
    if (current?.status === "rejected" && actions.SavePlanDraft)
      return {
        heading: "计划已退回",
        detail: "先看审批意见，再从退回版本修改并保存新草稿。",
        section: "plan",
        link: "查看计划",
        command: "SavePlanDraft",
      };
    if (current?.status === "proposed") {
      if (section === "plan" && owner && actions.ApprovePlan)
        return {
          heading: "请核对分工和验收标准",
          detail: "批准后，系统会把前置条件已满足的工作交给责任人。",
          command: "ApprovePlan",
        };
      return {
        heading: "计划待负责人批准",
        detail: "批准前不会派发这份计划中的新工作。",
        section: "plan",
        link: "查看计划",
      };
    }
    if (current?.status === "draft" && actions.ProposePlan)
      return {
        heading: "工作计划已保存为草稿",
        detail: "检查责任人、验收人和先后顺序，再交给项目负责人审批。",
        section: "plan",
        link: "查看草稿",
        command: "ProposePlan",
      };
    if (project.status === "planning" && actions.SavePlanDraft) {
      if (members?.length && !workable && owner && actions.BindRole)
        return {
          heading: "先找一位同事加入项目",
          detail: "工作要由另一人验收。你可以请同事执行，自己负责验收。",
          section: "people",
          link: "安排成员",
          command: "BindRole",
        };
      if (section !== "plan" || !plan)
        return {
          heading: "接下来安排工作",
          detail: "把目标拆成具体工作，为每项工作指定责任人和验收人。",
          section: "plan",
          link: "前往工作图",
          command: "SavePlanDraft",
        };
    }
  }
  if (project.status === "planning" && !actions.SavePlanDraft)
    return {
      heading: "项目正在规划",
      detail: "计划批准后，责任人会收到工作委派。你可以先了解目标和分工。",
      section: "plan",
      link: "查看计划",
    };
  if (project.status !== "active") return;
  if (["goals", "tasks", "outputs"].includes(section) && actions.SubmitDeliverable) {
    const returned = returnedAssignments(data);
    if (data.assignments?.some((a) => a.actor_id === me && a.status === "in_progress" && returned.has(a.id)))
      return {
        heading: "有成果需要你修改",
        detail: "有成果被退回。打开“修改成果”查看意见并在原稿上修改。",
        section: "tasks",
        link: "查看我的工作",
      };
  }
  if (section === "coordination") {
    if (data.messages?.some((row) => row.recipient === me && Number(row.pending) === 1) && actions.ReplyMessage)
      return {
        heading: "有同事等你回复",
        detail: "打开消息核对原问题和相关工作，再给出答复。",
        command: "ReplyMessage",
      };
    if (data.issues?.some((row) => row.status === "open" && (owner || row.owner_id === me)) && actions.ResolveIssue)
      return {
        heading: "有待你处理的问题",
        detail: "先核对问题描述和相关工作，再填写解决办法。",
        command: "ResolveIssue",
      };
  }
  if (section === "goals") {
    const goal = data.goals?.find((row) => Number(row.active) === 1);
    const rule = data.control?.find((row) => row.id === goal?.id);
    const latest = data.evaluations?.find((row) => row.goal_id === goal?.id);
    if (data.issues?.some((i) => i.status === "open" && i.owner_id === me) && actions.ResolveIssue)
      return {
        heading: "有待你处理的问题",
        detail: "先核对问题描述和相关工作，再填写解决办法。",
        section: "coordination",
        link: "查看协调事项",
      };
    if (data.reviews?.some((r) => r.reviewer === me) && (actions.AcceptWork || actions.RequestRework))
      return {
        heading: "有成果等你验收",
        detail: "对照要求检查正文，通过或说明需要修改的地方。",
        section: "review",
        link: "去验收",
      };
    const assigned = data.assignments?.some(
      (a) => a.actor_id === me && ["issued", "acknowledged", "in_progress"].includes(String(a.status)),
    );
    if (assigned && (actions.StartWork || actions.SubmitDeliverable))
      return {
        heading: "你有待办理的工作",
        detail: "核对要求，开始工作后即可提交成果。",
        section: "tasks",
        link: "查看我的工作",
      };
    if (goal && byPeriod(goal.kind)) {
      if (!data.periods?.some((row) => row.goal_id === goal.id) && actions.DefinePeriod && owner)
        return {
          heading: "为本期指定考核范围",
          detail: "填入开始时间、结束时间和本期证据名称，再按期评估。",
          command: "DefinePeriod",
        };
      return { heading: "按期跟进目标", detail: "选择目标期次，核对这一期的证据和数量。" };
    }
    const work = data.history?.filter((w) => w.plan_status === "active");
    if (work?.some((w) => w.status && w.status !== "fulfilled"))
      return {
        heading: "工作正在推进",
        detail: "先看哪项工作在执行、哪项正在等验收。前置工作通过后，后续工作才会派发。",
        section: "tasks",
        link: "查看工作委派",
      };
    if (data.issues?.some((issue) => issue.status === "open"))
      return {
        heading: "还有事项需要协调",
        detail: "请先处理项目中的未解决事项。",
        section: "coordination",
        link: "查看协调事项",
      };
    if (
      owner &&
      rule?.evidence_key &&
      actions.RecordObservation &&
      !data.evidence?.some((e) => e.evidence_key === rule.evidence_key)
    )
      return {
        heading: "还缺业务证明",
        detail: "请按目标约定登记业务结果，再评估目标。",
        command: "RecordObservation",
      };
    if (latest?.verdict === "satisfied" && owner && actions.CloseProject)
      return {
        heading: "最近一次目标评估已达成",
        detail: "结项时将再次检查验收、证据有效期、协调事项和资源占用。",
        command: "CloseProject",
      };
    if (actions.EvaluateGoal)
      return {
        heading: "核对目标是否达成",
        detail: "验收记录、业务证明和数量按目标约定核对。评估后可查看结论。",
        command: "EvaluateGoal",
      };
  }
  if (section === "plan" && plan?.status === "active")
    return {
      heading: "计划已生效",
      detail: "系统按依赖安排工作。你可以查看接单和交付进度。",
      section: "tasks",
      link: "查看工作委派",
    };
  if (section === "tasks" || section === "review" || section === "outputs") {
    const due = data.reviews?.some((r) => r.reviewer === me);
    if (due && (actions.AcceptWork || actions.RequestRework))
      return {
        heading: "有成果等你验收",
        detail: "对照要求检查正文，通过或说明需要修改的地方。",
        section: "review",
        link: "去验收",
      };
    const mine = data.assignments?.some(
      (r) => r.actor_id === me && ["issued", "acknowledged", "in_progress"].includes(String(r.status)),
    );
    if (mine && (actions.StartWork || actions.SubmitDeliverable))
      return {
        heading: "你有待办理的工作",
        detail: "在对应工作行开始办理、提交成果或查看起草选项。",
        section: "tasks",
        link: "查看我的工作",
      };
    if (data.history?.some((w) => w.plan_status === "active" && w.status && w.status !== "fulfilled"))
      return {
        heading: "还有工作正在推进",
        detail: "查看工作图中的责任人和验收进度。",
        section: "plan",
        link: "查看工作图",
      };
    return {
      heading: "检查项目目标",
      detail: "完成交付后，还需核对项目约定的业务结果。",
      section: "goals",
      link: "查看目标",
    };
  }
  return undefined;
}

const reasons: Record<string, string> = {
  GOAL_NOT_CLOSABLE: "暂时无法结项。请核对工作验收、业务证据、目标数量、协调事项和未结清的资源占用。",
  STALE_REVISION: "其他人已更新项目。请刷新并核对变化后重试。",
  STALE_DRAFT: "草稿已变化，请刷新并打开最新草稿。",
  STALE_PLAN: "提出计划后项目发生了变化，请刷新并按最新进展调整计划。",
  STALE_ASSIGNMENT: "这次委派已失效，请刷新并查看当前责任人和轮次。",
  STALE_REVIEW: "该成果已处理或有新版本，请刷新后重新选择。",
  INDEPENDENT_REVIEW_REQUIRED: "责任人和验收人需要是两个人。",
  DEPENDENCY_CYCLE: "工作之间相互等待，请检查前置工作。",
  ITEM_ALREADY_SUBMITTED: "这份成果已经提交。请等待验收，退回后可重新提交。",
  FUTURE_OBSERVATION: "发生时间不能晚于现在。",
  VERIFY_EXTERNAL_EFFECT: "请先到协调页核实原操作是否已经发生。",
  NO_REVIEWER: "请先为此项工作安排独立验收人。",
  FORBIDDEN: "当前用户无权执行此操作",
};
export function explainError(cause: unknown) {
  if (!(cause instanceof Error)) return text("加载失败，请重试");
  const code = (cause as Error & { code?: string }).code ?? "";
  const key = Object.keys(reasons).find((k) => new RegExp("(?:\\b|_)" + k + "\\b").test(code + " " + cause.message));
  return key ? text(reasons[key]) : cause.message;
}

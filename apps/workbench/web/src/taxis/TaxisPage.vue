<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import {
  ElAlert,
  ElButton,
  ElDialog,
  ElDatePicker,
  ElEmpty,
  ElForm,
  ElFormItem,
  ElInput,
  ElOption,
  ElSelect,
  ElSwitch,
  ElTag,
  ElTable,
  ElTableColumn,
  ElTabPane,
  ElTabs,
} from "element-plus";
import { GraphCanvas } from "@ontomato/foundation-ui/graph";
import { getUserInfo } from "@ontomato/platform-auth";
import { randomId } from "@ontomato/contracts/random-id";
import {
  ArrowRight,
  Check,
  CircleCheck,
  Users,
  ClipboardList,
  MessageSquare,
  Inbox,
  FolderKanban,
} from "lucide-vue-next";
import ProjectConversation from "./ProjectConversation.vue";
import MyWork from "./MyWork.vue";
import RecordDetail from "./RecordDetail.vue";
import ReadingPage from "./ReadingPage.vue";
import DeliveryFields from "./DeliveryFields.vue";
import type { Turn } from "./conversation";
import { explainError as failure, fieldHelp, nextStep, optionHint, prompts, projectActions } from "./guidance";
import {
  automaticFields,
  choices,
  formLabels,
  planByName,
  presentation,
  selectReference,
  translated,
  type Choice,
} from "./presentation";
import { text } from "./text";
import ExecutionPicker from "./ExecutionPicker.vue";
import EffectReviewDialog from "./EffectReviewDialog.vue";
import DraftDialog from "./DraftDialog.vue";
import PlanEditor from "./PlanEditor.vue";
import {
  draftOf,
  newTask,
  executionLabel,
  memberDefault,
  projectResources,
  validateSelections,
  resourceFor,
  type Catalogue,
  type Plan,
  type Execution,
} from "./execution";
import {
  columns,
  byPeriod,
  goalFieldVisible,
  directory,
  resolveMembers,
  returnedAssignments,
  type Records,
  commands,
  commandSender,
  install,
  loadAccess,
  rows,
  titles,
  workGraph,
  type Access,
  type Command,
  type Row,
} from "./projects";

const sections = {
  goals: ["目标与证据", "goals", "evidence"],
  plan: ["工作图", "plans", "work"],
  people: ["组织成员", "members"],
  tasks: ["工作委派", "assignments"],
  outputs: ["成果", "deliveries"],
  review: ["验收", "reviews"],
  coordination: ["协调", "issues", "messages"],
  decisions: ["决策记录", "decisions"],
  summary: ["跨项目评估", "summary"],
} as const;
const names: Record<string, string> = {
  goals: "项目目标",
  periods: "目标期次",
  evaluations: "目标评估",
  contributions: "数量贡献",
  evidence: "达成证据",
  plans: "计划版本",
  work: "工作清单",
  issues: "协调事项",
  effects: "待核实的外部操作",
  effectDecisions: "外部操作核实记录",
  messages: "成员消息",
};
const references: Record<string, string[]> = {
  goals: ["control", "periods", "evaluations"],
  plan: ["members"],
  tasks: ["history", "members", "reviews", "deliveries", "decisions", "issues"],
  outputs: ["assignments", "history", "reviews", "decisions"],
  review: ["assignments", "history", "deliveries"],
  coordination: ["assignments", "history", "members", "effects"],
  decisions: ["assignments", "history", "plans", "goals", "deliveries", "issues", "bindings", "evidence"],
  summary: ["goalNames"],
};
const access = ref<Access>();
type WorkspaceMode = "work" | "projects";
const workspaceMode = ref<WorkspaceMode>("work");
const myWork = ref<InstanceType<typeof MyWork>>();
const section = ref<keyof typeof sections>("goals");
const projects = ref<Row[]>([]);
const projectId = ref("");
const planId = ref("");
const records = ref<Records>({});
const people = ref(new Map<string, string>());
const display = computed(() => presentation(records.value, projects.value, people.value));
const remoteOptions = ref<Choice[]>([]);
const searching = ref(false);
const currentUser = getUserInfo()?.userId;
const chatting = ref(false);
const thread = ref("");
const turnId = ref<string>();
const initialNode = ref(0);
const projectMemory = "taxis.project." + JSON.stringify([getUserInfo()?.domainId, currentUser]);
let search: AbortController | undefined;
const catalogue = ref<Catalogue>();
const catalogueError = ref("");
const execution = ref<Execution>();
const editor = ref<InstanceType<typeof PlanEditor>>();
const form = ref<Record<string, string | boolean>>({});
const checked = ref(false);
const suggestedKey = ref("");
const memberName = ref("");
const positive = ref("");
const gap = ref("");
type Detail =
  | { kind: "delivery" | "review" | "plan" | "issue" | "evidence"; row: Row }
  | { kind: "summary"; key: string; row: Row };
const detail = ref<Detail>();
const fullText = new Set([
  "objective",
  "criteria",
  "title",
  "body",
  "content",
  "resolution",
  "skills",
  "dependencies",
  "task",
  "review_reason",
  "evidence_ref",
  "effect_key",
  "evidence_key",
  "subject_id",
  "assignment_id",
]);
const detailTitle = computed(() => {
  const entry = detail.value;
  if (!entry) return "";
  if (entry.kind === "evidence") return text("查看凭据");
  if (entry.kind !== "summary")
    return text(entry.kind === "plan" ? "审批意见" : entry.kind === "issue" ? "查看问题" : "查看成果");
  const titles: Record<string, string> = {
    work: "工作详情",
    goals: "项目目标",
    messages: "成员消息",
    assignments: "工作委派",
    members: "组织成员",
    control: "复查理由",
    effectDecisions: "外部操作核实记录",
  };
  return text(titles[entry.key] ?? names[entry.key] ?? "查看详情");
});
function excerpt(raw: unknown) {
  const value = String(raw ?? "").trim();
  return value.length > 96 ? value.slice(0, 96).replace(/[\uD800-\uDBFF]$/, "") + "…" : value;
}
function summaryFields(key: string, row: Row) {
  const fields = key === "control" ? ["review_actor", "review_reason", "follow_up_at"] : visibleColumns(key);
  const entries = fields.map((field) => {
    let value = display.value.cell(row, field);
    if (field === "execution") value = executionFor(row, key);
    if (field === "dependencies") value = String(inputsFor(row));
    return [
      text(field === "execution" ? (key === "members" ? "默认执行方式" : "节点执行方式") : (titles[field] ?? field)),
      value,
    ];
  });
  if (key === "assignments") {
    const work = records.value.history?.find((w) => w.id === row.origin_plan_work_id);
    if (work?.criteria) entries.push([text("验收标准"), String(work.criteria)]);
    if (work?.reviewer) entries.push([text("验收人"), display.value.person(work.reviewer)]);
  }
  if (key === "goals" && goalControl.value?.id === row.id) {
    const rule = goalControl.value;
    entries.push([text("达成判据"), display.value.cell(rule, "criterion")]);
    if (rule.evidence_key) entries.push([text("达成证据"), String(rule.evidence_key)]);
    if (rule.target_quantity) entries.push([text("目标数量"), rule.target_quantity + " " + rule.unit]);
  }
  return entries.filter(([, value]) => value !== "—");
}
function readCell(key: string, row: Row) {
  if (key === "reviews" || key === "deliveries") return inspect(row);
  if (key === "evidence" && mayReadEvidence.value) {
    detail.value = { kind: "evidence", row };
    return;
  }
  if (key === "issues" && mayReadIssue(row)) {
    detail.value = { kind: "issue", row };
    return;
  }
  if (key === "decisions" && relatedRecord(row)) {
    detail.value = relatedRecord(row);
    return;
  }
  detail.value = { kind: "summary", key, row };
}
const context = ref<Row>();
const bindingActor = computed(() => String(form.value.actor || ""));
watch(bindingActor, (actor) => {
  execution.value = memberDefault(records.value.members?.find((row) => row.actor_id === actor));
});
function executionFor(row: Row, key: string) {
  const resources = catalogue.value?.resources ?? [];
  if (key === "members") return executionLabel(resources, memberDefault(row));
  const node = catalogue.value?.plan?.tasks.find((t) => t.key === row.work_key);
  if (!node) return "—";
  if (!node.execution && node.workflow) return text("OntoPlato 工作流") + " · v" + node.workflow.version;
  if (!node.execution) {
    const person = records.value.members?.find((m) => m.actor_id === node.assignee);
    if (person) return text("沿用成员设置") + " · " + executionLabel(resources, memberDefault(person));
  }
  return executionLabel(resources, node.execution);
}
function inputsFor(row: Row) {
  const inputs = records.value.edges?.filter((e) => e.consumer_plan_work_id === row.id) ?? [];
  if (!inputs.length) return row.dependencies || "—";
  const labels = inputs.map((edge) => {
    const source = records.value.work?.find((w) => w.id === edge.producer_plan_work_id);
    return source?.title && source.work_key === edge.input_slot_key ? source.title : "";
  });
  return labels.every(Boolean) && String(row.dependencies).split(", ").length === labels.length
    ? labels.join("、")
    : row.dependencies;
}
function visibleColumns(key: string) {
  if (key === "members")
    return columns(key)
      .filter((f) => !["adapter", "agent_ref"].includes(f))
      .concat("execution");
  if (key === "work" && catalogue.value?.plan) return [...columns(key), "execution"];
  return columns(key);
}
const currentGoal = computed(() => records.value.goals?.find((row) => Number(row.active) === 1));
const goalControl = computed(() => records.value.control?.find((row) => row.id === currentGoal.value?.id));
const recurring = computed(() => byPeriod(currentGoal.value?.kind));
const goalForm = computed(() => selected.value === "CreateProject" || selected.value === "ReviseGoal");
const dateFields = new Set(["dueAt", "startsAt", "endsAt", "occurredAt", "validUntil"]);
const fields = computed(() =>
  selected.value
    ? Object.entries(commands[selected.value][2]).filter(
        ([key]) =>
          !automaticFields.has(key) &&
          !["adapter", "agentRef", "plan:json", "projectKey"].includes(key) &&
          goalFieldVisible(selected.value!, key, form.value) &&
          (key !== "periodKey" || recurring.value || !currentGoal.value),
      )
    : [],
);
const visibleFields = computed(() =>
  fields.value.filter(([key]) => {
    if (selected.value === "SubmitDeliverable" && ["content", "item"].includes(key)) return false;
    if (deciding.value && key === "reason" && !decisionChosen.value) return false;
    if (
      ["revisionId", "assignmentId", "draftId", "planId", "issueId"].includes(key) &&
      form.value[key] &&
      options.value[key]?.length === 1
    )
      return false;
    return true;
  }),
);
const options = computed<Record<string, Choice[]>>(() => {
  if (!selected.value) return {};
  const list = choices(selected.value, records.value, display.value, currentUser);
  if (selected.value === "BindRole") list.actor = remoteOptions.value;
  if (selected.value === "ResolveIssue" && !owner.value)
    list.issueId = list.issueId.filter((i) =>
      records.value.issues?.some((r) => r.id === i.value && r.owner_id === currentUser),
    );
  if (selected.value === "AskMember" && !manages.value)
    list.assignmentId = list.assignmentId.filter((i) =>
      records.value.assignments?.some((a) => a.id === i.value && a.actor_id === currentUser),
    );
  if (["ProposePlan", "ApprovePlan", "RejectPlan"].includes(selected.value)) {
    for (const field of ["draftId", "planId"]) list[field] = list[field].filter((i) => i.value === planId.value);
  }
  if (goalForm.value && byPeriod(form.value.kind)) {
    list.criterion = list.criterion.filter((c) => ["combined", "evidence"].includes(c.value));
  }
  return list;
});
function memberSelected(value: string) {
  form.value.actor = value;
  memberName.value = remoteOptions.value.find((item) => item.value === value)?.label ?? "";
}
function missing(field: string) {
  return checked.value && field !== "validUntil" && String(form.value[field] ?? "").trim() === "";
}
async function searchMembers(keyword: string) {
  search?.abort();
  const controller = new AbortController();
  search = controller;
  searching.value = true;
  formError.value = "";
  try {
    const list = await directory({ kind: "member", keyword, limit: 50 }, controller.signal);
    if (controller.signal.aborted) return;
    remoteOptions.value = list.map(({ id, name }) => ({
      value: id,
      label: list.some((other) => other.id !== id && other.name === name) ? name + " · " + id.slice(-6) : name,
    }));
  } catch {
    if (!controller.signal.aborted) {
      remoteOptions.value = [];
      formError.value = text("成员加载失败，请重试");
    }
  } finally {
    if (!controller.signal.aborted) searching.value = false;
  }
}
function close() {
  turnId.value = undefined;
  search?.abort();
  selected.value = undefined;
  form.value = {};
  remoteOptions.value = [];
  searching.value = false;
}
function tone(value: unknown) {
  if (["fulfilled", "accepted", "satisfied", "approved", "active", "resolved"].includes(String(value)))
    return "success";
  if (["rework", "rejected", "unsatisfied", "open", "reviewing", "proposed"].includes(String(value))) return "warning";
  if (["working", "assigned", "in_progress", "submitted", "issued"].includes(String(value))) return "primary";
  return "info";
}
const busy = ref(false);
const saving = ref(false);
const error = ref("");
const feedback = ref("");
const selected = ref<Command>();
const formError = ref("");
const project = computed(() => projects.value.find((row) => row.id === projectId.value));
const owner = computed(() => Boolean(currentUser && currentUser === project.value?.owner_id));
const assignedRole = (role: string) =>
  records.value.members?.some((m) => m.actor_id === currentUser && m.role === role);
const grants = computed(() =>
  projectActions(
    access.value?.actions ?? {},
    owner.value,
    records.value.members?.filter((m) => m.actor_id === currentUser).map((m) => String(m.role)) ?? [],
  ),
);
const manages = computed(() => owner.value || assignedRole("pm"));
const mayReadEvidence = computed(
  () =>
    manages.value || assignedRole("coordinator") || (!records.value.members && !!access.value?.actions.EvaluateGoal),
);
const goalEvidence = computed(() => {
  const key = selected.value === "RecordObservation" ? form.value.evidenceKey : goalControl.value?.evidence_key;
  const period = records.value.periods?.find(
    (p) => p.goal_id === currentGoal.value?.id && p.period_key === form.value.periodKey,
  );
  return (
    records.value.evidence
      ?.filter((e) => {
        if (period)
          return (
            Date.parse(String(e.occurred_at)) >= Date.parse(String(period.starts_at)) &&
            Date.parse(String(e.occurred_at)) < Date.parse(String(period.ends_at))
          );
        return key && key === e.evidence_key;
      })
      .sort((a, b) => Number(b.source_version) - Number(a.source_version)) ?? []
  );
});
function mayInspect(row: Row) {
  if (!currentUser) return false;
  if (
    row.submitted_by === currentUser ||
    records.value.reviews?.some((r) => r.id === row.id && r.reviewer === currentUser)
  )
    return true;
  const task = records.value.assignments?.find((a) => a.id === row.assignment_id);
  const work = records.value.history?.find((w) => w.id === task?.origin_plan_work_id);
  return (
    (owner.value && (!verdict(row) || verdict(row) === "accepted")) ||
    work?.reviewer === currentUser ||
    (!work?.reviewer && !!access.value?.actions.AcceptWork)
  );
}
function mayReadIssue(row: Row) {
  return (
    manages.value ||
    assignedRole("coordinator") ||
    row.owner_id === currentUser ||
    records.value.assignments?.some((a) => a.id === row.assignment_id && a.actor_id === currentUser)
  );
}
function relatedRecord(row: Row): Detail | undefined {
  if (row.kind === "goal" && mayReadEvidence.value) {
    const binding = records.value.bindings?.find((link) => link.decision_id === row.id);
    const record = records.value.evidence?.find((e) => e.id === binding?.evidence_id);
    if (record) return { kind: "evidence", row: record };
  }
  const sources: Record<string, string> = { acceptance: "deliveries", plan: "plans", coordination: "issues" };
  const record = records.value[sources[String(row.kind)]]?.find((item) => item.id === row.subject_id);
  if (!record) return;
  if (row.kind === "acceptance" && mayInspect(record)) return { kind: "delivery", row: record };
  if (row.kind === "plan" && manages.value) return { kind: "plan", row: record };
  if (row.kind === "coordination" && mayReadIssue(record)) return { kind: "issue", row: record };
}
const effectDialog = ref<{ row: Row; action: string; retry: boolean }>();
const draftAssignment = ref<Row>();
const canDraft = computed(() =>
  Boolean(
    project.value?.status === "active" &&
      currentUser &&
      access.value?.actions.RequestDraft &&
      access.value.actions.SubmitDeliverable,
  ),
);
async function closeDraft(saved: boolean) {
  draftAssignment.value = undefined;
  feedback.value = saved ? text("操作成功") : "";
  await refresh(true, projectId.value);
}
function effectAction(key: string) {
  if (!owner.value) return;
  if (key === "effects") return access.value?.actions.ResolveIssue;
  if (key === "effectDecisions") return access.value?.actions.RetryExecution;
}
function reviewEffect(key: string, row: Row) {
  const action = effectAction(key);
  if (action) {
    feedback.value = "";
    effectDialog.value = { row, action, retry: key === "effectDecisions" };
  }
}
async function effectSaved(id: string) {
  effectDialog.value = undefined;
  feedback.value = text("操作成功");
  await refresh(true, id);
}
const plan = computed(() => records.value.plans?.find((row) => row.id === planId.value));
const guide = computed(() =>
  project.value && access.value && !busy.value && !error.value
    ? nextStep(project.value, section.value, records.value, grants.value, currentUser, plan.value)
    : undefined,
);
const primary = computed(() => {
  const step = guide.value;
  if (step?.section && step.section !== section.value) return;
  return step?.command;
});
const openTasks = computed(
  () => records.value.assignments?.filter((a) => !["revoked", "closed"].includes(String(a.status))) ?? [],
);
const myReview = computed(() => records.value.reviews?.some((r) => r.reviewer === currentUser));
function rowAction(command: Command, row: Row) {
  open(command);
  selectReference(
    form.value,
    command === "AcceptWork" || command === "RequestRework" ? "revisionId" : "assignmentId",
    row.id,
    records.value,
  );
}
const chosenReview = computed(() => records.value.reviews?.find((row) => row.id === form.value.revisionId));
const chosenAssignment = computed(() =>
  records.value.assignments?.find((row) => row.id === (chosenReview.value?.assignment_id ?? form.value.assignmentId)),
);
const selectedWork = computed(() =>
  records.value.history?.find((row) => row.id === chosenAssignment.value?.origin_plan_work_id),
);
const chosenIssue = computed(() => records.value.issues?.find((i) => i.id === form.value.issueId));
const message = computed(() => records.value.messages?.find((m) => m.id === form.value.messageId));
const deciding = computed(() => selected.value === "AcceptWork" || selected.value === "RequestRework");
const planDecision = computed(
  () => selected.value && ["ProposePlan", "ApprovePlan", "RejectPlan"].includes(selected.value),
);
const planReady = computed(
  () => planId.value && (form.value.planId || form.value.draftId) === planId.value && records.value.work?.length,
);
const decisionsByDelivery = computed(
  () => new Map(records.value.decisions?.filter((d) => d.kind === "acceptance").map((d) => [d.subject_id, d.verdict])),
);
const accepted = computed(
  () => records.value.deliveries?.filter((row) => verdict(row) === "accepted" && mayInspect(row)) ?? [],
);
function verdict(row: Row) {
  return decisionsByDelivery.value.get(row.id);
}
function latestDelivery(assignment: Row) {
  return records.value.deliveries?.find((row) => row.assignment_id === assignment.id);
}
const returned = computed(() => returnedAssignments(records.value));
function inspect(row: Row) {
  const pending = records.value.reviews?.find((v) => v.id === row.id && v.reviewer === currentUser);
  detail.value = pending ? { kind: "review", row: pending } : { kind: "delivery", row };
}
function editDelivery(item: string, content: string) {
  form.value.item = item;
  form.value.content = content;
}
const needsContext = computed(() => {
  if (deciding.value) return !chosenReview.value || context.value?.id !== chosenReview.value.id;
  if (selected.value === "ResolveIssue") return !chosenIssue.value || context.value?.id !== chosenIssue.value.id;
  if (selected.value === "SubmitDeliverable") return !chosenAssignment.value || !form.value.item;
  if (planDecision.value) return !planReady.value;
  if (selected.value === "ReplyMessage") return !message.value;
  return false;
});
watch(chosenAssignment, () => {
  if (selected.value === "SubmitDeliverable") editDelivery("", "");
});
const decisionChosen = ref(false);
function chooseDecision(command: "RequestRework" | "AcceptWork") {
  if (selected.value !== command) form.value.reason = "";
  decisionChosen.value = true;
  selected.value = command;
  checked.value = false;
}
watch([chosenReview, chosenIssue], ([review, issue], [priorReview, priorIssue]) => {
  context.value = undefined;
  positive.value = gap.value = "";
  if (priorReview && review) form.value.reason = "";
  if (priorIssue && issue) form.value.resolution = "";
  decisionChosen.value = !(grants.value.AcceptWork && grants.value.RequestRework);
});
watch(projectId, () => {
  detail.value = undefined;
  thread.value = "";
});
const graph = computed(() => workGraph(records.value.work ?? [], records.value.edges ?? []));
const actions = computed(() =>
  (Object.keys(commands) as Command[]).filter(
    (key) =>
      commands[key][0] === section.value &&
      key !== primary.value &&
      !["PauseProject", "ResumeProject", "TerminateProject"].includes(key) &&
      (!["StartWork", "SubmitDeliverable", "AcceptWork", "RequestRework"].includes(key) || !currentUser) &&
      (key !== "ReassignWork" || openTasks.value.length > 0) &&
      (key !== "ReportBlocker" || openTasks.value.some((a) => a.actor_id === currentUser)) &&
      (key !== "RequestPlan" || !!records.value.members?.some((m) => m.role === "pm")) &&
      !["closed", "terminated"].includes(String(project.value?.status)) &&
      (key !== "ResolveIssue" ||
        records.value.issues?.some((i) => i.status === "open" && (owner.value || i.owner_id === currentUser))) &&
      (key !== "ReplyMessage" ||
        records.value.messages?.some((m) => Number(m.pending) === 1 && m.recipient === currentUser)) &&
      (key !== "AskMember" || openTasks.value.some((a) => manages.value || a.actor_id === currentUser)) &&
      (key !== "ProposePlan" || plan.value?.status === "draft") &&
      (!["ApprovePlan", "RejectPlan"].includes(key) || (owner.value && plan.value?.status === "proposed")) &&
      (key !== "CloseProject" || (owner.value && project.value?.status === "active")) &&
      grants.value[key] &&
      (key !== "DefinePeriod" || recurring.value || !currentGoal.value) &&
      (key !== "CloseProject" || !recurring.value) &&
      (key !== "RecordContribution" || !goalControl.value || !!goalControl.value.target_quantity),
  ),
);
const tables = computed(() => sections[section.value].slice(1));
const visibleTables = computed(() => {
  if (section.value === "coordination") {
    const extra = ["effects", "effectDecisions"].filter((key) => records.value[key]?.length);
    return [...extra, ...tables.value];
  }
  if (section.value !== "goals") return tables.value;
  return [
    "goals",
    ...(recurring.value && records.value.periods?.length ? ["periods"] : []),
    ...(records.value.evaluations?.length ? ["evaluations"] : []),
    ...(records.value.contributions?.length ? ["contributions"] : []),
    "evidence",
  ];
});
const send = commandSender();
let pending: AbortController | undefined;

function directIntent() {
  const hash = window.location.hash;
  const query = hash.includes("?") ? hash.slice(hash.indexOf("?") + 1) : "";
  const params = new URLSearchParams(query || window.location.search);
  const project = params.get("projectId") || params.get("project") || undefined;
  const view = params.get("workspace") || params.get("view");
  return { projects: view === "projects" || Boolean(project), project };
}

async function refreshWorkAccess() {
  pending?.abort();
  const controller = new AbortController();
  pending = controller;
  busy.value = true;
  error.value = "";
  access.value = undefined;
  try {
    const capabilities = await loadAccess();
    if (!controller.signal.aborted) access.value = capabilities;
  } catch (cause) {
    if (!controller.signal.aborted) error.value = failure(cause);
  } finally {
    if (!controller.signal.aborted) busy.value = false;
  }
}

async function changeWorkspace(mode: WorkspaceMode) {
  if (saving.value || workspaceMode.value === mode) return;
  detail.value = undefined;
  feedback.value = "";
  workspaceMode.value = mode;
  if (mode === "projects") {
    await refresh(true);
  } else if (!access.value) {
    await refreshWorkAccess();
  } else {
    await nextTick();
    void myWork.value?.refresh();
  }
}

async function refresh(refreshProjects = false, preferred = "") {
  pending?.abort();
  catalogue.value = undefined;
  catalogueError.value = "";
  const controller = new AbortController();
  pending = controller;
  const signal = controller.signal;
  const read = (key: string, scope = projectId.value) => rows(key, scope, signal);
  busy.value = true;
  error.value = "";
  try {
    if (refreshProjects) {
      access.value = undefined;
      const capabilities = await loadAccess();
      if (signal.aborted) return;
      access.value = capabilities;
      if (!capabilities.installed) {
        projects.value = [];
        records.value = {};
        return;
      }
      const list = await read("projects");
      if (signal.aborted) return;
      projects.value = list;
      const requested = preferred || projectId.value || sessionStorage.getItem(projectMemory);
      projectId.value = list.find((row) => row.id === requested)?.id ?? list[0]?.id ?? "";
      if (projectId.value) sessionStorage.setItem(projectMemory, projectId.value);
    }
    if (!project.value) {
      records.value = {};
      return;
    }
    const data: Records = {};
    if (section.value === "plan") {
      const plans = await read("plans");
      if (signal.aborted) return;
      data.plans = plans.sort((a, b) => Number(b.plan_no) - Number(a.plan_no));
      planId.value = plans.find((row) => row.id === planId.value)?.id ?? plans[0]?.id ?? "";
      if (planId.value) {
        [data.work, data.edges] = await Promise.all([read("work", planId.value), read("edges", planId.value)]);
      }
    } else {
      await Promise.all(
        tables.value.map(async (key) => {
          data[key] = await read(key);
        }),
      );
    }
    if (signal.aborted) return;
    // A missing optional lookup must not suppress a permitted table.
    const lookups = [...(references[section.value] ?? [])];
    if (section.value === "goals") lookups.push("contributions");
    if (!lookups.includes("members") && !data.members) lookups.push("members");
    if (section.value === "goals" && project.value.status === "active") {
      lookups.push("assignments", "history", "issues");
      if (owner.value || access.value?.actions.EvaluateGoal || access.value?.actions.SubmitDeliverable)
        lookups.push("deliveries", "decisions");
      if (access.value?.actions.AcceptWork || access.value?.actions.RequestRework) lookups.push("reviews");
    }
    if (project.value.status === "planning" && access.value?.actions.SavePlanDraft) {
      if (section.value === "goals") lookups.push("plans");
      if (section.value === "people") lookups.push("plans");
    }
    if (section.value === "coordination" && owner.value) lookups.push("effectDecisions");
    await Promise.all(
      lookups.map(async (key) => {
        try {
          data[key] = await read(key);
        } catch {
          if (key !== "members" && key !== "history") data[key] = [];
        }
      }),
    );
    if (signal.aborted) return;
    if (data.reviews && currentUser) data.reviews = data.reviews.filter((r) => r.reviewer === currentUser);
    data.effectDecisions?.sort((a, b) => Date.parse(String(b.decided_at)) - Date.parse(String(a.decided_at)));
    if (data.effects?.length) {
      data.effects.sort((a, b) => Date.parse(String(a.review_due_at)) - Date.parse(String(b.review_due_at)));
    }
    if (data.effects?.length || data.effectDecisions?.length) {
      const reviews = new Set([...(data.effects ?? []), ...(data.effectDecisions ?? [])].map((row) => row.id));
      data.issues = data.issues.filter((row) => !reviews.has(row.id));
    }
    data.evaluations?.sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
    data.periods?.sort((a, b) => String(b.starts_at).localeCompare(String(a.starts_at)));
    data.decisions?.sort((a, b) => String(b.decided_at).localeCompare(String(a.decided_at)));
    data.messages?.sort((a, b) => String(b.sent_at).localeCompare(String(a.sent_at)));
    data.deliveries?.sort((a, b) => String(b.submitted_at).localeCompare(String(a.submitted_at)));
    data.work?.sort((a, b) => String(a.work_key).localeCompare(String(b.work_key), undefined, { numeric: true }));
    const editingPlan = section.value === "plan" && access.value?.actions.SavePlanDraft;
    const editingMember = section.value === "people" && access.value?.actions.SetRuntimeBinding;
    if (editingPlan || editingMember) {
      try {
        const available = await projectResources(projectId.value, editingPlan ? planId.value : undefined, signal);
        if (signal.aborted) return;
        catalogue.value = available;
      } catch {
        if (signal.aborted) return;
        catalogueError.value = text("无法加载执行资源，请检查项目权限或刷新重试。");
      }
    }
    const names = await resolveMembers({ ...data, projects: [project.value] }, signal).catch(
      () => new Map<string, string>(),
    );
    if (!signal.aborted) {
      people.value = names;
      records.value = data;
    }
  } catch (e) {
    if (!signal.aborted) {
      if (refreshProjects) projects.value = [];
      records.value = {};
      error.value = failure(e);
    }
  } finally {
    if (!signal.aborted) busy.value = false;
  }
}
async function enable() {
  saving.value = true;
  error.value = "";
  try {
    await install();
    await refresh(true);
  } catch (e) {
    error.value = failure(e);
  } finally {
    saving.value = false;
  }
}
function changeProject() {
  sessionStorage.setItem(projectMemory, projectId.value);
  planId.value = "";
  records.value = {};
  feedback.value = "";
  void refresh();
}
function selectPlan(row: Row) {
  if (planId.value === row.id) return;
  records.value = { plans: records.value.plans };
  planId.value = row.id;
  void refresh();
}
function open(command: Command) {
  decisionChosen.value = !(grants.value.AcceptWork && grants.value.RequestRework);
  context.value = undefined;
  positive.value = gap.value = "";
  initialNode.value = 0;
  turnId.value = undefined;
  checked.value = false;
  memberName.value = "";
  if (command === "CreateProject") suggestedKey.value = "P-" + randomId().slice(0, 8).toUpperCase();
  const defaults: Record<string, string> = { kind: "delivery", latePolicy: "record" };
  form.value = {};
  for (const field of Object.keys(commands[command][2])) {
    const [name, type] = field.split(":");
    form.value[field] = type === "bool" ? false : (defaults[name] ?? "");
  }
  feedback.value = "";
  formError.value = "";
  selected.value = command;
  if (command === "ReviseGoal" && currentGoal.value) {
    form.value.objective = String(currentGoal.value.objective ?? "");
    form.value.kind = String(currentGoal.value.kind ?? "delivery");
    const dueAt = String(currentGoal.value.due_at ?? "");
    form.value.dueAt = dueAt && Number.isFinite(Date.parse(dueAt)) ? new Date(dueAt).toISOString() : "";
    const control = goalControl.value;
    if (control) {
      form.value.criterion = String(control.criterion ?? "");
      form.value.evidenceKey = String(control.evidence_key ?? "");
      form.value.targetQuantity = String(control.target_quantity ?? "");
      form.value.unit = String(control.unit ?? "");
      form.value.latePolicy = String(control.late_policy ?? "record");
    }
  }
  if (command === "RecordObservation" && !recurring.value)
    form.value.evidenceKey = String(goalControl.value?.evidence_key ?? "");
  if (command === "RecordObservation") {
    form.value["sourceVersion:number"] = String(Number(goalEvidence.value[0]?.source_version ?? 0) + 1);
    form.value.occurredAt = new Date().toISOString();
  }
  if (command === "RecordContribution") form.value.unit = String(goalControl.value?.unit ?? "");
  if (command === "BindRole") {
    form.value.role = "worker";
    void searchMembers("");
  }
  if (command === "SetRuntimeBinding") execution.value = undefined;
  if (command === "SavePlanDraft") {
    const current = catalogue.value?.plan;
    const status = plan.value?.status;
    const draft =
      current && (status === "active" || status === "draft" || status === "rejected")
        ? draftOf(current, status === "active")
        : { tasks: [newTask({ tasks: [] })] };
    form.value["plan:json"] = JSON.stringify(draft, null, 2);
    if (current && status === "draft" && plan.value) {
      form.value.draftId = plan.value.id;
      form.value["draftRevision:number"] = String(plan.value.draft_revision);
    }
  }
  for (const [key] of fields.value) {
    const items = options.value[key];
    if (!items?.length) continue;
    if (key === "planId" || key === "draftId") {
      if (items.some((item) => item.value === planId.value))
        selectReference(form.value, key, planId.value, records.value);
    } else if (items.length === 1 && ["assignmentId", "revisionId", "messageId", "issueId"].includes(key)) {
      selectReference(form.value, key, items[0].value, records.value);
    }
  }
}
async function previewTurn(turn: Turn) {
  const suggestion = turn.suggestion;
  if (!suggestion || turn.confirmed || saving.value || busy.value || !project.value) return;
  const { command, assignee, reviewer, criteria, title, reason, role } = suggestion;
  const scope = projectId.value;
  const target = commands[command][0] as keyof typeof sections;
  saving.value = true;
  try {
    section.value = target;
    await nextTick();
    await refresh(true, scope);
    if (!project.value || error.value || projectId.value !== scope || !grants.value[command]) return;
    if (turn.revision !== Number(project.value.rev)) {
      error.value = text("项目已更新，请重新提出请求。");
      return;
    }
    if (command === "CloseProject" && recurring.value) {
      error.value = text("周期和持续目标按期评估。");
      return;
    }
    const refs: Partial<Record<Command, string>> = {
      StartWork: "assignmentId",
      SubmitDeliverable: "assignmentId",
      AcceptWork: "revisionId",
      RequestRework: "revisionId",
      ProposePlan: "draftId",
      ApprovePlan: "planId",
      RejectPlan: "planId",
    };
    const refKey = refs[command];
    if (refKey) {
      const eligible = choices(command, records.value, display.value, currentUser)[refKey];
      if (!eligible.length) {
        feedback.value = text("当前没有可办理的记录，请查看项目最新进展。");
        chatting.value = false;
        return;
      }
      if (["planId", "draftId"].includes(refKey) && !eligible.some((o) => o.value === planId.value)) {
        planId.value = eligible[0].value;
        await refresh();
        if (error.value || projectId.value !== scope) return;
      }
    }
    open(command);
    turnId.value = turn.id;
    if (command === "BindRole") {
      if (role) {
        const match = options.value.role.find((r) => r.label === role || r.value === role);
        form.value.role = match?.value ?? "";
      }
      if (assignee) {
        await searchMembers(assignee);
        const matched = remoteOptions.value.filter((p) => p.label === assignee);
        if (matched.length === 1) memberSelected(matched[0].value);
      }
    }
    if (command === "SavePlanDraft" && title) {
      const draft: Plan = JSON.parse(String(form.value["plan:json"]));
      if (!catalogue.value?.plan || !["active", "draft", "rejected"].includes(String(plan.value?.status)))
        draft.tasks = [];
      const resolve = (name: string | undefined, options: Choice[]) => {
        if (!name) return "";
        const candidates = options.filter((c) =>
          name === "我" ? c.value === currentUser : people.value.get(c.value) === name,
        );
        return candidates.length === 1 ? candidates[0].value : "";
      };
      initialNode.value = draft.tasks.length;
      draft.tasks.push({
        ...newTask(draft),
        title,
        criteria,
        assignee: resolve(assignee, options.value.workers),
        reviewer: resolve(reviewer, options.value.reviewers),
      });
      form.value["plan:json"] = JSON.stringify(draft, null, 2);
    }
    if (reason && "reason" in form.value) form.value.reason = reason;
    if (title && options.value.assignmentId && "assignmentId" in form.value) {
      const matching = options.value.assignmentId.filter((o) => o.label.includes(title));
      selectReference(form.value, "assignmentId", matching.length === 1 ? matching[0].value : "", records.value);
    }
  } finally {
    saving.value = false;
  }
}

async function save() {
  const command = selected.value;
  if (!command || saving.value || !access.value || needsContext.value || (deciding.value && !decisionChosen.value))
    return;
  checked.value = true;
  if (fields.value.some(([key]) => missing(key))) {
    formError.value = "";
    return;
  }
  saving.value = true;
  formError.value = "";
  try {
    const input = { ...form.value };
    if (deciding.value && context.value?.purpose) input.purpose = String(context.value.purpose);
    if (command === "RequestRework") {
      input.reason = [
        positive.value.trim() && text("可以保留") + " · " + positive.value.trim(),
        gap.value.trim() && text("不符合要求的地方") + " · " + gap.value.trim(),
        text("请补充或修改") + " · " + String(input.reason).trim(),
      ]
        .filter(Boolean)
        .join("\n");
      if (input.reason.length > 2000) throw Error(text("退回意见合计不能超过 2000 个字符。"));
    }
    if (command === "CreateProject" && !String(input.projectKey).trim()) input.projectKey = suggestedKey.value;
    if (recurring.value && ["EvaluateGoal", "RecordContribution"].includes(command) && !String(input.periodKey).trim())
      throw Error(text("请选择目标期次"));
    const resources = catalogue.value?.resources ?? [];
    if (command === "SetRuntimeBinding") {
      const target = execution.value;
      if (!target || !input.actor) throw Error(text("请填写所有必填项"));
      delete input.adapter;
      delete input.agentRef;
      if ("adapter" in target && !resourceFor(resources, target)) throw Error(text("请选择可用的执行资源"));
      Object.assign(input, target);
    }
    if (command === "SavePlanDraft") {
      editor.value?.validate();
      input["plan:json"] = planByName(String(input["plan:json"]), people.value, records.value.members ?? []);
      validateSelections(JSON.parse(input["plan:json"]), resources);
    }
    const id = await send(access.value.actions[command], command, input, project.value, turnId.value);
    close();
    feedback.value = command === "BindRole" ? memberName.value + " · " + text("已加入项目") : text("操作成功");
    if (command === "CreateProject") section.value = "goals";
    planId.value = "";
    await refresh(true, id);
  } catch (e) {
    formError.value = failure(e);
  } finally {
    saving.value = false;
  }
}
onMounted(() => {
  const intent = directIntent();
  if (intent.projects) {
    workspaceMode.value = "projects";
    void refresh(true, intent.project ?? "");
  } else {
    void refreshWorkAccess();
  }
});
onBeforeUnmount(() => {
  pending?.abort();
  search?.abort();
});
watch(section, () => {
  if (saving.value) return;
  records.value = {};
  feedback.value = "";
  void refresh();
});
</script>

<template>
  <div class="project-layout">
    <main class="taxis-page" :aria-busy="busy">
      <header>
        <h1>Taxis</h1>
        <nav class="workspace-switch" :aria-label="text('Taxis 工作入口')">
          <button
            type="button"
            :class="{ active: workspaceMode === 'work' }"
            :aria-pressed="workspaceMode === 'work'"
            :disabled="saving"
            @click="changeWorkspace('work')"
          >
            <Inbox :size="16" aria-hidden="true" />{{ text("我的工作") }}
          </button>
          <button
            type="button"
            :class="{ active: workspaceMode === 'projects' }"
            :aria-pressed="workspaceMode === 'projects'"
            :disabled="saving"
            @click="changeWorkspace('projects')"
          >
            <FolderKanban :size="16" aria-hidden="true" />{{ text("我的项目") }}
          </button>
        </nav>
        <el-button
          v-if="workspaceMode === 'projects' && project && currentUser && access?.installed"
          :disabled="busy || saving"
          :aria-expanded="chatting"
          :type="chatting ? 'primary' : 'default'"
          plain
          @click="chatting = !chatting"
        >
          <MessageSquare :size="16" aria-hidden="true" />{{ text("项目会话") }}
        </el-button>
        <el-button
          v-if="workspaceMode === 'projects'"
          :loading="busy"
          :disabled="saving"
          @click="refresh(true)"
          >{{ text("刷新") }}</el-button
        >
        <el-button
          v-if="workspaceMode === 'projects' && access?.actions.CreateProject"
          type="primary"
          :disabled="saving || busy"
          @click="open('CreateProject')"
          >{{ text("创建项目") }}</el-button
        >
      </header>
      <el-alert v-if="error" type="error" :title="error" :closable="false" />
      <el-alert
        v-if="workspaceMode === 'projects' && feedback"
        type="success"
        :title="feedback"
        @close="feedback = ''"
      />
      <p v-if="workspaceMode === 'work' && !access && busy" class="taxis-loading" role="status">
        {{ text("正在核对 Taxis 开通状态…") }}
      </p>
      <template v-if="access?.installed">
        <template v-if="workspaceMode === 'projects'">
        <div v-if="project" class="project-picker">
          <el-select
            v-model="projectId"
            filterable
            :aria-label="text('项目')"
            :disabled="saving"
            @change="changeProject"
          >
            <el-option
              v-for="item in projects"
              :key="item.id"
              :value="item.id"
              :label="[item.title, item.project_key].filter(Boolean).join(' · ')"
            />
          </el-select>
          <el-tag disable-transitions :type="tone(project.status)">{{ translated("status", project.status) }}</el-tag>
          <span>{{ text("项目负责人") }} · {{ display.person(project.owner_id) }}</span>
          <span>{{ text("版本") }} {{ project.rev }}</span>
          <details class="reference">
            <summary>{{ text("技术详情") }}</summary>
            <code>{{ project.id }}</code>
          </details>
        </div>
        <el-empty
          v-else-if="!busy && !error"
          :description="text(access.actions.CreateProject ? '创建第一个项目，设定交付目标。' : '暂无可查看的项目')"
        >
          <template v-if="access.actions.CreateProject">
            <p>{{ text("写下目标，邀请同事，再安排工作和验收。") }}</p>
            <el-button type="primary" @click="open('CreateProject')">{{ text("创建第一个项目") }}</el-button>
          </template>
        </el-empty>
        <section v-if="project">
          <el-tabs v-model="section">
            <el-tab-pane v-for="(group, key) in sections" :key="key" :name="key" :label="text(group[0])" />
          </el-tabs>
          <div v-if="guide" class="guide">
            <component
              :is="guide.section === 'people' ? Users : project.status === 'closed' ? CircleCheck : ClipboardList"
              :size="21"
              aria-hidden="true"
            />
            <div>
              <strong>{{ text(guide.heading) }}</strong>
              <p>{{ text(guide.detail) }}</p>
            </div>
            <el-button v-if="primary" type="primary" :disabled="saving" @click="open(primary)">
              {{ text(primary === "SavePlanDraft" ? "编排工作" : commands[primary][1]) }}
            </el-button>
            <el-button
              v-else-if="guide.section && guide.section !== section && guide.link"
              type="primary"
              :disabled="saving"
              @click="section = guide.section"
              >{{ text(guide.link) }}<ArrowRight :size="16" aria-hidden="true"
            /></el-button>
          </div>
          <div v-if="actions.length" class="actions">
            <el-button v-for="key in actions" :key="key" :disabled="busy || saving || !!error" @click="open(key)">{{
              text(commands[key][1])
            }}</el-button>
          </div>
          <record-detail
            v-if="
              section === 'plan' &&
              plan?.status === 'rejected' &&
              (owner || records.members?.some((m) => m.actor_id === currentUser && m.role === 'pm'))
            "
            kind="plan"
            :row="plan"
            :project-id="projectId"
            :records="records"
            :display="display"
          />
          <p
            v-if="
              section === 'tasks' &&
              records.issues?.some((i) =>
                records.assignments?.some((a) => a.actor_id === currentUser && a.id === i.assignment_id),
              )
            "
          >
            <el-button link type="primary" @click="section = 'coordination'">{{
              text("查看我报告的问题和处理结果")
            }}</el-button>
          </p>
          <div v-if="section === 'goals' && goalControl" class="goal-control">
            <span>{{ text("达成判据") }} · {{ display.cell(goalControl, "criterion") }}</span>
            <span v-if="goalControl.evidence_key">{{ text("达成证据") }} · {{ goalControl.evidence_key }}</span>
            <span v-if="goalControl.target_quantity"
              >{{ text("目标数量") }} · {{ goalControl.target_quantity }} {{ goalControl.unit }}</span
            >
            <span v-if="currentGoal?.due_at">{{ display.cell(goalControl, "late_policy") }}</span>
            <span v-if="goalControl.review_actor"
              >{{ display.cell(goalControl, "review_actor") }} ·
              {{ display.cell(goalControl, "review_condition") }}</span
            >
            <span v-if="goalControl.follow_up_at"
              >{{ text("下次复查") }} · {{ display.cell(goalControl, "follow_up_at") }}</span
            >
            <span v-if="goalControl.risk_at">{{ text("期限提醒") }} · {{ display.cell(goalControl, "risk_at") }}</span>
            <span v-if="goalControl.expiry_at"
              >{{ text("有效期复核") }} · {{ display.cell(goalControl, "expiry_at") }}</span
            >
            <button
              v-if="goalControl.review_reason"
              type="button"
              class="summary-link"
              @click="readCell('control', goalControl)"
            >
              {{ text("复查理由") }} · {{ excerpt(goalControl.review_reason) }}
            </button>
          </div>
          <template v-for="key in visibleTables" :key="key">
            <template v-if="records[key]">
              <div v-if="key === 'work' && graph.nodes.length" class="work-graph">
                <h2>
                  {{ text("工作依赖") }} · {{ text("计划") }} {{ plan?.plan_no }}
                  <small>{{ text("从左向右执行") }}</small>
                </h2>
                <GraphCanvas
                  :label="text('工作依赖')"
                  :nodes="graph.nodes"
                  :edges="graph.edges"
                  :layout="{ type: 'preset' }"
                  selection="none"
                />
              </div>
              <h2 v-if="names[key]">{{ text(names[key]) }}</h2>
              <p v-if="key === 'plans' && records.plans?.length > 1">
                {{ text("选择一行查看该版本的工作和审批意见。") }}
              </p>
              <p v-if="key === 'deliveries' && records.deliveries?.length">
                {{ text("提交人和指定验收人可回看对应版本，负责人可查看有效的已验收成果。") }}
              </p>
              <p v-if="key === 'effects'">{{ text("请核对业务系统的原始记录，确认前暂停重复执行。") }}</p>
              <el-table
                :data="records[key]"
                row-key="id"
                :max-height="400"
                :highlight-current-row="key === 'plans'"
                :current-row-key="key === 'plans' ? planId : undefined"
                :class="{ selectable: key === 'plans' }"
                @row-click="key === 'plans' && selectPlan($event)"
              >
                <el-table-column type="expand" width="44">
                  <template #default="{ row }">
                    <div class="technical">
                      <strong>{{ text("标识与原值") }}</strong>
                      <template v-for="(value, field) in row" :key="field">
                        <div
                          v-if="
                            (value != null && value !== '' && display.cell(row, String(field)) !== String(value)) ||
                            field === 'id' ||
                            field === 'content_digest' ||
                            field === 'origin_plan_work_id' ||
                            field === 'work_id'
                          "
                        >
                          {{ field }} <code>{{ value ?? "—" }}</code>
                        </div>
                      </template>
                    </div>
                  </template>
                </el-table-column>
                <el-table-column
                  v-for="field in visibleColumns(key)"
                  :key="field"
                  :prop="field"
                  :label="
                    text(
                      field === 'execution'
                        ? key === 'members'
                          ? '默认执行方式'
                          : '节点执行方式'
                        : titles[field] || field,
                    )
                  "
                  :min-width="
                    [
                      'content',
                      'title',
                      'objective',
                      'dependencies',
                      'body',
                      'criteria',
                      'task',
                      'assignment_id',
                      'subject_id',
                      'project_id',
                      'goal_id',
                    ].includes(field)
                      ? 200
                      : 120
                  "
                >
                  <template #default="{ row }">
                    <el-tag
                      v-if="['status', 'verdict', 'role', 'pending'].includes(field) && row[field] != null"
                      disable-transitions
                      :type="tone(row[field])"
                      >{{ display.cell(row, field) }}</el-tag
                    >
                    <button
                      v-else-if="
                        fullText.has(field) &&
                        display.cell(row, field) !== '—' &&
                        (key !== 'deliveries' || mayInspect(row))
                      "
                      class="summary-link"
                      type="button"
                      :title="text('查看详情')"
                      @click.stop="readCell(key, row)"
                    >
                      {{ excerpt(field === "dependencies" ? inputsFor(row) : display.cell(row, field)) }}
                    </button>
                    <span v-else-if="field === 'execution'">{{ executionFor(row, key) }}</span>
                    <span v-else>{{ display.cell(row, field) }}</span>
                  </template>
                </el-table-column>
                <el-table-column
                  v-if="
                    key === 'deliveries' ||
                    key === 'issues' ||
                    key === 'decisions' ||
                    (key === 'evidence' && mayReadEvidence)
                  "
                  fixed="right"
                  width="136"
                >
                  <template #default="{ row }">
                    <template v-if="key === 'deliveries'">
                      <div v-if="verdict(row)">{{ translated("verdict", verdict(row)) }}</div>
                      <el-button v-if="mayInspect(row)" type="primary" link @click="inspect(row)">{{
                        text("查看成果")
                      }}</el-button>
                      <span v-else>{{ text("仅可查看概要") }}</span>
                    </template>
                    <el-button
                      v-else-if="key === 'issues' && mayReadIssue(row)"
                      type="primary"
                      link
                      @click="detail = { kind: 'issue', row }"
                      >{{ text("查看问题") }}</el-button
                    >
                    <el-button v-else-if="key === 'evidence'" type="primary" link @click="readCell(key, row)">{{
                      text("查看凭据")
                    }}</el-button>
                    <el-button
                      v-else-if="key === 'decisions' && relatedRecord(row)"
                      type="primary"
                      link
                      @click="detail = relatedRecord(row)"
                    >
                      {{
                        text(
                          row.kind === "goal"
                            ? "查看凭据"
                            : row.kind === "acceptance"
                              ? "查看成果"
                              : row.kind === "plan"
                                ? "审批意见"
                                : "查看问题",
                        )
                      }}
                    </el-button>
                  </template>
                </el-table-column>
                <el-table-column v-if="key === 'reviews' && myReview" fixed="right" width="125">
                  <template #default="{ row }">
                    <template v-if="row.reviewer === currentUser">
                      <el-button
                        v-if="
                          project.status === 'active' && (access.actions.AcceptWork || access.actions.RequestRework)
                        "
                        type="primary"
                        link
                        :disabled="busy || saving"
                        @click="rowAction(access.actions.AcceptWork ? 'AcceptWork' : 'RequestRework', row)"
                        >{{ text("查看并验收") }}</el-button
                      >
                      <el-button v-else type="primary" link @click="inspect(row)">{{ text("查看成果") }}</el-button>
                    </template>
                  </template>
                </el-table-column>
                <el-table-column
                  v-if="
                    key === 'assignments' &&
                    section === 'tasks' &&
                    records.assignments?.some((a) => a.actor_id === currentUser)
                  "
                  fixed="right"
                  :width="canDraft ? 185 : 117"
                >
                  <template #default="{ row }">
                    <el-button
                      v-if="
                        row.actor_id === currentUser &&
                        latestDelivery(row) &&
                        ['submitted', 'closed', 'revoked'].includes(row.status)
                      "
                      link
                      type="primary"
                      @click="inspect(latestDelivery(row)!)"
                      >{{ text("查看成果") }}</el-button
                    >
                    <template v-if="project.status === 'active'">
                      <el-button
                        v-if="
                          access.actions.StartWork &&
                          row.actor_id === currentUser &&
                          ['issued', 'acknowledged'].includes(row.status)
                        "
                        type="primary"
                        link
                        :disabled="busy || saving"
                        @click="rowAction('StartWork', row)"
                        >{{ text("开始工作") }}</el-button
                      >
                      <el-button
                        v-if="
                          access.actions.SubmitDeliverable &&
                          row.actor_id === currentUser &&
                          ['in_progress', 'acknowledged'].includes(row.status)
                        "
                        type="primary"
                        link
                        :disabled="busy || saving"
                        @click="rowAction('SubmitDeliverable', row)"
                        >{{ text(returned.has(row.id) ? "修改成果" : "提交成果") }}</el-button
                      >
                      <el-button
                        v-if="
                          canDraft &&
                          row.actor_id === currentUser &&
                          ['acknowledged', 'in_progress'].includes(row.status)
                        "
                        link
                        type="primary"
                        :disabled="busy || saving"
                        @click="draftAssignment = row"
                      >
                        {{ text("请助手起草") }}
                      </el-button>
                    </template>
                  </template>
                </el-table-column>
                <el-table-column v-if="effectAction(key)" fixed="right" width="146">
                  <template #default="{ row }">
                    <el-button
                      v-if="key === 'effects' || Number(row.can_retry) === 1"
                      link
                      type="primary"
                      :disabled="busy || saving"
                      @click="reviewEffect(key, row)"
                    >
                      {{ text(key === "effects" ? "核实结果" : "授权重试") }}
                    </el-button>
                  </template>
                </el-table-column>
              </el-table>
            </template>
          </template>
        </section>
        </template>
        <my-work
          v-else
          ref="myWork"
          :access="access"
          @projects="changeWorkspace('projects')"
        />
      </template>
      <el-empty
        v-else-if="access && !busy"
        :description="text(access.configured ? '此域尚未开通 Taxis' : '尚未配置 Taxis 服务，请联系平台管理员。')"
      >
        <template v-if="access.canInstall">
          <p>{{ text("开通将保留已有业务源，新增只读数据源、本体、指标和动作。") }}</p>
          <el-button type="primary" :loading="saving" @click="enable">{{ text("开通 Taxis") }}</el-button>
        </template>
      </el-empty>
      <draft-dialog
        v-if="draftAssignment && project && access"
        :assignment="draftAssignment"
        :project="project"
        :actions="access.actions"
        @close="closeDraft"
      />
      <effect-review-dialog
        v-if="effectDialog && project"
        v-bind="effectDialog"
        :project="project"
        @close="effectDialog = undefined"
        @saved="effectSaved"
      />
      <el-dialog
        v-if="selected"
        :model-value="true"
        :title="text(deciding ? '查看并验收' : commands[selected][1])"
        :width="selected === 'SavePlanDraft' ? 'min(680px,94%)' : 'min(540px,94%)'"
        :close-on-click-modal="false"
        :close-on-press-escape="!saving"
        :show-close="!saving"
        @close="close"
      >
        <p v-if="selected !== 'CreateProject'">{{ project?.title }} · {{ text("项目版本") }} {{ project?.rev }}</p>
        <p v-if="goalForm && byPeriod(form.kind)">{{ text("周期和持续目标须按期提供业务证据") }}</p>
        <p v-if="selected === 'ReviseGoal'">{{ text("修订将创建新目标版本，期次和数量贡献按新版本重新登记。") }}</p>
        <div v-if="planDecision && planReady" class="preview">
          <p>
            {{ text("计划版本") }} {{ plan?.plan_no }} · {{ text("提议人") }} {{ display.person(plan?.proposer_id) }}
          </p>
          <strong>{{
            text(
              selected === "ApprovePlan"
                ? "批准后按以下分工派发"
                : selected === "RejectPlan"
                  ? "请说明计划需要调整的地方"
                  : "提交给项目负责人审核，批准前不派工",
            )
          }}</strong>
          <p v-for="work in records.work" :key="work.id">
            <strong>{{ work.title }}</strong> · {{ display.person(work.assignee) }} →
            {{ display.person(work.reviewer) }} {{ text("验收") }}
            <span v-if="work.dependencies"> · {{ text("等待") }} {{ inputsFor(work) }}</span>
            <br />{{ text("验收标准") }} · {{ work.criteria || text("未单独填写，请与验收人确认交付要求。") }}
            <span v-if="catalogue?.plan"><br />{{ text("节点执行方式") }} · {{ executionFor(work, "work") }}</span>
          </p>
        </div>
        <el-alert
          v-else-if="planDecision"
          type="warning"
          :closable="false"
          :title="text('请先在工作图中选择要办理的计划，确认工作清单可见。')"
        />
        <div v-if="chosenAssignment && !deciding && selected !== 'SubmitDeliverable'" class="preview">
          <strong>{{ display.task(chosenAssignment) }}</strong>
          <p>{{ text("验收标准") }} · {{ selectedWork?.criteria || text("未单独填写，请与验收人确认交付要求。") }}</p>
          <p v-if="selectedWork?.reviewer">{{ text("验收人") }} · {{ display.person(selectedWork.reviewer) }}</p>
          <p v-if="chosenAssignment.due_at">{{ text("截止时间") }} · {{ display.cell(chosenAssignment, "due_at") }}</p>
        </div>
        <div v-if="message" class="preview">
          <strong>{{ display.task(message) }} · {{ display.person(message.sender) }}</strong>
          <p class="deliverable">{{ message.body }}</p>
        </div>
        <record-detail
          v-if="chosenIssue"
          kind="issue"
          :row="chosenIssue"
          :project-id="projectId"
          :records="records"
          :display="display"
          @ready="context = $event"
        />
        <div
          v-if="
            ['RecordObservation', 'RecordContribution', 'EvaluateGoal', 'CloseProject'].includes(selected) &&
            currentGoal
          "
          class="preview"
        >
          <strong>{{ currentGoal.objective }}</strong>
          <p v-if="goalControl">
            {{ display.cell(goalControl, "criterion") }} · {{ goalControl.evidence_key }}
            {{ goalControl.target_quantity }} {{ goalControl.unit }}
          </p>
          <p v-if="currentGoal.due_at">{{ text("截止时间") }} · {{ display.cell(currentGoal, "due_at") }}</p>
          <p v-if="goalControl?.evidence_key && !goalEvidence.length">
            {{ text("暂无对应的业务证明，请先核对证据名称和登记情况。") }}
          </p>
          <p v-for="evidence in goalEvidence" :key="evidence.id">
            {{ evidence.evidence_key }} · {{ text("版本") }} {{ evidence.source_version }} ·
            {{ display.cell(evidence, "verdict") }} · {{ display.cell(evidence, "occurred_at") }}
            <span v-if="evidence.valid_until"> · {{ text("有效期") }} {{ display.cell(evidence, "valid_until") }}</span>
            <el-button v-if="mayReadEvidence" type="primary" link @click="readCell('evidence', evidence)">{{
              text("查看凭据")
            }}</el-button>
          </p>
          <p
            v-for="c in records.contributions?.filter(
              (c) => c.goal_id === currentGoal?.id && c.period_key === (form.periodKey || 'once'),
            )"
            :key="c.id"
          >
            {{ text("贡献数量") }} · {{ c.quantity }} {{ c.unit }}
          </p>
          <template v-if="['EvaluateGoal', 'CloseProject'].includes(selected)">
            <p v-if="!accepted.length">{{ text("暂无可查看的验收通过记录，请核对成果和查看权限。") }}</p>
            <p v-for="row in accepted" :key="row.id">
              <el-button link type="primary" @click="inspect(row)"
                >{{ text("查看成果") }} · {{ display.task(row) }} · {{ text("版本") }} {{ row.revision_no }}</el-button
              >
            </p>
            <p v-if="records.issues?.some((i) => i.status === 'open')">{{ text("还有事项需要协调") }}</p>
            <p>{{ text("系统将重新核对验收和证据是否有效。") }}</p>
          </template>
        </div>
        <el-form label-position="top" :disabled="saving" @submit.prevent="save">
          <template v-if="deciding && chosenReview">
            <record-detail
              kind="review"
              :row="chosenReview"
              :project-id="projectId"
              :records="records"
              :display="display"
              :accepting="selected === 'AcceptWork'"
              @ready="context = $event"
            />
            <div v-if="grants.AcceptWork && grants.RequestRework" class="actions">
              <strong>{{ text("验收结论") }}</strong>
              <el-button
                :type="decisionChosen && selected === 'AcceptWork' ? 'primary' : 'default'"
                plain
                :aria-pressed="decisionChosen && selected === 'AcceptWork'"
                @click="chooseDecision('AcceptWork')"
                >{{ text("符合要求") }}</el-button
              >
              <el-button
                :type="decisionChosen && selected === 'RequestRework' ? 'warning' : 'default'"
                plain
                :aria-pressed="decisionChosen && selected === 'RequestRework'"
                @click="chooseDecision('RequestRework')"
                >{{ text("需要修改") }}</el-button
              >
            </div>
          </template>
          <template v-if="selected === 'RequestRework' && decisionChosen">
            <el-form-item :label="text('可以保留')"
              ><el-input v-model="positive" type="textarea" :placeholder="text('指出哪些内容已经符合要求')"
            /></el-form-item>
            <el-form-item :label="text('不符合要求的地方')"
              ><el-input v-model="gap" type="textarea" :placeholder="text('对照标准指出差距和原因')"
            /></el-form-item>
          </template>
          <el-form-item
            v-for="[field, title] in visibleFields"
            :key="field"
            :label="
              text(
                field === 'reason' && selected === 'RequestRework'
                  ? '请补充或修改'
                  : field === 'actor' && selected === 'ReassignWork'
                    ? '新责任人'
                    : (formLabels[field] ?? title),
              )
            "
            :required="field !== 'validUntil' && !field.endsWith(':bool')"
            :error="missing(field) ? text(options[field] ? '请选择一项' : '请填写此项') : undefined"
          >
            <el-select
              v-if="field === 'actor' && selected === 'BindRole'"
              :model-value="form[field]"
              filterable
              remote
              clearable
              :remote-method="searchMembers"
              :loading="searching"
              :placeholder="text('按姓名搜索')"
              :no-data-text="text('无匹配成员')"
              :no-match-text="text('无匹配成员')"
              @change="memberSelected"
            >
              <el-option
                v-for="option in remoteOptions"
                :key="option.value"
                :value="option.value"
                :label="option.label"
              />
            </el-select>
            <el-select
              v-else-if="options[field]"
              :model-value="form[field]"
              filterable
              :no-data-text="text('当前没有可选记录')"
              :popper-class="['criterion', 'kind', 'role'].includes(field) ? 'taxis-explained-options' : ''"
              @change="selectReference(form, field, $event, records)"
            >
              <el-option
                v-for="option in options[field]"
                :key="option.value"
                :value="option.value"
                :label="option.label"
              >
                <span>{{ option.label }}</span>
                <span v-if="optionHint(field, option.value)" class="option-detail">{{
                  optionHint(field, option.value)
                }}</span>
              </el-option>
            </el-select>
            <el-date-picker
              v-else-if="dateFields.has(field)"
              type="datetime"
              :model-value="String(form[field])"
              value-format="YYYY-MM-DDTHH:mm:ssZ"
              @update:model-value="form[field] = $event || ''"
            />
            <el-switch v-else-if="field.endsWith(':bool')" v-model="form[field]" />
            <el-input
              v-else
              :model-value="String(form[field])"
              :type="
                ['content', 'objective', 'instruction', 'reason', 'resolution', 'message'].includes(field)
                  ? 'textarea'
                  : 'text'
              "
              :rows="field === 'content' ? 7 : 3"
              :placeholder="
                text(
                  field === 'reason' && deciding
                    ? selected === 'RequestRework'
                      ? '写清下次提交需要补的材料或改动'
                      : '说明哪些结果满足了验收标准'
                    : (prompts[field] ?? ''),
                )
              "
              @update:model-value="form[field] = $event"
            />
            <span v-if="field === 'actor' && selected === 'BindRole' && memberName" class="member-selected">
              <Check :size="15" aria-hidden="true" />{{ text("已选择") }} · {{ memberName }}
            </span>
            <span v-if="optionHint(field, String(form[field]))" class="explanation">{{
              optionHint(field, String(form[field]))
            }}</span>
            <span v-else-if="fieldHelp[field]" class="explanation">{{ text(fieldHelp[field]) }}</span>
            <span v-else-if="field === 'criterion'" class="explanation">{{
              text("交付通过验收就能完成目标，还是需要额外的业务结果？")
            }}</span>
          </el-form-item>
          <delivery-fields
            v-if="selected === 'StartWork' && chosenAssignment && project && access?.actions.SubmitDeliverable"
            :key="'start' + chosenAssignment.id"
            :project="project"
            :assignment="chosenAssignment"
            :checked="false"
            preview-only
          />
          <delivery-fields
            v-if="selected === 'SubmitDeliverable' && chosenAssignment && project"
            :key="chosenAssignment.id"
            :project="project"
            :assignment="chosenAssignment"
            :checked="checked"
            @edit="editDelivery"
          />
          <el-form-item v-if="selected === 'CreateProject'" :label="text('项目编号（可选）')">
            <el-input
              :model-value="String(form.projectKey)"
              :placeholder="text('留空自动生成') + ' · ' + suggestedKey"
              maxlength="128"
              @update:model-value="form.projectKey = $event"
            />
          </el-form-item>
          <el-alert
            v-if="catalogueError && (selected === 'SavePlanDraft' || selected === 'SetRuntimeBinding')"
            type="warning"
            :closable="false"
            :title="catalogueError"
          />
          <execution-picker
            v-if="selected === 'SetRuntimeBinding' && bindingActor"
            v-model="execution"
            :resources="catalogue?.resources ?? []"
            :actor="bindingActor"
          />
          <plan-editor
            v-if="selected === 'SavePlanDraft'"
            ref="editor"
            :initial-index="initialNode"
            :source="String(form['plan:json'])"
            :resources="catalogue?.resources ?? []"
            :members="records.members ?? []"
            :workers="options.workers"
            :reviewers="options.reviewers"
            @update:source="form['plan:json'] = $event"
          />
        </el-form>
        <el-alert v-if="formError" :title="formError" type="error" :closable="false" />
        <template #footer>
          <el-button :disabled="saving" @click="close">{{ text("取消") }}</el-button>
          <el-button
            v-if="!deciding || decisionChosen"
            type="primary"
            :loading="saving"
            :disabled="needsContext"
            @click="save"
            >{{ text(commands[selected][1]) }}</el-button
          >
        </template>
      </el-dialog>
      <reading-page
        v-if="detail && project"
        :title="detailTitle"
        :project="String(project.title)"
        :back="selected ? text('返回办理') : undefined"
        @close="detail = undefined"
      >
        <dl v-if="detail.kind === 'summary'">
          <template v-for="[label, value] in summaryFields(detail.key, detail.row)" :key="label">
            <dt>{{ label }}</dt>
            <dd>{{ value }}</dd>
          </template>
        </dl>
        <record-detail v-else v-bind="detail" :project-id="projectId" :records="records" :display="display" />
        <el-button
          v-if="
            detail.kind === 'review' &&
            project.status === 'active' &&
            (access?.actions.AcceptWork || access?.actions.RequestRework)
          "
          type="primary"
          @click="
            rowAction(access.actions.AcceptWork ? 'AcceptWork' : 'RequestRework', detail.row);
            detail = undefined;
          "
          >{{ text("查看并验收") }}</el-button
        >
      </reading-page>
    </main>
    <project-conversation
      v-if="workspaceMode === 'projects' && chatting && project && currentUser && access?.installed"
      :key="project.id"
      v-model:thread="thread"
      :project="project"
      :actor="currentUser"
      :owner="owner"
      :actions="grants"
      @preview="previewTurn"
      @close="chatting = false"
      @refresh="refresh(true)"
      @navigate="
        section = $event;
        chatting = true;
      "
    />
  </div>
</template>

<style scoped>
.project-layout {
  height: 100%;
  display: flex;
  position: relative;
}
.summary-link {
  display: -webkit-box;
  padding: 0;
  border: 0;
  max-width: 100%;
  color: var(--el-color-primary);
  font: inherit;
  line-height: 1.55;
  text-align: start;
  overflow: hidden;
  overflow-wrap: anywhere;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  cursor: pointer;
  background: transparent;
}
.summary-link:hover {
  text-decoration: underline;
}
.preview .el-button {
  white-space: normal;
  height: auto;
  text-align: start;
}
.preview {
  padding: 12px;
  background: var(--el-fill-color-light);
  border-radius: 8px;
  margin: 10px 0 18px;
  overflow-wrap: anywhere;
}
.preview p {
  margin: 6px 0;
}
.deliverable {
  white-space: pre-wrap;
  max-height: 220px;
  overflow: auto;
  line-height: 1.6;
}
.project-layout > .taxis-page {
  flex: 1;
  min-width: 0;
}
.project-layout > .conversation {
  width: clamp(345px, 29vw, 480px);
}
header :deep(svg) {
  margin-inline-end: 6px;
}
@media (max-width: 980px) {
  .project-layout > .conversation {
    position: absolute;
    inset-block: 0;
    inset-inline-end: 0;
    z-index: 20;
    width: min(100%, 430px);
    box-shadow: var(--el-box-shadow);
  }
}
.guide {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 14px;
  margin: 2px 0 18px;
  padding: 16px 18px;
  background: var(--el-color-primary-light-9);
  border: 1px solid var(--el-color-primary-light-8);
  border-radius: 10px;
  font-size: 15px;
}
.guide > svg {
  color: var(--el-color-primary);
}
.guide div {
  flex: 1 1 280px;
}
.guide p {
  font-size: 14px;
  color: var(--el-text-color-regular);
  margin: 4px 0 0;
}
.option-detail,
.explanation,
.member-selected {
  display: block;
  font-size: 13px;
  line-height: 1.5;
  margin-top: 4px;
  color: var(--el-text-color-regular);
  font-weight: 400;
}
.member-selected {
  display: flex;
  align-items: center;
  gap: 5px;
  color: var(--el-color-success-dark-2);
}
:global(.taxis-explained-options .el-select-dropdown__item) {
  height: auto;
  padding-block: 9px;
  line-height: 1.4;
  white-space: normal;
  max-width: min(460px, 82vw);
}
.goal-control {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 20px;
  margin: 12px 0;
  overflow-wrap: anywhere;
}
.taxis-page {
  height: 100%;
  box-sizing: border-box;
  overflow: auto;
  padding: var(--page-content-gap, 20px) var(--page-gutter, 24px);
  color: var(--el-text-color-primary);
}
header,
.actions,
.project-picker {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 16px;
}
h1 {
  font-size: 21px;
  font-weight: 600;
  margin: 0;
}
.workspace-switch {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-inline-end: auto;
  padding: 3px;
  border-radius: 8px;
  background: var(--el-fill-color);
}
.workspace-switch button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 32px;
  padding: 5px 12px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--el-text-color-regular);
  font: inherit;
  cursor: pointer;
}
.workspace-switch button:hover {
  color: var(--el-color-primary);
}
.workspace-switch button.active {
  background: var(--el-bg-color);
  color: var(--el-color-primary);
  box-shadow: var(--el-box-shadow-lighter);
  font-weight: 600;
}
.workspace-switch button:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}
.taxis-loading {
  color: var(--el-text-color-secondary);
  padding: 24px 0;
}
h2 {
  font-size: 15px;
  font-weight: 600;
  margin: 22px 0 10px;
}
.el-button + .el-button {
  margin-left: 0;
}
.project-picker .el-select {
  width: min(100%, 460px);
}
.project-picker {
  padding: 14px;
  background: var(--el-fill-color-light);
  border-radius: 8px;
  font-size: 14px;
}
.el-table :deep(.el-tag) {
  height: auto;
  min-height: 24px;
  white-space: normal;
  padding-block: 3px;
  line-height: 1.3;
}
.technical {
  padding: 12px 20px;
  line-height: 1.9;
  overflow-wrap: anywhere;
  font-size: 13px;
}
.technical code,
.reference code {
  user-select: all;
  color: var(--el-text-color-regular);
}
.reference summary {
  cursor: pointer;
}
.reference {
  margin-inline-start: auto;
  color: var(--el-text-color-secondary);
  overflow-wrap: anywhere;
  font-size: 12px;
}
.selectable {
  cursor: pointer;
}
.work-graph {
  margin-top: 16px;
  padding: 0 16px 12px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
}
small {
  color: var(--el-text-color-secondary);
  margin-inline-start: 8px;
  font-size: 12px;
  font-weight: 400;
}
.work-graph :deep(svg) {
  margin: auto;
}
.work-graph :deep(.graph-edge) {
  stroke: var(--el-color-primary-light-3);
}
.el-table :deep(.cell) {
  overflow-wrap: anywhere;
  word-break: break-word;
}
</style>

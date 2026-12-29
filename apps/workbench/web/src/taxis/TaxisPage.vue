<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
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
  executionLabel,
  memberDefault,
  projectResources,
  validateSelections,
  resourceFor,
  type Catalogue,
  type Execution,
} from "./execution";
import {
  columns,
  byPeriod,
  goalFieldVisible,
  directory,
  resolveMembers,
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
  evidence: "达成证据",
  plans: "计划版本",
  work: "工作清单",
  issues: "待协调事项",
  effects: "待核实的外部操作",
  effectDecisions: "外部操作核实记录",
  messages: "成员消息",
};
const references: Record<string, string[]> = {
  goals: ["control", "periods", "evaluations"],
  plan: ["members"],
  tasks: ["history", "members"],
  outputs: ["assignments", "history"],
  coordination: ["assignments", "history", "members", "effects"],
  decisions: ["assignments", "history", "plans", "goals", "deliveries", "issues"],
  summary: ["goalNames"],
};
const access = ref<Access>();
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
let search: AbortController | undefined;
const catalogue = ref<Catalogue>();
const catalogueError = ref("");
const execution = ref<Execution>();
const editor = ref<InstanceType<typeof PlanEditor>>();
const form = ref<Record<string, string | boolean>>({});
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
  return executionLabel(resources, node.execution);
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
          !["adapter", "agentRef", "plan:json"].includes(key) &&
          goalFieldVisible(selected.value!, key, form.value) &&
          (key !== "periodKey" || recurring.value || !currentGoal.value),
      )
    : [],
);
const options = computed<Record<string, Choice[]>>(() => {
  if (!selected.value) return {};
  const list = choices(selected.value, records.value, display.value, currentUser);
  if (selected.value === "BindRole") list.actor = remoteOptions.value;
  if (goalForm.value && byPeriod(form.value.kind)) {
    list.criterion = list.criterion.filter((c) => ["combined", "evidence"].includes(c.value));
  }
  return list;
});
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
  search?.abort();
  selected.value = undefined;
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
const effectDialog = ref<{ row: Row; action: string; retry: boolean }>();
const draftAssignment = ref<Row>();
const canDraft = computed(() =>
  Boolean(project.value?.status === "active" && currentUser &&
    access.value?.actions.RequestDraft && access.value.actions.SubmitDeliverable),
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
const graph = computed(() => workGraph(records.value.work ?? [], records.value.edges ?? []));
const actions = computed(() =>
  (Object.keys(commands) as Command[]).filter(
    (key) =>
      commands[key][0] === section.value &&
      access.value?.actions[key] &&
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
    "evidence",
  ];
});
const send = commandSender();
let pending: AbortController | undefined;

function failure(e: unknown) {
  return e instanceof Error ? e.message : text("加载失败，请重试");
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
      projectId.value = list.find((row) => row.id === (preferred || projectId.value))?.id ?? list[0]?.id ?? "";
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
    if (section.value === "coordination" && owner.value) lookups.push("effectDecisions");
    await Promise.all(
      lookups.map(async (key) => {
        try {
          data[key] = await read(key);
        } catch {
          data[key] = [];
        }
      }),
    );
    if (signal.aborted) return;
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
  const defaults: Record<string, string> = { item: "result", kind: "delivery", latePolicy: "record" };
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
  if (command === "RecordContribution") form.value.unit = String(goalControl.value?.unit ?? "");
  if (command === "BindRole") void searchMembers("");
  if (command === "SetRuntimeBinding") execution.value = undefined;
  if (command === "SavePlanDraft") {
    const current = catalogue.value?.plan;
    const status = plan.value?.status;
    const draft =
      current && (status === "active" || status === "draft") ? draftOf(current, status === "active") : { tasks: [] };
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
async function save() {
  const command = selected.value;
  if (!command || saving.value || !access.value) return;
  saving.value = true;
  formError.value = "";
  try {
    const input = { ...form.value };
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
      if (editor.value?.inputError) throw Error(text("请检查输入映射"));
      input["plan:json"] = planByName(String(input["plan:json"]), people.value, records.value.members ?? []);
      validateSelections(JSON.parse(input["plan:json"]), resources);
    }
    const id = await send(access.value.actions[command], command, input, project.value);
    close();
    feedback.value = text("操作成功");
    if (command === "CreateProject") section.value = "goals";
    planId.value = "";
    await refresh(true, id);
  } catch (e) {
    formError.value = failure(e);
  } finally {
    saving.value = false;
  }
}
onMounted(() => void refresh(true));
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
  <main class="taxis-page" :aria-busy="busy">
    <header>
      <h1>Taxis</h1>
      <el-button :loading="busy" :disabled="saving" @click="refresh(true)">{{ text("刷新") }}</el-button>
      <el-button
        v-if="access?.actions.CreateProject"
        type="primary"
        :disabled="saving || busy"
        @click="open('CreateProject')"
        >{{ text("创建项目") }}</el-button
      >
    </header>
    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <el-alert v-if="feedback" type="success" :title="feedback" @close="feedback = ''" />
    <template v-if="access?.installed">
      <div v-if="project" class="project-picker">
        <el-select v-model="projectId" filterable :aria-label="text('项目')" :disabled="saving" @change="changeProject">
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
      />
      <section v-if="project">
        <el-tabs v-model="section">
          <el-tab-pane v-for="(group, key) in sections" :key="key" :name="key" :label="text(group[0])" />
        </el-tabs>
        <div v-if="actions.length" class="actions">
          <el-button v-for="key in actions" :key="key" :disabled="busy || saving || !!error" @click="open(key)">{{
            text(commands[key][1])
          }}</el-button>
        </div>
        <div v-if="section === 'goals' && goalControl" class="goal-control">
          <span>{{ text("达成判据") }} · {{ display.cell(goalControl, "criterion") }}</span>
          <span v-if="goalControl.evidence_key">{{ text("达成证据") }} · {{ goalControl.evidence_key }}</span>
          <span v-if="goalControl.target_quantity"
            >{{ text("目标数量") }} · {{ goalControl.target_quantity }} {{ goalControl.unit }}</span
          >
          <span v-if="currentGoal?.due_at">{{ display.cell(goalControl, "late_policy") }}</span>
          <span v-if="goalControl.review_actor"
            >{{ display.cell(goalControl, "review_actor") }} · {{ display.cell(goalControl, "review_condition") }}</span
          >
          <span v-if="goalControl.follow_up_at"
            >{{ text("下次复查") }} · {{ display.cell(goalControl, "follow_up_at") }}</span
          >
          <span v-if="goalControl.risk_at">{{ text("期限提醒") }} · {{ display.cell(goalControl, "risk_at") }}</span>
          <span v-if="goalControl.expiry_at"
            >{{ text("有效期复核") }} · {{ display.cell(goalControl, "expiry_at") }}</span
          >
          <span v-if="goalControl.review_reason">{{ goalControl.review_reason }}</span>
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
                  <span v-else-if="field === 'execution'">{{ executionFor(row, key) }}</span>
                  <span v-else>{{ display.cell(row, field) }}</span>
                </template>
              </el-table-column>
              <el-table-column v-if="key === 'assignments' && section === 'tasks' && canDraft" fixed="right" width="158">
                <template #default="{ row }">
                  <el-button
                    v-if="row.actor_id === currentUser && ['acknowledged', 'in_progress'].includes(row.status)"
                    link
                    type="primary"
                    :disabled="busy || saving"
                    @click="draftAssignment = row"
                  >
                    {{ text("请助手起草") }}
                  </el-button>
                </template>
              </el-table-column>
              <el-table-column v-if="effectAction(key)" fixed="right" width="146">
                <template #default="{ row }">
                  <el-button v-if="key === 'effects' || Number(row.can_retry) === 1" link type="primary" :disabled="busy || saving" @click="reviewEffect(key, row)">
                    {{ text(key === "effects" ? "核实结果" : "授权重试") }}
                  </el-button>
                </template>
              </el-table-column>
            </el-table>
          </template>
        </template>
      </section>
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
      :title="text(commands[selected][1])"
      :width="selected === 'SavePlanDraft' ? 'min(680px,94%)' : 'min(540px,94%)'"
      :close-on-click-modal="false"
      :close-on-press-escape="!saving"
      :show-close="!saving"
      @close="close"
    >
      <p v-if="selected !== 'CreateProject'">{{ project?.title }} · {{ text("版本") }} {{ project?.rev }}</p>
      <p v-if="goalForm && byPeriod(form.kind)">{{ text("周期和持续目标须按期提供业务证据") }}</p>
      <p v-if="selected === 'ReviseGoal'">{{ text("修订将创建新目标版本，期次和数量贡献按新版本重新登记。") }}</p>
      <el-form label-position="top" @submit.prevent="save">
        <el-form-item
          v-for="[field, title] in fields"
          :key="field"
          :label="text(field === 'actor' && selected === 'ReassignWork' ? '新责任人' : (formLabels[field] ?? title))"
        >
          <el-select
            v-if="field === 'actor' && selected === 'BindRole'"
            v-model="form[field]"
            filterable
            remote
            :remote-method="searchMembers"
            :loading="searching"
            :placeholder="text('按姓名搜索')"
            :no-data-text="text('无匹配成员')"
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
            :allow-create="field === 'item'"
            :default-first-option="field === 'item'"
            :no-data-text="text('当前没有可选记录')"
            @change="selectReference(form, field, $event, records)"
          >
            <el-option
              v-for="option in options[field]"
              :key="option.value"
              :value="option.value"
              :label="option.label"
            />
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
            :type="field.endsWith(':json') || field === 'content' ? 'textarea' : 'text'"
            :rows="7"
            @update:model-value="form[field] = $event"
          />
          <small v-if="field === 'item'">{{ text("选择默认成果或输入自定义成果项") }}</small>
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
        <el-button type="primary" :loading="saving" @click="save">{{ text("确认") }}</el-button>
      </template>
    </el-dialog>
  </main>
</template>

<style scoped>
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
  margin: 0 auto 0 0;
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

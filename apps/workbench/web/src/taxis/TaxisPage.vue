<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import {
  ElAlert,
  ElButton,
  ElDialog,
  ElEmpty,
  ElForm,
  ElFormItem,
  ElInput,
  ElOption,
  ElSelect,
  ElSwitch,
  ElTable,
  ElTableColumn,
  ElTabPane,
  ElTabs,
} from "element-plus";
import { GraphCanvas } from "@ontomato/foundation-ui/graph";
import { text } from "./text";
import {
  columns,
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
  evidence: "达成证据",
  plans: "计划版本",
  work: "工作清单",
  issues: "待协调事项",
  messages: "成员消息",
};
const statusNames: Record<string, string> = {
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
};
const access = ref<Access>();
const section = ref<keyof typeof sections>("goals");
const projects = ref<Row[]>([]);
const projectId = ref("");
const planId = ref("");
const records = ref<Record<string, Row[]>>({});
const busy = ref(false);
const saving = ref(false);
const error = ref("");
const feedback = ref("");
const selected = ref<Command>();
const form = ref<Record<string, string | boolean>>({});
const formError = ref("");
const project = computed(() => projects.value.find((row) => row.id === projectId.value));
const plan = computed(() => records.value.plans?.find((row) => row.id === planId.value));
const graph = computed(() => workGraph(records.value.work ?? [], records.value.edges ?? []));
const actions = computed(() =>
  (Object.keys(commands) as Command[]).filter(
    (key) => commands[key][0] === section.value && access.value?.actions[key],
  ),
);
const tables = computed(() => sections[section.value].slice(1));
const send = commandSender();
let pending: AbortController | undefined;

function status(row: Row) {
  const name = statusNames[String(row.status)];
  return name ? text(name) : row.status;
}
function failure(e: unknown) {
  return e instanceof Error ? e.message : text("加载失败，请重试");
}
async function refresh(refreshProjects = false, preferred = "") {
  pending?.abort();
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
    const data: Record<string, Row[]> = {};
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
    if (!signal.aborted) records.value = data;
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
  const defaults: Record<string, string> = {
    item: "result",
    draftId: plan.value?.id ?? "",
    draftRevision: String(plan.value?.draft_revision ?? ""),
    planId: plan.value?.id ?? "",
    contentDigest: String(plan.value?.content_digest ?? ""),
  };
  form.value = {};
  for (const field of Object.keys(commands[command][2])) {
    const [name, type] = field.split(":");
    form.value[field] = type === "bool" ? false : (defaults[name] ?? "");
  }
  feedback.value = "";
  formError.value = "";
  selected.value = command;
}
async function save() {
  const command = selected.value;
  if (!command || saving.value || !access.value) return;
  saving.value = true;
  formError.value = "";
  try {
    const id = await send(access.value.actions[command], command, form.value, project.value);
    selected.value = undefined;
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
onBeforeUnmount(() => pending?.abort());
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
          <el-option v-for="item in projects" :key="item.id" :value="item.id" :label="String(item.title)" />
        </el-select>
        <span>{{ status(project) }} · {{ text("版本") }} {{ project.rev }}</span>
        <span class="project-id">{{ project.id }}</span>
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
        <template v-for="key in tables" :key="key">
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
            <el-table
              :data="records[key]"
              row-key="id"
              :max-height="400"
              :highlight-current-row="key === 'plans'"
              :current-row-key="key === 'plans' ? planId : undefined"
              :class="{ selectable: key === 'plans' }"
              @row-click="key === 'plans' && selectPlan($event)"
            >
              <el-table-column
                v-for="field in columns(key)"
                :key="field"
                :prop="field"
                :label="text(titles[field] || field)"
                :min-width="
                  ['content', 'title', 'objective', 'dependencies', 'body', 'criteria'].includes(field) ? 200 : 120
                "
              >
                <template #default="{ row }">{{ field === "status" ? status(row) : (row[field] ?? "—") }}</template>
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
    <el-dialog
      v-if="selected"
      :model-value="true"
      :title="text(commands[selected][1])"
      width="min(540px, 94%)"
      :close-on-click-modal="false"
      :close-on-press-escape="!saving"
      :show-close="!saving"
      @close="selected = undefined"
    >
      <p v-if="selected !== 'CreateProject'">{{ project?.title }} · {{ text("版本") }} {{ project?.rev }}</p>
      <el-form label-position="top" @submit.prevent="save">
        <el-form-item v-for="(title, field) in commands[selected][2]" :key="field" :label="text(title)">
          <el-switch v-if="field.endsWith(':bool')" v-model="form[field]" />
          <el-input
            v-else
            :model-value="String(form[field])"
            :type="field.endsWith(':json') || field === 'content' ? 'textarea' : 'text'"
            :rows="7"
            @update:model-value="form[field] = $event"
          />
        </el-form-item>
      </el-form>
      <el-alert v-if="formError" :title="formError" type="error" :closable="false" />
      <template #footer>
        <el-button :disabled="saving" @click="selected = undefined">{{ text("取消") }}</el-button>
        <el-button type="primary" :loading="saving" @click="save">{{ text("确认") }}</el-button>
      </template>
    </el-dialog>
  </main>
</template>

<style scoped>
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
.el-select {
  width: min(100%, 340px);
}
.project-picker {
  padding: 14px;
  background: var(--el-fill-color-light);
  border-radius: 8px;
  font-size: 14px;
}
.project-id {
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

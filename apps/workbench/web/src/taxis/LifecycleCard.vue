<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { ElAlert, ElButton, ElInput } from "element-plus";
import { ShieldAlert } from "lucide-vue-next";
import { explainError as failure } from "./guidance";
import {
  isLifecycleCommand,
  lifecycleIntent,
  lifecyclePreview,
  type LifecycleCommand,
  type LifecycleFinding,
  type LifecyclePreview,
  type LifecycleSection,
} from "./lifecycle";
import { commandSender, commands, type CommandReceipt, type Row } from "./projects";
import type { Turn } from "./conversation";
import { text } from "./text";

const props = defineProps<{
  turn: Turn;
  project: Row;
  actions: Record<string, string>;
}>();
const emit = defineEmits<{ completed: [receipt: CommandReceipt]; navigate: [section: LifecycleSection] }>();

const preview = ref<LifecyclePreview>();
const reason = ref(props.turn.suggestion?.reason ?? "");
const loading = ref(false);
const saving = ref(false);
const problem = ref("");
let controller: AbortController | undefined;
let captured: CommandReceipt | undefined;
const send = commandSender((receipt) => {
  captured = receipt;
});

const command = computed(() => props.turn.suggestion?.command as LifecycleCommand | undefined);
const actionId = computed(() => (command.value ? props.actions[command.value] : undefined));
const current = computed(() => props.turn.revision === Number(props.project.rev));
const canConfirm = computed(
  () =>
    Boolean(preview.value?.ready) &&
    (!preview.value?.reasonRequired || Boolean(reason.value.trim())) &&
    Boolean(actionId.value) &&
    !saving.value &&
    !loading.value,
);
const heading = computed(() => (command.value ? commands[command.value][1] : ""));
const primaryLabel = computed(() => {
  const labels: Record<LifecycleCommand, string> = {
    TerminateProject: "确认终止项目",
    PauseProject: "确认暂停项目",
    ResumeProject: "确认恢复项目",
    CloseProject: "确认完成结项",
  };
  return command.value ? labels[command.value] : "";
});
const impactRows = computed(() => {
  const value = preview.value;
  if (!value) return [];
  const { impact } = value;
  if (value.intent === "terminate_project")
    return [
      [text("将撤回有效委派"), impact.revokeAssignments],
      [text("将取消未完成工作"), impact.cancelWork],
      [text("保留已完成工作"), impact.completedWork],
      [text("保留成果版本"), impact.deliverables],
      [text("保留决定记录"), impact.decisions],
    ] as const;
  if (value.intent === "pause_project")
    return [
      [text("保留生效委派"), impact.revokeAssignments],
      [text("仍在运行或排队的调用"), impact.activeExecutions],
    ] as const;
  if (value.intent === "resume_project")
    return [
      [text("待继续检查派发的计划工作"), impact.plannedWork],
      [text("当前有效委派"), impact.revokeAssignments],
    ] as const;
  return [
    [text("已完成工作"), impact.completedWork],
    [text("全部工作"), impact.totalWork],
    [text("尚未完成"), impact.openWork],
    [text("未结问题"), impact.openIssues],
    [text("未结资源占用"), impact.unsettledReservations],
    [text("待落实跨项目协调"), impact.pendingCoordination],
  ] as const;
});

const labels: Record<string, string> = {
  project_not_active: "项目当前不在生效中",
  goal_missing: "项目缺少有效目标",
  periodic_goal: "周期或持续目标不能一次性结项",
  no_work: "项目尚未安排工作",
  incomplete_work: "还有未完成的工作",
  invalid_acceptance: "部分验收或输入已经失效",
  open_issue: "还有未解决的问题",
  unsettled_reservation: "还有未结清的资源占用",
  pending_coordination: "还有待落实的跨项目协调",
  goal_evidence_missing: "缺少有效的目标达成证据",
  goal_not_satisfied: "目标当前尚未满足",
  external_effect_review: "终止后仍需核实的外部操作",
  execution_cancellation: "将请求停止在途调用并核对实际结果",
  unmanaged_executions: "不会随终止自动停止的后台调用",
  continuing_executions: "暂停不会自动停止这些调用",
};
const nextLabels: Record<string, string> = {
  ResumeProject: "先恢复项目",
  ResolveIssue: "先处理未结问题",
  SettleReservation: "先结清资源占用",
  ApplyCoordination: "先落实跨项目协调",
  complete_work: "先完成工作并验收",
  review_inputs: "先核对失效的输入或验收",
  RecordObservation: "先登记业务证据",
  review_goal: "先重新评估目标",
  SavePlanDraft: "先安排工作",
  evaluate_period: "按期评估目标",
  verify_execution_result: "查看调用回执并核实",
  monitor_execution: "查看在途调用",
};

function findingLabel(finding: LifecycleFinding) {
  return text(labels[finding.kind] ?? finding.kind);
}
function findingNext(finding: LifecycleFinding) {
  return text(nextLabels[finding.next] ?? finding.next);
}
async function load() {
  controller?.abort();
  preview.value = undefined;
  problem.value = "";
  if (!current.value || !command.value || !isLifecycleCommand(command.value) || !actionId.value) return;
  const active = new AbortController();
  controller = active;
  loading.value = true;
  try {
    const result = await lifecyclePreview(
      props.project.id,
      Number(props.project.rev),
      lifecycleIntent(command.value),
      reason.value.trim() || undefined,
      active.signal,
    );
    if (!active.signal.aborted) preview.value = result;
  } catch (cause) {
    if (!active.signal.aborted) problem.value = failure(cause);
  } finally {
    if (!active.signal.aborted) loading.value = false;
  }
}
async function confirm() {
  if (!canConfirm.value || !command.value || !actionId.value || !preview.value) return;
  saving.value = true;
  problem.value = "";
  captured = undefined;
  try {
    await send(
      actionId.value,
      command.value,
      preview.value.reasonRequired ? { reason: reason.value.trim() } : {},
      { ...props.project, rev: preview.value.projectRevision },
      props.turn.id,
    );
    emit("completed", captured ?? { status: preview.value.action });
  } catch (cause) {
    problem.value = failure(cause);
  } finally {
    saving.value = false;
  }
}
watch(
  () => [props.project.id, props.project.rev, props.turn.id, actionId.value] as const,
  () => void load(),
  { immediate: true },
);
onBeforeUnmount(() => controller?.abort());
</script>

<template>
  <section class="lifecycle-card" :aria-busy="loading || saving">
    <header>
      <ShieldAlert :size="18" aria-hidden="true" />
      <div>
        <strong>{{ text(heading) }}</strong>
        <span>{{ project.title }} · {{ text("项目版本") }} {{ project.rev }}</span>
      </div>
    </header>
    <el-alert
      v-if="!current"
      type="warning"
      :closable="false"
      :title="text('项目已更新，请重新提出请求。')"
    />
    <template v-else>
      <p v-if="loading" role="status">{{ text("正在核对项目影响…") }}</p>
      <el-alert v-else-if="problem" type="error" :closable="false" :title="problem">
        <el-button link type="primary" @click="load">{{ text("重新核对") }}</el-button>
      </el-alert>
      <template v-else-if="preview">
        <dl class="impact">
          <template v-for="[label, value] in impactRows" :key="label">
            <dt>{{ label }}</dt>
            <dd>{{ value }}</dd>
          </template>
        </dl>
        <el-alert
          v-if="preview.state === 'invalid_state'"
          type="warning"
          :closable="false"
          :title="text('当前项目状态不能执行这项操作。')"
        />
        <el-alert
          v-else-if="preview.blockers.length"
          type="warning"
          :closable="false"
          :title="text('请先处理以下事项，再从会话中确认。')"
        />
        <ul v-if="preview.blockers.length" class="findings blockers">
          <li v-for="finding in preview.blockers" :key="finding.kind + finding.next">
            <span>{{ findingLabel(finding) }} · {{ finding.count }}</span>
            <small>{{ findingNext(finding) }}</small>
            <el-button
              v-if="finding.section"
              link
              type="primary"
              @click="emit('navigate', finding.section)"
            >
              {{ text("前往处理") }}
            </el-button>
          </li>
        </ul>
        <ul v-if="preview.afterTermination.length || preview.warnings.length" class="findings consequences">
          <li
            v-for="finding in [...preview.warnings, ...preview.afterTermination]"
            :key="'after-' + finding.kind + finding.next"
          >
            <span>{{ findingLabel(finding) }} · {{ finding.count }}</span>
            <small>{{ findingNext(finding) }}</small>
            <el-button
              v-if="finding.section"
              link
              type="primary"
              @click="emit('navigate', finding.section)"
            >
              {{ text("查看") }}
            </el-button>
          </li>
        </ul>
        <label v-if="preview.reasonRequired" class="reason">
          <span>{{ text(command === "TerminateProject" ? "终止原因" : "暂停原因") }} · {{ text("必填") }}</span>
          <el-input
            v-model="reason"
            type="textarea"
            :rows="2"
            maxlength="2000"
            :disabled="saving"
            :placeholder="
              text(command === 'TerminateProject' ? '说明为什么终止项目' : '说明为什么暂停项目')
            "
          />
        </label>
        <div class="confirm">
          <span>{{
            preview.ready
              ? text("确认后按当前项目版本办理；放弃不会产生业务变更。")
              : text("处理完阻断项后可重新核对。")
          }}</span>
          <el-button
            type="primary"
            :loading="saving"
            :disabled="!canConfirm"
            @click="confirm"
          >
            {{ text(primaryLabel) }}
          </el-button>
        </div>
      </template>
    </template>
  </section>
</template>

<style scoped>
.lifecycle-card {
  display: grid;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--el-border-color);
  border-radius: 8px;
  background: var(--el-bg-color);
}
.lifecycle-card header {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.lifecycle-card header > svg {
  flex: none;
  margin-top: 3px;
  color: var(--el-color-warning-dark-2);
}
.lifecycle-card header div {
  display: grid;
  gap: 2px;
  min-width: 0;
}
.lifecycle-card header span,
.lifecycle-card p,
.lifecycle-card small {
  color: var(--el-text-color-regular);
  font-size: 12px;
  overflow-wrap: anywhere;
}
.impact {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 5px 12px;
  margin: 0;
  padding: 10px;
  border-radius: 6px;
  background: var(--el-fill-color-light);
  font-size: 13px;
}
.impact dt {
  color: var(--el-text-color-regular);
}
.impact dd {
  margin: 0;
  font-variant-numeric: tabular-nums;
  font-weight: 600;
}
.findings {
  display: grid;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.findings li {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 8px;
  font-size: 13px;
  line-height: 1.5;
}
.findings li > span {
  font-weight: 600;
}
.findings li > small {
  margin-inline-end: auto;
}
.blockers li {
  padding: 6px 8px;
  border-inline-start: 2px solid var(--el-color-warning);
  background: var(--el-color-warning-light-9);
}
.consequences li {
  padding-inline-start: 8px;
}
.reason {
  display: grid;
  gap: 5px;
  font-size: 13px;
}
.reason > span {
  font-weight: 600;
}
.confirm {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
}
.confirm > span {
  flex: 1 1 170px;
  color: var(--el-text-color-regular);
  font-size: 12px;
  line-height: 1.5;
}
.lifecycle-card :deep(.el-alert__content) {
  width: 100%;
}
</style>

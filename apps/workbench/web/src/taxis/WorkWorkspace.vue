<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElAlert, ElButton, ElFormItem, ElInput, ElMessageBox } from "element-plus";
import { ArrowLeft, FileSearch, Play, RefreshCw, Send, ShieldCheck } from "lucide-vue-next";
import DeliveryFields from "./DeliveryFields.vue";
import DraftDialog from "./DraftDialog.vue";
import ReadingPage from "./ReadingPage.vue";
import RecordDetail from "./RecordDetail.vue";
import { explainError as failure } from "./guidance";
import { resolveMyWork, workKey, type WorkItem } from "./mywork";
import { commandSender, rows, type Records, type Row } from "./projects";
import { presentation } from "./presentation";
import { text } from "./text";

const props = defineProps<{
  item: WorkItem;
  project: Row;
  actorId?: string;
  people: Map<string, string>;
  actions: Record<string, string>;
  canDraft?: boolean;
}>();
const emit = defineEmits<{
  back: [];
  changed: [];
  updated: [item: WorkItem];
}>();

const resolved = ref<WorkItem>(props.item);
const saving = ref(false);
const error = ref("");
const feedback = ref("");
const refreshWarning = ref("");
const lockedAfterSuccess = ref(false);
const dirty = ref(false);
const reading = ref(false);
const deliveryKey = ref(0);
const draftOpen = ref(false);
const editing = ref({ item: "", content: "" });
const records = ref<Records>({});
const reviewRow = ref<Row>();
const reviewContext = ref<Row>();
const reviewLoading = ref(false);
const refreshing = ref(false);
const decision = ref<"AcceptWork" | "RequestRework" | "">("");
const positive = ref("");
const gap = ref("");
const reason = ref("");
const send = commandSender();
let loadController: AbortController | undefined;

const display = computed(() => presentation(records.value, [props.project], props.people));
const workRef = computed(() => resolved.value.ref);
const title = computed(() => resolved.value.title || text("未命名工作"));
const projectTitle = computed(() => resolved.value.projectTitle || String(props.project.title || text("项目")));
const kind = computed(() => resolved.value.kind);
const bucket = computed(() => resolved.value.bucket);
const available = computed(() => new Set(resolved.value.availableActions));
const canStart = computed(
  () => !lockedAfterSuccess.value && available.value.has("StartWork") && !!props.actions.StartWork,
);
const canAcknowledge = computed(
  () =>
    !lockedAfterSuccess.value &&
    available.value.has("AcknowledgeAssignment") &&
    !!props.actions.AcknowledgeAssignment,
);
const canSubmit = computed(
  () =>
    !lockedAfterSuccess.value &&
    available.value.has("SubmitDeliverable") &&
    !!props.actions.SubmitDeliverable,
);
const canAccept = computed(
  () => !lockedAfterSuccess.value && available.value.has("AcceptWork") && !!props.actions.AcceptWork,
);
const canRework = computed(
  () => !lockedAfterSuccess.value && available.value.has("RequestRework") && !!props.actions.RequestRework,
);
const canDraftHere = computed(
  () =>
    Boolean(
      props.canDraft &&
        canSubmit.value &&
        resolved.value.projectStatus === "active" &&
        ["deliver", "rework"].includes(kind.value),
    ),
);
const deliveryRef = computed(() => resolved.value.detailRefs?.delivery);
const reviewRef = computed(() => resolved.value.detailRefs?.review);
const handledRow = computed<Row | undefined>(() => {
  const target = deliveryRef.value?.id;
  if (!target) return undefined;
  return (
    records.value.deliveries?.find((row) => row.id === target) ?? {
      id: target,
      assignment_id: workRef.value.subjectId,
      item_key: resolved.value.requiredItem || resolved.value.openItems[0] || "result",
      revision_no: resolved.value.revisionNo ?? 0,
    }
  );
});
const outputLabel = computed(() =>
  editing.value.item === "result" ? text("默认成果") : editing.value.item || text("当前成果"),
);
const primaryActionLabel = computed(() =>
  canStart.value
    ? text("开始工作")
    : canAcknowledge.value
      ? text("接单")
      : kind.value === "review"
        ? decision.value === "RequestRework"
          ? text("退回修改")
          : text("通过验收")
        : text("确认提交"),
);

function person(id?: string | null) {
  if (!id) return text("未披露");
  const name = props.people.get(id);
  return name ? display.value.person(id) : text("相关成员");
}
function date(raw?: string | null) {
  if (!raw) return text("未约定");
  return display.value.cell({ id: "date", due_at: raw }, "due_at");
}
function stateLabel(value: WorkItem) {
  const labels: Record<string, string> = {
    claim: "待接单",
    deliver: "待交付",
    rework: "待返工",
    review: "待验收",
    submitted: "等验收",
    approved: "已通过",
    returned: "已退回",
    invalidated: "已失效",
  };
  return text(labels[value.kind] ?? value.kind);
}
function reasonText() {
  if (kind.value === "claim") return text("项目已把这项工作交给你，确认后开始办理。");
  if (kind.value === "deliver") return text("当前轮次还有成果项等待你提交。");
  if (kind.value === "rework")
    return text("{{name}}退回了第 {{revision}} 版，等你修改。")
      .replace("{{name}}", person(resolved.value.previousActorId))
      .replace("{{revision}}", String(resolved.value.revisionNo ?? 1));
  if (kind.value === "review")
    return text("{{name}}提交了第 {{revision}} 版，等你验收。")
      .replace("{{name}}", person(resolved.value.previousActorId))
      .replace("{{revision}}", String(resolved.value.revisionNo ?? 1));
  if (kind.value === "submitted")
    return text("成果已交付，正在等待{{name}}验收。").replace(
      "{{name}}",
      person(resolved.value.nextActorId),
    );
  if (kind.value === "approved") return text("这次验收已通过，后续工作以有效回执为准。");
  if (kind.value === "returned") return text("这次成果被退回，原稿和正式意见仍可追溯。");
  return text("这次办理已失效，请以当前状态为准。");
}
function restrictionText() {
  if (resolved.value.restrictions.includes("TITLE_RESTRICTED") && !resolved.value.title)
    return text("部分工作名称受字段权限限制，已隐藏。");
  if (resolved.value.restrictions.includes("DUE_RESTRICTED"))
    return text("期限字段受权限限制，这里不显示隐藏的期限。");
  if (resolved.value.restrictions.includes("ACTION_RESTRICTED"))
    return text("当前事项可查看，但部分办理操作缺少授权，请联系项目负责人或管理员。");
  if (
    resolved.value.restrictions.includes("RESPONSIBILITY_ENDED") ||
    resolved.value.restrictions.includes("STALE_REVIEW")
  )
    return text("这件事项的状态或责任已经变化，旧操作已关闭。");
  return "";
}

async function loadReview() {
  if (workRef.value.family !== "review" && bucket.value !== "handled" && bucket.value !== "tracking") return;
  loadController?.abort();
  const controller = new AbortController();
  loadController = controller;
  reviewLoading.value = true;
  try {
    const projectId = workRef.value.projectId;
    const requests: Array<Promise<Row[]>> = [
      rows("deliveries", projectId, controller.signal).catch(() => []),
    ];
    if (workRef.value.family === "review")
      requests.push(rows("reviews", projectId, controller.signal).catch(() => []));
    if (workRef.value.family === "review")
      requests.push(rows("assignments", projectId, controller.signal).catch(() => []));
    const [deliveries, reviews = [], assignments = []] = await Promise.all(requests);
    if (controller.signal.aborted) return;
    records.value = { deliveries, reviews, assignments };
    if (workRef.value.family === "review") {
      const target = reviewRef.value?.id ?? workRef.value.subjectId;
      reviewRow.value =
        reviews.find((row) => row.id === target) ?? {
          id: target,
          reviewer: props.actorId ?? "",
          submitted_by: resolved.value.previousActorId ?? "",
          item_key: resolved.value.requiredItem || resolved.value.openItems[0] || "result",
          revision_no: resolved.value.revisionNo ?? 0,
          content: "",
          digest: "",
        };
    }
  } finally {
    if (!controller.signal.aborted) reviewLoading.value = false;
  }
}

function resetDecision() {
  decision.value = canAccept.value ? "AcceptWork" : canRework.value ? "RequestRework" : "";
  reviewContext.value = undefined;
  positive.value = gap.value = reason.value = "";
  error.value = feedback.value = refreshWarning.value = "";
}

async function refreshResolved(message = "") {
  try {
    const next = await resolveMyWork(workRef.value, editing.value.item || resolved.value.requiredItem || undefined);
    resolved.value = next;
    lockedAfterSuccess.value = false;
    dirty.value = false;
    deliveryKey.value += 1;
    resetDecision();
    feedback.value = message;
    emit("updated", next);
    emit("changed");
    await loadReview();
  } catch {
    lockedAfterSuccess.value = true;
    refreshWarning.value = text("操作已生效，刷新进度失败。请稍后重试刷新。");
    feedback.value = message;
    dirty.value = false;
    emit("changed");
  }
}

async function reloadWorkspace() {
  if (refreshing.value || saving.value) return;
  if (dirty.value && !lockedAfterSuccess.value) {
    error.value = text("请先提交或放弃未提交的修改，再刷新。");
    return;
  }
  refreshing.value = true;
  error.value = "";
  try {
    const next = await resolveMyWork(workRef.value, editing.value.item || resolved.value.requiredItem || undefined);
    resolved.value = next;
    lockedAfterSuccess.value = false;
    dirty.value = false;
    deliveryKey.value += 1;
    resetDecision();
    feedback.value = text("已刷新");
    emit("updated", next);
    emit("changed");
    await loadReview();
  } catch (cause) {
    error.value = failure(cause);
  } finally {
    refreshing.value = false;
  }
}

async function act(command: "AcknowledgeAssignment" | "StartWork") {
  if (saving.value || !props.actions[command]) return;
  saving.value = true;
  error.value = "";
  try {
    await send(
      props.actions[command],
      command,
      { assignmentId: workRef.value.subjectId, "round:number": String(workRef.value.round) },
      props.project,
    );
    await refreshResolved(command === "StartWork" ? text("工作已开始，可以提交成果。") : text("已接单。"));
  } catch (cause) {
    error.value = failure(cause);
  } finally {
    saving.value = false;
  }
}

function editDelivery(item: string, content: string) {
  editing.value = { item, content };
  error.value = "";
}

async function submitDelivery() {
  if (saving.value || !canSubmit.value) return;
  const content = editing.value.content.trim();
  if (!editing.value.item || !content) {
    error.value = text("请填写成果正文");
    return;
  }
  if (content.length > 64000) {
    error.value = text("成果正文不能超过 64000 个字符。");
    return;
  }
  saving.value = true;
  error.value = "";
  try {
    const result = await send(
      props.actions.SubmitDeliverable,
      "SubmitDeliverable",
      {
        assignmentId: workRef.value.subjectId,
        "round:number": String(workRef.value.round),
        item: editing.value.item,
        content,
      },
      props.project,
    );
    if (!result) throw new Error(text("操作回执待确认，请刷新工作"));
    await refreshResolved(text("成果已提交，等待验收。"));
  } catch (cause) {
    error.value = failure(cause);
  } finally {
    saving.value = false;
  }
}

async function submitDecision() {
  if (saving.value || !decision.value || !reviewContext.value) return;
  const target = reviewRef.value?.id ?? workRef.value.subjectId;
  let finalReason = reason.value.trim();
  if (decision.value === "AcceptWork") finalReason = finalReason || "accepted";
  if (decision.value === "RequestRework") {
    finalReason = [
      positive.value.trim() && text("可以保留") + " · " + positive.value.trim(),
      gap.value.trim() && text("不符合要求的地方") + " · " + gap.value.trim(),
      text("请补充或修改") + " · " + finalReason,
    ]
      .filter(Boolean)
      .join("\n");
    if (!reason.value.trim()) {
      error.value = text("请写清下次提交需要补的材料或改动。");
      return;
    }
    if (finalReason.length > 2000) {
      error.value = text("退回意见合计不能超过 2000 个字符。");
      return;
    }
  }
  saving.value = true;
  error.value = "";
  try {
    await send(
      props.actions[decision.value],
      decision.value,
      {
        revisionId: target,
        purpose: String(reviewContext.value.purpose || "internal"),
        reason: finalReason,
      },
      props.project,
    );
    await refreshResolved(
      decision.value === "AcceptWork" ? text("验收已通过。") : text("已退回修改，执行人会收到正式意见。"),
    );
  } catch (cause) {
    error.value = failure(cause);
  } finally {
    saving.value = false;
  }
}

function chooseDecision(value: "AcceptWork" | "RequestRework") {
  decision.value = value;
  error.value = "";
}

async function draftClosed(saved: boolean) {
  draftOpen.value = false;
  if (saved) await refreshResolved(text("草稿已采纳并提交，等待验收。"));
}

async function back() {
  if (dirty.value) {
    try {
      await ElMessageBox.confirm(
        text("尚未提交的修改不会保留，确定离开吗？"),
        text("放弃未提交的修改"),
        { confirmButtonText: text("放弃并返回"), cancelButtonText: text("继续编辑"), type: "warning" },
      );
    } catch {
      return;
    }
  }
  emit("back");
}
function beforeUnload(event: BeforeUnloadEvent) {
  if (!dirty.value) return;
  event.preventDefault();
  event.returnValue = "";
}

watch(
  () => props.item,
  (next) => {
    if (dirty.value && workKey(next.ref) === workKey(workRef.value)) return;
    resolved.value = next;
    lockedAfterSuccess.value = false;
    deliveryKey.value += 1;
    dirty.value = false;
    resetDecision();
    void loadReview();
  },
);
watch([canAccept, canRework], () => {
  if (!decision.value) resetDecision();
});
onMounted(() => {
  resetDecision();
  void loadReview();
  window.addEventListener("beforeunload", beforeUnload);
});
onBeforeUnmount(() => {
  loadController?.abort();
  window.removeEventListener("beforeunload", beforeUnload);
});
</script>

<template>
  <section class="workspace" :aria-busy="saving || reviewLoading">
    <header class="workspace-head">
      <el-button plain :disabled="saving" @click="back">
        <ArrowLeft :size="16" aria-hidden="true" />{{ text("返回我的工作") }}
      </el-button>
      <div class="heading">
        <span>{{ projectTitle }}</span>
        <h2>{{ title }}</h2>
        <p>
          {{ person(resolved.nextActorId) }} · {{ stateLabel(resolved) }}
          <template v-if="resolved.revisionNo"> · {{ text("第") }} {{ resolved.revisionNo }} {{ text("版") }}</template>
        </p>
      </div>
      <div class="head-actions">
        <el-button plain :loading="refreshing" :disabled="saving" @click="reloadWorkspace">
          <RefreshCw :size="16" aria-hidden="true" />{{ text("刷新") }}
        </el-button>
        <el-button plain :disabled="saving || refreshing" @click="reading = true">
          <FileSearch :size="16" aria-hidden="true" />{{ text("展开阅读") }}
        </el-button>
      </div>
    </header>

    <el-alert v-if="error" type="error" :title="error" :closable="false" />
    <el-alert v-if="refreshWarning" type="warning" :title="refreshWarning" :closable="false" />
    <el-alert v-if="feedback" type="success" :title="feedback" @close="feedback = ''" />
    <el-alert v-if="restrictionText()" type="warning" :title="restrictionText()" :closable="false" />

    <div class="workspace-grid">
      <aside class="basis-panel">
        <h3>{{ text("工作要求与依据") }}</h3>
        <dl>
          <dt>{{ text("为什么找我") }}</dt>
          <dd>{{ reasonText() }}</dd>
          <dt>{{ text("时限") }}</dt>
          <dd>
            {{ date(resolved.dueAt) }}
            <span v-if="resolved.dueAt && Date.parse(resolved.dueAt) < Date.now()" class="overdue">{{
              text("已逾期")
            }}</span>
          </dd>
          <dt>{{ text("交来的人") }}</dt>
          <dd>{{ person(resolved.previousActorId) }}</dd>
          <dt>{{ text("做完交给谁") }}</dt>
          <dd>{{ person(resolved.nextActorId) }}</dd>
          <dt v-if="resolved.openItems.length">{{ text("待办分项") }}</dt>
          <dd v-if="resolved.openItems.length">{{ resolved.openItems.join("、") }}</dd>
        </dl>
        <delivery-fields
          v-if="
            kind === 'claim' &&
            props.actions.SubmitDeliverable &&
            resolved.ref.family === 'assignment'
          "
          :key="'basis-' + workKey(resolved.ref)"
          :project="project"
          :assignment="{ id: resolved.ref.subjectId, round: resolved.ref.round }"
          :checked="false"
          preview-only
        />
      </aside>

      <div class="work-panel">
        <template v-if="bucket === 'pending' && kind === 'claim'">
          <div class="action-block">
            <ShieldCheck :size="24" aria-hidden="true" />
            <div>
              <h3>{{ text("确认开始办理") }}</h3>
              <p>{{ text("浏览不会接单。选择开始工作后，这项工作才进入你的办理中状态。") }}</p>
            </div>
          </div>
          <div class="workspace-actions">
            <el-button
              v-if="canStart"
              type="primary"
              :loading="saving"
              @click="act('StartWork')"
            >
              <Play :size="16" aria-hidden="true" />{{ text("开始工作") }}
            </el-button>
            <el-button
              v-if="canAcknowledge"
              :type="canStart ? 'default' : 'primary'"
              :loading="saving"
              @click="act('AcknowledgeAssignment')"
            >
              {{ text("仅接单") }}
            </el-button>
          </div>
        </template>

        <template v-else-if="bucket === 'pending' && ['deliver', 'rework'].includes(kind)">
          <div class="panel-title">
            <div>
              <h3>{{ text(kind === "rework" ? "修改并重新提交" : "填写成果") }}</h3>
              <p>{{ text("每次提交一个成果项；未提交正文不会发送给验收人。") }}</p>
            </div>
            <el-button
              v-if="canDraftHere"
              plain
              :disabled="saving"
              :aria-label="text('请助手起草')"
              @click="draftOpen = true"
            >
              {{ text("请助手起草") }}
            </el-button>
          </div>
          <delivery-fields
            :key="workKey(resolved.ref) + ':' + deliveryKey"
            :project="project"
            :assignment="{ id: resolved.ref.subjectId, round: resolved.ref.round }"
            :checked="false"
            @edit="editDelivery"
            @dirty="dirty = $event"
          />
          <div class="workspace-actions">
            <el-button
              type="primary"
              :loading="saving"
              :disabled="!canSubmit || !editing.content.trim()"
              @click="submitDelivery"
            >
              <Send :size="16" aria-hidden="true" />{{ text("确认提交") }} · {{ outputLabel }}
            </el-button>
          </div>
        </template>

        <template v-else-if="bucket === 'pending' && kind === 'review'">
          <div class="panel-title">
            <div>
              <h3>{{ text("核对原件并验收") }}</h3>
              <p>{{ text("请对照标准核对原文或可核对引用，再确认通过或写清退回修改的内容。") }}</p>
            </div>
          </div>
          <record-detail
            v-if="reviewRow"
            kind="review"
            :row="reviewRow"
            :project-id="workRef.projectId"
            :records="records"
            :display="display"
            accepting
            @ready="reviewContext = $event"
          />
          <p v-else-if="reviewLoading" role="status">{{ text("正在读取待验收成果…") }}</p>
          <div v-if="canAccept && canRework" class="decision-switch">
            <el-button
              :type="decision === 'AcceptWork' ? 'primary' : 'default'"
              plain
              :aria-pressed="decision === 'AcceptWork'"
              @click="chooseDecision('AcceptWork')"
            >
              {{ text("符合要求") }}
            </el-button>
            <el-button
              :type="decision === 'RequestRework' ? 'warning' : 'default'"
              plain
              :aria-pressed="decision === 'RequestRework'"
              @click="chooseDecision('RequestRework')"
            >
              {{ text("需要修改") }}
            </el-button>
          </div>
          <template v-if="decision === 'RequestRework'">
            <el-form-item :label="text('可以保留')">
              <el-input
                v-model="positive"
                type="textarea"
                :placeholder="text('指出哪些内容已经符合要求')"
              />
            </el-form-item>
            <el-form-item :label="text('不符合要求的地方')">
              <el-input
                v-model="gap"
                type="textarea"
                :placeholder="text('对照标准指出差距和原因')"
              />
            </el-form-item>
            <el-form-item :label="text('请补充或修改')" required>
              <el-input
                v-model="reason"
                type="textarea"
                :placeholder="text('写清下次提交需要补的材料或改动')"
              />
            </el-form-item>
          </template>
          <div class="workspace-actions">
            <el-button
              :type="decision === 'RequestRework' ? 'warning' : 'primary'"
              :loading="saving"
              :disabled="!decision || !reviewContext || lockedAfterSuccess"
              @click="submitDecision"
            >
              <ShieldCheck :size="16" aria-hidden="true" />{{ primaryActionLabel }}
            </el-button>
          </div>
        </template>

        <template v-else>
          <div class="panel-title">
            <div>
              <h3>{{ text(bucket === "tracking" ? "正在等待验收" : "办理回执") }}</h3>
              <p>{{ reasonText() }}</p>
            </div>
          </div>
          <record-detail
            v-if="handledRow"
            kind="delivery"
            :row="handledRow"
            :project-id="workRef.projectId"
            :records="records"
            :display="display"
          />
          <p v-else-if="reviewLoading" role="status">{{ text("正在读取正式记录…") }}</p>
          <p v-else class="muted">{{ text("当前没有可展开的正式成果记录。") }}</p>
        </template>
      </div>
    </div>

    <draft-dialog
      v-if="draftOpen && props.actions.RequestDraft"
      :project="project"
      :assignment="{ id: resolved.ref.subjectId, round: resolved.ref.round }"
      :actions="props.actions"
      @close="draftClosed"
    />
    <reading-page
      v-if="reading"
      :title="text('工作要求与依据')"
      :project="projectTitle"
      :back="text('返回办理')"
      @close="reading = false"
    >
      <dl>
        <dt>{{ text("工作") }}</dt>
        <dd>{{ title }}</dd>
        <dt>{{ text("为什么找我") }}</dt>
        <dd>{{ reasonText() }}</dd>
        <dt>{{ text("时限") }}</dt>
        <dd>{{ date(resolved.dueAt) }}</dd>
        <dt>{{ text("做完交给谁") }}</dt>
        <dd>{{ person(resolved.nextActorId) }}</dd>
      </dl>
      <delivery-fields
        v-if="
          props.actions.SubmitDeliverable &&
          resolved.ref.family === 'assignment' &&
          ['claim', 'deliver', 'rework'].includes(kind)
        "
        :project="project"
        :assignment="{ id: resolved.ref.subjectId, round: resolved.ref.round }"
        :checked="false"
        preview-only
      />
      <record-detail
        v-if="handledRow"
        kind="delivery"
        :row="handledRow"
        :project-id="workRef.projectId"
        :records="records"
        :display="display"
      />
    </reading-page>
  </section>
</template>

<style scoped>
.workspace {
  display: grid;
  gap: 16px;
  min-width: 0;
}
.workspace-head {
  display: flex;
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 12px 18px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}
.workspace-head .heading {
  flex: 1 1 300px;
  min-width: 0;
}
.head-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.workspace-head h2 {
  margin: 2px 0 4px;
  font-size: 22px;
  line-height: 1.3;
  overflow-wrap: anywhere;
}
.workspace-head span,
.workspace-head p {
  color: var(--el-text-color-secondary);
  margin: 0;
  font-size: 13px;
}
.workspace-grid {
  display: grid;
  grid-template-columns: minmax(270px, 0.9fr) minmax(0, 1.35fr);
  gap: 20px;
  align-items: start;
}
.basis-panel,
.work-panel {
  min-width: 0;
  padding: 16px;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
}
.basis-panel {
  background: var(--el-fill-color-light);
}
h3 {
  margin: 0 0 8px;
  font-size: 16px;
}
dl {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 8px 14px;
  margin: 0 0 16px;
}
dt {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
dd {
  margin: 0;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.overdue {
  margin-inline-start: 8px;
  color: var(--el-color-danger);
  font-weight: 600;
}
.panel-title {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  margin-bottom: 14px;
}
.panel-title p,
.action-block p,
.muted {
  color: var(--el-text-color-regular);
  margin: 0;
  line-height: 1.6;
}
.action-block {
  display: flex;
  gap: 14px;
  align-items: flex-start;
  padding: 16px;
  border-radius: 8px;
  background: var(--el-color-primary-light-9);
  margin-bottom: 16px;
}
.action-block > svg {
  color: var(--el-color-primary);
  flex: none;
}
.workspace-actions,
.decision-switch {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 16px;
}
.decision-switch {
  margin-top: 10px;
}
.workspace :deep(.el-alert) {
  margin: 0;
}
:deep(.el-form-item) {
  margin-top: 14px;
}
@media (max-width: 900px) {
  .workspace-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>

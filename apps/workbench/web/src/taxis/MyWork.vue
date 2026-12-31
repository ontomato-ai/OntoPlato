<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElAlert, ElButton, ElEmpty, ElOption, ElSelect, ElTag } from "element-plus";
import { FolderOpen, Inbox, RefreshCw, RotateCcw } from "lucide-vue-next";
import { getUserInfo } from "@ontomato/platform-auth";
import WorkWorkspace from "./WorkWorkspace.vue";
import { explainError as failure } from "./guidance";
import {
  kindsFor,
  listMyWork,
  resolveMyWork,
  workKey,
  type WorkBucket,
  type WorkCounts,
  type WorkItem,
  type WorkKind,
} from "./mywork";
import { directory, rows, type Access, type Row } from "./projects";
import { presentation } from "./presentation";
import { text } from "./text";

const props = defineProps<{ access: Access }>();
const emit = defineEmits<{ projects: [] }>();

const bucket = ref<WorkBucket>("pending");
const kinds = ref<WorkKind[]>([]);
const projectId = ref("");
const due = ref<"" | "overdue" | "upcoming" | "none">("");
const projects = ref<Row[]>([]);
const items = ref<WorkItem[]>([]);
const counts = ref<WorkCounts | null>({ pending: 0, tracking: 0, handled: 0 });
const nextCursor = ref<string | null>(null);
const complete = ref(true);
const loading = ref(false);
const loadingMore = ref(false);
const error = ref("");
const openingError = ref("");
const openingKey = ref("");
const people = ref(new Map<string, string>());
const workspace = ref<WorkItem>();
const project = ref<Row>();
const listPanel = ref<HTMLElement>();
let request: AbortController | undefined;
let opening: AbortController | undefined;
let directoryController: AbortController | undefined;
let generation = 0;
let savedScroll = 0;

const actorId = ref(getUserInfo()?.userId);
const display = computed(() => presentation({}, projects.value, people.value));
const hasFilters = computed(() => Boolean(kinds.value.length || projectId.value || due.value));
const bucketOptions: Array<{ value: WorkBucket; label: string }> = [
  { value: "pending", label: "待处理" },
  { value: "tracking", label: "跟踪中" },
  { value: "handled", label: "已处理" },
];
const kindLabels: Record<WorkKind, string> = {
  claim: "待接单",
  deliver: "待交付",
  rework: "待返工",
  review: "待验收",
  submitted: "等验收",
  approved: "已通过",
  returned: "已退回",
  invalidated: "已失效",
};
const dueLabels: Record<"overdue" | "upcoming" | "none", string> = {
  overdue: "已逾期",
  upcoming: "有期限",
  none: "未约定",
};

function person(id?: string | null) {
  if (!id) return text("未披露");
  const name = people.value.get(id);
  return name ? display.value.person(id) : text("相关成员");
}
function kindLabel(kind: WorkKind) {
  return text(kindLabels[kind]);
}
function reason(item: WorkItem) {
  if (item.kind === "claim") return text("项目已把这项工作交给你，确认后开始办理。");
  if (item.kind === "deliver") return text("当前轮次还有成果项等待你提交。");
  if (item.kind === "rework")
    return text("{{name}}退回了第 {{revision}} 版，等你修改。")
      .replace("{{name}}", person(item.previousActorId))
      .replace("{{revision}}", String(item.revisionNo ?? 1));
  if (item.kind === "review")
    return text("{{name}}提交了第 {{revision}} 版，等你验收。")
      .replace("{{name}}", person(item.previousActorId))
      .replace("{{revision}}", String(item.revisionNo ?? 1));
  if (item.kind === "submitted")
    return text("成果已交付，正在等待{{name}}验收。").replace("{{name}}", person(item.nextActorId));
  if (item.kind === "approved") return text("这次验收已通过，后续工作以有效回执为准。");
  if (item.kind === "returned") return text("这次成果被退回，原稿和正式意见仍可追溯。");
  return text("这次办理已失效，请以当前状态为准。");
}
function actionLabel(item: WorkItem) {
  if (item.kind === "claim") return text("进入工作");
  if (item.kind === "deliver") return text("继续办理");
  if (item.kind === "rework") return text("继续修改");
  if (item.kind === "review") return text("查看并验收");
  if (item.bucket === "tracking") return text("查看进展");
  return text("查看回执");
}
function date(raw?: string | null) {
  if (!raw) return text("未约定");
  return display.value.cell({ id: "date", due_at: raw }, "due_at");
}
function overdue(raw?: string | null) {
  return Boolean(raw && Date.parse(raw) < Date.now());
}
function rowKey(item: WorkItem) {
  return workKey(item.ref) + ":" + item.kind;
}

async function loadNames(list: WorkItem[], signal: AbortSignal) {
  const ids = new Set<string>();
  for (const item of list) {
    if (item.previousActorId) ids.add(item.previousActorId);
    if (item.nextActorId) ids.add(item.nextActorId);
  }
  const next = new Map(people.value);
  const all = [...ids].filter((id) => !next.has(id));
  for (let index = 0; index < all.length; index += 100) {
    try {
      const found = await directory({ kind: "member", ids: all.slice(index, index + 100) }, signal);
      if (signal.aborted) return;
      for (const member of found) next.set(member.id, member.name);
    } catch {
      return;
    }
  }
  if (!signal.aborted) people.value = next;
}

async function loadProjects(signal: AbortSignal) {
  try {
    const list = await rows("projects", "", signal);
    if (!signal.aborted) projects.value = list;
  } catch {
    // A project option failure must not hide otherwise permitted work.
  }
}

async function load(reset = true) {
  if (loading.value && !reset) return;
  if (reset) request?.abort();
  const controller = reset ? new AbortController() : request!;
  if (reset) request = controller;
  const current = ++generation;
  const signal = controller.signal;
  if (reset) {
    loading.value = true;
    loadingMore.value = false;
    items.value = [];
    nextCursor.value = null;
    complete.value = true;
    error.value = "";
  } else {
    loadingMore.value = true;
  }
  try {
    if (reset) void loadProjects(signal);
    const cursor = reset ? undefined : nextCursor.value || undefined;
    const response = await listMyWork(
      {
        bucket: bucket.value,
        ...(kinds.value.length ? { kinds: kinds.value } : {}),
        ...(projectId.value ? { projectId: projectId.value } : {}),
        ...(due.value ? { due: due.value } : {}),
        pageSize: 30,
        ...(cursor ? { cursor } : {}),
      },
      signal,
    );
    if (signal.aborted || current !== generation) return;
    const incoming = Array.isArray(response.items) ? response.items : [];
    if (reset) {
      items.value = incoming;
      counts.value = response.counts;
      complete.value = response.complete;
    } else {
      const known = new Set(items.value.map(rowKey));
      items.value = [...items.value, ...incoming.filter((item) => !known.has(rowKey(item)))];
      if (response.counts) counts.value = response.counts;
      complete.value = complete.value && response.complete;
    }
    nextCursor.value = response.nextCursor;
    directoryController?.abort();
    const names = new AbortController();
    directoryController = names;
    void loadNames(incoming, names.signal);
  } catch (cause) {
    if (signal.aborted || current !== generation) return;
    if (!reset) {
      error.value = failure(cause);
      complete.value = false;
    } else {
      items.value = [];
      counts.value = null;
      error.value = failure(cause);
    }
  } finally {
    if (!signal.aborted && current === generation) {
      loading.value = false;
      loadingMore.value = false;
    }
  }
}

function changeBucket(value: WorkBucket) {
  if (bucket.value === value) return;
  bucket.value = value;
  kinds.value = [];
  void load(true);
}
function clearFilters() {
  kinds.value = [];
  projectId.value = "";
  due.value = "";
  void load(true);
}

async function open(item: WorkItem) {
  opening?.abort();
  const controller = new AbortController();
  opening = controller;
  openingError.value = "";
  openingKey.value = rowKey(item);
  if (listPanel.value) savedScroll = listPanel.value.scrollTop;
  try {
    const resolved = await resolveMyWork(
      item.ref,
      item.requiredItem || item.openItems[0] || undefined,
      controller.signal,
    );
    if (controller.signal.aborted) return;
    workspace.value = resolved;
    project.value = {
      id: resolved.ref.projectId,
      title: resolved.projectTitle || text("项目"),
      rev: resolved.projectRevision ?? item.projectRevision ?? 0,
      status: resolved.projectStatus || "active",
      owner_id: "",
    };
  } catch (cause) {
    if (!controller.signal.aborted) {
      openingError.value = failure(cause);
      if ((cause as Error & { code?: string })?.code === "TAXIS_UNAVAILABLE") {
        workspace.value = undefined;
        project.value = undefined;
      }
    }
  } finally {
    if (!controller.signal.aborted) openingKey.value = "";
  }
}
function updateWorkspace(item: WorkItem) {
  workspace.value = item;
  if (project.value && item.projectRevision != null)
    project.value = { ...project.value, rev: item.projectRevision };
  const index = items.value.findIndex((row) => rowKey(row) === rowKey(item));
  if (index >= 0) items.value[index] = item;
}
async function closeWorkspace() {
  workspace.value = undefined;
  project.value = undefined;
  openingError.value = "";
  await nextTick();
  if (listPanel.value) listPanel.value.scrollTop = savedScroll;
  void load(true);
}
function changed() {
  void load(true);
}
function focusRefresh() {
  if (document.visibilityState === "hidden") return;
  const nextActor = getUserInfo()?.userId;
  if (nextActor !== actorId.value) {
    actorId.value = nextActor;
    request?.abort();
    opening?.abort();
    directoryController?.abort();
    workspace.value = undefined;
    project.value = undefined;
    items.value = [];
    counts.value = null;
    people.value = new Map();
    openingError.value = "";
    savedScroll = 0;
    void load(true);
    return;
  }
  if (workspace.value) void open(workspace.value);
  else void load(true);
}
function visibleRefresh() {
  if (document.visibilityState === "visible") focusRefresh();
}
function identityChanged(event: StorageEvent) {
  if (event.key === "data_agent_user" || event.key === "data_agent_token") focusRefresh();
}

watch(projectId, () => void load(true));
watch(due, () => void load(true));
watch(kinds, () => void load(true), { deep: true });
onMounted(() => {
  window.addEventListener("focus", focusRefresh);
  window.addEventListener("storage", identityChanged);
  document.addEventListener("visibilitychange", visibleRefresh);
  void load(true);
});
onBeforeUnmount(() => {
  request?.abort();
  opening?.abort();
  directoryController?.abort();
  window.removeEventListener("focus", focusRefresh);
  window.removeEventListener("storage", identityChanged);
  document.removeEventListener("visibilitychange", visibleRefresh);
});
defineExpose({ refresh: () => (workspace.value ? focusRefresh() : load(true)) });
</script>

<template>
  <div class="my-work-root">
    <el-alert
      v-if="openingError && workspace"
      type="warning"
      :title="openingError"
      :closable="false"
    />
    <work-workspace
      v-if="workspace && project"
      :item="workspace"
      :project="project"
      :actor-id="actorId"
      :people="people"
      :actions="props.access.actions"
      :can-draft="Boolean(props.access.actions.RequestDraft)"
      @back="closeWorkspace"
      @changed="changed"
      @updated="updateWorkspace"
    />

    <section v-else ref="listPanel" class="my-work" :aria-busy="loading || Boolean(openingKey)">
    <div class="work-heading">
      <div>
        <h2>{{ text("我的工作") }}</h2>
        <p>{{ text("不必先选项目，先看现在需要你办理的事。") }}</p>
      </div>
      <el-button :loading="loading" :disabled="Boolean(openingKey)" @click="load(true)">
        <RefreshCw :size="16" aria-hidden="true" />{{ text("刷新") }}
      </el-button>
    </div>

    <div class="bucket-tabs" role="tablist" :aria-label="text('工作分组')">
      <button
        v-for="option in bucketOptions"
        :key="option.value"
        type="button"
        role="tab"
        :aria-selected="bucket === option.value"
        :class="{ active: bucket === option.value }"
        @click="changeBucket(option.value)"
      >
        {{ text(option.label) }}
        <span class="count">{{ counts ? counts[option.value] : "—" }}</span>
      </button>
    </div>

    <div class="filters">
      <el-select
        v-model="kinds"
        multiple
        collapse-tags
        clearable
        :aria-label="text('事项类型')"
        :placeholder="text('全部类型')"
      >
        <el-option
          v-for="kind in kindsFor(bucket)"
          :key="kind"
          :value="kind"
          :label="kindLabel(kind)"
        />
      </el-select>
      <el-select
        v-model="projectId"
        filterable
        clearable
        :aria-label="text('项目')"
        :placeholder="text('全部项目')"
      >
        <el-option
          v-for="item in projects"
          :key="item.id"
          :value="item.id"
          :label="[item.title, item.project_key].filter(Boolean).join(' · ')"
        />
      </el-select>
      <el-select
        v-model="due"
        clearable
        :aria-label="text('期限')"
        :placeholder="text('全部期限')"
      >
        <el-option
          v-for="(label, value) in dueLabels"
          :key="value"
          :value="value"
          :label="text(label)"
        />
      </el-select>
      <el-button v-if="hasFilters" link type="primary" @click="clearFilters">
        <RotateCcw :size="15" aria-hidden="true" />{{ text("清空筛选") }}
      </el-button>
    </div>

    <el-alert v-if="error" type="error" :title="error" :closable="false">
      <template #default>
        <p>{{ text("当前结果可能不完整。") }}</p>
        <el-button size="small" @click="load(true)">{{ text("重新加载") }}</el-button>
      </template>
    </el-alert>
    <el-alert
      v-else-if="!complete"
      type="warning"
      :closable="false"
      :title="text('部分事项加载失败，当前结果不完整，不能据此判断已全部处理完毕。')"
    />
    <el-alert v-if="openingError" type="warning" :title="openingError" :closable="false" />

    <div v-if="loading && !items.length" class="loading-state" role="status">
      <Inbox :size="26" aria-hidden="true" />
      <span>{{ text("正在加载我的工作…") }}</span>
    </div>

    <el-empty
      v-else-if="!loading && !items.length && !error"
      :description="
        text(
          !hasFilters && bucket === 'pending'
            ? '暂时没有需要你处理的工作'
            : '没有符合筛选条件的事项',
        )
      "
    >
      <template v-if="!hasFilters && bucket === 'pending'">
        <el-button type="primary" plain @click="emit('projects')">
          <FolderOpen :size="16" aria-hidden="true" />{{ text("查看我的项目") }}
        </el-button>
      </template>
      <el-button v-else plain @click="clearFilters">{{ text("清空筛选") }}</el-button>
    </el-empty>

    <div v-else class="work-list" role="list" :aria-label="text('工作事项')">
      <article
        v-for="item in items"
        :key="rowKey(item)"
        class="work-row"
        role="listitem"
      >
        <div class="work-summary">
          <div class="work-title">
            <el-tag disable-transitions :type="item.bucket === 'handled' ? 'info' : item.kind === 'rework' ? 'warning' : 'primary'">
              {{ kindLabel(item.kind) }}
            </el-tag>
            <h3>{{ item.title || text("名称受限的工作") }}</h3>
            <span class="project">{{ item.projectTitle || text("项目") }}</span>
          </div>
          <p class="why">{{ reason(item) }}</p>
          <div class="work-meta">
            <span>{{ text("交来") }} · {{ person(item.previousActorId) }}</span>
            <span>{{ text("做完给") }} · {{ person(item.nextActorId) }}</span>
            <span :class="{ overdue: overdue(item.dueAt) }">
              {{ text("期限") }} · {{ date(item.dueAt) }}
              <template v-if="overdue(item.dueAt)"> · {{ text("已逾期") }}</template>
            </span>
            <span v-if="item.revisionNo">{{ text("第") }} {{ item.revisionNo }} {{ text("版") }}</span>
          </div>
        </div>
        <div class="row-action">
          <el-button
            type="primary"
            plain
            :loading="openingKey === rowKey(item)"
            :disabled="Boolean(openingKey) && openingKey !== rowKey(item)"
            @click="open(item)"
          >
            {{ actionLabel(item) }}
          </el-button>
        </div>
      </article>
    </div>

    <div v-if="nextCursor && items.length" class="load-more">
      <el-button :loading="loadingMore" :disabled="loading" @click="load(false)">
        {{ text("加载更多") }}
      </el-button>
    </div>
    </section>
  </div>
</template>

<style scoped>
.my-work-root {
  display: grid;
  gap: 12px;
  min-width: 0;
}
.my-work {
  display: grid;
  gap: 14px;
  min-width: 0;
}
.work-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}
.work-heading h2 {
  margin: 0;
  font-size: 20px;
}
.work-heading p {
  margin: 4px 0 0;
  color: var(--el-text-color-secondary);
  font-size: 14px;
}
.bucket-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  border-bottom: 1px solid var(--el-border-color);
}
.bucket-tabs button {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 42px;
  padding: 8px 14px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--el-text-color-regular);
  font: inherit;
  cursor: pointer;
}
.bucket-tabs button:hover,
.bucket-tabs button.active {
  color: var(--el-color-primary);
}
.bucket-tabs button.active {
  border-bottom-color: var(--el-color-primary);
  font-weight: 600;
}
.bucket-tabs .count {
  min-width: 24px;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--el-fill-color);
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.6;
  text-align: center;
}
.filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.filters .el-select {
  width: min(100%, 190px);
}
.loading-state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 180px;
  color: var(--el-text-color-secondary);
}
.work-list {
  display: grid;
  border-top: 1px solid var(--el-border-color-lighter);
}
.work-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  padding: 16px 4px;
  border-bottom: 1px solid var(--el-border-color-lighter);
}
.work-row:hover {
  background: var(--el-fill-color-light);
}
.work-summary {
  min-width: 0;
  flex: 1;
}
.work-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 10px;
}
.work-title h3 {
  margin: 0;
  font-size: 16px;
  line-height: 1.45;
  overflow-wrap: anywhere;
}
.work-title .project {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.why {
  margin: 7px 0;
  color: var(--el-text-color-primary);
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.work-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 18px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.work-meta .overdue {
  color: var(--el-color-danger);
  font-weight: 600;
}
.row-action {
  flex: none;
}
.load-more {
  display: flex;
  justify-content: center;
  padding: 6px 0;
}
.my-work :deep(.el-alert__content) {
  width: 100%;
}
.my-work :deep(.el-alert__content p) {
  margin: 4px 0 8px;
}
@media (max-width: 720px) {
  .work-row {
    align-items: flex-start;
    flex-direction: column;
    gap: 10px;
  }
  .row-action,
  .row-action .el-button {
    width: 100%;
  }
  .filters .el-select {
    width: 100%;
  }
}
</style>

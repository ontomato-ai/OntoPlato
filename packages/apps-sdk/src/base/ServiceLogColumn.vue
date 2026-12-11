<script setup lang="ts">
import { computed, defineComponent, onScopeDispose, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElButton } from "element-plus/es/components/button/index";
import { ElInput, type InputEmits } from "element-plus/es/components/input/index";
import { ElOption } from "element-plus/es/components/select/index";
import { ElSelect } from "element-plus/es/components/select/index";
import type { ParsedLogRecord } from "@ontomato/contracts/observe";
import type { ServiceLogSourceRole } from "@ontomato/contracts/panel-projection";
import { appIcon } from "@ontomato/foundation-ui/icons";
import { observeMemberData, useMemberParam } from "@ontomato/panel-runtime/core/member";
import { usePanelContext } from "@ontomato/panel-runtime/core/context";
import { logLevelClass, useAppendLogBuffer, type BufferedLogLine } from "./use-append-log-buffer";

type LogEntry = BufferedLogLine<ParsedLogRecord>;

const props = withDefaults(defineProps<{
  /** Service role this column observes (`workbench` for the current edition or `backend` for ontology). */
  source: ServiceLogSourceRole;
  /** Column title text. */
  title: string;
  /** Small source label beside the title. */
  subtitle?: string;
  /** Curated platform icon name. */
  icon?: string;
}>(), {
  subtitle: "",
  icon: "activity",
});

const { t } = useI18n();
const panel = usePanelContext();
const sourceParam = useMemberParam("source");
const levelParam = useMemberParam("level");
const keywordParam = useMemberParam("keyword");
watch(() => props.source, value => sourceParam.set(value || null), { immediate: true });

const connected = ref(false);
const endMessage = ref("");
const paused = ref(false);
const filterLevel = ref("");
const filterKeyword = ref("");
const container = ref<HTMLElement | null>(null);
const { lines: logs, enqueue, clear: clearShown } = useAppendLogBuffer<ParsedLogRecord>({ container });
const seenLogIds = new Set<string>();
let keywordTimer: ReturnType<typeof setTimeout> | null = null;

function normalizeLogLevel(level?: string): string {
  const lower = (level ?? "").toLowerCase();
  if (lower === "trace" || lower === "debug") return "debug";
  if (lower === "info") return "info";
  if (lower === "warn" || lower === "warning") return "warn";
  if (lower === "error" || lower === "fatal") return "error";
  return lower;
}

const levelOptions = computed(() => [
  { label: t("common.all"), value: "" },
  { label: "DEBUG", value: "debug" },
  { label: "INFO", value: "info" },
  { label: "WARN", value: "warn" },
  { label: "ERROR", value: "error" },
]);
const iconComponent = computed(() => appIcon(props.icon));

watch(filterLevel, value => levelParam.set(value || null), { immediate: true });

function syncKeywordParam(value: string) {
  if (keywordTimer) {
    clearTimeout(keywordTimer);
    keywordTimer = null;
  }
  const trimmed = value.trim();
  keywordParam.set(trimmed || null);
}

watch(filterKeyword, (value) => {
  if (keywordTimer) {
    clearTimeout(keywordTimer);
    keywordTimer = null;
  }
  const trimmed = value.trim();
  if (!trimmed) {
    keywordParam.set(null);
    return;
  }
  keywordTimer = setTimeout(() => {
    keywordTimer = null;
    keywordParam.set(trimmed);
  }, 250);
});

onScopeDispose(() => {
  if (keywordTimer) {
    clearTimeout(keywordTimer);
    keywordTimer = null;
  }
});

function applyKeyword(value: string) {
  syncKeywordParam(value);
}

function applyKeywordOnEnter(event: Parameters<InputEmits["keydown"]>[0]) {
  if (event instanceof KeyboardEvent && !event.isComposing) applyKeyword(filterKeyword.value);
}

const LogObservation = defineComponent({
  name: "ServiceLogObservation",
  setup() {
    observeMemberData("lines", (items) => {
      if (paused.value) return;
      for (const raw of items) {
        const record = raw as unknown as ParsedLogRecord;
        if (record.logId) {
          if (seenLogIds.has(record.logId)) continue;
          seenLogIds.add(record.logId);
          if (seenLogIds.size > 4000) {
            const oldest = seenLogIds.values().next().value;
            if (oldest !== undefined) seenLogIds.delete(oldest);
          }
        }
        enqueue(record);
      }
    }, {
      onEnd: (state) => {
        connected.value = false;
        if (state.status === "forbidden") {
          seenLogIds.clear();
          clearShown();
        }
        endMessage.value = state.status === "error"
          ? (state.error.message || t("platform.errorGenericFallback"))
          : state.status === "forbidden"
            ? (state.reason ?? state.status)
            : state.status;
      },
    });
    return () => null;
  },
});

function connect() {
  endMessage.value = "";
  connected.value = true;
}
function disconnect() {
  connected.value = false;
}
function togglePause() {
  paused.value = !paused.value;
}
function clearLogs() {
  seenLogIds.clear();
  clearShown();
}

function formatLogLine(entry: LogEntry): string {
  const parts: string[] = [];
  if (entry.time) parts.push(entry.time);
  if (entry.level) parts.push(`[${entry.level.toUpperCase()}]`);
  if (entry.source) parts.push(`[${entry.source}]`);
  if (entry.correlationId) parts.push(`correlation=${entry.correlationId}`);
  if (entry.runId) parts.push(`run=${entry.runId}`);
  if (entry.turnKey) parts.push(`(turn ${entry.turnKey})`);
  else if (entry.taskId) parts.push(`(task ${entry.taskId})`);
  if (entry.message) parts.push(entry.message);
  if (entry.error) parts.push(entry.error);
  return parts.join(" ");
}

function matchesDisplayedFilter(entry: LogEntry): boolean {
  if (filterLevel.value && normalizeLogLevel(entry.level) !== filterLevel.value) {
    return false;
  }
  const needle = filterKeyword.value.trim().toLowerCase();
  if (!needle) return true;
  if (formatLogLine(entry).toLowerCase().includes(needle)) return true;
  const extraFields = [
    entry.context,
    entry.backendNodeId,
    entry.logId,
    (entry as { sessionId?: string }).sessionId,
  ];
  return extraFields.some((field) => typeof field === "string" && field.toLowerCase().includes(needle));
}

const visibleLogs = computed(() => logs.filter(matchesDisplayedFilter));
</script>

<template>
  <section class="sdk-service-log-column">
    <LogObservation v-if="connected" />
    <div class="panel-header">
      <component :is="iconComponent" class="panel-icon" />
      <span class="panel-title">{{ panel.t(title) }}</span>
      <span v-if="subtitle" class="panel-subtitle">{{ panel.t(subtitle) }}</span>
      <span class="panel-spacer" />
      <span
        class="status-dot"
        :class="connected ? 'is-connected' : 'is-disconnected'"
        :title="connected ? t('common.connected') : t('common.notConnected')"
      />
    </div>

    <div class="panel-toolbar">
      <el-select v-model="filterLevel" :placeholder="t('common.level')" size="small" class="level-select">
        <el-option v-for="option in levelOptions" :key="option.value" :label="option.label" :value="option.value" />
      </el-select>
      <el-input
        v-model="filterKeyword"
        :placeholder="t('observe.keywordSearch')"
        size="small"
        clearable
        class="keyword-input"
        @change="applyKeyword"
        @clear="applyKeyword('')"
        @keydown.enter="applyKeywordOnEnter"
      />
      <span class="panel-spacer" />
      <el-button size="small" :type="connected ? 'danger' : 'primary'" @click="connected ? disconnect() : connect()">
        {{ connected ? t("common.disconnect") : t("common.connect") }}
      </el-button>
      <el-button size="small" :disabled="!connected" @click="togglePause">
        {{ paused ? t("common.continue") : t("common.pause") }}
      </el-button>
      <el-button size="small" @click="clearLogs">{{ t("common.clear") }}</el-button>
    </div>

    <div v-if="endMessage" class="end-state" role="status">{{ endMessage }}</div>
    <div ref="container" class="log-content">
      <div v-for="entry in visibleLogs" :key="entry.key" class="log-line" :class="logLevelClass(entry.level)">
        {{ formatLogLine(entry) }}
      </div>
      <div v-if="!endMessage && visibleLogs.length === 0" class="empty-state">
        {{ connected ? t("observe.waitingForLogs") : t("observe.clickConnectToStart") }}
      </div>
    </div>
  </section>
</template>

<style scoped>
.sdk-service-log-column {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  height: 100%;
  border: 1px solid var(--ui-border, var(--sdk-border-color));
  border-radius: var(--radius-md, 8px);
  background: var(--sdk-bg-color);
  overflow: hidden;
}
.panel-header {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  background: var(--el-fill-color-light);
  border-bottom: 1px solid var(--el-border-color);
}
.panel-icon {
  width: 15px;
  height: 15px;
  flex: none;
  color: var(--el-text-color-secondary);
}
.panel-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}
.panel-subtitle {
  font-size: var(--text-xs, 12px);
  color: var(--el-text-color-secondary);
}
.panel-spacer { flex: 1 1 auto; }
.status-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex: 0 0 auto;
  transition: background 0.3s;
}
.status-dot.is-connected {
  background: var(--el-color-success);
  animation: pulse-dot 1.5s ease-in-out infinite;
}
.status-dot.is-disconnected { background: var(--el-text-color-disabled); }
@keyframes pulse-dot {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.5; }
}
.panel-toolbar {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border-bottom: 1px solid var(--observe-border, var(--el-border-color-lighter));
}
.level-select { width: 90px; }
.keyword-input { width: 140px; }
.end-state {
  flex: none;
  padding: 6px 12px;
  color: var(--el-color-danger);
  overflow-wrap: anywhere;
}
.log-content {
  flex: 1 1 auto;
  min-height: 0;
  overflow: auto;
  padding: 8px 12px;
  box-sizing: border-box;
  font-family: var(--font-mono, monospace);
  font-size: 12px;
  line-height: 1.6;
  background: var(--sdk-fill-color-extra-light, transparent);
}
.log-line {
  white-space: pre-wrap;
  word-break: break-all;
  color: var(--sdk-text-color-regular);
}
.log-line.log-error { color: var(--el-color-danger); }
.log-line.log-warn { color: var(--el-color-warning); }
.log-line.log-debug { color: var(--el-text-color-placeholder); }
.log-line.log-info { color: var(--el-color-success); }
.empty-state {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 100%;
  color: var(--sdk-text-color-secondary);
  font-family: var(--font-family, sans-serif);
}
</style>

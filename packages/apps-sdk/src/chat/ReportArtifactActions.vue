<script setup lang="ts">
import { computed, inject, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElButton } from "element-plus/es/components/button/index";
import { ElMessage } from "element-plus/es/components/message/index";
import { isReportArtifactPath } from "@ontomato/contracts/agent-artifact-markdown";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import { appIcon } from "@ontomato/foundation-ui/icons";
import OperationButton from "../base/OperationButton.vue";
import { conversationSendErrorDisplayLabels } from "@ontomato/agent-shell-ui";
import { platformErrorBodyFromCaught, type PlatformErrorBody } from "@ontomato/contracts/error-body";
import { ErrorDisplay } from "@ontomato/foundation-ui/data-state";
import { useShellLabels } from "@ontomato/platform-core/composables/useShellLabels";
import type { OperationOutcome } from "@ontomato/panel-runtime/core/operation-dispatch";
import { panelContextKey } from "@ontomato/panel-runtime/core/context";

/**
 * Single shared title-bar actions component for previewed reports (`outputs/reports/.../report.md`).
 * Supports panel-declared operations (`pdfOperation` / `dashboardOperation`) via `OperationButton`,
 * host-shell callbacks (`downloadPdf` / `createDashboard`), and the optional `createPpt` follow-up action
 * when the active agent carries the report skill.
 */
const props = defineProps<{
  artifact: RuntimeArtifact;
  title: string;
  pdfOperation?: boolean;
  dashboardOperation?: boolean;
  downloadPdf?: (artifactId: string) => Promise<void>;
  createDashboard?: (artifactId: string, name: string) => Promise<{ id: string; skippedCharts?: number } | null>;
  createPpt?: (message: string) => Promise<void>;
}>();

const emit = defineEmits<{ openDashboard: [id: string] }>();

const { t } = useI18n();
const shellLabels = useShellLabels();
const panel = inject(panelContextKey, null);
const downloading = ref(false);
const creating = ref(false);
const creatingPpt = ref(false);
const sendError = ref<PlatformErrorBody | null>(null);
const downloadIcon = appIcon("download");
const dashboardIcon = appIcon("dashboards");
const pptIcon = appIcon("presentation");

const isReport = computed(() => isReportArtifactPath(props.artifact.path));
const hasAnyAction = computed(() =>
  Boolean(props.pdfOperation || props.dashboardOperation || props.downloadPdf || props.createDashboard || props.createPpt),
);
const dashboardName = computed(() => {
  const cleaned = props.title.trim();
  if (!cleaned || /^report\.md$/i.test(cleaned)) return t("conversationResults.dashboardName");
  return cleaned.slice(0, 50);
});

function notify(kind: "success" | "error", text: string) {
  if (panel) {
    panel.notify({ kind, text });
  } else if (kind === "success") {
    ElMessage.success(text);
  } else {
    ElMessage.error(text);
  }
}

function reportError(error: unknown) {
  notify("error", error instanceof Error ? error.message : String(error));
}

const sendErrorLabels = computed(() => sendError.value
  ? conversationSendErrorDisplayLabels(sendError.value, shellLabels.value)
  : {});

watch(() => [props.artifact.id, props.artifact.path], () => {
  sendError.value = null;
});

async function openCreatedDashboard(id: string, skippedCharts = 0) {
  notify(
    "success",
    t(skippedCharts ? "conversationResults.dashboardSavedWithoutSomeCharts" : "conversationResults.dashboardSaved"),
  );
  if (!panel) {
    emit("openDashboard", id);
    return;
  }
  const entry = panel.entryMenu?.value?.panelUses.find((item) => "panelId" in item && item.panelId === "builtin-product-dashboards");
  const path = entry?.path ?? "/dashboards";
  const [base, query = ""] = path.split("?");
  const params = new URLSearchParams(query);
  params.set("dashboardId", id);
  try {
    await panel.navigate(`${base}?${params}`);
  } catch {
    notify("error", t("conversationResults.openDashboardFailed"));
  }
}

async function dashboardCreated(outcome: OperationOutcome) {
  if (outcome.kind !== "success" || !outcome.data || typeof outcome.data !== "object"
      || !("id" in outcome.data) || typeof outcome.data.id !== "string") {
    if ("message" in outcome && typeof outcome.message === "string") {
      notify("error", outcome.message);
    }
    return;
  }
  const skippedCharts = "skippedCharts" in outcome.data && typeof outcome.data.skippedCharts === "number"
    ? outcome.data.skippedCharts
    : 0;
  await openCreatedDashboard(outcome.data.id, skippedCharts);
}

async function handleDownloadPdf() {
  if (!props.downloadPdf || downloading.value) return;
  downloading.value = true;
  try {
    await props.downloadPdf(props.artifact.id);
  } catch (error) {
    reportError(error);
  } finally {
    downloading.value = false;
  }
}

async function handleCreateDashboard() {
  if (!props.createDashboard || creating.value) return;
  creating.value = true;
  try {
    const created = await props.createDashboard(props.artifact.id, dashboardName.value);
    if (!created) return;
    await openCreatedDashboard(created.id, created.skippedCharts ?? 0);
  } catch (error) {
    reportError(error);
  } finally {
    creating.value = false;
  }
}

async function handleCreatePpt() {
  if (!props.createPpt || creatingPpt.value) return;
  creatingPpt.value = true;
  sendError.value = null;
  try {
    await props.createPpt(t("conversationResults.pptRequest", { source: props.artifact.path }));
  } catch (error) {
    sendError.value = platformErrorBodyFromCaught(error, "SEND_FAILED");
  } finally {
    creatingPpt.value = false;
  }
}
</script>

<template>
  <div v-if="isReport && hasAnyAction" class="sdk-report-action-stack">
    <div class="sdk-report-actions">
    <OperationButton
      v-if="pdfOperation"
      :key="`pdf-${artifact.id}`"
      operation="downloadReportPdf"
      :label="t('conversationResults.pdf')"
      icon="download"
      size="small"
      :parameters="{ artifactId: artifact.id }"
      :notify-success="false"
      :show-result="false"
      @error="reportError"
    />
    <ElButton
      v-else-if="downloadPdf"
      size="small"
      :loading="downloading"
      :disabled="downloading"
      @click="handleDownloadPdf"
    >
      <component v-if="!downloading" :is="downloadIcon" class="sdk-report-action-icon" :size="14" aria-hidden="true" />
      <span>{{ t("conversationResults.pdf") }}</span>
    </ElButton>
    <OperationButton
      v-if="dashboardOperation"
      :key="`dashboard-${artifact.id}`"
      operation="createReportDashboard"
      :label="t('conversationResults.dashboard')"
      icon="dashboards"
      size="small"
      :parameters="{ artifactId: artifact.id, name: dashboardName }"
      :notify-success="false"
      :show-result="false"
      @done="dashboardCreated"
      @error="reportError"
    />
    <ElButton
      v-else-if="createDashboard"
      size="small"
      :loading="creating"
      :disabled="creating"
      @click="handleCreateDashboard"
    >
      <component v-if="!creating" :is="dashboardIcon" class="sdk-report-action-icon" :size="14" aria-hidden="true" />
      <span>{{ t("conversationResults.dashboard") }}</span>
    </ElButton>
    <ElButton
      v-if="createPpt"
      size="small"
      :loading="creatingPpt"
      :disabled="creatingPpt"
      @click="handleCreatePpt"
    >
      <component v-if="!creatingPpt" :is="pptIcon" class="sdk-report-action-icon" :size="14" aria-hidden="true" />
      <span>{{ t("conversationResults.ppt") }}</span>
    </ElButton>
    </div>
    <ErrorDisplay v-if="sendError" class="sdk-report-action-send-error" :error="sendError" :labels="sendErrorLabels" />
  </div>
</template>

<style scoped>
.sdk-report-action-stack {
  display: inline-flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  flex-shrink: 0;
  min-width: 0;
}
.sdk-report-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.sdk-report-action-send-error {
  max-width: min(420px, 68vw);
  padding: 2px 0;
}
.sdk-report-actions :deep(.sdk-operation-button) {
  display: contents;
}
.sdk-report-actions :deep(.sdk-operation-button > p) {
  display: none;
}
.sdk-report-action-icon {
  margin-inline-end: 6px;
  flex-shrink: 0;
}
</style>

<script setup lang="ts">
import { computed, inject, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ElButton } from "element-plus/es/components/button/index";
import { ElMessage } from "element-plus/es/components/message/index";
import { conversationSendErrorHeadline } from "@ontomato/agent-shell-ui";
import { isReportArtifactPath } from "@ontomato/contracts/agent-artifact-markdown";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import { platformErrorBodyFromCaught } from "@ontomato/contracts/error-body";
import { appIcon } from "@ontomato/foundation-ui/icons";
import OperationButton from "../base/OperationButton.vue";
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
  createPpt?: (message: string, artifact: RuntimeArtifact) => Promise<void>;
  editReport?: () => void;
  editLabel?: string;
}>();

const emit = defineEmits<{ openDashboard: [id: string] }>();

const { t } = useI18n();
const panel = inject(panelContextKey, null);
const downloading = ref(false);
const creating = ref(false);
const creatingPpt = ref(false);
const pdfIcon = appIcon("fileDown");
const editIcon = appIcon("pencil");
const dashboardIcon = appIcon("dashboards");
const pptIcon = appIcon("presentation");

const isReport = computed(() => isReportArtifactPath(props.artifact.path));
const hasAnyAction = computed(() =>
  Boolean(props.pdfOperation || props.dashboardOperation || props.downloadPdf || props.createDashboard || props.createPpt || props.editReport),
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
  try {
    await props.createPpt(t("conversationResults.pptRequest", { source: props.artifact.path }), props.artifact);
  } catch (error) {
    // Dispatched send failures are owned by the conversation composer and resolved by the host;
    // pre-send guards (such as a busy session) or standalone callback rejections report one readable notice here.
    const body = platformErrorBodyFromCaught(error, "SEND_FAILED");
    const message = conversationSendErrorHeadline(body, {
      sendFailed: t("assistant.sendFailed"),
      sendOutcomeUnknown: t("assistant.sendOutcomeUnknown"),
      sendNetworkUnreachable: t("assistant.sendNetworkUnreachable"),
    });
    notify("error", message);
  } finally {
    creatingPpt.value = false;
  }
}
</script>

<template>
  <div v-if="isReport && hasAnyAction" class="sdk-report-actions">
    <ElButton
      v-if="editReport"
      size="small"
      :data-tooltip="editLabel || 'Edit report'"
      :aria-label="editLabel || 'Edit report'"
      @click="editReport"
    >
      <component :is="editIcon" :size="15" aria-hidden="true" />
    </ElButton>
    <OperationButton
      v-if="pdfOperation"
      :key="`pdf-${artifact.id}`"
      operation="downloadReportPdf"
      :label="t('conversationResults.pdf')"
      icon="fileDown"
      icon-only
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
      :data-tooltip="t('conversationResults.pdf')"
      :aria-label="t('conversationResults.pdf')"
      @click="handleDownloadPdf"
    >
      <component v-if="!downloading" :is="pdfIcon" :size="15" aria-hidden="true" />
    </ElButton>
    <OperationButton
      v-if="dashboardOperation"
      :key="`dashboard-${artifact.id}`"
      operation="createReportDashboard"
      :label="t('conversationResults.dashboard')"
      icon="dashboards"
      icon-only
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
      :data-tooltip="t('conversationResults.dashboard')"
      :aria-label="t('conversationResults.dashboard')"
      @click="handleCreateDashboard"
    >
      <component v-if="!creating" :is="dashboardIcon" :size="15" aria-hidden="true" />
    </ElButton>
    <ElButton
      v-if="createPpt"
      size="small"
      :loading="creatingPpt"
      :disabled="creatingPpt"
      :data-tooltip="t('conversationResults.ppt')"
      :aria-label="t('conversationResults.ppt')"
      @click="handleCreatePpt"
    >
      <component v-if="!creatingPpt" :is="pptIcon" :size="15" aria-hidden="true" />
    </ElButton>
  </div>
</template>

<style scoped>
.sdk-report-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.sdk-report-actions :deep(.sdk-operation-button) {
  display: contents;
}
.sdk-report-actions :deep(.sdk-operation-button > p) {
  display: none;
}
.sdk-report-actions :deep(.el-button) {
  width: 32px;
  height: 32px;
  padding: 0;
  margin-inline-start: 0;
}
</style>

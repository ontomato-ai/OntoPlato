<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { isReportArtifactPath } from "@ontomato/contracts/agent-artifact-markdown";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import OperationButton from "../base/OperationButton.vue";
import type { OperationOutcome } from "@ontomato/panel-runtime/core/operation-dispatch";
import { usePanelContext } from "@ontomato/panel-runtime/core/context";

/** Title-bar actions for previewed reports when the preview projection declares report operations. */
const props = defineProps<{
  artifact: RuntimeArtifact;
  title: string;
  pdfOperation: boolean;
  dashboardOperation: boolean;
}>();

const { t } = useI18n();
const panel = usePanelContext();

const isReport = computed(() => isReportArtifactPath(props.artifact.path));
const dashboardName = computed(() => {
  const cleaned = props.title.trim();
  if (!cleaned || /^report\.md$/i.test(cleaned)) return t("conversationResults.dashboardName");
  return cleaned.slice(0, 50);
});

function reportError(error: Error) {
  panel.notify({ kind: "error", text: error.message });
}

async function dashboardCreated(outcome: OperationOutcome) {
  if (outcome.kind !== "success" || !outcome.data || typeof outcome.data !== "object"
      || !("id" in outcome.data) || typeof outcome.data.id !== "string") {
    if ("message" in outcome && typeof outcome.message === "string") {
      panel.notify({ kind: "error", text: outcome.message });
    }
    return;
  }
  const skippedCharts = "skippedCharts" in outcome.data && typeof outcome.data.skippedCharts === "number"
    ? outcome.data.skippedCharts
    : 0;
  panel.notify({
    kind: "success",
    text: t(skippedCharts ? "conversationResults.dashboardSavedWithoutSomeCharts" : "conversationResults.dashboardSaved"),
  });
  const entry = panel.entryMenu?.value?.panelUses.find(item => "panelId" in item && item.panelId === "builtin-product-dashboards");
  const path = entry?.path ?? "/dashboards";
  const [base, query = ""] = path.split("?");
  const params = new URLSearchParams(query);
  params.set("dashboardId", outcome.data.id);
  try {
    await panel.navigate(`${base}?${params}`);
  } catch {
    panel.notify({ kind: "error", text: t("conversationResults.openDashboardFailed") });
  }
}
</script>

<template>
  <div v-if="isReport && (pdfOperation || dashboardOperation)" class="sdk-report-actions">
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
</style>

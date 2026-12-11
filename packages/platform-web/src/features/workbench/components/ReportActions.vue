<script setup lang="ts">
import { computed, ref } from "vue";
import { ElMessage } from "element-plus";
import { useI18n } from "vue-i18n";
import { FileDown, LayoutDashboard, LoaderCircle } from "lucide-vue-next";
import { isReportArtifactPath } from "@ontomato/contracts/agent-artifact-markdown";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";

/** Report preview title-bar actions: export PDF and create a multi-card dashboard from the report. */
const props = defineProps<{
  artifact: RuntimeArtifact;
  title: string;
  downloadPdf?: (artifactId: string) => Promise<void>;
  createDashboard?: (artifactId: string, name: string) => Promise<{ id: string; skippedCharts?: number } | null>;
}>();
const emit = defineEmits<{ openDashboard: [id: string] }>();
const { t } = useI18n();

const isReport = computed(() => isReportArtifactPath(props.artifact.path));
const downloading = ref(false);
const creating = ref(false);

const dashboardName = computed(() => {
  const cleaned = props.title.trim();
  if (!cleaned || /^report\.md$/i.test(cleaned)) return t("conversationResults.dashboardName");
  return cleaned.slice(0, 50);
});

async function handleDownloadPdf() {
  if (!props.downloadPdf || downloading.value) return;
  downloading.value = true;
  try {
    await props.downloadPdf(props.artifact.id);
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : String(error));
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
    ElMessage.success(t(created.skippedCharts
      ? "conversationResults.dashboardSavedWithoutSomeCharts"
      : "conversationResults.dashboardSaved"));
    emit("openDashboard", created.id);
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : String(error));
  } finally {
    creating.value = false;
  }
}
</script>

<template>
  <div v-if="isReport && (downloadPdf || createDashboard)" class="report-actions">
    <button
      v-if="downloadPdf"
      type="button"
      class="report-action-button"
      :disabled="downloading"
      :aria-busy="downloading || undefined"
      @click="handleDownloadPdf"
    >
      <LoaderCircle v-if="downloading" :size="14" class="report-action-spinner" aria-hidden="true" />
      <FileDown v-else :size="14" aria-hidden="true" />
      <span>{{ t("conversationResults.pdf") }}</span>
    </button>
    <button
      v-if="createDashboard"
      type="button"
      class="report-action-button"
      :disabled="creating"
      :aria-busy="creating || undefined"
      @click="handleCreateDashboard"
    >
      <LoaderCircle v-if="creating" :size="14" class="report-action-spinner" aria-hidden="true" />
      <LayoutDashboard v-else :size="14" aria-hidden="true" />
      <span>{{ t("conversationResults.dashboard") }}</span>
    </button>
  </div>
</template>

<style scoped>
.report-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.report-action-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 28px;
  padding: 0 10px;
  border: 1px solid var(--el-border-color-light);
  border-radius: var(--radius-sm, 6px);
  background: var(--el-fill-color-light);
  color: var(--el-text-color-regular);
  font: inherit;
  font-size: 12px;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.15s, color 0.15s, border-color 0.15s;
}
.report-action-button:hover:not(:disabled) {
  background: var(--el-color-primary-light-9);
  border-color: var(--el-color-primary-light-7);
  color: var(--el-color-primary);
}
.report-action-button:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 2px;
}
.report-action-button:disabled {
  opacity: 0.6;
  cursor: wait;
}
.report-action-spinner {
  animation: report-action-spin 1s linear infinite;
}
@keyframes report-action-spin {
  to { transform: rotate(360deg); }
}
@media (prefers-reduced-motion: reduce) {
  .report-action-spinner { animation: none; }
}
</style>

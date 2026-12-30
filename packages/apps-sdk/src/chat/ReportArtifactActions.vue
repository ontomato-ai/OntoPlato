<script setup lang="ts">
import { computed, inject, ref } from "vue";
import { useI18n } from "vue-i18n";
import { ActionTooltip } from "@ontomato/foundation-ui/overlay";
import { ElButton } from "element-plus/es/components/button/index";
import { ElMessage } from "element-plus/es/components/message/index";
import { conversationSendErrorHeadline } from "@ontomato/agent-shell-ui";
import { isReportArtifactPath } from "@ontomato/contracts/agent-artifact-markdown";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import { platformErrorBodyFromCaught } from "@ontomato/contracts/error-body";
import {
  personalBoardPath, personalBoardPinResultSchema, type PersonalBoardPinInput, type PersonalBoardPinResult,
} from "@ontomato/contracts/platform-home";
import { appIcon } from "@ontomato/foundation-ui/icons";
import OperationButton from "../base/OperationButton.vue";
import type { OperationOutcome } from "@ontomato/panel-runtime/core/operation-dispatch";
import { panelContextKey } from "@ontomato/panel-runtime/core/context";

/**
 * Single shared title-bar actions component for previewed conversation results. Reports
 * (`outputs/reports/.../report.md`) offer PDF download and the optional `createPpt` follow-up; reports, charts
 * (`.chart.json`) and datasets (`.dataset.json`) offer "Pin to personal board". Each action is either a panel-declared
 * operation (`pdfOperation` / `pinOperation`, run through `OperationButton` as the local operations `downloadReportPdf` /
 * `pinToBoard`) or a host-shell callback (`downloadPdf` / `pinToBoard`). A pin sends only the artifact reference; the
 * server verifies the artifact and settles the projection, then the board it landed on opens.
 */
const props = defineProps<{
  artifact: RuntimeArtifact;
  title: string;
  pdfOperation?: boolean;
  pinOperation?: boolean;
  downloadPdf?: (artifactId: string) => Promise<void>;
  pinToBoard?: (input: PersonalBoardPinInput) => Promise<PersonalBoardPinResult | null>;
  createPpt?: (message: string, artifact: RuntimeArtifact) => Promise<void>;
  editReport?: () => void;
  editLabel?: string;
}>();

const emit = defineEmits<{ openBoard: [panelId: string] }>();

const { t, te } = useI18n();
const panel = inject(panelContextKey, null);
const downloading = ref(false);
const pinning = ref(false);
const creatingPpt = ref(false);
const pdfIcon = appIcon("fileDown");
const editIcon = appIcon("pencil");
const pinIcon = appIcon("dashboards");
const pptIcon = appIcon("presentation");

/** Label keys belong to the platform locale tables; the English text stands in until a locale provides them. */
function text(key: string, fallback: string): string {
  return te(key) ? t(key) : fallback;
}

const isReport = computed(() => isReportArtifactPath(props.artifact.path));
const pinKind = computed<PersonalBoardPinInput["kind"] | null>(() => {
  if (isReport.value) return "report";
  if (props.artifact.path.endsWith(".chart.json")) return "chart";
  if (props.artifact.path.endsWith(".dataset.json")) return "dataset";
  return null;
});
const showPdf = computed(() => isReport.value && Boolean(props.pdfOperation || props.downloadPdf));
const showPin = computed(() => pinKind.value !== null && Boolean(props.pinOperation || props.pinToBoard));
const showPpt = computed(() => isReport.value && Boolean(props.createPpt));
const hasAnyAction = computed(() => showPdf.value || showPin.value || showPpt.value || (isReport.value && Boolean(props.editReport)));
const pinLabel = computed(() => text("conversationResults.pinToBoard", "Pin to board"));
const pinInput = computed<PersonalBoardPinInput>(() => {
  const title = props.title.trim();
  return {
    sessionId: props.artifact.sessionId,
    runId: props.artifact.runId,
    artifactId: props.artifact.id,
    kind: pinKind.value ?? "report",
    ...(title && !/^report\.md$/i.test(title) ? { title: title.slice(0, 200) } : {}),
  };
});

function notify(kind: "success" | "error", message: string) {
  if (panel) {
    panel.notify({ kind, text: message });
  } else if (kind === "success") {
    ElMessage.success(message);
  } else {
    ElMessage.error(message);
  }
}

function reportError(error: unknown) {
  notify("error", error instanceof Error ? error.message : String(error));
}

async function openPinnedBoard(pinned: PersonalBoardPinResult) {
  notify("success", pinned.skipped
    ? text("conversationResults.pinnedToBoardWithSkipped", "Pinned to your personal board. Parts without a verifiable data source were left out.")
    : text("conversationResults.pinnedToBoard", "Pinned to your personal board."));
  if (!panel) {
    emit("openBoard", pinned.panelId);
    return;
  }
  try {
    await panel.navigate(personalBoardPath(pinned.panelId));
  } catch {
    notify("error", text("conversationResults.openBoardFailed", "Pinned, but the personal board could not be opened. Open it from the personal board page."));
  }
}

async function pinned(outcome: OperationOutcome) {
  const result = outcome.kind === "success" ? personalBoardPinResultSchema.safeParse(outcome.data) : null;
  if (!result?.success) {
    if ("message" in outcome && typeof outcome.message === "string") notify("error", outcome.message);
    return;
  }
  await openPinnedBoard(result.data);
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

async function handlePin() {
  if (!props.pinToBoard || pinning.value) return;
  pinning.value = true;
  try {
    const result = await props.pinToBoard(pinInput.value);
    if (!result) return;
    await openPinnedBoard(result);
  } catch (error) {
    reportError(error);
  } finally {
    pinning.value = false;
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
  <div v-if="hasAnyAction" class="sdk-report-actions">
    <ActionTooltip v-if="isReport && editReport" :content="editLabel || 'Edit report'">
      <ElButton size="small" :aria-label="editLabel || 'Edit report'" @click="editReport">
        <component :is="editIcon" :size="15" aria-hidden="true" />
      </ElButton>
    </ActionTooltip>
    <template v-if="showPdf">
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
      <ActionTooltip v-else :content="t('conversationResults.pdf')">
        <ElButton size="small" :aria-label="t('conversationResults.pdf')" :loading="downloading" @click="handleDownloadPdf">
          <component :is="pdfIcon" v-if="!downloading" :size="15" aria-hidden="true" />
        </ElButton>
      </ActionTooltip>
    </template>
    <template v-if="showPin">
      <OperationButton
        v-if="pinOperation"
        :key="`pin-${artifact.id}`"
        operation="pinToBoard"
        :label="pinLabel"
        icon="dashboards"
        icon-only
        size="small"
        :parameters="pinInput"
        :notify-success="false"
        :show-result="false"
        @done="pinned"
        @error="reportError"
      />
      <ActionTooltip v-else :content="pinLabel">
        <ElButton size="small" :aria-label="pinLabel" :loading="pinning" @click="handlePin">
          <component :is="pinIcon" v-if="!pinning" :size="15" aria-hidden="true" />
        </ElButton>
      </ActionTooltip>
    </template>
    <ActionTooltip v-if="showPpt" :content="t('conversationResults.ppt')">
      <ElButton size="small" :aria-label="t('conversationResults.ppt')" :loading="creatingPpt" @click="handleCreatePpt">
        <component :is="pptIcon" v-if="!creatingPpt" :size="15" aria-hidden="true" />
      </ElButton>
    </ActionTooltip>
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

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef } from "vue";
import { useI18n } from "vue-i18n";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { PanelHumanOperationDispatchResponse } from "@ontomato/contracts/panel-agent";
import type { PanelOperationCall } from "@ontomato/contracts/panel-manifest";
import type { PanelOwnerOperationDescriptor, PanelReadOperationResult } from "@ontomato/contracts/panel-operations";
import { PANEL_UPLOAD_RECEIPTS, panelUploadExtensions, panelUploadSize, writePanelUploadInput, type PanelUploadDeclaration, type PanelUploadReceipt } from "@ontomato/contracts/panel-upload";
import { usePanelContext, useProjectionSlot } from "@ontomato/panel-runtime/core/context";
import { useMember, useMemberOperations } from "@ontomato/panel-runtime/core/member";
import { stageMemberUploads, stageOperationUploads } from "@ontomato/panel-runtime/core/operation-uploads";
import { usePanelOperation } from "@ontomato/panel-runtime/core/panel-operation";
import { formatOperationOutcome, isOperationReady, resolveBoundOperationParams, resolveOperationTarget } from "@ontomato/panel-runtime/core/operation-dispatch";
import { isActionValuesEnvelope, wrapActionOperationInput } from "@ontomato/panel-runtime/core/operation-input-schema";
import { createPlatformErrorBody, parsePlatformErrorBody, type PlatformErrorBody } from "@ontomato/contracts/error-body";
import { ErrorDisplay } from "@ontomato/foundation-ui/data-state";
import { useDataStateLabels } from "@ontomato/panel-runtime/core/data-state-labels";
import { errorBodyFromCaught } from "@ontomato/panel-runtime/core/member-data-state";
import UnavailableTooltip from "./UnavailableTooltip.vue";

/**
 * The control of one operation that takes a file (its owner declares `uploads`), run as the reader the way an
 * `OperationButton` runs a write. It may first show the format rules, then opens the file picker limited to the declared
 * kinds, checks the picked file against the declared kinds and size, stages it via the shared upload helper, and writes
 * once with the staged file as the declared input. The host confirms where the owner asks, naming the file. The owner's
 * receipt is shown beneath, and a refusal emits `refused` with the staged file receipt so the hosting panel can decide
 * any domain-specific follow-up. When the owner marks the operation unavailable, the trigger stays disabled and shows
 * the owner's reason in a hover/focus tooltip.
 */
const props = withDefaults(
  defineProps<{
    /**
     * The operation it runs: the projection's local name for it under `operations`; its owner declares `uploads`.
     * Omit when the placement declares `upload` to stage files and publish opaque `receipts` without dispatching.
     */
    operation?: string;
    /** JSON Pointer of the upload input when the operation declares more than one upload slot (e.g. `"/values/doc"`). */
    input?: string;
    /** Further operation input sent beside the file. */
    params?: Readonly<Record<string, unknown>>;
    /** Trigger button label (panel message key via `panel.t` or literal; defaults to the operation label). */
    label?: string;
    /** Button emphasis: `"primary"` or `"default"`. */
    type?: "primary" | "default";
    /** Optional title for the format-rules dialog (defaults to the trigger button label). */
    dialogTitle?: string;
    /** Optional introductory text shown in the pre-upload dialog (resolved via `panel.t`). */
    intro?: string;
    /** Optional list of format rules shown in the pre-upload dialog (each resolved via `panel.t`). */
    rules?: readonly string[];
    /** Optional label for the choose-file button inside the dialog. */
    chooseLabel?: string;
    /** Disables the upload trigger. */
    disabled?: boolean;
  }>(),
  {
    operation: undefined,
    input: undefined,
    params: undefined,
    label: undefined,
    type: "primary",
    dialogTitle: undefined,
    intro: undefined,
    rules: undefined,
    chooseLabel: undefined,
    disabled: false,
  },
);

const emit = defineEmits<{
  /** Emitted with staged file receipts in stage-only mode (when the placement declares `upload` with no operation). */
  staged: [files: readonly PanelUploadReceipt[]];
  /** Emitted with the host's receipt after the owner accepted the file(s). */
  uploaded: [
    response: PanelHumanOperationDispatchResponse | PanelReadOperationResult,
    meta: { readonly file: PanelUploadReceipt; readonly files?: readonly PanelUploadReceipt[] },
  ];
  /** Emitted when the owner refuses the dispatched write, carrying the staged file receipt(s) for optional panel follow-up. */
  refused: [
    response: PanelHumanOperationDispatchResponse,
    meta: { readonly file: PanelUploadReceipt; readonly files?: readonly PanelUploadReceipt[] },
  ];
  /** Emitted when the file is refused before it is sent, or staging or execution fails. */
  error: [error: Error];
}>();

const { t, locale } = useI18n();
const dataStateLabels = useDataStateLabels();
const slot = useProjectionSlot();
const panel = usePanelContext();
const member = useMember();

const fileInput = ref<HTMLInputElement | null>(null);
const rulesOpen = ref(false);
const uploading = ref(false);
const failure = shallowRef<Error | null>(null);
/** What the owner said of the last selection, with its file receipt(s). */
const receipt = shallowRef<{
  message: string;
  ok: boolean;
  files: readonly PanelUploadReceipt[];
  code?: string;
  error?: PlatformErrorBody;
} | null>(null);
const failureErrorBody = computed<PlatformErrorBody | null>(() =>
  failure.value ? errorBodyFromCaught(failure.value, "UPLOAD_FAILED") : null,
);
const receiptErrorBody = computed<PlatformErrorBody | null>(() => {
  if (!receipt.value || receipt.value.ok) return null;
  return receipt.value.error ?? createPlatformErrorBody({ code: receipt.value.code ?? "UPLOAD_REFUSED", message: receipt.value.message });
});

const stagedUpload = panel.manifest.members[slot.slot]?.upload ?? null;
const isStageOnly = stagedUpload !== null && !props.operation;

/** The member's (or sibling upload anchor's) operations, as their owners admit them now. */
const anchorOperation = isStageOnly
  ? usePanelOperation(stagedUpload.member, stagedUpload.operation, { entry: false })
  : null;
const operations = anchorOperation ? anchorOperation.state : useMemberOperations();
const operationName = isStageOnly ? stagedUpload.operation : props.operation ?? "";
if (!isStageOnly && (!props.operation || !Object.hasOwn(slot.projection.operations ?? {}, props.operation)))
  throw new Error(`The projection in member '${slot.slot}' names no operation '${props.operation ?? ""}'`);
if (isStageOnly) {
  onBeforeUnmount(() => {
    panel.instance.setMemberOutput(slot.slot, PANEL_UPLOAD_RECEIPTS, null);
  });
}
/** The owner's description of the upload; nothing is sent until the owner admits it. */
const published = computed<PanelOwnerOperationDescriptor | null>(() =>
  operations.value.status === "ready" ? operations.value.value[operationName] ?? null : null);
const unavailableReason = computed(() => published.value?.unavailable?.reason || undefined);
const declared = computed<PanelUploadDeclaration | null>(() => {
  const descriptor = published.value;
  if (!descriptor || descriptor.unavailable) return null;
  const uploads = descriptor.uploads;
  if (!uploads?.length) throw new Error(`Operation '${operationName}' takes no file`);
  const pointer = isStageOnly ? stagedUpload.input : props.input;
  if (pointer) {
    const matched = uploads.find(upload => upload.input === pointer);
    if (!matched) throw new Error(`Operation '${operationName}' declares no upload input '${pointer}'`);
    return matched;
  }
  if (uploads.length > 1) {
    throw new Error(`Operation '${operationName}' declares multiple uploads; specify the 'input' pointer prop`);
  }
  return uploads[0]!;
});
const allowMultiple = computed(() => (declared.value?.maxFiles ?? 1) > 1);
const operationId = computed(() =>
  isStageOnly
    ? panel.instance.operationIdOf(stagedUpload.member, stagedUpload.operation)
    : panel.instance.operationIdOf(slot.slot, operationName));

const triggerLabel = computed(() => (props.label ? panel.t(props.label) : published.value?.label ?? ""));
const hasRulesDialog = computed(() => Boolean(props.intro || props.rules?.length));
const extensions = computed(() => declared.value ? panelUploadExtensions(declared.value).join(",") || undefined : undefined);
const targetInfo = computed(() =>
  resolveOperationTarget(panel, slot, member, published.value, panel.instance.state.values.value));
const isDisabled = computed(() => {
  if (props.disabled || declared.value === null || uploading.value || Boolean(unavailableReason.value)) return true;
  if (isStageOnly) return false;
  return targetInfo.value.batch || !isOperationReady(published.value, targetInfo.value, uploading.value);
});
const receiptFileSummary = computed(() => {
  const files = receipt.value?.files ?? [];
  return files.map(item => t("platform.uploadFile", { name: item.name, size: panelUploadSize(item.size, locale.value) })).join(", ");
});

function openPicker() {
  if (fileInput.value) {
    fileInput.value.value = "";
    fileInput.value.click();
  }
}

function onTriggerClick() {
  if (isDisabled.value) return;
  failure.value = null;
  if (hasRulesDialog.value) rulesOpen.value = true;
  else openPicker();
}

function fail(reason: unknown) {
  const error = reason instanceof Error ? reason : new Error(String(reason));
  failure.value = error;
  emit("error", error);
}

function uploadEventMeta(upload: PanelUploadDeclaration, files: readonly PanelUploadReceipt[]) {
  return upload.maxFiles !== undefined
    ? { file: files[0]!, files }
    : { file: files[0]! };
}

/** Reads once with the staged file(s). */
async function read(
  upload: PanelUploadDeclaration,
  input: Record<string, RuntimeJsonValue>,
  files: readonly PanelUploadReceipt[],
  target: PanelOperationCall["target"],
): Promise<void> {
  const response = await panel.instance.readOperation(operationId.value, { target, input });
  if (
    response.kind === "json"
    && response.value !== null
    && typeof response.value === "object"
    && !Array.isArray(response.value)
    && (response.value as { success?: unknown }).success === false
  ) {
    const problem = parsePlatformErrorBody((response.value as { error?: unknown }).error);
    const message = problem?.message ?? problem?.code ?? t("platform.operationUnknown", { message: "" });
    receipt.value = {
      message,
      ok: false,
      files,
      ...(problem ? { code: problem.code, error: problem } : {}),
    };
    emit("error", new Error(message));
    return;
  }
  receipt.value = { message: t("platform.operationDone"), ok: true, files };
  emit("uploaded", response, uploadEventMeta(upload, files));
}

/** Writes once with the staged file(s). */
async function write(
  upload: PanelUploadDeclaration,
  input: Record<string, RuntimeJsonValue>,
  files: readonly PanelUploadReceipt[],
  target: PanelOperationCall["target"],
): Promise<void> {
  const answer = await panel.instance.writeOperation(operationId.value, { call: { target, input } });
  if (answer.decision === "cancel") return;
  const response = answer.response;
  if (response.kind === "not-dispatched") {
    receipt.value = { message: response.message, ok: false, files };
    return;
  }
  const outcome = response.outcome;
  if (outcome?.kind === "success") {
    receipt.value = { message: outcome.message ?? t("platform.operationDone"), ok: true, files };
    emit("uploaded", response, uploadEventMeta(upload, files));
    return;
  }
  const message = outcome === null || outcome.kind === "batch" ? t("platform.operationUnknown", { message: "" })
    : formatOperationOutcome(outcome, t);
  const code = outcome && (outcome.kind === "refusal" || outcome.kind === "failure") ? outcome.code : undefined;
  const error = outcome && (outcome.kind === "refusal" || outcome.kind === "failure") && outcome.error
    ? outcome.error
    : undefined;
  receipt.value = { message, ok: false, files, ...(code ? { code } : {}), ...(error ? { error } : {}) };
  if (outcome?.kind === "refusal") {
    emit("refused", response, uploadEventMeta(upload, files));
  }
}

async function onFileChange(event: Event) {
  const inputEl = event.target as HTMLInputElement;
  const picked = Array.from(inputEl.files ?? []);
  inputEl.value = "";
  rulesOpen.value = false;
  const descriptor = published.value;
  const upload = declared.value;
  if (!picked.length || !descriptor || !upload || isDisabled.value) return;
  const { target } = targetInfo.value;
  failure.value = null;
  receipt.value = null;
  uploading.value = true;
  if (isStageOnly) {
    try {
      const receipts = await stageMemberUploads(panel.instance, slot.slot, upload, picked, t, locale.value);
      receipt.value = { message: t("platform.operationDone"), ok: true, files: receipts };
      emit("staged", receipts);
    } catch (reason) {
      panel.instance.setMemberOutput(slot.slot, PANEL_UPLOAD_RECEIPTS, null);
      fail(reason);
    } finally {
      uploading.value = false;
    }
    return;
  }
  try {
    const boundInput = resolveBoundOperationParams(slot, member, operationName);
    const rawProvided = { ...(props.params ?? {}) };
    let rawInput: Record<string, unknown> = isActionValuesEnvelope(descriptor.inputSchema)
      ? wrapActionOperationInput(descriptor.inputSchema, boundInput, rawProvided)
      : { ...rawProvided, ...boundInput };
    rawInput = writePanelUploadInput(rawInput, upload.input, upload.maxFiles !== undefined ? picked : picked[0]!);
    const { input, receipts } = await stageOperationUploads({
      stager: panel.instance,
      operationId: operationId.value,
      descriptor: { uploads: [upload] },
      input: rawInput,
      target,
      locale: locale.value,
      t,
    });
    if (descriptor.effect === "read") {
      await read(upload, input, receipts, target);
    } else {
      await write(upload, input, receipts, target);
    }
  } catch (reason) {
    fail(reason);
  } finally {
    uploading.value = false;
  }
}
</script>

<template>
  <div class="sdk-file-upload">
    <UnavailableTooltip :reason="unavailableReason" :label="triggerLabel">
      <button
        type="button"
        class="sdk-file-upload-btn sdk-file-upload-trigger"
        :class="{ primary: type === 'primary' }"
        :disabled="isDisabled"
        @click="onTriggerClick"
      >
        {{ uploading ? t("platform.uploadUploading") : triggerLabel }}
      </button>
    </UnavailableTooltip>
    <input
      ref="fileInput"
      type="file"
      class="sdk-file-upload-input"
      :multiple="allowMultiple"
      :accept="extensions"
      @change="onFileChange"
    />
    <div v-if="failureErrorBody" class="sdk-file-upload-error">
      <ErrorDisplay :error="failureErrorBody" :labels="dataStateLabels.error" />
    </div>
    <p v-if="receipt && receipt.ok" role="status" class="sdk-file-upload-done">
      {{ receipt.message }}
      <span class="sdk-file-upload-file">{{ receiptFileSummary }}</span>
    </p>
    <div v-else-if="receipt && receiptErrorBody" class="sdk-file-upload-error">
      <ErrorDisplay :error="receiptErrorBody" :labels="dataStateLabels.error" />
      <span class="sdk-file-upload-file">{{ receiptFileSummary }}</span>
    </div>

    <div v-if="rulesOpen" class="sdk-file-upload-backdrop" @click.self="rulesOpen = false">
      <div role="dialog" aria-modal="true" class="sdk-file-upload-modal">
        <h3 class="sdk-file-upload-modal-title">{{ dialogTitle ? panel.t(dialogTitle) : triggerLabel }}</h3>
        <p v-if="intro" class="sdk-file-upload-intro">{{ panel.t(intro) }}</p>
        <ul v-if="rules?.length" class="sdk-file-upload-rules">
          <li v-for="(rule, index) in rules" :key="index">{{ panel.t(rule) }}</li>
        </ul>
        <div class="sdk-file-upload-modal-actions">
          <button type="button" class="sdk-file-upload-btn" @click="rulesOpen = false">
            {{ t("platform.uploadCancel") }}
          </button>
          <button type="button" class="sdk-file-upload-btn primary sdk-file-upload-choose" @click="openPicker">
            {{ chooseLabel ? panel.t(chooseLabel) : t("platform.uploadChooseFile") }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.sdk-file-upload {
  align-self: flex-start;
  display: inline-flex;
  flex-direction: column;
  gap: 6px;
}
.sdk-file-upload-input {
  display: none;
}
.sdk-file-upload-btn {
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color);
  border-radius: 4px;
  color: var(--el-text-color-primary);
  cursor: pointer;
  font-size: var(--el-font-size-small, 12px);
  min-height: 30px;
  padding: 4px 12px;
}
.sdk-file-upload-btn.primary {
  background: var(--el-color-primary);
  border-color: var(--el-color-primary);
  color: var(--el-color-white, #fff);
}
.sdk-file-upload-btn:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}
.sdk-file-upload-done {
  color: var(--el-text-color-regular);
  font-size: var(--el-font-size-small, 12px);
  margin: 0;
}
.sdk-file-upload-file {
  color: var(--el-text-color-secondary);
  margin-inline-start: 6px;
}
.sdk-file-upload-error {
  color: var(--el-color-danger);
  font-size: var(--el-font-size-small, 12px);
  margin: 0;
}
.sdk-file-upload-backdrop {
  align-items: center;
  background: rgba(0, 0, 0, 0.35);
  display: flex;
  inset: 0;
  justify-content: center;
  padding: 16px;
  position: fixed;
  z-index: 1000;
}
.sdk-file-upload-modal {
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color);
  border-radius: var(--radius-md, 8px);
  max-width: var(--dialog-min-width, 560px);
  padding: 16px 20px;
  width: 100%;
}
.sdk-file-upload-modal-title {
  font-size: var(--text-base, 15px);
  margin: 0 0 8px;
}
.sdk-file-upload-intro {
  color: var(--el-text-color-primary);
  font-size: var(--text-sm, 13px);
  margin: 0 0 8px;
}
.sdk-file-upload-rules {
  color: var(--el-text-color-regular);
  display: grid;
  font-size: var(--text-sm, 13px);
  gap: 4px;
  margin: 0 0 14px;
  padding-left: 1.2em;
}
.sdk-file-upload-modal-actions {
  display: flex;
  gap: 8px;
  justify-content: flex-end;
}
</style>

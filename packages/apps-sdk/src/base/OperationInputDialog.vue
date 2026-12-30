<script setup lang="ts">
import { computed, inject, reactive, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { ElButton } from "element-plus/es/components/button/index";
import { ElDatePicker } from "element-plus/es/components/date-picker/index";
import { ElDialog } from "element-plus/es/components/dialog/index";
import { ElForm } from "element-plus/es/components/form/index";
import { ElInput } from "element-plus/es/components/input/index";
import { ElOption, ElSelect } from "element-plus/es/components/select/index";
import { ElSwitch } from "element-plus/es/components/switch/index";
import { SdkFormItem } from "../ui/SdkFormItem";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import { panelUploadExtensions, panelUploadSize } from "@ontomato/contracts/panel-upload";
import { panelContextKey } from "@ontomato/panel-runtime/core/context";
import { isBrowserFile, validatePickedFile, validateTotalUploadSize } from "@ontomato/panel-runtime/core/operation-uploads";
import {
  buildOperationInput,
  initialOperationInputDraft,
  type OperationInputField,
  type OperationInputValidationIssue,
} from "@ontomato/panel-runtime/core/operation-input-schema";

/**
 * Built-in parameter dialog opened by `OperationButton` when the owner's operation descriptor declares
 * editable `inputSchema.properties`. Renders optional owner-declared purpose text, typed controls for
 * each parameter, and default-collapsed disclosure sections for fields marked `x-collapsible`.
 */
const props = withDefaults(
  defineProps<{
    modelValue: boolean;
    title?: string;
    /** Optional localized purpose description declared on the root `inputSchema.description`. */
    description?: string;
    fields: readonly OperationInputField[];
    /** Optional initial field values keyed by parameter name, overriding schema defaults when opened. */
    initialValues?: Readonly<Record<string, unknown>>;
    /** Field-level errors returned by the owner after submission, keyed by parameter name. */
    serverErrors?: Readonly<Record<string, string>>;
    /** Optional total byte limit across all file inputs in one submission. */
    uploadMaxTotalBytes?: number;
    busy?: boolean;
  }>(),
  {
    title: "",
    description: "",
    initialValues: undefined,
    serverErrors: undefined,
    uploadMaxTotalBytes: undefined,
    busy: false,
  },
);

const emit = defineEmits<{
  "update:modelValue": [open: boolean];
  confirm: [input: Record<string, unknown>];
}>();

const { t, locale } = useI18n();
const panel = inject(panelContextKey, null);
const draft = reactive<Record<string, unknown>>({});
const fieldErrors = reactive<Record<string, string>>({});
const fileValidationErrors = reactive<Record<string, string>>({});
const expandedCollapsible = reactive<Record<string, boolean>>({});
const fileInputElements = new Map<string, HTMLInputElement>();

const dialogTitle = computed(() => props.title.trim() || t("platform.operationInputTitle"));
const introDescription = computed(() => props.description.trim());
const primaryFields = computed(() => props.fields.filter((field) => !field.collapsible));
const collapsibleFields = computed(() => props.fields.filter((field) => field.collapsible));

function toggleCollapsible(name: string) {
  expandedCollapsible[name] = !expandedCollapsible[name];
}

function isTextareaKind(kind: OperationInputField["kind"]): boolean {
  return kind === "textarea" || kind === "string-array" || kind === "number-array" || kind === "json-object" || kind === "json-array";
}

function isMonospaceKind(kind: OperationInputField["kind"]): boolean {
  return kind === "json-object" || kind === "json-array";
}

function setFileInputRef(name: string, el: unknown) {
  if (el instanceof HTMLInputElement) {
    fileInputElements.set(name, el);
  } else {
    fileInputElements.delete(name);
  }
}

function openFilePicker(name: string) {
  const inputEl = fileInputElements.get(name);
  if (!inputEl) return;
  inputEl.value = "";
  inputEl.click();
}

function selectedFile(name: string): File | null {
  const raw = draft[name];
  return isBrowserFile(raw) ? raw : null;
}

function fileAccept(field: OperationInputField): string | undefined {
  return field.upload ? panelUploadExtensions(field.upload).join(",") || undefined : undefined;
}

function fileConstraintHint(field: OperationInputField): string {
  if (!field.upload) return "";
  const extensions = panelUploadExtensions(field.upload);
  const hints = extensions.length > 0 ? [extensions.join(", ")] : [];
  if (field.upload.maxBytes !== undefined) hints.push(`<= ${panelUploadSize(field.upload.maxBytes, locale.value)}`);
  return hints.join(" · ");
}

function checkTotalUploadLimit(changedFieldName?: string): string | null {
  const pickedFiles: Array<{ readonly name: string; readonly size: number }> = [];
  for (const field of props.fields) {
    if (field.kind !== "file") continue;
    const raw = draft[field.name];
    if (isBrowserFile(raw)) pickedFiles.push({ name: field.name, size: raw.size });
  }
  const problem = validateTotalUploadSize(pickedFiles, props.uploadMaxTotalBytes, locale.value, t);
  if (!problem) return null;
  const targetName = changedFieldName ?? pickedFiles.at(-1)?.name;
  if (targetName) fieldErrors[targetName] = problem;
  return problem;
}

function onFileChange(field: OperationInputField, event: Event) {
  const inputEl = event.target as HTMLInputElement;
  const file = inputEl.files?.[0];
  inputEl.value = "";
  if (!file) return;
  if (field.upload) {
    const problem = validatePickedFile(field.upload, file, locale.value, t);
    if (problem) {
      draft[field.name] = null;
      fileValidationErrors[field.name] = problem;
      fieldErrors[field.name] = problem;
      return;
    }
  }
  draft[field.name] = file;
  delete fileValidationErrors[field.name];
  for (const item of props.fields) {
    if (item.kind === "file" && !fileValidationErrors[item.name]) clearError(item.name);
  }
  const totalProblem = checkTotalUploadLimit(field.name);
  if (totalProblem) {
    draft[field.name] = null;
    fileValidationErrors[field.name] = totalProblem;
    fieldErrors[field.name] = totalProblem;
  }
}

function clearPickedFile(field: OperationInputField) {
  draft[field.name] = null;
  delete fileValidationErrors[field.name];
  for (const item of props.fields) {
    if (item.kind === "file" && !fileValidationErrors[item.name]) clearError(item.name);
  }
  checkTotalUploadLimit();
}

function resetForm() {
  for (const key of Object.keys(draft)) delete draft[key];
  for (const key of Object.keys(fieldErrors)) delete fieldErrors[key];
  for (const key of Object.keys(fileValidationErrors)) delete fileValidationErrors[key];
  for (const key of Object.keys(expandedCollapsible)) delete expandedCollapsible[key];
  Object.assign(draft, initialOperationInputDraft(props.fields, props.initialValues));
}

watch(
  () => props.modelValue,
  () => {
    resetForm();
  },
  { immediate: true },
);

const submittedAttempt = ref(false);

watch(
  () => props.serverErrors,
  (next) => {
    if (!props.modelValue || !next) return;
    submittedAttempt.value = true;
    for (const [name, message] of Object.entries(next)) {
      if (message) {
        fieldErrors[name] = message;
        if (collapsibleFields.value.some((field) => field.name === name)) {
          expandedCollapsible[name] = true;
        }
      }
    }
  },
  { deep: true },
);

watch(
  () => props.modelValue,
  (open) => {
    if (open) submittedAttempt.value = false;
  },
);

function clearError(name: string) {
  if (Object.hasOwn(fieldErrors, name)) delete fieldErrors[name];
}

function close() {
  if (props.busy) return;
  emit("update:modelValue", false);
}

function issueMessage(issue: OperationInputValidationIssue): string {
  const params = { field: issue.field.label };
  switch (issue.kind) {
    case "required":
      return t("platform.operationInputRequired", params);
    case "integer":
      return t("platform.operationInputInteger", params);
    case "number":
      return t("platform.operationInputNumber", params);
    case "number-array":
      return t("platform.operationInputNumberArray", params);
    case "json-object":
      return t("platform.operationInputJsonObject", params);
    case "json-array":
      return t("platform.operationInputJsonArray", params);
  }
}

function submit() {
  submittedAttempt.value = true;
  for (const key of Object.keys(fieldErrors)) delete fieldErrors[key];
  const activeFileErrors = Object.entries(fileValidationErrors);
  if (activeFileErrors.length > 0) {
    for (const [name, message] of activeFileErrors) fieldErrors[name] = message;
    return;
  }
  if (checkTotalUploadLimit()) return;
  const built = buildOperationInput(props.fields, draft);
  if (!built.ok) {
    for (const issue of built.issues) {
      fieldErrors[issue.field.name] = issueMessage(issue);
      if (issue.field.collapsible) expandedCollapsible[issue.field.name] = true;
    }
    return;
  }
  emit("confirm", built.value);
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    :title="dialogTitle"
    width="520px"
    :append-to="panel?.overlayRoot ?? 'body'"
    :append-to-body="!panel?.overlayRoot"
    :close-on-press-escape="panel?.overlayShown?.value ?? true"
    destroy-on-close
    class="sdk-operation-input-dialog"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <p v-if="introDescription" class="sdk-operation-input-intro">{{ introDescription }}</p>
    <el-form label-position="top" @submit.prevent="submit">
      <SdkFormItem
        v-for="field in primaryFields"
        :key="field.name"
        :label="field.label"
        :required="field.required"
        :error="fieldErrors[field.name]"
        :submitted="submittedAttempt"
        :data-input-field="field.name"
      >
        <div v-if="field.kind === 'file'" class="sdk-operation-input-file">
          <input
            :ref="(el) => setFileInputRef(field.name, el)"
            type="file"
            class="sdk-operation-input-file-native"
            :data-file-input="field.name"
            :accept="fileAccept(field)"
            @change="onFileChange(field, $event)"
          />
          <div class="sdk-operation-input-file-row">
            <el-button size="small" :disabled="busy" @click="openFilePicker(field.name)">
              {{ t("platform.uploadChooseFile") }}
            </el-button>
            <template v-if="selectedFile(field.name)">
              <span class="sdk-operation-input-file-selected">
                {{ t("platform.uploadFile", {
                  name: selectedFile(field.name)!.name,
                  size: panelUploadSize(selectedFile(field.name)!.size, locale),
                }) }}
              </span>
              <el-button
                link
                size="small"
                :disabled="busy"
                class="sdk-operation-input-file-clear"
                @click="clearPickedFile(field)"
              >
                {{ t("platform.uploadCancel") }}
              </el-button>
            </template>
            <span v-else-if="fileConstraintHint(field)" class="sdk-operation-input-file-hint">
              {{ fileConstraintHint(field) }}
            </span>
          </div>
        </div>
        <el-select
          v-else-if="field.kind === 'select'"
          :model-value="(draft[field.name] as RuntimeJsonValue | undefined)"
          :clearable="!field.required"
          class="sdk-operation-input-full"
          @update:model-value="(value) => { draft[field.name] = value; clearError(field.name); }"
        >
          <el-option
            v-for="option in field.options"
            :key="JSON.stringify(option.value)"
            :label="option.label"
            :value="(option.value as NonNullable<RuntimeJsonValue>)"
          />
        </el-select>
        <el-switch
          v-else-if="field.kind === 'boolean'"
          :model-value="Boolean(draft[field.name])"
          @update:model-value="(value) => { draft[field.name] = Boolean(value); clearError(field.name); }"
        ></el-switch>
        <el-date-picker
          v-else-if="field.kind === 'datetime'"
          type="datetime"
          value-format="YYYY-MM-DDTHH:mm:ssZ"
          :placeholder="field.placeholder"
          :model-value="(draft[field.name] as string | undefined) || ''"
          class="sdk-operation-input-full"
          @update:model-value="(value: string | null) => { draft[field.name] = value ?? ''; clearError(field.name); }"
        ></el-date-picker>
        <el-input
          v-else-if="field.kind === 'number' || field.kind === 'integer'"
          type="number"
          :step="field.kind === 'integer' ? '1' : 'any'"
          :min="field.min"
          :max="field.max"
          :placeholder="field.placeholder"
          :model-value="String(draft[field.name] ?? '')"
          @update:model-value="(value) => { draft[field.name] = value; clearError(field.name); }"
        ></el-input>
        <el-input
          v-else-if="isTextareaKind(field.kind)"
          type="textarea"
          :rows="isMonospaceKind(field.kind) ? 4 : 3"
          :placeholder="field.placeholder"
          :class="{ 'sdk-operation-input-mono': isMonospaceKind(field.kind) }"
          :model-value="String(draft[field.name] ?? '')"
          @update:model-value="(value) => { draft[field.name] = value; clearError(field.name); }"
        ></el-input>
        <el-input
          v-else
          :type="field.kind === 'password' ? 'password' : 'text'"
          :show-password="field.kind === 'password'"
          :placeholder="field.placeholder"
          :model-value="String(draft[field.name] ?? '')"
          @update:model-value="(value) => { draft[field.name] = value; clearError(field.name); }"
        ></el-input>
        <p v-if="field.description" class="sdk-operation-input-help">{{ field.description }}</p>
      </SdkFormItem>

      <div
        v-for="field in collapsibleFields"
        :key="field.name"
        class="sdk-operation-input-collapsible"
        :data-collapsible-field="field.name"
      >
        <button
          type="button"
          class="sdk-operation-input-collapsible-toggle"
          :aria-expanded="Boolean(expandedCollapsible[field.name])"
          @click="toggleCollapsible(field.name)"
        >
          <svg
            class="sdk-operation-input-collapsible-chevron"
            :class="{ 'is-open': expandedCollapsible[field.name] }"
            width="14"
            height="14"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
            aria-hidden="true"
          >
            <polyline points="9 18 15 12 9 6"></polyline>
          </svg>
          <span>{{ field.label }}</span>
        </button>
        <div v-if="expandedCollapsible[field.name]" class="sdk-operation-input-collapsible-body">
          <SdkFormItem
            :required="field.required"
            :error="fieldErrors[field.name]"
            :submitted="submittedAttempt"
            :data-input-field="field.name"
          >
            <el-input
              v-if="isTextareaKind(field.kind)"
              type="textarea"
              :rows="4"
              :placeholder="field.placeholder"
              :class="{ 'sdk-operation-input-mono': isMonospaceKind(field.kind) }"
              :model-value="String(draft[field.name] ?? '')"
              @update:model-value="(value) => { draft[field.name] = value; clearError(field.name); }"
            ></el-input>
            <el-input
              v-else
              :type="field.kind === 'password' ? 'password' : 'text'"
              :placeholder="field.placeholder"
              :model-value="String(draft[field.name] ?? '')"
              @update:model-value="(value) => { draft[field.name] = value; clearError(field.name); }"
            ></el-input>
            <p v-if="field.description" class="sdk-operation-input-help">{{ field.description }}</p>
          </SdkFormItem>
        </div>
      </div>
    </el-form>
    <template #footer>
      <div class="sdk-operation-input-footer">
        <el-button :disabled="busy" @click="close">{{ t("platform.cancel") }}</el-button>
        <el-button type="primary" :loading="busy" @click="submit">{{ t("platform.confirm") }}</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.sdk-operation-input-intro {
  margin: 0 0 var(--spacing-md, 16px);
  color: var(--el-text-color-regular);
  font-size: var(--text-sm, 14px);
  line-height: 1.55;
}
.sdk-operation-input-full {
  width: 100%;
}
.sdk-operation-input-mono :deep(textarea) {
  font-family: var(--font-mono);
  font-size: var(--text-xs, 12px);
}
.sdk-operation-input-file {
  width: 100%;
}
.sdk-operation-input-file-native {
  display: none;
}
.sdk-operation-input-file-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--spacing-sm, 8px);
}
.sdk-operation-input-file-selected {
  color: var(--el-text-color-regular);
  font-size: var(--text-xs, 12px);
  word-break: break-all;
}
.sdk-operation-input-file-hint {
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs, 12px);
}
.sdk-operation-input-help {
  margin: var(--spacing-xs, 4px) 0 0;
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs, 12px);
  line-height: 1.45;
}
.sdk-operation-input-collapsible {
  margin-top: var(--spacing-sm, 8px);
  border: 1px solid var(--el-border-color-lighter);
  border-radius: var(--radius-sm, 6px);
  background: var(--el-fill-color-blank);
}
.sdk-operation-input-collapsible-toggle {
  display: flex;
  align-items: center;
  gap: var(--spacing-xs, 6px);
  width: 100%;
  padding: var(--spacing-sm, 8px) var(--spacing-sm, 10px);
  border: none;
  background: transparent;
  color: var(--el-text-color-regular);
  font: inherit;
  font-size: var(--text-sm, 13px);
  font-weight: var(--font-medium, 500);
  text-align: start;
  cursor: pointer;
}
.sdk-operation-input-collapsible-toggle:hover {
  color: var(--el-text-color-primary);
}
.sdk-operation-input-collapsible-chevron {
  flex-shrink: 0;
  transition: transform 0.15s ease;
}
.sdk-operation-input-collapsible-chevron.is-open {
  transform: rotate(90deg);
}
.sdk-operation-input-collapsible-body {
  padding: 0 var(--spacing-sm, 10px) var(--spacing-sm, 10px);
}
.sdk-operation-input-collapsible-body :deep(.el-form-item) {
  margin-bottom: 0;
}
.sdk-operation-input-footer {
  display: flex;
  justify-content: flex-end;
  gap: var(--spacing-sm, 8px);
}
</style>

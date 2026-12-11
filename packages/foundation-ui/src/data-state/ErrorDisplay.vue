<script setup lang="ts">
import { computed, ref } from "vue";
import { ElButton } from "element-plus/es/components/button/index";
import type { PlatformErrorBody } from "@ontomato/contracts/error-body";
import { copyText } from "../clipboard";
import type { ErrorDisplayLabels } from "./types";

const TECHNICAL_TEXT_PATTERNS: readonly RegExp[] = [
  /^\s*[[{][\s\S]*[\]}]\s*$/,
  /^\s*(?:HTTP\s*)?[45]\d{2}\b(?:\s*[:-])/i,
  /\n\s*at\s+\S+\s*\(/,
  /\b(?:TypeError|ReferenceError|SyntaxError|RangeError|AxiosError|FetchError|NullPointerException|IllegalStateException|IllegalArgumentException|ResponseStatusException)\b/,
  /\b(?:ECONNREFUSED|ECONNRESET|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|ERR_INVALID_URL)\b/,
];

function isLikelyTechnicalText(text: string): boolean {
  const trimmed = text.trim();
  return Boolean(trimmed) && TECHNICAL_TEXT_PATTERNS.some((pattern) => pattern.test(trimmed));
}

/**
 * Shared error presentation consuming only the unified `@ontomato/contracts/error-body` format:
 * - Shows `error.message` directly when it is a reader-facing sentence.
 * - Falls back to `labels.genericMessage` plus `code` and `correlationId` when `message` is absent
 *   or contains raw technical payloads (JSON, stack traces, HTTP status prefixes).
 * - Keeps `detail` collapsed by default with a one-click copy action.
 */
const props = defineProps<{
  error: PlatformErrorBody;
  labels?: Partial<ErrorDisplayLabels>;
  retry?: () => void;
  fill?: boolean;
}>();

const detailsOpen = ref(false);
const copied = ref(false);

const resolvedLabels = computed<ErrorDisplayLabels>(() => ({
  genericMessage: props.labels?.genericMessage || "Request failed. Please try again.",
  codeLabel: props.labels?.codeLabel || "Error code",
  correlationIdLabel: props.labels?.correlationIdLabel || "Correlation ID",
  showDetails: props.labels?.showDetails || "Technical details",
  hideDetails: props.labels?.hideDetails || "Hide technical details",
  copyDetails: props.labels?.copyDetails || "Copy details",
  copied: props.labels?.copied || "Copied",
  retry: props.labels?.retry,
}));

const rawMessage = computed(() => props.error.message?.trim() ?? "");
const messageIsTechnical = computed(() => Boolean(rawMessage.value) && isLikelyTechnicalText(rawMessage.value));
const isTier3Fallback = computed(() => !rawMessage.value || messageIsTechnical.value);

const headline = computed(() => (isTier3Fallback.value ? resolvedLabels.value.genericMessage : rawMessage.value));

const technicalDetail = computed(() => {
  const parts: string[] = [];
  if (props.error.detail?.trim()) parts.push(props.error.detail.trim());
  if (messageIsTechnical.value && !parts.includes(rawMessage.value)) parts.push(rawMessage.value);
  return parts.join("\n\n");
});

const showMetadata = computed(() => isTier3Fallback.value || Boolean(props.error.correlationId));

const copyPayload = computed(() => {
  const lines = [`code: ${props.error.code}`];
  if (props.error.correlationId) lines.push(`correlationId: ${props.error.correlationId}`);
  if (technicalDetail.value) lines.push("", technicalDetail.value);
  return lines.join("\n");
});

async function handleCopy() {
  const ok = await copyText(copyPayload.value);
  if (!ok) return;
  copied.value = true;
  setTimeout(() => {
    copied.value = false;
  }, 1500);
}
</script>

<template>
  <div
    class="fui-data-state fui-data-state-error fui-error-display"
    :class="{ 'fui-data-state-fill': fill }"
    data-error-display
    :data-error-code="error.code"
    :data-error-tier="isTier3Fallback ? 'fallback' : 'owner'"
  >
    <div class="fui-error-display-main">
      <p role="alert" class="fui-error-display-headline">{{ headline }}</p>
      <el-button v-if="retry" text type="primary" size="small" @click="retry()">
        {{ resolvedLabels.retry || "Retry" }}
      </el-button>
    </div>

    <div v-if="showMetadata" class="fui-error-display-meta" data-error-meta>
      <span class="fui-error-display-meta-item" data-error-meta-code>
        {{ resolvedLabels.codeLabel }}: <code>{{ error.code }}</code>
      </span>
      <span v-if="error.correlationId" class="fui-error-display-meta-item" data-error-meta-correlation>
        {{ resolvedLabels.correlationIdLabel }}: <code>{{ error.correlationId }}</code>
      </span>
    </div>

    <div v-if="technicalDetail" class="fui-error-display-details">
      <div class="fui-error-display-details-actions">
        <button
          type="button"
          class="fui-error-display-toggle"
          data-error-details-toggle
          :aria-expanded="detailsOpen"
          @click="detailsOpen = !detailsOpen"
        >
          {{ detailsOpen ? resolvedLabels.hideDetails : resolvedLabels.showDetails }}
        </button>
        <button
          v-if="detailsOpen"
          type="button"
          class="fui-error-display-copy"
          data-error-details-copy
          @click="handleCopy"
        >
          {{ copied ? resolvedLabels.copied : resolvedLabels.copyDetails }}
        </button>
      </div>
      <pre v-if="detailsOpen" class="fui-error-display-detail-body" data-error-detail-body>{{ technicalDetail }}</pre>
    </div>
  </div>
</template>

<style scoped>
.fui-error-display {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--spacing-xs, 6px);
  color: var(--el-color-danger);
  font-size: var(--text-sm, 13px);
  margin: 0;
  padding: 12px 0;
  max-width: 100%;
}
.fui-error-display.fui-data-state-fill {
  align-items: center;
  justify-content: center;
  flex: 1 1 auto;
  min-height: 0;
  width: 100%;
  box-sizing: border-box;
  padding: var(--spacing-lg, 16px);
  text-align: center;
}
.fui-error-display-main {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--spacing-sm, 8px);
}
.fui-error-display-headline {
  margin: 0;
  overflow-wrap: anywhere;
}
.fui-error-display-meta {
  display: flex;
  flex-wrap: wrap;
  gap: var(--spacing-sm, 8px);
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs, 12px);
}
.fui-error-display-meta code {
  font-family: var(--font-mono, monospace);
}
.fui-error-display-details {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-xs, 4px);
  max-width: 100%;
  text-align: left;
}
.fui-error-display-details-actions {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm, 8px);
}
.fui-error-display-toggle,
.fui-error-display-copy {
  appearance: none;
  border: none;
  background: transparent;
  padding: 0;
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs, 12px);
  cursor: pointer;
  text-decoration: underline;
}
.fui-error-display-toggle:hover,
.fui-error-display-copy:hover {
  color: var(--el-text-color-primary);
}
.fui-error-display-detail-body {
  margin: 0;
  padding: var(--spacing-sm, 8px);
  border-radius: var(--radius-sm, 4px);
  background: var(--el-fill-color-light, #f5f7fa);
  color: var(--el-text-color-regular);
  font-family: var(--font-mono, monospace);
  font-size: var(--text-xs, 12px);
  line-height: 1.45;
  max-height: 180px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
}
</style>

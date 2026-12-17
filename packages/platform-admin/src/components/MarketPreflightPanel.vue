<script setup lang="ts">
import { computed } from "vue";
import { Loader2 } from "lucide-vue-next";
import type { MarketIssue, MarketPlanStep } from "@ontomato/contracts/market";
import { useI18n } from "vue-i18n";

const props = defineProps<{
  steps: readonly MarketPlanStep[] | null;
  loading?: boolean;
  loadingText?: string;
}>();

const { t } = useI18n();
const issues = computed(() => (props.steps ?? []).flatMap(step => step.issues));
const impacts = computed(() => (props.steps ?? []).flatMap(step => step.impacts));
const resolvedLoadingText = computed(() => props.loadingText || t("superAdmin.market.preflightRunning"));

function stepLabel(step: MarketPlanStep): string {
  return `${step.title} ${step.artifact.version}`;
}

function issueReference(issue: MarketIssue): string {
  if (issue.reference) return issue.reference;
  return issue.entry ? `${issue.entry.className} (${issue.entry.primaryKey})` : "";
}
</script>

<template>
  <div
    v-loading="Boolean(loading && steps)"
    :element-loading-text="resolvedLoadingText"
    class="market-preflight-panel"
  >
    <div
      v-if="loading && !steps"
      class="preflight-loading"
      data-test="preflight-loading"
      role="status"
      aria-live="polite"
    >
      <Loader2 class="preflight-spinner" :size="20" />
      <span>{{ resolvedLoadingText }}</span>
    </div>
    <template v-else-if="steps">
      <section class="preflight-section">
        <h4>{{ t("superAdmin.market.preflightSteps") }}</h4>
        <ol class="preflight-steps">
          <li v-for="(step, index) in steps" :key="`${step.artifact.id}:${step.artifact.version}:${index}`">
            <div class="preflight-step-title">
              <strong>{{ stepLabel(step) }}</strong>
              <el-tag size="small" type="info" effect="plain">{{ step.scope.kind === "deployment" ? t("superAdmin.market.scopeDeployment") : t("superAdmin.market.scopeDomain") }}</el-tag>
            </div>
            <p class="preflight-note mono-value">{{ step.artifact.id }}</p>
            <p v-if="step.description" class="preflight-note">{{ step.description }}</p>
          </li>
        </ol>
      </section>

      <section v-if="issues.length" class="preflight-section">
        <h4>{{ t("superAdmin.market.blockingIssues") }}</h4>
        <el-alert
          v-for="(issue, index) in issues"
          :key="`issue-${index}`"
          class="preflight-alert"
          type="error"
          show-icon
          :closable="false"
        >
          <template #title>{{ issue.message }}</template>
          <p v-if="issueReference(issue)" class="preflight-note">{{ t("superAdmin.market.reference") }}: {{ issueReference(issue) }}</p>
          <p v-if="issue.resolution" class="preflight-note">{{ issue.resolution }}</p>
        </el-alert>
      </section>

      <section v-if="impacts.length" class="preflight-section">
        <h4>{{ t("superAdmin.market.impacts") }}</h4>
        <el-alert
          v-for="(impact, index) in impacts"
          :key="`impact-${index}`"
          class="preflight-alert"
          type="warning"
          show-icon
          :closable="false"
        >
          <template #title>{{ impact.message }}</template>
          <p v-if="issueReference(impact)" class="preflight-note">{{ t("superAdmin.market.reference") }}: {{ issueReference(impact) }}</p>
          <p v-if="impact.resolution" class="preflight-note">{{ impact.resolution }}</p>
        </el-alert>
      </section>
    </template>
  </div>
</template>

<style scoped>
.market-preflight-panel {
  min-height: 48px;
}

.preflight-loading {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 120px;
  margin-top: 12px;
  padding: 16px;
  border: 1px dashed var(--el-border-color);
  border-radius: 8px;
  background: var(--el-fill-color-lighter);
  color: var(--el-text-color-secondary);
  font-size: 13px;
}

.preflight-spinner {
  animation: preflight-spin 1s linear infinite;
  color: var(--el-color-primary);
  flex-shrink: 0;
}

@keyframes preflight-spin {
  from {
    transform: rotate(0deg);
  }

  to {
    transform: rotate(360deg);
  }
}

.preflight-section + .preflight-section {
  margin-top: 14px;
}

.preflight-section h4 {
  margin: 0 0 8px;
  color: var(--el-text-color-primary);
  font-size: 13px;
}

.preflight-steps {
  display: grid;
  gap: 8px;
  margin: 0;
  padding-left: 20px;
}

.preflight-step-title {
  display: flex;
  align-items: center;
  gap: 8px;
}

.preflight-note {
  margin: 4px 0 0;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
}

.preflight-alert + .preflight-alert {
  margin-top: 8px;
}

.preflight-alert :deep(.el-alert__content) {
  min-width: 0;
}
</style>

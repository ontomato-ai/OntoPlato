<script setup lang="ts">
import { computed } from "vue";
import type { MarketIssue, MarketPlanStep } from "@ontomato/contracts/market";
import { useI18n } from "vue-i18n";

const props = defineProps<{
  steps: readonly MarketPlanStep[] | null;
  loading?: boolean;
}>();

const { t } = useI18n();
const issues = computed(() => (props.steps ?? []).flatMap(step => step.issues));
const impacts = computed(() => (props.steps ?? []).flatMap(step => step.impacts));

function stepLabel(step: MarketPlanStep): string {
  return `${step.title} ${step.artifact.version}`;
}

function issueReference(issue: MarketIssue): string {
  if (issue.reference) return issue.reference;
  return issue.entry ? `${issue.entry.className} (${issue.entry.primaryKey})` : "";
}
</script>

<template>
  <div v-loading="loading" class="market-preflight-panel">
    <template v-if="steps">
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

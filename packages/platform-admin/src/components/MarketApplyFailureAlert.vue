<script setup lang="ts">
import type { MarketArtifact, MarketInstallReceipt } from "@ontomato/contracts/market";
import { useI18n } from "vue-i18n";

defineProps<{
  completed: readonly MarketInstallReceipt[];
  failed: MarketArtifact;
  ownerApplied: boolean;
}>();

const { t } = useI18n();
</script>

<template>
  <el-alert class="market-apply-failure" type="error" show-icon :closable="false">
    <template #title>{{ t("superAdmin.market.applyPartialFailureTitle") }}</template>
    <div class="apply-failure-body" data-test="apply-failure-details">
      <p class="apply-failure-line">
        {{ t("superAdmin.market.applyFailedPackage", { id: failed.id, version: failed.version }) }}
      </p>
      <p class="apply-failure-line">
        {{ ownerApplied ? t("superAdmin.market.applyOwnerApplied") : t("superAdmin.market.applyOwnerNotApplied") }}
      </p>
      <div v-if="completed.length" class="apply-failure-completed">
        <strong>{{ t("superAdmin.market.applyCompletedPackages") }}</strong>
        <ul>
          <li v-for="receipt in completed" :key="receipt.installation.instanceId">
            {{ receipt.installation.title || receipt.installation.id }} {{ receipt.installation.version }}
            <span class="mono-value">{{ receipt.installation.id }}</span>
          </li>
        </ul>
      </div>
      <p v-else class="apply-failure-line">{{ t("superAdmin.market.applyNoCompletedPackages") }}</p>
    </div>
  </el-alert>
</template>

<style scoped>
.market-apply-failure :deep(.el-alert__content) {
  min-width: 0;
}

.apply-failure-body {
  display: grid;
  gap: 6px;
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.5;
}

.apply-failure-line {
  margin: 0;
  overflow-wrap: anywhere;
}

.apply-failure-completed {
  display: grid;
  gap: 4px;
}

.apply-failure-completed ul {
  display: grid;
  gap: 4px;
  margin: 0;
  padding-left: 18px;
}

.mono-value {
  display: block;
  font-family: var(--el-font-family-monospace, ui-monospace, SFMono-Regular, Menlo, monospace);
  overflow-wrap: anywhere;
}
</style>

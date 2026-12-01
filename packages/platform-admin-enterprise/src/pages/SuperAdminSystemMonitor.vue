<script setup lang="ts">
import { defineAsyncComponent, onMounted, ref, type Component } from "vue";
import { useI18n } from "vue-i18n";
import { systemMonitorPanel } from "@ontomato/platform-admin";
import { useEnterpriseApi } from "../context";

const SystemMonitorPanel = defineAsyncComponent(systemMonitorPanel as () => Promise<Component>);

const BUILD_STAMP_SUFFIX = /-(?:ci\d+(?:\.\d+)?|\d{14})-g[0-9a-f]+(?:-dirty)?$/i;

const { t } = useI18n();
const adminApi = useEnterpriseApi();

const productVersion = ref("");
const productBuild = ref("");

onMounted(async () => {
  try {
    const health = await adminApi.getHealth();
    const raw = health.build?.version?.trim() ?? "";
    if (!raw) return;
    const base = raw.replace(BUILD_STAMP_SUFFIX, "");
    productVersion.value = base || raw;
    productBuild.value = base && base !== raw ? raw : "";
  } catch {
    // 版本信息读不到时不阻塞系统监控主体展示。
  }
});
</script>

<template>
  <div class="super-admin-system-monitor">
    <div v-if="productVersion" class="product-version-bar">
      <span class="product-version-item">
        {{ t("hotData.productVersionColon") }}{{ productVersion }}
      </span>
      <span v-if="productBuild" class="product-version-item">
        {{ t("hotData.productBuildColon") }}{{ productBuild }}
      </span>
    </div>
    <SystemMonitorPanel />
  </div>
</template>

<style scoped>
.super-admin-system-monitor {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-md);
  min-width: 0;
}

.product-version-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 24px;
  padding: 10px 14px;
  border: 1px solid var(--el-border-color-light);
  border-radius: var(--radius-md);
  background: var(--el-bg-color);
  font-size: var(--text-sm);
  color: var(--el-text-color-regular);
}

.product-version-item {
  font-variant-numeric: tabular-nums;
}
</style>

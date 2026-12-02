<script setup lang="ts">
import { ElMessage, ElTooltip } from "element-plus";
import { Copy } from "lucide-vue-next";
import { useI18n } from "vue-i18n";
import { copyText } from "@ontomato/foundation-ui/clipboard";
import { actionTooltipProps } from "@ontomato/foundation-ui/overlay";

// Admin tables show IDs that on-site deployment copies into server configuration.
const props = defineProps<{ value: string }>();

const { t } = useI18n();

// The ID stays visible when both ways fail, so it can still be copied by hand.
async function copyValue() {
  if (await copyText(props.value)) {
    ElMessage.success(t("common.copiedToClipboard"));
  } else {
    ElMessage.warning(t("hotData.copyFailedManual"));
  }
}
</script>

<template>
  <span class="copyable-id">
    <span class="copyable-id-value">{{ value }}</span>
    <ElTooltip v-bind="actionTooltipProps" :content="t('common.copy')">
    <el-button
      link
      type="primary"
      size="small"
      :icon="Copy"
      :aria-label="t('common.copy')"
      @click="copyValue"
    />
    </ElTooltip>
  </span>
</template>

<style scoped>
.copyable-id {
  display: inline-flex;
  align-items: center;
  gap: var(--spacing-xs);
}

.copyable-id-value {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--el-text-color-secondary);
  word-break: break-all;
}
.copyable-id .el-button { min-inline-size: 24px; min-block-size: 24px; flex: none; }
</style>

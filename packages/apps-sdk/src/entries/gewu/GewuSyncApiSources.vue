<script setup lang="ts">
import { GewuSyncApiSources as View } from "../../generated/gewu-data-sync.js";

defineOptions({ inheritAttrs: false });
defineProps<{
  /** Slot-local route placement. This is not persisted panel configuration. */
  context?: Record<string, unknown>;
}>();
</script>

<template>
  <View v-if="context" :context="context" />
  <span v-else role="status">请从格物数据同步面板打开。</span>
</template>

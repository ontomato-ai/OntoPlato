<script setup lang="ts">
import { GewuGovernanceChecks as View } from "../../generated/gewu-modeling.js";

defineOptions({ inheritAttrs: false });
defineProps<{
  /** Live placement from the modeling workspace slot, never stored as configuration. */
  context?: Record<string, unknown>;
}>();
</script>

<template>
  <View v-if="context" :context="context">
    <template #versions><slot name="versions" /></template>
  </View>
  <span v-else role="status">请从格物工作台打开此投影。</span>
</template>

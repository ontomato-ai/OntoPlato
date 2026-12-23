<script setup lang="ts">
import {
  GewuReleaseVersions, GewuReleasePublish, GewuReleaseWaiver, GewuVersionDiff,
} from "../../generated/gewu-modeling.js";

defineOptions({ inheritAttrs: false });
defineProps<{
  /** Fixed by the projection. Each placement gets only its own operations. */
  view: "versions" | "publish" | "waiver" | "diff";
  /** Live state of the corresponding workbench slot. */
  context?: Record<string, unknown>;
}>();
</script>

<template>
  <span v-if="!context" role="status">请从格物工作台打开此投影。</span>
  <GewuReleaseVersions v-else-if="view === 'versions'" :context="context" />
  <GewuReleasePublish v-else-if="view === 'publish'" :context="context" />
  <GewuReleaseWaiver v-else-if="view === 'waiver'" :context="context" />
  <GewuVersionDiff v-else-if="view === 'diff'" :context="context" />
  <span v-else role="alert">版本视图配置无效。</span>
</template>

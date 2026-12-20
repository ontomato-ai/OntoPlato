<script setup lang="ts">
import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useI18n } from "vue-i18n";
import { DataState } from "@ontomato/foundation-ui/data-state";
import { PlatformPageHeader } from "@ontomato/platform-shell";
import { platformErrorBodyFromCaught, type PlatformErrorBody } from "@ontomato/contracts/error-body";
import { entryResolutionFailureFor } from "./entry-resolution-failure";
import { useDataStateLabels } from "@ontomato/panel-runtime";

const props = defineProps<{ failure?: { error: unknown; retry: () => void } }>();
const route = useRoute();
const router = useRouter();
const { t } = useI18n();
const labels = useDataStateLabels();
const error = computed<PlatformErrorBody | null>(() => props.failure
  ? platformErrorBodyFromCaught(props.failure.error, "ENTRY_RESOLUTION_FAILED")
  : entryResolutionFailureFor(route.path));

function retry() {
  if (props.failure) {
    props.failure.retry();
  } else {
    void router.replace({ path: route.path, query: route.query, hash: route.hash, force: true });
  }
}
</script>

<template>
  <section v-if="error !== null" class="entry-resolution-failure">
    <PlatformPageHeader :title="t('platform.entryReadFailed')" />
    <div class="entry-resolution-failure-body platform-page-gutter">
      <DataState :result="{ status: 'error', error: error ?? { code: 'ENTRY_RESOLUTION_FAILED' }, retry }" :labels="labels" fill />
    </div>
  </section>
</template>

<style scoped>
.entry-resolution-failure,
.entry-resolution-failure-body {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
}
.entry-resolution-failure {
  height: 100%;
}
</style>

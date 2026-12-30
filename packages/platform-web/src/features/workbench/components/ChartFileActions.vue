<script setup lang="ts">
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { Pin } from "lucide-vue-next";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import { PinToBoardDialog, type PinToBoard } from "../../personal-board";

/**
 * The conversation's chart file: it can be pinned, as it is, to a personal board the reader chooses, and that board opens.
 * The action is offered only where the host can run the registered pin operation.
 */
defineProps<{ artifact: RuntimeArtifact; title: string; caption?: string; pinToBoard?: PinToBoard }>();
const emit = defineEmits<{ openBoard: [panelId: string] }>();
const { t } = useI18n();
const pinning = ref(false);
</script>

<template>
  <template v-if="pinToBoard && artifact.path.endsWith('.chart.json')">
    <button
      type="button"
      class="chart-action"
      :data-tooltip="t('conversationResults.pinToBoard')"
      :aria-label="t('conversationResults.pinToBoard')"
      data-testid="chart-pin-to-board"
      @click="pinning = true"
    >
      <Pin :size="14" />
    </button>
    <PinToBoardDialog
      v-if="pinning"
      v-model="pinning"
      kind="chart"
      :session-id="artifact.sessionId"
      :run-id="artifact.runId"
      :artifact-id="artifact.id"
      :title="title"
      :caption="caption"
      :pin="pinToBoard"
      @pinned="emit('openBoard', $event.panelId)"
    />
  </template>
</template>

<style scoped>
.chart-action {
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  flex-shrink: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--el-text-color-secondary);
  cursor: pointer;
}
.chart-action:hover {
  background: var(--el-fill-color);
  color: var(--el-color-primary);
}
.chart-action:focus-visible {
  outline: 2px solid var(--el-color-primary);
}
</style>

<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { Pin, SlidersHorizontal } from "lucide-vue-next";
import AnalysisScopeDialog from "./AnalysisScopeDialog.vue";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import type { AssistantDatasetSource } from "@ontomato/contracts/assistant-chat";
import { PinToBoardDialog, type PinToBoard } from "../../personal-board";
import { readDatasetSource } from "@ontomato/platform-core/assistant-host";

/**
 * Actions on a dataset file of a conversation: adjusting its scope and pinning it to a personal board. `title` is the
 * dataset's name as the conversation shows it, which the pin dialog repeats. Pinning is offered only where the host can
 * run the registered pin operation.
 */
const props = defineProps<{ artifact: RuntimeArtifact; title: string; pinToBoard?: PinToBoard }>();
const emit = defineEmits<{ openBoard: [panelId: string] }>();
const { t } = useI18n();
const source = ref<AssistantDatasetSource | null>(null);
const adding = ref(false);
const adjusting = ref(false);

onMounted(async () => {
  if (!/\.(csv|json)$/i.test(props.artifact.path) || props.artifact.path.endsWith(".chart.json")) return;
  source.value = await readDatasetSource(props.artifact.sessionId, props.artifact.id).catch(() => null);
});
</script>

<template>
  <template v-if="source">
    <button type="button" class="dataset-action" :data-tooltip="t('assistant.adjustScope')" :aria-label="t('assistant.adjustScope')" @click="adjusting = true">
      <SlidersHorizontal :size="14" />
    </button>
    <AnalysisScopeDialog v-model="adjusting" :artifact="artifact" :title="title" />
    <template v-if="pinToBoard">
      <button
        type="button"
        class="dataset-action"
        :data-tooltip="t('conversationResults.pinToBoard')"
        :aria-label="t('conversationResults.pinToBoard')"
        data-testid="dataset-pin-to-board"
        @click="adding = true"
      >
        <Pin :size="14" />
      </button>
      <PinToBoardDialog
        v-if="adding"
        v-model="adding"
        kind="dataset"
        :session-id="artifact.sessionId"
        :run-id="artifact.runId"
        :artifact-id="artifact.id"
        :title="title"
        :pin="pinToBoard"
        @pinned="emit('openBoard', $event.panelId)"
      />
    </template>
  </template>
</template>

<style scoped>
.dataset-action {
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
.dataset-action:hover {
  background: var(--el-fill-color);
  color: var(--el-color-primary);
}
.dataset-action:focus-visible {
  outline: 2px solid var(--el-color-primary);
}
</style>

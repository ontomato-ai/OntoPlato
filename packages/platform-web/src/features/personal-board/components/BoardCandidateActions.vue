<script setup lang="ts">
import { ref } from "vue";
import { useI18n } from "vue-i18n";
import { LayoutTemplate } from "lucide-vue-next";
import type { RuntimeArtifact } from "@ontomato/contracts/agent-runtime-artifacts";
import type { PersonalBoardSavePanelInput } from "@ontomato/contracts/platform-home";
import type { SavePersonalBoardPanel } from "../api";
import { isBoardCandidatePath, type BoardEditTarget } from "../board-edit";
import BoardCandidateDialog from "./BoardCandidateDialog.vue";

/**
 * A candidate personal board an agent turn wrote: the reader reviews it against the board its conversation was given to
 * edit and confirms the save, or leaves it a draft.
 */
const props = defineProps<{
  artifact: RuntimeArtifact;
  readArtifact: (artifact: RuntimeArtifact) => Promise<Blob>;
  /** The edit target the artifact's own conversation holds for the board a candidate names, or null. */
  resolveTarget: (artifact: RuntimeArtifact, candidate: PersonalBoardSavePanelInput) => Promise<BoardEditTarget | null>;
  save: SavePersonalBoardPanel;
}>();
const emit = defineEmits<{ openBoard: [panelId: string] }>();
const { t } = useI18n();
const reviewing = ref(false);

async function readCandidate() {
  return (await props.readArtifact(props.artifact)).text();
}
function resolveCandidateTarget(candidate: PersonalBoardSavePanelInput) {
  return props.resolveTarget(props.artifact, candidate);
}
</script>

<template>
  <template v-if="isBoardCandidatePath(artifact.path)">
    <button
      type="button"
      class="board-action"
      :data-tooltip="t('personalBoard.edit.review')"
      :aria-label="t('personalBoard.edit.review')"
      data-testid="board-candidate-review"
      @click="reviewing = true"
    >
      <LayoutTemplate :size="14" />
      <span>{{ t("personalBoard.edit.review") }}</span>
    </button>
    <BoardCandidateDialog v-if="reviewing" v-model="reviewing" :read-candidate="readCandidate" :resolve-target="resolveCandidateTarget" :save="save" @saved="emit('openBoard', $event)" />
  </template>
</template>

<style scoped>
.board-action {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 8px;
  flex-shrink: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--el-color-primary);
  font: inherit;
  font-size: var(--text-xs, 12px);
  cursor: pointer;
}
.board-action:hover {
  background: var(--el-fill-color);
}
.board-action:focus-visible {
  outline: 2px solid var(--el-color-primary);
}
</style>

<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { PersonalBoardSavePanelInput } from "@ontomato/contracts/platform-home";
import type { PersonalBoardSource } from "../api";
import { boardCandidatePreview, type BoardChange } from "../board-edit";

/**
 * A still preview of a candidate board: its grid groups and cards as they would be laid out, each card naming what it
 * shows and whether the candidate adds or changes it. Nothing of the candidate runs here — no page script, no member
 * read, no personal metric — so a draft can be looked at safely before it is saved; live data shows once it is saved.
 */
const props = defineProps<{
  candidate: PersonalBoardSavePanelInput;
  current: PersonalBoardSource;
  change: BoardChange;
}>();
const { t } = useI18n();

const preview = computed(() => boardCandidatePreview(props.current, props.candidate, props.change));
const badge = (status: "new" | "changed" | "same") =>
  status === "new" ? t("personalBoard.edit.badgeNew") : status === "changed" ? t("personalBoard.edit.badgeChanged") : "";
</script>

<template>
  <section class="preview" data-testid="board-candidate-preview">
    <h4>{{ t("personalBoard.edit.preview") }}</h4>
    <p class="preview-note">{{ preview.kind === "grid" ? t("personalBoard.edit.previewNote") : t("personalBoard.edit.previewCustom") }}</p>
    <p v-if="!preview.cards.length" class="preview-note" data-testid="board-candidate-preview-empty">{{ t("personalBoard.edit.previewEmpty") }}</p>
    <template v-else-if="preview.kind === 'grid'">
      <div v-for="group in preview.groups" :key="group.id" class="preview-group">
        <h5 v-if="group.title" class="preview-group-title">{{ group.title }}</h5>
        <div class="preview-grid" :style="{ '--preview-columns': preview.columns }">
          <article
            v-for="card in group.cards"
            :key="card.key"
            class="preview-card"
            :class="`is-${card.status}`"
            :style="{ '--card-span': card.colSpan, '--card-rows': card.rowSpan }"
            data-testid="board-candidate-preview-card"
          >
            <header class="preview-card-head">
              <span class="preview-card-title">{{ card.title }}</span>
              <span v-if="card.status !== 'same'" class="preview-card-badge">{{ badge(card.status) }}</span>
            </header>
            <span class="preview-card-type">{{ card.type }}</span>
          </article>
        </div>
      </div>
    </template>
    <div v-else class="preview-grid is-flow">
      <article
        v-for="card in preview.cards"
        :key="card.key"
        class="preview-card"
        :class="`is-${card.status}`"
        data-testid="board-candidate-preview-card"
      >
        <header class="preview-card-head">
          <span class="preview-card-title">{{ card.title }}</span>
          <span v-if="card.status !== 'same'" class="preview-card-badge">{{ badge(card.status) }}</span>
        </header>
        <span class="preview-card-type">{{ card.type }}</span>
      </article>
    </div>
  </section>
</template>

<style scoped>
.preview {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.preview h4 {
  margin: 0;
  font-size: var(--text-sm);
  font-weight: 600;
}
.preview-note {
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs, 12px);
}
.preview-group {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.preview-group-title {
  margin: 0;
  color: var(--el-text-color-regular);
  font-size: var(--text-xs, 12px);
  font-weight: 600;
}
.preview-grid {
  display: grid;
  grid-template-columns: repeat(var(--preview-columns, 12), minmax(0, 1fr));
  grid-auto-rows: 22px;
  gap: 6px;
  padding: 8px;
  border: 1px dashed var(--el-border-color);
  border-radius: 8px;
  background: var(--el-fill-color-lighter);
}
.preview-grid.is-flow {
  grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
  grid-auto-rows: auto;
}
.preview-card {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  padding: 6px 8px;
  border: 1px solid var(--el-border-color-light);
  border-radius: 6px;
  background: var(--el-bg-color);
  grid-column: span var(--card-span, 12);
  grid-row: span var(--card-rows, 2);
  overflow: hidden;
}
.preview-card.is-new {
  border-color: var(--el-color-success-light-5, var(--el-color-success));
}
.preview-card.is-changed {
  border-color: var(--el-color-warning-light-5, var(--el-color-warning));
}
.preview-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  min-width: 0;
}
.preview-card-title {
  min-width: 0;
  overflow: hidden;
  color: var(--el-text-color-primary);
  font-size: var(--text-xs, 12px);
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.preview-card-badge {
  flex-shrink: 0;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--el-fill-color);
  color: var(--el-text-color-regular);
  font-size: 11px;
}
.preview-card.is-new .preview-card-badge {
  color: var(--el-color-success);
}
.preview-card.is-changed .preview-card-badge {
  color: var(--el-color-warning);
}
.preview-card-type {
  color: var(--el-text-color-secondary);
  font-size: 11px;
}
@media (max-width: 520px) {
  .preview-card {
    grid-column: 1 / -1;
  }
}
</style>

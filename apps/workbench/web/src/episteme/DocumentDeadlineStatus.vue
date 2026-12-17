<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import { documentDeadlines, type DatedDocument } from "./document-deadlines";
import { useEpistemeText } from "./text";

const props = defineProps<{ document: DatedDocument; editable?: boolean }>();
const emit = defineEmits<{ edit: [] }>();
const t = useEpistemeText(), { locale } = useI18n();
const deadlines = computed(() => documentDeadlines(props.document));
function date(value?: string | null) {
  const parsed = value ? new Date(value) : undefined;
  return parsed && !Number.isNaN(parsed.getTime()) ? parsed.toLocaleDateString(locale.value) : "—";
}
</script>

<template>
  <div v-if="deadlines.length" class="document-deadlines">
    <span v-for="entry in deadlines" :key="entry.kind" class="deadline-detail" :data-deadline="entry.kind">
      <el-tag size="small" effect="light" :type="entry.kind === 'expiry' ? 'danger' : 'warning'">{{ t(entry.kind === 'expiry' ? 'validityExpired' : 'reviewDateDue') }}</el-tag>
      <time :datetime="entry.date">{{ date(entry.date) }}</time>
    </span>
    <button v-if="editable !== false" type="button" class="deadline-edit" @click.stop="emit('edit')">{{ t('manageDeadline') }}</button>
  </div>
  <span v-else class="deadline-date">{{ date(document.review_at) }}</span>
</template>

<style scoped>
.document-deadlines { display: flex; flex-direction: column; align-items: flex-start; gap: var(--spacing-xs); padding-block: var(--spacing-xs); }
.deadline-detail { display: flex; align-items: center; gap: var(--spacing-sm); flex-wrap: wrap; }
.deadline-detail time, .deadline-date { color: var(--el-text-color-secondary); font-size: var(--text-xs); }
.deadline-edit { padding: 0; border: 0; background: none; color: var(--el-color-primary); font: inherit; font-size: var(--text-xs); cursor: pointer; }
.deadline-edit:hover { text-decoration: underline; }
.deadline-edit:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
</style>

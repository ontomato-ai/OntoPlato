<script setup lang="ts">
import { useEpistemeText } from "./text";
export interface DocumentFieldsValue {
  title: string; document_type: string; owner_id: string; labels: string[];
  effective_from: string; effective_to: string; review_at: string;
}
const model = defineModel<DocumentFieldsValue>({ required: true });
defineProps<{ upload?: boolean }>();
const t = useEpistemeText();
</script>

<template>
  <el-form-item :label="t('title')" :required="!upload">
    <el-input v-model="model.title" :placeholder="upload ? t('fileTitleHint') : t('title')" maxlength="500" />
  </el-form-item>
  <div class="field-grid">
    <el-form-item :label="t('type')" required>
      <el-select v-model="model.document_type" filterable allow-create default-first-option>
        <el-option v-for="kind in (['manual', 'policy', 'report', 'contract', 'other'] as const)" :key="kind" :label="t(kind)" :value="kind" />
      </el-select>
    </el-form-item>
    <el-form-item :label="t('owner')">
      <el-input v-model="model.owner_id" :placeholder="t('me')" />
      <small>{{ t('ownerHint') }}</small>
    </el-form-item>
  </div>
  <el-form-item v-if="upload" :label="t('labels')">
    <el-select v-model="model.labels" multiple filterable allow-create default-first-option :placeholder="t('labelsHint')" />
  </el-form-item>
  <div class="field-grid">
    <el-form-item :label="t('effectiveFrom')"><el-date-picker v-model="model.effective_from" type="datetime" value-format="YYYY-MM-DDTHH:mm:ssZ" :placeholder="t('optional')" /></el-form-item>
    <el-form-item :label="t('effectiveTo')"><el-date-picker v-model="model.effective_to" type="datetime" value-format="YYYY-MM-DDTHH:mm:ssZ" :placeholder="t('optional')" /></el-form-item>
    <el-form-item :label="t('reviewAt')"><el-date-picker v-model="model.review_at" type="datetime" value-format="YYYY-MM-DDTHH:mm:ssZ" :placeholder="t('optional')" /></el-form-item>
  </div>
</template>

<style scoped>
.field-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--manager-module-gap, var(--spacing-lg)); }
.el-select, :deep(.el-date-editor.el-input) { width: 100%; }
small { color: var(--el-text-color-secondary); line-height: 20px; margin-top: 4px; }
@media (max-width: 600px) { .field-grid { grid-template-columns: 1fr; } }
</style>

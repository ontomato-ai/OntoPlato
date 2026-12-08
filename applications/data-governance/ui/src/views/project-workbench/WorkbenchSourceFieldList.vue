<template>
  <div class="inspector-source-field-list">
    <div
      v-for="row in rows"
      :key="row.name"
      class="source-field-row"
    >
      <div class="source-field-main">
        <div class="source-field-title">
          <strong>{{ row.alias || row.name }}</strong>
          <span
            v-if="row.alias && row.alias !== row.name"
            class="source-field-code"
          >
            {{ row.name }}
          </span>
          <i class="source-field-type">{{ row.type || '-' }}</i>
        </div>
        <div class="source-field-meta">
          <span v-if="row.nullable && row.nullable !== '-'">{{ $t('可空 \u007b0\u007d', [row.nullable]) }}</span>
          <span v-if="row.nullRate && row.nullRate !== '-'">{{ $t('空值 \u007b0\u007d', [row.nullRate]) }}</span>
          <span v-if="row.enumSummary && row.enumSummary !== '-'">{{ $t('枚举 \u007b0\u007d', [row.enumSummary]) }}</span>
        </div>
      </div>
      <em
        class="source-field-status"
        :class="{ mapped: row.status === '已映射' }"
      >
        {{ row.status || $t('待处理') }}
      </em>
    </div>
    <p
      v-if="!rows.length"
      class="inspector-note"
    > {{ $t('暂无字段') }} </p>
  </div>
</template>

<script setup>
import { t } from '@/i18n'
defineProps({
  rows: {
    type: Array,
    default: () => [],
  },
})
</script>

<style scoped>
/* 与本体属性列表一致的行式紧凑布局：无卡片边框，仅底部细分隔线 */
.inspector-source-field-list {
  display: block;
  margin-top: 6px;
  border-top: 1px solid #e2e8f0;
}

.source-field-row {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 8px;
  align-items: center;
  padding: 7px 4px;
  border-bottom: 1px solid #e8edf3;
  transition: background-color .14s ease;
}

.source-field-row:hover {
  background: #f8fafc;
}

.source-field-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.source-field-title {
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  overflow: hidden;
}

.source-field-title strong {
  min-width: 0;
  color: #0f172a;
  font-size: 13px;
  font-weight: 600;
  line-height: 18px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-field-code {
  min-width: 0;
  overflow: hidden;
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-field-type {
  flex: none;
  padding: 0 5px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 10px;
  font-style: normal;
  line-height: 17px;
}

.source-field-meta {
  min-width: 0;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 10px;
  color: #94a3b8;
  font-size: 11px;
  line-height: 16px;
}

.source-field-status {
  flex: none;
  padding: 1px 8px;
  border-radius: 999px;
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  font-style: normal;
  line-height: 18px;
  white-space: nowrap;
}

.source-field-status.mapped {
  background: #ecfdf5;
  color: #047857;
}

.inspector-note {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 20px;
}
</style>

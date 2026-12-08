<template>
  <div class="source-quality-summary source-quality-strip">
    <a-tooltip
      v-for="row in rows"
      :key="row.key || row.label"
      :title="row.tooltip || ''"
    >
      <div
        class="source-quality-metric"
        :class="`source-quality-metric--${row.level || 'normal'}`"
      >
        <span class="source-quality-dot" />
        <span class="source-quality-label">{{ row.label }}</span>
        <strong>{{ row.value || '-' }}</strong>
        <em v-if="row.hint">{{ row.hint }}</em>
      </div>
    </a-tooltip>
    <p
      v-if="!rows.length"
      class="inspector-note"
    > {{ $t('暂无质量摘要。点击右上角「立即评估」运行质量评估后，这里会显示空值、重复、格式等摘要。') }} </p>
  </div>
</template>

<script setup>
defineProps({
  rows: {
    type: Array,
    default: () => [],
  },
})
</script>

<style scoped>
.source-quality-summary {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(132px, 1fr));
  gap: 0;
  margin-top: 4px;
  overflow: hidden;
  border-top: 1px solid #eef2f7;
  border-bottom: 1px solid #eef2f7;
}

.source-quality-metric {
  min-width: 0;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  column-gap: 6px;
  align-items: center;
  padding: 8px 10px;
  border-right: 1px solid #eef2f7;
  background: transparent;
}

.source-quality-label,
.source-quality-metric em {
  display: block;
  overflow: hidden;
  color: #64748b;
  font-size: 11px;
  font-style: normal;
  line-height: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-quality-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: #94a3b8;
}

.source-quality-metric strong {
  display: block;
  min-width: 0;
  overflow: hidden;
  grid-column: 2;
  color: #0f172a;
  font-size: 14px;
  font-weight: 700;
  line-height: 20px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.source-quality-metric em {
  grid-column: 2;
}

.source-quality-metric--warning .source-quality-dot {
  background: #f59e0b;
}

.source-quality-metric--danger .source-quality-dot {
  background: #ef4444;
}

.source-quality-metric--good .source-quality-dot {
  background: #22c55e;
}

.inspector-note {
  grid-column: 1 / -1;
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 20px;
}
</style>

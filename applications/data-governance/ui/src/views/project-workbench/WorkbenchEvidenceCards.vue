<template>
  <div class="evidence-card-list">
    <article
      v-for="row in rows"
      :key="row.id || row.source || row.type"
      class="evidence-card"
      :class="{ 'evidence-card--compact': row.compact }"
    >
      <header
        v-if="!row.compact || row.title || row.type"
        class="evidence-card-head"
        :class="{ 'evidence-card-head--status-only': row.compact && !row.title && !row.type }"
      >
        <span>{{ row.title || row.type || $t('依据') }}</span>
        <strong>{{ row.status || $t('待确认') }}</strong>
      </header>
      <div
        v-else-if="row.status"
        class="evidence-card-status-row"
      >
        <strong>{{ row.status }}</strong>
      </div>
      <div class="evidence-card-meta">
        <span>{{ row.source || $t('未知来源') }}</span>
        <em>{{ row.meta || row.time || row.method || $t('已记录来源') }}</em>
      </div>
      <p
        class="evidence-card-summary"
        :class="{ expanded: expandedKeys.has(row.id || row.source || row.type) }"
      >
        {{ row.summary || $t('暂无摘要。') }}
      </p>
      <button
        v-if="hasDetails(row)"
        type="button"
        class="evidence-card-toggle"
        @click="toggle(row)"
      >
        {{ expandedKeys.has(row.id || row.source || row.type) ? $t('收起明细') : $t('展开明细') }}
      </button>
      <dl
        v-if="expandedKeys.has(row.id || row.source || row.type)"
        class="evidence-card-details"
      >
        <div
          v-for="item in row.details"
          :key="item.label"
        >
          <dt>{{ item.label }}</dt>
          <dd>{{ item.value || '-' }}</dd>
        </div>
      </dl>
    </article>
    <p
      v-if="!rows.length"
      class="evidence-card-empty"
    > {{ $t('暂无来源与依据明细。') }} </p>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { t } from '@/i18n'

defineProps({
  rows: {
    type: Array,
    default: () => [],
  },
})

const expandedKeys = ref(new Set())

function resolveKey(row = {}) {
  return row.id || row.source || row.type || 'evidence'
}

function hasDetails(row = {}) {
  return Array.isArray(row.details) && row.details.length > 0
}

function toggle(row = {}) {
  const key = resolveKey(row)
  const next = new Set(expandedKeys.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expandedKeys.value = next
}
</script>

<style scoped>
.evidence-card-list {
  display: grid;
  gap: 8px;
  margin-top: 6px;
}

.evidence-card {
  min-width: 0;
  display: grid;
  gap: 7px;
  padding: 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  box-shadow: 0 8px 20px rgba(15, 23, 42, .04);
}

.evidence-card--compact {
  gap: 6px;
  padding: 9px 10px;
  box-shadow: none;
}

.evidence-card-head,
.evidence-card-meta {
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.evidence-card-head--status-only,
.evidence-card-status-row {
  justify-content: flex-end;
}

.evidence-card-head span {
  min-width: 0;
  overflow: hidden;
  color: #0f172a;
  font-size: 13px;
  font-weight: 700;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.evidence-card-head strong,
.evidence-card-status-row strong {
  flex: 0 0 auto;
  padding: 1px 7px;
  border-radius: 999px;
  background: #eff6ff;
  color: #1d4ed8;
  font-size: 11px;
  font-weight: 700;
  line-height: 18px;
}

.evidence-card-meta span,
.evidence-card-meta em {
  min-width: 0;
  overflow: hidden;
  color: #64748b;
  font-size: 11px;
  line-height: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.evidence-card-meta em {
  flex: 0 0 auto;
  font-style: normal;
}

.evidence-card-summary {
  display: -webkit-box;
  margin: 0;
  overflow: hidden;
  color: #334155;
  font-size: 12px;
  line-height: 1.55;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.evidence-card-summary.expanded {
  display: block;
  overflow: visible;
}

.evidence-card-toggle {
  justify-self: start;
  padding: 0;
  border: 0;
  background: transparent;
  color: #1677ff;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}

.evidence-card-details {
  display: grid;
  gap: 5px;
  margin: 0;
  padding: 8px;
  border-radius: 7px;
  background: #f8fafc;
}

.evidence-card-details div {
  min-width: 0;
  display: grid;
  grid-template-columns: 68px minmax(0, 1fr);
  gap: 6px;
}

.evidence-card-details dt {
  color: #64748b;
  font-size: 11px;
}

.evidence-card-details dd {
  min-width: 0;
  margin: 0;
  overflow-wrap: anywhere;
  color: #0f172a;
  font-size: 11px;
  line-height: 1.45;
}

.evidence-card-empty {
  margin: 6px 0 0;
  padding: 10px;
  border-radius: 8px;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
  text-align: center;
}
</style>

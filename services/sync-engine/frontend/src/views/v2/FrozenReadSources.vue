<template>
  <section v-if="rows.length || isApiSource" class="frozen-read-sources" :class="{ 'is-compact': compact }">
    <strong class="frozen-read-sources__title">{{ compact ? '来源' : '本次冻结读取来源' }}</strong>
    <p v-if="!compact" class="frozen-read-sources__note">以下为本次运行冻结的来源范围，与当前绑定配置分开；当前绑定修改不会改写本次记录。</p>
    <div v-if="rows.length" class="frozen-read-sources__list">
      <article v-for="(row, index) in rows" :key="row.key || index" class="frozen-read-sources__row">
        <span>{{ row.datasourceName || '数据来源名称未记录' }}</span>
        <strong>{{ row.tableLabel || row.tableName || '表业务名未记录' }}</strong>
        <details class="frozen-read-sources__ids">
          <summary>技术标识</summary>
          <div v-if="row.tableName">表名：{{ row.tableName }}</div>
          <div v-if="row.datasourceId">数据来源 ID：{{ row.datasourceId }}</div>
          <div v-if="row.resourceId">资源 ID：{{ row.resourceId }}</div>
          <div v-if="row.bindingId">本次所选绑定 ID：{{ row.bindingId }}</div>
          <div v-if="row.labelOrigin === 'current_catalog_same_source_id'">历史计划未保存名称；展示标签来自同一数据来源 ID 的当前目录，读取范围仍以本次冻结 ID 为准。</div>
        </details>
      </article>
    </div>
    <p v-else class="frozen-read-sources__note">历史记录未保存可识别的来源信息。</p>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { frozenSourceRows } from '@/utils/apiSourcePresentation.js'

const props = defineProps({
  record: { type: Object, default: () => ({}) },
  compact: { type: Boolean, default: false },
})
const rows = computed(() => frozenSourceRows(props.record))
const isApiSource = computed(() => Boolean(props.record?.scope_config?.api_source_sync
  || props.record?.scope_config?.api_source_dispatch_key
  || props.record?.resource_binding_ids?.length
  || props.record?.channel === 'api_source'))
</script>

<style scoped>
.frozen-read-sources {
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
}
.frozen-read-sources__title { color: #334155; font-size: 12px; }
.frozen-read-sources__note { margin: 5px 0 0; color: #64748b; font-size: 11px; line-height: 1.6; }
.frozen-read-sources__list { display: grid; gap: 7px; margin-top: 6px; }
.frozen-read-sources__row { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 8px; min-width: 0; overflow-wrap: anywhere; }
.frozen-read-sources__row > span { color: #64748b; font-size: 11px; }
.frozen-read-sources__row > strong { color: #0f172a; font-size: 12px; }
.frozen-read-sources__ids { flex: 1 1 100%; color: #64748b; font-size: 10.5px; line-height: 1.65; }
.frozen-read-sources__ids summary { width: fit-content; cursor: pointer; color: #475569; }
.is-compact { padding: 6px 8px; }
</style>

<template>
  <section class="sp" :class="{ 'is-open': open }">
    <header class="sp-head">
      <button type="button" class="sp-toggle" @click="emit('toggle')">
        <span class="sp-toggle-icon">{{ open ? '▾' : '▴' }}</span>
        <span>数据样本</span>
      </button>
      <a-select
        class="sp-select"
        size="small"
        show-search
        option-filter-prop="label"
        popup-class-name="sp-select-popup"
        :value="tableKey"
        :options="selectOptions"
        @change="(value) => emit('select-table', value)"
      />
      <span v-if="isCurrent" class="sp-chip is-current">当前建模表</span>
      <button v-else type="button" class="sp-chip is-back" @click="emit('select-table', currentKey)">回到当前表</button>
      <span v-if="emptyReason !== 'schema_only_import'" class="sp-meta">{{ metaText }}</span>
    </header>
    <div v-if="open" class="sp-body">
      <div v-if="loading" class="sp-empty">正在取样本…</div>
      <div v-else-if="emptyReason === 'schema_only_import'" class="sp-empty">
        {{ $t('本次只迁移了表结构，请补充业务行后再预览数据。') }}
      </div>
      <div v-else-if="!columns.length" class="sp-empty">
        这张表的样本取不到（数据来源可能离线）：映射仍可继续，只是看不到取值。
      </div>
      <table v-else class="sp-table">
        <thead>
          <tr>
            <th class="sp-idx">#</th>
            <th
              v-for="column in columns"
              :key="column"
              class="sp-col"
              :class="{ 'is-focus': column === focusField }"
              @click="emit('focus-field', column)"
            >
              <a-tooltip :title="`点击定位到字段 ${column}`">
                <span class="sp-col-name">{{ column }}</span>
              </a-tooltip>
              <span class="sp-col-map" :style="{ color: mapMeta(column).color }">{{ mapMeta(column).label }}</span>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, index) in rows" :key="index">
            <td class="sp-idx">{{ index + 1 }}</td>
            <td
              v-for="column in columns"
              :key="column"
              class="sp-cell"
              :class="{ 'is-focus': column === focusField, 'is-null': isEmpty(row[column]) }"
            >{{ isEmpty(row[column]) ? 'NULL' : row[column] }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  open: { type: Boolean, default: false },
  loading: { type: Boolean, default: false },
  tableKey: { type: String, default: '' },
  currentKey: { type: String, default: '' },
  tableLabel: { type: String, default: '' },
  rowCount: { type: Number, default: 0 },
  columns: { type: Array, default: () => [] },
  rows: { type: Array, default: () => [] },
  emptyReason: { type: String, default: '' },
  tableOptions: { type: Array, default: () => [] },
  focusField: { type: String, default: '' },
  fieldMeta: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['toggle', 'select-table', 'focus-field'])

const options = computed(() => props.tableOptions.map(item => ({ key: item.key, label: `${item.tableName} · ${item.alias || ''}`.trim() })))
/** antd 下拉选项：label 带表中文名，搜"物料"也能命中 */
const selectOptions = computed(() => options.value.map(item => ({ value: item.key, label: item.label })))
const isCurrent = computed(() => props.tableKey === props.currentKey)
const metaText = computed(() => {
  const count = props.rowCount ? `共 ${props.rowCount.toLocaleString('zh-CN')} 行` : '行数未知'
  return props.rows.length ? `样本 ${props.rows.length} 行 / ${count}` : count
})

function isEmpty(value) {
  return value === null || value === undefined || value === ''
}

function mapMeta(column) {
  return props.fieldMeta[column] || { label: '未映射', color: '#b45309' }
}
</script>

<style scoped>
.sp { flex: none; display: flex; flex-direction: column; border-top: 1px solid var(--color-border); background: #fff; }
.sp-head { display: flex; align-items: center; gap: 10px; min-height: 40px; flex-wrap: wrap; padding: 0 14px; }
.sp-toggle { display: inline-flex; align-items: center; gap: 5px; border: 0; background: transparent; color: #0f172a; font-size: 13px; font-weight: 600; cursor: pointer; }
.sp-toggle-icon { color: #94a3b8; font-size: 12px; }
.sp-select { width: 240px; min-width: 0; flex: 0 1 240px; max-width: 260px; margin-left: 4px; }
.sp-select :deep(.ant-select-selector) { border-radius: 6px !important; font-size: 13px; }
.sp-chip { display: inline-flex; align-items: center; height: 22px; padding: 0 7px; border-radius: 5px; font-size: 12px; border: 0; }
.sp-chip.is-current { background: #eef2ff; color: #4338ca; }
.sp-chip.is-back { background: #f1f5f9; color: #475569; cursor: pointer; }
.sp-chip.is-back:hover { background: #e2e8f0; }
.sp-meta { margin-left: auto; color: #64748b; font-size: 12px; }
.sp-body { flex: 1 1 auto; min-height: 0; overflow: auto; border-top: 1px solid #f1f5f9; }
.sp-empty { padding: 18px; color: #94a3b8; font-size: 12px; text-align: center; }
.sp-table { border-collapse: separate; border-spacing: 0; min-width: 100%; font-size: 13px; }
.sp-table thead th { position: sticky; top: 0; z-index: 2; background: #f8fafc; border-bottom: 1px solid var(--color-border); text-align: left; vertical-align: top; padding: 5px 10px; white-space: nowrap; }
.sp-idx { position: sticky; left: 0; z-index: 3; width: 34px; background: #f8fafc; border-right: 1px solid #eef2f7; border-bottom: 1px solid #f1f5f9; color: #94a3b8; text-align: center; font-weight: 400; }
.sp-col { cursor: pointer; }
.sp-col:hover { background: #eef2ff; }
.sp-col.is-focus { background: #e0e7ff; }
.sp-col-name { display: block; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 13px; font-weight: 500; color: #1e293b; }
.sp-col-map { display: block; margin-top: 2px; font-size: 12px; font-weight: 400; }
.sp-cell { padding: 5px 10px; border-bottom: 1px solid #f8fafc; color: #334155; white-space: nowrap; max-width: 260px; overflow: hidden; text-overflow: ellipsis; }
.sp-cell.is-focus { background: #f5f7ff; }
.sp-cell.is-null { color: #cbd5e1; font-style: italic; }
.sp tbody tr:hover td { background: #f8fafc; }
</style>

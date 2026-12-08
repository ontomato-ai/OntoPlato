<template>
  <div :class="wrapClass">
    <table :class="tableClass">
      <thead>
        <tr>
          <th
            v-for="column in resolvedColumns"
            :key="column.key"
            :style="column.width ? { width: column.width } : undefined"
          >
            {{ column.label }}
          </th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="row in rows"
          :key="row.name"
        >
          <td
            v-for="column in resolvedColumns"
            :key="column.key"
          >
            <template v-if="column.key === '_actions'">
              <div class="drawer-row-actions">
                <a-button
                  v-for="action in rowActions"
                  :key="action.key"
                  size="small"
                  :type="action.type || 'link'"
                  @click="$emit('row-action', action, row)"
                >
                  {{ action.label }}
                </a-button>
              </div>
            </template>
            <span
              v-else
              class="drawer-cell-text"
            >
              {{ resolveCell(row, column) }}
            </span>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="resolvedColumns.length"> {{ $t('暂无字段明细') }} </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { defaultDrawerTableColumns } from './workbenchConfig'

const props = defineProps({
  rows: {
    type: Array,
    default: () => [],
  },
  columns: {
    type: Array,
    default: null,
  },
  rowActions: {
    type: Array,
    default: () => [],
  },
  variant: {
    type: String,
    default: 'drawer',
  },
})

defineEmits(['row-action'])

const resolvedColumns = computed(() => props.columns || defaultDrawerTableColumns)
const wrapClass = computed(() => (props.variant === 'inspector' ? 'inspector-table-wrap' : 'drawer-field-table-wrap'))
const tableClass = computed(() => ['drawer-field-table', props.variant === 'inspector' ? 'inspector-field-table' : ''])

function resolveCell(row = {}, column = {}) {
  const value = row?.[column.key]
  return value == null || value === '' ? '-' : String(value)
}
</script>

<style scoped>
.drawer-field-table-wrap {
  max-height: 180px;
  margin-top: 10px;
  overflow: auto;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
}

.drawer-field-table {
  width: 100%;
  min-width: 0;
  table-layout: fixed;
  border-collapse: collapse;
  font-size: 12px;
}

.drawer-field-table th,
.drawer-field-table td {
  padding: 8px 10px;
  border-bottom: 1px solid #edf2f7;
  text-align: left;
  white-space: normal;
  word-break: break-word;
  overflow-wrap: anywhere;
}

.drawer-field-table th {
  position: sticky;
  top: 0;
  z-index: 1;
  background: #f8fafc;
  color: #475569;
  font-weight: 600;
}

.drawer-field-table td {
  color: #334155;
}

.drawer-cell-text {
  display: block;
  min-width: 0;
  line-height: 1.4;
  white-space: normal;
  word-break: break-word;
  overflow-wrap: anywhere;
}

.drawer-row-actions {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px;
}

.inspector-table-wrap {
  max-height: none;
  margin-top: 0;
  overflow: auto;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
}

.inspector-field-table {
  min-width: 620px;
}

.inspector-field-table th,
.inspector-field-table td {
  padding: 6px 8px;
  font-size: 12px;
  line-height: 18px;
}

.inspector-field-table th {
  position: sticky;
  top: 0;
  z-index: 1;
  background: #f8fafc;
  white-space: nowrap;
}
</style>

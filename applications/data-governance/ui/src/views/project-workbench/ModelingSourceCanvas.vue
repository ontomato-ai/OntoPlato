<template>
  <div class="msc">
    <article
      v-for="table in tables"
      :key="table.key"
      class="msc-card"
      :class="{ 'is-active': table.key === selectedTableKey }"
      @click="$emit('select-table', table)"
    >
      <header class="msc-head">
        <div class="msc-title">
          <span class="msc-source">{{ table.datasourceName || '数据来源' }}</span>
          <strong>{{ table.tableName }}</strong>
          <em v-if="table.alias">{{ table.alias }}</em>
        </div>
        <div class="msc-meta">
          <span>{{ table.fieldCount }} 字段</span>
          <b>{{ table.mappedFieldCount }} 已映射</b>
          <i v-if="table.unmappedFieldCount">{{ table.unmappedFieldCount }} 未映射</i>
        </div>
      </header>

      <div class="msc-fields">
        <button
          v-for="field in visibleFields(table)"
          :key="field.key"
          type="button"
          class="msc-field"
          :data-field-key="field.key"
          :class="{ 'is-selected': field.key === selectedFieldKey, 'is-ignored': field.status === 'ignored' }"
          @click.stop="$emit('select-field', { table, field })"
        >
          <span class="msc-field-name">{{ field.name }}</span>
          <em>{{ field.type }}</em>
          <span class="msc-sample">{{ field.sampleValues?.[0] || '—' }}</span>
          <span v-if="field.mappings?.[0]" class="msc-target">
            {{ field.mappings[0].classAlias }}.{{ field.mappings[0].attributeAlias }}
          </span>
          <span v-else class="msc-target is-empty">{{ field.status === 'ignored' ? '已忽略' : '未映射' }}</span>
        </button>
        <button
          v-if="table.fields.length > FIELD_LIMIT"
          type="button"
          class="msc-more"
          @click.stop="toggleFields(table.key)"
        >
          {{ expanded[table.key] ? '收起字段' : `展开其余 ${table.fields.length - FIELD_LIMIT} 个字段` }}
        </button>
      </div>
    </article>
    <div v-if="!tables.length" class="msc-empty">当前范围没有数据表</div>
  </div>
</template>

<script setup>
import { reactive } from 'vue'

const FIELD_LIMIT = 8
const expanded = reactive({})

const props = defineProps({
  tables: { type: Array, default: () => [] },
  selectedTableKey: { type: String, default: '' },
  selectedFieldKey: { type: String, default: '' },
})
defineEmits(['select-table', 'select-field'])

function toggleFields(key) {
  expanded[key] = !expanded[key]
}

function visibleFields(table) {
  const fields = table.fields || []
  if (expanded[table.key] || fields.length <= FIELD_LIMIT) return fields
  const visible = fields.slice(0, FIELD_LIMIT)
  const selected = fields.find(field => field.key === props.selectedFieldKey)
  if (selected && !visible.includes(selected)) visible[FIELD_LIMIT - 1] = selected
  return visible
}
</script>

<style scoped>
.msc { display: flex; flex-direction: column; gap: 10px; padding: 10px; }
.msc-card {
  border: 1px solid #dbe3ee; border-radius: 14px; background: #fff;
  box-shadow: 0 3px 12px rgba(15, 23, 42, .05); overflow: hidden; cursor: pointer;
}
.msc-card.is-active { border-color: #6366f1; box-shadow: 0 0 0 2px rgba(99, 102, 241, .18), 0 8px 22px rgba(79, 70, 229, .12); }
.msc-head { padding: 9px 10px 7px; border-bottom: 1px solid #eef2f7; background: #f8fafc; }
.msc-title { display: flex; align-items: center; gap: 6px; min-width: 0; }
.msc-source { flex: none; padding: 1px 5px; border-radius: 4px; background: #eef2ff; color: #4338ca; font-size: 8px; }
.msc-title strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #0f172a; font-size: 11px; }
.msc-title em { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #94a3b8; font-style: normal; font-size: 8.5px; }
.msc-meta { display: flex; gap: 7px; margin-top: 3px; color: #94a3b8; font-size: 8px; }
.msc-meta b { color: #047857; font-weight: 500; }
.msc-meta i { color: #b45309; font-style: normal; }
.msc-fields { padding: 4px; }
.msc-field {
  display: flex; align-items: center; gap: 5px; width: 100%;
  padding: 3px 5px; border: none; border-radius: 6px; background: transparent;
  color: #334155; font-size: 9px; text-align: left; cursor: pointer;
}
.msc-field:hover { background: #f1f5f9; }
.msc-field.is-selected { background: #dbeafe; color: #1d4ed8; }
.msc-field.is-ignored { opacity: .5; }
.msc-field-name { flex: 0 0 30%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 500; }
.msc-field em { flex: 0 0 18%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #94a3b8; font-style: normal; font-size: 8px; }
.msc-sample { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #64748b; }
.msc-target { flex: 0 0 30%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #047857; font-size: 8px; text-align: right; }
.msc-target.is-empty { color: #b45309; }
.msc-more { width: calc(100% - 8px); margin: 3px 4px 2px; border: none; border-radius: 5px; background: #f8fafc; color: #6366f1; font-size: 8px; padding: 3px 5px; cursor: pointer; }
.msc-more:hover { background: #eef2ff; }.msc-empty { padding: 24px; color: #94a3b8; font-size: 10px; text-align: center; }
</style>



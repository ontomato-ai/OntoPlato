<template>
  <div class="mtree" :class="`mtree--${scope}`">
    <div v-for="(group, groupIndex) in groups" :key="group.key" class="mtree-group" :class="{ 'is-domain-card': scope === 'ontology' }">
      <button
        type="button"
        class="mtree-group-head"
        :style="scope === 'ontology' ? domainTintStyle(groupIndex) : undefined"
        @click="toggle(group.key)"
      >
        <span class="mtree-chevron">{{ expanded[group.key] === false ? '▸' : '▾' }}</span>
        <span v-if="scope === 'ontology'" class="mtree-domain-badge" :style="{ background: domainTint(groupIndex).accent }">域</span>
        <strong>{{ group.name }}</strong>
        <em v-if="scope === 'ontology'" class="mtree-domain-stats">{{ group.count }} 个对象 · {{ group.attributeCount || 0 }} 个属性</em>
        <em v-else class="mtree-group-stats">{{ group.count }} 张表 · {{ group.fieldCount || 0 }} 字段</em>
      </button>
      <div v-if="expanded[group.key] !== false" class="mtree-children">
        <template v-for="table in group.tables" :key="table.key">
          <button
            type="button"
            class="mtree-row is-table"
            :class="{ 'is-selected': isTableSelected(table.key) }"
            @click="onTableClick(table, $event)"
            @contextmenu.prevent.stop="emitContext('table', table, null, $event)"
          >
            <span class="mtree-icon">{{ isTableOpen(table.key) ? '▾' : '▸' }}</span>
            <span v-if="scope === 'ontology'" class="mtree-object-badge">对象</span>
            <span class="mtree-row-main">
              <b>{{ table.name }}</b>
              <em v-if="table.technicalName || table.key" class="mtree-technical">{{ table.technicalName || table.key }}</em>
            </span>
            <em v-if="scope !== 'ontology'" class="mtree-count is-progress">{{ table.mappedCount || 0 }}/{{ table.fieldCount }}</em>
          </button>
          <template v-if="isTableOpen(table.key)">
            <button
              v-for="field in table.fields"
              :key="field.key"
              type="button"
              class="mtree-row is-field"
              :class="{ 'is-selected': isFieldSelected(field.key) }"
              @click="onFieldClick(table, field, $event)"
              @contextmenu.prevent.stop="emitContext('field', table, field, $event)"
            >
              <span class="mtree-icon">{{ field.primary ? 'PK' : '·' }}</span>
              <span class="mtree-row-main">
                <b>{{ field.name }}</b>
                <em v-if="field.technicalName" class="mtree-technical">{{ field.technicalName }}</em>
              </span>
              <i v-if="scope === 'source'" class="mtree-map-dot" :class="{ 'is-mapped': field.mapped }" :title="field.mapped ? '已映射' : '未映射'" />
              <em>{{ field.type }}</em>
            </button>
          </template>
        </template>
      </div>
    </div>
  </div>
</template>

<script setup>
import { reactive } from 'vue'

const props = defineProps({
  groups: { type: Array, default: () => [] },
  selectedTableKey: { type: String, default: '' },
  selectedFieldKey: { type: String, default: '' },
  selectedKeys: { type: Array, default: () => [] },
  multiSelect: { type: Boolean, default: false },
  scope: { type: String, default: 'source' },
})
const emit = defineEmits(['select-table', 'select-field', 'toggle-table', 'toggle-field', 'context-menu'])
const DOMAIN_TINTS = [
  { bg: '#eef4ff', border: '#bfdbfe', accent: '#2563eb' },
  { bg: '#ecfdf5', border: '#a7f3d0', accent: '#0f766e' },
  { bg: '#f5f3ff', border: '#ddd6fe', accent: '#7c3aed' },
  { bg: '#fff7ed', border: '#fed7aa', accent: '#b45309' },
  { bg: '#fff1f2', border: '#fecdd3', accent: '#be123c' },
]
function domainTint(index) {
  return DOMAIN_TINTS[index % DOMAIN_TINTS.length]
}
function domainTintStyle(index) {
  if (props.scope !== 'ontology') return undefined
  const tint = domainTint(index)
  return { background: tint.bg, borderColor: tint.border }
}
const expanded = reactive({})
const openedTables = reactive({})
function toggle(key) {
  expanded[key] = expanded[key] === false ? true : false
}
function isTableOpen(key) {
  if (key in openedTables) return openedTables[key]
  return key === props.selectedTableKey
}
function isTableSelected(key) {
  return key === props.selectedTableKey || props.selectedKeys.includes(key)
}
function isFieldSelected(key) {
  return key === props.selectedFieldKey || props.selectedKeys.includes(key)
}
function onTableClick(table, event) {
  if (props.multiSelect && (event.ctrlKey || event.metaKey || event.shiftKey)) {
    emit('toggle-table', { table, event })
    return
  }
  const next = !isTableOpen(table.key)
  openedTables[table.key] = next
  emit('select-table', table)
}
function onFieldClick(table, field, event) {
  if (props.multiSelect && (event.ctrlKey || event.metaKey || event.shiftKey)) {
    emit('toggle-field', { table, field, event })
    return
  }
  emit('select-field', { table, field, event })
}
function emitContext(kind, table, field, event) {
  emit('context-menu', { scope: props.scope, kind, table, field, event })
}
</script>

<style scoped>
.mtree { padding: 8px 6px 12px; overflow: auto; }
.mtree-group { margin-bottom: 8px; }
.mtree-group-head {
  display: flex; align-items: center; gap: 6px; width: 100%; min-height: 34px;
  border: 1px solid #e2e8f0; border-radius: 8px; background: #fff;
  padding: 5px 8px; color: #0f172a; font-size: 12px; text-align: left; cursor: pointer;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .03);
  transition: border-color .16s ease, background .16s ease;
}
.mtree-group-head:hover { border-color: #cbd5e1; background: #f8fafc; }
.mtree-group-head span { color: #94a3b8; font-size: 10px; }
.mtree-group-head strong { flex: 1 1 auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; }
.mtree-group-head em { color: #64748b; font-style: normal; font-size: 11px; background: #f1f5f9; border-radius: 999px; padding: 1px 6px; }
.mtree-children { padding-top: 3px; }
.mtree-row {
  display: flex; align-items: center; gap: 6px; width: 100%; min-height: 28px;
  border: 0; border-radius: 7px; background: transparent;
  color: #0f172a; font-size: 12px; line-height: 18px; text-align: left; cursor: pointer;
  transition: background .14s ease, box-shadow .14s ease, color .14s ease;
}
.mtree-row.is-table { padding: 4px 7px; font-weight: 500; }
.mtree-row.is-field { padding: 3px 7px 3px 24px; font-size: 11.5px; color: #475569; }
.mtree-row:hover { background: rgba(79, 70, 229, .06); }
.mtree-row.is-selected {
  background: linear-gradient(90deg, rgba(79, 70, 229, .14), rgba(59, 130, 246, .08));
  box-shadow: inset 0 0 0 1px #a5b4fc;
  color: #312e81;
  font-weight: 600;
}
.mtree-row span:nth-child(2) { flex: 1 1 auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mtree-row em { flex: none; max-width: 40%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #94a3b8; font-style: normal; font-size: 10.5px; }
.mtree-icon { flex: none; width: 15px; color: #64748b; font-size: 10px; text-align: center; }
.mtree-row.is-table .mtree-icon { color: #0891b2; font-size: 10px; }
.mtree-row.is-field .mtree-icon { color: #94a3b8; font-size: 8px; }
.mtree-row.is-selected .mtree-icon { color: #4f46e5; }
.mtree--source .mtree-group-head {
  min-height: 38px;
  padding: 7px 9px;
  border: 0;
  border-radius: 8px;
  background: #f8fafc;
  box-shadow: none;
}
.mtree--source .mtree-group-head:hover { background: #f1f5f9; }
.mtree--source .mtree-group-head strong { font-size: 12.5px; font-weight: 650; }
.mtree-group-stats {
  flex: none;
  border: 1px solid #e2e8f0;
  border-radius: 999px;
  background: #fff;
  padding: 1px 7px;
  color: #64748b;
  font-size: 9.5px;
  font-style: normal;
}
.mtree--source .mtree-children { padding: 3px 0 0 8px; }
.mtree--source .mtree-row { min-height: 40px; gap: 7px; }
.mtree--source .mtree-row.is-table { padding: 5px 8px; }
.mtree--source .mtree-row.is-field { min-height: 34px; padding: 4px 8px 4px 28px; }
.mtree--source .mtree-row:hover { background: rgba(37, 99, 235, .055); }
.mtree--source .mtree-row.is-selected {
  background: linear-gradient(90deg, rgba(37, 99, 235, .13), rgba(59, 130, 246, .05));
  box-shadow: inset 0 0 0 1px #93c5fd;
  color: #1d4ed8;
}
.mtree-count.is-progress { color: #64748b; font-size: 9.5px; }
.mtree-map-dot {
  flex: none;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #e2e8f0;
  box-shadow: inset 0 0 0 1px #cbd5e1;
}
.mtree-map-dot.is-mapped { background: #10b981; box-shadow: none; }.mtree--ontology { padding: 8px 8px 14px; }
.mtree--ontology .mtree-group { margin-bottom: 7px; }
.mtree--ontology .mtree-group-head {
  min-height: 40px;
  padding: 6px 9px;
  border: 1px solid #dbe3ee;
  border-radius: 10px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .03);
  color: #1e293b;
  font-size: 12px;
  transition: box-shadow .16s ease, transform .16s ease;
}
.mtree--ontology .mtree-group-head:hover { box-shadow: 0 4px 14px rgba(15, 23, 42, .08); }
.mtree--ontology .mtree-group-head strong { font-weight: 650; font-size: 12.5px; }
.mtree--ontology .mtree-domain-badge {
  flex: none;
  height: 18px;
  padding: 0 6px;
  border-radius: 5px;
  color: #fff;
  font-size: 9.5px;
  line-height: 18px;
  font-weight: 600;
}
.mtree--ontology .mtree-domain-stats {
  flex: none;
  max-width: none;
  background: rgba(255, 255, 255, .62);
  border: 1px solid rgba(148, 163, 184, .22);
  border-radius: 999px;
  padding: 1px 7px;
  color: #64748b;
  font-size: 9.5px;
}
.mtree--ontology .mtree-children { padding: 4px 2px 0 4px; }
.mtree--ontology .mtree-row {
  min-height: 42px;
  gap: 7px;
  padding: 5px 8px;
  border-radius: 8px;
}
.mtree--ontology .mtree-row.is-table { font-weight: 500; }
.mtree--ontology .mtree-row.is-field {
  min-height: 34px;
  padding: 4px 8px 4px 26px;
  font-size: 11.5px;
}
.mtree--ontology .mtree-row:hover { background: rgba(37, 99, 235, .06); }
.mtree--ontology .mtree-row.is-selected {
  background: linear-gradient(90deg, rgba(37, 99, 235, .14), rgba(59, 130, 246, .05));
  box-shadow: inset 0 0 0 1px #93c5fd;
  color: #1d4ed8;
  font-weight: 600;
}
.mtree-chevron { flex: none; width: 12px; color: #94a3b8; font-size: 10px; }
.mtree-row-main {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 1px;
  text-align: left;
}
.mtree-row-main b {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
  color: inherit;
}
.mtree-technical {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #94a3b8;
  font-style: normal;
  font-size: 9.5px;
  line-height: 12px;
}
.mtree-object-badge {
  flex: none;
  height: 16px;
  padding: 0 5px;
  border: 1px solid #bfdbfe;
  border-radius: 4px;
  background: #eff6ff;
  color: #2563eb;
  font-size: 9px;
  line-height: 14px;
}
@media (max-width: 1700px) {
  .mtree--ontology .mtree-domain-stats { display: none; }
}</style>







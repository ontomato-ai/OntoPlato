<template>
  <section class="evidence" aria-label="字段抽取证据">
    <div class="records" aria-label="结果记录">
      <span class="records-label">结果记录</span>
      <button v-for="(item, index) in rows" :key="index" type="button" :aria-pressed="index === selectedRow"
        :class="{ selected: index === selectedRow }" @click="selectRow(index)">
        {{ recordName(item, index) }}
      </button>
    </div>
    <div v-if="entries.length" class="evidence-grid">
      <section class="values">
        <h4>抽取字段</h4>
        <button v-for="[name, value] in entries" :key="name" type="button" :aria-pressed="activeField === name"
          :class="{ selected: activeField === name }" @click="selectedField = name">
          <span class="field-key">{{ name }}</span>
          <span class="field-preview">{{ compactValue(value) }}</span>
          <RightOutlined aria-hidden="true" />
        </button>
      </section>
      <section class="reading" aria-label="所选字段的原文">
        <h4><FileSearchOutlined /> 原文依据 <span v-if="proofs.length">{{ proofs.length }} 条</span></h4>
        <div class="field-value"><span>{{ activeField }}</span><pre>{{ formatValue(row[activeField]) }}</pre></div>
        <article v-for="(proof, index) in proofs" :key="index" class="citation">
          <p>「{{ proof.quote }}」</p>
          <div class="citation-meta">
            <code>{{ proof.table }}.{{ proof.field }}</code>
            <span>记录 {{ formatKey(proof.key) }}</span>
            <span v-if="proof.role">角色 {{ proof.role }}</span>
            <code v-if="proof.source_path || proof.path">{{ proof.source_path || proof.path }}</code>
          </div>
        </article>
        <p v-if="!proofs.length" class="empty-proof">{{ typeof row.__field_evidence === 'string' ? '此记录的引文已脱敏。' : '该字段没有单独的原文引文。' }}</p>
      </section>
    </div>
  </section>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { FileSearchOutlined, RightOutlined } from '@ant-design/icons-vue'

const props = defineProps({ rows: { type: Array, required: true }, keyFields: { type: Array, default: () => [] } })
const selectedRow = ref(0)
const selectedField = ref('')
const row = computed(() => props.rows[selectedRow.value] || {})
const entries = computed(() => Object.entries(row.value).filter(([name]) => !name.startsWith('__') && name !== 'source_lineage_count'))
const activeField = computed(() => {
  if (entries.value.some(([name]) => name === selectedField.value)) return selectedField.value
  return entries.value.find(([name]) => row.value.__field_evidence?.[name]?.some?.(p => p.source_path || p.path))?.[0]
    || entries.value.find(([name]) => Array.isArray(row.value.__field_evidence?.[name]))?.[0] || entries.value[0]?.[0]
})
const proofs = computed(() => {
  const refs = row.value.__field_evidence?.[activeField.value]
  return Array.isArray(refs) ? refs : []
})
function selectRow(index) { selectedRow.value = index }
watch(() => props.rows, () => { selectedRow.value = 0; selectedField.value = '' })

function formatValue(value) {
  if (value === null) return 'null'
  if (value === '') return '""'
  return typeof value === 'object' ? JSON.stringify(value, null, 2) : String(value)
}
function compactValue(value) {
  if (Array.isArray(value) && value.length) return `数组 · ${value.length} 项`
  if (value && typeof value === 'object' && !Array.isArray(value)) return `对象 · ${Object.keys(value).length} 个属性`
  return formatValue(value)
}
function formatKey(key) { return Array.isArray(key) ? key.map(formatValue).join(' / ') : formatValue(key) }
function recordName(item, index) {
  return props.keyFields.filter(key => item[key] != null).map(key => formatValue(item[key])).join(' / ') || `结果 ${index + 1}`
}
</script>
<style scoped>
.records { display:flex; flex-wrap:wrap; align-items:center; gap:6px; margin-bottom:12px }
.records-label { font-size:12px; color:var(--text-secondary); margin-right:4px }
.records button { border:1px solid var(--color-border); border-radius:6px; background:white; padding:4px 9px; max-width:100%; overflow-wrap:anywhere; color:var(--text-secondary); font:inherit; font-size:12px; cursor:pointer }
.records button.selected { color:var(--color-accent); background:var(--color-accent-soft); border-color:var(--color-accent-border) }
.evidence-grid { display:grid; grid-template-columns:minmax(185px, 0.8fr) minmax(0,1.65fr); gap:14px; align-items:start }
.evidence h4 { color:var(--text-primary); font-size:13px; font-weight:600; margin:0 0 10px }
.values, .reading { min-width:0; border:1px solid var(--color-border); border-radius:8px; background:#fff; padding:14px }
.values { padding:14px 8px 8px }
.values h4 { padding-inline:6px }
.values button { position:relative; width:100%; display:grid; text-align:start; padding:8px 24px 8px 9px; gap:3px; background:transparent; border:1px solid transparent; border-radius:6px; cursor:pointer; font:inherit }
.values button:hover, .records button:hover { background:var(--color-neutral-soft) }
.values button.selected { border-color:var(--color-accent-border); background:var(--color-accent-soft) }
.values button .anticon { position:absolute; right:7px; top:50%; transform:translateY(-50%); font-size:10px; color:var(--text-tertiary) }
.values button.selected .anticon, .values button.selected .field-key { color:var(--color-accent) }
.field-key, .field-preview { text-overflow:ellipsis; overflow:hidden; white-space:nowrap }
.field-key { font-size:13px; font-weight:600; color:var(--text-primary) }
.field-preview { color:var(--text-secondary); font-size:12px }
.reading h4 { display:flex; align-items:center; gap:7px }
.reading h4 .anticon { color:var(--color-accent) }
.reading h4 span:last-child:not(.anticon) { font-weight:400; font-size:12px; color:var(--text-secondary); margin-left:auto }
.field-value { border-radius:6px; background:var(--color-background); padding:10px 12px; overflow-wrap:anywhere }
.field-value span { color:var(--text-secondary); font:12px ui-monospace,monospace }
.field-value pre { margin:3px 0 0; max-height:180px; overflow:auto; white-space:pre-wrap; font:inherit; color:var(--text-primary) }
.citation { margin:12px 0 0; padding-top:12px; border-top:1px solid var(--color-border); overflow-wrap:anywhere }
.citation p { margin:0 0 6px; color:var(--text-primary); line-height:1.65 }
.citation-meta { display:flex; flex-wrap:wrap; gap:3px 10px; font-size:12px; color:var(--text-secondary) }
.citation-meta code { font-size:11px }
.empty-proof { margin:12px 0 0; color:var(--text-secondary) }
@media(max-width:650px) { .evidence-grid { grid-template-columns:minmax(0,1fr) } .values { max-height:200px; overflow:auto } }
</style>

<template>
  <section class="mmc-mapping" aria-label="多表多对象字段映射画布">
    <div class="mmc-toolbar">
      <span class="mmc-summary">{{ focusMode === 'object' ? '按对象聚焦' : '按表聚焦' }} · {{ model.tableCards.length }} 表 → {{ model.objectCards.length }} 对象 · {{ model.rules.length }} 条规则</span>
      <span class="mmc-legend"><i></i>直接映射 <i class="is-transform"></i>处理转换</span>
      <button type="button" @click="resetViewport">回到顶部</button>
    </div>
    <div v-if="!model.tableCards.length && !model.objectCards.length" class="mmc-empty">
      选择一张数据表或一个本体对象，查看字段映射。
    </div>
    <div v-else ref="viewportRef" class="mmc-viewport" tabindex="0" aria-label="映射画布，可横向和纵向滚动">
      <div class="mmc-world" :style="worldStyle">
        <div class="mmc-column-label" :style="{ left: `${layout.tableX}px` }">来源数据表 · {{ model.tableCards.length }}</div>
        <div class="mmc-column-label" :style="{ left: `${layout.objectX}px` }">本体对象 · {{ model.objectCards.length }}</div>
        <svg class="mmc-wires" :width="worldWidth" :height="worldHeight" aria-label="字段到属性的映射连线">
          <g v-for="line in model.lines" :key="line.id" :class="{ 'is-selected': line.ruleId === focusRuleId }">
            <path class="mmc-wire" :d="linePath(line)" :stroke="ruleColor(line.ruleId)" :stroke-width="line.ruleId === focusRuleId ? 2.6 : 1.5" :opacity="focusRuleId && line.ruleId !== focusRuleId ? 0.25 : 0.85" />
            <path class="mmc-wire-hit" :d="linePath(line)" role="button" tabindex="0" :aria-label="`查看${ruleLabel(line.ruleId)}规则`" @click.stop="selectRule(line.ruleId)" @keydown.enter.prevent="selectRule(line.ruleId)" @keydown.space.prevent="selectRule(line.ruleId)">
              <title>{{ ruleLabel(line.ruleId) }} · 点击查看规则</title>
            </path>
          </g>
        </svg>

        <section v-for="card in model.tableCards" :key="card.id" class="mmc-card is-table" :class="{ 'is-focused': focusMode === 'table' && focusKey === card.key }" :style="cardStyle(card)" :data-table-key="card.key" @click="emit('focus-table', card.key)">
          <header class="mmc-card-head">
            <button type="button" class="mmc-card-focus" :title="`聚焦数据表 ${card.tableName}`" @click.stop="emit('focus-table', card.key)">
              <span class="mmc-card-icon is-table">表</span>
              <span class="mmc-card-title"><strong>{{ card.tableName }}</strong><em>{{ card.alias || card.tableName }} · {{ card.datasourceName || '数据来源' }}</em></span>
            </button>
            <button type="button" class="mmc-action" title="进入原画布逐字段编辑" @click.stop="emit('edit-table', card.key)">逐字段编辑</button>
          </header>
          <div class="mmc-card-meta"><span>{{ card.rows.length }} 字段</span><span class="is-ok">已映射 {{ mappedCount(card, 'field') }}</span><button type="button" class="mmc-action" @click.stop="emit('open-samples', card.key)">数据样本</button></div>
          <div v-if="!card.rows.length" class="mmc-card-empty">暂无字段</div>
          <button v-for="field in card.rows" :key="field.key" type="button" class="mmc-row is-field" :class="rowClasses(field, 'field')" :style="rowStyle(card, field)" :data-field-key="field.key" :title="rowTitle(field)" @click.stop="emit('select-field', { table: originalTable(card), field: originalField(card, field), event: $event })">
            <span class="mmc-key">{{ field.isPrimaryKey ? 'K' : '' }}</span><span class="mmc-row-name">{{ field.name }}</span><span class="mmc-row-alias">{{ field.alias || field.comment || '' }}</span><span class="mmc-row-type">{{ field.type }}</span>
            <span v-if="canProcess(field)" class="mmc-process" role="button" tabindex="0" title="打开原画布处理节点" @click.stop="processField(card, field, $event)" @keydown.enter.stop.prevent="processField(card, field, $event)" @keydown.space.stop.prevent="processField(card, field, $event)">处理</span>
            <span class="mmc-port is-right" :class="{ 'is-connected': connectedKeys.field.has(field.key) }"></span>
          </button>
        </section>

        <button v-for="node in model.operationNodes" :key="node.id" type="button" class="mmc-operation" :class="{ 'is-selected': node.ruleId === focusRuleId }" :style="{ left: `${node.x}px`, top: `${node.y}px`, width: `${node.width}px`, height: `${node.height}px` }" :data-rule-id="node.ruleId" @click.stop="selectRule(node.ruleId)">
          <span class="mmc-operation-head"><span class="mmc-kind" :style="{ background: ruleColor(node.ruleId) }">{{ kindLabel(node.rule) }}</span><strong>{{ methodLabel(node.rule) }}</strong></span>
          <span class="mmc-operation-note">{{ node.rule.note || node.rule.summary || '点击查看和编辑规则' }}</span>
        </button>

        <section v-for="card in model.objectCards" :key="card.id" class="mmc-card is-object" :class="{ 'is-focused': focusMode === 'object' && focusKey === card.className }" :style="cardStyle(card)" :data-class-name="card.className" @click="emit('focus-object', card.className)">
          <header class="mmc-card-head">
            <button type="button" class="mmc-card-focus" :title="`聚焦本体对象 ${card.alias || card.className}`" @click.stop="emit('focus-object', card.className)">
              <span class="mmc-card-icon is-object" :style="{ background: card.domainColor || '#4f46e5' }">对象</span>
              <span class="mmc-card-title"><strong>{{ card.alias || card.className }}</strong><em>{{ card.className }} · {{ card.domainName || '未分域' }}</em></span>
            </button>
            <button type="button" class="mmc-action" title="进入原画布编辑对象属性" @click.stop="emit('edit-object', card.className)">编辑属性</button>
          </header>
          <div class="mmc-card-meta"><span>{{ card.rows.length }} 属性</span><span class="is-ok">已映射 {{ mappedCount(card, 'attribute') }}</span></div>
          <div v-if="!card.rows.length" class="mmc-card-empty">暂无属性</div>
          <button v-for="attribute in card.rows" :key="attribute.key" type="button" class="mmc-row is-attribute" :class="rowClasses(attribute, 'attribute')" :style="rowStyle(card, attribute)" :data-attr-key="attribute.key" :title="rowTitle(attribute)" @click.stop="emit('select-attribute', { object: originalObject(card), attribute: originalAttribute(card, attribute), event: $event })">
            <span class="mmc-port is-left" :class="{ 'is-connected': connectedKeys.attribute.has(attribute.key) }"></span><span class="mmc-key">{{ attribute.isIdentity || attribute.isPrimaryKey ? 'K' : '' }}</span><span class="mmc-row-name is-attribute">{{ attribute.alias || attribute.name }}</span><span class="mmc-row-alias is-code">{{ attribute.name }}</span><span v-if="attribute.pending" class="mmc-pending">待新建</span><span class="mmc-row-type">{{ attributeTypeOf(attribute) }}</span>
          </button>
        </section>
      </div>
    </div>
    <div class="mmc-footer"><span>点击卡片切换聚焦，点击字段、属性或连线查看详情；从卡片进入逐字段编辑。</span><span v-if="model.danglingEndpoints.length" class="mmc-warning" :title="danglingTitle">{{ model.danglingEndpoints.length }} 个映射端点缺少结构，未绘制连线</span></div>
  </section>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { buildMultiCardMapping } from './multiCardMapping.js'
import { KIND_COLOR, KIND_LABEL, kindOfRule, methodLabel } from './canvasRules.js'
import { attributeTypeOf } from './manualCanvasData.js'

// 只渲染已有映射；所有编辑操作交回宿主，避免复制原画布的草稿和保存状态。
// 行事件携带原始数据及 DOM event，可直接转交 onFieldClick / onAttributeClick。
const props = defineProps({
  tables: { type: Array, default: () => [] },
  classes: { type: Array, default: () => [] },
  rules: { type: Array, default: () => [] },
  focusMode: { type: String, default: 'table', validator: value => ['table', 'object'].includes(value) },
  focusKey: { type: String, default: '' },
  focusFieldKey: { type: String, default: '' },
  focusAttributeKey: { type: String, default: '' },
  focusRuleId: { type: String, default: '' },
})
const emit = defineEmits(['focus-table', 'focus-object', 'select-field', 'select-attribute', 'select-rule', 'process-field', 'edit-table', 'edit-object', 'open-samples'])
const layout = { cardWidth: 320, tableX: 40, objectX: 760, top: 44, headerHeight: 72, rowHeight: 26, cardGap: 32, operationWidth: 150, operationHeight: 48, operationGap: 14 }
const viewportRef = ref(null)
const model = computed(() => buildMultiCardMapping({ tables: props.tables, classes: props.classes, rules: props.rules, focusMode: props.focusMode, focusKey: props.focusKey, layout }))
const worldWidth = computed(() => Math.max(1120, model.value.bounds.x + model.value.bounds.width + 40))
const worldHeight = computed(() => Math.max(300, model.value.bounds.y + model.value.bounds.height + 40))
const worldStyle = computed(() => ({ width: `${worldWidth.value}px`, height: `${worldHeight.value}px` }))
const ruleMap = computed(() => new Map(model.value.rules.map(rule => [rule.id, rule])))
const connectedKeys = computed(() => {
  const field = new Set()
  const attribute = new Set()
  for (const line of model.value.lines) {
    for (const endpoint of [line.source, line.target]) {
      if (endpoint.kind === 'field') field.add(endpoint.key)
      if (endpoint.kind === 'attribute') attribute.add(endpoint.key)
    }
  }
  return { field, attribute }
})
const danglingTitle = computed(() => model.value.danglingEndpoints.map(item => item.key || item.ruleId).join('\n'))
const originalTable = card => props.tables.find(table => table.key === card.key) || card
const originalObject = card => props.classes.find(object => object.className === card.className) || card
const originalField = (card, row) => (originalTable(card).fields || originalTable(card).columns || []).find(field => field.key === row.key || field.name === row.name) || row
const originalAttribute = (card, row) => (originalObject(card).attributes || []).find(attribute => attribute.key === row.key) || row
const cardStyle = card => ({ left: `${card.x}px`, top: `${card.y}px`, width: `${card.width}px`, height: `${card.height}px` })
const rowStyle = (card, row) => ({ top: `${row.y - card.y - layout.rowHeight / 2}px`, height: `${layout.rowHeight}px` })
const mappedCount = (card, kind) => card.rows.filter(row => connectedKeys.value[kind].has(row.key)).length
const rowTitle = row => [row.alias || row.name, row.name, row.type, `行键：${row.key}`].filter(Boolean).join(' · ')
const rowClasses = (row, kind) => ({ 'is-selected': row.key === (kind === 'field' ? props.focusFieldKey : props.focusAttributeKey), 'is-pending': row.pending })
const ruleColor = id => KIND_COLOR[kindOfRule(ruleMap.value.get(id))] || '#a5b4fc'
const ruleLabel = id => methodLabel(ruleMap.value.get(id))
const kindLabel = rule => KIND_LABEL[kindOfRule(rule)] || '转换'
const selectRule = id => { const rule = ruleMap.value.get(id); if (rule) emit('select-rule', rule) }
const canProcess = field => /json|text|char|string|array|object/i.test(field.type || '')
const processField = (card, field, event) => emit('process-field', { table: originalTable(card), field: originalField(card, field), event })
function linePath(line) {
  const { source, target } = line
  const bend = Math.max(28, Math.abs(target.x - source.x) * 0.45)
  return `M ${source.x} ${source.y} C ${source.x + bend} ${source.y}, ${target.x - bend} ${target.y}, ${target.x} ${target.y}`
}
function resetViewport() { viewportRef.value?.scrollTo({ top: 0, left: 0, behavior: 'auto' }) }
watch(() => [props.focusMode, props.focusKey], async () => { await nextTick(); resetViewport() })
defineExpose({ resetViewport })
</script>

<style scoped>
.mmc-mapping { display: flex; flex: 1 1 auto; flex-direction: column; min-width: 0; min-height: 0; height: 100%; color: #475569; font-size: 11px; }
.mmc-mapping * { box-sizing: border-box; }
.mmc-mapping button { font: inherit; cursor: pointer; }
.mmc-mapping button:focus-visible, .mmc-wire-hit:focus-visible { outline: 2px solid #818cf8; outline-offset: 2px; }
.mmc-toolbar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; padding: 8px 12px; background: #fff; border-bottom: 1px solid #e2e8f0; }
.mmc-summary { flex: 1 1 auto; color: #64748b; }
.mmc-toolbar > button { border: 1px solid #e2e8f0; border-radius: 5px; background: white; color: #64748b; padding: 2px 6px; }
.mmc-legend { display: inline-flex; align-items: center; gap: 5px; color: #94a3b8; white-space: nowrap; }
.mmc-legend i { width: 14px; height: 2px; background: #a5b4fc; }
.mmc-legend i.is-transform { background: #0ea5e9; margin-left: 6px; }
.mmc-viewport { position: relative; flex: 1 1 auto; min-height: 160px; overflow: auto; overscroll-behavior: contain; background-color: #f8fafc; background-image: radial-gradient(#dbe3ef 1px, transparent 1px); background-size: 20px 20px; }
.mmc-world { position: relative; min-width: 100%; min-height: 100%; }
.mmc-column-label { position: absolute; top: 16px; color: #94a3b8; font-size: 10.5px; }
.mmc-wires { position: absolute; inset: 0; overflow: visible; pointer-events: none; }
.mmc-wire { fill: none; stroke-linecap: round; }
.mmc-wire-hit { fill: none; stroke: transparent; stroke-width: 12px; pointer-events: stroke; cursor: pointer; }
.mmc-card { position: absolute; background: #fff; border: 1px solid #e3e9f2; border-radius: 9px; box-shadow: 0 1px 2px rgb(15 23 42 / 4%); overflow: visible; }
.mmc-card.is-focused { border-color: #a5b4fc; box-shadow: 0 0 0 2px rgb(99 102 241 / 9%); }
.mmc-card-head { display: flex; align-items: center; gap: 6px; height: 45px; padding: 7px 9px 5px; border-radius: 9px 9px 0 0; }
.mmc-card-focus { display: flex; flex: 1 1 auto; align-items: center; gap: 7px; min-width: 0; text-align: left; padding: 0; border: 0; background: transparent; }
.mmc-card-icon { display: inline-flex; flex: none; align-items: center; justify-content: center; width: 24px; height: 24px; border-radius: 6px; font-size: 9px; }
.mmc-card-icon.is-table { background: #e2e8f0; color: #475569; }
.mmc-card-icon.is-object { color: #fff; }
.mmc-card-title { display: grid; min-width: 0; gap: 1px; }
.mmc-card-title strong { color: #0f172a; font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mmc-card-title em { color: #94a3b8; font-size: 10px; font-style: normal; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mmc-action { flex: none; border: 0; border-radius: 4px; background: transparent; color: #6366f1; padding: 2px 3px; font-size: 10px !important; white-space: nowrap; }
.mmc-action:hover { background: #eef2ff; }
.mmc-card-meta { display: flex; align-items: center; gap: 10px; height: 26px; padding: 0 9px 4px; color: #94a3b8; border-bottom: 1px solid #f1f5f9; font-size: 10px; }
.mmc-card-meta .mmc-action { margin-left: auto; }
.mmc-card-meta .is-ok { color: #059669; }
.mmc-card-empty { padding: 8px 12px; color: #94a3b8; }
.mmc-row { position: absolute; left: 0; display: flex; align-items: center; gap: 5px; width: 100%; padding: 0 10px; border: 0; background: transparent; text-align: left; }
.mmc-row:hover { background: #f8fafc; }
.mmc-row.is-selected { background: #eef2ff; }
.mmc-row.is-pending { background: #fdfaff; }
.mmc-key { flex: none; width: 10px; color: #f59e0b; font-weight: 700; font-size: 9.5px; }
.mmc-row-name { flex: 0 1 auto; min-width: 24px; max-width: 115px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #1e293b; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; }
.mmc-row-name.is-attribute { font-family: inherit; }
.mmc-row-alias { flex: 1 1 0; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #94a3b8; font-size: 10px; }
.mmc-row-alias.is-code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.mmc-row-type { flex: 0 1 auto; max-width: 50px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #94a3b8; font-size: 9px; }
.mmc-port { position: absolute; top: 50%; width: 8px; height: 8px; margin-top: -4px; border: 2px solid #cbd5e1; border-radius: 50%; background: #fff; }
.mmc-port.is-right { right: -4px; }
.mmc-port.is-left { left: -4px; }
.mmc-port.is-connected { border-color: #a5b4fc; background: #eef2ff; }
.mmc-process { flex: none; padding: 0 3px; border-radius: 3px; background: #f0f9ff; color: #0284c7; font-size: 9px; }
.mmc-process:hover { background: #e0f2fe; }
.mmc-pending { flex: none; color: #a21caf; font-size: 9px; }
.mmc-operation { position: absolute; display: flex; flex-direction: column; justify-content: center; gap: 3px; padding: 5px 8px; border: 1px solid #e2e8f0; border-radius: 7px; background: #fff; box-shadow: 0 1px 2px rgb(15 23 42 / 4%); text-align: left; }
.mmc-operation.is-selected { border-color: #818cf8; box-shadow: 0 0 0 2px #e0e7ff; }
.mmc-operation-head { display: flex; align-items: center; gap: 5px; min-width: 0; }
.mmc-kind { flex: none; padding: 1px 4px; border-radius: 3px; color: #fff; font-size: 9px; }
.mmc-operation-head strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #334155; font-size: 10px; font-weight: 500; }
.mmc-operation-note { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #94a3b8; font-size: 9px; }
.mmc-footer { display: flex; flex-wrap: wrap; gap: 4px 12px; padding: 6px 12px; background: #fff; border-top: 1px solid #e2e8f0; color: #94a3b8; font-size: 10px; }
.mmc-warning { color: #b45309; }
.mmc-empty { display: grid; flex: 1 1 auto; min-height: 200px; place-items: center; color: #94a3b8; background: #f8fafc; }
@media (min-width: 1600px) { .mmc-toolbar { padding-block: 10px; } }
</style>

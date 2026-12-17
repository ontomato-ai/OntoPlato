<template>
  <div class="field-advice-block">
    <template v-if="mode === 'treatment'">
      <div class="treatment-summary">
        <span class="treatment-label" :class="`treatment-label--${treatment.type || 'unmapped'}`">
          {{ treatment.label || treatmentLabels[treatment.type] || $t('尚未映射') }}
        </span>
        <span>{{ $t('\u007b0\u007d 项映射 · \u007b1\u007d 条规则', [treatment.mapping_count || 0, treatment.rule_count || 0]) }}</span>
      </div>
      <div v-if="hasTreatmentFlow" class="treatment-flow" :class="`treatment-flow--${flowType}`">
        <div class="flow-sources">
          <div v-for="source in sourceNodes" :key="source.key" class="flow-source">
            <span class="flow-node-kind">{{ $t('来源') }}</span>
            <strong>{{ source.name }}</strong>
            <span v-if="source.context" class="flow-node-context">{{ source.context }}</span>
          </div>
        </div>
        <div class="flow-connector" :class="`flow-connector--${flowType}`">
          <span class="flow-process-marker">
            <BranchesOutlined v-if="flowType === 'split' || flowType === 'merge'" />
            <FunctionOutlined v-else-if="flowType === 'transform'" />
            <ArrowRightOutlined v-else />
          </span>
          <span class="flow-process-label">{{ flowLabel }}</span>
        </div>
        <div class="flow-targets">
          <div v-for="target in targetNodes" :key="target.key" class="flow-target">
            <span class="flow-node-kind">{{ $t('目标') }}</span>
            <strong>{{ target.name }}</strong>
            <span v-if="target.context" class="flow-node-context">{{ target.context }}</span>
          </div>
        </div>
      </div>
      <p v-else class="treatment-empty">{{ treatmentEmptyText }}</p>
    </template>

    <template v-else-if="mode === 'samples'">
      <div v-if="sampleSummary.values?.length" class="sample-list">
        <div v-for="(value, index) in sampleSummary.values" :key="index" class="sample-row">
          <span>{{ index + 1 }}</span>
          <code>{{ value }}</code>
        </div>
      </div>
      <p v-else class="empty-copy">{{ $t('当前字段没有已持久化的典型值样本。') }}</p>
      <div class="scope-note">
        <InfoCircleOutlined />
        <span>{{ sampleSummary.scope?.description || $t('典型值来自接入阶段保存的非全量样本，不代表全量数据分布。') }}</span>
      </div>
    </template>

    <template v-else>
      <div v-if="isLoading" class="advice-loading">
        <a-spin size="small" />
        <div>
          <strong>{{ $t('正在分析字段依据') }}</strong>
          <span>{{ $t('将结合真实映射、规则、质量问题和非全量样本生成建议。') }}</span>
        </div>
      </div>
      <div v-else-if="state.status === 'failed' || state.status === 'unavailable'" class="advice-state">
        <ExclamationCircleOutlined />
        <div>
          <strong>{{ state.status === 'unavailable' ? $t('暂时无法生成建议') : $t('字段建议生成失败') }}</strong>
          <span>{{ state.error_message || state.error || $t('请稍后重新分析。') }}</span>
        </div>
      </div>
      <template v-else-if="advice.summary">
        <div class="advice-conclusion">
          <BulbOutlined />
          <strong>{{ advice.summary }}</strong>
        </div>
        <div v-if="advice.reasons?.length" class="advice-group">
          <h4>{{ $t('判断理由') }}</h4>
          <ol><li v-for="reason in advice.reasons" :key="reason">{{ reason }}</li></ol>
        </div>
        <div v-if="advice.llm_structuring?.output_fields?.length" class="advice-group">
          <h4>{{ $t('建议输出字段') }}</h4>
          <div class="output-table">
            <div v-for="field in advice.llm_structuring.output_fields" :key="field.name">
              <strong>{{ field.display_name }}</strong>
              <code>{{ field.name }}</code>
              <span>{{ field.data_type }}</span>
              <p>{{ field.description }}</p>
            </div>
          </div>
        </div>
        <div v-if="advice.risks?.length" class="advice-group">
          <h4>{{ $t('需要注意') }}</h4>
          <ul><li v-for="risk in advice.risks" :key="risk">{{ risk }}</li></ul>
        </div>
        <div class="next-action"><strong>{{ $t('下一步') }}</strong><span>{{ advice.next_action }}</span></div>
      </template>
      <p v-else class="empty-copy">{{ $t('需要时点击下方按钮生成 AI 处理建议；生成一次后直接复用，字段依据变化后可重新分析。') }}</p>
      <div class="advice-actions">
        <a-tooltip
          v-if="!advice.summary && !isLoading"
          :title="$t('基于当前字段依据生成一份处理建议（按需生成，不会自动分析）')"
        >
          <a-button
            size="small"
            type="primary"
            @click="emit('action', { key: 'generate-field-advice', label: $t('生成 AI 处理建议') })"
          >
            <BulbOutlined /> {{ $t('生成 AI 处理建议') }} </a-button>
        </a-tooltip>
        <a-tooltip v-if="advice.summary" :title="$t('基于当前最新字段依据重新生成建议')">
          <a-button size="small" :loading="isLoading" @click="emit('action', { key: 'reanalyze-field-advice', label: $t('重新分析') })">
            <ReloadOutlined /> {{ $t('重新分析') }} </a-button>
        </a-tooltip>
        <a-tooltip v-if="advice.summary" :title="$t('创建新会话，由 AI 根据当前项目事实采纳并执行这份建议')">
          <a-button
            size="small"
            type="primary"
            :loading="Boolean(state.adopting)"
            :disabled="isLoading"
            @click="emit('action', { key: 'adopt-field-modeling-advice', label: $t('采纳这份建议') })"
          >
            <CheckOutlined /> {{ $t('采纳这份建议') }} </a-button>
        </a-tooltip>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import {
  ArrowRightOutlined,
  BranchesOutlined,
  BulbOutlined,
  CheckOutlined,
  ExclamationCircleOutlined,
  FunctionOutlined,
  InfoCircleOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue'
import { t } from '@/i18n'

const props = defineProps({
  mode: { type: String, default: 'advice' },
  state: { type: Object, default: () => ({}) },
  locator: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['action'])

const treatmentLabels = {
  direct: t('直接映射'),
  transform: t('转换后映射'),
  split: t('拆分到多个属性'),
  merge: t('与其他字段合并'),
  discarded: t('明确不参与建模'),
  unmapped: t('尚未映射'),
  needs_review: t('需要确认'),
}

const treatment = computed(() => props.state.current_treatment || props.state.data?.current_treatment || {})
const sampleSummary = computed(() => props.state.sample_summary || props.state.data?.sample_summary || {})
const advice = computed(() => props.state.advice || props.state.data?.advice || {})
// idle 表示"尚未生成、等待用户主动点击"，不视为加载中
const isLoading = computed(() => Boolean(props.state.loading) || ['loading', 'generating'].includes(props.state.status))

function displayNode(label = '', tableName = '', fieldName = '') {
  const normalizedLabel = String(label || '').trim()
  const table = String(tableName || '').trim()
  const field = String(fieldName || '').trim()
  const parts = normalizedLabel.split('.').map(item => item.trim()).filter(Boolean)
  const name = field || parts.at(-1) || normalizedLabel
  const context = table || (parts.length > 1 ? parts.slice(0, -1).join('.') : '')
  return { name: name || t('未命名字段'), context }
}

const targetNodes = computed(() => (treatment.value.mappings || [])
  .map((mapping, index) => {
    const targetPath = String(mapping?.target_path || '').trim()
    if (!targetPath) return null
    const node = displayNode(targetPath)
    return { ...node, key: `${targetPath}-${index}` }
  })
  .filter(Boolean))

const sourceNodes = computed(() => {
  const nodes = []
  const seen = new Set()
  for (const mapping of treatment.value.mappings || []) {
    for (const source of mapping?.source_fields || []) {
      const node = displayNode(source?.label, source?.table_name, source?.field_name)
      const key = `${source?.datasource_id || ''}:${node.context}:${node.name}`.toLowerCase()
      if (!node.name || seen.has(key)) continue
      seen.add(key)
      nodes.push({ ...node, key })
    }
  }
  if (nodes.length) return nodes
  const node = displayNode('', props.locator?.tableName || props.locator?.table_name, props.locator?.fieldName || props.locator?.field_name)
  return node.name && node.name !== '未命名字段'
    ? [{ ...node, key: `current:${node.context}:${node.name}`.toLowerCase() }]
    : []
})

const flowType = computed(() => {
  const type = String(treatment.value.type || 'direct').toLowerCase()
  return ['split', 'merge', 'transform'].includes(type) ? type : 'direct'
})
const flowLabel = computed(() => {
  if (flowType.value === 'split') {
    const usesLlm = (treatment.value.mappings || []).some(mapping => String(mapping?.mapping_type || '').toLowerCase() === 'llm_structuring')
    return usesLlm ? t('语义拆分') : t('拆分')
  }
  return { merge: t('合并'), transform: t('转换'), direct: t('直连') }[flowType.value]
})
const hasTreatmentFlow = computed(() => sourceNodes.value.length > 0 && targetNodes.value.length > 0)
const treatmentEmptyText = computed(() => ({
  discarded: t('该字段已明确不参与建模。'),
  needs_review: t('当前映射事实存在冲突，需要确认后再执行。'),
  unmapped: t('当前字段尚未形成映射事实。'),
}[treatment.value.type] || t('当前字段还没有可展示的处理路径。')))
</script>

<style scoped>
.field-advice-block { display: flex; flex-direction: column; gap: 10px; margin-top: 8px; color: #334155; font-size: 12px; line-height: 19px; }
.treatment-summary { display: flex; align-items: center; justify-content: space-between; gap: 10px; color: #64748b; }
.treatment-label { display: inline-flex; align-items: center; min-height: 24px; padding: 0 8px; border-radius: 4px; background: #eef2ff; color: #4338ca; font-weight: 600; }
/* 「明确不参与建模（已忽略）」用琥珀色，与「尚未映射（灰）」区分开，
   和左侧树圆点、画布字段行的已忽略配色保持一致（2026-09-17 用户要求）。 */
.treatment-label--discarded { background: #fffbeb; color: #b45309; }
.treatment-label--unmapped { background: #f1f5f9; color: #475569; }
.treatment-label--needs_review { background: #fff7ed; color: #9a3412; }
.treatment-flow { display: grid; grid-template-columns: minmax(0, 1fr) 58px minmax(0, 1.12fr); gap: 8px; align-items: stretch; padding: 8px; border: 1px solid #e2e8f0; border-radius: 6px; background: #f8fafc; }
.flow-sources, .flow-targets { position: relative; display: flex; flex-direction: column; justify-content: center; gap: 6px; min-width: 0; }
.flow-source, .flow-target { position: relative; display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 0 5px; align-items: center; min-width: 0; min-height: 38px; padding: 5px 7px; border: 1px solid #dbe3ec; border-radius: 5px; background: #fff; }
.flow-source strong, .flow-target strong { min-width: 0; color: #172033; font-size: 12px; font-weight: 600; line-height: 17px; overflow-wrap: anywhere; }
.flow-node-kind { grid-row: 1 / span 2; align-self: stretch; display: flex; align-items: center; padding-right: 5px; border-right: 1px solid #e2e8f0; color: #64748b; font-size: 10px; }
.flow-node-context { min-width: 0; color: #7b8798; font-size: 10px; line-height: 14px; overflow-wrap: anywhere; }
.flow-connector { position: relative; display: flex; flex-direction: column; align-items: center; justify-content: center; align-self: stretch; min-height: 42px; color: #4f6b95; }
.flow-connector::before { content: ''; position: absolute; left: 0; right: 0; top: 50%; border-top: 1px solid #94a3b8; }
.flow-connector--split::after, .flow-connector--merge::after { content: ''; position: absolute; top: 12px; bottom: 12px; border-left: 1px solid #94a3b8; }
.flow-connector--split::after { right: 0; }
.flow-connector--merge::after { left: 0; }
.flow-process-marker { z-index: 1; width: 24px; height: 24px; display: grid; place-items: center; border: 1px solid #cbd5e1; border-radius: 50%; background: #fff; font-size: 12px; }
.flow-connector--merge .flow-process-marker :deep(svg) { transform: rotate(180deg); }
.flow-process-label { z-index: 1; margin-top: 3px; padding: 0 3px; background: #f8fafc; color: #64748b; font-size: 10px; line-height: 14px; white-space: nowrap; }
.treatment-empty { margin: 0; padding: 8px 10px; border: 1px dashed #cbd5e1; border-radius: 5px; background: #f8fafc; color: #64748b; }
.sample-list, .output-table { display: flex; flex-direction: column; gap: 6px; }
.sample-row { display: grid; grid-template-columns: 20px minmax(0, 1fr); gap: 8px; align-items: start; }
.sample-row > span { width: 20px; height: 20px; display: inline-grid; place-items: center; border-radius: 50%; background: #f1f5f9; color: #64748b; font-size: 11px; }
.sample-row code { padding: 1px 0; color: #334155; font-family: inherit; white-space: pre-wrap; overflow-wrap: anywhere; }
.scope-note { display: flex; align-items: flex-start; gap: 6px; color: #64748b; }
.scope-note :deep(svg) { margin-top: 3px; flex: 0 0 auto; }
.advice-loading, .advice-state { display: flex; align-items: flex-start; gap: 10px; padding: 4px 0; }
.advice-loading > div, .advice-state > div { display: flex; flex-direction: column; gap: 2px; }
.advice-loading strong, .advice-state strong { color: #0f172a; font-size: 13px; }
.advice-loading span, .advice-state span { color: #64748b; }
.advice-conclusion { display: grid; grid-template-columns: 18px minmax(0, 1fr); gap: 8px; align-items: start; padding: 9px 10px; border: 1px solid #ddd6fe; border-radius: 6px; background: #f5f3ff; color: #4c1d95; }
.advice-conclusion strong { font-size: 13px; font-weight: 600; line-height: 20px; }
.advice-group h4 { margin: 0 0 5px; color: #0f172a; font-size: 12px; font-weight: 600; }
.advice-group ol, .advice-group ul { margin: 0; padding-left: 19px; }
.advice-group li + li { margin-top: 4px; }
.output-table > div { display: grid; grid-template-columns: minmax(80px, .8fr) minmax(90px, 1fr) auto; gap: 4px 8px; padding: 7px 0; border-bottom: 1px solid #eef2f7; }
.output-table strong { color: #0f172a; font-weight: 600; }
.output-table code { color: #475569; overflow-wrap: anywhere; }
.output-table > div > span { color: #64748b; text-align: right; }
.output-table p { grid-column: 1 / -1; margin: 0; color: #64748b; }
.next-action { display: grid; grid-template-columns: 50px minmax(0, 1fr); gap: 8px; padding-top: 8px; border-top: 1px solid #e2e8f0; }
.next-action strong { color: #0f172a; }
.advice-actions { display: flex; justify-content: flex-end; flex-wrap: wrap; gap: 8px; padding-top: 2px; }
.empty-copy { margin: 0; color: #64748b; }
</style>

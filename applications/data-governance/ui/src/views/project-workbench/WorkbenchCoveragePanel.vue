<template>
  <section class="coverage-panel">
    <div class="coverage-layout">
      <aside class="coverage-summary-column">
        <section class="coverage-score-card">
          <span class="coverage-card-label">{{ $t('字段覆盖') }}</span>
          <div class="coverage-score-row">
            <strong>{{ sourceCoverageRate == null ? '—' : `${sourceCoverageRate}%` }}</strong>
            <em :class="`level-${coverageLevel}`">{{ coverageStatusLabel }}</em>
          </div>
          <p>{{ coverageHeadline }}</p>
        </section>

        <section class="coverage-risk-strip">
          <div
            v-for="item in riskStats"
            :key="item.key"
            :class="`risk-${item.key}`"
          >
            <strong>{{ item.value }}</strong>
            <span>{{ item.label }}</span>
          </div>
        </section>

        <section class="coverage-dimension-stack">
          <article
            v-for="item in dimensionItems"
            :key="item.key"
            class="coverage-dimension-card"
            :class="`dimension-${item.level}`"
          >
            <header>
              <span>{{ item.label }}</span>
              <em>{{ item.status }}</em>
            </header>
            <div class="coverage-meter">
              <i :style="{ width: `${item.percent}%` }" />
            </div>
            <div class="coverage-dimension-meta">
              <strong>{{ item.primary }}</strong>
              <small>{{ item.secondary }}</small>
            </div>
          </article>
        </section>

        <div class="coverage-command-actions">
          <button
            type="button"
            :title="$t('字段映射层的批量操作面：按覆盖缺口批量补映射（规则仍落在映射定义里）')"
            @click="emitCoverageAction('open_batch_field_mapping')"
          > {{ $t('批量映射字段') }} </button>
          <button
            type="button"
            class="is-primary"
            @click="emitCoverageAction('ask_ai_fix_coverage')"
          > {{ $t('AI 处理') }} </button>
        </div>
      </aside>

      <main class="coverage-detail-column">
        <section class="coverage-detail-panel">
          <header class="coverage-detail-head">
            <div class="coverage-detail-tabs">
              <button
                v-for="tab in detailTabs"
                :key="tab.key"
                type="button"
                :class="{ active: activeDetailTab === tab.key }"
                @click="activeDetailTab = tab.key"
              >
                {{ tab.label }}
                <span>{{ tab.count }}</span>
              </button>
            </div>
            <button
              v-if="activeDetailTab === 'gaps'"
              type="button"
              class="coverage-ai-action"
              @click="emitCoverageAction('ask_ai_fix_coverage')"
            > {{ $t('一键 AI 处理') }} </button>
          </header>

          <section
            v-if="activeDetailTab === 'gaps'"
            class="coverage-detail-pane coverage-gap-board"
          >
            <div>
              <strong>{{ $t('优先处理缺口') }}</strong>
              <span>{{ $t('具体到字段、属性或规则；处理后覆盖率才会真正改善。') }}</span>
            </div>

            <div
              v-if="gapCategoryStats.length"
              class="coverage-category-strip"
            >
              <span
                v-for="item in gapCategoryStats"
                :key="item.category"
              >
                {{ item.category }} {{ item.count }}
              </span>
            </div>

            <!-- 用户 2026-09-30：这里的**逐条缺口清单**与「发布检查」是同一份问题（各报一份会让用户不知道在哪处理），
                 故只保留上面的分档统计，问题本身统一收敛到发布检查里处理与忽略。 -->
            <div
              v-if="priorityGaps.length"
              class="coverage-unified-entry"
            >
              <div>
                <strong>{{ $t('这 {0} 条缺口与「发布检查」是同一份清单', [priorityGaps.length]) }}</strong>
                <span>{{ $t('在发布检查里可以逐条处理、也可以忽略；这里只做覆盖率统计与批量补映射。') }}</span>
              </div>
              <a-button
                size="small"
                @click="emit('open-governance')"
              > {{ $t('去发布检查处理') }} </a-button>
            </div>

            <div
              v-else
              class="coverage-empty"
            > {{ $t('当前没有发现明显覆盖缺口。发布前建议运行一次样例试跑。') }} </div>
          </section>

          <section
            v-else
            class="coverage-detail-pane coverage-table-panel"
          >
            <div>
              <strong>{{ $t('源表覆盖检查') }}</strong>
              <span>{{ tableCoverageExplanation }}</span>
            </div>

            <div
              v-if="tableCoverageRows.length"
              class="coverage-table-list"
            >
              <article
                v-for="table in visibleTableRows"
                :key="`${table.datasource_id}-${table.schema_name}-${table.table_name}`"
                class="coverage-table-row"
                :class="`status-${normalizeStatus(table.status)}`"
              >
                <div class="coverage-table-main">
                  <strong>{{ table.table_comment || table.table_name || $t('未命名表') }}</strong>
                  <span>{{ table.datasource_name || $t('数据来源') }} · {{ table.table_name || '-' }}</span>
                </div>
                <div class="coverage-table-progress">
                  <small>{{ table.mapped_field_count ?? 0 }}/{{ table.field_count || 0 }}</small>
                  <b>
                    <i :style="{ width: `${clampPercent(table.mapped_rate)}%` }" />
                  </b>
                </div>
                <em>{{ tableStatusLabel(table.status) }}</em>
                <button
                  type="button"
                  @click="emitCoverageAction('focus_coverage_table', table)"
                > {{ $t('定位') }} </button>
              </article>
            </div>
            <p v-else> {{ $t('暂无可分析的表结构。请先接入数据来源并完成结构识别。') }} </p>
          </section>
        </section>
      </main>
    </div>
  </section>
</template>

<script setup>
import { attributeCoveragePercent, buildSourceCoverageSummary } from './workbenchSourceCoverage.js'
import { computed, ref } from 'vue'
import { t } from '@/i18n'

const props = defineProps({
  summary: {
    type: Object,
    default: () => ({}),
  },
})
const emit = defineEmits(['coverage-action', 'open-governance'])
const activeDetailTab = ref('gaps')

const source = computed(() => props.summary?.source_coverage || {})
const attribute = computed(() => props.summary?.attribute_coverage || {})
const tableCoverageRows = computed(() => (
  Array.isArray(props.summary?.table_coverage) ? props.summary.table_coverage : []
))
const coverageGaps = computed(() => (
  Array.isArray(props.summary?.coverage_gaps) ? props.summary.coverage_gaps : []
))

const sourceCoverageRate = computed(() => Number(source.value.total_field_count) > 0 ? buildSourceCoverageSummary([], props.summary).coverageRate : null)
const attributeCoverageRate = computed(() => attributeCoveragePercent(attribute.value))
const coverageLevel = computed(() => percentLevel(sourceCoverageRate.value))
const coverageStatusLabel = computed(() => percentStatus(sourceCoverageRate.value))
const visibleTableRows = computed(() => tableCoverageRows.value.slice(0, 8))
const priorityGaps = computed(() => [...coverageGaps.value].sort(compareGapPriority).slice(0, 10))
const detailTabs = computed(() => [
  { key: 'gaps', label: t('优先处理缺口'), count: coverageGaps.value.length },
  { key: 'tables', label: t('源表覆盖检查'), count: tableCoverageRows.value.length },
])

const riskStats = computed(() => [
  { key: 'error', label: t('必填缺口'), value: Number(attribute.value.required_unmapped_count || 0) },
  { key: 'warning', label: t('未建模字段'), value: Number(source.value.unmapped_field_count || 0) },
  { key: 'info', label: t('规则缺口'), value: Number(source.value.rule_missing_count || 0) },
])

const gapCategoryStats = computed(() => {
  const stats = new Map()
  for (const gap of coverageGaps.value) {
    const category = normalizeCategory(gap.category)
    stats.set(category, (stats.get(category) || 0) + 1)
  }
  return Array.from(stats.entries())
    .map(([category, count]) => ({ category, count }))
    .sort((left, right) => right.count - left.count)
    .slice(0, 5)
})

const tableQueueHint = computed(() => {
  const riskCount = tableCoverageRows.value.filter(item => normalizeStatus(item.status) === 'risk').length
  const warningCount = tableCoverageRows.value.filter(item => normalizeStatus(item.status) === 'warning').length
  if (riskCount) return t('{0} 张表覆盖不足，建议优先处理', [riskCount])
  if (warningCount) return t('{0} 张表仍有字段缺口', [warningCount])
  return t('表级字段覆盖整体良好')
})
const tableCoverageExplanation = computed(() => {
  const base = t('每张表按已映射源字段数除以总字段数计算覆盖率。忽略和依据不足的字段单独统计。')
  return tableQueueHint.value ? `${tableQueueHint.value}。${base}` : base
})

const coverageHeadline = computed(() => {
  const sourceCount = Number(source.value.datasource_count || 0)
  const tableCount = Number(source.value.table_count || tableCoverageRows.value.length || 0)
  const fieldCount = Number(source.value.total_field_count || 0)
  if (fieldCount) return t('当前纳入 {0} 个数据来源、{1} 张表、{2} 个源字段。', [sourceCount, tableCount, fieldCount])
  if (tableCount) return t('当前纳入 {0} 个数据来源和 {1} 张表，已形成覆盖视图。', [sourceCount, tableCount])
  return t('先从高优先级缺口开始处理，完成字段到属性的覆盖闭环。')
})

const dimensionItems = computed(() => {
  const tableCount = Number(source.value.table_count || tableCoverageRows.value.length || 0)
  const tableReadyCount = tableCoverageRows.value.filter(item => normalizeStatus(item.status) === 'ready').length
  const tableRate = tableCount ? Math.round((tableReadyCount / tableCount) * 100) : 0
  const ruleMissingCount = Number(source.value.rule_missing_count || 0)
  const mappedFields = Number(source.value.mapped_field_count || 0)
  const hiddenFields = Number(source.value.hidden_field_count || 0)
  const unresolvedFields = Number(source.value.unresolved_field_count || 0)
  const ruleRate = mappedFields ? Math.round(((mappedFields - ruleMissingCount) / mappedFields) * 100) : 0

  return [
    {
      key: 'source',
      label: t('源字段覆盖'),
      percent: sourceCoverageRate.value ?? 0,
      status: percentStatus(sourceCoverageRate.value),
      level: percentLevel(sourceCoverageRate.value),
      primary: t('{0}/{1} 个源字段已映射', [mappedFields, source.value.total_field_count || 0]),
      secondary: t('可见映射 {0}，隐藏 {1}，依据不足 {2}', [mappedFields, hiddenFields, unresolvedFields]),
    },
    {
      key: 'attribute',
      label: t('本体属性覆盖'),
      percent: attributeCoverageRate.value ?? 0,
      status: attributeCoverageRate.value == null ? '—' : `${attributeCoverageRate.value}%`,
      level: percentLevel(attributeCoverageRate.value),
      primary: t('{0}/{1} 个属性', [attribute.value.mapped_attribute_count || 0, attribute.value.total_attribute_count || 0]),
      secondary: attribute.value.configured_attribute_count == null ? '—' : t('已配置 {0} 项 · 平台生成 {1} 项 · 来源失效 {2} 项', [attribute.value.configured_attribute_count, attribute.value.platform_generated_count, attribute.value.missing_source_count]),
    },
    {
      key: 'table',
      label: t('表级覆盖'),
      percent: clampPercent(tableRate),
      status: tableCount ? percentStatus(tableRate) : t('待识别'),
      level: tableCount ? percentLevel(tableRate) : 'unknown',
      primary: t('{0}/{1} 张表充分覆盖', [tableReadyCount, tableCount]),
      secondary: tableQueueHint.value,
    },
    {
      key: 'rule',
      label: t('规则完整度'),
      percent: clampPercent(ruleRate),
      status: mappedFields ? percentStatus(ruleRate) : t('待映射'),
      level: mappedFields ? percentLevel(ruleRate) : 'unknown',
      primary: t('{0} 个规则缺口', [ruleMissingCount]),
      secondary: t('已映射字段需要可执行转换规则，才能样例试跑和发布同步'),
    },
  ]
})

function compareGapPriority(left = {}, right = {}) {
  const weights = { error: 3, warning: 2, info: 1 }
  return (weights[normalizeSeverity(right.severity)] || 0) - (weights[normalizeSeverity(left.severity)] || 0)
}

function clampPercent(value) {
  const numberValue = Number(value || 0)
  if (!Number.isFinite(numberValue)) return 0
  return Math.min(100, Math.max(0, Math.round(numberValue * 10) / 10))
}

function percentStatus(value) {
  const percent = clampPercent(value)
  if (percent >= 95) return t('充分')
  if (percent >= 70) return t('需复核')
  if (percent > 0) return t('需处理')
  return t('待分析')
}

function percentLevel(value) {
  const percent = clampPercent(value)
  if (percent >= 95) return 'good'
  if (percent >= 70) return 'warning'
  if (percent > 0) return 'error'
  return 'unknown'
}

function normalizeStatus(status = '') {
  const value = String(status || '').toLowerCase()
  if (value === 'ready') return 'ready'
  if (value === 'warning') return 'warning'
  return 'risk'
}

function tableStatusLabel(status = '') {
  const normalized = normalizeStatus(status)
  if (normalized === 'ready') return t('充分')
  if (normalized === 'warning') return t('部分')
  return t('不足')
}

function normalizeSeverity(severity = '') {
  const value = String(severity || '').toLowerCase()
  if (['critical', 'error', 'high'].includes(value)) return 'error'
  if (['warning', 'medium'].includes(value)) return 'warning'
  return 'info'
}

function severityLabel(severity = '') {
  const normalized = normalizeSeverity(severity)
  return normalized === 'error' ? t('高风险') : normalized === 'warning' ? t('需处理') : t('提示')
}

function normalizeCategory(category = '') {
  const value = String(category || '').trim()
  if (!value) return t('其他缺口')
  if (value.includes('源字段')) return t('未映射字段')
  if (value.includes('本体属性')) return t('属性无来源')
  if (value.includes('规则')) return t('规则缺口')
  return value
}

function compactTarget(target = '') {
  const value = String(target || '').trim()
  if (!value) return '-'
  return value.length > 42 ? `${value.slice(0, 42)}...` : value
}

function fallbackGapSuggestion(gap = {}) {
  const category = normalizeCategory(gap.category)
  if (category === '未映射字段') return t('确认该源字段是否应进入本体；不需要时应明确标记忽略。')
  if (category === '属性无来源') return t('确认该属性由源字段映射、规则生成，还是应调整本体设计。')
  if (category === '规则缺口') return t('进入属性详情补齐转换规则，并运行样例试跑。')
  return t('请进入右侧资源详情处理。')
}

function emitCoverageAction(key, payload = {}) {
  const labels = {
    open_batch_field_mapping: t('批量映射字段'),
    ask_ai_fix_coverage: t('一键 AI 处理覆盖缺口'),
    focus_coverage_gap: t('处理覆盖缺口'),
    focus_coverage_table: t('定位源表'),
  }
  emit('coverage-action', {
    key,
    label: labels[key] || t('字段覆盖操作'),
    payload,
    coverageSummary: props.summary,
  })
}
</script>

<style scoped>
.coverage-panel {
  min-height: 0;
  height: 100%;
}

.coverage-layout {
  min-height: 0;
  height: 100%;
  display: grid;
  grid-template-columns: minmax(280px, 0.34fr) minmax(0, 1fr);
  gap: 12px;
}

.coverage-summary-column,
.coverage-detail-column {
  min-width: 0;
  min-height: 0;
}

.coverage-summary-column {
  display: grid;
  align-content: start;
  gap: 10px;
}

.coverage-detail-column {
  display: grid;
}

.coverage-score-card,
.coverage-dimension-card,
.coverage-detail-panel {
  min-width: 0;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.coverage-score-card,
.coverage-dimension-card {
  display: grid;
  gap: 7px;
  padding: 11px 12px;
}

.coverage-score-card {
  background: #fff;
}

.coverage-card-label,
.coverage-dimension-card header span,
.coverage-dimension-meta small,
.coverage-detail-pane > div > span,
.coverage-table-main span,
.coverage-gap-main span,
.coverage-gap-meta small,
.coverage-table-progress small {
  color: #64748b;
  font-size: 12px;
}

.coverage-score-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.coverage-score-row strong {
  color: #0f172a;
  font-size: 28px;
  line-height: 32px;
}

.coverage-score-row em,
.coverage-dimension-card header em,
.coverage-gap-meta em,
.coverage-table-row > em {
  padding: 2px 8px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 12px;
  font-style: normal;
  font-weight: 600;
  white-space: nowrap;
}

.coverage-score-row .level-good,
.dimension-good header em,
.coverage-table-row.status-ready > em {
  background: #f1f5f9;
  color: #475569;
}

.coverage-score-row .level-warning,
.dimension-warning header em,
.severity-warning .coverage-gap-meta em,
.coverage-table-row.status-warning > em {
  background: #f1f5f9;
  color: #475569;
}

.coverage-score-row .level-error,
.dimension-error header em,
.severity-error .coverage-gap-meta em,
.coverage-table-row.status-risk > em {
  background: #f1f5f9;
  color: #475569;
}

.coverage-score-card p,
.coverage-gap-main p,
.coverage-table-panel p {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.coverage-detail-pane > div > strong,
.coverage-table-main strong,
.coverage-gap-main strong {
  color: #0f172a;
  font-size: 13px;
}

.coverage-risk-strip {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.coverage-risk-strip div {
  min-width: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  background: #fff;
}

.coverage-risk-strip strong {
  color: #0f172a;
  font-size: 17px;
  line-height: 20px;
}

.coverage-risk-strip .risk-error strong {
  color: #0f172a;
}

.coverage-risk-strip .risk-warning strong {
  color: #0f172a;
}

.coverage-risk-strip .risk-info strong {
  color: #0f172a;
}

.coverage-risk-strip span {
  color: #64748b;
  font-size: 12px;
  line-height: 16px;
  white-space: nowrap;
}

.coverage-dimension-stack {
  min-height: 0;
  display: grid;
  gap: 8px;
}

.coverage-dimension-card header,
.coverage-gap-card,
.coverage-table-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.coverage-dimension-card header div,
.coverage-detail-pane > div {
  min-width: 0;
  display: grid;
  gap: 3px;
}

.coverage-meter,
.coverage-table-progress b {
  height: 6px;
  overflow: hidden;
  border-radius: 999px;
  background: #e2e8f0;
}

.coverage-meter i,
.coverage-table-progress i {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: #6366f1;
}

.coverage-dimension-meta {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.coverage-dimension-meta strong,
.coverage-dimension-meta small,
.coverage-table-main strong,
.coverage-table-main span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.coverage-dimension-meta strong {
  color: #0f172a;
  font-size: 13px;
}

.coverage-command-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.coverage-command-actions button,
.coverage-ai-action,
.coverage-gap-meta button,
.coverage-table-row button {
  height: 26px;
  padding: 0 9px;
  border: 1px solid #cbd5e1;
  border-radius: 6px;
  background: #fff;
  color: #475569;
  font-size: 12px;
  cursor: pointer;
  transition: all .14s ease;
  white-space: nowrap;
}

.coverage-command-actions button:hover,
.coverage-ai-action:hover,
.coverage-gap-meta button:hover,
.coverage-table-row button:hover {
  border-color: #c7d2fe;
  background: #eef2ff;
  color: #4f46e5;
}

.coverage-command-actions button.is-primary {
  border-color: #4f46e5;
  background: #4f46e5;
  color: #fff;
}

.coverage-ai-action {
  border-color: #4f46e5;
  background: #4f46e5;
  color: #fff;
}

.coverage-ai-action:hover {
  border-color: #4338ca;
  background: #4338ca;
  color: #fff;
}

.coverage-detail-panel {
  min-height: 0;
  height: 100%;
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  overflow: hidden;
}

.coverage-detail-head {
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px;
  border-bottom: 1px solid #e2e8f0;
}

.coverage-detail-tabs {
  min-width: 0;
  display: inline-flex;
  align-items: stretch;
  gap: 18px;
  border-bottom: 1px solid #e2e8f0;
}

.coverage-detail-tabs button {
  position: relative;
  height: 36px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 2px;
  border: 0;
  background: transparent;
  color: #64748b;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: color .14s ease;
  white-space: nowrap;
}

.coverage-detail-tabs button.active {
  color: #4f46e5;
}

.coverage-detail-tabs button.active::after {
  content: '';
  position: absolute;
  left: 0;
  right: 0;
  bottom: -1px;
  height: 2px;
  border-radius: 2px;
  background: #4f46e5;
}

.coverage-detail-tabs button span {
  color: inherit;
  font-size: 12px;
  font-weight: 700;
}

.coverage-detail-pane {
  min-height: 0;
  display: grid;
  align-content: start;
  gap: 10px;
  padding: 12px;
  overflow: hidden;
}

.coverage-category-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.coverage-category-strip span {
  padding: 3px 8px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 12px;
}

.coverage-gap-list {
  min-height: 0;
  overflow: auto;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  padding-right: 2px;
}

.coverage-gap-card {
  min-width: 0;
  overflow: hidden;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .03);
}

.coverage-gap-main {
  min-width: 0;
  display: grid;
  gap: 4px;
}

.coverage-gap-main strong,
.coverage-gap-main p {
  min-width: 0;
  overflow-wrap: anywhere;
}

.coverage-gap-meta {
  flex: 0 0 120px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 7px;
}

.coverage-unified-entry {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
}

.coverage-unified-entry > div {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.coverage-unified-entry strong {
  color: #1e293b;
  font-size: 12px;
  font-weight: 650;
}

.coverage-unified-entry span {
  color: #64748b;
  font-size: 11px;
  line-height: 1.5;
}
.coverage-empty {
  padding: 18px;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
  color: #64748b;
  text-align: center;
}

.coverage-table-list {
  min-height: 0;
  overflow: auto;
  display: grid;
  gap: 8px;
  padding-right: 2px;
}

.coverage-table-row {
  overflow: hidden;
  display: grid;
  grid-template-columns: minmax(220px, 1fr) minmax(180px, 220px) 72px 52px;
  align-items: center;
  gap: 14px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 7px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(15, 23, 42, .03);
}

.coverage-table-main {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.coverage-table-progress {
  min-width: 0;
  display: grid;
  gap: 4px;
}

.coverage-table-progress small {
  text-align: center;
}

.coverage-table-row > em {
  justify-self: center;
}

.coverage-table-row button {
  justify-self: end;
}

@media (max-width: 1280px) {
  .coverage-layout {
    grid-template-columns: 1fr;
  }

  .coverage-detail-column {
    min-height: 520px;
  }

  .coverage-gap-list {
    grid-template-columns: 1fr;
  }
}
</style>



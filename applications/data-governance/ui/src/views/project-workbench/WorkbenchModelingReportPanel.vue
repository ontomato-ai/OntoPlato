<template>
  <div class="modeling-report-panel">
    <div class="report-layout">
      <aside class="report-summary-column">
        <section class="report-verdict">
          <div
            class="health-pill"
            :class="`health-pill--${report.healthTone || 'warn'}`"
          >
            <span>{{ $t('语义建模质量') }}</span>
            <strong class="health-score-value">{{ report.healthScore == null ? '—' : $t('{0}分', [report.healthScore]) }}</strong>
            <em class="health-status-chip">{{ report.healthLabel ? $t('当前\u007b0\u007d', [report.healthLabel]) : $t('待评估') }}</em>
          </div>
          <div class="report-summary-main">
            <span class="report-kicker">{{ report.hasBackendReport ? $t('建模报告') : $t('实时概览') }}</span>
            <strong>{{ report.title || $t('当前本体建模报告') }}</strong>
            <p>{{ report.summary || $t('语义质量和关系执行状态分别展示，是否可发布以发布检查为准。') }}</p>
          </div>
        </section>

        <section class="report-block health-radar-card">
          <div class="section-title">
            <strong>{{ $t('健康度构成') }}</strong>
            <span>{{ $t('仅展示已计分维度；盘点不参与总分') }}</span>
          </div>
          <div class="health-radar-body" :class="{ empty: !radarValuePoints.length }">
            <p v-if="!radarValuePoints.length" class="report-empty">{{ $t('暂无已计分维度。完成原则检查或业务问题验证后，在这里查看结果。') }}</p>
            <svg v-else
              class="health-radar-svg"
              viewBox="0 0 280 240"
              role="img"
              :aria-label="$t('模型健康度五维雷达图')"
            >
              <g class="health-radar-grid">
                <polygon
                  v-for="ring in radarGridPoints"
                  :key="ring"
                  :points="ring"
                />
              </g>
              <g class="health-radar-axis">
                <line
                  v-for="axis in radarAxisPoints"
                  :key="`${axis.x}-${axis.y}`"
                  x1="140"
                  y1="120"
                  :x2="axis.x"
                  :y2="axis.y"
                />
              </g>
              <polygon
                v-if="radarValuePoints.length === healthDimensions.length" class="health-radar-area"
                :points="radarPolygonPoints"
              />
              <circle
                v-for="point in radarValuePoints"
                :key="`${point.x}-${point.y}`"
                :cx="point.x"
                :cy="point.y"
                r="3"
              />
              <text
                v-for="label in radarLabelPoints"
                :key="label.text"
                :x="label.x"
                :y="label.y"
                :text-anchor="label.anchor"
              >
                {{ label.text }}
              </text>
            </svg>
          </div>
        </section>

      </aside>

      <main class="report-detail-column">
        <section
          v-if="reportVerdict"
          class="modeling-report-verdict"
          :class="`modeling-report-verdict--${reportVerdict.level}`"
          :aria-label="$t('建模报告结论')"
        >
          <div class="modeling-report-verdict-copy">
            <strong>{{ reportVerdict.title }}</strong>
            <span>{{ reportVerdict.detail }}</span>
          </div>
          <div class="modeling-report-verdict-actions">
            <a-button
              v-if="report.overviewActions?.length"
              size="small"
              type="primary"
              @click="$emit('report-action', { key: 'open-governance-todo-center', label: $t('打开发布检查') })"
            > {{ $t('处理待办（\u007b0\u007d）', [report.overviewActions.length]) }} </a-button>
            <a-button
              v-if="report.overviewActions?.length"
              size="small"
              @click="$emit('report-action', aiRepairAllAction)"
            >
              <AiSparkleIcon /> {{ $t('交 AI 处理全部') }} </a-button>
          </div>
        </section>

        <section class="report-detail-panel">
          <header class="report-detail-head">
            <div class="report-detail-tabs">
              <button
                v-for="tab in detailTabs"
                :key="tab.key"
                type="button"
                :class="{ active: activeDetailTab === tab.key }"
                @click="activeDetailTab = tab.key"
              >
                {{ tab.label }}
                <span v-if="tab.count != null">{{ tab.count }}</span>
              </button>
            </div>
            <a-button
              class="report-regenerate-btn"
              size="small"
              type="default"
              @click="$emit('generate-report', { key: 'generate_modeling_report', label: $t('重新生成建模报告') })"
            > {{ $t('重新生成建模报告') }} </a-button>
          </header>

          <section
            v-if="activeDetailTab === 'overview'"
            class="report-detail-pane report-overview-pane"
          >
            <div class="pane-title">
              <strong>{{ $t('建模健康总览') }}</strong>
              <span>{{ $t('按健康度维度汇总结论、关键事实和下一步动作。') }}</span>
            </div>
            <p class="report-readiness" role="status"><strong>{{ $t('关系执行就绪') }}</strong> · {{ report.execution?.text }} <small>（{{ $t('不计入语义质量分；发布以发布检查为准') }}）</small></p>
            <div class="overview-health-list">
              <button
                v-for="item in healthDimensions"
                :key="item.key"
                type="button"
                class="overview-health-row"
                :class="{ weak: !item.inventoryOnly && !item.notApplicable && !item.missingData && item.score < 80 }"
                @click="activateDimension(item.key)"
              >
                <span class="overview-health-label">{{ item.label }}</span>
                <strong class="overview-health-score">
                  {{ item.statusText || (item.inventoryOnly ? $t('盘点 · 不计分') : item.notApplicable ? $t('不适用') : item.missingData ? $t('未执行') : $t('\u007b0\u007d分', [item.score])) }}
                </strong>
                <span class="overview-health-progress">
                  <i v-if="item.score != null"><b :style="{ width: `${Math.max(0, Math.min(100, Number(item.score) || 0))}%` }" /></i>
                  <em>{{ item.detail }}</em>
                </span>
                <span class="overview-health-basis">{{ item.basis }}</span>
              </button>
            </div>
          </section>

          <section
            v-else
            class="report-detail-pane dimension-detail-pane"
          >
            <div class="pane-title">
              <strong>{{ activeDimensionSection?.title || $t('健康维度') }}</strong>
              <span>{{ activeDimensionSection?.summary || $t('查看该维度的真实依据、问题和建议动作。') }}</span>
            </div>
            <section class="dimension-score-card">
              <div>
                <span>{{ $t('当前得分') }}</span>
                <strong>{{ activeDimensionSection?.statusText || (activeDimensionSection?.inventoryOnly ? $t('盘点 · 不计分') : activeDimensionSection?.notApplicable ? $t('不适用') : activeDimensionSection?.missingData ? $t('未执行') : $t('\u007b0\u007d分', [activeDimensionSection?.score ?? '-'])) }}</strong>
              </div>
              <p>{{ activeDimensionSection?.basis || $t('该分数来自当前模型、源数据和报告事实。') }}</p>
            </section>
            <section
              v-if="activeDetailTab === 'field_coverage'"
              class="dimension-detail-card"
            >
              <div class="dimension-card-head">
                <strong>{{ $t('模型资产覆盖') }}</strong>
                <span>{{ $t('对象、属性、关系与字段覆盖统一查看') }}</span>
              </div>
              <div class="dimension-fact-list compact">
                <div
                  v-for="metric in assetMetrics"
                  :key="metric.label"
                >
                  <span>{{ metric.label }}</span>
                  <strong>{{ metric.value }}</strong>
                  <em>{{ metric.hint }}</em>
                </div>
              </div>
            </section>
            <section
              v-if="activeDetailTab === 'question_support'"
              class="dimension-detail-card"
            >
              <div class="dimension-card-head">
                <strong>{{ $t('问答验证') }}</strong>
                <span>{{ report.questions.rateText }}</span>
              </div>
              <div class="question-summary">
                <div v-if="report.questions.checked" class="question-bar">
                  <span
                    class="question-bar-ok"
                    :style="{ flexGrow: report.questions.answerable || 0 }"
                  />
                  <span
                    class="question-bar-partial"
                    :style="{ flexGrow: report.questions.partial || 0 }"
                  />
                  <span
                    class="question-bar-no"
                    :style="{ flexGrow: report.questions.notAnswerable || 0 }"
                  />
                </div>
                <div v-if="report.questions.checked" class="question-counts">
                  <span v-if="report.questions.ambiguous">{{ $t('有歧义 {0}', [report.questions.ambiguous]) }}</span>
                  <span>{{ $t('可答 \u007b0\u007d', [report.questions.answerable]) }}</span>
                  <span>{{ $t('部分可答 \u007b0\u007d', [report.questions.partial]) }}</span>
                  <span>{{ $t('不可答 \u007b0\u007d', [report.questions.notAnswerable]) }}</span>
                </div>
              </div>
              <div class="validation-metrics">
                <div
                  v-for="metric in validationMetrics"
                  :key="metric.label"
                >
                  <span>{{ metric.label }}</span>
                  <strong>{{ metric.value }}</strong>
                  <em>{{ metric.hint }}</em>
                </div>
              </div>
            </section>
            <div
              v-if="activeDetailTab === 'evidence_completeness'"
              class="evidence-completeness-grid"
            >
              <section class="evidence-completeness-card input-evidence-card">
                <div class="dimension-card-head">
                  <strong>{{ $t('输入依据') }}</strong>
                  <span>{{ report.evidence.status }}</span>
                </div>
                <div class="evidence-list">
                  <div
                    v-for="item in report.evidence.items"
                    :key="item.label"
                    class="evidence-row"
                  >
                    <span>{{ item.label }}</span>
                    <strong>{{ item.value }}</strong>
                  </div>
                </div>
              </section>
              <section class="evidence-completeness-card key-facts-card">
                <div class="dimension-card-head">
                  <strong>{{ $t('关键事实') }}</strong>
                  <span>{{ $t('当前本体引用的来源') }}</span>
                </div>
                <div class="dimension-fact-list evidence-fact-list">
                  <div
                    v-for="item in activeDimensionSection?.facts || []"
                    :key="item"
                  >
                    <span>{{ item }}</span>
                  </div>
                </div>
              </section>
              <section
                v-if="report.evidence.industryTrace?.length"
                class="evidence-completeness-card industry-trace-card"
              >
                <div class="dimension-card-head">
                  <strong>{{ $t('行业素材引用') }}</strong>
                  <span>{{ $t('只作为候选参考，需有项目依据支撑') }}</span>
                </div>
                <div class="industry-trace-list">
                  <div
                    v-for="item in report.evidence.industryTrace"
                    :key="`${item.type || 'industry'}-${item.title}-${item.detail}`"
                    class="industry-trace-row"
                  >
                    <span>{{ item.type }}</span>
                    <strong>{{ item.title }}</strong>
                    <em>{{ item.detail }}</em>
                  </div>
                </div>
              </section>
            </div>
            <section
              v-else
              class="dimension-detail-card"
            >
              <div class="dimension-card-head">
                <strong>{{ $t('关键事实') }}</strong>
                <span>{{ $t('当前本体引用的来源') }}</span>
              </div>
              <div class="dimension-fact-list">
                <div
                  v-for="item in activeDimensionSection?.facts || []"
                  :key="item"
                >
                  <span>{{ item }}</span>
                </div>
              </div>
            </section>
            <section class="dimension-detail-card">
              <div class="dimension-card-head">
                <strong>{{ $t('需要关注') }}</strong>
                <span>{{ $t('没有问题时会显示稳定状态') }}</span>
              </div>
              <div class="dimension-issue-list">
                <div
                  v-for="item in activeDimensionSection?.issues || []"
                  :key="item"
                  class="dimension-issue-row"
                >
                  {{ item }}
                </div>
                <p v-if="!(activeDimensionSection?.issues || []).length"> {{ $t('当前维度未发现需要优先处理的问题。') }} </p>
              </div>
              <div
                v-if="!activeDimensionSection?.inventoryOnly && activeDimensionSection?.score != null && activeDimensionSection.score < 80 && activeDetailTab !== 'principle_compliance'"
                class="dimension-issue-actions"
              >
                <a-button
                  class="quick-repair-btn dimension-repair-btn"
                  size="small"
                  type="primary"
                  ghost
                  @click="$emit('generate-report', { key: 'quick_repair_modeling_dimension', label: $t('让 AI 优化\u007b0\u007d', [activeDimensionSection?.title || $t('当前维度')]), dimension: activeDimensionSection })"
                > {{ $t('让 AI 优化\u007b0\u007d', [activeDimensionSection?.title || $t('当前维度')]) }}
                </a-button>
              </div>
            </section>
            <div
              v-if="activeDetailTab === 'principle_compliance'"
              class="principle-compliance-list"
            >
              <div
                v-for="group in principleComplianceGroups"
                :key="group.key || group.title"
                class="principle-compliance-card"
                :class="`principle-compliance-card--${group.tone || 'warn'}`"
              >
                <div class="principle-compliance-head">
                  <div class="principle-compliance-main">
                    <strong>{{ group.title }}</strong>
                    <span>{{ group.method }}</span>
                    <p>{{ group.summary }}</p>
                  </div>
                  <div class="principle-compliance-metrics">
                    <span>{{ group.score != null ? $t('遵从度') : $t('检查记录') }}</span>
                    <strong>{{ group.score != null ? `${group.score}%` : group.statusText }}</strong>
                    <em v-if="group.score != null">{{ group.statusText }}</em>
                  </div>
                </div>
                <div
                  v-if="group.issues?.length"
                  class="principle-compliance-issue-list"
                >
                  <div
                    v-for="issue in group.issues"
                    :key="`${group.key || group.title}-${issue.title}-${issue.detail}`"
                    class="principle-compliance-issue-row"
                    :class="`principle-compliance-issue-row--${issue.level || 'warn'}`"
                  >
                    <div class="principle-issue-main">
                      <strong>{{ issue.title }}</strong>
                      <p>{{ issue.detail }}</p>
                      <dl>
                        <div v-if="issue.explanation">
                          <dt>{{ $t('为什么不通过') }}</dt>
                          <dd>{{ issue.explanation }}</dd>
                        </div>
                        <div v-if="issue.suggestion">
                          <dt>{{ $t('建议怎么处理') }}</dt>
                          <dd>{{ issue.suggestion }}</dd>
                        </div>
                      </dl>
                    </div>
                    <a-button
                      class="principle-issue-repair-btn"
                      size="small"
                      type="primary"
                      ghost
                      @click="$emit('generate-report', { key: 'quick_repair_modeling_principle', label: $t('让 AI 优化这个问题'), group, issue })"
                    > {{ $t('让 AI 优化这个问题') }} </a-button>
                  </div>
                </div>
                <p
                  v-else
                  class="principle-compliance-empty"
                > {{ $t('当前分组没有发现未通过的检查项。') }} </p>
              </div>
            </div>
            <section
              v-if="activeDetailTab === 'principle_compliance' && report.principles?.items?.length"
              class="dimension-detail-card principle-detail-list"
            >
              <div class="dimension-card-head">
                <strong>{{ $t('建模原则逐条检查结果') }}</strong>
                <span>{{ $t('\u007b0\u007d 通过 · 来自本次建模报告', [report.principles.passText]) }}</span>
              </div>
              <div class="principle-detail-rows">
                <div
                  v-for="(item, index) in report.principles.items"
                  :key="`principle-${index}-${item.title}`"
                  class="principle-row"
                  :class="{ failed: item.passed === false }"
                >
                  <span>{{ item.scored === false ? $t('治理提示 · 不计分') : item.passed === null ? $t('未检查') : item.passed ? $t('通过') : $t('未通过') }}</span>
                  <div class="principle-row-main">
                    <a-tooltip :title="item.explanation || $t('暂无解释')">
                      <strong>{{ item.title }}</strong>
                    </a-tooltip>
                    <p>{{ item.detail }}</p>
                    <p>{{ $t('判断依据') }}：{{ evidenceText(item.evidence) || $t('报告未记录具体依据') }}</p>
                    <em v-if="item.suggestion">{{ $t('建议：\u007b0\u007d', [item.suggestion]) }}</em>
                  </div>
                </div>
              </div>
            </section>
            <section
              v-if="activeDetailTab === 'relationship_structure' && report.domainDecisions?.length"
              class="dimension-detail-card"
            >
              <div class="dimension-card-head">
                <strong>{{ $t('业务分组') }}</strong>
                <span>{{ $t('用于理解对象边界和关系划分') }}</span>
              </div>
              <div class="dimension-fact-list">
                <div
                  v-for="item in report.domainDecisions"
                  :key="item.title"
                >
                  <strong>{{ item.title }}</strong>
                  <span>{{ item.detail }}</span>
                </div>
              </div>
            </section>
            <section
              v-if="activeDimensionSection?.actions?.length"
              class="dimension-detail-card"
            >
              <div class="dimension-card-head">
                <strong>{{ $t('建议动作') }}</strong>
                <span>{{ $t('可以交给 AI 继续处理') }}</span>
              </div>
              <div class="dimension-action-list">
                <div
                  v-for="item in activeDimensionSection.actions"
                  :key="`${item.title}-${item.detail}`"
                  class="dimension-action-row"
                  :class="`dimension-action-row--${item.level || 'warn'}`"
                >
                  <div>
                    <strong>{{ item.title }}</strong>
                    <span>{{ item.detail }}</span>
                  </div>
                </div>
              </div>
            </section>
          </section>
        </section>
      </main>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import AiSparkleIcon from '@/components/icons/AiSparkleIcon.vue'
import { t } from '@/i18n'

const props = defineProps({
  report: {
    type: Object,
    required: true,
  },
})

defineEmits(['generate-report', 'report-action'])

const activeDetailTab = ref('overview')
const aiRepairAllAction = computed(() => {
  const items = props.report.overviewActions || []
  return {
    key: 'quick_repair_modeling_all',
    label: t('交 AI 处理全部'),
    items: items.map(({ title, detail, todoKey, issueKind }) => ({ title, detail, todoKey, issueKind })),
  }
})

const reportVerdict = computed(() => {
  const score = props.report.healthScore
  const pending = props.report.overviewActions?.length || 0
  return {
    level: pending || props.report.execution?.counts?.blocked || (score != null && score < 75) ? 'warning' : score == null ? 'info' : 'success',
    title: score == null ? t('尚不足以评定整体质量') : t('语义建模质量 {0} 分', [score]),
    detail: t('总分只取已执行的原则检查与业务问题验证，两项齐备后等权计算。当前待办 {0} 项；待办数量不是失败维度数。', [pending]),
  }
})

function buildAiRepairAction(item = {}) {
  // 「需要关注的维度」已与本体待办中心同口径：条目来自待办中心时，
  // 「AI 修复」改走待办中心的精确动作路由（按 issue_kind 选择正确的模块/动作），
  // 不再用建模报告自己的 repair_ontology_model 一刀切。
  if (item.todoItem) {
    return {
      key: 'governance_todo_ai',
      label: t('AI 处理'),
      todoItem: item.todoItem,
    }
  }
  return {
    key: 'quick_repair_modeling_dimension',
    label: t('AI 修复'),
    dimension: {
      title: item.title || '',
      summary: item.detail || '',
    },
    issue: {
      title: item.title || '',
      detail: item.detail || '',
    },
    dimensionKey: item.dimensionKey || '',
  }
}
const assetMetrics = computed(() => (props.report.metrics || []).slice(0, 3))
const validationMetrics = computed(() => (props.report.metrics || []).slice(3))
function evidenceText(evidence) {
  return (Array.isArray(evidence) ? evidence : [evidence]).map(value => typeof value === 'string' ? value : value?.label || value?.detail || value?.source_ref || '').filter(Boolean).join('；')
}
const principleComplianceGroups = computed(() => props.report.principleCompliance.groups || [])
const healthDimensions = computed(() => props.report.healthDimensions || [])
const dimensionSections = computed(() => props.report.dimensionSections || [])
const radarCenter = { x: 140, y: 120 }
const radarRadius = 82
const radarGridRatios = [0.25, 0.5, 0.75, 1]
const detailTabs = computed(() => [
  { key: 'overview', label: t('总览'), count: props.report.overviewActions?.length || 0 },
  ...healthDimensions.value.map(item => ({ key: item.key, label: item.label, count: item.inventoryOnly ? null : item.score })),
])
const activeDimensionSection = computed(() => dimensionSections.value.find(item => item.key === activeDetailTab.value) || null)
const radarAxisPoints = computed(() => buildRadarPoints(healthDimensions.value, radarRadius))
const radarValuePoints = computed(() => buildRadarPoints(
  healthDimensions.value,
  radarRadius,
  item => Math.max(0, Math.min(100, Number(item.score) || 0)) / 100,
).filter((_, index) => healthDimensions.value[index].score != null && !healthDimensions.value[index].inventoryOnly))
const radarPolygonPoints = computed(() => formatRadarPoints(radarValuePoints.value))
const radarGridPoints = computed(() => radarGridRatios.map(ratio => formatRadarPoints(buildRadarPoints(healthDimensions.value, radarRadius * ratio))))
const radarLabelPoints = computed(() => buildRadarPoints(healthDimensions.value, radarRadius + 22).map((point, index) => ({
  ...point,
  text: healthDimensions.value[index]?.label || '',
  anchor: point.x < radarCenter.x - 8 ? 'end' : point.x > radarCenter.x + 8 ? 'start' : 'middle',
})))

function buildRadarPoints(items, radius, ratioResolver = () => 1) {
  const dimensions = items.length ? items : [{ label: '' }, { label: '' }, { label: '' }, { label: '' }, { label: '' }]
  const total = dimensions.length
  return dimensions.map((item, index) => {
    const angle = -Math.PI / 2 + (Math.PI * 2 * index) / total
    const ratio = ratioResolver(item, index)
    return {
      x: Number((radarCenter.x + Math.cos(angle) * radius * ratio).toFixed(2)),
      y: Number((radarCenter.y + Math.sin(angle) * radius * ratio).toFixed(2)),
    }
  })
}

function formatRadarPoints(points) {
  return points.map(point => `${point.x},${point.y}`).join(' ')
}

function activateDimension(key) {
  activeDetailTab.value = key || 'overview'
}
</script>

<style scoped>
.modeling-report-panel {
  min-width: 0;
  height: 100%;
  margin-top: 10px;
}

.report-layout {
  min-height: 0;
  height: 100%;
  display: grid;
  grid-template-columns: minmax(320px, 0.38fr) minmax(0, 1fr);
  gap: 12px;
}

.report-summary-column,
.report-detail-column {
  min-width: 0;
  min-height: 0;
}

.report-summary-column {
  display: grid;
  align-content: start;
  gap: 10px;
}

.report-detail-column {
  display: grid;
  align-content: start;
  gap: 10px;
}

.modeling-report-verdict {
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.modeling-report-verdict--success { border-color: #16a34a; }
.modeling-report-verdict--warning { border-color: #d97706; }
.modeling-report-verdict--danger { border-color: #dc2626; }

.modeling-report-verdict-copy {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.modeling-report-verdict-copy strong {
  color: #0f172a;
  font-size: 13px;
  line-height: 20px;
}

.modeling-report-verdict-copy span {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.modeling-report-verdict-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
}

.report-verdict,
.report-block,
.report-detail-panel {
  min-width: 0;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.report-verdict {
  display: grid;
  grid-template-columns: 92px minmax(0, 1fr);
  gap: 12px;
  align-items: center;
  padding: 12px;
}

.health-pill {
  width: 84px;
  min-height: 84px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  padding: 8px;
  border-radius: 8px;
  background: #fef3c7;
  color: #b45309;
}

.health-pill--neutral {
  background: #f1f5f9;
  color: #475569;
}

.health-pill--good {
  background: #dcfce7;
  color: #15803d;
}

.health-pill--ok {
  background: #dbeafe;
  color: #2563eb;
}

.health-pill span {
  color: currentColor;
  font-size: 11px;
  font-weight: 700;
  line-height: 15px;
  opacity: .86;
}

.health-pill strong {
  color: currentColor;
  font-size: 22px;
  line-height: 26px;
  white-space: nowrap;
}

.health-pill em {
  min-height: 19px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 7px;
  border-radius: 999px;
  background: rgba(255, 255, 255, .72);
  color: currentColor;
  font-size: 11px;
  font-style: normal;
  font-weight: 700;
  line-height: 18px;
  white-space: nowrap;
}

.report-summary-main {
  min-width: 0;
  display: grid;
  gap: 5px;
}

.report-kicker,
.section-title span,
.metric-row span,
.metric-row em,
.evidence-row span,
.question-counts span,
.validation-metrics span,
.validation-metrics em,
.pane-title span,
.decision-row span,
.decision-section-title span,
.recommendation-list span {
  color: #64748b;
  font-size: 12px;
}

.report-summary-main > strong {
  color: #0f172a;
  font-size: 16px;
  line-height: 22px;
}

.report-summary-main p,
.report-block p,
.report-detail-pane p {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.6;
}

.report-block {
  padding: 12px;
}

.health-radar-card {
  display: grid;
  gap: 10px;
}

.health-radar-body {
  min-width: 0;
  min-height: 280px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.health-radar-body.empty {
  min-height: 48px;
}

.health-radar-svg {
  width: min(100%, 330px);
  max-height: 270px;
  aspect-ratio: 7 / 6;
  display: block;
}

.health-radar-grid polygon {
  fill: none;
  stroke: #e2e8f0;
  stroke-width: 1;
}

.health-radar-axis line {
  stroke: #e2e8f0;
  stroke-width: 1;
}

.health-radar-area {
  fill: rgba(79, 70, 229, .18);
  stroke: #4f46e5;
  stroke-width: 2;
}

.health-radar-svg circle {
  fill: #4f46e5;
  stroke: #fff;
  stroke-width: 1.5;
}

.health-radar-svg text {
  fill: #64748b;
  font-size: 11px;
  font-weight: 650;
}

.section-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}

.section-title strong,
.pane-title strong,
.principle-row strong,
.decision-row strong,
.decision-section-title strong,
.recommendation-list strong,
.metric-row strong,
.evidence-row strong,
.validation-metrics strong {
  color: #0f172a;
}

.section-title strong,
.pane-title strong,
.principle-row strong,
.decision-row strong,
.decision-section-title strong,
.recommendation-list strong {
  font-size: 13px;
}

.metric-stack,
.evidence-list,
.action-list,
.principle-list,
.decision-list,
.risk-list,
.recommendation-list,
.principle-compliance-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.metric-row {
  min-height: 42px;
  display: grid;
  grid-template-columns: minmax(70px, auto) minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8fafc;
}

.metric-row div {
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.metric-row strong {
  font-size: 16px;
  line-height: 20px;
}

.metric-row em {
  min-width: 0;
  overflow: hidden;
  font-style: normal;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.evidence-row {
  min-width: 0;
  min-height: 34px;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 10px;
  padding: 7px 9px;
  border-radius: 8px;
  background: #f8fafc;
}

.evidence-row strong {
  overflow: hidden;
  font-size: 13px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.question-bar {
  height: 9px;
  display: flex;
  overflow: hidden;
  border-radius: 999px;
  background: #e2e8f0;
}

.question-bar span {
  min-width: 4px;
}

.question-bar-ok {
  background: #22c55e;
}

.question-bar-partial {
  background: #f59e0b;
}

.question-bar-no {
  background: #ef4444;
}

.question-counts {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-top: 8px;
}

.validation-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 7px;
  margin-top: 11px;
}

.validation-metrics div {
  min-width: 0;
  padding: 8px;
  border-radius: 8px;
  background: #f8fafc;
}

.validation-metrics span,
.validation-metrics em,
.validation-metrics strong {
  display: block;
}

.validation-metrics strong {
  margin-top: 2px;
  font-size: 15px;
}

.validation-metrics em {
  margin-top: 2px;
  overflow: hidden;
  font-style: normal;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.report-detail-panel {
  min-height: 0;
  height: 100%;
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  overflow: hidden;
}

.report-detail-head {
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px;
  border-bottom: 1px solid #e2e8f0;
}

.report-regenerate-btn {
  flex: 0 0 auto;
  height: 30px;
  border-color: #c7d2fe;
  border-radius: 8px;
  color: #4f46e5;
  font-size: 12px;
  font-weight: 650;
  background: #fff;
}

.report-regenerate-btn:hover,
.report-regenerate-btn:focus {
  border-color: #818cf8;
  color: #4338ca;
  background: #eef2ff;
}

.report-detail-tabs {
  min-width: 0;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px;
  border-radius: 8px;
  background: #f8fafc;
}

.report-detail-tabs button {
  height: 28px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 10px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: #64748b;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all .14s ease;
  white-space: nowrap;
}

.report-detail-tabs button.active {
  background: #fff;
  color: #4f46e5;
  box-shadow: 0 1px 4px rgba(15, 23, 42, .08);
}

.report-detail-tabs button span {
  color: inherit;
  font-size: 12px;
  font-weight: 700;
}

.report-detail-pane {
  min-height: 0;
  overflow: auto;
  display: grid;
  align-content: start;
  gap: 10px;
  padding: 12px;
}

.pane-title {
  min-width: 0;
  display: grid;
  gap: 3px;
}

.report-overview-pane,
.dimension-detail-pane {
  gap: 12px;
}

.overview-health-list {
  min-width: 0;
  display: grid;
  overflow: hidden;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.overview-health-row {
  position: relative;
  min-width: 0;
  /* 用户 2026-09-30：总览原来行高 46px、分数 17px，整体偏大偏空 ⇒ 收紧到系统常用的 12/13px 正文级。 */
  min-height: 38px;
  display: grid;
  grid-template-columns: 76px 84px minmax(110px, 0.36fr) minmax(0, 1fr);
  gap: 10px;
  align-items: center;
  padding: 6px 10px;
  border: 0;
  border-bottom: 1px solid #eef2f7;
  background: #fff;
  cursor: pointer;
  text-align: left;
  transition: background .16s ease;
}

.overview-health-row:last-child {
  border-bottom: 0;
}

.overview-health-row:hover {
  background: #f8fafc;
}

.overview-health-label,
.overview-health-progress em,
.overview-health-basis,
.dimension-card-head span,
.dimension-score-card span,
.dimension-score-card p,
.dimension-action-row span,
.dimension-fact-list span,
.dimension-fact-list em,
.dimension-issue-list p {
  color: #64748b;
  font-size: 12px;
  font-style: normal;
  line-height: 1.5;
}

.overview-health-label {
  color: #334155;
  font-weight: 600;
}

.overview-health-score {
  color: #0f172a;
  font-size: 13px;
  font-weight: 650;
  line-height: 18px;
  text-align: right;
  white-space: nowrap;
}

.overview-health-progress {
  min-width: 0;
  display: grid;
  gap: 4px;
}

.overview-health-progress i {
  height: 6px;
  overflow: hidden;
  border-radius: 999px;
  background: #e2e8f0;
}

.overview-health-progress b {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: #6366f1;
}

.overview-health-progress em,
.overview-health-basis {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  overflow-wrap: anywhere;
}

.dimension-score-card,
.dimension-detail-card,
.evidence-completeness-card {
  min-width: 0;
  display: grid;
  gap: 10px;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.dimension-score-card {
  grid-template-columns: 112px minmax(0, 1fr);
  align-items: center;
  border-color: #c7d2fe;
  background: #f8faff;
}

.dimension-score-card div {
  display: grid;
  gap: 2px;
}

.dimension-score-card strong {
  color: #4f46e5;
  font-size: 28px;
  line-height: 32px;
}

.dimension-score-card p {
  margin: 0;
  overflow-wrap: anywhere;
}

.dimension-card-head {
  min-width: 0;
  display: flex;
  justify-content: space-between;
  gap: 10px;
}

.dimension-card-head strong,
.dimension-action-row strong,
.dimension-fact-list strong {
  color: #0f172a;
  font-size: 13px;
}

.dimension-fact-list {
  min-width: 0;
  display: grid;
  gap: 8px;
}

.evidence-completeness-grid {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 0.92fr) minmax(0, 1.08fr);
  gap: 10px;
  align-items: start;
}

.evidence-completeness-card {
  align-content: start;
}

.evidence-fact-list {
  align-content: start;
}

.industry-trace-card {
  grid-column: 1 / -1;
}

.industry-trace-list {
  display: grid;
  gap: 8px;
}

.industry-trace-row {
  min-width: 0;
  display: grid;
  grid-template-columns: 84px minmax(120px, .8fr) minmax(0, 1.4fr);
  gap: 10px;
  align-items: start;
  padding: 8px 0;
  border-bottom: 1px solid #edf2f7;
}

.industry-trace-row:last-child {
  border-bottom: 0;
}

.industry-trace-row span {
  color: #64748b;
  font-size: 12px;
  line-height: 20px;
}

.industry-trace-row strong {
  min-width: 0;
  color: #0f172a;
  font-size: 13px;
  font-weight: 700;
  line-height: 20px;
}

.industry-trace-row em {
  min-width: 0;
  color: #475569;
  font-size: 12px;
  font-style: normal;
  line-height: 20px;
}

.dimension-fact-list.compact {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}

.dimension-fact-list > div {
  min-width: 0;
  display: grid;
  gap: 3px;
  padding: 9px 10px;
  border-radius: 8px;
  background: #f8fafc;
}

.dimension-fact-list span,
.dimension-fact-list strong,
.dimension-fact-list em {
  min-width: 0;
  overflow-wrap: anywhere;
}

.dimension-issue-list,
.dimension-action-list {
  min-width: 0;
  display: grid;
  gap: 8px;
}

.dimension-issue-list p {
  margin: 0;
}

.dimension-issue-actions {
  display: flex;
  justify-content: flex-start;
  padding-top: 2px;
}

.dimension-issue-row {
  min-width: 0;
  padding: 10px;
  border-radius: 8px;
  color: #92400e;
  font-size: 12px;
  line-height: 1.55;
  background: #fff7ed;
}

.dimension-action-row {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 10px;
  align-items: center;
  padding: 10px;
  border: 1px solid #fed7aa;
  border-radius: 8px;
  background: #fffdf8;
}

.dimension-action-row--error,
.dimension-action-row--risk,
.dimension-action-row--critical {
  border-color: #fecaca;
  background: #fffafa;
}

.dimension-action-row--info,
.dimension-action-row--low {
  border-color: #bfdbfe;
  background: #eff6ff;
}

.dimension-action-row--good {
  border-color: #bbf7d0;
  background: #f0fdf4;
}

.dimension-action-row > div {
  min-width: 0;
  display: grid;
  gap: 3px;
}

.dimension-action-row button {
  height: 28px;
  padding: 0 10px;
  border: 1px solid #c7d2fe;
  border-radius: 7px;
  color: #4f46e5;
  font-size: 12px;
  font-weight: 650;
  background: #fff;
  cursor: pointer;
}

.dimension-repair-btn {
  justify-self: start;
}

.decision-section-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-top: 2px;
}

.decision-row {
  display: grid;
  grid-template-columns: 160px minmax(0, 1fr);
  align-items: start;
  gap: 3px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.decision-row span {
  line-height: 1.6;
}

.principle-row {
  display: grid;
  grid-template-columns: 58px minmax(0, 1fr);
  gap: 10px;
  align-items: center;
  padding: 9px 10px;
  border-radius: 8px;
  background: #f8fafc;
}

.principle-row > span {
  height: 22px;
  display: inline-grid;
  place-items: center;
  border-radius: 999px;
  background: #dcfce7;
  color: #15803d;
  font-size: 11px;
  font-weight: 700;
}

.principle-row.failed > span {
  background: #fef3c7;
  color: #b45309;
}

.principle-detail-rows {
  display: grid;
  gap: 8px;
}

.principle-row-main {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.principle-row-main strong {
  color: #334155;
  font-size: 12px;
}

.principle-row-main p {
  margin: 0;
  color: #64748b;
  font-size: 11px;
  line-height: 17px;
}

.principle-row-main em {
  color: #92400e;
  font-size: 11px;
  font-style: normal;
  line-height: 17px;
}

.principle-compliance-list {
  gap: 12px;
}

.principle-compliance-card {
  min-width: 0;
  display: grid;
  gap: 12px;
  padding: 14px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}

.principle-compliance-card--good {
  border-color: #c7ead4;
  background: #fbfffc;
}

.principle-compliance-card--risk {
  border-color: #fecaca;
  background: #fffafa;
}

.principle-compliance-card--unknown,
.principle-compliance-card--warn {
  border-color: #fed7aa;
  background: #fffdf8;
}

.principle-compliance-head {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 18px;
  align-items: start;
}

.principle-compliance-main {
  min-width: 0;
  display: grid;
  gap: 5px;
}

.principle-compliance-head strong {
  color: #0f172a;
  font-size: 13px;
}

.principle-compliance-head span {
  color: #64748b;
  font-size: 12px;
  line-height: 1.55;
}

.principle-compliance-main p {
  margin: 2px 0 0;
  color: #475569;
  font-size: 12px;
  line-height: 1.65;
}

.principle-compliance-metrics {
  min-width: 122px;
  display: grid;
  justify-items: end;
  gap: 2px;
  padding: 8px 10px;
  border: 1px solid rgba(129, 140, 248, 0.18);
  border-radius: 8px;
  background: rgba(248, 250, 255, 0.86);
}

.principle-compliance-metrics span,
.principle-compliance-metrics em {
  color: #64748b;
  font-size: 11px;
  font-style: normal;
  line-height: 15px;
}

.principle-compliance-metrics strong {
  color: #4f46e5;
  font-size: 21px;
  line-height: 25px;
}

.principle-compliance-issue-list {
  min-width: 0;
  display: grid;
  gap: 8px;
}

.principle-compliance-issue-row {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 12px;
  align-items: start;
  padding: 10px 12px;
  border: 1px solid #fed7aa;
  border-radius: 8px;
  background: #fffaf2;
}

.principle-compliance-issue-row--info,
.principle-compliance-issue-row--low {
  border-color: #bfdbfe;
  background: #f8fbff;
}

.principle-compliance-issue-row--error,
.principle-compliance-issue-row--risk,
.principle-compliance-issue-row--critical {
  border-color: #fecaca;
  background: #fffafa;
}

.principle-issue-main {
  min-width: 0;
  display: grid;
  gap: 6px;
}

.principle-issue-main strong {
  color: #0f172a;
  font-size: 13px;
}

.principle-issue-main p,
.principle-compliance-empty {
  margin: 0;
  color: #475569;
  font-size: 12px;
  line-height: 1.6;
}

.principle-issue-main dl {
  display: grid;
  gap: 5px;
  margin: 0;
}

.principle-issue-main dl > div {
  min-width: 0;
  display: grid;
  grid-template-columns: 86px minmax(0, 1fr);
  gap: 8px;
}

.principle-issue-main dt {
  color: #92400e;
  font-size: 12px;
  font-weight: 700;
}

.principle-issue-main dd {
  min-width: 0;
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.principle-issue-repair-btn {
  margin-top: 1px;
  border-color: #c7d2fe;
  color: #4f46e5;
  background: #fff;
}

@media (max-width: 1280px) {
  .report-layout {
    grid-template-columns: 1fr;
  }

  .report-detail-column {
    min-height: 520px;
  }
}

@media (max-width: 960px) {
  .report-verdict,
  .validation-metrics,
  .evidence-completeness-grid {
    grid-template-columns: 1fr;
  }

  .principle-compliance-head {
    grid-template-columns: 1fr;
  }

  .principle-compliance-metrics {
    justify-items: start;
    width: 100%;
  }

  .health-pill {
    width: 100%;
    min-height: 64px;
  }
}
</style>

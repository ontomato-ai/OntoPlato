<script setup>
import { computed, ref } from 'vue'
import { formatAppDateTime } from '@/utils/time.js'
import { t } from '@/i18n'

const props = defineProps({
  qualityScore: { type: Number, default: 0 },
  qualityLevel: { type: String, default: '' },
  qualityDesc: { type: String, default: '' },
  passedPrinciples: { type: Number, default: 0 },
  fieldCoveragePercent: { type: Number, default: 0 },
  mappedFieldCount: { type: Number, default: 0 },
  totalFieldCount: { type: Number, default: 0 },
  totalSourceTables: { type: Number, default: 0 },
  totalAttributes: { type: Number, default: 0 },
  classCount: { type: Number, default: 0 },
  mappingOverviewText: { type: String, default: '' },
  unmappedItems: { type: Array, default: () => [] },
  modelingReport: { type: Object, default: null },
  aiReasoning: { type: String, default: '' },
  aiStrengths: { type: Array, default: () => [] },
  aiWeaknesses: { type: Array, default: () => [] },
  aiSuggestions: { type: Array, default: () => [] },
  checkerResults: { type: Array, default: () => [] },
  passedChecks: { type: Array, default: () => [] },
  failedChecks: { type: Array, default: () => [] },
  qualityIteration: { type: Number, default: 0 },
  degraded: { type: Boolean, default: false },
})

defineEmits(['show-quality-detail', 'show-principles-detail'])

// ── computed (与原版相同) ──
const summary = computed(() => {
  const value = props.modelingReport?.summary
  if (value && typeof value === 'object' && !Array.isArray(value)) return value
  if (typeof value === 'string' && value.trim()) return { conclusion: value.trim() }
  return {}
})
const runContext = computed(() => props.modelingReport?.run_context || {})
const reportInputs = computed(() => props.modelingReport?.inputs || {})
const harnessTrace = computed(() => props.modelingReport?.harness_trace || {})
const sourceEvidenceSummary = computed(() => harnessTrace.value?.source_evidence_summary || {})
const sourceAnalysisSummary = computed(() => harnessTrace.value?.source_analysis_summary || {})
const knowledgeEvidenceSummary = computed(() => harnessTrace.value?.knowledge_evidence_summary || {})
const principleValidation = computed(() => props.modelingReport?.principle_validation || {})
const questionSupport = computed(() => props.modelingReport?.question_support || {})
const questionSummary = computed(() => questionSupport.value?.summary || {})
const identityAnalysis = computed(() => props.modelingReport?.identity_analysis || {})
const relationshipAnalysis = computed(() => props.modelingReport?.relationship_analysis || {})
const qualityDossier = computed(() => props.modelingReport?.quality_dossier || {})
const objectDecisions = computed(() => Array.isArray(props.modelingReport?.object_decisions) ? props.modelingReport.object_decisions : [])
const relationshipDecisions = computed(() => Array.isArray(props.modelingReport?.relationship_decisions) ? props.modelingReport.relationship_decisions : [])
const domainDecisions = computed(() => Array.isArray(props.modelingReport?.domain_decisions) ? props.modelingReport.domain_decisions : [])
const knowledgeItems = computed(() => Array.isArray(reportInputs.value?.knowledge_items) ? reportInputs.value.knowledge_items : [])
const evidenceLinkSummary = computed(() => props.modelingReport?.knowledge_evidence_links?.summary || {})

const classCount = computed(() => summary.value?.class_count ?? props.classCount)
const relationshipCount = computed(() => summary.value?.relationship_count ?? 0)
const isolatedObjectCount = computed(() => summary.value?.isolated_object_count ?? 0)
const averageRelationsPerClass = computed(() => {
  if (!classCount.value) return 0
  return Number((relationshipCount.value / classCount.value).toFixed(1))
})
const graphDensity = computed(() => {
  const nodes = classCount.value
  if (nodes <= 1) return 0
  return Number((relationshipCount.value / (nodes * (nodes - 1))).toFixed(2))
})

const questionTotal = computed(() => {
  const total = questionSummary.value?.total
  if (total !== undefined && total !== null) return total
  return (questionSummary.value?.answerable || 0) + questionPartialCount.value + (questionSummary.value?.not_answerable || 0)
})
const questionPartialCount = computed(() => questionSummary.value?.partially_answerable ?? questionSummary.value?.partial ?? 0)
const questionAnswerRate = computed(() => {
  if (!questionTotal.value) return null
  return Math.round(((questionSummary.value?.answerable || 0) / questionTotal.value) * 100)
})

const overallHealth = computed(() => {
  if (props.degraded) return { label: t('需关注'), tone: 'warn' }
  const score = Number(summary.value?.principle_score ?? props.qualityScore ?? 0)
  if (isolatedObjectCount.value > 0) return { label: t('良好，有孤立对象'), tone: 'warn' }
  if (score >= 90 && props.fieldCoveragePercent >= 90) return { label: t('良好'), tone: 'good' }
  if (score >= 75) return { label: t('可用'), tone: 'ok' }
  return { label: t('需优化'), tone: 'warn' }
})

const mergeDecisionSummary = computed(() => {
  const merged = objectDecisions.value.filter(item => (item.source_tables || []).length > 1)
  return { count: merged.length, examples: merged.slice(0, 5).map(item => `${item.alias || item.class_name} ← ${(item.source_tables || []).join(' + ')}`) }
})
const splitDecisionSummary = computed(() => {
  const tableToObjects = new Map()
  for (const item of objectDecisions.value) {
    for (const table of item.source_tables || []) {
      if (!table) continue
      const list = tableToObjects.get(table) || []
      list.push(item.alias || item.class_name)
      tableToObjects.set(table, list)
    }
  }
  const split = Array.from(tableToObjects.entries()).filter(([, objects]) => new Set(objects).size > 1)
  return { count: split.length, examples: split.slice(0, 5).map(([table, objects]) => `${table} → ${Array.from(new Set(objects)).join('、')}`) }
})
const embeddedAttributeSummary = computed(() => {
  const statusFields = sourceAnalysisSummary.value?.relationship_candidate_field_count ?? 0
  return {
    count: props.totalAttributes,
    unmapped: props.unmappedItems.length,
    signal: statusFields ? t('识别到 {0} 个疑似关联字段', [statusFields]) : t('未记录'),
  }
})

const principleScoreText = computed(() => {
  if (principleValidation.value?.status === 'not_run') return t('未校验')
  const score = summary.value?.principle_score
  return score === null || score === undefined ? t('未记录') : score
})
const principlePassText = computed(() => {
  if (principleValidation.value?.status === 'not_run') return t('未执行')
  const passed = principleValidation.value?.passed ?? 0
  const total = principleValidation.value?.scored_principles ?? principleValidation.value?.total_principles ?? 12
  return `${passed}/${total}`
})

const knowledgeEvidenceText = computed(() => {
  const sufficient = reportInputs.value?.knowledge_evidence_sufficient
  if (sufficient === true) return t('充分')
  if (sufficient === false) return t('不足')
  return t('未评估')
})
const knowledgeRetrievalModeText = computed(() => {
  const mode = reportInputs.value?.knowledge_retrieval_mode || knowledgeEvidenceSummary.value?.retrieval_mode
  const map = { none: t('未检索'), disabled: t('未启用'), exact: t('精确'), vector: t('向量'), semantic: t('语义'), hybrid: t('混合'), fallback: t('兜底') }
  return map[mode] || mode || '-'
})
const knowledgeOverview = computed(() => {
  const count = knowledgeEvidenceSummary.value?.knowledge_item_count ?? knowledgeItems.value.length
  return t('共 {0} 条，检索模式 {1}，依据{2}', [count || 0, knowledgeRetrievalModeText.value, knowledgeEvidenceText.value])
})

const runActionText = computed(() => {
  const map = {
    full_modeling: t('一键本体建模'),
    object_modeling: t('AI 识别本体'),
    domain_modeling: t('AI 分域'),
    relationship_modeling: t('重建关系'),
    question_validation: t('问题验证'),
    template_fusion: t('模板融合'),
    model_patch: t('模型变更'),
  }
  const focus = runContext.value?.modeling_focus || runContext.value?.action
  return map[focus] || focus || '-'
})
const runGeneratedAtText = computed(() => {
  const v = runContext.value?.generated_at
  if (!v) return '-'
  return formatAppDateTime(v, { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
})

const principleFocus = computed(() => {
  const results = Array.isArray(principleValidation.value?.results) ? principleValidation.value.results : []
  const failed = results.filter(item => item?.passed === false)
  if (failed.length) return failed.slice(0, 5).map(item => ({ principle: item.principle || t('原则'), detail: item.detail || item.issue || t('未记录') }))
  return []
})
const principlePassed = computed(() => {
  const results = Array.isArray(principleValidation.value?.results) ? principleValidation.value.results : []
  return results.filter(item => item?.passed === true)
})

const keyRiskItems = computed(() => {
  const reportedRisks = Array.isArray(qualityDossier.value?.risk_items) ? qualityDossier.value.risk_items : []
  const risks = reportedRisks
    .map(item => typeof item === 'string' ? { level: 'warn', text: item } : item)
    .filter(item => item?.text)
  if (reportInputs.value?.knowledge_evidence_sufficient === false) risks.push({ level: 'warn', text: t('知识依据不足：{0}', [reportInputs.value?.knowledge_insufficient_reason || t('未记录原因')]) })
  if (props.fieldCoveragePercent < 100) risks.push({ level: props.fieldCoveragePercent >= 80 ? 'warn' : 'error', text: t('字段映射覆盖 {0}%，{1} 个字段未映射', [props.fieldCoveragePercent, props.totalFieldCount - props.mappedFieldCount]) })
  if (isolatedObjectCount.value > 0) risks.push({ level: 'warn', text: t('{0} 个孤立对象，缺少业务关系', [isolatedObjectCount.value]) })
  const unresolvedIdentityCount = identityAnalysis.value?.unresolved_count ?? summary.value?.identity_unresolved_count ?? 0
  if (unresolvedIdentityCount > 0) risks.push({ level: 'error', text: t('{0} 个对象无稳定 ID，阻断后续同步', [unresolvedIdentityCount]) })
  if (graphDensity.value >= 0.3) risks.push({ level: 'warn', text: t('图谱密度 {0} 偏高，可能存在冗余关系', [graphDensity.value]) })
  if (!questionTotal.value) risks.push({ level: 'info', text: t('尚未配置业务问题样本') })
  return risks
})

const reportRecommendations = computed(() => {
  const items = qualityDossier.value?.recommendations
  return Array.isArray(items) ? items.filter(Boolean) : []
})

const identityHealthItems = computed(() => [
  t('已确定：{0}/{1} 个', [
    identityAnalysis.value?.resolved_count ?? summary.value?.identity_resolved_count ?? 0,
    identityAnalysis.value?.object_count ?? classCount.value,
  ]),
  t('联合唯一身份：{0} 个', [identityAnalysis.value?.composite_count ?? summary.value?.composite_identity_count ?? 0]),
  t('未解析：{0} 个', [identityAnalysis.value?.unresolved_count ?? summary.value?.identity_unresolved_count ?? 0]),
])

const relationshipHealthItems = computed(() => [
  t('平均每对象 {0} 条关系', [averageRelationsPerClass.value]),
  t('图谱密度 {0}', [graphDensity.value]),
  t('孤立对象 {0} 个', [isolatedObjectCount.value]),
  t('可生成关系数据 {0}/{1} 条', [relationshipAnalysis.value?.generation_rule_resolved_count || 0, relationshipCount.value]),
])

const knownDomains = computed(() => {
  const fromSummary = summary.value?.domains || summary.value?.domain_list || []
  const fromDecisions = domainDecisions.value.map(d => d.name || d.domain || d.label).filter(Boolean)
  return fromSummary.length ? fromSummary : fromDecisions
})

function compactList(values, limit = 3) {
  if (!Array.isArray(values)) return []
  return values
    .map(item => {
      if (typeof item === 'string') return item
      if (!item || typeof item !== 'object') return ''
      return item.title || item.name || item.principle || item.detail || item.evidence || item.description || ''
    })
    .filter(Boolean)
    .slice(0, limit)
}

function decisionLogic(item, fallback = t('AI 基于源结构、样本事实、知识依据和建模原则做出该决策。')) {
  return item?.decision_reason || item?.ai_decision_reason || item?.reason || item?.description || fallback
}

function relationshipRuleAvailable(item) {
  if (typeof item?.relationship_rule_available === 'boolean') return item.relationship_rule_available
  if (item?.relationship_rule_status) return item.relationship_rule_status === 'resolved'
  return Boolean(item?.relationship_rule && Object.keys(item.relationship_rule).length)
}

function relationshipMaterializationLabel(item) {
  if (item?.materializable === false) return t('当前不能生成数据')
  return relationshipRuleAvailable(item) ? t('可生成关系数据') : t('缺少连接规则')
}

const objectDecisionDetails = computed(() => objectDecisions.value.slice(0, 8).map(item => ({
  title: item.alias || item.class_alias || item.nickname || item.class_name || t('未命名对象'),
  subtitle: item.class_name || '',
  logic: decisionLogic(item, t('AI 判断该概念具备稳定身份、属性和业务追问价值，因此建模为业务对象。')),
  evidence: [
    ...(Array.isArray(item.source_tables) && item.source_tables.length ? [t('来源表：{0}', [item.source_tables.join('、')])] : []),
    ...(item.attribute_count !== undefined ? [t('属性数：{0}', [item.attribute_count])] : []),
    ...(item.identity_status ? [t('身份规则：{0}', [item.identity_status === 'resolved' ? t('已确定') : t('待补充')])] : []),
    ...compactList(item.evidence || item.ai_evidence || [], 2),
  ],
  principles: compactList(item.principles_applied || item.ai_principles || [], 4),
  confidence: item.confidence ?? item.ai_confidence,
})))

const relationshipDecisionDetails = computed(() => relationshipDecisions.value.slice(0, 8).map(item => ({
  title: t('{0} - {1} -> {2}', [item.source_class || '-', item.relation_name || item.edge_alias || item.edge_name || t('关系'), item.target_class || '-']),
  subtitle: relationshipMaterializationLabel(item),
  logic: decisionLogic(item, t('AI 判断该关系能支撑对象间的业务导航或高频问题路径，因此保留为关系。')),
  evidence: [
    ...((item.relationship_rule_available !== undefined || item.relationship_rule_status || item.relationship_rule) ? [t('连接规则：{0}', [relationshipRuleAvailable(item) ? t('已提供') : t('缺失')])] : []),
    ...compactList(item.evidence || item.ai_evidence || item.relationship_rule?.evidence || [], 4),
  ],
  principles: compactList(item.principles_applied || item.ai_principles || [], 4),
  confidence: item.confidence ?? item.ai_confidence,
})))

const domainDecisionDetails = computed(() => domainDecisions.value.slice(0, 6).map(item => ({
  title: item.domain_name || item.name || item.domain || t('未命名业务域'),
  subtitle: Array.isArray(item.class_names) ? t('{0} 个对象', [item.class_names.length]) : '',
  logic: decisionLogic(item, t('AI 按业务内聚度和域间低耦合原则划分该业务域。')),
  evidence: compactList(item.class_names || [], 6),
  principles: compactList(item.principles_applied || [], 4),
})))

// ── TOC ──
const activeSection = ref('s1')
const toc = [
  { id: 's1', num: '1', label: t('总览与关键指标') },
  { id: 's2', num: '2', label: t('输入依据') },
  { id: 's3', num: '3', label: t('对象建模') },
  { id: 's4', num: '4', label: t('属性建模') },
  { id: 's5', num: '5', label: t('关系建模') },
  { id: 's6', num: '6', label: t('原则遵守') },
  { id: 's7', num: '7', label: t('业务问题支撑') },
  { id: 's8', num: '8', label: t('风险与建议') },
  { id: 's9', num: '9', label: t('关键建模决策') },
]

function scrollTo(id) {
  activeSection.value = id
  const el = document.getElementById(id)
  if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

function formatKnowledgeItem(item) {
  if (!item) return '-'
  return item.title || item.term_name || item.name || item.description || item.summary || '-'
}
function formatTableList(tables) {
  if (!Array.isArray(tables) || !tables.length) return '-'
  const visible = tables.slice(0, 8)
  return visible.join('、') + (tables.length > visible.length ? t(' 等 {0} 张表', [tables.length]) : '')
}
</script>

<template>
  <div class="report-shell">
    <!-- ====== 空状态 ====== -->
    <div
      v-if="!modelingReport"
      class="empty-state-card"
    >
      <div class="empty-icon">
        <svg
          width="40"
          height="40"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.5"
        ><path d="M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2M9 5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2M9 5h6" /><line
          x1="9"
          y1="12"
          x2="15"
          y2="12"
        /><line
          x1="9"
          y1="16"
          x2="13"
          y2="16"
        /></svg>
      </div>
      <div class="empty-body">
        <h4>{{ $t('暂无模型健康档案') }}</h4>
        <p>{{ $t('完整建模或重大重构完成后会生成完整档案；AI 分域、重建关系、问题验证和映射检查会更新对应专项指标，不会覆盖完整报告。') }}</p>
      </div>
    </div>

    <template v-if="modelingReport">
      <!-- ====== 左侧目录 ====== -->
      <nav class="report-toc">
        <div class="toc-title"> {{ $t('目录') }} </div>
        <ul class="toc-list">
          <li
            v-for="item in toc"
            :key="item.id"
            :class="{ active: activeSection === item.id }"
            @click="scrollTo(item.id)"
          >
            <span class="toc-num">{{ item.num }}</span>
            <span class="toc-label">{{ item.label }}</span>
          </li>
        </ul>
      </nav>

      <!-- ====== 右侧报告正文 ====== -->
      <article class="report-body">
        <!-- 报告头 -->
        <header class="report-header">
          <p class="report-overline">
            Ontology Modeling Report
          </p>
          <h1 class="report-title"> {{ $t('本体模型健康档案') }} </h1>
          <div class="report-meta">
            <span>{{ runActionText }}</span>
            <span class="meta-dot">&middot;</span>
            <span>{{ runGeneratedAtText }}</span>
            <span class="meta-dot">&middot;</span>
            <span>{{ $t('会话 \u007b0\u007d', [runContext.conversation_id || '-']) }}</span>
            <span class="meta-dot">&middot;</span>
            <span
              class="health-tag"
              :class="overallHealth.tone"
            >{{ overallHealth.label }}</span>
          </div>
          <p class="report-summary">
            {{ modelingReport.methodology?.core_philosophy || summary?.executive_summary || $t('本体是认知工具，目标是让真实业务问题可导航。以下为本次建模的完整分析。') }}
          </p>
        </header>

        <hr class="section-divider">

        <!-- §1 总览 -->
        <section
          id="s1"
          class="report-section"
        >
          <h2 class="section-heading">
            <span class="section-num">1</span>{{ $t('总览与关键指标') }} </h2>
          <div class="metric-grid">
            <div class="metric-item">
              <span
                class="metric-value"
                :class="overallHealth.tone"
              >{{ overallHealth.label }}</span>
              <span class="metric-label">{{ $t('模型健康度') }}</span>
              <span
                class="metric-sub"
                :class="overallHealth.tone"
              >{{ overallHealth.tone === 'good' ? $t('状态良好') : overallHealth.tone === 'warn' ? $t('需关注') : $t('可用') }}</span>
            </div>
            <div class="metric-item">
              <span class="metric-value">{{ principleScoreText }}</span>
              <span class="metric-label">{{ $t('原则遵守') }}</span>
              <span class="metric-sub">{{ $t('\u007b0\u007d 通过', [principlePassText]) }}</span>
            </div>
            <div class="metric-item">
              <span class="metric-value">{{ questionAnswerRate === null ? '-' : questionAnswerRate + '%' }}</span>
              <span class="metric-label">{{ $t('业务问题可答') }}</span>
              <span class="metric-sub">{{ $t('\u007b0\u007d/\u007b1\u007d 题', [questionSummary.answerable || 0, questionTotal || 0]) }}</span>
            </div>
            <div class="metric-item">
              <span class="metric-value">{{ fieldCoveragePercent }}%</span>
              <span class="metric-label">{{ $t('源数据覆盖') }}</span>
              <span class="metric-sub">{{ $t('\u007b0\u007d/\u007b1\u007d 字段', [mappedFieldCount, totalFieldCount]) }}</span>
            </div>
            <div class="metric-item">
              <span class="metric-value">{{ classCount }}</span>
              <span class="metric-label">{{ $t('业务对象') }}</span>
              <span class="metric-sub">{{ $t('\u007b0\u007d 张源表组织', [totalSourceTables]) }}</span>
            </div>
            <div class="metric-item">
              <span class="metric-value">{{ relationshipCount }}</span>
              <span class="metric-label">{{ $t('关系') }}</span>
              <span class="metric-sub">{{ $t('平均 \u007b0\u007d 条/对象', [averageRelationsPerClass]) }}</span>
            </div>
          </div>
        </section>

        <hr class="section-divider">

        <!-- §2 输入依据 -->
        <section
          id="s2"
          class="report-section"
        >
          <h2 class="section-heading">
            <span class="section-num">2</span>{{ $t('输入依据') }} </h2>
          <table class="info-table">
            <tbody>
              <tr>
                <td class="info-key"> {{ $t('源表范围') }} </td><td class="info-val">
                  {{ formatTableList(sourceEvidenceSummary.selected_tables) }}
                </td>
              </tr>
              <tr>
                <td class="info-key"> {{ $t('样本数据') }} </td><td class="info-val">
                  {{ $t('\u007b0\u007d 行 · \u007b1\u007d', [sourceEvidenceSummary.sample_row_count || 0, sourceEvidenceSummary.storage_modes || $t('未记录')]) }}
                </td>
              </tr>
              <tr>
                <td class="info-key"> {{ $t('源数据分析') }} </td><td class="info-val"> {{ $t('扫描 \u007b0\u007d 张表，事实记录 \u007b1\u007d 张，疑似关联字段 \u007b2\u007d 个', [sourceAnalysisSummary.analyzed_table_count || 0, sourceAnalysisSummary.fact_like_table_count || 0, sourceAnalysisSummary.relationship_candidate_field_count || 0]) }} </td>
              </tr>
              <tr>
                <td class="info-key"> {{ $t('知识依据') }} </td><td class="info-val">
                  {{ knowledgeOverview }}
                </td>
              </tr>
              <tr v-if="reportInputs.knowledge_evidence_sufficient === false">
                <td class="info-key"> {{ $t('依据不足') }} </td><td class="info-val warn">
                  {{ reportInputs.knowledge_insufficient_reason || $t('未记录') }}
                </td>
              </tr>
            </tbody>
          </table>
          <p
            v-if="knowledgeItems.length"
            class="section-note"
          > {{ $t('引用知识：') }}<span
              v-for="(item, i) in knowledgeItems.slice(0, 6)"
              :key="i"
              class="inline-tag"
            >{{ formatKnowledgeItem(item) }}</span>
          </p>
        </section>

        <hr class="section-divider">

        <!-- §3 对象建模 -->
        <section
          id="s3"
          class="report-section"
        >
          <h2 class="section-heading">
            <span class="section-num">3</span>{{ $t('对象建模') }} </h2>
          <p class="section-lead"> {{ $t('从 \u007b0\u007d 张源表识别出', [sourceEvidenceSummary.source_count || totalSourceTables]) }} <strong>{{ classCount }}</strong> {{ $t('个业务对象。') }} </p>
          <div class="subsection">
            <h4 class="subsection-heading"> {{ $t('身份解析') }} </h4>
            <ul class="bullet-list">
              <li
                v-for="item in identityHealthItems"
                :key="item"
              >
                {{ item }}
              </li>
            </ul>
          </div>
          <div
            v-if="mergeDecisionSummary.count || splitDecisionSummary.count"
            class="subsection"
          >
            <h4 class="subsection-heading"> {{ $t('表-对象变换') }} </h4>
            <table
              v-if="mergeDecisionSummary.count"
              class="info-table"
            >
              <tbody>
                <tr
                  v-for="(ex, i) in mergeDecisionSummary.examples"
                  :key="'m'+i"
                >
                  <td class="info-key"> {{ $t('表合并 \u007b0\u007d', [i + 1]) }}
                  </td><td class="info-val">
                    {{ ex }}
                  </td>
                </tr>
              </tbody>
            </table>
            <table
              v-if="splitDecisionSummary.count"
              class="info-table"
              style="margin-top:10px"
            >
              <tbody>
                <tr
                  v-for="(ex, i) in splitDecisionSummary.examples"
                  :key="'s'+i"
                >
                  <td class="info-key"> {{ $t('表拆分 \u007b0\u007d', [i + 1]) }}
                  </td><td class="info-val">
                    {{ ex }}
                  </td>
                </tr>
              </tbody>
            </table>
            <p
              v-if="!mergeDecisionSummary.count && !splitDecisionSummary.count"
              class="section-note"
            > {{ $t('本次建模未触发表合并或表拆分。') }} </p>
          </div>
        </section>

        <hr class="section-divider">

        <!-- §4 属性建模 -->
        <section
          id="s4"
          class="report-section"
        >
          <h2 class="section-heading">
            <span class="section-num">4</span>{{ $t('属性建模') }} </h2>
          <p class="section-lead"> {{ $t('共') }} <strong>{{ totalAttributes }}</strong> {{ $t('个属性，其中已绑定源字段的属性占') }} <strong>{{ fieldCoveragePercent }}%</strong>（{{ mappedFieldCount }}/{{ totalFieldCount }}）{{ $t('。注：这是属性维度；源字段维度（已映射源字段/源字段总数）见字段覆盖面板。') }}
          </p>
          <table class="info-table">
            <tbody>
              <tr>
                <td class="info-key"> {{ $t('属性总数') }} </td><td class="info-val">
                  {{ totalAttributes }}
                </td>
              </tr>
              <tr>
                <td class="info-key"> {{ $t('已映射字段') }} </td><td class="info-val">
                  {{ mappedFieldCount }} / {{ totalFieldCount }}
                </td>
              </tr>
              <tr>
                <td class="info-key"> {{ $t('待映射') }} </td><td class="info-val">
                  {{ $t('\u007b0\u007d 个字段', [totalFieldCount - mappedFieldCount]) }} </td>
              </tr>
              <tr>
                <td class="info-key"> {{ $t('属性内嵌') }} </td><td class="info-val"> {{ $t('状态/类型/枚举字段优先内嵌为属性；\u007b0\u007d', [embeddedAttributeSummary.signal]) }}
                </td>
              </tr>
            </tbody>
          </table>
          <p class="section-note"> {{ $t('详细字段映射信息请在「字段映射」页查看和编辑。') }} </p>
        </section>

        <hr class="section-divider">

        <!-- §5 关系建模 -->
        <section
          id="s5"
          class="report-section"
        >
          <h2 class="section-heading">
            <span class="section-num">5</span>{{ $t('关系建模') }} </h2>
          <p class="section-lead"> {{ $t('识别') }} <strong>{{ relationshipCount }}</strong> {{ $t('条关系，每对象平均 \u007b0\u007d 条，图谱密度 \u007b1\u007d。', [averageRelationsPerClass, graphDensity]) }} </p>
          <ul class="bullet-list">
            <li
              v-for="item in relationshipHealthItems"
              :key="item"
            >
              {{ item }}
            </li>
          </ul>
          <p
            v-if="sourceAnalysisSummary.relationship_candidate_field_count"
            class="section-note"
          > {{ $t('推断出来的外键候选字段 \u007b0\u007d 个，通过值匹配发现 \u007b1\u007d 个。', [sourceAnalysisSummary.relationship_candidate_field_count, sourceAnalysisSummary.cross_table_value_match_count || 0]) }} </p>
        </section>

        <hr class="section-divider">

        <!-- §6 原则遵守 -->
        <section
          id="s6"
          class="report-section"
        >
          <h2 class="section-heading">
            <span class="section-num">6</span>{{ $t('原则遵守') }} </h2>
          <p class="section-lead"> {{ $t('12 条本体建模原则校验：') }}<strong>{{ principlePassText }}</strong> {{ $t('通过，得分') }} <strong>{{ principleScoreText }}</strong>。
          </p>
          <div
            v-if="principleFocus.length"
            class="subsection"
          >
            <h4 class="subsection-heading"> {{ $t('未通过') }} </h4>
            <table class="info-table">
              <tbody>
                <tr
                  v-for="(item, i) in principleFocus"
                  :key="i"
                >
                  <td class="info-key">
                    {{ item.principle }}
                  </td><td class="info-val warn">
                    {{ item.detail }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div
            v-if="principlePassed.length"
            class="subsection"
          >
            <h4 class="subsection-heading"> {{ $t('已通过（\u007b0\u007d 条）', [principlePassed.length]) }} </h4>
            <p class="section-note">
              {{ principlePassed.map(p => p.principle || p.name).filter(Boolean).join('、') }}
            </p>
          </div>
          <p
            v-if="principleValidation.status === 'pass' && !principleFocus.length"
            class="section-note"
          > {{ $t('本次参与计分的原则均通过。') }} </p>
        </section>

        <hr class="section-divider">

        <!-- §7 业务问题支撑 -->
        <section
          id="s7"
          class="report-section"
        >
          <h2 class="section-heading">
            <span class="section-num">7</span>{{ $t('业务问题支撑') }} </h2>
          <div class="question-bar">
            <div class="qblock qblock--ok">
              <span class="qblock-num">{{ questionSummary.answerable || 0 }}</span><span class="qblock-label">{{ $t('可回答') }}</span>
            </div>
            <div class="qblock qblock--partial">
              <span class="qblock-num">{{ questionPartialCount }}</span><span class="qblock-label">{{ $t('部分可答') }}</span>
            </div>
            <div class="qblock qblock--no">
              <span class="qblock-num">{{ questionSummary.not_answerable || 0 }}</span><span class="qblock-label">{{ $t('不可回答') }}</span>
            </div>
          </div>
          <p
            v-if="questionTotal"
            class="section-note"
          > {{ $t('回答率 \u007b0\u007d%（\u007b1\u007d/\u007b2\u007d）。详细验证结果请在「问题验证」页查看。', [questionAnswerRate, questionSummary.answerable || 0, questionTotal]) }} </p>
          <p
            v-else
            class="section-note"
          > {{ $t('尚未配置业务问题验证样本。') }} </p>
        </section>

        <hr class="section-divider">

        <!-- §8 风险与建议 -->
        <section
          id="s8"
          class="report-section"
        >
          <h2 class="section-heading">
            <span class="section-num">8</span>{{ $t('风险与建议') }} </h2>
          <div
            v-if="keyRiskItems.length"
            class="risk-list"
          >
            <div
              v-for="(item, i) in keyRiskItems"
              :key="i"
              class="risk-item"
              :class="item.level"
            >
              <span class="risk-dot" />
              {{ item.text }}
            </div>
          </div>
          <p
            v-else
            class="section-note"
          > {{ $t('未发现阻断性风险，可继续查看并按需调整。') }} </p>

          <div
            v-if="aiSuggestions.length || reportRecommendations.length"
            class="subsection"
            style="margin-top:24px"
          >
            <h4 class="subsection-heading"> {{ $t('AI 改进建议') }} </h4>
            <ul class="bullet-list">
              <li
                v-for="(s, i) in [...reportRecommendations, ...aiSuggestions]"
                :key="i"
              >
                {{ s }}
              </li>
            </ul>
          </div>
        </section>

        <hr class="section-divider">

        <!-- §9 关键建模决策 -->
        <section
          id="s9"
          class="report-section"
        >
          <h2 class="section-heading">
            <span class="section-num">9</span>{{ $t('关键建模决策') }} </h2>
          <div class="decision-list">
            <div class="decision-item">
              <div class="decision-icon decision-icon--merge">
                <svg
                  width="18"
                  height="18"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                ><rect
                  x="3"
                  y="3"
                  width="8"
                  height="8"
                  rx="1"
                /><rect
                  x="13"
                  y="13"
                  width="8"
                  height="8"
                  rx="1"
                /><line
                  x1="7"
                  y1="11"
                  x2="7"
                  y2="13"
                /><line
                  x1="17"
                  y1="11"
                  x2="17"
                  y2="13"
                /></svg>
              </div>
              <div class="decision-body">
                <h4>{{ $t('表合并') }} <span class="decision-count">{{ mergeDecisionSummary.count }}</span></h4>
                <p v-if="mergeDecisionSummary.count">
                  {{ mergeDecisionSummary.examples.join('；') }}
                </p>
                <p v-else> {{ $t('本次建模未触发多表合并。') }} </p>
              </div>
            </div>
            <div class="decision-item">
              <div class="decision-icon decision-icon--split">
                <svg
                  width="18"
                  height="18"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                ><rect
                  x="3"
                  y="3"
                  width="8"
                  height="8"
                  rx="1"
                /><rect
                  x="13"
                  y="3"
                  width="8"
                  height="8"
                  rx="1"
                /><rect
                  x="8"
                  y="13"
                  width="8"
                  height="8"
                  rx="1"
                /></svg>
              </div>
              <div class="decision-body">
                <h4>{{ $t('表拆分') }} <span class="decision-count">{{ splitDecisionSummary.count }}</span></h4>
                <p v-if="splitDecisionSummary.count">
                  {{ splitDecisionSummary.examples.join('；') }}
                </p>
                <p v-else> {{ $t('未触发一表拆分多对象。') }} </p>
              </div>
            </div>
            <div class="decision-item">
              <div class="decision-icon decision-icon--embed">
                <svg
                  width="18"
                  height="18"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                ><rect
                  x="3"
                  y="3"
                  width="18"
                  height="18"
                  rx="2"
                /><line
                  x1="7"
                  y1="8"
                  x2="17"
                  y2="8"
                /><line
                  x1="7"
                  y1="12"
                  x2="17"
                  y2="12"
                /><line
                  x1="7"
                  y1="16"
                  x2="12"
                  y2="16"
                /></svg>
              </div>
              <div class="decision-body">
                <h4>{{ $t('属性内嵌') }}</h4>
                <p>{{ $t('\u007b0\u007d 个属性，\u007b1\u007d 个待补映射。\u007b2\u007d。', [embeddedAttributeSummary.count, embeddedAttributeSummary.unmapped, embeddedAttributeSummary.signal]) }}</p>
              </div>
            </div>
            <div class="decision-item">
              <div class="decision-icon decision-icon--domain">
                <svg
                  width="18"
                  height="18"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2"
                ><rect
                  x="2"
                  y="3"
                  width="20"
                  height="14"
                  rx="2"
                /><line
                  x1="8"
                  y1="21"
                  x2="16"
                  y2="21"
                /><line
                  x1="12"
                  y1="17"
                  x2="12"
                  y2="21"
                /></svg>
              </div>
              <div class="decision-body">
                <h4>{{ $t('业务域') }} <span class="decision-count">{{ knownDomains.length }}</span></h4>
                <p v-if="knownDomains.length">
                  {{ knownDomains.join('、') }}
                </p>
                <p v-else> {{ $t('未划分业务域。') }} </p>
              </div>
            </div>
          </div>

          <div
            v-if="objectDecisionDetails.length"
            class="decision-detail-section"
          >
            <h4 class="subsection-heading"> {{ $t('对象决策') }} </h4>
            <div class="decision-detail-list">
              <div
                v-for="(detail, i) in objectDecisionDetails"
                :key="'object-decision-' + i"
                class="decision-detail-row"
              >
                <div class="decision-detail-head">
                  <div>
                    <h5 class="decision-detail-title">
                      {{ detail.title }}
                    </h5>
                    <p
                      v-if="detail.subtitle && detail.subtitle !== detail.title"
                      class="decision-detail-meta"
                    >
                      {{ detail.subtitle }}
                    </p>
                  </div>
                  <span
                    v-if="detail.confidence !== undefined && detail.confidence !== null"
                    class="decision-confidence"
                  >{{ $t('置信度 \u007b0\u007d', [detail.confidence]) }}</span>
                </div>
                <div class="decision-detail-block">
                  <span class="decision-detail-label">{{ $t('决策逻辑') }}</span>
                  <p>{{ detail.logic }}</p>
                </div>
                <div
                  v-if="detail.evidence.length"
                  class="decision-detail-block"
                >
                  <span class="decision-detail-label">{{ $t('关键依据') }}</span>
                  <div class="decision-detail-tags">
                    <span
                      v-for="(item, j) in detail.evidence"
                      :key="'object-evidence-' + i + '-' + j"
                      class="decision-chip"
                    >{{ item }}</span>
                  </div>
                </div>
                <div
                  v-if="detail.principles.length"
                  class="decision-detail-block"
                >
                  <span class="decision-detail-label">{{ $t('遵循原则') }}</span>
                  <div class="decision-detail-tags">
                    <span
                      v-for="(item, j) in detail.principles"
                      :key="'object-principle-' + i + '-' + j"
                      class="decision-chip decision-chip--principle"
                    >{{ item }}</span>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div
            v-if="relationshipDecisionDetails.length"
            class="decision-detail-section"
          >
            <h4 class="subsection-heading"> {{ $t('关系决策') }} </h4>
            <div class="decision-detail-list">
              <div
                v-for="(detail, i) in relationshipDecisionDetails"
                :key="'relationship-decision-' + i"
                class="decision-detail-row"
              >
                <div class="decision-detail-head">
                  <div>
                    <h5 class="decision-detail-title">
                      {{ detail.title }}
                    </h5>
                    <p
                      v-if="detail.subtitle"
                      class="decision-detail-meta"
                    >
                      {{ detail.subtitle }}
                    </p>
                  </div>
                  <span
                    v-if="detail.confidence !== undefined && detail.confidence !== null"
                    class="decision-confidence"
                  >{{ $t('置信度 \u007b0\u007d', [detail.confidence]) }}</span>
                </div>
                <div class="decision-detail-block">
                  <span class="decision-detail-label">{{ $t('决策逻辑') }}</span>
                  <p>{{ detail.logic }}</p>
                </div>
                <div
                  v-if="detail.evidence.length"
                  class="decision-detail-block"
                >
                  <span class="decision-detail-label">{{ $t('关键依据') }}</span>
                  <div class="decision-detail-tags">
                    <span
                      v-for="(item, j) in detail.evidence"
                      :key="'relationship-evidence-' + i + '-' + j"
                      class="decision-chip"
                    >{{ item }}</span>
                  </div>
                </div>
                <div
                  v-if="detail.principles.length"
                  class="decision-detail-block"
                >
                  <span class="decision-detail-label">{{ $t('遵循原则') }}</span>
                  <div class="decision-detail-tags">
                    <span
                      v-for="(item, j) in detail.principles"
                      :key="'relationship-principle-' + i + '-' + j"
                      class="decision-chip decision-chip--principle"
                    >{{ item }}</span>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div
            v-if="domainDecisionDetails.length"
            class="decision-detail-section"
          >
            <h4 class="subsection-heading"> {{ $t('业务域决策') }} </h4>
            <div class="decision-detail-list">
              <div
                v-for="(detail, i) in domainDecisionDetails"
                :key="'domain-decision-' + i"
                class="decision-detail-row"
              >
                <div class="decision-detail-head">
                  <div>
                    <h5 class="decision-detail-title">
                      {{ detail.title }}
                    </h5>
                    <p
                      v-if="detail.subtitle"
                      class="decision-detail-meta"
                    >
                      {{ detail.subtitle }}
                    </p>
                  </div>
                </div>
                <div class="decision-detail-block">
                  <span class="decision-detail-label">{{ $t('决策逻辑') }}</span>
                  <p>{{ detail.logic }}</p>
                </div>
                <div
                  v-if="detail.evidence.length"
                  class="decision-detail-block"
                >
                  <span class="decision-detail-label">{{ $t('关键依据') }}</span>
                  <div class="decision-detail-tags">
                    <span
                      v-for="(item, j) in detail.evidence"
                      :key="'domain-evidence-' + i + '-' + j"
                      class="decision-chip"
                    >{{ item }}</span>
                  </div>
                </div>
                <div
                  v-if="detail.principles.length"
                  class="decision-detail-block"
                >
                  <span class="decision-detail-label">{{ $t('遵循原则') }}</span>
                  <div class="decision-detail-tags">
                    <span
                      v-for="(item, j) in detail.principles"
                      :key="'domain-principle-' + i + '-' + j"
                      class="decision-chip decision-chip--principle"
                    >{{ item }}</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        <!-- 附录：质检 -->
        <template v-if="qualityScore > 0 || aiReasoning || checkerResults.length">
          <hr class="section-divider">
          <section class="report-section">
            <h2 class="section-heading section-heading--appendix"> {{ $t('附录：质量校验详情') }} </h2>
            <table class="info-table">
              <tbody>
                <tr v-if="qualityScore > 0">
                  <td class="info-key"> {{ $t('质量评分') }} </td><td class="info-val">
                    <strong>{{ qualityScore }}</strong> &middot; {{ qualityDesc || qualityLevel }}
                  </td>
                </tr>
                <tr v-if="aiReasoning">
                  <td class="info-key"> {{ $t('AI 校验') }} </td><td class="info-val">
                    {{ aiReasoning }}
                  </td>
                </tr>
                <tr v-if="checkerResults.length">
                  <td class="info-key"> {{ $t('规则校验') }} </td><td class="info-val">
                    {{ $t('\u007b0\u007d 项，通过 \u007b1\u007d，未通过 \u007b2\u007d', [checkerResults.length, passedChecks.length, failedChecks.length]) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </section>
        </template>

        <!-- 报告尾 -->
        <footer class="report-footer">
          <p>{{ $t('本档案由最近完整建模报告、专项验证结果、质量发现和变更记录综合生成。建议结合图谱视图和字段映射页进行复核与微调。') }}</p>
        </footer>
      </article>
    </template>
  </div>
</template>

<style scoped>
/* ====== Shell ====== */
.report-shell {
  display: flex;
  justify-content: center;
  height: 100%;
  overflow: hidden;
  background: #f8fafc;
}

/* ====== 空状态 ====== */
.empty-state-card {
  display: flex;
  gap: 16px;
  align-items: flex-start;
  margin: 60px auto;
  padding: 40px 32px;
  max-width: 520px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(0,0,0,0.05);
}
.empty-icon {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 56px;
  height: 56px;
  border-radius: 8px;
  background: #eef2ff;
  color: #4f46e5;
}
.empty-body h4 { margin: 0 0 6px; color: #0f172a; font-size: 16px; font-weight: 600; }
.empty-body p { margin: 0; color: #475569; font-size: 13px; line-height: 1.7; }

/* ====== TOC ====== */
.report-toc {
  flex-shrink: 0;
  width: 200px;
  padding: 32px 16px 32px 24px;
  border-right: 1px solid #e2e8f0;
  background: transparent;
  overflow-y: auto;
}
.toc-title {
  margin-bottom: 14px;
  padding-left: 10px;
  color: #94a3b8;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.8px;
}
.toc-list { list-style: none; margin: 0; padding: 0; }
.toc-list li {
  display: flex;
  gap: 10px;
  align-items: center;
  padding: 6px 10px;
  border-radius: 6px;
  color: #64748b;
  font-size: 13px;
  cursor: pointer;
  transition: background .15s, color .15s;
}
.toc-list li:hover { background: #f1f5f9; color: #334155; }
.toc-list li.active { background: #eef2ff; color: #4f46e5; font-weight: 600; }
.toc-num {
  flex-shrink: 0;
  color: inherit;
  font-size: 12px;
  font-weight: 600;
  opacity: .6;
  min-width: 16px;
}
.toc-list li.active .toc-num { opacity: 1; }

/* ====== 报告正文 ====== */
.report-body {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  padding: 40px 56px 64px;
  max-width: 820px;
}

/* 报告头 */
.report-header { margin-bottom: 28px; }
.report-overline {
  margin: 0 0 6px;
  color: #4f46e5;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 1.5px;
}
.report-title {
  margin: 0 0 14px;
  color: #0f172a;
  font-size: 26px;
  font-weight: 700;
  line-height: 1.3;
}
.report-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  margin-bottom: 16px;
  color: #64748b;
  font-size: 13px;
}
.meta-dot { color: #cbd5e1; }
.health-tag {
  padding: 2px 10px;
  border-radius: 4px;
  font-size: 12px;
  font-weight: 600;
}
.health-tag.good { color: #059669; background: #d1fae5; }
.health-tag.ok   { color: #2563eb; background: #dbeafe; }
.health-tag.warn { color: #d97706; background: #fef3c7; }
.report-summary {
  margin: 0;
  color: #475569;
  font-size: 14px;
  line-height: 1.85;
}

/* 分隔线 */
.section-divider {
  border: none;
  border-top: 1px solid #e2e8f0;
  margin: 0 0 32px;
}

/* 章节 */
.report-section { margin-bottom: 36px; }
.section-heading {
  margin: 0 0 18px;
  padding-bottom: 10px;
  border-bottom: 1px solid #f1f5f9;
  color: #0f172a;
  font-size: 17px;
  font-weight: 700;
}
.section-heading .section-num {
  margin-right: 10px;
  color: #4f46e5;
  font-size: 15px;
  font-weight: 700;
}
.section-heading--appendix {
  border-bottom-color: transparent;
  color: #64748b;
  font-size: 15px;
}
.section-heading--appendix .section-num { color: #94a3b8; }
.section-lead {
  margin: 0 0 16px;
  color: #334155;
  font-size: 14px;
  line-height: 1.75;
}
.section-note {
  margin: 10px 0 0;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.6;
}

/* 子节 */
.subsection { margin-top: 18px; }
.subsection-heading {
  margin: 0 0 10px;
  color: #475569;
  font-size: 13px;
  font-weight: 600;
}

/* 指标网格 */
.metric-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
}
.metric-item {
  display: flex;
  flex-direction: column;
  padding: 16px 18px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(0,0,0,0.04);
}
.metric-value {
  color: #0f172a;
  font-size: 24px;
  font-weight: 700;
  line-height: 1.1;
}
.metric-value.good { color: #059669; }
.metric-value.ok   { color: #2563eb; }
.metric-value.warn { color: #d97706; }
.metric-label {
  margin-top: 6px;
  color: #94a3b8;
  font-size: 11px;
  font-weight: 500;
  letter-spacing: 0.3px;
}
.metric-sub {
  margin-top: 3px;
  color: #64748b;
  font-size: 12px;
}
.metric-sub.warn { color: #d97706; }

/* 信息表格 */
.info-table {
  width: 100%;
  border-collapse: collapse;
}
.info-table td {
  padding: 9px 14px;
  border-bottom: 1px solid #f1f5f9;
  vertical-align: top;
  font-size: 13px;
  line-height: 1.65;
}
.info-table tr:last-child td { border-bottom: none; }
.info-key {
  width: 96px;
  color: #94a3b8;
  font-weight: 500;
  white-space: nowrap;
}
.info-val { color: #1e293b; }
.info-val.warn { color: #d97706; }

/* 项目列表 */
.bullet-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.bullet-list li {
  position: relative;
  padding-left: 18px;
  color: #334155;
  font-size: 13px;
  line-height: 1.65;
}
.bullet-list li::before {
  content: '';
  position: absolute;
  left: 0;
  top: 8px;
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: #c7d2fe;
}

/* 内联标签 */
.inline-tag {
  display: inline-block;
  margin: 2px 4px;
  padding: 2px 8px;
  border: 1px solid #e0e7ff;
  border-radius: 4px;
  background: #eef2ff;
  color: #4f46e5;
  font-size: 11px;
}

/* 问题统计条 */
.question-bar {
  display: flex;
  gap: 12px;
  margin-bottom: 10px;
}
.qblock {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 16px 8px;
  border-radius: 8px;
}
.qblock--ok { background: #ecfdf5; }
.qblock--partial { background: #fffbeb; }
.qblock--no { background: #fef2f2; }
.qblock-num { font-size: 28px; font-weight: 700; line-height: 1.1; }
.qblock--ok .qblock-num { color: #059669; }
.qblock--partial .qblock-num { color: #d97706; }
.qblock--no .qblock-num { color: #dc2626; }
.qblock-label { margin-top: 3px; font-size: 11px; color: #64748b; }

/* 风险列表 */
.risk-list { display: flex; flex-direction: column; gap: 8px; }
.risk-item {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  padding: 12px 16px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  font-size: 13px;
  line-height: 1.65;
  color: #334155;
}
.risk-item.warn  { background: #fffbeb; color: #92400e; }
.risk-item.error { background: #fef2f2; color: #991b1b; }
.risk-item.info  { background: #eff6ff; color: #1e40af; }
.risk-dot {
  flex-shrink: 0;
  width: 6px;
  height: 6px;
  margin-top: 7px;
  border-radius: 50%;
  background: currentColor;
  opacity: .4;
}

/* 决策列表 */
.decision-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.decision-item {
  display: flex;
  gap: 14px;
  align-items: flex-start;
  padding: 18px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  box-shadow: 0 1px 2px rgba(0,0,0,0.04);
}
.decision-icon {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  border-radius: 8px;
}
.decision-icon--merge  { background: #ede9fe; color: #6d28d9; }
.decision-icon--split  { background: #dbeafe; color: #2563eb; }
.decision-icon--embed  { background: #fce7f3; color: #be185d; }
.decision-icon--domain { background: #ecfdf5; color: #059669; }
.decision-body h4 {
  margin: 0 0 4px;
  color: #0f172a;
  font-size: 14px;
  font-weight: 600;
}
.decision-body p {
  margin: 0;
  color: #64748b;
  font-size: 13px;
  line-height: 1.6;
}
.decision-count {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 20px;
  height: 20px;
  padding: 0 6px;
  border-radius: 10px;
  background: #f1f5f9;
  color: #64748b;
  font-size: 11px;
  font-weight: 600;
  vertical-align: middle;
}

.decision-detail-section {
  margin-top: 22px;
}
.decision-detail-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.decision-detail-row {
  padding: 14px 16px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
}
.decision-detail-head {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  justify-content: space-between;
  margin-bottom: 10px;
}
.decision-detail-title {
  margin: 0;
  color: #0f172a;
  font-size: 14px;
  font-weight: 600;
  line-height: 1.4;
}
.decision-detail-meta {
  margin: 3px 0 0;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.5;
}
.decision-confidence {
  flex-shrink: 0;
  padding: 2px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 4px;
  color: #64748b;
  background: #f8fafc;
  font-size: 11px;
  line-height: 1.5;
}
.decision-detail-block {
  display: grid;
  grid-template-columns: 72px 1fr;
  gap: 10px;
  margin-top: 8px;
}
.decision-detail-label {
  color: #94a3b8;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.7;
}
.decision-detail-block p {
  margin: 0;
  color: #334155;
  font-size: 13px;
  line-height: 1.7;
}
.decision-detail-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.decision-chip {
  display: inline-flex;
  align-items: center;
  max-width: 100%;
  padding: 2px 8px;
  border: 1px solid #e2e8f0;
  border-radius: 4px;
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
  line-height: 1.5;
}
.decision-chip--principle {
  background: #f1f5f9;
  color: #334155;
}

/* 报告尾 */
.report-footer {
  margin-top: 40px;
  padding-top: 20px;
  border-top: 1px solid #e2e8f0;
}
.report-footer p {
  margin: 0;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.7;
}

/* 响应式 */
@media (max-width: 1100px) {
  .report-toc { display: none; }
  .report-body { padding: 28px 24px 48px; }
  .metric-grid { grid-template-columns: repeat(2, 1fr); }
}
@media (max-width: 640px) {
  .metric-grid { grid-template-columns: 1fr; }
  .report-body { padding: 20px 16px 40px; }
  .report-title { font-size: 20px; }
  .decision-detail-block { grid-template-columns: 1fr; gap: 3px; }
  .decision-detail-head { flex-direction: column; }
}
</style>

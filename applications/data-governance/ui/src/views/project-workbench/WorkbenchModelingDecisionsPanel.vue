<!--
  2026-10-15（用户拍板）：本面板**已不再被任何入口挂载** —— 逐表边界裁决在「手动建模画布」里已有就地实现
  （WorkbenchManualModelingCanvas 的「建模边界裁决（就地）」，与它写同一份建模草稿 modeling_decisions）。
  保留文件是为了不打扰其他会话的在途改动；**不要再把入口加回"按数据来源铺本体"弹框**（两处都能做＝用户不知道去哪）。
-->
<template>
  <a-modal
    :open="open"
    :title="$t('建模决策清单')"
    :width="Math.min(1120, windowWidth - 96)"
    :mask-closable="false"
    wrap-class-name="modeling-decisions-modal"
    centered
    @cancel="handleClose"
  >
    <!-- 口径说明：一份清单、两个生产者（扫描判据 / 画布 AI 建议）、一个裁决面 -->
    <div class="mdc-intro">
      <p class="mdc-intro-line">
        {{ $t('这里回答同一个问题：每张表该建成对象、并进属性、只作关系依据，还是忽略。清单由扫描判据产出，与画布上的 AI 建议共用同一套边界词表。') }}
      </p>
      <p class="mdc-intro-line mdc-intro-strong">
        {{ $t('你在这里接受的「核心对象 / 事件事实对象」边界，就是批量写入本体时门禁要求的逐表依据——所以定稿和放行写对象是同一件事。') }}
      </p>
    </div>

    <div class="mdc-summary">
      <div class="mdc-stat">
        <span class="mdc-stat-label">{{ $t('清单条目') }}</span>
        <b class="mdc-stat-value">{{ rows.length }}</b>
      </div>
      <div class="mdc-stat">
        <span class="mdc-stat-label">{{ $t('待裁决') }}</span>
        <b class="mdc-stat-value">{{ proposedCount }}</b>
      </div>
      <div class="mdc-stat">
        <span class="mdc-stat-label">{{ $t('已接受') }}</span>
        <b class="mdc-stat-value">{{ acceptedCount }}</b>
      </div>
      <div class="mdc-stat">
        <span class="mdc-stat-label">{{ $t('已拒绝') }}</span>
        <b class="mdc-stat-value">{{ rejectedCount }}</b>
      </div>
      <div class="mdc-stat">
        <span class="mdc-stat-label">{{ $t('已搁置') }}</span>
        <b class="mdc-stat-value">{{ deferredCount }}</b>
      </div>
      <div class="mdc-stat mdc-stat-wide">
        <span class="mdc-stat-label">{{ $t('已接受且可作为对象边界依据') }}</span>
        <b class="mdc-stat-value">{{ gateReadyCount }}</b>
      </div>
      <div class="mdc-stat">
        <span class="mdc-stat-label">{{ $t('含 AI 建议') }}</span>
        <b class="mdc-stat-value">{{ adviceBackedCount }}</b>
      </div>
    </div>

    <div class="mdc-toolbar">
      <a-input v-model:value="keyword" size="small" allow-clear :placeholder="$t('搜索表名 / 注释')" class="mdc-search" />
      <a-select v-model:value="boundaryFilter" size="small" allow-clear :placeholder="$t('边界')" :options="boundaryOptions" class="mdc-filter" />
      <a-select v-model:value="actionFilter" size="small" allow-clear :placeholder="$t('结构处置')" :options="actionOptions" class="mdc-filter" />
      <a-checkbox v-model:checked="onlyProposed">{{ $t('只看待裁决') }}</a-checkbox>
      <a-button size="small" :loading="loading" @click="load()">{{ $t('重新扫描') }}</a-button>
      <a-button size="small" :loading="advising" @click="load({ forceAdvice: true })">
        {{ adviceReady ? $t('重新生成 AI 建议') : $t('AI 建议') }}
      </a-button>
    </div>

    <!-- AI 建议状态：并入是**可选**的第二个生产者，取不到就说清楚，不假装有 -->
    <div v-if="adviceNote" class="mdc-advice" :class="adviceMeta.error ? 'mdc-advice-warn' : ''">{{ adviceNote }}</div>

    <div class="mdc-batch">
      <span class="mdc-batch-label">{{ $t('已勾选') }} <b>{{ checkedRows.length }}</b> {{ $t('条') }}</span>
      <a-space size="small">
        <a-button size="small" :disabled="!checkedRows.length" @click="applyToChecked('accepted')">{{ $t('接受') }}</a-button>
        <a-button size="small" :disabled="!checkedRows.length" @click="applyToChecked('rejected')">{{ $t('拒绝') }}</a-button>
        <a-button size="small" :disabled="!checkedRows.length" @click="applyToChecked('deferred')">{{ $t('搁置') }}</a-button>
        <!-- 一次清掉"表名像技术表"的假警报（真机 409：12 条里 8 条是真实业务表）。
             清掉后它们回到「未判定边界」，边界仍要逐条选——那才是真正需要人拍板的一步。 -->
        <a-button size="small" :disabled="!checkedNameOnlyRows.length" @click="confirmNotTechnical">{{ $t('确认不是技术表') }}</a-button>
        <a-button size="small" type="link" :disabled="!checkedRows.length" @click="applyToChecked('proposed')">{{ $t('撤销裁决') }}</a-button>
      </a-space>
      <span class="mdc-batch-spacer"></span>
      <a-checkbox
        :checked="allVisibleChecked"
        :indeterminate="someVisibleChecked"
        @change="(e) => toggleAllVisible(e.target.checked)"
      >{{ $t('全选当前筛选结果') }}</a-checkbox>
    </div>

    <div class="mdc-body">
      <a-spin :spinning="loading">
        <div v-if="loadError" class="mdc-error">{{ loadError }}</div>
        <div v-else-if="!rows.length && !loading" class="mdc-empty">
          <div class="mdc-empty-title">{{ $t('没有需要裁决的表') }}</div>
          <div class="mdc-empty-desc">{{ $t('请先在「数据来源」步骤勾选数据来源，再回到这里扫描结构判据。') }}</div>
        </div>

        <template v-for="group in groups" :key="group.key || '__none__'">
          <div v-if="group.rows.length" class="mdc-group">
            <div class="mdc-group-head">
              <span class="mdc-group-title">{{ boundaryLabel(group.key) }}</span>
              <span class="mdc-group-count">{{ group.rows.length }}</span>
              <span class="mdc-group-desc">{{ boundaryDesc(group.key) }}</span>
            </div>

            <div v-for="row in group.rows" :key="rowKey(row)" class="mdc-row" :class="{ 'mdc-row-checked': isChecked(row) }">
              <a-checkbox class="mdc-row-check" :checked="isChecked(row)" @change="(e) => toggleChecked(row, e.target.checked)" />
              <div class="mdc-row-main">
                <div class="mdc-row-head">
                  <span class="mdc-row-table">{{ row.target?.table_name || '-' }}</span>
                  <span v-if="row.target?.field_name" class="mdc-row-field">.{{ row.target.field_name }}</span>
                  <span v-if="row.table_comment" class="mdc-row-comment">{{ row.table_comment }}</span>
                  <a-tag v-if="row.state === 'accepted'" color="green" size="small">{{ $t('已接受') }}</a-tag>
                  <a-tag v-else-if="row.state === 'rejected'" color="red" size="small">{{ $t('已拒绝') }}</a-tag>
                  <a-tag v-else-if="row.state === 'deferred'" color="orange" size="small">{{ $t('已搁置') }}</a-tag>
                  <a-tag v-else size="small">{{ $t('待裁决') }}</a-tag>
                  <a-tag v-for="source in row.sources || []" :key="source" size="small" class="mdc-row-source">
                    {{ sourceLabel(source) }}
                  </a-tag>
                  <span v-if="row.confidence !== null && row.confidence !== undefined" class="mdc-row-confidence">
                    {{ $t('置信度') }} {{ Math.round(Number(row.confidence) * 100) }}%
                  </span>
                </div>

                <div class="mdc-row-meta">
                  <!-- 字段级条目没有"表边界"可言：不给边界下拉，免得让人以为改它能决定这张表建不建对象 -->
                  <a-select
                    v-if="!isFieldRow(row)"
                    :value="row.boundary || ''"
                    size="small"
                    class="mdc-row-boundary"
                    :options="boundarySelectOptions"
                    @change="(value) => setBoundary(row, value)"
                  />
                  <a-tag v-for="action in row.actions || []" :key="action" size="small" class="mdc-row-action">{{ actionLabel(action) }}</a-tag>
                  <span v-if="!(row.actions || []).length" class="mdc-row-actions-none">{{ $t('无需额外处置') }}</span>
                </div>

                <div v-if="(row.evidence || []).length" class="mdc-evidence">
                  <div v-for="(item, index) in visibleEvidence(row)" :key="index" class="mdc-evidence-item">
                    <span class="mdc-evidence-kind" :class="item.type === 'semantic' ? 'mdc-evidence-semantic' : 'mdc-evidence-machine'">
                      {{ item.type === 'semantic' ? $t('语义') : $t('判据') }}
                    </span>
                    <span class="mdc-evidence-text">{{ item.detail }}</span>
                    <span v-if="item.ref" class="mdc-evidence-ref">{{ item.ref }}</span>
                  </div>
                  <a-button
                    v-if="(row.evidence || []).length > EVIDENCE_PREVIEW"
                    type="link"
                    size="small"
                    class="mdc-evidence-more"
                    @click="toggleEvidence(row)"
                  >{{ isEvidenceExpanded(row) ? $t('收起') : $t('其余 \u007b0\u007d 条', [(row.evidence || []).length - EVIDENCE_PREVIEW]) }}</a-button>
                </div>
              </div>

              <a-button-group class="mdc-row-ops">
                <a-button size="small" :type="row.state === 'accepted' ? 'primary' : 'default'" @click="setState(row, 'accepted')">{{ $t('接受') }}</a-button>
                <a-button size="small" :type="row.state === 'rejected' ? 'primary' : 'default'" danger @click="setState(row, 'rejected')">{{ $t('拒绝') }}</a-button>
                <a-button size="small" :type="row.state === 'deferred' ? 'primary' : 'default'" @click="setState(row, 'deferred')">{{ $t('搁置') }}</a-button>
              </a-button-group>
            </div>
          </div>
        </template>
      </a-spin>
    </div>

    <template #footer>
      <div class="mdc-footer">
        <span v-if="dirty" class="mdc-footer-dirty">{{ $t('有未保存的裁决') }}</span>
        <span v-else-if="savedAt" class="mdc-footer-saved">{{ $t('裁决已保存到建模草稿') }}</span>
        <a-space>
          <a-button @click="handleClose">{{ $t('关闭') }}</a-button>
          <a-button type="primary" :loading="saving" :disabled="!rows.length" @click="save">{{ $t('保存定稿') }}</a-button>
        </a-space>
      </div>
    </template>
  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'

// 边界词表与后端 `services/modeling_decisions.BOUNDARY_DECISIONS` **逐字一致**
// （它又是写门禁 `boundary_decisions` 的允许值），界面上只做中文标签，不改值。
const BOUNDARY_LABELS = {
  core_object: t('核心对象'),
  event_or_fact_object: t('事件/事实对象'),
  enum_dictionary_merge: t('并入枚举字典'),
  attribute_extension: t('并入既有对象属性'),
  relationship_evidence_only: t('仅作关系依据'),
  technical_ignore: t('技术表忽略'),
}
const BOUNDARY_DESCS = {
  core_object: t('独立建对象'),
  event_or_fact_object: t('建成事件/事实对象'),
  enum_dictionary_merge: t('码表并入引用方的枚举属性'),
  attribute_extension: t('不单独建对象，字段并进已有对象'),
  relationship_evidence_only: t('只用来推断关系，不落成对象'),
  technical_ignore: t('日志/中间表等，不参与建模'),
}
const ACTION_LABELS = {
  split_wide_table: t('拆分宽表'),
  merge_cluster: t('合并重叠簇'),
  identity_rule: t('定身份规则（主键）'),
  embed_code_table: t('内嵌码表'),
  text_structuring: t('长文本结构化'),
  semantic_backfill: t('语义补全（注释/含义）'),
  relationship_semantics: t('关系语义命名'),
  confirm_exclusion: t('确认排除'),
  ignore_field: t('忽略该字段'),
  derive_attribute: t('拆出派生属性'),
}
const SOURCE_LABELS = { scan: t('扫描判据'), advice: t('AI 建议'), human: t('人工'), seed: t('初始值') }
const EVIDENCE_PREVIEW = 3
const STATE_ORDER = ['proposed', 'accepted', 'rejected', 'deferred']

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: Number, default: 0 },
  ontologyId: { type: Number, default: 0 },
  // 当前工作台已勾选的数据来源：清单范围跟着它走，避免"面板显示的和即将建模的不是一批表"
  datasourceIds: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:open', 'finalized'])

const windowWidth = ref(window.innerWidth)
window.addEventListener('resize', () => { windowWidth.value = window.innerWidth })

const rows = ref([])
const loading = ref(false)
const advising = ref(false)
const saving = ref(false)
const dirty = ref(false)
const savedAt = ref('')
const loadError = ref('')
const adviceMeta = ref({})
const keyword = ref('')
const boundaryFilter = ref(undefined)
const actionFilter = ref(undefined)
const onlyProposed = ref(false)
const checkedKeys = ref(new Set())
const expandedEvidence = ref(new Set())

const rowKey = (row) => `${row.target?.datasource_id || 0}:${row.target?.kind || 'table'}:${row.target?.table_name || ''}:${row.target?.field_name || ''}`
const FIELD_GROUP = '__field__'
// 仅名字信号（表名像技术表）而结构没有佐证的条目：边界留空 + confirm_exclusion。
// 它们不是"已定技术表"（那会让人以为已经拍板），也不该混进普通"未判定边界"——
// 单独成组才能一屏批量确认（真机 409：12 条里 8 条其实是真实业务表）。
const NAME_ONLY_GROUP = '__name_only__'
const isFieldRow = (row) => row.target?.kind === 'field'
const isNameOnlyRow = (row) => !row.boundary && (row.actions || []).includes('confirm_exclusion')
const boundaryLabel = (key) => {
  if (key === FIELD_GROUP) return t('字段级结论')
  if (key === NAME_ONLY_GROUP) return t('疑似技术表（仅名字信号）')
  return key ? (BOUNDARY_LABELS[key] || key) : t('未判定边界')
}
const boundaryDesc = (key) => {
  if (key === FIELD_GROUP) return t('AI 建议给出的字段级处置（忽略该字段 / 拆出派生属性），它不改变表的边界')
  if (key === NAME_ONLY_GROUP) return t('表名像技术表/日志表，但结构上没有佐证（有表注释、列数不少、还有外键）；请确认是技术表还是业务表')
  if (key) return BOUNDARY_DESCS[key] || ''
  return t('扫描判据没有给出结论，需要人或 AI 建议补充')
}
const actionLabel = (key) => ACTION_LABELS[key] || key
const sourceLabel = (key) => SOURCE_LABELS[key] || key

const boundarySelectOptions = computed(() => [
  { value: '', label: t('未判定边界') },
  ...Object.keys(BOUNDARY_LABELS).map((value) => ({ value, label: BOUNDARY_LABELS[value] })),
])

const proposedCount = computed(() => rows.value.filter((row) => row.state === 'proposed').length)
const acceptedCount = computed(() => rows.value.filter((row) => row.state === 'accepted').length)
const rejectedCount = computed(() => rows.value.filter((row) => row.state === 'rejected').length)
const deferredCount = computed(() => rows.value.filter((row) => row.state === 'deferred').length)
// 展示口径：与后端 `to_object_boundary_decisions` 的筛选条件一致（接受 + 对象类边界），
// 这里只是计数提示，真正的依据由后端折叠生成，前端不复制那份判定。
const gateReadyCount = computed(() => rows.value.filter(
  (row) => row.state === 'accepted' && ['core_object', 'event_or_fact_object'].includes(row.boundary || '')
).length)
// 建议参与过判断的条目数（`sources` 里带 advice）——这是"两个生产者合流"是否真的生效的可见证据
const adviceBackedCount = computed(() => rows.value.filter((row) => (row.sources || []).includes('advice')).length)
const adviceReady = computed(() => Boolean(adviceMeta.value?.available))

const adviceNote = computed(() => {
  const meta = adviceMeta.value || {}
  if (!meta.included) return ''
  if (meta.error) return t('AI 建议不可用：{0}（清单仍按扫描判据给出）', [meta.error])
  if (!meta.available) return t('暂无 AI 建议缓存：点「AI 建议」按当前结构生成一次（会调用模型）')
  const origin = meta.generated ? t('本次新生成') : t('命中缓存')
  const failed = Number(meta.summary?.failed_chunk_count || 0)
  const chunks = Number(meta.summary?.chunk_count || 0) + failed
  // 分批生成时会有个别批撞输出上限：**如实说出来**，别让"只覆盖了一部分表"看起来像全都判断过了
  const partial = failed
    ? t('；其中 {0}/{1} 批输出被截断，这几批的表只有扫描判据', [failed, chunks])
    : ''
  return t('已并入 AI 建议，覆盖 {0} 条（{1}{2}）', [adviceBackedCount.value, origin, partial])
})

const boundaryOptions = computed(() => {
  const used = [...new Set(rows.value.map((row) => row.boundary || ''))]
  return used.map((value) => ({ value, label: boundaryLabel(value) }))
})

const actionOptions = computed(() => {
  const used = [...new Set(rows.value.flatMap((row) => row.actions || []))]
  return used.map((value) => ({ value, label: actionLabel(value) }))
})

const visibleRows = computed(() => {
  const text = keyword.value.trim().toLowerCase()
  return rows.value.filter((row) => {
    if (onlyProposed.value && row.state !== 'proposed') return false
    if (boundaryFilter.value !== undefined && boundaryFilter.value !== null && (row.boundary || '') !== boundaryFilter.value) return false
    if (actionFilter.value && !(row.actions || []).includes(actionFilter.value)) return false
    if (!text) return true
    const haystack = `${row.target?.table_name || ''} ${row.table_comment || ''} ${row.target?.field_name || ''}`.toLowerCase()
    return haystack.includes(text)
  })
})

const groups = computed(() => {
  // 两种条目**不能混进「未判定边界」**：字段级处置（忽略字段/派生属性）与
  // 「仅名字信号的可疑技术表」（表名像 log_/bak_，但结构没有佐证）。
  // 混进去会让"待裁决"看着多一大截，也看不出它们各自的处置方式完全不同。
  const order = [...Object.keys(BOUNDARY_LABELS), NAME_ONLY_GROUP, '', FIELD_GROUP]
  const buckets = new Map(order.map((key) => [key, []]))
  for (const row of visibleRows.value) {
    let key = ''
    if (isFieldRow(row)) key = FIELD_GROUP
    else if (isNameOnlyRow(row)) key = NAME_ONLY_GROUP
    else if (buckets.has(row.boundary || '')) key = row.boundary || ''
    buckets.get(key).push(row)
  }
  return [...buckets.entries()].map(([key, list]) => ({ key, rows: list }))
})

const checkedRows = computed(() => rows.value.filter((row) => checkedKeys.value.has(rowKey(row))))
const checkedNameOnlyRows = computed(() => checkedRows.value.filter(isNameOnlyRow))
const allVisibleChecked = computed(() => visibleRows.value.length > 0 && visibleRows.value.every((row) => checkedKeys.value.has(rowKey(row))))
const someVisibleChecked = computed(() => !allVisibleChecked.value && visibleRows.value.some((row) => checkedKeys.value.has(rowKey(row))))

const isChecked = (row) => checkedKeys.value.has(rowKey(row))
const isEvidenceExpanded = (row) => expandedEvidence.value.has(rowKey(row))
const visibleEvidence = (row) => {
  const list = row.evidence || []
  return isEvidenceExpanded(row) ? list : list.slice(0, EVIDENCE_PREVIEW)
}

function toggleChecked(row, checked) {
  const next = new Set(checkedKeys.value)
  if (checked) next.add(rowKey(row))
  else next.delete(rowKey(row))
  checkedKeys.value = next
}

function toggleAllVisible(checked) {
  const next = new Set(checkedKeys.value)
  for (const row of visibleRows.value) {
    if (checked) next.add(rowKey(row))
    else next.delete(rowKey(row))
  }
  checkedKeys.value = next
}

function toggleEvidence(row) {
  const key = rowKey(row)
  const next = new Set(expandedEvidence.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  expandedEvidence.value = next
}

function setState(row, state) {
  row.state = state
  dirty.value = true
}

function setBoundary(row, value) {
  row.boundary = value || ''
  dirty.value = true
}

function applyToChecked(state) {
  for (const row of checkedRows.value) row.state = state
  dirty.value = true
  message.success(state === 'proposed' ? t('已撤销所选条目的裁决') : t('已把 {0} 条标记为{1}', [checkedRows.value.length, { accepted: t('接受'), rejected: t('拒绝'), deferred: t('搁置') }[state]]))
}

/**
 * 批量清掉"表名像技术表"的假警报：只摘掉 `confirm_exclusion` 这个处置，
 * **不替用户选边界**——这些表该建核心对象还是事实对象、还是真的该排除，仍要逐条拍板。
 * 依据（真机 409）：12 条仅名字信号的提案里 8 条是真实业务表（承运商/司机/车辆/发运单…）。
 */
function confirmNotTechnical() {
  const target = checkedNameOnlyRows.value
  for (const row of target) row.actions = (row.actions || []).filter((action) => action !== 'confirm_exclusion')
  dirty.value = true
  message.success(t('已确认 {0} 条不是技术表，请继续为它们选择对象边界', [target.length]))
}

/** 归一化：只认后端契约给出的字段，行对象原样回写，不在这里重新组装一遍清单 */
function normalizeRows(decisions) {
  return (decisions || []).map((item) => ({
    target: item.target || {},
    table_comment: item.table_comment || '',
    boundary: item.boundary || '',
    actions: [...(item.actions || [])],
    sources: [...(item.sources || ['scan'])],
    evidence: (item.evidence || []).map((ev) => ({ type: ev.type || 'machine', detail: ev.detail || '', ref: ev.ref || '' })),
    confidence: item.confidence === undefined ? null : item.confidence,
    state: STATE_ORDER.includes(item.state) ? item.state : 'proposed',
    decided_by: item.decided_by || null,
    decided_at: item.decided_at || null,
  }))
}

async function load(options = {}) {
  if (!props.projectId) return
  const forceAdvice = Boolean(options.forceAdvice)
  loading.value = true
  // 强制生成建议是**一次模型调用**（可能要十几秒到一分钟）：单独一个 loading 状态，
  // 免得用户以为"重新扫描"卡住了；按钮文案也据此变成「重新生成 AI 建议」。
  if (forceAdvice) advising.value = true
  loadError.value = ''
  try {
    const data = await api.ontology.listModelingDecisions(props.projectId, {
      ontologyId: props.ontologyId,
      datasourceIds: props.datasourceIds,
      // 打开面板就带上建议，但默认**只读缓存**（零模型调用）；要新的才由用户点按钮
      includeAdvice: true,
      forceAdvice,
    })
    rows.value = normalizeRows(data?.decisions)
    adviceMeta.value = data?.advice || {}
    checkedKeys.value = new Set()
    expandedEvidence.value = new Set()
    dirty.value = false
    savedAt.value = ''
    if (!rows.value.length) message.info(t('扫描没有产出需要裁决的表'))
  } catch (error) {
    loadError.value = error?.message || t('决策清单加载失败')
  } finally {
    loading.value = false
    advising.value = false
  }
}

async function save() {
  if (!props.projectId) return
  saving.value = true
  try {
    // 裁决落在草稿 payload.decisions（不新增表）：后端会按同一边界词表把"已接受的对象类边界"
    // 折成写门禁要的 object_decisions，所以这里不需要额外声明一份。
    await api.ontology.saveModelingDraft(props.projectId, props.ontologyId, {
      payload: { decisions: rows.value.map((row) => ({ ...row })) },
    })
    dirty.value = false
    savedAt.value = new Date().toLocaleTimeString()
    emit('finalized', { decisions: rows.value.map((row) => ({ ...row })), gateReadyCount: gateReadyCount.value })
    message.success(t('已保存 {0} 条裁决，其中 {1} 条可作为对象边界依据', [rows.value.length, gateReadyCount.value]))
  } finally {
    saving.value = false
  }
}

function handleClose() {
  emit('update:open', false)
}

watch(() => props.open, (value) => {
  if (value) load()
})

// 不监听 datasourceIds 自动重扫：扫描是**全量读库**（100 张表要几秒到十几秒），
// 而面板打开时工作台被弹框挡住、用户改不了选择；跟随选中变化只会变成"点几下扫几遍"。
// 范围要变就走工具条上的「重新扫描」，让每一次扫描都是用户显式要求的。
</script>

<style scoped>
.modeling-decisions-modal .ant-modal-body {
  padding-top: 12px;
}

.mdc-intro {
  background: #f5f7fb;
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 12px;
}

.mdc-intro-line {
  margin: 0;
  font-size: 12px;
  line-height: 20px;
  color: #4b5563;
}

.mdc-intro-strong {
  color: #1f2937;
  font-weight: 500;
}

.mdc-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
}

.mdc-stat {
  display: flex;
  align-items: baseline;
  gap: 6px;
  background: #fff;
  border: 1px solid #eef0f4;
  border-radius: 8px;
  padding: 6px 10px;
}

.mdc-stat-wide {
  background: #f0f7ff;
  border-color: #d6e8ff;
}

.mdc-stat-label {
  font-size: 12px;
  color: #6b7280;
}

.mdc-stat-value {
  font-size: 15px;
  color: #1f2937;
}

.mdc-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}

.mdc-search {
  width: 200px;
}

.mdc-filter {
  width: 170px;
}

.mdc-advice {
  font-size: 12px;
  line-height: 20px;
  color: #4b5563;
  background: #f0ecff;
  border-radius: 8px;
  padding: 6px 10px;
  margin-bottom: 10px;
}

.mdc-advice-warn {
  background: #fff7e6;
  color: #96601a;
}

.mdc-batch {
  display: flex;
  align-items: center;
  gap: 8px;
  background: #fafbfd;
  border-radius: 8px;
  padding: 6px 10px;
  margin-bottom: 10px;
}

.mdc-batch-label {
  font-size: 12px;
  color: #6b7280;
}

.mdc-batch-spacer {
  flex: 1;
}

.mdc-body {
  max-height: 56vh;
  overflow-y: auto;
  padding-right: 4px;
}

.mdc-group {
  margin-bottom: 14px;
}

.mdc-group-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  padding: 6px 2px;
}

.mdc-group-title {
  font-size: 13px;
  font-weight: 600;
  color: #1f2937;
}

.mdc-group-count {
  font-size: 12px;
  color: #6b7280;
}

.mdc-group-desc {
  font-size: 12px;
  color: #9ca3af;
}

.mdc-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #fff;
  border: 1px solid #eef0f4;
  margin-bottom: 6px;
}

.mdc-row-checked {
  border-color: #bcd9ff;
  background: #fbfdff;
}

.mdc-row-check {
  margin-top: 3px;
}

.mdc-row-main {
  flex: 1;
  min-width: 0;
}

.mdc-row-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.mdc-row-table {
  font-size: 13px;
  font-weight: 600;
  color: #1f2937;
  font-family: 'JetBrains Mono', Consolas, monospace;
}

.mdc-row-field {
  font-size: 12px;
  color: #6b7280;
  font-family: 'JetBrains Mono', Consolas, monospace;
}

.mdc-row-comment {
  font-size: 12px;
  color: #4b5563;
}

.mdc-row-source {
  background: #f3f4f6;
  border-color: #e5e7eb;
  color: #4b5563;
}

.mdc-row-confidence {
  font-size: 12px;
  color: #9ca3af;
}

.mdc-row-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 6px;
}

.mdc-row-boundary {
  width: 190px;
}

.mdc-row-action {
  background: #fff7e6;
  border-color: #ffe0a3;
  color: #96601a;
}

.mdc-row-actions-none {
  font-size: 12px;
  color: #9ca3af;
}

.mdc-evidence {
  margin-top: 6px;
}

.mdc-evidence-item {
  display: flex;
  align-items: baseline;
  gap: 6px;
  font-size: 12px;
  line-height: 20px;
  color: #4b5563;
}

.mdc-evidence-kind {
  flex: none;
  border-radius: 4px;
  padding: 0 5px;
  font-size: 11px;
}

.mdc-evidence-machine {
  background: #eef2f7;
  color: #475569;
}

.mdc-evidence-semantic {
  background: #f0ecff;
  color: #5b45b0;
}

.mdc-evidence-text {
  min-width: 0;
}

.mdc-evidence-ref {
  flex: none;
  color: #9ca3af;
  font-family: 'JetBrains Mono', Consolas, monospace;
}

.mdc-evidence-more {
  padding: 0;
  height: 20px;
  font-size: 12px;
}

.mdc-row-ops {
  flex: none;
}

.mdc-error {
  padding: 16px;
  color: #b42318;
  text-align: center;
}

.mdc-empty {
  padding: 40px 0;
  text-align: center;
}

.mdc-empty-title {
  font-size: 14px;
  color: #1f2937;
}

.mdc-empty-desc {
  font-size: 12px;
  color: #9ca3af;
  margin-top: 4px;
}

.mdc-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.mdc-footer-dirty {
  font-size: 12px;
  color: #96601a;
}

.mdc-footer-saved {
  font-size: 12px;
  color: #15803d;
}
</style>

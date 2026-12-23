<script setup>
/**
 * 「对象身份与来源」面板（用户 2026-10-13 A 案第 1 步）：**一份实现、两处显示**。
 *
 * 谁在用：
 *   · 对象编辑弹框 `ObjectModal`（创建态必须完整保留：新对象还没有属性，身份只能在这里设）；
 *   · 属性编辑弹框 `WorkbenchAttributeEditModal`（当这条属性是对象的身份字段时）。
 *
 * 判定与生成全部走 `objectIdentityShared.js`（纯函数唯一事实源）+ `identityRuleExpression.js`，
 * 本组件只负责界面与"把用户的动作写回同一个 `formData.identity_rule`"。
 */
import { computed, ref, watch } from 'vue'
import ObjectRowPolicyField from '@/components/ontology/ObjectRowPolicyField.vue'
import {
  readRowPolicyEvidence,
  recommendedRowPolicyPatch,
  resolveRowPolicyDecision,
} from '@/components/ontology/objectRowPolicyDecision.js'
import { DeleteOutlined, PlusOutlined } from '@ant-design/icons-vue'
import { t } from '@/i18n'
import {
  applyPrimarySourceTable,
  buildIdExpressionOf,
  buildSourceTableOptions,
  datasourceId,
  ensureIdentityRule,
  fieldOptionsOf,
  hasIdentityContext,
  identityFieldsOf,
  identityRuleOf,
  schemaName,
  selectedSourceTableKeyOf,
  sourceTableByKey,
  tableName,
  text,
} from './objectIdentityShared.js'

const props = defineProps({
  /** 对象表单（就地改 `identity_rule` / `source_table` / `source_refs` / `identity_validation`）。 */
  formData: { type: Object, required: true },
  sourceSchemaTables: { type: Array, default: () => [] },
  /** 宿主弹框是否打开：每次打开重置会话内状态并回填扩展来源表。 */
  open: { type: Boolean, default: false },
  /**
   * `full`（默认）= 可编辑面板：对象弹框**创建态**、属性弹框（身份字段那条）、画布都走它。
   *
   * ⚠️ 创建对象时属性还不存在 ⇒ **新对象的身份只能在这里设**，所以创建态必须是 full。
   *
   * `summary` = 只读摘要 + 「去主键属性里编辑」入口（用户 2026-10-13 A 案第 3 步）：
   * 只给"编辑已有对象且该对象已有主键属性"的宿主用 —— 身份归主键属性，这里不再摆第二套表单。
   */
  mode: { type: String, default: 'full' },
})
const emit = defineEmits(['validate-identity', 'edit-in-full'])

/** 只读摘要模式：本组件绝不写 `identity_rule`（见下面各 watch 的守卫）。 */
const isSummary = computed(() => props.mode === 'summary')

const identityPrefix = ref('')
const identityValidating = ref(false)
// 本次会话里用户是否手动改过「对象生成方式」：改过之后不再被数据判定结果覆盖（用户显式选择优先）。
const rowPolicyManualOverride = ref(false)

const sourceTableOptions = computed(() => buildSourceTableOptions(props.sourceSchemaTables, t))
const selectedSourceTableKey = computed(() => selectedSourceTableKeyOf(props.formData, sourceTableOptions.value))
const staleSourceReference = computed(() => {
  const rule = identityRule.value
  const table = String(rule.primary_source_table || props.formData.source_table || '').trim()
  if (!table || selectedSourceTable.value) return null
  return {
    table,
    schema: String(rule.source_schema || rule.schema_name || '').trim(),
    datasourceId: rule.datasource_id || rule.data_source_id || null,
    fields: identityFieldsOf(props.formData),
  }
})
const staleSourceText = computed(() => {
  const ref = staleSourceReference.value
  if (!ref) return ''
  return t('历史来源仍记录为：数据来源 {0} · 表 {1}{2}{3}。当前来源列表中未找到完全匹配项，请人工核对后重新选择；系统不会按同名表自动重绑。', [
    ref.datasourceId || t('未知'),
    ref.table,
    ref.schema ? ` · Schema ${ref.schema}` : '',
    ref.fields.length ? ` · ${t('字段')} ${ref.fields.join('、')}` : '',
  ])
})
const selectedSourceTable = computed(() => sourceTableByKey(sourceTableOptions.value, selectedSourceTableKey.value))
const selectedSourceFields = computed(() => fieldOptionsOf(selectedSourceTable.value))
const identityRule = computed(() => identityRuleOf(props.formData))
const identityFields = computed(() => identityFieldsOf(props.formData))
const showPrimaryTablePicker = computed(() => true)
void hasIdentityContext
void showPrimaryTablePicker

/**
 * 身份配置状态（用户 2026-10-19：「这些标签看起来像按钮，不知道哪个是按钮、哪个是状态」）：
 * 只给 `label + tone`，由 `.identity-status`（圆点 + 文字）呈现 —— **不带边框、不带底色**，
 * 一眼能看出"这是状态、不可点"；需要点的东西一律用 antd 按钮。
 */
const identityStatus = computed(() => {
  const validation = props.formData.identity_validation || identityRule.value.sample_validation || {}
  if (validation.status === 'passed') return { label: validation.validation_claim === 'identity_contract_observed_on_full_source' || validation.sample_validation?.validation_claim === 'identity_contract_observed_on_full_source' ? t('当前来源全量内通过') : t('本次样本内通过'), tone: 'ok' }
  if (validation.status === 'blocked') return { label: t('需要修复'), tone: 'bad' }
  if (identityFields.value.length && identityRule.value.id_expression) return { label: t('已配置'), tone: 'neutral' }
  return { label: t('未配置'), tone: 'muted' }
})

const identityValidationSummary = computed(() => {
  const validation = props.formData.identity_validation || identityRule.value.sample_validation || {}
  const metrics = validation.metrics || {}
  const scanned = Number(metrics.scanned_row_count ?? metrics.scannedRowCount ?? 0)
  const nonEmpty = Number(metrics.non_empty_identity_count ?? metrics.nonEmptyIdentityCount ?? 0)
  const distinct = Number(metrics.distinct_identity_count ?? metrics.distinctIdentityCount ?? 0)
  const empty = Number(metrics.empty_identity_count ?? metrics.emptyIdentityCount ?? 0)
  if (!scanned && !nonEmpty) return null
  const uniqueRate = nonEmpty > 0 ? (distinct / nonEmpty) * 100 : null
  const emptyRate = scanned > 0 ? (empty / scanned) * 100 : 0
  return { scanned, nonEmpty, distinct, empty, uniqueRate, emptyRate }
})

/**
 * 校验问题**全文**（可能很长，例如"样本里有 200 个身份值含空格…请改用稳定业务键或用 hash_v1 规范化"）。
 * 用户 2026-10-14：这种话放进 toast 既看不清也留不住 ⇒ 在这里整段常驻（右侧说明列），toast 只留一句指路。
 */
const identityIssues = computed(() => {
  const validation = props.formData.identity_validation || identityRule.value.sample_validation || {}
  const issues = Array.isArray(validation.issues) ? validation.issues : []
  return issues
    .map(issue => String(issue?.message || issue || '').trim())
    .filter(Boolean)
})

// ── 物化口径（row_policy）：判定规则在 objectRowPolicyDecision.js（纯函数），这里只喂样本指标 ──
const identityRowPolicy = computed(() => {
  const rule = props.formData.identity_rule || {}
  const value = String(rule.row_policy || 'per_row').trim().toLowerCase()
  return value === 'distinct_by_identity' ? 'distinct_by_identity' : 'per_row'
})
const rowPolicyValidationAttempted = computed(() => Boolean(
  props.formData.identity_validation || identityRule.value.sample_validation,
))
const rowPolicyEvidence = computed(() => readRowPolicyEvidence(
  props.formData.identity_validation || identityRule.value.sample_validation,
))
const rowPolicyDecision = computed(() => resolveRowPolicyDecision({
  evidence: rowPolicyEvidence.value,
  validationAttempted: rowPolicyValidationAttempted.value,
  current: identityRowPolicy.value,
}))
watch(rowPolicyDecision, decision => {
  // 只读摘要绝不改规则（否则"只是打开看一眼"就会把 row_policy 写进本体）
  if (isSummary.value) return
  const patch = recommendedRowPolicyPatch(decision, { manualOverride: rowPolicyManualOverride.value })
  if (!patch) return
  const rule = ensureIdentityRule(props.formData)
  if (String(rule.row_policy || 'per_row') === patch) return
  rule.row_policy = patch
})

// ── 只读摘要（`mode === 'summary'`）用：全部取自上面同一批判定，不另起一套 ──
const summarySourceTableLabel = computed(() => (
  sourceTableOptions.value.find(item => item.value === selectedSourceTableKey.value)?.label || ''
))
const summaryIdentityFieldLabels = computed(() => {
  const options = selectedSourceFields.value
  return identityFields.value.map(field => options.find(item => item.value === field)?.label || field)
})
const summaryRowPolicyLabel = computed(() => (
  rowPolicyDecision.value.effective === 'distinct_by_identity' ? t('去重维对象') : t('逐行对象')
))

function setAbsenceFields(fields) {
  const rule = ensureIdentityRule(props.formData)
  if (fields.length) rule.absence_if_all_blank = fields
  else delete rule.absence_if_all_blank
}

function setIdentityRowPolicy(value) {
  const rule = ensureIdentityRule(props.formData)
  rowPolicyManualOverride.value = true
  rule.row_policy = value === 'distinct_by_identity' ? 'distinct_by_identity' : 'per_row'
}

// ── 主来源表 ──
function handleSourceTableChange(value) {
  const table = sourceTableByKey(sourceTableOptions.value, value)
  if (!table) return
  applyPrimarySourceTable(props.formData, table)
  setAbsenceFields([])
  // 主表变化即重新定义身份，清空扩展来源表
  extensionTables.value = []
}

function buildIdExpression(rule = {}) {
  return buildIdExpressionOf(props.formData, identityPrefix.value)
}

function syncIdExpression(rule = ensureIdentityRule(props.formData)) {
  rule.id_expression = buildIdExpression(rule)
  delete rule.sample_validation
  props.formData.identity_validation = null
}

// ── 身份字段 ──
function handleIdentityFieldsChange(value) {
  const rule = ensureIdentityRule(props.formData)
  const fields = Array.isArray(value) ? value.filter(Boolean) : []
  rule.source_key_fields = fields
  props.formData.source_fields = fields
  rebuildIdentity()
}

// ── 多表合一（扩展来源表） ──
const extensionTables = ref([])

function extensionFieldOptions(key) {
  return fieldOptionsOf(sourceTableByKey(sourceTableOptions.value, key))
}

function addExtensionTable() {
  extensionTables.value.push({ key: '', source_key_fields: [] })
  rebuildIdentity()
}

function removeExtensionTable(index) {
  extensionTables.value.splice(index, 1)
  rebuildIdentity()
}

function onExtensionTableChange(index, value) {
  extensionTables.value[index] = { key: value, source_key_fields: [] }
  rebuildIdentity()
}

function onExtensionFieldsChange(index, value) {
  const fields = Array.isArray(value) ? value.filter(Boolean) : []
  extensionTables.value[index].source_key_fields = fields
  rebuildIdentity()
}

function initExtensionTables() {
  const rule = props.formData.identity_rule || {}
  const mappings = rule.source_key_mappings || []
  const primaryTable = String(rule.primary_source_table || '').trim().toLowerCase()
  extensionTables.value = mappings
    .filter(item => String(item.table_name || '').trim().toLowerCase() !== primaryTable)
    .map(item => {
      const tableOpt = sourceTableOptions.value.find(opt =>
        tableName(opt.table).toLowerCase() === String(item.table_name || '').trim().toLowerCase()
        && (!item.datasource_id || datasourceId(opt.table) === Number(item.datasource_id))
      )
      return {
        key: tableOpt ? tableOpt.value : '',
        source_key_fields: Array.isArray(item.source_key_fields) ? item.source_key_fields.filter(Boolean) : [],
      }
    })
    .filter(ext => ext.key)
}

function rebuildIdentity() {
  const rule = ensureIdentityRule(props.formData)
  const primaryTable = selectedSourceTable.value
  const primaryFields = [...identityFields.value]
  const extensionCount = extensionTables.value.filter(ext => ext.key && ext.source_key_fields.length).length

  if (extensionCount > 0) {
    // 多表合一：source_key_mappings 含主表 + 各扩展表
    const mappings = []
    if (primaryTable && primaryFields.length) {
      mappings.push({
        table_name: tableName(primaryTable),
        datasource_id: datasourceId(primaryTable),
        source_schema: schemaName(primaryTable) || '',
        table_ref: String(text(primaryTable.tableRef, primaryTable.table_ref)).trim() || undefined,
        source_key_fields: primaryFields,
      })
    }
    for (const ext of extensionTables.value) {
      const table = sourceTableByKey(sourceTableOptions.value, ext.key)
      if (!table || !ext.source_key_fields.length) continue
      mappings.push({
        table_name: tableName(table),
        datasource_id: datasourceId(table),
        source_schema: schemaName(table) || '',
        table_ref: String(text(table.tableRef, table.table_ref)).trim() || undefined,
        source_key_fields: [...ext.source_key_fields],
      })
    }
    rule.source_key_mappings = mappings
    rule.strategy = 'multi_table_merge'
  } else {
    rule.source_key_mappings = undefined
    rule.strategy = primaryFields.length > 1 ? 'composite_key' : 'declared_pk'
  }

  syncIdExpression(rule)
}

// 英文名变化只做"同步身份表达式前缀"这一件事（用户 2026-10-10：不再有 AI 取名）
watch(() => props.formData.class_name, className => {
  if (!className) return
  if (identityPrefix.value && identityPrefix.value !== className) return
  identityPrefix.value = String(className || '').trim()
  syncIdExpression()
})

function validateIdentity() {
  // 样本校验是可选依据：把当前身份规则快照交给宿主做确定性校验，结果回填 identity_validation
  if (!identityFields.value.length) return
  identityValidating.value = true
  const rule = ensureIdentityRule(props.formData)
  emit('validate-identity', {
    identity_rule: { ...rule },
    source_refs: Array.isArray(props.formData.source_refs) ? props.formData.source_refs : [],
  })
}

// 校验结果回填（宿主写入 identity_validation）或弹框重新打开时复位 loading
watch(() => props.formData.identity_validation, () => {
  identityValidating.value = false
})

watch(() => props.open, (open) => {
  if (!open) {
    identityValidating.value = false
    return
  }
  // 每次打开都是一次新会话：允许数据判定结果重新接管「对象生成方式」，并回填扩展来源表
  rowPolicyManualOverride.value = false
  identityPrefix.value = String(props.formData.class_name || '').trim()
  identityValidating.value = false
  initExtensionTables()
}, { immediate: true })

defineExpose({
  /** 宿主在保存前/打开时补 ID 表达式时用（逻辑仍是共享模块那份）。 */
  syncIdExpression,
  rebuildIdentity,
  initExtensionTables,
})
</script>

<template>
  <div class="object-identity-panel">
    <!-- 只读摘要（本体模型「编辑对象」用）：身份与来源归**主键属性**，这里只展示结论 + 一个入口，
         不再摆第二套表单（用户 2026-10-13 A 案第 3 步；创建对象时属性还不存在 ⇒ 那时仍是 full）。 -->
    <div v-if="isSummary" class="identity-summary">
      <div class="identity-summary-head">
        <span class="identity-summary-label">{{ $t('主来源表') }}</span>
        <span class="identity-status" :class="`is-${identityStatus.tone}`">
          <i class="identity-status__dot" />{{ identityStatus.label }}
        </span>
      </div>
      <div class="identity-summary-value">{{ summarySourceTableLabel || (staleSourceReference ? staleSourceText : $t('还没选来源表')) }}</div>
      <div class="identity-summary-head">
        <span class="identity-summary-label">{{ $t('身份字段') }}</span>
      </div>
      <div class="identity-summary-chips">
        <span v-for="label in summaryIdentityFieldLabels" :key="label" class="identity-chip">{{ label }}</span>
        <span v-if="!summaryIdentityFieldLabels.length" class="identity-summary-empty">{{ $t('还没选身份字段') }}</span>
      </div>
      <div v-if="formData.identity_rule?.absence_if_all_blank?.length">{{ $t('全部为空时跳过此对象') }} · {{ formData.identity_rule.absence_if_all_blank.join('、') }}</div>
      <!-- 「对象生成方式 + 唯一率」合并成一行（用户 2026-10-19：「有点重复」：
           原来是「对象生成方式 / 逐行对象 / 唯一率 100.0%」三件并排，各占一块标签位）。 -->
      <div class="identity-summary-meta">
        <span class="identity-summary-plain">{{ $t('对象生成方式：\u007b0\u007d', [summaryRowPolicyLabel]) }}</span>
        <span
          v-if="identityValidationSummary && identityValidationSummary.uniqueRate !== null"
          class="identity-status"
          :class="identityValidationSummary.uniqueRate >= 99.9 ? 'is-ok' : 'is-warn'"
        >
          <i class="identity-status__dot" />{{ $t('唯一率 \u007b0\u007d%', [identityValidationSummary.uniqueRate.toFixed(1)]) }}
        </span>
      </div>
      <!-- 底部只留**一个真入口**：原来按钮旁边还有一句「身份与来源在主键属性里维护，这里只做展示」，
           与按钮文案重复，删掉（用户 2026-10-19）。 -->
      <div class="identity-summary-foot">
        <a-button size="small" type="primary" ghost @click="emit('edit-in-full')">
          {{ $t('去主键属性里编辑') }}
        </a-button>
      </div>
    </div>

    <template v-else>
    <!-- 每一行 = 控件（左）+ 说明（右）：说明文字从"控件下方"挪到"控件右侧"，
         表单行高只取两者较高者，不再被说明撑长（用户 2026-10-14：
         「这些说明文字能否在第三栏、每个表单的右侧显示？不然太长了」）。
         说明列宽度与 `ObjectRowPolicyField.is-inline` 的 260px 保持一致，两处一起改。 -->
    <div class="identity-row">
      <div class="identity-row__field">
        <div class="field-label-row">
          <span>{{ $t('主来源表') }}</span>
          <span class="identity-status" :class="`is-${identityStatus.tone}`">
            <i class="identity-status__dot" />{{ identityStatus.label }}
          </span>
        </div>
        <a-alert
          v-if="!sourceTableOptions.length"
          type="info"
          show-icon
          class="source-table-empty-alert"
          :message="$t('暂无可选的来源表')"
          :description="$t('来源表来自左侧「数据」栏已接入并完成结构识别的数据来源，资源列表加载完成前该下拉保持置灰。也可以先不选来源表，直接保存为纯语义对象，之后再补充来源与身份规则。')"
        />
        <a-alert
          v-if="staleSourceReference"
          type="warning"
          show-icon
          class="source-table-empty-alert"
          :message="$t('历史来源引用已失效')"
          :description="staleSourceText"
        />
        <a-select
          :value="selectedSourceTableKey"
          :options="sourceTableOptions"
          :disabled="!sourceTableOptions.length"
          :placeholder="$t('选择数据来源 / Schema / 表')"
          show-search
          option-filter-prop="label"
          style="width: 100%"
          :dropdown-match-select-width="false"
          popup-class-name="object-source-table-dropdown"
          @change="handleSourceTableChange"
        />
      </div>
      <p class="identity-row__hint">{{ $t('主来源表是提供该对象唯一标识（主键）的源表；身份字段可多选、组合成复合主键。若对象由多张表合并而来，请选择其中能提供最稳定唯一键的那张表作为主来源表。') }}</p>
    </div>

    <div class="identity-row">
      <div class="identity-row__field">
        <div class="field-label-row">
          <span>{{ $t('身份字段') }}</span>
        </div>
        <a-select
          :value="identityFields"
          mode="multiple"
          :options="selectedSourceFields"
          :disabled="!selectedSourceTable"
          :placeholder="$t('选择主键或组合唯一字段')"
          @change="handleIdentityFieldsChange"
        />
      </div>
      <p class="identity-row__hint">
        {{ $t('对象身份由「主来源表 + 身份字段」组成：单选字段为单主键、多选字段为复合主键；系统按对象英文名 + 身份字段自动生成对象 ID 表达式，不需要你手填。') }}
        <br>
        {{ $t('多张表合一的对象可再添加扩展来源表，系统按各表字段自动生成 hash_v1 组合主键。') }}
      </p>
    </div>

    <div class="identity-row">
      <div class="identity-row__field">
        <div class="field-label-row">
          <span>{{ $t('扩展来源表（可选）') }}</span>
        </div>
        <div class="extension-tables">
          <div
            v-for="(ext, index) in extensionTables"
            :key="`ext-${index}`"
            class="extension-table-row"
          >
            <a-select
              :value="ext.key"
              :options="sourceTableOptions"
              :placeholder="$t('选择扩展来源表')"
              show-search
              option-filter-prop="label"
              style="width: 100%"
              :dropdown-match-select-width="false"
              popup-class-name="object-source-table-dropdown"
              @change="value => onExtensionTableChange(index, value)"
            />
            <a-select
              :value="ext.source_key_fields"
              mode="multiple"
              :options="extensionFieldOptions(ext.key)"
              :disabled="!ext.key"
              :placeholder="$t('该表本地唯一字段')"
              style="width: 100%"
              @change="value => onExtensionFieldsChange(index, value)"
            />
            <a-button
              size="small"
              type="text"
              :aria-label="$t('移除扩展来源表')"
              @click="removeExtensionTable(index)"
            >
              <DeleteOutlined />
            </a-button>
          </div>
          <a-button size="small" type="dashed" block @click="addExtensionTable">
            <PlusOutlined /> {{ $t('添加扩展来源表') }} </a-button>
        </div>
      </div>
      <p class="identity-row__hint">{{ $t('多张表描述同一个对象时可添加扩展表：每张表各自选择本地唯一字段，系统自动把它们组合成复合主键（hash_v1）。扩展表的字段数量应与主表保持一致。') }}</p>
    </div>

    <!-- 用户 2026-10-10：原「ID 表达式」区块（前缀输入 + 自动拼接预览）已移除——表达式由系统按
         对象英文名 + 身份字段自动生成（`objectIdentityShared.ensureIdentityExpressionOf`），用户不手填。 -->
    <div class="identity-row identity-row--full">
      <div class="identity-row__field">
        <div class="field-label-row">
          <span>{{ $t('对象生成方式') }}</span>
        </div>
        <!-- `inline-hint`：依据 / 区别与影响由控件自己摆在右侧（同一份文案，见 ObjectRowPolicyField） -->
        <ObjectRowPolicyField
          :model-value="identityRowPolicy"
          :evidence="rowPolicyEvidence"
          :validation-attempted="rowPolicyValidationAttempted"
          inline-hint
          @update:model-value="setIdentityRowPolicy"
        />
      </div>
    </div>
    <div class="identity-row" v-if="selectedSourceFields.length">
      <div class="identity-row__field">
        <label>{{ $t('判断对象是否已产生的字段') }}</label>
        <a-select mode="multiple" allow-clear :value="formData.identity_rule?.absence_if_all_blank || []"
          :options="selectedSourceFields" :placeholder="$t('可选，适用于分阶段产生的业务单据')"
          @update:value="setAbsenceFields" />
      </div>
      <div class="form-hint">{{ $t('所选字段全部为空时，跳过该行的此类对象及其关系；只要有值，仍检查对象身份。') }}</div>
    </div>
    <!-- 「校验身份样本」也是"控件 + 说明"一行：校验结论与**问题全文**都摆在右侧说明列里。
         用户 2026-10-14：「像这种提示语在 TOAST 的方式中提示用户是看不清楚也看不懂的」
         —— 那句"样本里有 200 个身份值含空格…"有 200 多字，放进 toast 既看不清也留不住，
         现在它常驻在这里（toast 只留一句"见右侧说明"，见两个宿主的校验回调）。 -->
    <div class="identity-row" :class="{ 'is-pinned': identityIssues.length > 0 }">
      <div class="identity-row__field">
        <div class="identity-validation-row">
          <a-button
            size="small"
            :loading="identityValidating"
            :disabled="!identityFields.length"
            @click="validateIdentity"
          > {{ $t('校验身份样本') }} </a-button>
          <span>{{ $t('用项目受控样本核验唯一率与空值率（不阻断保存）。') }}</span>
        </div>
        <div v-if="identityValidationSummary" class="identity-validation-metrics">
          <!-- 校验指标也是**状态**不是按钮：圆点 + 灰字，绿/黄/红只体现在圆点上（用户 2026-10-19） -->
          <span
            v-if="identityValidationSummary.uniqueRate !== null"
            class="identity-status"
            :class="identityValidationSummary.uniqueRate >= 99.9 ? 'is-ok' : identityValidationSummary.uniqueRate >= 50 ? 'is-warn' : 'is-bad'"
          >
            <i class="identity-status__dot" />{{ $t('唯一率 \u007b0\u007d%（\u007b1\u007d/\u007b2\u007d）', [identityValidationSummary.uniqueRate.toFixed(1), identityValidationSummary.distinct, identityValidationSummary.nonEmpty]) }}
          </span>
          <span v-if="identityValidationSummary.emptyRate > 0" class="identity-status is-warn">
            <i class="identity-status__dot" />{{ $t('空值率 \u007b0\u007d%（\u007b1\u007d/\u007b2\u007d）', [identityValidationSummary.emptyRate.toFixed(1), identityValidationSummary.empty, identityValidationSummary.scanned]) }}
          </span>
          <span class="identity-scan-scope">{{ $t('扫描 \u007b0\u007d 行', [identityValidationSummary.scanned]) }}</span>
        </div>
      </div>
      <div class="identity-row__hint">
        <p class="identity-hint-text">{{ $t('校验只作依据、不阻断保存；结论会留在对象身份上，供发布检查与审计回看。') }}</p>
        <!-- 问题全文：**整段显示**，不做单行省略（这是要用户照着改的话） -->
        <div v-if="identityIssues.length" class="identity-issue-card">
          <p v-for="(issue, index) in identityIssues" :key="`issue-${index}`" class="identity-issue-text">
            {{ issue }}
          </p>
        </div>
      </div>
    </div>
    </template>
  </div>
</template>

<style scoped>
.object-identity-panel { display: block; min-width: 0; }
/* ── 表单行：控件（左）+ 说明（右）───────────────────────────────────────────
   说明列宽 340px（用户 2026-10-14 第二轮：260px 装不下"身份值含空格"这类整段提示，
   太窄就只能省略，等于没写）。同一宽度也出现在 `ObjectRowPolicyField.is-inline`，**两处一起改**；
   宿主（`ObjectModal` / `WorkbenchAttributeEditModal`）要相应加宽，否则控件被挤没。 */
.identity-row {
  display: grid;
  /* ⚠️ 控件列必须给**下限**：`minmax(0, 1fr)` 在窄容器里会被压到 0，标签就会逐字竖排
     （用户 2026-10-14 截图：「主来源表」变成"主/来/源/表"竖着四行，因为带对象清单栏后容器更窄了）。
     说明列仍可缩（`minmax(0, 340px)`），因为说明现在是**绝对定位**的浮层，窄了只是泡泡变短，不会挤控件。 */
  grid-template-columns: minmax(220px, 1fr) minmax(0, 340px);
  gap: 12px;
  align-items: start;
  margin-bottom: 12px;
}
/* 「对象生成方式」的说明由控件自己渲染（`ObjectRowPolicyField` 的 `inline-hint`）⇒ 这一行只占控件那一列。
   控件里的说明是**绝对定位浮层**（不占行高），触发区按整行算，见下面 `.identity-row--full` 的
   `:deep(.object-row-policy__notes)` 规则（用户 2026-10-19：气泡在流内时把行高撑到 176px，
   控件只有 22px 高，中间那一列空出一大片）。 */
.identity-row--full { grid-template-columns: minmax(0, 1fr); }
.identity-row__field { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
/**
 * 「焦点在哪里就提示哪里」（用户 2026-10-14 追加）：
 *   说明**绝对定位**在右侧那一列里 ⇒ 不参与行高（行高＝控件高度），中间的表单恢复紧凑，
 *   不再被 5 段说明撑出一堆空白；340px 那列保留，长文案（405 字问题全文）依旧读得全。
 *   只在 `:hover` / `:focus-within` 时才显示；有校验问题的行（`.is-pinned`）在流内常驻（那是要照着改的话）。
 * ⚠️ 真正的定位/显示规则写在文件**后面**那条 `.identity-row__hint` 上（同名选择器"后写生效"），
 *    这里只保留注释与 `.identity-row` 的定位上下文，避免出现两套互相打脸的规则。
 */
.identity-row { position: relative; }
/* 说明做成**指向左边控件的气泡**（用户 2026-10-14：「像气泡一样对中间栏的东西进行提示，这样更有指向性」）：
   圆角 + 发丝边 + 左侧小尾巴（两个三角形叠出带边的气泡尖），尾巴对着控件第一行。
   不用左侧竖条（用户设计口径）。
   **这一条是最后生效的那条**（同名选择器后写生效）：绝对定位 + 只在焦点/悬停时显示（见上面注释）。 */
.identity-row__hint {
  position: absolute;
  top: 0;
  right: 0;
  /* 列窄了就跟着窄（`min(340px, 100%)`），否则浮层会往左压到控件上 */
  width: min(340px, 100%);
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding: 8px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
  color: #94a3b8;
  font-size: 11.5px;
  line-height: 1.55;
  word-break: break-word;
  opacity: 0;
  visibility: hidden;
  pointer-events: none;
  transition: opacity .12s ease;
}
.identity-row:hover > .identity-row__hint,
.identity-row:focus-within > .identity-row__hint,
.identity-row.is-pinned > .identity-row__hint {
  opacity: 1;
  visibility: visible;
  pointer-events: auto;
}
/* 有校验问题的行：说明（含问题全文）**在流内常驻**，不能藏 —— 那是要用户照着改的话 */
.identity-row.is-pinned > .identity-row__hint {
  position: static;
  width: auto;
  margin-top: 8px;
}
/**
 * 「对象生成方式」行的触发区按**整行**算（用户 2026-10-19）：
 * 那一行的气泡由 `ObjectRowPolicyField` 自己渲染（`inline-hint`），是绝对定位浮层、零行高；
 * 触发范围从控件扩到「标签 + 控件」整行，鼠标落在标签上也出提示，与其它四行手感一致。
 * 用 `:deep()` 是因为气泡在子组件里，`.identity-row--full` 在父组件的作用域里。
 */
.identity-row--full:hover :deep(.object-row-policy__notes),
.identity-row--full:focus-within :deep(.object-row-policy__notes) {
  opacity: 1;
  visibility: visible;
  pointer-events: auto;
}
/* 气泡尖：`::before` 画边框色三角、`::after` 用底色三角盖住中间 ⇒ 看起来是"带描边的尖" */
.identity-row__hint::before,
.identity-row__hint::after {
  content: '';
  position: absolute;
  top: 11px;
  width: 0;
  height: 0;
  border-style: solid;
}
.identity-row__hint::before {
  left: -7px;
  border-width: 6px 7px 6px 0;
  border-color: transparent #e2e8f0 transparent transparent;
}
.identity-row__hint::after {
  left: -6px;
  border-width: 5px 6px 5px 0;
  border-color: transparent #f8fafc transparent transparent;
}
.identity-hint-text { margin: 0; }
/* 校验问题卡：整段显示 + 左侧红色提示点（不用左侧竖条，用户设计口径），长文本可换行 */
.identity-issue-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px;
  border: 1px solid #fed7aa;
  border-radius: 6px;
  background: #fff7ed;
  color: #9a3412;
  font-size: 11.5px;
  line-height: 1.6;
}
.identity-issue-text { margin: 0; }
@media (max-width: 900px) {
  .identity-row { grid-template-columns: minmax(0, 1fr); }
}
/* 只读摘要（本体模型「编辑对象」）：靠底色与层级表达，不用左侧竖条（用户设计口径） */
.identity-summary {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}
.identity-summary-head { display: flex; align-items: center; gap: 8px; color: #374151; font-size: 13px; }
.identity-summary-label { color: #64748b; font-size: 12px; }
.identity-summary-value { color: #1e293b; font-size: 13px; line-height: 1.5; word-break: break-all; }
.identity-summary-plain { color: #1e293b; font-size: 13px; }
.identity-summary-meta { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
.identity-summary-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.identity-summary-empty { color: #94a3b8; font-size: 12px; }
.identity-summary-foot { display: flex; align-items: center; gap: 8px; margin-top: 2px; }
/* ── 状态 / 标签两套语言（用户 2026-10-19：「不知道哪个是按钮，哪个是状态」「蓝色和系统不搭」）──
   ① `.identity-status` = **状态**：圆点 + 灰字，无边框、无底色、无 hover ⇒ 一眼看出不可点；
   ② `.identity-chip`   = **值**：无边框浅靛底（系统主色 `#4f46e5` 同族），只用来标"这是哪几个字段"；
   ③ 真按钮一律 antd 按钮（有边框/主色底），不再用 `a-tag color="blue"` 冒充（它的蓝是 antd 预设 `#1677ff`，
      与本系统靛蓝主色不搭）。 */
.identity-status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  line-height: 20px;
  color: #475569;
  white-space: nowrap;
}
.identity-status__dot {
  flex: none;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #94a3b8;
}
.identity-status.is-ok .identity-status__dot { background: var(--color-success); }
.identity-status.is-warn .identity-status__dot { background: var(--color-warning); }
.identity-status.is-bad .identity-status__dot { background: var(--color-destructive); }
.identity-status.is-neutral .identity-status__dot { background: var(--color-accent); }
.identity-status.is-muted .identity-status__dot { background: #cbd5e1; }
.identity-status.is-muted { color: #94a3b8; }
.identity-status.is-bad { color: var(--color-destructive-strong); }
/* 值/结论：无边框浅靛底（色值统一走 `global.css` 的 `--color-accent-*`，别在这里写死） */
.identity-chip {
  display: inline-flex;
  align-items: center;
  padding: 1px 8px;
  border-radius: 6px;
  background: var(--color-accent-soft);
  color: var(--color-accent-hover);
  font-size: 12px;
  line-height: 20px;
}
.field-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
  color: #374151;
  font-size: 13px;
}
.field-label-row :deep(.ant-tag) { margin-right: 0; font-size: 12px; line-height: 20px; }
/* 说明整块（`.identity-hint` / `.form-hint` / `.source-table-block`）已随 2026-10-14 的
   "说明挪到控件右侧"一起删除：现在只有 `.identity-row__hint` 一种说明样式（见文件顶部）。 */
.extension-tables { display: grid; gap: 8px; width: 100%; }
.extension-table-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr) 28px;
  align-items: start;
  gap: 6px;
}
.extension-table-row :deep(.ant-select) { width: 100%; }
.identity-validation-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
  color: #94a3b8;
  font-size: 12px;
}
.identity-validation-metrics { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.identity-scan-scope { color: #94a3b8; font-size: 12px; }
</style>

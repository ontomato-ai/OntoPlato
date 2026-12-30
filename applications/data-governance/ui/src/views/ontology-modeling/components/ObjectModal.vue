<script setup>
import ObjectRowPolicyField from '@/components/ontology/ObjectRowPolicyField.vue'
// 身份与来源的**共享面板**（用户 2026-10-13 A 案：对象弹框与属性弹框同一份实现）
import ObjectIdentityPanel from './ObjectIdentityPanel.vue'
import {
  readRowPolicyEvidence,
  recommendedRowPolicyPatch,
  resolveRowPolicyDecision,
} from '@/components/ontology/objectRowPolicyDecision.js'
import { ref, computed, watch, nextTick } from 'vue'
import { message } from 'ant-design-vue'
import { DeleteOutlined, InfoCircleOutlined, PlusOutlined, UnorderedListOutlined } from '@ant-design/icons-vue'
import {
  buildIdentityExpression,
  identityExpressionPrefix,
  renameIdentityPrefix,
} from '@/views/ontology-modeling/identityRuleExpression.js'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  isEditing: { type: Boolean, default: false },
  formData: { type: Object, required: true },
  domains: { type: Array, default: () => [] },
  semanticLayers: { type: Array, default: () => [] },
  sourceSchemaTables: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  canEdit: { type: Boolean, default: false },
  /**
   * 手动建模画布复用本弹框时带进来的"这一批待建字段"（用户一百一十一次反馈：
   * 「是否可以直接复用本来已经有的新建对象浮框，而不是在这里又实现一套？只不过是要在已有的
   *  新建对象浮框中去增加一栏去显示字段明细？」）。
   *
   * 契约：`[{ tableName, tableAlias, fieldName, fieldAlias, isPrimaryKey, datasourceId }]`，
   * 只读展示（`showFieldSeedPanel` 为真时显示「本批字段明细」栏）；**不传就完全不影响现有行为**
   * （系统设置里的模型库等既有用法零改动）。
   */
  fieldSeeds: { type: Array, default: () => [] },
  showFieldSeedPanel: { type: Boolean, default: false },
  /**
   * 「逐个编辑属性（N）」入口（用户 2026-10-13）：把**对象编辑**与**可切换的属性编辑弹框**串起来
   * （不是把两者合并成一个表单）。
   *
   * 契约：宿主传这个对象**当前有多少个属性**；`>= 0` 且 `isEditing` 时，弹框底部左侧出现入口，
   * 点它 emit `edit-attributes`（由宿主关掉本弹框并打开属性弹框）。
   * **不传（默认 -1）就完全不出现** ⇒ 新建对象、身份编辑等既有用法零改动。
   */
  attributeCount: { type: Number, default: -1 },
  /**
   * 身份与来源的显示模式（用户 2026-10-13 A 案第 3 步）：
   *   · `full`（默认）= 可编辑面板。**创建对象必须 full**：新对象还没有属性，身份只能在这里设。
   *   · `summary` = 编辑已有对象时只显示只读摘要 + 「去主键属性里编辑」（点它 emit
   *     `edit-identity-attribute`，由宿主关掉本弹框并打开那条主键属性的属性弹框）。
   *
   * ⚠️ 创建态即便宿主传了 `summary` 也**强制 full**（用 `isEditing` 兜底，见 `identitySummaryMode`）——
   * 这条兜底就是 A 案的硬约束本身，别删。
   */
  identityMode: { type: String, default: 'full' },
  /**
   * 左栏「对象清单」（用户 2026-10-14：「我们说的要在编辑对象弹框可以切换对象？怎么我没有找到切换的地方？」）——
   * 与「编辑关系」弹框的 `navRelations` **同一套交互**：搜一条、点一条、改完接着下一条。
   * 每项 `{ key, label, subtitle?, locked? }`；**不传就整栏不渲染**（手动画布「新建对象」等宿主零改动）。
   */
  navObjects: { type: Array, default: () => [] },
  navActiveObjectKey: { type: String, default: '' },
})

// 用户 2026-10-10：**去掉「AI 取名」按钮**——对象英文名/中文名由建模者按业务命名，
// 弹框不再提供 AI 代取名（也不再接收 `ai-name` 回填，避免悄悄覆盖用户已输入的名字）。
const emit = defineEmits([
  'cancel',
  'ok',
  'add-domain',
  'validate-identity',
  'edit-attributes',
  // 只读摘要里的「去主键属性里编辑」（见 `identityMode` 注释）
  'edit-identity-attribute',
  // 左栏对象清单：切到另一个对象 / 新建对象（宿主负责"脏了先问"与装载）
  'select-object',
  'create-object',
  // 表单稳定了（自动预填落地）⇒ 宿主在这里记基线，用于判断"有没有未保存改动"
  'ready',
])

const showNewDomainInput = ref(false)
const newDomainName = ref('')
const newDomainInputRef = ref(null)
// ID 表达式前缀：默认取对象英文名，但**已有表达式的对象必须沿用原前缀**
// （平台口径是 `{namespace}_Class:{表.字段}`；用户 2026-10-10 起弹框不再提供手填入口）。
// 保留为独立快照而不是直接用 formData.class_name：关系端点表达式必须与对象身份表达式逐字一致，
// 改写时机不能悄悄变；而"打开弹框/装载表单"不是改名，绝不能借此重算表达式
// （2026-10-19 真机：只点开编辑对象保存一次，就把 `{namespace}_` 前缀丢了，画布自动保存被写入门禁整批拒）。
const identityPrefix = ref('')
/** 上一次的英文名（用于区分"用户改名"和"父组件装载/切换对象"）。 */
let lastClassName = String(props.formData?.class_name || '').trim()
const identityValidating = ref(false)
// 用户 2026-10-10：本次弹框会话里用户是否手动改过「对象生成方式」。
// 改过之后就不再被数据判定结果覆盖（用户的显式选择优先）。
const rowPolicyManualOverride = ref(false)

function text(...values) {
  return values.find(value => String(value ?? '').trim()) || ''
}

function tableName(table = {}) {
  return String(text(table.tableName, table.table_name, table.name, table.title, table.tableRef)).trim()
}

function datasourceId(table = {}) {
  const value = table.datasourceId ?? table.datasource_id ?? table.dataSourceId ?? table.data_source_id
  return Number(value || 0)
}

function schemaName(table = {}) {
  return String(text(table.schemaName, table.schema_name, table.schema)).trim()
}

function fieldName(field = {}) {
  return String(text(field.fieldName, field.field_name, field.name, field.column_name, field.key)).trim()
}

function fieldType(field = {}) {
  return String(text(field.fieldType, field.field_type, field.type, field.data_type)).trim()
}

function fieldDisplayName(field = {}) {
  return String(text(
    field.fieldAlias, field.field_alias,
    field.display_name,
    field.comment, field.field_comment, field.column_comment,
    field.semantic_name, field.semanticName,
  )).trim()
}

const sourceTableOptions = computed(() => (props.sourceSchemaTables || [])
  .map((table, index) => {
    const name = tableName(table)
    const id = datasourceId(table)
    if (!name) return null
    const key = `${id || 'source'}::${schemaName(table)}::${name}::${index}`
    // 表中文注释/别名优先展示，没有中文注释时回退到英文表名。
    const display = text(table.tableAlias, table.table_alias, table.display_name, table.table_comment, name)
    return {
      key,
      value: key,
      table,
      label: [
        display !== name ? `${display}（${name}）` : name,
        text(table.datasourceName, table.datasource_name, t('数据来源 {0}', [id || '-'])),
        schemaName(table),
      ].filter(Boolean).join(' · '),
    }
  })
  .filter(Boolean))

const selectedSourceTableKey = computed(() => {
  const rule = props.formData.identity_rule || {}
  const table = String(rule.primary_source_table || props.formData.source_table || '').trim()
  const id = Number(rule.datasource_id || rule.data_source_id || 0)
  const schema = String(rule.source_schema || rule.schema_name || '').trim()
  return sourceTableOptions.value.find(option => (
    tableName(option.table).toLowerCase() === table.toLowerCase()
    && (!id || datasourceId(option.table) === id)
    && (!schema || schemaName(option.table).toLowerCase() === schema.toLowerCase())
  ))?.value || ''
})

const selectedSourceTable = computed(() => sourceTableOptions.value.find(item => item.value === selectedSourceTableKey.value)?.table || null)
const selectedSourceFields = computed(() => {
  const table = selectedSourceTable.value
  const fields = table?.fields || table?.columns || []
  return (Array.isArray(fields) ? fields : [])
    .map(field => {
      const name = fieldName(field)
      if (!name) return null
      const display = fieldDisplayName(field)
      const type = fieldType(field)
      return {
        value: name,
        label: [
          display && display !== name ? `${display}（${name}）` : name,
          type,
        ].filter(Boolean).join(' · '),
      }
    })
    .filter(Boolean)
})

const identityRule = computed(() => {
  const value = props.formData.identity_rule
  return value && typeof value === 'object' && !Array.isArray(value) ? value : {}
})

const identityFields = computed(() => Array.isArray(identityRule.value.source_key_fields)
  ? identityRule.value.source_key_fields.filter(Boolean)
  : [])

const identityStatus = computed(() => {
  const validation = props.formData.identity_validation || identityRule.value.sample_validation || {}
  if (validation.status === 'passed') return { label: validation.validation_claim === 'identity_contract_observed_on_full_source' || validation.sample_validation?.validation_claim === 'identity_contract_observed_on_full_source' ? t('当前来源全量内通过') : t('本次样本内通过'), color: 'green' }
  if (validation.status === 'blocked') return { label: t('需要修复'), color: 'red' }
  if (identityFields.value.length && identityRule.value.id_expression) return { label: t('已配置'), color: 'blue' }
  return { label: t('未配置'), color: 'default' }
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

// 2026-10-15 真机（项目 507，「编辑对象」弹框挤压）：原来这里有一个 `showIdentityPanel` computed
// （条件＝"已选主来源表 / 已有身份规则 / 已有身份字段"），它被**误当成"身份面板是否显示"**用在两处：
// ① 弹框宽度（false ⇒ 640px）；② 左右分栏（false ⇒ 单栏）。
// 而模板里「对象身份与来源」section 是**无条件渲染**的 ⇒ 还没配身份的已有对象会得到
// "窄宿主 + 满内容 + 单栏" = 字段被压窄、说明竖排、内部还要滚动。
// 该 computed 已**删除**：宽度只跟随面板形态（summary/full）+ 对象切换栏；分栏恒为两栏。


/**
 * 只读摘要模式（用户 2026-10-13 A 案第 3 步）：只有**编辑已有对象**时才可能生效。
 * 创建态（`isEditing === false`）永远 full —— 新对象还没有属性，身份只能在这个弹框里设。
 */
const identitySummaryMode = computed(() => props.identityMode === 'summary' && props.isEditing)

const canSave = computed(() => {
  return props.formData.class_name?.trim() && props.formData.class_alias?.trim()
})

// 技术名锁定 = 「打开这个弹框时它本来就有技术名」。
// 不能写成 `:disabled="isEditing"`：手动建模「空白开始 → 新增对象」带的是空技术名 +
// is-editing=true，锁死输入框会让 canSave 永远为假、保存按钮永久禁用（用户无从下手）。
// 也不能用实时的 formData.class_name 判定——那样用户敲下第一个字符输入框就被禁用。
const lockedClassName = ref('')
watch(
  () => props.open,
  (open) => {
    if (open) {
      lockedClassName.value = String(props.formData.class_name || '').trim()
      // 打开即补一次 ID 表达式（历史对象可能只带了身份字段；用户填不了它，也不该被它拦住）—— 用户 2026-10-13
      ensureIdentityExpression()
    }
  },
  { immediate: true },
)
const classNameLocked = computed(() => props.isEditing && Boolean(lockedClassName.value))

// ── 左栏「对象清单」（用户 2026-10-14）───────────────────────────────────────
// 与「编辑关系」弹框的切换栏同一套：搜索 + 列表（中文名 / 英文名两行）+「＋ 新建对象」。
// 不传 `navObjects` 就不渲染（手动画布「新建对象」等宿主零改动）。
const navSearch = ref('')
const showObjectNav = computed(() => (props.navObjects || []).length > 0)
const navFilteredObjects = computed(() => {
  const keyword = navSearch.value.trim().toLowerCase()
  const list = props.navObjects || []
  if (!keyword) return list
  return list.filter(item => (
    String(item?.label || '').toLowerCase().includes(keyword)
    || String(item?.key || '').toLowerCase().includes(keyword)
    || String(item?.subtitle || '').toLowerCase().includes(keyword)
  ))
})

/**
 * 切换栏宽度：宿主弹框宽度要**加上这一栏**（与关系弹框同一口径：`base + 236`）。
 * 说明列 340px 那套宽度不动，只是整体右移一栏。
 */
const modalWidth = computed(() => {
  // 用户 2026-10-14 截图：「加了对象清单栏后身份面板被压窄，"主来源表"挤成竖排」⇒ 全量身份编辑多给 40px，
  // 带清单栏再多一栏（236）。只读摘要态内容少，沿用窄一档（1060）。
  // 2026-10-15：**不再用 `showIdentityPanel` 当条件**（它是"是否已配身份"，而面板是无条件渲染的）——
  // 用它会得到 640px 的宿主 + 满内容 ⇒ 项目 507 里"编辑对象"弹框整体挤压。宽度只跟随面板形态与切换栏。
  const base = identitySummaryMode.value ? 1060 : 1280
  return `min(${base + (showObjectNav.value ? 236 : 0)}px, calc(100vw - 48px))`
})

/** 表单稳定了（打开时的自动预填已落地）⇒ 通知宿主记基线，"切换对象时有没有未保存改动"靠它判断。 */
watch(
  () => [props.open, String(props.formData?.class_name || '')],
  async ([open]) => {
    if (!open) return
    await nextTick()
    emit('ready')
  },
  { immediate: true },
)

// 打开/切换后把**当前对象**滚进可视区：对象多的时候（项目 395 有 15 个）高亮的那条会在列表外面，
// 用户看不到"我现在在哪一条"（真机实测：设备那条在可视区外）。
const navListRef = ref(null)
watch(
  () => [props.open, props.navActiveObjectKey],
  async ([open]) => {
    if (!open) return
    await nextTick()
    const on = navListRef.value?.querySelector?.('.object-nav-item.is-on')
    on?.scrollIntoView?.({ block: 'nearest' })
  },
  { immediate: true },
)

function handleNavObjectClick(item) {
  if (!item?.key) return
  if (props.isEditing && String(item.key) === String(props.navActiveObjectKey || '')) return
  emit('select-object', { key: String(item.key) })
}

// 保存被禁用时告诉用户缺什么（灰按钮不解释原因，用户只能猜）
const saveBlockedReason = computed(() => {
  const missing = []
  if (!String(props.formData.class_name || '').trim()) missing.push(t('对象英文名'))
  if (!String(props.formData.class_alias || '').trim()) missing.push(t('对象中文名'))
  return missing.length ? t('还需填写：{0}', [missing.join('、')]) : ''
})

function handleDomainChange(value) {
  if (value === '__add_new__') {
    showNewDomainInput.value = true
    nextTick(() => {
      newDomainInputRef.value?.focus()
    })
  }
}

async function confirmAddDomain() {
  if (!newDomainName.value.trim()) {
    showNewDomainInput.value = false
    props.formData.domain = ''
    return
  }

  emit('add-domain', newDomainName.value.trim())
  newDomainName.value = ''
  showNewDomainInput.value = false
}

function handleCancel() {
  showNewDomainInput.value = false
  newDomainName.value = ''
  emit('cancel')
}

function handleOk() {
  if (!canSave.value) return
  /**
   * ⚠️ 用户 2026-10-13 现场："ID 表达式我们之前专门去掉了用户填写的部分，都是系统自动确认的，
   * 不应该报这个（请补全对象 ID 表达式。）"。
   *
   * 事实：`id_expression` 由 `identityRuleExpression.js` **系统生成**（弹框自 2026-10-10 起没有任何手填入口），
   * 写入层却按 `source_key_fields` + `id_expression` **成对校验** —— 历史数据 / 直映 / 迁移包进来的对象
   * 可能只带了身份字段没带表达式 ⇒ 保存被后端拒，而用户在界面上**找不到那个字段**，无从下手。
   * 所以保存前先把它补出来（有主表 + 身份字段就一定能生成）；补不出来（身份还没配全）时**不拦保存**，
   * 只提示用户真正能做的动作，避免变成新的硬门禁。
   */
  if (!ensureIdentityExpression()) {
    const rule = props.formData.identity_rule && typeof props.formData.identity_rule === 'object'
      ? props.formData.identity_rule
      : {}
    const fields = (Array.isArray(rule.source_key_fields) ? rule.source_key_fields : []).filter(Boolean)
    const hasTable = Boolean(String(rule.primary_source_table || '').trim())
    const hasExpression = Boolean(String(rule.id_expression || '').trim())
    if (!hasExpression && hasTable && !fields.length) {
      message.warning(t('还没选身份字段：对象 ID 表达式由系统按「主来源表 + 身份字段」自动生成，选上字段更稳'))
    }
  }
  emit('ok')
}

function parseSourceTableKey(value) {
  return sourceTableOptions.value.find(option => option.value === value)?.table || null
}

function ensureIdentityRule() {
  if (!props.formData.identity_rule || typeof props.formData.identity_rule !== 'object') {
    props.formData.identity_rule = {}
  }
  return props.formData.identity_rule
}

/**
 * 用户 2026-10-09：**物化口径**（`row_policy`）—— 与目标系统无关的对象级语义。
 *
 * - `per_row`（默认）：每行一个身份，身份必须逐行唯一；
 * - `distinct_by_identity`：**去重维对象** —— 源里同一身份多行是预期的，物化时按身份收敛为一行
 *   （典型场景：库存台账 `dds_mkt_in_stock_detail` 里隐含的仓库维度，500 行台账只有 329 个仓库）。
 *
 * 事实源是 `identity_rule`；平台侧会把它提升为一等字段 `object_row_policy` 下发给 data-sync 的四个目标。
 */
const identityRowPolicy = computed(() => {
  const rule = props.formData.identity_rule || {}
  const value = String(rule.row_policy || 'per_row').trim().toLowerCase()
  return value === 'distinct_by_identity' ? 'distinct_by_identity' : 'per_row'
})

function setIdentityRowPolicy(value) {
  const rule = ensureIdentityRule()
  rowPolicyManualOverride.value = true
  rule.row_policy = value === 'distinct_by_identity' ? 'distinct_by_identity' : 'per_row'
}

function handleSourceTableChange(value) {
  const table = parseSourceTableKey(value)
  const rule = ensureIdentityRule()
  if (!table) return
  const name = tableName(table)
  const id = datasourceId(table)
  const schema = schemaName(table)
  const tableRef = String(text(table.tableRef, table.table_ref)).trim()
  const datasourceName = String(text(table.datasourceName, table.datasource_name)).trim()
  rule.datasource_id = id || null
  rule.datasource_name = datasourceName || null
  rule.primary_source_table = name
  rule.source_schema = schema || null
  rule.table_ref = tableRef || null
  rule.source_key_fields = []
  rule.source_key_mappings = undefined
  rule.id_expression = ''
  delete rule.sample_validation
  rule.strategy = 'declared_pk'
  props.formData.source_table = name
  props.formData.source_refs = [{
    datasource_id: id || null,
    datasource_name: datasourceName || null,
    schema_name: schema || null,
    table_name: name,
    table_ref: tableRef || null,
    role: 'primary',
  }]
  props.formData.identity_validation = null
  // 主表变化即重新定义身份，清空扩展来源表
  extensionTables.value = []
}

function handleIdentityFieldsChange(value) {
  const rule = ensureIdentityRule()
  const fields = Array.isArray(value) ? value.filter(Boolean) : []
  rule.source_key_fields = fields
  props.formData.source_fields = fields
  rebuildIdentity()
}

/**
 * 身份表达式前缀：已有 `id_expression` 时**原样沿用**它的前缀段（`{namespace}_Class` 这类平台口径
 * 不能被 class_name 覆盖）；没有表达式时才用英文名。
 */
function deriveIdentityPrefix(rule = {}, className = '') {
  return identityExpressionPrefix(rule?.id_expression, className)
}

/**
 * 用户手改「对象英文名」：只同步身份表达式前缀，**不重算其它字段**。
 * - 前缀是旧英文名（历史对象）→ 整体换成新名；
 * - 前缀是 `{namespace}_旧名`（平台口径）→ 保留 `{namespace}_`，只替换结尾的旧名；
 * - 前缀与旧名无关（自定义）→ 原样保留。
 */
function handleClassNameEdit(value) {
  if (identitySummaryMode.value) return
  const next = String(value || '').trim()
  if (!next) return
  const previous = lastClassName
  const prefix = String(identityPrefix.value || '').trim()
  const renamed = renameIdentityPrefix(prefix, previous, next)
  if (renamed === prefix) return
  identityPrefix.value = renamed
  syncIdExpression()
}

function buildIdExpression(rule = {}) {
  // 表达式只在 identityRuleExpression.js 里构造（手动建模弹框的字段行「主键」勾选
  // 也写同一份 identity_rule，两处必须一致，否则写入层按成对校验直接拒绝）。
  return buildIdentityExpression(rule, { prefix: identityPrefix.value || props.formData.class_name })
}

function syncIdExpression(rule = ensureIdentityRule()) {
  rule.id_expression = buildIdExpression(rule)
  delete rule.sample_validation
  props.formData.identity_validation = null
}

/**
 * 补齐"系统自动生成"的对象 ID 表达式（用户 2026-10-13）。
 * 有主来源表 + 身份字段、但 `id_expression` 为空时按同一份构造器生成；返回是否真的补了。
 * 打开弹框时先补一次（历史数据可能缺），保存前再补一次（保险），见 `handleOk`。
 */
function ensureIdentityExpression() {
  const rule = ensureIdentityRule()
  const fields = (Array.isArray(rule.source_key_fields) ? rule.source_key_fields : []).filter(Boolean)
  if (!fields.length) return false
  if (String(rule.id_expression || '').trim()) return false
  const next = buildIdExpression(rule)
  if (!next) return false
  rule.id_expression = next
  return true
}

// ── 多表合一（扩展来源表） ──
const extensionTables = ref([])

function sourceTableByKey(key) {
  const opt = sourceTableOptions.value.find(item => item.value === key)
  return opt ? opt.table : null
}

function extensionFieldOptions(key) {
  const table = sourceTableByKey(key)
  const fields = table?.fields || table?.columns || []
  return (Array.isArray(fields) ? fields : [])
    .map(field => {
      const name = fieldName(field)
      if (!name) return null
      const display = fieldDisplayName(field)
      const type = fieldType(field)
      return {
        value: name,
        label: [
          display && display !== name ? `${display}（${name}）` : name,
          type,
        ].filter(Boolean).join(' · '),
      }
    })
    .filter(Boolean)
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
  const rule = ensureIdentityRule()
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
      const table = sourceTableByKey(ext.key)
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

// 用户 2026-10-10：**不再有 AI 取名**，英文名变化只做"同步身份表达式前缀"这一件事。
// ⚠️ 2026-10-19 根治：这里只**记录**英文名，不再重算表达式 —— 父组件装载/切换对象时 class_name
// 也会变（不是改名），重算会丢掉 `{namespace}_` 前缀并清空 sample_validation。用户改名走模板上的
// `@change="handleClassNameEdit"`，那条路径才重算。
watch(() => props.formData.class_name, className => {
  lastClassName = String(className || '').trim()
})

// 父组件装载/切换对象时，前缀跟着「已有表达式」走（没有表达式才回落到英文名）
watch(() => props.formData.identity_rule?.id_expression, expression => {
  if (identitySummaryMode.value) return
  const head = String(expression || '').split(':')[0].trim()
  if (head) identityPrefix.value = head
})

/**
 * 「对象生成方式」的数据判定（用户 2026-10-10）：
 * 判定规则在 `objectRowPolicyDecision.js`（纯函数）；这里只做两件事——
 * ① 把样本指标喂给共享控件；② 有依据时**平台自己把值定下来**（用户没手动改过才写）。
 */
const rowPolicyValidationAttempted = computed(() => Boolean(
  props.formData.identity_validation || identityRule.value.sample_validation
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
  // 只读摘要模式绝不改规则（"打开看一眼"不该把 row_policy 写进本体）
  if (identitySummaryMode.value) return
  const patch = recommendedRowPolicyPatch(decision, { manualOverride: rowPolicyManualOverride.value })
  if (!patch) return
  const rule = ensureIdentityRule()
  if (String(rule.row_policy || 'per_row') === patch) return
  rule.row_policy = patch
})

function validateIdentity() {
  // 样本校验是可选依据：把当前身份规则快照交给工作台做确定性校验，
  // 校验期间置 loading，结果回填 formData.identity_validation 后由 watch 复位。
  if (!identityFields.value.length) return
  identityValidating.value = true
  const rule = ensureIdentityRule()
  emit('validate-identity', {
    identity_rule: { ...rule },
    source_refs: Array.isArray(props.formData.source_refs) ? props.formData.source_refs : [],
  })
}

// 身份校验结果回填（父组件写入 identity_validation）或弹框重新打开时复位 loading。
watch(() => props.formData.identity_validation, () => {
  identityValidating.value = false
})

// 监听 open 变化，重置新建域状态与「对象生成方式」的手动覆盖标记
watch(() => props.open, (newVal) => {
  if (!newVal) {
    showNewDomainInput.value = false
    newDomainName.value = ''
    identityValidating.value = false
  } else {
    // 每次打开都是一次新会话：允许数据判定结果重新接管「对象生成方式」
    rowPolicyManualOverride.value = false
    // 前缀沿用已有身份表达式（`{namespace}_Class` 不能被英文名覆盖）；新建对象没有表达式才用英文名
    identityPrefix.value = deriveIdentityPrefix(
      props.formData.identity_rule,
      props.formData.class_name,
    )
    lastClassName = String(props.formData.class_name || '').trim()
    identityValidating.value = false
    initExtensionTables()
  }
})
</script>

<template>
  <!-- 用户 2026-10-14：「编辑对象、编辑属性的弹框都那么宽，右侧也太宽了吧？」——
       宽度**跟着内容走**：全量身份编辑（控件 + 右侧 340px 说明列）才需要 1240；
       只读摘要（本体模型宿主编辑已有对象）内容只有半栏，用 1020，右栏不再空一大片。
       带对象切换栏时再整体加一栏 236px（见 `modalWidth`）。 -->
  <a-modal
    :open="open"
    :title="isEditing ? $t('编辑对象') : $t('创建对象')"
    :width="modalWidth"
    :mask-closable="false"
    :ok-text="isEditing ? $t('保存') : $t('创建')"
    :cancel-text="$t('取消')"
    :confirm-loading="loading"
    :ok-button-props="{ disabled: !canSave }"
    @cancel="handleCancel"
    @ok="handleOk"
  >
    <!-- 底部：左侧挂「逐个编辑属性（N）」入口（用户 2026-10-13：一个属性一个属性地开关弹框太慢）——
         与对象本身的字段放一起，但**不是**把属性表单塞进这个弹框：点它由宿主打开"可切换的属性弹框"。 -->
    <template #footer>
      <div class="object-modal-footer">
        <a-button
          v-if="isEditing && attributeCount >= 0"
          type="link"
          class="object-modal-footer__entry"
          @click="$emit('edit-attributes')"
        >
          <UnorderedListOutlined />
          {{ $t('逐个编辑属性（\u007b0\u007d）', [attributeCount]) }}
        </a-button>
        <span class="object-modal-footer__spacer" />
        <a-button @click="handleCancel">{{ $t('取消') }}</a-button>
        <a-button type="primary" :loading="loading" :disabled="!canSave" @click="handleOk">
          {{ isEditing ? $t('保存') : $t('创建') }}
        </a-button>
      </div>
    </template>
    <a-form
      layout="vertical"
      class="object-form"
      :model="formData"
    >
      <div class="object-edit-shell" :class="{ 'has-nav': showObjectNav }">
        <!-- 左栏：对象清单（用户 2026-10-14：「要在编辑对象弹框可以切换对象」）——
             与「编辑关系」弹框的切换栏同一套交互与外观：搜一条、点一条、改完接着下一条。 -->
        <aside v-if="showObjectNav" class="object-nav">
          <a-input
            v-model:value="navSearch"
            class="object-nav-search"
            size="small"
            allow-clear
            :placeholder="$t('搜索对象')"
          />
          <div ref="navListRef" class="object-nav-list">
            <button
              v-if="!isEditing"
              type="button"
              class="object-nav-item is-on"
              :title="$t('正在新建对象（还没保存）')"
            >
              <span class="object-nav-name">{{ $t('新对象（未保存）') }}</span>
              <em class="object-nav-tag">{{ $t('新建') }}</em>
            </button>
            <button
              v-for="item in navFilteredObjects"
              :key="item.key"
              type="button"
              class="object-nav-item"
              :class="{ 'is-on': isEditing && String(item.key) === String(navActiveObjectKey) }"
              :title="[item.label, item.subtitle, item.locked ? $t('已锁定') : ''].filter(Boolean).join(' · ')"
              @click="handleNavObjectClick(item)"
            >
              <span class="object-nav-text">
                <span class="object-nav-name">{{ item.label }}</span>
                <em v-if="item.subtitle" class="object-nav-sub">{{ item.subtitle }}</em>
              </span>
              <em v-if="item.locked" class="object-nav-locked">{{ $t('锁') }}</em>
            </button>
            <div v-if="!navFilteredObjects.length" class="object-nav-empty">{{ $t('没有匹配的对象') }}</div>
          </div>
          <!-- 已经在新对象上时不重复触发（宿主会先问"丢掉未保存的吗"） -->
          <a-button
            size="small"
            class="object-nav-add"
            :disabled="!isEditing"
            @click="isEditing && $emit('create-object')"
          >
            {{ $t('＋ 新建对象') }}
          </a-button>
        </aside>
        <div class="object-edit-main">
      <div class="object-form-columns" :class="{ 'is-split': true, 'is-summary': identitySummaryMode }">
        <section class="object-form-section basic-section">
          <div class="section-heading">
            <div>
              <h3>{{ $t('基础信息') }}</h3>
              <p>{{ $t('定义对象的技术名称、展示别名和所属业务域。') }}</p>
            </div>
          </div>
          <div class="form-grid two-columns">
            <a-form-item
              :label="$t('对象英文名')"
              name="class_name"
              required
              :rules="[
                { required: true, message: $t('请输入对象英文名') },
                { pattern: /^[A-Za-z][A-Za-z0-9]{0,63}$/, message: $t('英文名需为字母开头的英文标识，如 CustomerProfile') },
              ]"
            >
              <a-input
                v-model:value="formData.class_name"
                :placeholder="$t('如: Customer')"
                :disabled="classNameLocked"
                @change="event => handleClassNameEdit(event?.target?.value ?? event)"
              />
            </a-form-item>
            <a-form-item
              :label="$t('对象中文名')"
              name="class_alias"
              required
              :rules="[
                { required: true, message: $t('请输入对象中文名') },
                { pattern: /[\u3400-\u9fff]/, message: $t('中文名需包含中文，如：客户') },
                { max: 20, message: $t('中文名不超过 20 个字') },
              ]"
            >
              <a-input
                v-model:value="formData.class_alias"
                :placeholder="$t('如: 客户')"
              />
            </a-form-item>
          </div>
          <a-form-item :label="$t('对象类型')">
            <a-select v-model:value="formData.entity_type" :placeholder="$t('请选择对象类型')">
              <a-select-option value="business_entity">{{ $t('业务实体') }}</a-select-option>
              <a-select-option value="association_entity">{{ $t('业务关联实体') }}</a-select-option>
              <a-select-option
                v-if="formData.entity_type && !['business_entity', 'association_entity'].includes(formData.entity_type)"
                :value="formData.entity_type"
              >{{ formData.entity_type }}</a-select-option>
            </a-select>
            <div class="form-hint">{{ $t('业务关联实体有独立业务身份或业务属性，仍作为真实对象；纯技术桥表请在关系映射中绑定。对象类型由业务含义决定，不按表名或外键自动判定。') }}</div>
          </a-form-item>
          <a-form-item :label="$t('所属域')">
            <div class="domain-select-wrap">
              <a-select
                v-model:value="formData.domain"
                :placeholder="$t('请选择域')"
                allow-clear
                style="width: 100%"
                @change="handleDomainChange"
              >
                <a-select-option
                  v-for="d in domains"
                  :key="d.id"
                  :value="d.id"
                >
                  {{ d.name }}
                </a-select-option>
                <a-select-option
                  v-if="canEdit"
                  value="__add_new__"
                > {{ $t('+ 新建域') }} </a-select-option>
              </a-select>
              <a-input
                v-if="showNewDomainInput"
                ref="newDomainInputRef"
                v-model:value="newDomainName"
                :placeholder="$t('输入新域名称，回车确认')"
                style="margin-top: 8px"
                @pressEnter="confirmAddDomain"
                @blur="confirmAddDomain"
              />
            </div>
          </a-form-item>
          <a-form-item :label="$t('描述')">
            <a-textarea
              v-model:value="formData.description"
              :placeholder="$t('请输入对象描述...')"
              :rows="2"
            />
          </a-form-item>
          <!-- 「主来源表 / 身份字段 / 扩展来源表 / 生成方式 / 样本校验」整块已抽成共享面板
               `ObjectIdentityPanel.vue`（用户 2026-10-13 A 案：**一份实现、两处显示** ——
               对象弹框与属性弹框（身份字段那条属性）编辑的是同一份 `identity_rule`）。
               注意：**创建对象时属性还不存在**，所以身份只能在这里设 ⇒ 对象弹框必须保留完整面板。 -->
        </section>

        <!-- 「对象身份与来源」= 共享面板（与属性弹框同一份实现，用户 2026-10-13 A 案）。
             编辑已有对象时本体模型宿主传 `summary` ⇒ 这里只显示只读摘要 + 「去主键属性里编辑」；
             创建对象（含画布「新建对象」）与工作台身份弹框维持 `full`。 -->
        <section class="object-form-section identity-section">
          <div class="section-heading">
            <div>
              <h3>{{ $t('对象身份与来源') }}</h3>
              <p>{{ $t('关系数据生成与数据同步只使用这里声明的身份规则。') }}</p>
            </div>
          </div>
          <ObjectIdentityPanel
            :open="open"
            :mode="identitySummaryMode ? 'summary' : 'full'"
            :form-data="formData"
            :source-schema-tables="sourceSchemaTables"
            @validate-identity="payload => emit('validate-identity', payload)"
            @edit-in-full="emit('edit-identity-attribute')"
          />
        </section>      </div>
        </div>
      </div>
      <!-- 保存按钮为什么是灰的：把缺的字段直接写出来（否则用户只能对着灰按钮猜） -->
      <div v-if="saveBlockedReason" class="object-save-blocked-hint">
        {{ saveBlockedReason }}
      </div>
    </a-form>
  </a-modal>
</template>

<style scoped>
/* 弹框底部：「逐个编辑属性（N）」靠左，取消/保存靠右（用户 2026-10-13） */
.object-modal-footer {
  display: flex;
  align-items: center;
  gap: 8px;
}
.object-modal-footer__spacer { flex: 1 1 auto; }
.object-modal-footer__entry {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: auto;
  padding: 0;
  font-size: 12.5px;
}

.object-form {
  max-height: min(64vh, 640px);
  overflow-y: auto;
  padding-right: 6px;
}

.object-form :deep(.ant-form-item) {
  margin-bottom: 12px;
}

.object-form :deep(.ant-form-item-label) {
  padding-bottom: 3px;
}

.object-form-section {
  padding: 0 0 12px;
}

.object-form-section + .object-form-section {
  padding-top: 12px;
  border-top: 1px solid #e5e7eb;
}

/* ── 左右分栏：左基础信息 + 右对象身份与来源（选择主来源表后才显示第二栏） ──
   用户 2026-10-14：身份面板的说明文字挪到了"每个表单的右侧" ⇒ 右栏要更宽
   （否则控件被挤到没宽度，说明也会折成很多行，反而更长）。 */
.object-form-columns {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
}

/* ── 左栏对象清单（用户 2026-10-14）：与「编辑关系」弹框的切换栏同一套数值 ──────────── */
.object-edit-shell { display: block; }
.object-edit-shell.has-nav { display: flex; align-items: flex-start; gap: 16px; }
.object-edit-main { flex: 1 1 auto; min-width: 0; }
.object-nav {
  flex: 0 0 220px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 62vh;
  padding-right: 12px;
  border-right: 1px solid #eef2f7;
}
.object-nav-search { width: 100%; }
.object-nav-list { flex: 1 1 auto; overflow-y: auto; display: flex; flex-direction: column; gap: 4px; }
.object-nav-item {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  padding: 6px 8px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: #334155;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}
.object-nav-item:hover { background: #eef2ff; color: #4338ca; }
.object-nav-item.is-on { background: #4f46e5; border-color: #4f46e5; color: #fff; }
.object-nav-text { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; gap: 0; }
.object-nav-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.object-nav-sub { color: #94a3b8; font-size: 10.5px; font-style: normal; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.object-nav-item.is-on .object-nav-sub { color: rgba(255, 255, 255, .8); }
.object-nav-locked {
  flex: none;
  padding: 0 5px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 9.5px;
  font-style: normal;
  line-height: 14px;
}
.object-nav-item.is-on .object-nav-locked { background: rgba(255, 255, 255, .92); }
.object-nav-tag {
  flex: none;
  padding: 0 5px;
  border-radius: 999px;
  background: #fff;
  color: #4338ca;
  font-size: 9.5px;
  font-style: normal;
  line-height: 14px;
}
.object-nav-empty { padding: 8px 2px; color: #94a3b8; font-size: 11.5px; }
.object-nav-add { width: 100%; }

@media (max-width: 900px) {
  .object-edit-shell.has-nav { flex-direction: column; }
  .object-nav { flex: 1 1 auto; width: 100%; max-height: 30vh; padding-right: 0; border-right: 0; border-bottom: 1px solid #eef2f7; padding-bottom: 10px; }
}

/* 保存门禁说明：缺字段时说明原因，不做左侧竖条装饰（用户设计口径） */
.object-save-blocked-hint {
  margin-top: 12px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.object-form-columns.is-split {
  /* 右栏（身份与来源）要装下"控件 + 右侧 340px 说明列"两列 ⇒ 给它更多宽度（0.8 : 1.45）。
     两栏比例变了要一起看 `ObjectIdentityPanel` 的 `.identity-row`（说明列 340px）。 */
  grid-template-columns: minmax(0, 0.8fr) minmax(0, 1.45fr);
  align-items: start;
  gap: 16px;
}

/* 只读摘要态（`identityMode: summary`）：右栏只有半栏内容（没有 340px 说明列），
   所以收窄比例，让两栏看起来均衡、不留大片空白（用户 2026-10-14：「右侧也太宽了吧」）。 */
.object-form-columns.is-split.is-summary {
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.12fr);
}

.object-form-columns.is-split .identity-section {
  padding: 12px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.source-table-block {
  padding-top: 4px;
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

.field-label-row :deep(.ant-tag) {
  margin-right: 0;
  font-size: 12px;
  line-height: 20px;
}

.section-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}

.section-heading h3 {
  margin: 0;
  color: #1f2937;
  font-size: 14px;
  font-weight: 600;
}

.section-heading p {
  margin: 3px 0 0;
  color: #6b7280;
  font-size: 12px;
  line-height: 1.5;
}

.section-heading :deep(.ant-tag) {
  margin-right: 0;
  font-size: 12px;
  line-height: 20px;
}

.form-grid {
  display: grid;
  gap: 12px;
}

.two-columns {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.domain-select-wrap {
  display: flex;
  flex-direction: column;
}

/* 手动指定对象身份提示：与平台中性灰风格一致，紧凑不喧宾夺主。 */
.identity-hint {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  margin-bottom: 12px;
  padding: 7px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.identity-hint-icon {
  flex: 0 0 auto;
  margin-top: 2px;
  color: #94a3b8;
  font-size: 13px;
}

.form-hint {
  display: block;
  margin-top: 4px;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.5;
}

.extension-tables {
  display: grid;
  gap: 8px;
  width: 100%;
}

.extension-table-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr) 28px;
  align-items: start;
  gap: 6px;
}

.extension-table-row :deep(.ant-select) {
  width: 100%;
}

.identity-issue-alert {
  margin-bottom: 10px;
}

.identity-issue-alert :deep(.ant-alert-message) {
  font-size: 12px;
}

.source-table-empty-alert {
  margin-bottom: 8px;
}

.source-table-empty-alert :deep(.ant-alert-message) {
  font-size: 12px;
}

.source-table-empty-alert :deep(.ant-alert-description) {
  font-size: 12px;
  line-height: 18px;
}

.identity-validation-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.identity-validation-row span {
  color: #94a3b8;
  font-size: 12px;
  line-height: 18px;
}

.identity-validation-metrics {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 10px;
}

.identity-validation-metrics .identity-scan-scope {
  color: #94a3b8;
  font-size: 12px;
}

/* 主来源表下拉：默认随输入框宽度会太窄，展开后按内容加宽并封顶，长标签省略号截断。 */
:global(.object-source-table-dropdown) {
  min-width: 360px;
  max-width: min(480px, calc(100vw - 32px));
}

:global(.object-source-table-dropdown .ant-select-item-option-content) {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (max-width: 640px) {
  .two-columns {
    grid-template-columns: 1fr;
  }
}
</style>


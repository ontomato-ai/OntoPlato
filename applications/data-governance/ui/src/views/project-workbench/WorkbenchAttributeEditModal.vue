<script setup>
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import WorkbenchAttributeContractForm from './WorkbenchAttributeContractForm.vue'
import WorkbenchAttributeFieldMapping from './WorkbenchAttributeFieldMapping.vue'
import ObjectIdentityPanel from '@/views/ontology-modeling/components/ObjectIdentityPanel.vue'
import { isIdentityFieldOf } from '@/views/ontology-modeling/components/objectIdentityShared.js'
import { incompatibleConstraintFields } from './attributeContractForm.js'
import { attributeEditorWritePolicy, conflictingManualWriters } from './systemIdentityEditor.js'
import { t } from '@/i18n'
const props = defineProps({
  open: { type: Boolean, default: false },
  saving: { type: Boolean, default: false },
  selectedNode: { type: Object, default: () => ({}) },
  attributeForm: { type: Object, default: null },
  attributeContractForm: { type: Object, default: () => ({}) },
  attributeAiSuggestion: { type: Object, default: null },
  attributeAiLoading: { type: Boolean, default: false },
  attributeAiError: { type: String, default: '' },
  intermediateColumn: Boolean,
  isCreating: { type: Boolean, default: false },
  // 字段映射编辑所需上下文（与手动建模工作台共用同一套组装/保存实现）
  projectId: { type: [String, Number], default: '' },
  ontologyId: { type: [String, Number], default: '' },
  sourceSchemaTables: { type: Array, default: () => [] },
  attributeMappings: { type: Array, default: () => [] },
  // 打开时定位到哪一页（默认基本信息；'contract' 由约束相关的入口指定）
  initialTab: { type: String, default: 'basic' },
  /**
   * 左侧「对象 / 属性」切换栏（用户 2026-10-13："能否增加多表、多属性的切换？…一个属性一个属性地编辑效率太低"）。
   * 父组件提供数据、也负责切换后的装载（含"未保存先保存"），弹框只负责显示与 emit。不传就**完全不影响**现有用法
   * （系统设置/插件页等调用点零改动）。
   *   · objects:   [{ key, label, count }]        可切换的本体对象（多表）
   *   · attributes:[{ key, label, type, isIdentity, mapped }]  当前对象的属性清单（多属性）
   */
  navObjects: { type: Array, default: () => [] },
  navAttributes: { type: Array, default: () => [] },
  navActiveObjectKey: { type: String, default: '' },
  navActiveAttributeKey: { type: String, default: '' },
  navLoading: { type: Boolean, default: false },
  /**
   * 对象身份与来源的编辑视图（用户 2026-10-13 A 案第 2 步）：与对象弹框的 `formData` **同形**，
   * 由父组件持有、面板就地写入 `identity_rule` ⇒ 保存时父组件走对象接口落库。
   * 不传就完全不影响现有用法（系统设置/插件页等调用点零改动）。
   */
  attributeIdentityForm: { type: Object, default: null },
  /** 宿主按当前节点原始 payload 判定后的系统身份标志，避免表单归一化时丢 generation_spec。 */
  systemGeneratedIdentity: { type: Boolean, default: false },
  /**
   * 「回到对象编辑」入口（用户 2026-10-14：对象 → 逐个编辑属性 → 要能走回来，才闭环）。
   * 宿主给 true 才显示；点它 emit `open-object-editor`，由宿主关本弹框、开该对象的对象弹框。
   * 不传就完全不显示（系统设置 / 插件页 / 其它复用点零改动）。
   */
  canOpenObjectEditor: { type: Boolean, default: false },
})

// 字段映射已并入「基本信息」（字段映射是本体属性的根本内容，不该另占一页），
// 弹框只剩「基本信息 / 约束与生成」两页；历史上父组件可能仍传 requestedTab: 'mapping'，
// 这里统一兜底到基本信息页，避免 activeKey 指向不存在的页签导致内容空白。
const ATTRIBUTE_MODAL_TABS = ['basic', 'contract', 'identity']

function normalizeAttributeModalTab(tab) {
  const key = String(tab || '').trim()
  return ATTRIBUTE_MODAL_TABS.includes(key) ? key : 'basic'
}

/**
 * 只有**身份字段**这条属性才显示「对象身份」（用户 2026-10-13 A 案第 2 步）。
 * 判据：属性自己的 `is_primary_key`，加一层"身份字段名匹配"兜底（见 `isIdentityFieldOf`）。
 * 新建态属性还不存在、也不可能是身份字段 ⇒ 永不显示（身份只能在对象弹框里设，那是 A 案的硬约束）。
 */
const writePolicy = computed(() => attributeEditorWritePolicy(
  props.attributeForm || {},
  props.systemGeneratedIdentity,
))
const isSystemGeneratedIdentity = computed(() => writePolicy.value.isSystemIdentity)
const showFieldMapping = computed(() => !props.intermediateColumn && !isSystemGeneratedIdentity.value && props.attributeForm?.enabled !== false)
const conflictingIdentityMappings = computed(() => conflictingManualWriters(props.attributeMappings))
const showIdentityPanel = computed(() => {
  if (isSystemGeneratedIdentity.value) return true
  if (!props.attributeIdentityForm || props.isCreating) return false
  const attributeKey = String(props.attributeForm?.name || '').trim()
  return Boolean(props.attributeForm?.is_pk)
    || isIdentityFieldOf(props.attributeIdentityForm, attributeKey)
    || isSystemGeneratedIdentity.value
})

const activeAttributeTab = ref('basic')
const fieldMappingRef = ref(null)

// 字段映射不再自带保存：保存属性时把当前映射配置一并交给父组件提交（单一保存入口）
function pendingFieldMappingDefinitions() {
  if (!showFieldMapping.value) return []
  return fieldMappingRef.value?.pendingDefinitions?.() || []
}

function handleSave() {
  if (isSystemGeneratedIdentity.value) return
  // 保存前把「该类型与来源的关系」就地讲清楚（不阻断保存：真正的门禁在后端发布预检，
  // 前端只负责让用户在点保存这一刻知道自己选了什么）。
  const option = selectedTypeOption.value
  if (!showFieldMapping.value) saveStateHint.value = ''
  else if (option?.state === 'blocked') {
    saveStateHint.value = t('当前类型「{0}」与来源字段无法直连，已按你的选择保存；发布前需要先解决映射（{1}）', [option.value, option.note || t('原因见上方提示')])
  } else if (option?.state === 'needs_transform') {
    saveStateHint.value = t('当前类型「{0}」需要显式转换才能映射，已按你的选择保存；建议先「采用建议转换」', [option.value])
  } else {
    saveStateHint.value = ''
  }
  emit('save', { fieldMappingDefinitions: pendingFieldMappingDefinitions() })
}

watch(() => props.attributeAiSuggestion, suggestion => {
  if (suggestion) activeAttributeTab.value = 'contract'
})

watch(() => props.open, open => {
  if (!open) return
  const next = normalizeAttributeModalTab(
    props.initialTab || (props.attributeAiSuggestion ? 'contract' : 'basic'),
  )
  activeAttributeTab.value = next === 'identity' && !showIdentityPanel.value ? 'basic' : next
})

// 左侧切换栏切到"不是身份字段"的属性时，身份页签会消失 ⇒ 别把用户留在空白页上。
watch(showIdentityPanel, visible => {
  if (!visible && activeAttributeTab.value === 'identity') activeAttributeTab.value = 'basic'
})

const emit = defineEmits([
  'close',
  'save',
  'field-mapping-saved',
  'update:attribute-contract-form',
  'request-attribute-type-change',
  'request-attribute-ai-suggestion',
  'apply-attribute-ai-suggestion',
  // 左侧切换栏（父组件装载新目标；见 `navObjects/navAttributes` 的注释）
  'select-object',
  'select-attribute',
  'create-attribute',
  // 身份样本校验（面板 emit，父组件调对象身份校验接口并回填结果）
  'validate-identity',
  // 闭环：回到该对象的「编辑对象」弹框（见 `canOpenObjectEditor`）
  'open-object-editor',
  'edit-object-identity',
  'remove-conflicting-identity-mapping',
  // 表单稳定（自动预填已落地）——父组件据此记"脏检查基线"
  'ready',
])

function handleAttributeTypeChange(toType) {
  emit('request-attribute-type-change', {
    fromType: props.attributeForm?.type,
    toType,
    incompatibleFields: incompatibleConstraintFields(
      props.attributeContractForm,
      props.attributeForm?.type,
      toType,
    ),
  })
}

const attributeTypeOptions = [
  { value: 'varchar', label: 'varchar' },
  { value: 'text', label: 'text' },
  { value: 'int', label: 'int' },
  { value: 'bigint', label: 'bigint' },
  { value: 'double', label: 'double' },
  { value: 'decimal', label: 'decimal' },
  { value: 'timestamp', label: 'timestamp' },
  { value: 'date', label: 'date' },
  { value: 'boolean', label: 'boolean' },
]

const canSave = computed(() => Boolean(
  props.attributeForm?.name?.trim() && props.attributeForm?.alias?.trim(),
))

// ── 数据类型的三态提示（用户 2026-10-11 现场：「选类型时看不到选了能不能映射」）──────────
// 数据来自 `GET /v1/ontology/{oid}/attributes/{aid}/type-options`：
//   direct（可直接映射）/ needs_transform（需显式转换，附样本验证过的格式）/ blocked（阻断）。
// 拉不到就整体降级：不显示任何标注，弹框功能不受影响。
const typeOptionStates = ref({})
const typeOptionsMeta = ref(null)
const applyingTransform = ref(false)
const saveStateHint = ref('')
let typeOptionsRequestId = 0

/** 拦截器已把 BaseResponse.data 解开，这里兼容"整包/已解包"两种形状。 */
function unwrapPayload(response) {
  if (!response || typeof response !== 'object') return {}
  const isEnvelope = Object.prototype.hasOwnProperty.call(response, 'code')
    || Object.prototype.hasOwnProperty.call(response, 'success')
  if (isEnvelope && response.data && typeof response.data === 'object') return response.data
  return response
}

/** 当前属性的 OntologyAttribute.id：优先节点 payload 的 id（结构化图谱里就是它）。 */
const currentAttributeId = computed(() => {
  const payload = props.selectedNode?.payload || {}
  const candidate = props.selectedNode?.attributeId
    ?? payload.id
    ?? payload.attribute_id
    ?? props.attributeMappings?.[0]?.rawDefinition?.attribute_id
    ?? null
  const numeric = Number(candidate)
  return Number.isInteger(numeric) && numeric > 0 ? numeric : null
})

/** 当前属性第一条映射定义的稳定键（= 后端 mapping_key，转换建议接口要的就是它）。 */
const currentMappingKey = computed(() => {
  const definition = (props.attributeMappings || [])[0] || {}
  return String(definition.mappingKey || definition.mappingId || definition.id || '').trim()
})

const TYPE_STATE_LABELS = {
  direct: t('可直接映射'),
  // ⚠️ 用户 2026-10-13：原来叫「不可直连」——"直连"是内部说法，用户在这里只是做映射，看不懂也不要紧但是**吓人**。
  // 现在说成"这个类型跟来源字段对不上"，并配上下面的具体原因（后端 note）。
  needs_transform: t('需先转换'),
  blocked: t('类型对不上'),
}

/**
 * 有没有"值得判断能否写入"的映射上下文（用户 2026-10-13）。
 *
 * ⚠️ 判据只能是**后端真的存在的映射定义**（`attributeMappings` —— 类型三态接口也是按它算的）。
 * 不能看字段映射子组件里的"当前选中"：它会给一个**兜底选中**（一张表 + 一个字段），
 * 于是"还没映射的属性"被误判成"已映射"，又冒出那句「类型对不上 / 该属性还没有映射来源字段」（实测踩到）。
 * 属性自己的 `source_table` 同理不算：那是本体里声明的来源，不代表已有映射。
 */
const hasMappingContext = computed(() => showFieldMapping.value && (props.attributeMappings || []).length > 0)

const attributeTypeOptionRows = computed(() => attributeTypeOptions.map(option => {
  const state = typeOptionStates.value[option.value] || {}
  return {
    ...option,
    state: String(state.state || ''),
    stateLabel: TYPE_STATE_LABELS[state.state] || '',
    note: String(state.note || ''),
    transformAdvice: state.transform_advice || null,
  }
}))

const selectedTypeOption = computed(() => (
  attributeTypeOptionRows.value.find(option => option.value === props.attributeForm?.type) || null
))

// 选中项的「就地提示」：直连 / 需转换（+ 转换建议）/ 阻断原因
const selectedTypeStateText = computed(() => {
  const option = selectedTypeOption.value
  if (!option?.state) return ''
  if (option.state === 'direct') return t('来源字段可直接写入该类型，不需要额外转换规则')
  if (option.state === 'needs_transform') {
    const advice = option.transformAdvice || {}
    const coverage = Number(advice.coverage)
    const parts = [
      advice.transform === 'date_format'
        ? t('日期转换：{0} → {1}', [advice.input_format || '-', advice.output_format || '-'])
        : t('类型转换：{0}', [advice.transform || 'type_cast']),
    ]
    if (Number.isFinite(coverage)) parts.push(t('覆盖 {0}% 样本', [Math.round(coverage * 100)]))
    if (advice.samples?.length) parts.push(t('样例：{0}', [advice.samples.slice(0, 3).join('、')]))
    return option.note ? `${option.note}（${parts.join('；')}）` : parts.join('；')
  }
  return option.note || t('该类型与来源字段无法直连')
})

const canApplyTransformAdvice = computed(() => Boolean(
  selectedTypeOption.value?.state === 'needs_transform'
  && selectedTypeOption.value?.transformAdvice
  && currentMappingKey.value,
))

/** `string` 是平台历史写死的默认类型（且不在候选清单里）：只有它（或空）才允许用来源类型预填。 */
function isHistoricalDefaultType(type) {
  const value = String(type || '').trim().toLowerCase()
  return !value || value === 'string'
}

/** 用 `default_type`（= 来源列的裁决类型）预填，**不覆盖用户已有的选择**。 */
function applyDefaultType(payload = {}) {
  const defaultType = String(payload?.default_type || '').trim()
  const currentType = String(props.attributeForm?.type || '').trim()
  if (!defaultType || defaultType === currentType) return
  if (!isHistoricalDefaultType(currentType)) return
  // 自动预填不是用户操作：显式传空 incompatibleFields，避免弹「切换类型会清除约束」确认框。
  // 父级仍会按新类型清掉不兼容约束（requestAttributeTypeChange → applyTypeChange）。
  emit('request-attribute-type-change', {
    fromType: currentType,
    toType: defaultType,
    incompatibleFields: [],
  })
}

function resetTypeOptions() {
  typeOptionStates.value = {}
  typeOptionsMeta.value = null
  saveStateHint.value = ''
}

async function loadAttributeTypeOptions() {
  const projectId = Number(props.projectId)
  const ontologyId = Number(props.ontologyId)
  const attributeId = currentAttributeId.value
  if (!projectId || !ontologyId || !attributeId || props.isCreating) {
    resetTypeOptions()
    return
  }
  const requestId = ++typeOptionsRequestId
  try {
    const response = await api.ontology.fetchAttributeTypeOptions(projectId, ontologyId, attributeId)
    if (requestId !== typeOptionsRequestId) return
    const payload = unwrapPayload(response)
    if (payload?.status !== 'ok') {
      resetTypeOptions()
      return
    }
    const map = {}
    for (const option of (payload.options || [])) {
      const value = String(option?.value || '').trim()
      if (value) map[value] = option
    }
    typeOptionStates.value = map
    typeOptionsMeta.value = payload
    saveStateHint.value = ''
    applyDefaultType(payload)
  } catch (error) {
    if (requestId !== typeOptionsRequestId) return
    // 降级：拉不到就什么都不标，绝不让弹框不可用（也不弹错误打扰用户）
    resetTypeOptions()
    console.warn('Failed to load attribute type options:', error)
  }
}

/** 采用建议转换：调既有 mapping-transform-advice（apply=true 落盘 + 重编译规则）。 */
async function applyTransformAdvice() {
  const advice = selectedTypeOption.value?.transformAdvice
  const mappingKey = currentMappingKey.value
  if (!advice) return
  if (!mappingKey) {
    message.warning(t('找不到该属性的字段映射定义，无法写入显式转换'))
    return
  }
  applyingTransform.value = true
  try {
    const response = await api.ontology.mappingTransformAdvice(
      Number(props.projectId),
      Number(props.ontologyId),
      { mapping_definition_id: mappingKey, apply: true },
    )
    const payload = unwrapPayload(response)
    if (payload?.status && payload.status !== 'applied') {
      message.warning(payload?.error || t('没有可自动推断的显式转换，未做修改'))
      return
    }
    const transform = String(payload?.transform || advice.transform || '').trim()
    const inputFormat = String(payload?.input_format || advice.input_format || '').trim()
    message.success(inputFormat
      ? t('已写入显式转换（{0}，输入格式 {1}）并重新编译映射规则', [transform || 'type_cast', inputFormat])
      : t('已写入显式转换（{0}）并重新编译映射规则', [transform || 'type_cast']))
    emit('field-mapping-saved', { mappingKey, applied: true })
    await loadAttributeTypeOptions()
  } catch (error) {
    message.error(
      error?.response?.data?.detail?.message
      || error?.response?.data?.detail
      || error?.message
      || t('采用建议转换失败'),
    )
  } finally {
    applyingTransform.value = false
  }
}

// 打开弹框 / 切换属性时拉三态选项（新建态属性还不存在，无法判定；编辑态才拉）
watch(() => [props.open, currentAttributeId.value], async () => {
  if (!props.open) {
    resetTypeOptions()
    return
  }
  await loadAttributeTypeOptions()
  // ✅ 告诉父组件"这份表单已经稳定了，可以记基线"（见父组件 `handleAttributeEditReady`）：
  // 三态选项会**自动预填默认类型**（`applyDefaultType` → emit 类型变更 → 父组件改表单），
  // 若在打开那一刻就记基线，会被这次自动预填算成"用户改过" ⇒ 切换属性时白存一次（2026-10-13 实测到）。
  emit('ready')
}, { immediate: true })

// 字段映射的目标对象：编辑态从选中节点取，新建态由父组件在保存后重新打开时提供
const attributeClassName = computed(() => String(
  props.selectedNode?.objectName
  || props.selectedNode?.className
  || props.selectedNode?.payload?.class_name
  || props.selectedNode?.payload?.className
  || ''
).trim())

// ── 左侧「对象 / 属性」切换栏（用户 2026-10-13）────────────────────────────
// 只在父组件给了数据时渲染：没给＝保持原来的单属性弹框（既有调用点零改动）。
const showNav = computed(() => Boolean(props.navObjects.length))
const navSearch = ref('')
const navFilteredAttributes = computed(() => {
  const keyword = String(navSearch.value || '').trim().toLowerCase()
  if (!keyword) return props.navAttributes
  return (props.navAttributes || []).filter(item => (
    String(item.label || '').toLowerCase().includes(keyword)
    || String(item.key || '').toLowerCase().includes(keyword)
  ))
})
function handleNavObjectChange(value) {
  if (!value || String(value) === String(props.navActiveObjectKey)) return
  // 切走前把"当前这条"的待保存映射一并交给父组件（父组件先存再切；见 `ensureAttributeSwitchAway`）
  emit('select-object', { key: String(value), fieldMappingDefinitions: pendingFieldMappingDefinitions() })
}
function handleNavAttributeClick(item = {}) {
  if (String(item.key) === String(props.navActiveAttributeKey)) return
  emit('select-attribute', { key: String(item.key), fieldMappingDefinitions: pendingFieldMappingDefinitions() })
}
</script>

<template>
  <!-- 用户 2026-10-14：「编辑对象、编辑属性的弹框都那么宽，右侧也太宽了吧？」——
       身份页签需要"控件 + 340px 说明列"，够用即可：1440 → 1240（左栏 250 + 表单 990）。 -->
  <a-modal
    :open="open"
    :width="activeAttributeTab === 'identity' ? 'min(1240px, calc(100vw - 48px))' : 'min(1080px, calc(100vw - 48px))'"
    :mask-closable="false"
    wrap-class-name="workbench-attribute-edit-modal"
    :title="isCreating
      ? $t('新增属性 · \u007b0\u007d', [selectedNode.objectLabel || selectedNode.objectName || $t('本体对象')])
      : $t('编辑属性 · \u007b0\u007d', [selectedNode.title || $t('本体属性')])"
    @cancel="$emit('close')"
  >
    <div class="attribute-edit-shell" :class="{ 'has-nav': showNav }">
      <!-- 左栏：对象（多表）下拉 + 该对象的属性清单（多属性）——一个属性一个属性地开关弹框太慢（用户 2026-10-13） -->
      <aside v-if="showNav" class="attribute-nav">
        <a-select
          class="attribute-nav-object"
          size="small"
          show-search
          option-filter-prop="label"
          :value="navActiveObjectKey"
          :options="navObjects"
          :field-names="{ label: 'label', value: 'key' }"
          :placeholder="$t('选择对象')"
          @change="handleNavObjectChange"
        />
        <a-input
          v-model:value="navSearch"
          class="attribute-nav-search"
          size="small"
          allow-clear
          :placeholder="$t('搜索属性')"
        />
        <div class="attribute-nav-list">
          <!-- 正在新增：把它当成"列表里的一条"高亮出来（用户 2026-10-13："新建属性点击后，是否应该仍然显示新增属性按钮？
               否则岂不是成了一次性功能？"）——入口常驻、当前位置也说得清 -->
          <button
            v-if="isCreating"
            type="button"
            class="attribute-nav-item is-on"
            :title="$t('正在新增属性（还没保存）')"
          >
            <span class="attribute-nav-name">{{ $t('新属性（未保存）') }}</span>
            <em class="attribute-nav-tag is-identity">{{ $t('新建') }}</em>
          </button>
          <button
            v-for="item in navFilteredAttributes"
            :key="item.key"
            type="button"
            class="attribute-nav-item"
            :class="{ 'is-on': !isCreating && item.key === navActiveAttributeKey }"
            :title="item.isIdentity ? $t('{0}（身份字段）', [item.label]) : item.label"
            @click="handleNavAttributeClick(item)"
          >
            <span class="attribute-nav-name">{{ item.label }}</span>
            <em v-if="item.isIdentity" class="attribute-nav-tag is-identity">{{ $t('主键') }}</em>
            <em v-else-if="item.mapped" class="attribute-nav-tag is-mapped">{{ $t('已映射') }}</em>
            <b>{{ item.type || '' }}</b>
          </button>
          <div v-if="!navFilteredAttributes.length" class="attribute-nav-empty">{{ $t('没有匹配的属性') }}</div>
        </div>
        <!-- 入口**常驻**（不再 `v-if="!isCreating"` 消失）：已经在新增时点了不重复触发，避免又弹一次"丢掉未保存"确认 -->
        <a-button
          size="small"
          class="attribute-nav-add"
          :disabled="isCreating"
          @click="!isCreating && $emit('create-attribute')"
        >
          {{ $t('＋ 新增属性') }}
        </a-button>
        <!-- 闭环（用户 2026-10-14）：「对象 → 逐个编辑属性(N)」这条路要能**走回来** ——
             对象弹框底部有去属性弹框的入口，属性弹框这边过去只能靠"取消 + 回去右键对象"；
             这里给一条回头路（宿主负责关掉本弹框、打开该对象的对象弹框；脏了会先落库）。
             `canOpenObjectEditor` 不传就不显示，其它宿主零改动。 -->
        <a-button
          v-if="canOpenObjectEditor"
          size="small"
          type="link"
          class="attribute-nav-back"
          @click="$emit('open-object-editor')"
        >
          {{ $t('回到对象编辑') }}
        </a-button>
      </aside>
      <a-form layout="vertical" class="attribute-edit-form">
      <a-tabs :active-key="isSystemGeneratedIdentity ? 'identity' : activeAttributeTab" class="attribute-editor-tabs" @update:active-key="activeAttributeTab = $event">
        <a-tab-pane v-if="!isSystemGeneratedIdentity" key="basic" :tab="$t('基本信息')">
          <!-- 短字段两三个一行，不再一个字段占一整行；只有描述占整行 -->
          <div class="attribute-basic-grid">
            <!-- 注意：这里**不能**同时给 `:label` —— antd 的 FormItemLabel 取
                 `props.label ?? slots.label()`，传了 label prop 就会把下面的 #label 插槽整个忽略
                 （徽章会静默不渲染，2026-10-10 真机踩到）。标签文字由插槽自己渲染。 -->
            <a-form-item required>
              <!-- 用户 2026-10-10：主键属性这里与其它属性保持同构，差异只留一个「主键」徽章。
                   身份规则（主表/唯一字段/ID 表达式/生成方式）在「编辑对象」里统一维护，
                   属性弹框不再重复展示那张卡（它也看不懂、且已过期）。 -->
              <template #label>
                <span class="attribute-name-label">
                  {{ $t('英文名称') }}
                  <span
                    v-if="attributeForm.is_pk"
                    class="attribute-name-badge"
                    :title="$t('主键属性：身份规则在「编辑对象」里统一维护')"
                  >
                    {{ $t('主键') }}
                  </span>
                </span>
              </template>
              <a-input
                v-model:value="attributeForm.name"
                :placeholder="$t('如: customerName')"
                :disabled="!isCreating || isSystemGeneratedIdentity"
              />
            </a-form-item>

            <a-form-item :label="$t('中文语义名称')" required>
              <a-input
                v-model:value="attributeForm.alias"
                :placeholder="$t('如: 客户名称')"
              />
            </a-form-item>

            <a-form-item :label="$t('数据类型')">
              <a-select
                :disabled="isSystemGeneratedIdentity || !writePolicy.allowTypeChange"
                :value="attributeForm.type"
                :placeholder="$t('请选择类型')"
                style="width: 100%"
                @change="handleAttributeTypeChange"
              >
                <a-select-option
                  v-for="option in attributeTypeOptionRows"
                  :key="option.value"
                  :value="option.value"
                >
                  <!-- 三态标注：direct / needs_transform / blocked（用 tag 表达，不用左侧竖条）
                       ⚠️ 用户 2026-10-13："其实这个有点让人看不懂，什么叫可不可以直连？对于用户来说意味着什么？
                       用户在这里面只是映射而已？" —— "能不能写入"这件事**只有在选了来源字段之后才有意义**，
                       没选来源时后端会对**每个**类型都回 blocked ⇒ 下拉里一排"不可直连"纯属噪音，还吓人。
                       所以这里先判 `hasMappingContext`：没有来源字段就一个 tag 都不挂（见下方中性提示）。 -->
                  <span class="attribute-type-option">
                    <span class="attribute-type-option__label">{{ option.label }}</span>
                    <a-tag
                      v-if="hasMappingContext && option.state"
                      class="attribute-type-option__tag"
                      :color="option.state === 'direct' ? 'blue' : (option.state === 'needs_transform' ? 'orange' : 'default')"
                      :title="option.note"
                    > {{ option.stateLabel }} </a-tag>
                  </span>
                </a-select-option>
              </a-select>

              <!-- 还没选来源字段：不做"能不能写入"的判断，只给一句中性引导（原来这里是一整块红色"不可直连"） -->
              <p v-if="showFieldMapping && !hasMappingContext" class="attribute-type-neutral">
                {{ $t('选好下面的来源字段后，这里会告诉你这个类型能不能直接写入。') }}
              </p>
            </a-form-item>

            <!-- 这个开关控制属性是否参与发布；来源字段另行设置。 -->
            <a-form-item v-if="!intermediateColumn" :label="$t('发布时排除此属性')">
              <div class="attribute-publish-toggle">
                <a-switch
                  :checked="attributeForm.enabled === false"
                  :disabled="Boolean(attributeForm.is_pk) || isSystemGeneratedIdentity || !writePolicy.allowDisable"
                  @change="checked => { attributeForm.enabled = !checked }"
                />
                <span class="attribute-publish-toggle__hint">
                  {{ attributeForm.is_pk
                    ? $t('用于区分每条记录的属性必须参与发布。')
                    : $t('打开后，属性仍保留在工作稿中，但不参与发布。只是还没设置来源字段时，可以保持此开关关闭，先发布属性定义，等需要读取数据时再设置来源字段。') }}
                </span>
              </div>
            </a-form-item>

            <!-- 选中类型的就地提示：能不能直连 / 需不需要转换 / 为什么阻断。
                 ⚠️ 用户 2026-10-13："这个区块有的时候很大，请优化" —— 原来它挂在**数据类型那一列里面**，
                 那一列只占弹框 1/3 宽，文字一长（尤其"不可直连"那句）就折成三四行、块变得又高又大。
                 现在**挪出列、占整行**，并且固定单行显示（超出省略号 + 悬停看全文），行高恒定。 -->
            <div
              v-if="hasMappingContext && selectedTypeStateText"
              class="attribute-type-state attribute-basic-grid__full"
              :class="{
                'is-transform': selectedTypeOption?.state === 'needs_transform',
                'is-blocked': selectedTypeOption?.state === 'blocked',
              }"
              :title="selectedTypeStateText"
            >
              <a-tag
                :color="selectedTypeOption?.state === 'direct' ? 'blue' : (selectedTypeOption?.state === 'needs_transform' ? 'orange' : 'default')"
              > {{ selectedTypeOption?.stateLabel }} </a-tag>
              <span class="attribute-type-state__text">{{ selectedTypeStateText }}</span>
              <a-button
                v-if="canApplyTransformAdvice"
                type="link"
                size="small"
                class="attribute-type-state__action"
                :loading="applyingTransform"
                @click="applyTransformAdvice"
              > {{ $t('采用建议转换（\u007b0\u007d）', [selectedTypeOption?.transformAdvice?.input_format || selectedTypeOption?.transformAdvice?.transform || '']) }} </a-button>
            </div>

            <a-form-item class="attribute-basic-grid__full" :label="$t('描述')">
              <a-textarea
                v-model:value="attributeForm.description"
                :placeholder="$t('请输入属性描述...')"
                :rows="2"
              />
            </a-form-item>
          </div>

          <!-- 系统生成身份由对象身份规则唯一写入，不在属性表单中配置来源映射。 -->
          <section v-if="!intermediateColumn && !isSystemGeneratedIdentity" v-show="showFieldMapping" class="attribute-mapping-section">
            <div class="attribute-mapping-section-head">
              <strong>{{ $t('字段映射') }}</strong>
              <span>{{ $t('这个属性的值从哪个源字段来、按什么方式取') }}</span>
            </div>
            <p v-if="isCreating" class="attribute-field-hint">
              {{ attributeForm?.name?.trim()
                ? $t('选好来源字段与映射方式后，点底部「保存」会和属性一起提交，不需要单独保存。')
                : $t('先填上面的「英文名称」，这里选的来源字段才能挂到这个属性上。') }}
            </p>
            <WorkbenchAttributeFieldMapping
              v-if="open"
              :key="JSON.stringify([projectId, ontologyId, attributeClassName, isCreating ? '' : attributeForm?.name])"
              ref="fieldMappingRef"
              :project-id="projectId"
              :ontology-id="ontologyId"
              :class-name="attributeClassName"
              :attribute-name="attributeForm?.name || ''"
              :attribute-label="attributeForm?.alias || ''"
              :attribute-type="attributeForm?.type || ''"
              :source-schema-tables="sourceSchemaTables"
              :existing-mappings="attributeMappings"
              :allow-keyed-lookup="!isCreating && !showIdentityPanel"
              :object-source="attributeIdentityForm || {}"
              :default-source-table="attributeForm?.source_table || ''"
              :default-source-field="attributeForm?.source_field || ''"
              @saved="payload => $emit('field-mapping-saved', payload)"
            />
          </section>
        </a-tab-pane>

        <a-tab-pane v-if="showIdentityPanel" key="identity" :tab="$t('对象身份')">
          <!-- 身份属于对象；系统生成槽只读展示，并通过对象身份入口回到宿主配置。 -->
          <template v-if="isSystemGeneratedIdentity">
            <a-alert
              type="info"
              show-icon
              :message="$t('系统生成的对象唯一标识')"
              :description="$t('只读。来源表和身份字段由对象身份规则决定。')"
            />
            <a-button type="primary" ghost @click="$emit('edit-object-identity')">
              {{ $t('配置对象身份与来源') }}
            </a-button>
            <div v-if="conflictingIdentityMappings.length" class="identity-conflict-list">
              <strong>{{ $t('存在旧的手动写入，需要移除后才能恢复系统身份') }}</strong>
              <div v-for="mapping in conflictingIdentityMappings" :key="mapping.mappingKey || mapping.mappingId || mapping.id" class="identity-conflict-row">
                <span>{{ mapping.mappingKey || mapping.mappingId || mapping.id }}</span>
                <a-button size="small" danger @click="$emit('remove-conflicting-identity-mapping', mapping.mappingKey || mapping.mappingId || mapping.id)">
                  {{ $t('移除冲突映射') }}
                </a-button>
              </div>
            </div>
          </template>
          <ObjectIdentityPanel
            v-else
            :open="open"
            :form-data="attributeIdentityForm"
            :source-schema-tables="sourceSchemaTables"
            @validate-identity="payload => $emit('validate-identity', payload)"
          />
        </a-tab-pane>

        <a-tab-pane v-if="!intermediateColumn && !isSystemGeneratedIdentity" key="contract" :tab="$t('约束与生成')">
          <WorkbenchAttributeContractForm
            :model-value="attributeContractForm"
            :data-type="attributeForm.type"
            :ai-suggestion="attributeAiSuggestion"
            :ai-loading="attributeAiLoading"
            :ai-error="attributeAiError"
            @update:model-value="value => $emit('update:attribute-contract-form', value)"
            @request-type-change="payload => $emit('request-attribute-type-change', payload)"
            @request-ai-suggestion="$emit('request-attribute-ai-suggestion')"
            @apply-ai-suggestion="value => $emit('apply-attribute-ai-suggestion', value)"
          />
        </a-tab-pane>
      </a-tabs>
      </a-form>
    </div>
    <template #footer>
      <div class="attribute-edit-footer">
        <span v-if="saveStateHint" class="attribute-save-hint">{{ saveStateHint }}</span>
        <a-button @click="$emit('close')">{{ isSystemGeneratedIdentity ? $t('关闭') : $t('取消') }}</a-button>
        <a-button v-if="!isSystemGeneratedIdentity" type="primary" :disabled="!canSave" :loading="saving" @click="handleSave">{{ $t('保存') }}</a-button>
      </div>
    </template>
  </a-modal>
</template>

<style scoped>
/* ── 左侧「对象 / 属性」切换栏（用户 2026-10-13）────────────────────────────
   目的：不用为了改下一条属性反复关弹框、找下一行、再点开。
   栏宽固定 216px，右栏表单自适应；没传 nav 数据时不渲染这一栏（宽度也退回原来的单栏）。 */
.attribute-edit-shell {
  display: flex;
  align-items: stretch;
  gap: 14px;
  min-height: 0;
}
.attribute-edit-shell.has-nav .attribute-edit-form { flex: 1 1 auto; min-width: 0; }
.attribute-nav {
  flex: 0 0 216px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  padding-right: 12px;
  border-right: 1px solid #eef2f7;
}
.attribute-nav-object { width: 100%; }
.attribute-nav-search { width: 100%; }
.attribute-nav-list {
  flex: 1 1 auto;
  min-height: 0;
  max-height: min(56vh, 540px);
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.attribute-nav-item {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  padding: 4px 7px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: #334155;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}
.attribute-nav-item:hover { background: #eef2ff; color: #4338ca; }
.attribute-nav-item.is-on { background: #4f46e5; border-color: #4f46e5; color: #fff; }
.attribute-nav-name { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.attribute-nav-item b { flex: none; color: #94a3b8; font-size: 10px; font-weight: 500; }
.attribute-nav-item.is-on b { color: rgba(255, 255, 255, .78); }
.attribute-nav-tag {
  flex: none;
  padding: 0 4px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 9.5px;
  font-style: normal;
  line-height: 14px;
}
/* 「主键」用系统主色靛蓝（原 `#dbeafe/#1d4ed8` 是偏天蓝的 antd 预设色，和主色 `#4f46e5` 不搭，2026-10-19） */
.attribute-nav-tag.is-identity { background: var(--color-accent-soft-hover); color: var(--color-accent-active); }
.attribute-nav-tag.is-mapped { background: var(--color-success-soft); color: var(--color-success-strong); }
.attribute-nav-item.is-on .attribute-nav-tag { background: rgba(255, 255, 255, .9); color: #3730a3; }
.attribute-nav-empty { padding: 8px 2px; color: #94a3b8; font-size: 11.5px; }
.attribute-nav-add { width: 100%; }
/* 「回到对象编辑」：链路型入口，用文字按钮压在「＋ 新增属性」下面（不抢主入口的位置） */
.attribute-nav-back { width: 100%; height: auto; padding: 2px 0 0; font-size: 12px; }

.attribute-edit-form {
  max-height: min(64vh, 620px);
  overflow-y: auto;
  padding-right: 6px;
}

.attribute-edit-form :deep(.ant-form-item) {
  margin-bottom: 12px;
}

/* 基本信息紧凑排版：名称/语义名/类型三列一行，描述占整行 */
.attribute-basic-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0 12px;
}

.attribute-basic-grid > :deep(.ant-form-item) {
  margin-bottom: 12px;
}

.attribute-basic-grid__full {
  grid-column: 1 / -1;
}

@media (max-width: 760px) {
  .attribute-basic-grid {
    grid-template-columns: 1fr;
  }
}

/* 字段映射并入基本信息后的小标题（不用左侧竖条，靠字号/底色分层） */
.attribute-mapping-section {
  margin-top: 4px;
  padding-top: 12px;
  border-top: 1px solid #eef2f7;
}

.attribute-mapping-section-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 8px;
}

.attribute-mapping-section-head strong {
  color: #1e293b;
  font-size: 13px;
  font-weight: 700;
}

.attribute-mapping-section-head span {
  color: #94a3b8;
  font-size: 12px;
}

.identity-conflict-list {
  display: grid;
  gap: 8px;
  margin-top: 12px;
  padding: 12px;
  border-radius: 8px;
  background: #fff7ed;
  color: #7c2d12;
}
.identity-conflict-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.attribute-editor-tabs :deep(.ant-tabs-nav) {
  margin-bottom: 12px;
}

.attribute-editor-tabs :deep(.ant-tabs-tab) {
  padding: 7px 4px;
  color: #64748b;
  font-size: 13px;
}

.attribute-editor-tabs :deep(.ant-tabs-tab-active) {
  color: #1d4ed8;
  font-weight: 600;
}

/* 主键徽章：主键属性在本弹框里的唯一差异（用户 2026-10-10）。
   2026-10-19：改用**无边框浅靛底**小标签，不再用 `a-tag color="blue"` —— antd 预设蓝 `#1677ff`
   与本系统靛蓝主色（保存按钮 `#4f46e5`）不搭；同一套"状态 ≠ 按钮"语言见 `ObjectIdentityPanel`。 */
.attribute-name-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.attribute-name-badge {
  display: inline-flex;
  align-items: center;
  padding: 0 7px;
  border-radius: 6px;
  background: var(--color-accent-soft);
  color: var(--color-accent-hover);
  font-size: 11.5px;
  font-weight: 500;
  line-height: 18px;
}

.attribute-edit-footer {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 8px;
}

/* 保存前的就地提示：靠背景色/文字表达，不用左侧竖条 */
.attribute-save-hint {
  margin-right: auto;
  padding: 2px 8px;
  border-radius: 6px;
  background: #fff7ed;
  color: #9a3412;
  font-size: 12px;
  line-height: 18px;
  text-align: left;
}

/* 数据类型下拉项里的三态标注（direct/needs_transform/blocked） */
.attribute-type-option {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.attribute-type-option__tag {
  margin-inline-end: 0;
  font-size: 11px;
  line-height: 16px;
}

/* 选中类型的就地提示行 */
/* 类型状态条（用户 2026-10-13："这个区块有的时候很大"）：
   占整行（`__full` 由模板给）+ **单行不折行**，行高恒定；超出省略号，全文在 title 里。 */
.attribute-type-state {
  display: flex;
  align-items: center;
  flex-wrap: nowrap;
  gap: 6px;
  margin-top: 2px;
  padding: 4px 8px;
  border-radius: 6px;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.attribute-type-state.is-transform {
  background: #fff7ed;
  color: #9a3412;
}

.attribute-type-state.is-blocked {
  background: #fef2f2;
  color: #b91c1c;
}

.attribute-type-state__text {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 还没选来源字段时的中性引导（用户 2026-10-13：原来这里是"不可直连"的红色块，看不懂还吓人） */
.attribute-type-neutral {
  margin: 4px 0 0;
  color: #94a3b8;
  font-size: 11.5px;
  line-height: 1.5;
}

/* 「不需要映射（不发布）」开关：说明文字与其它引导语同一淡化档（不用左侧竖条） */
.attribute-publish-toggle {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.attribute-publish-toggle__hint {
  color: #94a3b8;
  font-size: 11.5px;
  line-height: 1.5;
}

/* ── 「引导/说明」类文字统一淡化 ─────────────────────────────────────────────
   用户 2026-10-14：「像这些提示语，不应该是黑色的正常的字体，需要淡化」。
   量测：`.attribute-field-hint`（新建属性时那句"选好来源字段与映射方式后…"）
   **本来一条样式都没有** ⇒ 一直按正文色渲染，看着像正文而不是说明。
   与同弹框里已有的 `.attribute-type-neutral`（#94a3b8 / 11.5px）保持同一档。 */
.attribute-field-hint {
  margin: 0 0 8px;
  color: #94a3b8;
  font-size: 11.5px;
  line-height: 1.55;
}

.attribute-type-state__action {
  height: auto;
  padding: 0;
  font-size: 12px;
}
</style>


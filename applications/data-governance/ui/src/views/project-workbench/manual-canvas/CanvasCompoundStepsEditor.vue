<script setup>
import { computed, ref } from 'vue'
import WorkbenchEnumPairsModal from '../WorkbenchEnumPairsModal.vue'
import CanvasTableLookupEditor from './CanvasTableLookupEditor.vue'
import { tableLookupOf } from './tableLookup.js'
import { enumPairsFromMapping, serializeEnumMappings } from '../enumPairEditor.js'
import {
  COMPOUND_MAX_STEPS, compoundIssues, compoundStepHints, compoundStepLabel, compoundStepOptions,
  createCompoundSteps, createRowStep, dateDiffUnits, moveCompoundStep, newCompoundStep, rowStepOptions,
} from './compoundSteps.js'

const props = defineProps({
  rule: { type: Object, required: true },
  targetType: String,
  minSteps: Number,
  preview: { type: Function, default: null },
  outputOptions: { type: Array, default: () => [] },
  lookupTables: { type: Array, default: () => [] },
})
const emit = defineEmits(['apply', 'close'])

let nextId = 0
const withId = step => ({ ...step, localId: ++nextId })
const caseIds = new WeakMap()
function caseId(item) {
  if (!caseIds.has(item)) caseIds.set(item, ++nextId)
  return caseIds.get(item)
}
const draft = ref(createCompoundSteps(props.rule, props.targetType).map(withId))
const configured = computed(() => draft.value.map(({ type, params }) => ({ type, params })))
const outputs = ref([])
const previewInput = ref('')
const manualPreview = ref(false)
const previewSample = ref(null)
const previewRows = ref([])
const previewError = ref('')
const previewBusy = ref(false)
const previewFingerprint = computed(() => JSON.stringify([configured.value, manualPreview.value ? previewInput.value : null]))
const completedFingerprint = ref('')

async function runPreview() {
  previewError.value = ''
  previewRows.value = []
  previewSample.value = null
  const fingerprint = previewFingerprint.value
  let values
  if (manualPreview.value) {
    try {
      values = JSON.parse(previewInput.value)
      if (!Array.isArray(values) || !values.length || values.length > 8) throw new Error()
    } catch {
      previewError.value = multiSource.value ? '请输入 1–8 行，每行包含所有来源列。请参照输入框中的格式。' : '请输入 1–8 个测试值，例如 ["08", "22"]。'
      return
    }
  }
  previewBusy.value = true
  try {
    const result = await props.preview({ steps: JSON.parse(JSON.stringify(configured.value)), values })
    previewRows.value = result?.result_rows || []
    previewSample.value = result?.sample
    completedFingerprint.value = fingerprint
  } catch (error) {
    previewError.value = error?.response?.data?.detail || error?.message || '试跑失败'
  } finally {
    previewBusy.value = false
  }
}
const canAddOutputs = computed(() => configured.value.at(-1)?.type === 'split' && props.outputOptions.length > outputs.value.length)
const issues = computed(() => {
  const problems = compoundIssues(configured.value, props.rule, props.minSteps)
  if (outputs.value.length && configured.value.at(-1)?.type !== 'split') problems.push('增加拆分输出需要将按分隔符取一段设为最后一步。')
  const seen = new Set()
  const available = new Set(props.outputOptions.map(option => option.value))
  for (const output of outputs.value) {
    if (!available.has(output.attrKey) || seen.has(output.attrKey)) {
      problems.push('请为各段选择不同的未映射目标属性。')
      break
    }
    seen.add(output.attrKey)
    if (!Number.isSafeInteger(output.index) || output.index < 0) {
      problems.push('请填写非负整数段索引。')
      break
    }
  }
  return problems
})
const pairStep = ref(null)
const lookupStep = ref(null)
const pairRows = computed(() => enumPairsFromMapping(pairStep.value?.params.mapping))
const multiSource = computed(() => props.rule.sources.length > 1)
const context = computed(() => {
  const sources = props.rule.sources.map(source => `${source.tableName}.${source.fieldName}`).join(' → ')
  const target = props.rule.targets[0]
  return `${sources} ⇒ ${target.className}.${target.attributeName}`
})

const selectOptions = values => values.map(([value, label]) => ({ value, label }))
const castTypes = selectOptions([
  ['string', '文本'], ['integer', '整数'], ['decimal', '小数'], ['boolean', '布尔'],
  ['date', '日期'], ['datetime', '日期时间'], ['time', '时间'],
])
const dateDiffPolicies = selectOptions([['null', '返回空值'], ['fail', '报告失败']])
const availableRowSteps = computed(() => rowStepOptions.filter(option =>
  option.value !== 'date_diff' || props.rule.sources.length === 2))
const classificationTypes = castTypes.slice(0, 4)
const classificationPolicies = selectOptions([['null', '返回空值'], ['default', '返回默认结果'], ['fail', '报告失败']])

function addStep() {
  if (draft.value.length < COMPOUND_MAX_STEPS) draft.value.push(withId(newCompoundStep()))
}

function changeType(step, type) {
  if (pairStep.value === step) pairStep.value = null
  Object.assign(step, multiSource.value && step === draft.value[0]
    ? createRowStep(type, props.rule.sources, step.params.separator || '')
    : newCompoundStep(type))
}

function applyPairs({ rows, outputKind, defaultValue }) {
  const step = pairStep.value
  const mapping = serializeEnumMappings(rows)
  if (step.type === 'lookup_map') step.params = withLookupDefault(step.params, { mapping })
  else {
    step.params.mapping = mapping
    if (outputKind === undefined) delete step.params.output_kind
    else step.params.output_kind = outputKind
    if (defaultValue === undefined) delete step.params.default
    else step.params.default = defaultValue
  }
  pairStep.value = null
}

function applyTableLookup(descriptor) {
  const { fields } = lookupStep.value.params
  lookupStep.value.params = withLookupDefault(lookupStep.value.params, {
    ...descriptor, ...(fields ? { fields } : {}),
  })
  lookupStep.value = null
}

function withLookupDefault(previous, next) {
  return Object.hasOwn(previous, 'default') ? { ...next, default: previous.default } : next
}

function setOptional(params, key, value) {
  if (value === null || value === undefined || value === '') delete params[key]
  else params[key] = value
}

function previewRowInput(row) {
  const input = row.source_snapshot || {}
  if (Object.hasOwn(input, 'value') && !multiSource.value) return scalarText(input.value)
  return props.rule.sources.map(({ fieldName }) => multiSource.value
    ? `${fieldName}=${scalarText(input[fieldName])}` : scalarText(input[fieldName])).join(' · ')
}

function scalarText(value) {
  return JSON.stringify(value) ?? ''
}

function setScalar(object, key, raw) {
  if (!raw) { delete object[key]; return }
  // 可输入普通文本，也可用 JSON 标量精确区分 0、false、null 和文本 "08"。
  let value = raw
  try {
    const parsed = JSON.parse(raw)
    if (parsed === null || ['string', 'number', 'boolean'].includes(typeof parsed)) value = parsed
  } catch { /* 普通文本保持原值。 */ }
  object[key] = value
}

function changeClassType(params, type) {
  params.value_type = type
  params.cases = []
}

function changeCondition(item, mode) {
  for (const key of ['equals', 'min', 'max', 'include_min', 'include_max']) delete item[key]
  if (mode === 'range') item.min = null
}

function isRange(item) {
  return ['min', 'max', 'include_min', 'include_max'].some(key => Object.hasOwn(item, key))
}

function setBound(item, key, value) {
  item[key] = value ?? null
  if (value == null) delete item[key === 'min' ? 'include_min' : 'include_max']
}

function apply() {
  if (issues.value.length) return
  const steps = configured.value.map(step => step.type === 'classify' ? ({
    ...step,
    params: {
      ...step.params,
      cases: step.params.cases.map(item => Object.fromEntries(Object.entries(item)
        .filter(([key, value]) => !(['min', 'max'].includes(key) && value == null)))),
    },
  }) : step)
  emit('apply', { steps, outputs: outputs.value.map(output => ({ ...output })) })
}
</script>

<template>
  <a-modal :open="true" title="多步处理" :width="720" ok-text="应用到画布" cancel-text="取消"
    :mask-closable="false" :ok-button-props="{ disabled: Boolean(issues.length || pairStep) }"
    :style="{ top: '24px' }" :body-style="{ maxHeight: 'calc(100dvh - 176px)', overflowY: 'auto' }"
    @ok="apply" @cancel="emit('close')">
    <p class="compound-context"><code>{{ context }}</code></p>
    <p class="compound-context">{{ multiSource ? '首步读取同一行的来源字段，后续步骤按顺序执行。' : '步骤从上到下执行。' }} 应用后在画布保存。</p>
    <a-config-provider component-size="small">
    <div class="compound-list">
      <section v-for="(step, index) in draft" :key="step.localId" class="compound-step">
        <div class="compound-heading">
          <strong>第 {{ index + 1 }} 步</strong>
          <strong v-if="step.type === 'llm_structuring'">AI 文本抽取</strong>
          <a-select v-else :value="step.type" :options="multiSource && index === 0 ? availableRowSteps : compoundStepOptions" :aria-label="`第 ${index + 1} 步处理方式`" @change="type => changeType(step, type)" />
          <a-button size="small" :disabled="index === 0 || (index === 1 && (multiSource || draft[0]?.type === 'llm_structuring'))" :aria-label="`上移第 ${index + 1} 步`" @click="draft = moveCompoundStep(draft, index, -1)">上移</a-button>
          <a-button size="small" :disabled="index === draft.length - 1 || (multiSource && index === 0)" :aria-label="`下移第 ${index + 1} 步`" @click="draft = moveCompoundStep(draft, index, 1)">下移</a-button>
          <a-button size="small" danger :disabled="multiSource && index === 0" :aria-label="`移除第 ${index + 1} 步`" @click="pairStep === step && (pairStep = null); draft.splice(index, 1)">移除</a-button>
        </div>
        <p v-if="compoundStepHints[step.type]" class="compound-context">{{ compoundStepHints[step.type] }}</p>
        <div class="compound-fields">
          <label v-if="step.type === 'concat'">分隔符 <a-input v-model:value="step.params.separator" /></label>
          <span v-else-if="step.type === 'coalesce'">按上方字段从左到右取第一个非空值。</span>
          <template v-else-if="step.type === 'date_diff'">
            <span>结束字段 <code>{{ step.params.fields[1]?.field_name }}</code> 减去开始字段 <code>{{ step.params.fields[0]?.field_name }}</code>。</span>
            <label>日期差单位 <a-select v-model:value="step.params.unit" :options="dateDiffUnits" /></label>
            <label>无偏移时间的 IANA 时区 <a-input :value="step.params.timezone" placeholder="例如 Asia/Shanghai 或 UTC" @update:value="value => step.params.timezone = value.trim()" /></label>
            <label>任一时间为空 <a-select v-model:value="step.params.on_null" :options="dateDiffPolicies" /></label>
            <label>任一时间无效 <a-select v-model:value="step.params.on_invalid" :options="dateDiffPolicies" /></label>
          </template>
          <template v-else-if="step.type === 'clean'">
            <a-checkbox v-model:checked="step.params.trim">去除首尾空白</a-checkbox>
            <a-checkbox v-model:checked="step.params.collapse_spaces">合并连续空白</a-checkbox>
            <a-checkbox v-model:checked="step.params.empty_to_null">空字符串转空值</a-checkbox>
            <a-checkbox v-model:checked="step.params.preserve_non_text">保留数字、日期等原类型</a-checkbox>
          </template>
          <label v-else-if="step.type === 'null_normalize'">自定义空值（使用逗号分隔）
            <a-input v-model:value="step.params.empty_values" placeholder="留空使用默认规则" />
          </label>
          <template v-else-if="step.type === 'json_extract'">
            <label>JSON 路径 <a-input v-model:value="step.params.path" placeholder="如 $.user.name" /></label>
            <a-checkbox v-model:checked="step.params.as_json">将对象或数组输出为 JSON 文本</a-checkbox>
          </template>
          <template v-else-if="step.type === 'regex_extract'">
            <label>正则表达式 <a-input v-model:value="step.params.pattern" placeholder="如 ^ID-(\d+)$" /></label>
            <label>捕获组 <a-input-number :value="step.params.group" :min="0" :precision="0" placeholder="自动" @change="value => setOptional(step.params, 'group', value)" /></label>
          </template>
          <template v-else-if="step.type === 'split'">
            <label>分隔符 <a-input v-model:value="step.params.separator" /></label>
            <label>段索引（首段为 0） <a-input-number v-model:value="step.params.index" :min="0" :precision="0" /></label>
          </template>
          <template v-else-if="step.type === 'lookup_map'">
            <span v-if="tableLookupOf(step.params)">{{ step.params.table_ref || step.params.table }} · {{ step.params.match_fields?.join(' + ') || step.params.match_field }} → {{ step.params.return_field }}</span>
            <span v-else>{{ Object.keys(step.params.mapping || {}).length }} 项内联对照</span>
            <a-button size="small" @click="lookupStep = step">{{ tableLookupOf(step.params) ? '编辑查找表' : '配置查找表' }}</a-button>
            <a-button v-if="!step.params.fields && pairStep !== step" size="small" @click="pairStep = step">{{ tableLookupOf(step.params) ? '改用内联对照' : '编辑内联对照' }}</a-button>
            <label>未命中默认值
              <a-input :value="scalarText(step.params.default)" placeholder="留空返回空值" @change="event => setScalar(step.params, 'default', event.target.value)" />
            </label>
          </template>
          <template v-else-if="step.type === 'enum_map'">
            <span>{{ Object.keys(step.params.mapping || {}).length ? `${Object.keys(step.params.mapping).length} 项对照` : '按原值逐项替换，例如 20 → 在运。' }}</span>
            <a-button v-if="pairStep !== step" size="small" @click="pairStep = step">{{ Object.keys(step.params.mapping || {}).length ? '编辑对应值' : '添加对照' }}</a-button>
          </template>
          <label v-else-if="step.type === 'type_cast'">转换后的类型
            <a-select v-model:value="step.params.target_type" :options="castTypes" aria-label="转换后的类型" />
          </label>
          <template v-else-if="step.type === 'date_format'">
            <label>输入格式 <a-input v-model:value="step.params.input_format" placeholder="如 %Y/%m/%d" /></label>
            <label>输出格式 <a-input v-model:value="step.params.output_format" placeholder="如 %Y-%m-%d，可留空" /></label>
          </template>
          <label v-else-if="step.type === 'expression'">使用 value 表示上一步的值
            <a-input v-model:value="step.params.expression" placeholder="如 value / 100" />
          </label>
          <template v-else-if="step.type === 'classify'">
            <label>比较类型 <a-select :value="step.params.value_type" :options="classificationTypes" @change="value => changeClassType(step.params, value)" /></label>
            <div v-for="(item, caseIndex) in step.params.cases" :key="caseId(item)" class="compound-case">
              <div class="compound-fields">
                <a-radio-group v-if="['decimal', 'integer'].includes(step.params.value_type)" :value="isRange(item) ? 'range' : 'equals'" @change="event => changeCondition(item, event.target.value)">
                  <a-radio value="equals">精确匹配</a-radio><a-radio value="range">数值区间</a-radio>
                </a-radio-group>
                <template v-if="isRange(item)">
                  <label>下限 <a-input-number :value="item.min" @change="value => setBound(item, 'min', value)" /></label>
                  <a-checkbox v-if="item.min != null" :checked="item.include_min !== false" @change="event => item.include_min = event.target.checked">含下限</a-checkbox>
                  <label>上限 <a-input-number :value="item.max" @change="value => setBound(item, 'max', value)" /></label>
                  <a-checkbox v-if="item.max != null" v-model:checked="item.include_max">含上限</a-checkbox>
                </template>
                <label v-else>等于
                  <a-select v-if="step.params.value_type === 'boolean'" :value="item.equals === undefined ? undefined : String(item.equals)" :options="[{ value: 'true', label: '真' }, { value: 'false', label: '假' }]" @change="value => item.equals = value === 'true'" />
                  <a-input v-else-if="step.params.value_type === 'string'" v-model:value="item.equals" />
                  <a-input-number v-else :value="item.equals" @change="value => setOptional(item, 'equals', value)" />
                </label>
                <label>结果 <a-input :default-value="scalarText(item.result)" placeholder="如 低档、0 或 false" @change="event => setScalar(item, 'result', event.target.value)" /></label>
                <a-button size="small" danger @click="step.params.cases.splice(caseIndex, 1)">移除条件</a-button>
              </div>
            </div>
            <a-button size="small" @click="step.params.cases.push({})">添加条件</a-button>
            <label>输入为空时 <a-select v-model:value="step.params.on_null" :options="classificationPolicies" /></label>
            <label>未命中时 <a-select v-model:value="step.params.on_unmatched" :options="classificationPolicies" /></label>
            <label v-if="step.params.on_null === 'default' || step.params.on_unmatched === 'default'">默认结果
              <a-input :default-value="scalarText(step.params.default)" @change="event => setScalar(step.params, 'default', event.target.value)" />
            </label>
          </template>
        </div>
        <WorkbenchEnumPairsModal
          v-if="pairStep === step" inline :title="compoundStepLabel(step.type)"
          :rows="pairRows" require-rows :enum-settings="step.type === 'enum_map'"
          :output-kind="step.params.output_kind" :default-value="step.params.default" apply-text="应用到步骤"
          @apply="applyPairs" @close="pairStep = null"
        />
      </section>
    </div>
    <a-button class="compound-add" size="small" :disabled="draft.length >= COMPOUND_MAX_STEPS" @click="addStep">添加步骤</a-button>
    <div v-if="configured.at(-1)?.type === 'split' || outputs.length" class="compound-outputs">
      <p v-if="outputs.length" class="compound-context">保存后，每个属性对应一条独立映射，可分别编辑和试跑。</p>
      <div v-for="(output, index) in outputs" :key="output.id" class="compound-fields">
        <a-select
          v-model:value="output.attrKey" :options="outputOptions" show-search option-filter-prop="label"
          :aria-label="`额外输出 ${index + 1} 的目标属性`" placeholder="选择目标属性"
          class="compound-output-target"
        />
        <a-input-number v-model:value="output.index" :min="0" :precision="0" :aria-label="`额外输出 ${index + 1} 的段索引`" />
        <a-button size="small" danger @click="outputs.splice(index, 1)">移除输出</a-button>
      </div>
      <a-button v-if="canAddOutputs" size="small" @click="outputs.push({ id: ++nextId, index: configured.at(-1).params.index + outputs.length + 1 })">添加拆分输出</a-button>
    </div>
    <p v-if="configured[0]?.type === 'llm_structuring'" class="compound-context">已引用原映射的抽取配置。保存后可在映射浮框运行规则检查。</p>
    <section v-else-if="preview" class="compound-outputs">
      <strong>试跑当前步骤</strong>
      <p class="compound-context">读取绑定来源的最多 8 行，仅预览草稿结果。</p>
      <div class="compound-fields">
        <a-button v-if="!manualPreview" type="primary" ghost size="small" :loading="previewBusy" :disabled="Boolean(issues.length || pairStep)" @click="runPreview">用数据样本试跑</a-button>
        <a-button type="link" size="small" :disabled="previewBusy" @click="manualPreview = !manualPreview">{{ manualPreview ? '改用数据样本' : '手填测试值' }}</a-button>
      </div>
      <template v-if="manualPreview">
        <label for="compound-preview-values">草稿试跑值</label>
        <p v-if="multiSource" class="compound-context">每行填写全部来源列。若刚调整来源列，先保存绑定再试跑。</p>
        <a-textarea id="compound-preview-values" v-model:value="previewInput" :rows="2"
          :placeholder="multiSource ? JSON.stringify([Object.fromEntries(rule.sources.map(source => [source.fieldName, null]))]) : '[&quot;08&quot;, &quot;22&quot;]'" />
        <a-button size="small" :loading="previewBusy" :disabled="Boolean(issues.length || pairStep) || !previewInput.trim()" @click="runPreview">试跑草稿</a-button>
      </template>
      <p v-if="previewError" role="alert">{{ previewError }}</p>
      <div v-if="completedFingerprint === previewFingerprint">
        <p v-if="previewRows.length" class="compound-context">{{ manualPreview ? '手填测试值' : (previewSample?.source === 'live_connector' ? '实时来源样本' : '来源样本') }} · {{ previewRows.length }} 行</p>
        <p v-else role="status">{{ previewSample?.action || '来源没有读到可用样本。可改用手填测试值。' }}</p>
        <p v-if="previewRows.some(row => row.failed_node_key === 'target')" role="status" class="compound-context">
          有结果无法写入目标属性（{{ targetType || '目标类型' }}）。请展开失败行检查最后一步；需要改变类型时，添加「类型转换」。
        </p>
        <details v-for="row in previewRows" :key="row.row_index">
          <summary>{{ previewRowInput(row) }} → {{ scalarText(row.final_value) }} · {{ row.status === 'passed' ? '通过' : row.status === 'skipped' ? '跳过' : '失败' }}</summary>
          <ol><li v-for="step in row.step_outputs || []" :key="step.node_key">{{ compoundStepLabel(step.title) }} · {{ scalarText(step.value) }} {{ step.message }}</li></ol>
        </details>
      </div>
    </section>
    <ul v-if="issues.length" class="compound-issues" aria-live="polite"><li v-for="issue in issues" :key="issue">{{ issue }}</li></ul>

    <CanvasTableLookupEditor
      v-if="lookupStep" compound :tables="lookupTables" :lookup="tableLookupOf(lookupStep.params)"
      :source-fields="lookupStep.params.fields"
      @apply="applyTableLookup" @close="lookupStep = null"
    />
    </a-config-provider>
  </a-modal>
</template>

<style scoped>
.compound-context { margin: 0 0 6px; color: #64748b; overflow-wrap: anywhere; }
.compound-list { display: grid; gap: 6px; }
.compound-step { background: #f5f7fb; padding: 8px; border-radius: 8px; display: grid; gap: 5px; font-size: 13px; line-height: 1.45; }
.compound-step > .compound-context { margin: 0; font-size: 12px; }
.compound-heading, .compound-fields { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.compound-fields:empty { display: none; }
.compound-fields :deep(.ant-checkbox-wrapper), .compound-step :deep(.ant-radio-wrapper) { font-size: inherit; margin-inline-start: 0; }
.compound-heading :deep(.ant-select) { min-width: 145px; flex: 1; }
.compound-fields label:not(.ant-checkbox-wrapper):not(.ant-radio-wrapper) { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.compound-fields label > :deep(.ant-input) { width: 180px; }
.compound-fields label > :deep(.ant-select) { min-width: 100px; }
.compound-case { flex: 0 0 100%; padding: 8px; border-radius: 6px; background: #fff; }
.compound-add { margin-top: 10px; }
.compound-outputs { display: grid; gap: 8px; margin-top: 10px; justify-items: start; }
.compound-output-target { min-width: 200px; }
.compound-issues { margin: 8px 0 0; color: #b45309; padding-inline-start: 20px; max-height: 100px; overflow: auto; }
</style>

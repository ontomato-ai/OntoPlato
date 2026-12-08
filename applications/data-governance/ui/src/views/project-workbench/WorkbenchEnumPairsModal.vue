<script setup>
import { computed, ref } from 'vue'
import { Modal as AModal } from 'ant-design-vue'
import {
  enumOutputOptions,
  enumScalarType,
  mergeEnumPairs,
  parseEnumPairs,
  parseEnumScalar,
  validateEnumPairs,
} from './enumPairEditor.js'

// 每次打开由宿主挂载一个新实例，取消时丢弃本地草稿。
const props = defineProps({
  title: { type: String, required: true },
  rows: { type: Array, required: true },
  dictionary: Boolean,
  dictionaryType: { type: String, default: 'text' },
  completeness: { type: String, default: 'observed' },
  requireRows: Boolean,
  applyText: { type: String, default: '应用到画布' },
  context: { type: String, default: '' },
  samples: { type: Array, default: () => [] },
  inline: Boolean,
  enumSettings: Boolean,
  outputKind: String,
  defaultValue: null,
})
const emit = defineEmits(['apply', 'close'])

let nextId = 0
const draft = ref(props.rows.map(withId))
const completeness = ref(props.completeness)
const pasteOpen = ref(false)
const pasteText = ref('')
const overwrite = ref(false)
const outputKind = ref(props.outputKind || 'legacy')
const settingsOpen = ref(!props.inline && (outputKind.value !== 'legacy' || props.defaultValue !== undefined))
const defaultInput = ref(props.defaultValue == null ? '' : String(props.defaultValue))
const defaultFormat = ref(props.defaultValue === undefined ? 'text' : enumScalarType(props.defaultValue))
const defaultValue = computed(() => {
  if (defaultFormat.value === 'legacy') return props.defaultValue
  if (defaultInput.value == null || defaultInput.value === '') return undefined
  return parseEnumScalar(defaultInput.value, defaultFormat.value)
})
const outputHint = computed(() => enumOutputOptions.find(option => option.value === outputKind.value)?.hint)
const canApply = computed(() => !issues.value.length && (!props.requireRows || rows.value.length > 0)
  && !(pasteOpen.value && pasteText.value)
  && (!props.enumSettings || !defaultInput.value || defaultValue.value !== undefined))

function withId(row) {
  return {
    ...row,
    id: ++nextId,
    targetType: props.dictionary ? 'text' : enumScalarType(row.to),
    targetInput: enumScalarType(row.to) === 'legacy' ? JSON.stringify(row.to) : String(row.to ?? ''),
    sourceInput: String(row.from ?? ''),
  }
}

const sourceLabel = computed(() => props.dictionary ? '存储值' : '源值')
const targetLabel = computed(() => props.dictionary ? '业务含义' : '目标值')
const rows = computed(() => draft.value.map(row => ({
  from: props.dictionary ? parseEnumScalar(row.sourceInput, props.dictionaryType) : row.sourceInput,
  to: row.targetType === 'legacy' ? row.to : parseEnumScalar(row.targetInput, row.targetType),
  ...(row.metadata ? { metadata: row.metadata } : {}),
})))
const issues = computed(() => validateEnumPairs(rows.value))
const issuesByLine = computed(() => {
  const result = new Map()
  for (const { line, code } of issues.value) {
    const previous = result.get(line) || []
    previous.push(issueLabel(code))
    result.set(line, previous)
  }
  return result
})

function issueLabel(code) {
  return {
    columns: '需要两列，或使用「源值=目标值」格式',
    empty_source: `请填写有效的${sourceLabel.value}`,
    empty_target: `请填写有效的${targetLabel.value}`,
    duplicate: `${sourceLabel.value}重复`,
    unclosed_quote: '引号未闭合',
  }[code]
}

const pasted = computed(() => {
  const parsed = parseEnumPairs(pasteText.value, props.dictionary
    ? value => parseEnumScalar(value, props.dictionaryType)
    : undefined)
  const existingKeys = new Set(rows.value.map(row => row.from))
  const conflicts = parsed.rows.filter(row => existingKeys.has(row.from)).length
  return { ...parsed, conflicts, added: parsed.rows.length - conflicts }
})

const availableSamples = computed(() => {
  const existing = new Set(draft.value.map(row => row.sourceInput))
  return [...new Set(props.samples.filter(value => ['string', 'number', 'boolean'].includes(typeof value) && String(value).trim()).map(String))]
    .filter(value => !existing.has(value))
    .slice(0, 30)
    .map(value => ({ value, label: JSON.stringify(value) }))
})

function addRow(from = '') {
  draft.value.push(withId({ from, to: '' }))
}

function mergePaste() {
  if (pasted.value.issues.length || !pasted.value.rows.length) return
  const old = rows.value.map((row, index) => ({ ...row, index }))
  const merged = mergeEnumPairs(old, pasted.value.rows, overwrite.value)
  draft.value = merged.map(row => row === old[row.index] ? draft.value[row.index] : withId(row))
  pasteText.value = ''
  pasteOpen.value = false
}

function apply() {
  if (!canApply.value) return
  emit('apply', { rows: rows.value, completeness: completeness.value,
    outputKind: outputKind.value === 'legacy' ? undefined : outputKind.value, defaultValue: defaultValue.value })
}

const booleanValues = [{ value: 'true', label: '是（true）' }, { value: 'false', label: '否（false）' }]
const targetTypes = [
  { value: 'text', label: '文本' },
  { value: 'number', label: '数值' },
  { value: 'boolean', label: '是／否' },
]
</script>

<template>
  <component :is="inline ? 'section' : AModal" v-bind="inline ? {} : {
    open: true, title, okText: applyText, cancelText: '取消', width: 720, maskClosable: false,
    bodyStyle: { maxHeight: 'calc(100dvh - 176px)', overflowY: 'auto' },
    style: { top: '24px' }, okButtonProps: { disabled: !canApply }, onOk: apply, onCancel: () => emit('close'),
  }">
    <div class="pair-editor" :class="{ 'is-inline': inline }">
      <p v-if="context" class="pair-context">{{ context }}</p>
      <div class="pair-actions">
        <a-radio-group v-if="dictionary" v-model:value="completeness" size="small" aria-label="字典完整性">
          <a-radio value="observed">已观察，清单可能不完整</a-radio>
          <a-radio value="confirmed">已确认完整</a-radio>
        </a-radio-group>
        <a-button size="small" :aria-expanded="pasteOpen" @click="pasteOpen = !pasteOpen">批量粘贴</a-button>
      </div>
      <div v-if="pasteOpen" class="paste-panel">
        <label for="enum-pair-paste">粘贴 Excel 两列，或逐行输入「{{ sourceLabel }}={{ targetLabel }}」。保留编码的前导零与空格。</label>
        <a-textarea id="enum-pair-paste" v-model:value="pasteText" :auto-size="{ minRows: 3, maxRows: 6 }" />
        <ul v-if="pasted.issues.length" class="paste-errors" role="alert">
          <li v-for="(issue, index) in pasted.issues" :key="index">第 {{ issue.line }} 行：{{ issueLabel(issue.code) }}</li>
        </ul>
        <template v-else-if="pasted.rows.length">
          <p class="paste-preview">新增 {{ pasted.added }} 项 · 已有 {{ pasted.conflicts }} 项</p>
          <div class="paste-preview-list">
            <div v-for="row in pasted.rows.slice(0, 8)" :key="row.line"><code>{{ row.from }}</code> → <code>{{ row.to }}</code></div>
            <span v-if="pasted.rows.length > 8">另有 {{ pasted.rows.length - 8 }} 项</span>
          </div>
          <a-checkbox v-if="pasted.conflicts" v-model:checked="overwrite">覆盖已有同值的条目</a-checkbox>
          <a-button size="small" type="primary" @click="mergePaste">合并到编辑表</a-button>
        </template>
      </div>
      <p v-if="!draft.length" class="pair-empty">{{ dictionary ? '还没有值与含义的对照。添加一行或从 Excel 粘贴两列。' : '还没有对照。添加一行或从 Excel 粘贴两列，例如 20 → 在运。' }}</p>
      <div v-else class="pair-grid" :class="{ 'is-dictionary': dictionary }">
        <strong>{{ sourceLabel }}</strong>
        <strong>{{ targetLabel }}</strong>
        <strong v-if="!dictionary">目标值格式</strong>
        <span></span>
      </div>
      <div v-if="draft.length" class="pair-rows">
        <div v-for="(row, index) in draft" :key="row.id" class="pair-grid" :class="{ 'is-dictionary': dictionary }">
          <a-textarea v-model:value="row.sourceInput" :aria-label="`${sourceLabel} ${index + 1}`" :auto-size="{ minRows: 1, maxRows: 3 }" />
          <a-select v-if="row.targetType === 'boolean'" v-model:value="row.targetInput" :aria-label="`${targetLabel} ${index + 1}`" :options="booleanValues" placeholder="请选择是或否" />
          <a-textarea v-else v-model:value="row.targetInput" :aria-label="`${targetLabel} ${index + 1}`" :disabled="row.targetType === 'legacy'" :auto-size="{ minRows: 1, maxRows: 3 }" />
          <a-select
            v-if="!dictionary"
            v-model:value="row.targetType"
            :aria-label="`值类型 ${index + 1}`"
            :options="row.targetType === 'legacy' ? [...targetTypes, { value: 'legacy', label: '原格式' }] : targetTypes"
          />
          <a-button type="text" danger :aria-label="`移除第 ${index + 1} 行`" @click="draft.splice(index, 1)">移除</a-button>
          <div v-if="issuesByLine.has(index + 1)" class="pair-error">{{ issuesByLine.get(index + 1).join('、') }}</div>
        </div>
      </div>
      <div class="pair-actions">
        <a-button class="pair-add" size="small" @click="addRow()">添加一行</a-button>
        <a-select v-if="availableSamples.length" aria-label="从样本添加源值" placeholder="从样本添加源值"
          :value="null" :options="availableSamples" show-search style="min-width: 160px" @select="addRow" />
      </div>
      <div v-if="!dictionary && draft.length" class="pair-context">编码如 08 用文本保留前导零；数值用于计算；是／否用于布尔属性。</div>
      <details v-if="enumSettings" class="pair-settings" :open="settingsOpen" @toggle="settingsOpen = $event.target.open">
        <summary>写入设置 <span v-if="inline && !settingsOpen" class="pair-context">· {{ enumOutputOptions.find(option => option.value === outputKind)?.label }} · {{ defaultValue === undefined ? '未匹配保留原值' : '已设替代值' }}</span></summary>
        <label>目标属性存什么
          <a-select v-model:value="outputKind" aria-label="枚举输出类型" :options="enumOutputOptions" />
        </label>
        <p class="pair-context">{{ outputHint }}</p>
        <label>找不到对应值时
          <div class="pair-default">
            <a-select v-if="defaultFormat === 'boolean'" v-model:value="defaultInput" aria-label="未匹配时的替代值" :options="booleanValues"
              placeholder="留空则保留原值" allow-clear />
            <a-input v-else v-model:value="defaultInput" aria-label="未匹配时的替代值" placeholder="留空则保留原值" :disabled="defaultFormat === 'legacy'" />
            <a-select v-model:value="defaultFormat" aria-label="替代值格式" :options="defaultFormat === 'legacy' ? [...targetTypes, { value: 'legacy', label: '原格式' }] : targetTypes" />
          </div>
        </label>
        <p v-if="defaultInput && defaultValue === undefined" class="pair-error" role="alert">请输入符合所选格式的替代值，或清空以保留原值。</p>
      </details>
      <div v-if="inline" class="pair-footer">
        <a-button size="small" @click="emit('close')">取消编辑</a-button>
        <a-button size="small" type="primary" :disabled="!canApply" @click="apply">{{ applyText }}</a-button>
      </div>
    </div>
  </component>
</template>

<style scoped>
.pair-editor, .paste-panel { display: grid; gap: 9px; }
.pair-context { color: #64748b; overflow-wrap: anywhere; margin: 0; }
.pair-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.pair-actions > button { margin-inline-start: auto; }
.paste-panel { background: #f5f7fb; border-radius: 8px; padding: 12px; }
.paste-panel > button, .pair-add { justify-self: start; }
.paste-errors { margin: 0; padding-inline-start: 22px; max-height: 130px; overflow-y: auto; color: #b91c1c; }
.paste-preview { margin: 0; }
.paste-preview-list { color: #475569; overflow-wrap: anywhere; }
.paste-preview-list code { white-space: pre-wrap; }
.pair-rows { display: grid; gap: 8px; max-height: min(42vh, 410px); overflow-y: auto; }
.pair-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.25fr) 100px 52px; align-items: start; gap: 8px; }
.pair-grid.is-dictionary { grid-template-columns: minmax(0, 1fr) minmax(0, 1.4fr) 52px; }
.pair-empty, .pair-settings { background: #f5f7fb; border-radius: 8px; padding: 10px 12px; margin: 0; color: #475569; }
.pair-settings summary { cursor: pointer; font-weight: 500; }
.pair-editor.is-inline { gap: 5px; background: #fff; border: 1px solid #e2e8f0; border-radius: 6px; padding: 8px; }
.is-inline .pair-actions, .is-inline .pair-grid, .is-inline .pair-rows { gap: 5px; }
.is-inline .pair-settings, .is-inline .pair-empty, .is-inline .paste-panel { padding: 6px 8px; }
.is-inline .pair-context { font-size: 12px; }
.is-inline .pair-settings label { margin-top: 4px; }
.is-inline .pair-settings summary span { font-weight: 400; }
.pair-settings label { display: grid; gap: 4px; margin-top: 8px; }
.pair-settings p { margin-top: 6px; }
.pair-default { display: grid; grid-template-columns: minmax(0, 1fr) 104px; gap: 8px; }
.pair-footer { display: flex; justify-content: flex-end; gap: 8px; }
.pair-error { grid-column: 1 / -1; color: #b91c1c; font-size: 12px; }
</style>

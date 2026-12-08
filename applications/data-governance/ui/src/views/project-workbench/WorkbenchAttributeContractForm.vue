<script setup>
import { computed, ref } from 'vue'
import { PlusOutlined } from '@ant-design/icons-vue'
import {
  appendAttributeEnumValues,
  applyAttributeContractSuggestion,
  incompatibleConstraintFields,
  normalizeAttributeEnumValue,
  validateAttributeContractForm,
  visibleConstraintFields,
} from './attributeContractForm.js'
import { t } from '@/i18n'
import WorkbenchEnumDictionaryView from './WorkbenchEnumDictionaryView.vue'
import WorkbenchEnumPairsModal from './WorkbenchEnumPairsModal.vue'
import { enumPairsFromDictionary, serializeEnumDictionary } from './enumPairEditor.js'

const props = defineProps({
  modelValue: { type: Object, required: true },
  dataType: { type: String, default: 'varchar' },
  aiSuggestion: { type: Object, default: null },
  aiLoading: { type: Boolean, default: false },
  aiError: { type: String, default: '' },
  showAiSuggestion: { type: Boolean, default: true },
})
const emit = defineEmits([
  'update:modelValue',
  'request-type-change',
  'request-ai-suggestion',
  'apply-ai-suggestion',
])
const dictionaryEditorOpen = ref(false)
const dictionaryRows = computed(() => enumPairsFromDictionary(props.modelValue.enumDictionary))
const dictionaryType = computed(() => ['int', 'integer', 'bigint'].includes(props.dataType)
  ? 'integer'
  : visible.value.numeric ? 'number' : visible.value.boolean ? 'boolean' : 'text')
const enumDraft = ref('')
const enumDraftError = ref('')
const visible = computed(() => visibleConstraintFields(props.dataType))
const errors = computed(() => validateAttributeContractForm(props.modelValue, props.dataType))
const summary = computed(() => {
  const parts = [props.modelValue.allowNull ? t('可空') : t('非空')]
  if (props.modelValue.unique) parts.push(t('唯一'))
  if (props.modelValue.enumValues?.length) parts.push(t('{0} 个枚举值', [props.modelValue.enumValues.length]))
  return parts.join(' · ')
})

// 用户 2026-10-10：本页原先还有「样例生成策略」「属性设置建议」两块，已按用户要求去掉
// （看不懂、且与对象/属性其它位置重复）。下面这些取值/校验逻辑仍由父组件与
// `attributeContractForm.js` 使用（identity/contract 落库口径未变），只是本页不再提供编辑器。

function patch(values) {
  emit('update:modelValue', { ...props.modelValue, ...values })
}

function addEnum() {
  const draft = enumDraft.value.trim()
  if (!draft) return
  const tokens = draft.split(/[,，;；\n\r]+/).map(value => value.trim()).filter(Boolean)
  const accepted = tokens.filter(value => normalizeAttributeEnumValue(value, props.dataType) !== null)
  const rejected = tokens.filter(value => normalizeAttributeEnumValue(value, props.dataType) === null)
  if (!accepted.length) {
    enumDraftError.value = t('请输入符合当前数据类型的允许值')
    return
  }
  const next = appendAttributeEnumValues(props.modelValue.enumValues || [], draft, props.dataType)
  enumDraftError.value = rejected.length
    ? t('已忽略不符合当前数据类型的值：{0}', [rejected.join('、')])
    : ''
  if (next.length !== (props.modelValue.enumValues || []).length) patch({ enumValues: next })
  enumDraft.value = ''
}

function removeEnum(value) {
  patch({ enumValues: (props.modelValue.enumValues || []).filter(item => item !== value) })
}

function requestTypeChange(nextType) {
  emit('request-type-change', {
    fromType: props.dataType,
    toType: nextType,
    incompatibleFields: incompatibleConstraintFields(props.modelValue, props.dataType, nextType),
  })
}

// AI 建议链路保留（父组件仍传 aiSuggestion / 仍监听 apply-ai-suggestion）：
// 本轮只撤掉了本页的入口与展示块，不改协议，避免影响其它调用方。
function applySuggestion() {
  const next = applyAttributeContractSuggestion(props.modelValue, props.aiSuggestion || {})
  emit('apply-ai-suggestion', next)
  emit('update:modelValue', next)
}

defineExpose({ requestTypeChange, errors, applySuggestion })
</script>

<template>
  <div class="attribute-contract-panel">
    <div class="contract-header">
      <div>
        <strong>{{ $t('约束与生成') }}</strong>
        <!-- 用户 2026-09-30：原句写「生成样例时应遵循的方式」，而"造样例"这条功能已下线
             （现在统一由 AI 按本体语义造数据），措辞过时 ⇒ 改为与现状一致的说法。 -->
        <span>{{ $t('决定哪些值合法，以及生成数据时应遵循的方式') }}</span>
      </div>
      <a-tag color="blue">{{ summary }}</a-tag>
    </div>

      <section class="contract-section">
        <header><strong>{{ $t('合法性约束') }}</strong></header>
        <div class="switch-grid">
          <label><span>{{ $t('允许空值') }}</span><a-switch :checked="modelValue.allowNull" @change="value => patch({ allowNull: value, nullRate: value ? modelValue.nullRate : 0 })" /></label>
          <label><span>{{ $t('唯一值') }}</span><a-switch :checked="modelValue.unique" @change="value => patch({ unique: value })" /></label>
        </div>

        <a-form-item :label="$t('枚举值')">
          <div class="enum-editor">
            <a-input v-model:value="enumDraft" :placeholder="$t('输入一个或多个值，用逗号、分号或换行分隔')" @keydown.enter.prevent.stop="addEnum" />
            <a-tooltip :title="$t('添加允许值')"><a-button shape="circle" :disabled="!enumDraft.trim()" @click.prevent="addEnum"><PlusOutlined /></a-button></a-tooltip>
          </div>
          <span v-if="enumDraftError" class="field-error">{{ enumDraftError }}</span>
          <div v-if="modelValue.enumValues?.length" class="enum-tags">
            <a-tag v-for="value in modelValue.enumValues" :key="String(value)" closable @close.prevent="removeEnum(value)">{{ value }}</a-tag>
          </div>
        </a-form-item>

        <section class="contract-section">
          <header>
            <strong>{{ $t('枚举字典') }}</strong>
            <a-button size="small" @click="dictionaryEditorOpen = true">{{ $t('编辑编码与含义') }}</a-button>
          </header>
          <WorkbenchEnumDictionaryView :dictionary="modelValue.enumDictionary" />
          <span class="dictionary-note">{{ $t('用于说明已存储编码的含义，允许值与字段转换分别设置。') }}</span>
          <WorkbenchEnumPairsModal
            v-if="dictionaryEditorOpen"
            title="编辑编码与含义"
            apply-text="应用到属性"
            dictionary
            :dictionary-type="dictionaryType"
            :rows="dictionaryRows"
            :completeness="modelValue.enumDictionary?.completeness || 'observed'"
            @close="dictionaryEditorOpen = false"
            @apply="({ rows, completeness }) => {
              patch({ enumDictionary: serializeEnumDictionary(rows, completeness) });
              dictionaryEditorOpen = false;
            }"
          />
        </section>

        <div v-if="visible.numeric || visible.temporal" class="range-grid">
          <a-form-item :label="$t('最小值')"><a-input-number v-if="visible.numeric" :value="modelValue.min" style="width: 100%" @change="value => patch({ min: value })" /><a-input v-else :value="modelValue.min" :type="dataType === 'date' ? 'date' : 'datetime-local'" @change="event => patch({ min: event.target.value || null })" /></a-form-item>
          <a-form-item :label="$t('最大值')"><a-input-number v-if="visible.numeric" :value="modelValue.max" style="width: 100%" @change="value => patch({ max: value })" /><a-input v-else :value="modelValue.max" :type="dataType === 'date' ? 'date' : 'datetime-local'" @change="event => patch({ max: event.target.value || null })" /></a-form-item>
          <a-checkbox :checked="modelValue.minInclusive" @change="event => patch({ minInclusive: event.target.checked })">{{ $t('包含最小值') }}</a-checkbox>
          <a-checkbox :checked="modelValue.maxInclusive" @change="event => patch({ maxInclusive: event.target.checked })">{{ $t('包含最大值') }}</a-checkbox>
        </div>

        <div v-if="visible.string" class="range-grid">
          <a-form-item :label="$t('最小长度')"><a-input-number :value="modelValue.minLength" :min="0" style="width: 100%" @change="value => patch({ minLength: value })" /></a-form-item>
          <a-form-item :label="$t('最大长度')"><a-input-number :value="modelValue.maxLength" :min="0" style="width: 100%" @change="value => patch({ maxLength: value })" /></a-form-item>
          <a-form-item :label="$t('正则格式')" class="wide-field"><a-input :value="modelValue.pattern" :placeholder="$t('如 ^C-[0-9]\u007b4\u007d$')" @change="event => patch({ pattern: event.target.value })" /></a-form-item>
        </div>
      </section>

      <a-alert v-if="errors.length" type="error" show-icon :message="errors.join('；')" />
  </div>
</template>

<style scoped>
.attribute-contract-panel { display: grid; gap: 12px; padding: 2px 0; }
.contract-header { min-width: 0; display: flex; align-items: center; justify-content: space-between; gap: 12px; padding-bottom: 8px; border-bottom: 1px solid #e2e8f0; }
.contract-header > div { min-width: 0; display: grid; gap: 3px; }
.contract-header strong { color: #0f172a; font-size: 13px; }
.contract-header span { min-width: 0; color: #64748b; font-size: 11px; line-height: 1.5; }
.contract-section { display: grid; gap: 10px; padding: 12px 0; border-top: 1px solid #e2e8f0; }
.contract-section:first-child { padding-top: 0; border-top: 0; }
.contract-section header { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.contract-section :deep(.ant-form-item) { margin-bottom: 0; }
.switch-grid, .range-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.switch-grid label { min-height: 38px; display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 7px 9px; border: 1px solid #e2e8f0; border-radius: 6px; color: #334155; font-size: 12px; }
.wide-field { grid-column: 1 / -1; }
.enum-editor { display: grid; grid-template-columns: minmax(0, 1fr) 32px; gap: 8px; }
.enum-tags { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 8px; }
.field-error { display: block; margin-top: 5px; color: #dc2626; font-size: 11px; }
@media (max-width: 620px) { .switch-grid, .range-grid { grid-template-columns: 1fr; } .wide-field { grid-column: auto; } }
</style>

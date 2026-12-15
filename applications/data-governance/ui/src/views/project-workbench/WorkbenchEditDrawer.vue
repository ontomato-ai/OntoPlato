<template>
  <div
    v-if="open"
    class="workbench-edit-drawer-overlay"
    @click.self="$emit('close')"
  >
    <aside
      class="workbench-edit-drawer"
      role="dialog"
      aria-modal="true"
      :aria-label="$t('编辑 \u007b0\u007d', [selectedNode.title || $t('资源')])"
      @click.stop
    >
      <header class="right-panel-head edit-drawer-head">
        <div>
          <strong>{{ $t('编辑 \u007b0\u007d', [selectedNode.title || $t('资源')]) }}</strong>
          <span>{{ selectedNode.kind }} · {{ selectedNodeSummary }}</span>
        </div>
        <a-button
          size="small"
          @click="$emit('close')"
        > {{ $t('关闭') }} </a-button>
      </header>
      <div class="edit-drawer-body">
        <section
          v-if="selectedNode.type === 'field-mapping-draft'"
          class="editor-block mapping-draft-block"
        >
          <strong>{{ $t('新建字段映射') }}</strong>
          <div class="mapping-draft-route">
            <code>{{ sourceFieldDropPayload?.sourceField?.tableName }}.{{ sourceFieldDropPayload?.sourceField?.fieldName }}</code>
            <span>→</span>
            <code>{{ sourceFieldDropPayload?.targetClass }}{{ sourceFieldDropPayload?.targetAttribute ? `.${sourceFieldDropPayload.targetAttribute}` : '' }}</code>
          </div>
          <p class="editor-hint"> {{ $t('这是拖拽创建的字段映射，保存后会直接写入当前项目的映射定义。') }} </p>
          <a-alert
            v-if="!canSaveMappingDraft"
            type="warning"
            show-icon
            :message="$t('请将来源字段拖放到一个具体的本体属性。')"
          />
        </section>
        <section
          v-else-if="selectedNode.type === 'ontology-attribute'"
          class="editor-block ontology-attribute-block"
        >
          <strong>{{ $t('属性编辑') }}</strong>
          <a-form
            layout="vertical"
            class="attribute-edit-form"
          >
            <a-tabs v-model:active-key="activeAttributeTab" class="attribute-editor-tabs">
              <a-tab-pane key="basic" :tab="$t('基本信息')">
                <!-- 同弹框：给了 #label 插槽就不能再传 :label（antd 取 `props.label ?? slots.label()`，
                     传了 label prop 会把插槽整个忽略，徽章静默不渲染）。 -->
                <a-form-item required>
                  <!-- 用户 2026-10-10：与居中弹框同构——主键属性只多一个「主键」徽章，
                       身份规则卡在「编辑对象」里统一维护（这里不再重复展示）。 -->
                  <template #label>
                    <span class="attribute-name-label">
                      {{ $t('英文名称') }}
                      <a-tag
                        v-if="attributeForm?.is_pk"
                        color="blue"
                        :title="$t('主键属性：身份规则在「编辑对象」里统一维护')"
                      >
                        {{ $t('主键') }}
                      </a-tag>
                    </span>
                  </template>
                  <a-input
                    v-model:value="attributeForm.name"
                    :placeholder="$t('如: customerName')"
                    disabled
                  />
                </a-form-item>

                <a-form-item
                  :label="$t('中文语义名称')"
                  required
                >
                  <a-input
                    v-model:value="attributeForm.alias"
                    :placeholder="$t('如: 客户名称')"
                  />
                </a-form-item>

                <a-form-item :label="$t('数据类型')">
                  <a-select
                    :value="attributeForm.type"
                    :placeholder="$t('请选择类型')"
                    style="width: 100%"
                    @change="handleAttributeTypeChange"
                  >
                    <a-select-option
                      v-for="option in attributeTypeOptions"
                      :key="option.value"
                      :value="option.value"
                    >
                      {{ option.label }}
                    </a-select-option>
                  </a-select>
                </a-form-item>

                <a-form-item :label="$t('描述')">
                  <a-textarea
                    v-model:value="attributeForm.description"
                    :placeholder="$t('请输入属性描述...')"
                    :rows="2"
                  />
                </a-form-item>
              </a-tab-pane>

              <a-tab-pane key="contract" :tab="$t('约束与生成')">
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
          <div
            v-if="attributeSourceText"
            class="attribute-source-context"
          >
            <span>{{ $t('来源字段') }}</span>
            <code>{{ attributeSourceText }}</code>
          </div>
        </section>
        <section
          v-else-if="selectedNode.type === 'ontology-field-operation'"
          class="editor-block ontology-field-operation-block"
        >
          <strong>{{ $t('本体字段操作') }}</strong>
          <div class="mapping-draft-route">
            <code>{{ selectedNode.payload?.classAlias || selectedNode.payload?.className || $t('本体对象') }}</code>
            <span>·</span>
            <code>{{ selectedNode.payload?.attributeAlias || selectedNode.payload?.attributeName || selectedNode.title }}</code>
          </div>
          <p class="editor-hint"> {{ $t('字段新增和编辑使用字段表单，删除需要二次确认；拖动排序会先形成排序操作上下文，不自动修改字段映射规则。') }} </p>
        </section>
        <section
          v-if="showGenericEditorBlocks"
          class="editor-block"
        >
          <strong>{{ $t('基础信息') }}</strong>
          <label> {{ $t('名称') }} <a-input :value="selectedNode.title" />
          </label>
          <label> {{ $t('类型') }} <a-input :value="selectedNode.kind" />
          </label>
          <label> {{ $t('业务说明') }} <a-textarea
              :value="selectedNodeSummary"
              :rows="4"
            />
          </label>
        </section>
        <section
          v-if="showGenericEditorBlocks"
          class="editor-block"
        >
          <strong>{{ $t('保存前校验') }}</strong>
          <ul>
            <li>{{ $t('ID 规则必须完整且可追溯。') }}</li>
            <li>{{ $t('字段映射不能静默丢失。') }}</li>
            <li>{{ $t('关系两端必须能被下游对象数据找到。') }}</li>
          </ul>
        </section>
      </div>
      <footer class="edit-drawer-footer">
        <a-button
          size="small"
          @click="$emit('close')"
        > {{ $t('取消') }} </a-button>
        <a-button
          size="small"
          type="primary"
          :disabled="!canSave"
          @click="$emit('save')"
        > {{ $t('保存') }} </a-button>
      </footer>
    </aside>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import WorkbenchAttributeContractForm from './WorkbenchAttributeContractForm.vue'
import { incompatibleConstraintFields } from './attributeContractForm.js'
import { t } from '@/i18n'

const props = defineProps({
  open: {
    type: Boolean,
    default: false,
  },
  selectedNode: {
    type: Object,
    default: () => ({}),
  },
  selectedNodeSummary: {
    type: String,
    default: '',
  },
  sourceFieldDropPayload: {
    type: Object,
    default: null,
  },
  attributeForm: {
    type: Object,
    default: null,
  },
  attributeContractForm: {
    type: Object,
    default: () => ({}),
  },
  attributeAiSuggestion: {
    type: Object,
    default: null,
  },
  attributeAiLoading: {
    type: Boolean,
    default: false,
  },
  attributeAiError: {
    type: String,
    default: '',
  },
})

const activeAttributeTab = ref('basic')

watch(() => props.attributeAiSuggestion, suggestion => {
  if (suggestion) activeAttributeTab.value = 'contract'
})

watch(() => props.open, open => {
  if (open) activeAttributeTab.value = props.attributeAiSuggestion ? 'contract' : 'basic'
})

const emit = defineEmits([
  'close',
  'save',
  'update:attribute-contract-form',
  'request-attribute-type-change',
  'request-attribute-ai-suggestion',
  'apply-attribute-ai-suggestion',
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

const isAttributeEditor = computed(() => props.selectedNode?.type === 'ontology-attribute')
const isFieldMappingDraft = computed(() => props.selectedNode?.type === 'field-mapping-draft')
const showGenericEditorBlocks = computed(() => {
  return !['ontology-attribute', 'field-mapping-draft', 'ontology-field-operation'].includes(props.selectedNode?.type)
})
const canSave = computed(() => {
  if (isFieldMappingDraft.value) return canSaveMappingDraft.value
  if (!isAttributeEditor.value) return true
  return Boolean(props.attributeForm?.name?.trim() && props.attributeForm?.alias?.trim())
})
const canSaveMappingDraft = computed(() => {
  const source = props.sourceFieldDropPayload?.sourceField || {}
  return Boolean(
    Number(source.datasourceId || source.datasource_id) > 0
    && String(source.tableName || source.table_name || '').trim()
    && String(source.fieldName || source.field_name || '').trim()
    && String(props.sourceFieldDropPayload?.targetClass || props.sourceFieldDropPayload?.target_class || '').trim()
    && String(props.sourceFieldDropPayload?.targetAttribute || props.sourceFieldDropPayload?.target_attribute || '').trim()
  )
})
const attributeSourceText = computed(() => {
  const form = props.attributeForm || {}
  const table = form.source_table || ''
  const field = form.source_field || ''
  if (table && field) return `${table}.${field}`
  return field || ''
})
</script>

<style scoped>
.workbench-edit-drawer-overlay {
  position: absolute;
  inset: 0;
  z-index: 80;
  display: flex;
  justify-content: flex-end;
  background: rgba(15, 23, 42, 0.38);
  backdrop-filter: blur(1px);
  animation: editOverlayIn .14s ease both;
}

.workbench-edit-drawer {
  width: min(520px, 42vw);
  min-width: 420px;
  display: flex;
  flex-direction: column;
  background: #fff;
  box-shadow: -18px 0 40px rgba(15, 23, 42, 0.18);
  animation: editDrawerIn .18s ease both;
}

.right-panel-head {
  min-height: 46px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  border-bottom: 1px solid #e2e8f0;
  cursor: pointer;
}

.right-panel-head > div:first-child {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.right-panel-head span {
  color: #94a3b8;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.edit-drawer-head {
  cursor: default;
}

.edit-drawer-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px;
  overflow: auto;
  background: #f8fafc;
}

.edit-drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 10px 14px;
  border-top: 1px solid #e2e8f0;
  background: #fff;
}

.editor-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #fff;
}

.editor-block strong {
  color: #0f172a;
  font-size: 13px;
}

.editor-block label {
  display: flex;
  flex-direction: column;
  gap: 5px;
  color: #64748b;
  font-size: 12px;
}

.editor-block ul {
  margin: 0;
  padding-left: 18px;
  color: #64748b;
  line-height: 1.8;
}

.mapping-draft-route {
  display: flex;
  align-items: center;
  gap: 8px;
  color: #64748b;
}

.mapping-draft-route code {
  padding: 3px 6px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #334155;
  font-size: 12px;
}

.editor-hint {
  margin: 0;
  color: #64748b;
  font-size: 12px;
  line-height: 1.6;
}

.attribute-edit-form :deep(.ant-form-item) {
  margin-bottom: 12px;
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

.attribute-primary-key-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  min-height: 42px;
  padding: 9px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
}

.attribute-primary-key-row > div {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.attribute-primary-key-row strong {
  color: #334155;
  font-size: 13px;
  font-weight: 700;
  line-height: 18px;
}

.attribute-primary-key-row span {
  color: #64748b;
  font-size: 12px;
  line-height: 18px;
}

.attribute-field-hint {
  margin: 6px 0 0;
  color: #94a3b8;
  font-size: 12px;
  line-height: 18px;
}

.identity-rule-card {
  margin-top: 8px;
  padding: 10px;
  border: 1px solid #dbeafe;
  border-radius: 8px;
  background: #eff6ff;
}

.identity-rule-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 8px;
}

.identity-rule-card-head strong {
  color: #1e3a8a;
  font-size: 13px;
  font-weight: 700;
}

.identity-rule-card dl {
  display: grid;
  gap: 6px;
  margin: 0;
}

.identity-rule-card dl > div {
  display: grid;
  grid-template-columns: 72px minmax(0, 1fr);
  gap: 8px;
  align-items: start;
}

.identity-rule-card dt,
.identity-rule-card dd {
  margin: 0;
  font-size: 12px;
  line-height: 18px;
}

.identity-rule-card dt {
  color: #64748b;
}

.identity-rule-card dd {
  min-width: 0;
  color: #1e293b;
  overflow-wrap: anywhere;
}

.identity-rule-card code {
  color: #1d4ed8;
  font-size: 12px;
}

.attribute-source-context {
  display: grid;
  grid-template-columns: 64px minmax(0, 1fr);
  gap: 6px 8px;
  padding: 9px 10px;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  background: #f8fafc;
}

.attribute-source-context span {
  color: #64748b;
  font-size: 12px;
  line-height: 20px;
}

.attribute-source-context code {
  min-width: 0;
  color: #334155;
  font-size: 12px;
  line-height: 20px;
  overflow-wrap: anywhere;
}

.attribute-source-context p {
  grid-column: 1 / -1;
  margin: 0;
  color: #94a3b8;
  font-size: 12px;
  line-height: 18px;
}

@keyframes editOverlayIn {
  from {
    opacity: 0;
  }
  to {
    opacity: 1;
  }
}

@keyframes editDrawerIn {
  from {
    transform: translateX(16px);
    opacity: 0;
  }
  to {
    transform: translateX(0);
    opacity: 1;
  }
}
</style>


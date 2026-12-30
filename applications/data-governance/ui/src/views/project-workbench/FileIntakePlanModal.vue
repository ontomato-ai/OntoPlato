<template>
  <a-modal
    :open="open"
    :title="$t('文件摄取计划')"
    :confirm-loading="saving"
    :ok-text="$t('保存计划')"
    :cancel-text="$t('取消')"
    @update:open="(value) => emit('update:open', value)"
    @ok="save"
  >
    <a-spin :spinning="loading">
      <div v-if="plan" class="intake-plan">
        <div class="intake-plan__head">
          <strong>{{ fileName || plan.file_name }}</strong>
          <span class="intake-plan__badge">{{ categoryLabel(plan.classification?.category) }}</span>
        </div>
        <p class="intake-plan__meta">
          {{ $t('解析器：{0} · 大小：{1} · 入口：{2}', [
            parserLabel(plan.classification?.parser),
            sizeLabel(plan.classification?.size_tier),
            entryLabel(plan.entry),
          ]) }}
        </p>
        <p v-if="plan.recommended_entry && plan.recommended_entry !== plan.entry" class="intake-plan__warning">
          {{ $t('该入口可能不合适，建议改用：{0}', [entryLabel(plan.recommended_entry)]) }}
        </p>

        <a-divider style="margin: 12px 0" />
        <div class="intake-plan__row">
          <span class="intake-plan__label">{{ $t('用途') }}</span>
          <a-radio-group v-model:value="intent" size="small">
            <a-radio-button value="knowledge_archive">{{ $t('归档') }}</a-radio-button>
            <a-radio-button value="knowledge_extraction">{{ $t('知识提取') }}</a-radio-button>
            <a-radio-button value="data_source">{{ $t('数据来源') }}</a-radio-button>
            <a-radio-button value="temporary_attachment">{{ $t('临时附件') }}</a-radio-button>
          </a-radio-group>
        </div>
        <div class="intake-plan__row">
          <span class="intake-plan__label">{{ $t('索引策略') }}</span>
          <a-select v-model:value="policy" size="small" style="min-width: 150px">
            <a-select-option value="full">{{ $t('全量索引') }}</a-select-option>
            <a-select-option value="selective">{{ $t('选择性索引') }}</a-select-option>
            <a-select-option value="structured_only">{{ $t('仅结构化') }}</a-select-option>
            <a-select-option value="none">{{ $t('不索引') }}</a-select-option>
          </a-select>
        </div>

        <div class="intake-plan__steps">
          <span class="intake-plan__label">{{ $t('后续动作') }}</span>
          <div class="intake-plan__chips">
            <span v-for="step in plan.execution || []" :key="step" class="intake-plan__chip">{{ stepLabel(step) }}</span>
          </div>
        </div>

        <div v-if="duplicateIds.length" class="intake-plan__warning">
          {{ $t('项目里已有相同内容的文件（{0} 个），本文件仍会单独保存；建议复用已有文件。', [duplicateIds.length]) }}
        </div>

        <div v-if="plan.warnings?.length" class="intake-plan__warnings">
          <p v-for="warning in plan.warnings" :key="warning">· {{ warning }}</p>
        </div>
      </div>
    </a-spin>
  </a-modal>
</template>

<script setup>
import { ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'
import { t } from '@/i18n'

const props = defineProps({
  open: { type: Boolean, default: false },
  fileId: { type: String, default: '' },
  projectId: { type: Number, default: 0 },
  entry: { type: String, default: 'generic' },
  fileName: { type: String, default: '' },
  initialPlan: { type: Object, default: null },
})
const emit = defineEmits(['update:open', 'saved'])

const loading = ref(false)
const saving = ref(false)
const plan = ref(null)
const intent = ref('knowledge_archive')
const policy = ref('selective')
const duplicateIds = ref([])

const CATEGORY_LABELS = {
  structured_xml: '机器结构化 XML',
  structured_json: '结构化 JSON',
  tabular: '表格数据集',
  document: '叙述文档',
  archive: '压缩包',
  image: '图片',
  audio: '音视频',
  unknown: '未知类型',
}
const ENTRY_LABELS = {
  ai_conversation: 'AI 对话附件',
  data_source: '数据来源',
  knowledge_asset: '知识资产',
  generic: '通用上传',
}
const SIZE_LABELS = {
  small: '小文件（<1MB）',
  medium: '中等文件（1–20MB）',
  large: '大文件（20–100MB）',
  huge: '超大文件（≥100MB）',
}
const PARSER_LABELS = {
  document_text: '文档文本解析',
  slcl_structured_xml: 'SLCL 结构化解析',
  json_flat: 'JSON 展开',
  csv_rows: 'CSV 行解析',
  xlsx_rows: 'Excel 行解析',
  parquet_table: 'Parquet 表解析',
  archive_unpack: '压缩包解包',
  image_multimodal: '图片多模态解析',
  audio_asr: '音频转写',
  tabular_dataset: '表格数据集解析',
  unsupported: '暂不支持的格式',
}
const STEP_LABELS = {
  parse_structured_facts: '解析结构化事实',
  persist_structured_facts: '写入结构化事实',
  skip_vector: '跳过向量索引',
  parse_document_chunks: '解析文档分片',
  index_vector_selective: '选择性向量索引',
  index_vector: '向量索引',
  extract_optional: '可选知识提取',
  extract_knowledge: '知识提取',
  attach_to_conversation: '关联到当前会话',
  parse_on_demand: '按需解析',
  ingest_dataset: '入库为数据集',
  parse_tabular_dataset: '解析表格数据集',
  unpack_then_classify: '解包后重新分类',
  multimodal_ocr_caption: '图片 OCR/描述',
  choose_supported_parser: '选择支持的解析器',
  ensure_knowledge_source: '登记知识来源',
  apply_index_policy: '应用索引策略',
  asr: '音频转写',
  multimodal: '多模态处理',
}

function categoryLabel(value) {
  return t(CATEGORY_LABELS[value] || value || '未知类型')
}
function entryLabel(value) {
  return t(ENTRY_LABELS[value] || value || '通用上传')
}
function sizeLabel(value) {
  return t(SIZE_LABELS[value] || value || '未知大小')
}
function parserLabel(value) {
  return t(PARSER_LABELS[value] || value || '未识别解析器')
}
function stepLabel(value) {
  return t(STEP_LABELS[value] || value)
}

async function loadPlan() {
  if (!props.open || !props.fileId || !props.projectId) return
  loading.value = true
  try {
    const response = await api.files.getIntakePlan(props.fileId, props.projectId)
    let current = response?.plan || props.initialPlan
    duplicateIds.value = Array.isArray(response?.duplicate_file_ids) ? response.duplicate_file_ids : []
    if (!current) {
      const built = await api.files.buildIntakePlan(props.fileId, props.projectId, { entry: props.entry })
      current = built?.plan
      duplicateIds.value = Array.isArray(built?.duplicate_file_ids) ? built.duplicate_file_ids : duplicateIds.value
    }
    plan.value = current || null
    intent.value = current?.intent || 'knowledge_archive'
    policy.value = current?.index_policy || 'selective'
  } finally {
    loading.value = false
  }
}

async function save() {
  if (!props.fileId || !props.projectId) return
  saving.value = true
  try {
    const response = await api.files.buildIntakePlan(props.fileId, props.projectId, {
      entry: props.entry,
      intent: intent.value,
      index_policy: policy.value,
      persist: true,
    })
    plan.value = response?.plan || plan.value
    duplicateIds.value = Array.isArray(response?.duplicate_file_ids) ? response.duplicate_file_ids : duplicateIds.value
    const executed = await api.files.executeIntakePlan(props.fileId, props.projectId, {
      entry: props.entry,
      intent: intent.value,
      index_policy: policy.value,
      persist: true,
    })
    const result = executed?.result || executed?.plan?.execution_result || {}
    plan.value = executed?.plan || plan.value
    if (result.status === 'delegated') {
      message.info(t('计划已保存；后续步骤将由对应处理管线执行。'))
    } else if (result.status === 'temporary') {
      message.info(t('计划已保存；会话临时附件不会进入项目索引。'))
    } else {
      message.success(t('计划已保存并执行'))
    }
    emit('saved', plan.value)
    emit('update:open', false)
  } catch (error) {
    message.error(error?.message || t('计划执行失败'))
  } finally {
    saving.value = false
  }
}

watch(() => [props.open, props.fileId, props.projectId, props.entry], loadPlan, { immediate: true })
</script>

<style scoped>
.intake-plan__head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.intake-plan__badge {
  padding: 2px 8px;
  border-radius: 999px;
  background: #eef2ff;
  color: #4338ca;
  font-size: 12px;
}
.intake-plan__meta {
  margin: 6px 0 0;
  color: #64748b;
  font-size: 12px;
}
.intake-plan__warning {
  margin: 10px 0 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: #fff7ed;
  color: #9a3412;
  font-size: 12px;
}
.intake-plan__row {
  display: flex;
  align-items: center;
  gap: 12px;
  margin: 10px 0;
}
.intake-plan__label {
  color: #64748b;
  font-size: 12px;
  min-width: 56px;
}
.intake-plan__steps {
  display: flex;
  gap: 12px;
  margin-top: 10px;
}
.intake-plan__chips {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.intake-plan__chip {
  padding: 2px 8px;
  border-radius: 6px;
  background: #f1f5f9;
  color: #475569;
  font-size: 12px;
}
.intake-plan__warnings {
  margin-top: 10px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8fafc;
  color: #64748b;
  font-size: 12px;
  line-height: 1.7;
}
</style>


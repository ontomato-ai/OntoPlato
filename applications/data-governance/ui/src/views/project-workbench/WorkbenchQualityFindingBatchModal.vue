<template>
  <a-modal
    :open="true"
    :title="$t('批量处置质量问题')"
    :width="560"
    :z-index="1100"
    :closable="!busy"
    :keyboard="!busy"
    :mask-closable="false"
    @cancel="$emit('close')"
  >
    <a-form layout="vertical" :disabled="busy">
      <a-form-item :label="$t('当前数据来源')">
        <strong>{{ datasource.name || datasource.id }}</strong>
      </a-form-item>
      <a-form-item :label="$t('处置范围')">
        <a-radio-group v-model:value="scope" :disabled="busy">
          <a-radio value="datasource">{{ $t('整个数据来源') }}</a-radio>
          <a-radio value="kind">{{ $t('按问题类型') }}</a-radio>
          <a-radio value="run">{{ $t('按检查批次') }}</a-radio>
        </a-radio-group>
      </a-form-item>
      <a-form-item v-if="scope === 'kind'" :label="$t('问题类型')">
        <a-select
          v-model:value="issueKind"
          show-search
          option-filter-prop="label"
          :get-popup-container="selectPopupContainer"
          :placeholder="$t('请选择问题类型')"
          :loading="optionsLoading"
          :options="issueKindOptions"
        />
      </a-form-item>
      <a-form-item v-if="scope === 'run'" :label="$t('检查批次')">
        <a-select
          v-model:value="qualityRunId"
          show-search
          option-filter-prop="label"
          :get-popup-container="selectPopupContainer"
          :placeholder="$t('请选择检查批次')"
          :loading="optionsLoading"
          :options="runOptions"
        />
      </a-form-item>
      <a-alert v-if="optionsError && scope !== 'datasource'" class="quality-batch-notice" type="error" show-icon :message="optionsError">
        <template #action>
          <a-button size="small" :disabled="busy" @click="loadOptions">{{ $t('重试') }}</a-button>
        </template>
      </a-alert>
      <a-form-item :label="$t('处置动作')">
        <a-radio-group v-model:value="status" :disabled="busy">
          <a-radio value="acknowledged">{{ $t('标记已处理') }}</a-radio>
          <a-radio value="ignored">{{ $t('忽略') }}</a-radio>
        </a-radio-group>
      </a-form-item>
      <a-form-item :label="$t('处置说明（选填）')">
        <a-textarea v-model:value="note" :maxlength="2000" :auto-size="{ minRows: 2, maxRows: 3 }" />
      </a-form-item>
    </a-form>

    <p class="quality-batch-help">{{ $t('处理范围内所有待处理或调查中的问题，不受明细搜索和筛选限制。') }}</p>
    <a-alert v-if="errorText" class="quality-batch-notice" type="error" show-icon :message="errorText" />
    <a-alert v-if="preview" type="info" show-icon :message="previewMessage">
      <template v-if="preview.count" #description>
        <p class="quality-batch-help">{{ $t('确认后，命中问题会从待处理列表移除。') }}</p>
        <ul v-if="preview.items?.length" class="quality-batch-samples">
          <li v-for="item in preview.items" :key="item.finding_id">
            {{ [item.table_name, item.field_name].filter(Boolean).join('.') }}<template v-if="item.table_name || item.field_name"> · </template>{{ item.description }}
          </li>
        </ul>
      </template>
    </a-alert>
    <template #footer>
      <a-button :disabled="busy" @click="$emit('close')">{{ $t('取消') }}</a-button>
      <a-button
        v-if="applyRequest"
        type="primary"
        :loading="applying"
        :disabled="busy"
        @click="applyBatch"
      >{{ $t('确认批量处置') }}</a-button>
      <a-button
        v-else
        type="primary"
        :loading="previewing"
        :disabled="!request || busy"
        @click="previewBatch"
      >{{ $t('预览影响范围') }}</a-button>
    </template>
  </a-modal>
</template>

<script setup>
import { computed, onMounted, ref, shallowRef, watch } from 'vue'
import api from '@/api'
import { t } from '@/i18n'
import { buildQualityFindingBatchRequest, confirmQualityFindingBatchRequest } from './qualityFindingBatch.js'
import { coverageCheckTypeLabel } from './qualityRunPresentation.js'

const props = defineProps({
  projectId: { type: [Number, String], required: true },
  datasource: { type: Object, required: true },
})
const emit = defineEmits(['close', 'applied'])
const selectPopupContainer = trigger => trigger.parentElement

const scope = ref('datasource')
const issueKind = ref()
const qualityRunId = ref()
const status = ref('acknowledged')
const note = ref('')
const options = ref({})
const optionsLoading = ref(false)
const optionsError = ref('')
const preview = shallowRef(null)
const errorText = ref('')
const previewing = ref(false)
const applying = ref(false)
const busy = computed(() => previewing.value || applying.value)
const issueKindOptions = computed(() => (options.value.issue_kinds || []).map(value => ({
  value,
  label: value === 'quality_issue' ? t('一般质量问题') : coverageCheckTypeLabel(value),
})))
const runOptions = computed(() => (options.value.quality_run_ids || []).map(value => ({
  value,
  label: value === props.datasource.qualityRunId ? t('最近报告 · {0}', [value]) : value,
})))
const request = computed(() => buildQualityFindingBatchRequest({
  datasourceId: props.datasource.id,
  scope: scope.value,
  issueKind: issueKind.value,
  qualityRunId: qualityRunId.value,
  status: status.value,
  note: note.value,
}))
const applyRequest = computed(() => preview.value?.request === request.value
  ? confirmQualityFindingBatchRequest(request.value, preview.value)
  : null)
const previewMessage = computed(() => preview.value?.count
  ? t('命中 {0} 条待处置问题（下方为样例）', [preview.value.count])
  : t('此范围没有待处置的问题'))

watch(request, () => {
  preview.value = null
  errorText.value = ''
})

function batchError(error, fallback) {
  const data = error?.response?.data
  return [data?.detail?.message, data?.detail, data?.message, data?.msg, error?.message]
    .find(value => typeof value === 'string' && value.trim()) || fallback
}

async function loadOptions() {
  optionsLoading.value = true
  optionsError.value = ''
  try {
    const response = await api.quality.findingBatchOptions(props.projectId, props.datasource.id)
    options.value = response
  } catch (error) {
    optionsError.value = batchError(error, t('处置范围加载失败'))
  } finally {
    optionsLoading.value = false
  }
}

async function previewBatch() {
  const payload = request.value
  if (!payload || busy.value) return
  previewing.value = true
  preview.value = null
  errorText.value = ''
  try {
    const response = await api.quality.previewFindingBatch(props.projectId, payload)
    if (request.value === payload) preview.value = { ...response, request: payload }
  } catch (error) {
    errorText.value = batchError(error, t('批量处置预览失败'))
  } finally {
    previewing.value = false
  }
}

async function applyBatch() {
  const payload = applyRequest.value
  if (!payload || busy.value) return
  applying.value = true
  errorText.value = ''
  try {
    const response = await api.quality.applyFindingBatch(props.projectId, payload)
    emit('applied', response)
  } catch (error) {
    preview.value = null
    if (error?.response?.status === 409) {
      errorText.value = t('预览已失效，请重新预览后确认。')
      void loadOptions()
    } else {
      errorText.value = batchError(error, t('批量处置失败，请重新预览'))
    }
  } finally {
    applying.value = false
  }
}

onMounted(loadOptions)
</script>

<style scoped>
.quality-batch-help {
  margin: 0 0 8px;
  color: #475569;
}

.quality-batch-notice {
  margin-bottom: 12px;
}

.quality-batch-samples {
  max-height: 130px;
  overflow-y: auto;
  margin: 0;
  padding-inline-start: 18px;
  overflow-wrap: anywhere;
}
</style>

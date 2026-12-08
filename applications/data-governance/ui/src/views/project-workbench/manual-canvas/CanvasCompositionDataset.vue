<template>
  <div class="composition-action" @mousedown.stop>
    <a-button size="small" :disabled="disabled" @click="openDialog">生成可复用数据集</a-button>
    <a-modal
      v-if="open"
      :open="open"
      title="生成可复用数据集"
      :confirm-loading="saving"
      :ok-button-props="{ disabled: !!planError || !name.trim() || !keys.length || !groupingValid }"
      :closable="!saving"
      :mask-closable="false"
      :keyboard="!saving"
      :ok-text="previewResult ? '生成数据集' : '预览结果'"
      cancel-text="取消"
      @ok="submit"
      @cancel="!saving && (open = false)"
    >
      <p>使用本地文件的完整持久行生成项目数据集快照。仅保存中间表的输出列和入线转换，画布中的对象属性映射保持原样。</p>
      <p v-if="planError" role="alert" class="composition-error">{{ planError }}</p>
      <a-form v-else layout="vertical" autocomplete="off">
        <a-form-item label="数据集名称" html-for="canvas-dataset-name" required>
          <a-input id="canvas-dataset-name" v-model:value="name" :maxlength="80" :disabled="saving" />
        </a-form-item>
        <a-form-item label="生成方式">
          <a-checkbox v-model:checked="grouped" :disabled="saving">按稳定键分组聚合</a-checkbox>
        </a-form-item>
        <a-form-item label="稳定键" html-for="canvas-dataset-key" required>
          <a-select
            id="canvas-dataset-key"
            v-model:value="keys"
            mode="multiple"
            :options="options"
            :disabled="saving"
            placeholder="选择一列或多列"
          />
          <small>所选字段组合必须在结果中非空且唯一。</small>
        </a-form-item>
        <template v-if="grouped">
          <div v-for="(measure, index) in measures" :key="measure.id" class="composition-measure">
            <a-input v-model:value="measure.name" :aria-label="`聚合输出名称 ${index + 1}`" placeholder="输出列名" :disabled="saving" />
            <a-select v-model:value="measure.operation" :aria-label="`聚合方式 ${index + 1}`" :options="operations" :disabled="saving" />
            <a-select v-model:value="measure.field" :aria-label="`聚合输入列 ${index + 1}`" :options="options"
              :disabled="saving" :placeholder="measure.operation === 'count' ? '留空统计所有行' : '选择数字列'" allow-clear />
            <a-button size="small" :disabled="saving || measures.length === 1" @click="measures.splice(index, 1)">移除</a-button>
          </div>
          <a-button size="small" :disabled="saving || measures.length >= 32" @click="addMeasure">添加聚合列</a-button>
        </template>
      </a-form>
      <section v-if="previewResult" aria-label="结果预览">
        <p>预计生成 {{ previewResult.row_count }} 行</p>
        <p v-for="(stats, index) in previewResult.join_stats" :key="index">
          第 {{ index + 1 }} 步匹配 {{ stats.matched_pairs }} 对，左侧未命中 {{ stats.unmatched_left }} 行，右侧未命中 {{ stats.unmatched_right }} 行，左侧多重命中 {{ stats.multi_match_left }} 行。
        </p>
        <details v-for="(samples, index) in previewResult.join_samples" :key="index">
          <summary>第 {{ index + 1 }} 步匹配样例</summary>
          <table>
            <thead><tr><th>结果</th><th>左侧原值</th><th>左侧比较键</th><th>右侧原值</th><th>右侧比较键</th></tr></thead>
            <tbody><tr v-for="(sample, row) in samples" :key="row">
              <td>{{ matchLabels[sample.status] }}</td>
              <td>{{ formatSample(sample.left_raw) }}</td><td>{{ formatSample(sample.left_key) }}</td>
              <td>{{ formatSample(sample.right_raw) }}</td><td>{{ formatSample(sample.right_key) }}</td>
            </tr></tbody>
          </table>
        </details>
      </section>
      <p v-if="failure" role="alert" class="composition-error">{{ failure }}</p>
    </a-modal>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import api from '@/api'
import { compositionBody } from './compositionDataset.js'

const props = defineProps({ plan: Object, tables: Array, projectId: [Number, String], disabled: Boolean })
const emit = defineEmits(['created'])
const open = ref(false)
const saving = ref(false)
const name = ref('')
const keys = ref([])
const failure = ref('')
const previewResult = ref(null)
const matchLabels = { matched: '匹配', multiple: '多重匹配', unmatched_left: '左侧未命中', unmatched_right: '右侧未命中' }
const formatSample = value => value == null ? '—' : JSON.stringify(value)
let previewBody = ''
const grouped = ref(false)
const measures = ref([])
watch([name, keys, grouped, measures, () => props.plan, () => props.tables], () => {
  previewResult.value = null
  previewBody = ''
}, { deep: true })
let nextMeasure = 0
const operations = [
  { value: 'count', label: '计数' }, { value: 'sum', label: '求和' }, { value: 'avg', label: '平均' },
  { value: 'min', label: '最小值' }, { value: 'max', label: '最大值' },
]
function addMeasure() {
  measures.value.push({ id: ++nextMeasure, name: '', operation: 'count', field: undefined })
}
const groupingValid = computed(() => {
  if (!grouped.value) return true
  const names = new Set(keys.value.map(key => key.toLowerCase()))
  return measures.value.every(measure => {
    const name = measure.name.trim().toLowerCase()
    if (!name || names.has(name) || (measure.operation !== 'count' && !measure.field)) return false
    names.add(name)
    return true
  })
})
const options = computed(() => (props.plan?.columns || []).map(column => ({ label: column.name, value: column.name })))
const planError = computed(() => {
  try {
    compositionBody(props.plan, props.tables, '预检', options.value.slice(0, 1).map(option => option.value))
    return ''
  } catch (error) {
    return options.value.length ? error.message : '请先配置中间表的输出列'
  }
})

function openDialog() {
  name.value = ''
  keys.value = []
  grouped.value = false
  measures.value = []
  addMeasure()
  failure.value = ''
  open.value = true
}

async function submit() {
  if (saving.value) return
  saving.value = true
  failure.value = ''
  try {
    const body = compositionBody(props.plan, props.tables, name.value, keys.value)
    if (grouped.value) body.grouping = {
      fields: [...keys.value],
      measures: measures.value.map(({ name, operation, field }) => ({ name: name.trim(), operation, ...(field ? { field } : {}) })),
    }
    const serialized = JSON.stringify(body)
    if (!previewResult.value || previewBody !== serialized) {
      const result = await api.dataAccess.previewCanvasCompositionDataset(props.projectId, body)
      previewResult.value = result?.data || result
      previewBody = serialized
      return
    }
    const result = await api.dataAccess.createCanvasCompositionDataset(props.projectId, body, previewResult.value.result_fingerprint)
    open.value = false
    emit('created', result)
  } catch (error) {
    failure.value = error.response?.data?.message || (typeof error.response?.data?.detail === 'string' && error.response.data.detail)
      || error.message || '生成数据集失败'
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.composition-action { padding: 4px 12px 8px; }
.composition-error { color: #b42318; }
</style>

<template>
  <a-modal
    :open="open"
    :title="$t('设置数据行过滤')"
    :width="760"
    :footer="null"
    destroy-on-close
    @cancel="close"
  >
    <div class="row-scope">
      <p class="row-scope__hint">
        {{ $t('配置后，这些行不会参与建模校验、字段画像与数据同步。过滤条件按「排除」理解：命中条件的行会被排除。') }}
      </p>

      <div v-if="loading" class="row-scope__loading">
        <a-spin />
      </div>

      <template v-else>
        <div class="row-scope__toolbar">
          <span class="row-scope__source">{{ datasourceName }}</span>
          <a-select
            v-model:value="activeTableName"
            size="small"
            class="row-scope__table-select"
            :options="tableOptions"
            @change="onTableChange"
          />
          <a-switch
            v-model:checked="enabled"
            size="small"
            :disabled="!conditions.length"
          />
          <span class="row-scope__switch-label">{{ enabled ? $t('已启用') : $t('未启用') }}</span>
        </div>

        <div v-if="softDeleteSuggestion" class="row-scope__preset">
          <a-button size="small" type="link" @click="applySoftDelete">
            {{ $t('一键排除软删除行') }}
          </a-button>
          <span class="row-scope__preset-note">
            {{ $t('检测到：') }}{{ (softDeleteSuggestion.columns || []).join('、') }}
          </span>
        </div>

        <div class="row-scope__mode">
          <span class="row-scope__mode-label">{{ $t('命中以下条件时') }}</span>
          <a-radio-group v-model:value="matchMode" size="small" button-style="solid">
            <a-radio-button value="any">{{ $t('满足任一条即排除') }}</a-radio-button>
            <a-radio-button value="all">{{ $t('满足全部才排除') }}</a-radio-button>
          </a-radio-group>
        </div>

        <div class="row-scope__rows">
          <div v-for="(condition, index) in conditions" :key="index" class="row-scope__row">
            <a-select
              v-model:value="condition.column"
              size="small"
              show-search
              class="row-scope__col"
              :options="columnOptions"
              :placeholder="$t('选择列')"
              @change="schedulePreview"
            />
            <a-select
              v-model:value="condition.op"
              size="small"
              class="row-scope__op"
              :options="operatorOptions"
              @change="schedulePreview"
            />
            <a-input
              v-if="needsValue(condition.op)"
              :value="displayValue(condition)"
              size="small"
              class="row-scope__value"
              :placeholder="valuePlaceholder(condition.op)"
              @update:value="text => onValueChange(condition, text)"
            />
            <span v-else class="row-scope__value row-scope__value--empty">-</span>
            <a-button size="small" type="text" danger @click="removeCondition(index)">
              {{ $t('删除') }}
            </a-button>
          </div>
          <a-button size="small" type="dashed" block :disabled="!activeTable" @click="addCondition">
            {{ $t('添加条件') }}
          </a-button>
        </div>

        <div v-if="preview" class="row-scope__preview">
          <template v-if="preview.exact">
            <span>{{ $t('过滤前') }} <b>{{ preview.before }}</b> {{ $t('行') }}</span>
            <span class="row-scope__arrow">→</span>
            <span>{{ $t('过滤后') }} <b>{{ preview.after }}</b> {{ $t('行') }}</span>
            <a-tag color="orange">{{ $t('排除') }} {{ preview.excluded }}</a-tag>
          </template>
          <span v-else class="row-scope__preview-note">{{ preview.note }}</span>
        </div>
        <div v-else-if="previewing" class="row-scope__preview">
          <a-spin size="small" />
          <span class="row-scope__preview-note">{{ $t('正在统计影响行数…') }}</span>
        </div>

        <div class="row-scope__footer">
          <a-button size="small" @click="close">{{ $t('取消') }}</a-button>
          <a-button size="small" type="primary" :loading="saving" @click="save">
            {{ $t('保存') }}
          </a-button>
        </div>
      </template>
    </div>
  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import api from '@/api'

const props = defineProps({
  open: { type: Boolean, default: false },
  projectId: { type: [Number, String], default: null },
  datasourceId: { type: [Number, String], default: null },
  datasourceName: { type: String, default: '' },
  tableName: { type: String, default: '' },
})

const emit = defineEmits(['update:open', 'saved'])

const loading = ref(false)
const saving = ref(false)
const previewing = ref(false)
const tables = ref([])
const activeTableName = ref('')
const enabled = ref(true)
const matchMode = ref('any')
const conditions = ref([])
const preview = ref(null)
let previewTimer = null

const operatorOptions = [
  { label: '等于', value: 'eq' },
  { label: '不等于', value: 'ne' },
  { label: '属于', value: 'in' },
  { label: '不属于', value: 'not_in' },
  { label: '包含', value: 'contains' },
  { label: '以…开头', value: 'starts_with' },
  { label: '大于', value: 'gt' },
  { label: '大于等于', value: 'gte' },
  { label: '小于', value: 'lt' },
  { label: '小于等于', value: 'lte' },
  { label: '区间', value: 'between' },
  { label: '为空', value: 'is_null' },
  { label: '不为空', value: 'not_null' },
]

const tableOptions = computed(() => tables.value.map(item => ({
  label: item.table_name,
  value: item.table_name,
})))

const activeTable = computed(() => tables.value.find(item => item.table_name === activeTableName.value) || null)

const columnOptions = computed(() => (activeTable.value?.columns || []).map(column => ({
  label: column.comment ? `${column.name}（${column.comment}）` : column.name,
  value: column.name,
})))

const softDeleteSuggestion = computed(() => activeTable.value?.soft_delete_suggestion || null)

function needsValue(op) {
  return !['is_null', 'not_null'].includes(op)
}

function valuePlaceholder(op) {
  if (op === 'in' || op === 'not_in') return '多个值用逗号分隔，如：1,2,3'
  if (op === 'between') return '下界,上界，如：2025-01-01,2025-12-31'
  return '值'
}

function displayValue(condition) {
  const value = condition.value
  if (Array.isArray(value)) return value.join(',')
  return value === null || value === undefined ? '' : String(value)
}

function onValueChange(condition, text) {
  if (condition.op === 'in' || condition.op === 'not_in') {
    condition.value = text.split(',').map(item => item.trim()).filter(Boolean)
  } else if (condition.op === 'between') {
    condition.value = text.split(',').map(item => item.trim())
  } else {
    condition.value = text
  }
  schedulePreview()
}

function addCondition() {
  conditions.value.push({ column: undefined, op: 'eq', value: '' })
}

function removeCondition(index) {
  conditions.value.splice(index, 1)
  preview.value = null
  if (!conditions.value.length) enabled.value = false
  else schedulePreview()
}

function applySoftDelete() {
  const suggestion = softDeleteSuggestion.value
  if (!suggestion) return
  conditions.value = (suggestion.exclusions || []).map(item => ({ ...item }))
  matchMode.value = suggestion.match_mode || 'any'
  enabled.value = true
  schedulePreview()
}

function onTableChange() {
  preview.value = null
  schedulePreview()
}

function tablePayload() {
  return conditions.value
    .filter(item => item.column)
    .map(item => ({ column: item.column, op: item.op, value: item.value }))
}

function schedulePreview() {
  preview.value = null
  clearTimeout(previewTimer)
  const exclusions = tablePayload()
  if (!exclusions.length || !activeTableName.value) return
  previewTimer = setTimeout(() => runPreview(exclusions), 400)
}

async function runPreview(exclusions) {
  previewing.value = true
  try {
    // 请求封装已在响应拦截器里解包（返回 payload 本身），不要再取 .data
    const response = await api.dataAccess.previewSourceRowScope(props.datasourceId, props.projectId, {
      table_name: activeTableName.value,
      match_mode: matchMode.value,
      exclusions,
    })
    preview.value = response || null
  } catch (error) {
    preview.value = null
  } finally {
    previewing.value = false
  }
}

async function load() {
  if (!props.datasourceId) return
  loading.value = true
  try {
    // 请求封装已在响应拦截器里解包（返回 payload 本身）
    const payload = await api.dataAccess.getSourceRowScope(props.datasourceId, props.projectId) || {}

    tables.value = Array.isArray(payload.tables) ? payload.tables : []
    const scope = payload.scope || {}
    enabled.value = Boolean(scope.enabled)
    matchMode.value = scope.match_mode || 'any'
    const preferred = props.tableName && tables.value.some(item => item.table_name === props.tableName)
      ? props.tableName
      : (tables.value[0]?.table_name || '')
    activeTableName.value = preferred
    const table = tables.value.find(item => item.table_name === preferred)
    const singleTable = tables.value.length === 1
    if (Array.isArray(scope.exclusions) && scope.exclusions.length) {
      conditions.value = scope.exclusions.map(item => ({ ...item }))
    } else if (table?.soft_delete_suggestion && singleTable) {
      conditions.value = (table.soft_delete_suggestion.exclusions || []).map(item => ({ ...item }))
      matchMode.value = table.soft_delete_suggestion.match_mode || 'any'
    } else {
      conditions.value = []
    }
    if (conditions.value.length) schedulePreview()
  } catch (error) {

    message.error(error?.message || '读取行范围配置失败')
  } finally {
    loading.value = false
  }
}

async function save() {
  const exclusions = tablePayload()
  if (!exclusions.length) {
    message.warning('请至少添加一条过滤条件')
    return
  }
  saving.value = true
  try {
    await api.dataAccess.saveSourceRowScope(props.datasourceId, props.projectId, {
      enabled: enabled.value,
      match_mode: matchMode.value,
      exclusions,
    })
    message.success('行过滤已保存，后续读取与校验将按此口径过滤')
    emit('saved')
    close()
  } catch (error) {
    message.error(error?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

function close() {
  emit('update:open', false)
}

watch(() => props.open, nextOpen => {
  if (nextOpen) {
    preview.value = null
    load()
  }
})
</script>

<style scoped>
.row-scope {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.row-scope__hint {
  margin: 0;
  padding: 10px 12px;
  border-radius: 8px;
  background: #f6f8fb;
  color: #5b6472;
  font-size: 12px;
  line-height: 1.6;
}
.row-scope__loading {
  display: flex;
  justify-content: center;
  padding: 24px 0;
}
.row-scope__toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.row-scope__source {
  font-weight: 600;
  color: #1f2733;
}
.row-scope__table-select {
  min-width: 200px;
}
.row-scope__switch-label {
  font-size: 12px;
  color: #8a94a6;
}
.row-scope__preset {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border-radius: 8px;
  background: #fff8e6;
}
.row-scope__preset-note {
  font-size: 12px;
  color: #a2761b;
}
.row-scope__mode {
  display: flex;
  align-items: center;
  gap: 8px;
}
.row-scope__mode-label {
  font-size: 12px;
  color: #5b6472;
}
.row-scope__rows {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.row-scope__row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.row-scope__col {
  width: 240px;
}
.row-scope__op {
  width: 130px;
}
.row-scope__value {
  flex: 1;
}
.row-scope__value--empty {
  color: #c3c9d4;
  font-size: 12px;
}
.row-scope__preview {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border-radius: 8px;
  background: #f2f7ff;
  font-size: 13px;
  color: #2b3a55;
}
.row-scope__arrow {
  color: #8a94a6;
}
.row-scope__preview-note {
  font-size: 12px;
  color: #7a8496;
}
.row-scope__footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 4px;
}
</style>

<template>
  <div class="trace-records">
    <a-table
      :columns="columns"
      :data-source="data.items || []"
      :loading="loading"
      :pagination="false"
      row-key="root_trace_id"
      size="small"
      :scroll="{ x: 1560 }"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'trace'">
          <button type="button" class="trace-link" :title="record.root_trace_id" @click="emit('open', record)">
            {{ record.root_trace_id }}
          </button>
          <small>{{ record.module || $t('AI 对话') }}</small>
        </template>
        <template v-else-if="column.key === 'project'">
          <strong>{{ record.project_name || $t('项目 \u007b0\u007d', [record.project_id]) }}</strong>
          <small>ID: {{ record.project_id }}</small>
        </template>
        <template v-else-if="column.key === 'status'">
          <span class="status-label" :class="`status-${record.status}`"><i />{{ statusLabel(record.status) }}</span>
        </template>
        <template v-else-if="column.key === 'observability'">
          <span class="observability-label" :class="`status-${record.observability_status}`">{{ observabilityLabel(record.observability_status) }}</span>
        </template>
        <template v-else-if="column.key === 'cost'">
          <span :class="{ 'cost-unavailable': record.cost_status !== 'configured' }">{{ formatCost(record) }}</span>
        </template>
        <template v-else-if="column.key === 'number'">{{ formatNumber(record[column.dataIndex]) }}</template>
        <template v-else-if="column.key === 'time'">{{ formatTime(record.started_at) }}</template>
        <template v-else-if="column.key === 'action'">
          <a-tooltip :title="$t('查看执行链')">
            <button type="button" class="view-button" :aria-label="$t('查看执行链')" @click="emit('open', record)"><EyeOutlined /></button>
          </a-tooltip>
        </template>
      </template>
    </a-table>
    <footer v-if="data.total">
      <span>{{ $t('共 \u007b0\u007d 条', [formatNumber(data.total)]) }}</span>
      <a-pagination
        :current="data.page || 1"
        :page-size="data.page_size || 20"
        :show-size-changer="false"
        :total="data.total || 0"
        size="small"
        @change="page => emit('page-change', page)"
      />
    </footer>
  </div>
</template>

<script setup>
import { EyeOutlined } from '@ant-design/icons-vue'
import { formatAppDateTime } from '@/utils/time.js'
import { t } from '@/i18n'

defineProps({
  data: { type: Object, default: () => ({ items: [], total: 0, page: 1, page_size: 20 }) },
  loading: { type: Boolean, default: false },
})
const emit = defineEmits(['open', 'page-change'])
const columns = [
  { title: 'Trace', key: 'trace', width: 240, fixed: 'left' },
  { title: t('项目'), key: 'project', width: 170 },
  { title: t('状态'), key: 'status', width: 90 },
  { title: t('观测'), key: 'observability', width: 100 },
  { title: t('调用数'), dataIndex: 'calls', key: 'number', width: 90, align: 'right' },
  { title: t('输入 Token'), dataIndex: 'input_tokens', key: 'number', width: 110, align: 'right' },
  { title: t('输出 Token'), dataIndex: 'output_tokens', key: 'number', width: 110, align: 'right' },
  { title: t('缓存读取'), dataIndex: 'cache_read_tokens', key: 'number', width: 110, align: 'right' },
  { title: t('缓存写入'), dataIndex: 'cache_write_tokens', key: 'number', width: 110, align: 'right' },
  { title: t('推理 Token'), dataIndex: 'reasoning_tokens', key: 'number', width: 110, align: 'right' },
  { title: t('计费 Token'), dataIndex: 'billable_total_tokens', key: 'number', width: 110, align: 'right' },
  { title: t('费用'), key: 'cost', width: 110, align: 'right' },
  { title: t('开始时间'), key: 'time', width: 150 },
  { title: '', key: 'action', width: 48, fixed: 'right' },
]

function statusLabel(value) {
  return {
    succeeded: t('已完成'), completed: t('已完成'), running: t('执行中'), failed: t('失败'),
    cancelled: t('已取消'), timed_out: t('已超时'), timeout: t('已超时'), interrupted: t('已中断'), ended: t('已结束'),
  }[String(value || '').toLowerCase()] || t('等待中')
}
function observabilityLabel(value) { return { available: t('完整'), degraded: t('降级'), disabled: t('未启用'), pending: t('等待中') }[value] || value || t('等待中') }
function formatNumber(value) { return Number(value || 0).toLocaleString() }
function formatCost(record) {
  if (record?.cost_status !== 'configured') return t('未配置')
  return `$${Number(record?.total_cost || 0).toFixed(6)}`
}
function formatTime(value) {
  return value ? formatAppDateTime(value) : '-'
}
</script>

<style scoped>
.trace-records { min-width: 0; padding: 16px 20px 22px; }
.trace-records :deep(.ant-table) { font-size: 10px; }
.trace-records :deep(.ant-table-thead > tr > th) { padding: 8px 9px; background: #f8fafc; color: #667085; font-size: 10px; }
.trace-records :deep(.ant-table-tbody > tr > td) { padding: 9px; }
.trace-link { max-width: 210px; display: block; overflow: hidden; padding: 0; border: 0; background: transparent; color: #175cd3; cursor: pointer; font: 10px ui-monospace, SFMono-Regular, Menlo, monospace; text-overflow: ellipsis; white-space: nowrap; }
.trace-records td strong, .trace-records td small { display: block; }
.trace-records td strong { color: #344054; font-size: 10px; }
.trace-records td small { margin-top: 2px; color: #98a2b3; font-size: 9px; }
.status-label { display: inline-flex; align-items: center; gap: 5px; color: #667085; }
.status-label i { width: 6px; height: 6px; border-radius: 50%; background: #98a2b3; }
.status-label.status-succeeded i { background: #12b76a; }
.status-label.status-running i { background: #f79009; }
.status-label.status-failed i, .status-label.status-timed_out i, .status-label.status-timeout i, .status-label.status-interrupted i { background: #f04438; }
.observability-label { padding: 2px 6px; border-radius: 4px; background: #f2f4f7; color: #667085; font-size: 9px; }
.observability-label.status-available { background: #ecfdf3; color: #027a48; }
.observability-label.status-degraded { background: #fff4e8; color: #b54708; }
.view-button { width: 28px; height: 28px; display: grid; place-items: center; border: 0; border-radius: 4px; background: transparent; color: #667085; cursor: pointer; }
.view-button:hover { background: #eef4ff; color: #175cd3; }
.cost-unavailable { color: #98a2b3; }
.trace-records footer { display: flex; align-items: center; justify-content: space-between; padding-top: 14px; color: #98a2b3; font-size: 10px; }
</style>






<template>
  <div class="usage-analysis">
    <section class="composition-section">
      <header><strong>{{ $t('调用构成') }}</strong><span>{{ $t('按调用类型和 Agent 角色') }}</span></header>
      <div class="composition-grid">
        <div>
          <h3>{{ $t('调用类型') }}</h3>
          <div v-for="item in callKindItems" :key="item.key" class="bar-row">
            <span>{{ callKindLabel(item.key) }}</span>
            <div><i :style="{ width: barWidth(item.billable_total_tokens, maxCallKindTokens) }" /></div>
            <strong>{{ formatNumber(item.billable_total_tokens) }}</strong>
          </div>
          <a-empty v-if="!callKindItems.length" class="compact-empty" :description="$t('暂无调用类型数据')" />
        </div>
        <div>
          <h3>{{ $t('Agent 角色') }}</h3>
          <div v-for="item in agentRoleItems" :key="item.key" class="bar-row agent">
            <span>{{ agentRoleLabel(item.key) }}</span>
            <div><i :style="{ width: barWidth(item.billable_total_tokens, maxAgentTokens) }" /></div>
            <strong>{{ formatNumber(item.billable_total_tokens) }}</strong>
          </div>
          <a-empty v-if="!agentRoleItems.length" class="compact-empty" :description="$t('暂无 Agent 数据')" />
        </div>
      </div>
    </section>

    <a-tabs v-model:active-key="activeTable" class="usage-tables" size="small">
      <a-tab-pane key="projects" :tab="$t('项目')">
        <a-table :columns="projectColumns" :data-source="projects.items || []" :pagination="false" :scroll="{ x: 1260 }" row-key="project_id" size="small">
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'project'">
              <strong class="table-primary">{{ record.project_name || $t('项目 \u007b0\u007d', [record.project_id]) }}</strong>
              <small class="table-secondary">ID: {{ record.project_id }}</small>
            </template>
            <template v-else-if="column.key === 'number'">{{ formatNumber(record[column.dataIndex]) }}</template>
            <template v-else-if="column.key === 'speed'">
              <span :class="{ 'reading-unavailable': !record.output_tokens_per_second }">
                {{ formatSpeed(record.output_tokens_per_second) }}
              </span>
            </template>
            <template v-else-if="column.key === 'cost'">
              <span :class="{ 'cost-unavailable': record.cost_status !== 'configured' }">{{ formatCost(record) }}</span>
            </template>
          </template>
        </a-table>
      </a-tab-pane>
      <a-tab-pane key="models" :tab="$t('模型')">
        <!-- row-key 必须能区分"同名模型、不同连接"：`provider` 是 litellm 的 provider 名，
             两条同名模型挂在两套网关时它是一样的，只有 `model_config_id` 分得开。 -->
        <a-table :columns="modelColumns" :data-source="models.items || []" :pagination="false" :scroll="{ x: 1440 }" :row-key="record => `${record.provider}:${record.model_name}:${record.model_config_id ?? 'legacy'}`" size="small">
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'model'">
              <strong class="table-primary">{{ record.model_name }}</strong>
              <small class="table-secondary">{{ record.provider || $t('Provider 未记录') }}</small>
            </template>
            <template v-else-if="column.key === 'connection'">
              <span :class="{ 'reading-unavailable': !connectionInfo(record).hasValue }" :title="connectionInfo(record).title">{{ connectionInfo(record).text }}</span>
            </template>
            <template v-else-if="column.key === 'number'">{{ formatNumber(record[column.dataIndex]) }}</template>
            <template v-else-if="column.key === 'speed'">
              <span :class="{ 'reading-unavailable': !record.output_tokens_per_second }">
                {{ formatSpeed(record.output_tokens_per_second) }}
              </span>
            </template>
            <template v-else-if="column.key === 'ttft'">
              <span :class="{ 'reading-unavailable': record.average_ttft_ms === null || record.average_ttft_ms === undefined }">
                {{ formatTtft(record.average_ttft_ms) }}
              </span>
            </template>
            <template v-else-if="column.key === 'cost'">
              <span :class="{ 'cost-unavailable': record.cost_status !== 'configured' }">{{ formatCost(record) }}</span>
            </template>
          </template>
        </a-table>
      </a-tab-pane>
    </a-tabs>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { formatTokensPerSecond, formatWaitDuration } from '@/utils/aiUsageStatsFormat.js'
import { t } from '@/i18n'

const props = defineProps({
  breakdown: { type: Object, default: () => ({ by_call_kind: [], by_agent_role: [] }) },
  projects: { type: Object, default: () => ({ items: [] }) },
  models: { type: Object, default: () => ({ items: [] }) },
})

const activeTable = ref('projects')
const callKindItems = computed(() => (props.breakdown.by_call_kind || []).filter(item => item.key !== 'offline_evaluation'))
const agentRoleItems = computed(() => (props.breakdown.by_agent_role || []).filter(item => item.key !== 'evaluation'))
const maxCallKindTokens = computed(() => Math.max(...callKindItems.value.map(item => Number(item.billable_total_tokens || 0)), 1))
const maxAgentTokens = computed(() => Math.max(...agentRoleItems.value.map(item => Number(item.billable_total_tokens || 0)), 1))
const projectColumns = [
  { title: t('项目'), key: 'project', width: 280 },
  { title: 'Trace', dataIndex: 'traces', key: 'number', align: 'right' },
  { title: t('调用数'), dataIndex: 'calls', key: 'number', align: 'right' },
  { title: t('输入 Token'), dataIndex: 'input_tokens', key: 'number', align: 'right' },
  { title: t('输出 Token'), dataIndex: 'output_tokens', key: 'number', align: 'right' },
  { title: t('输出速度'), key: 'speed', align: 'right', width: 104 },
  { title: t('缓存读取'), dataIndex: 'cache_read_tokens', key: 'number', align: 'right' },
  { title: t('缓存写入'), dataIndex: 'cache_write_tokens', key: 'number', align: 'right' },
  { title: t('推理 Token'), dataIndex: 'reasoning_tokens', key: 'number', align: 'right' },
  { title: t('计费 Token'), dataIndex: 'billable_total_tokens', key: 'number', align: 'right' },
  { title: t('费用'), key: 'cost', align: 'right', width: 110 },
]
const modelColumns = [
  { title: t('模型'), key: 'model', width: 260 },
  // 连接（端点 + 密钥）：同名模型挂不同网关时，用户要靠它分清哪套更快/更贵。
  { title: t('连接'), key: 'connection', width: 180 },
  { title: 'Trace', dataIndex: 'traces', key: 'number', align: 'right' },
  { title: t('调用数'), dataIndex: 'calls', key: 'number', align: 'right' },
  { title: t('输入 Token'), dataIndex: 'input_tokens', key: 'number', align: 'right' },
  { title: t('输出 Token'), dataIndex: 'output_tokens', key: 'number', align: 'right' },
  { title: t('输出速度'), key: 'speed', align: 'right', width: 104 },
  { title: t('平均首 Token'), key: 'ttft', align: 'right', width: 110 },
  { title: t('缓存读取'), dataIndex: 'cache_read_tokens', key: 'number', align: 'right' },
  { title: t('缓存写入'), dataIndex: 'cache_write_tokens', key: 'number', align: 'right' },
  { title: t('推理 Token'), dataIndex: 'reasoning_tokens', key: 'number', align: 'right' },
  { title: t('计费 Token'), dataIndex: 'billable_total_tokens', key: 'number', align: 'right' },
  { title: t('费用'), key: 'cost', align: 'right', width: 110 },
]

function barWidth(value, maxValue) { return `${Math.max(3, Number(value || 0) / Number(maxValue || 1) * 100)}%` }
function formatNumber(value) { return value === null || value === undefined ? '-' : Number(value).toLocaleString() }
/** 输出速度（tok/s，解码口径）：没样本显示 `--`，不伪造成 0。 */
function formatSpeed(value) { return formatTokensPerSecond(value) }
function formatTtft(value) { return formatWaitDuration(value) }
function formatCost(record) {
  if (record?.cost_status !== 'configured') return t('未配置')
  return `$${Number(record?.total_cost || 0).toFixed(6)}`
}
/**
 * 连接列读数：`连接名 · 主机名`（后端只给主机名，不含完整 URL 与凭据）。
 * - 档案没有连接（拆表前的老数据）→ 仍然有它自己的 `base_url` 主机名；
 * - 整条都没有档案（`model_config_id` 为空的历史调用）→ 明确标「未记录档案」，
 *   不能只显示一个破折号让人以为"没配置好"。
 */
function connectionInfo(record) {
  if (record?.model_config_id === null || record?.model_config_id === undefined) {
    return { text: t('未记录档案'), title: t('未记录档案'), hasValue: false }
  }
  const parts = [record?.connection_name, record?.endpoint_host].filter(Boolean)
  return {
    text: parts.length ? parts.join(' · ') : '—',
    // 悬停给档案 id：同一连接上可能挂多条同名档案，靠它才能对上"大模型配置"里那一行。
    title: t('档案 #{0}', [record.model_config_id]),
    hasValue: parts.length > 0,
  }
}
function callKindLabel(value) {
  return {
    production: t('生产对话'), quality_review: t('质检审查'), lightweight: t('轻量调用'),
    chat: t('历史对话'), harness: 'Harness',
  }[value] || value || t('未分类')
}
function agentRoleLabel(value) {
  return { primary: t('主 Agent'), quality: t('质检 Agent'), lightweight: t('轻量任务') }[value] || value || t('未分类')
}
</script>

<style scoped>
.usage-analysis { min-width: 0; }
.composition-section { padding: 18px 20px; border-bottom: 1px solid #e6eaf0; }
.composition-section > header { display: flex; align-items: baseline; gap: 9px; margin-bottom: 14px; }
.composition-section header strong { color: #1d2939; font-size: 13px; }
.composition-section header span { color: #98a2b3; font-size: 10px; }
.composition-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 24px; }
.composition-grid h3 { margin: 0 0 10px; color: #667085; font-size: 10px; font-weight: 600; }
.bar-row { min-height: 32px; display: grid; grid-template-columns: 100px minmax(0, 1fr) 76px; align-items: center; gap: 10px; }
.bar-row > span { overflow: hidden; color: #475467; font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.bar-row > div { height: 6px; overflow: hidden; border-radius: 3px; background: #f2f4f7; }
.bar-row i { height: 100%; display: block; border-radius: 3px; background: #175cd3; }
.bar-row.agent i { background: #027a48; }
.bar-row strong { color: #667085; font-size: 9px; font-weight: 500; text-align: right; font-variant-numeric: tabular-nums; }
.usage-tables { padding: 0 20px 24px; }
.usage-tables :deep(.ant-tabs-nav) { margin-bottom: 10px; }
.usage-tables :deep(.ant-tabs-tab) { font-size: 11px; }
.usage-tables :deep(.ant-table) { font-size: 10px; }
.usage-tables :deep(.ant-table-thead > tr > th) { padding: 8px 10px; background: #f8fafc; color: #667085; font-size: 10px; }
.usage-tables :deep(.ant-table-tbody > tr > td) { padding: 9px 10px; }
.table-primary, .table-secondary { display: block; }
.table-primary { color: #344054; font-size: 10px; }
.table-secondary { margin-top: 2px; color: #98a2b3; font-size: 9px; }
.cost-unavailable { color: #98a2b3; }
.reading-unavailable { color: #98a2b3; }
.compact-empty :deep(.ant-empty-image) { display: none; }
</style>

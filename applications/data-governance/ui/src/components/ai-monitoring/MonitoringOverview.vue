<template>
  <div class="monitoring-overview">
    <section class="metric-strip">
      <div v-for="metric in metrics" :key="metric.key" class="metric-item">
        <span>{{ metric.label }}</span>
        <strong>{{ metric.value }}</strong>
        <small>{{ metric.note }}</small>
      </div>
    </section>
    <section class="trend-section">
      <header>
        <div>
          <strong>{{ $t('用量趋势') }}</strong>
          <span>{{ $t('生产调用，不含离线评估') }}</span>
          <em v-if="granularityLabel">{{ granularityLabel }}</em>
        </div>
      </header>
      <MonitoringTrendChart :items="trend?.items || []" :granularity="granularity" />
    </section>
    <section class="speed-section">
      <header>
        <div class="speed-title">
          <strong>{{ $t('Token 输出速度趋势') }}</strong>
          <span>{{ $t('解码速度：输出 token ÷（调用耗时 − 首 Token 等待），按解码耗时加权') }}</span>
          <em v-if="granularityLabel">{{ granularityLabel }}</em>
        </div>
        <div class="speed-headline">
          <span>{{ $t('区间平均') }}<b>{{ formatSpeed(summary?.speed?.output_tokens_per_second) }}</b>tok/s</span>
          <span>{{ $t('平均首 Token') }}<b>{{ formatDuration(summary?.speed?.average_ttft_ms) }}</b></span>
          <span>{{ $t('有效采样') }}<b>{{ formatNumber(summary?.speed?.measured_calls) }}</b>{{ $t('次调用') }}</span>
        </div>
      </header>
      <MonitoringSpeedChart :items="trend?.items || []" :granularity="granularity" />
    </section>
    <section class="token-section">
      <header><strong>{{ $t('Token 构成') }}</strong><span :class="`cost-${costStatus}`">{{ costLabel }}</span></header>
      <dl>
        <div><dt>{{ $t('输入') }}</dt><dd>{{ formatNumber(summary?.tokens?.input) }}</dd></div>
        <div><dt>{{ $t('输出') }}</dt><dd>{{ formatNumber(summary?.tokens?.output) }}</dd></div>
        <div><dt>{{ $t('缓存读取') }}</dt><dd>{{ formatNumber(summary?.tokens?.cache_read) }}</dd></div>
        <div><dt>{{ $t('缓存写入') }}</dt><dd>{{ formatNumber(summary?.tokens?.cache_write) }}</dd></div>
        <div><dt>{{ $t('推理') }}</dt><dd>{{ formatNumber(summary?.tokens?.reasoning) }}</dd></div>
        <div><dt>{{ $t('计费') }}</dt><dd>{{ formatNumber(summary?.tokens?.billable_total) }}</dd></div>
      </dl>
    </section>
    <section class="health-section">
      <header><strong>{{ $t('观测健康') }}</strong><span :class="`status-${health?.status}`">{{ healthLabel }}</span></header>
      <dl>
        <div><dt>Trace</dt><dd>{{ formatNumber(health?.traces?.total) }}</dd></div>
        <div><dt>{{ $t('完整观测') }}</dt><dd>{{ formatNumber(health?.traces?.available) }}</dd></div>
        <div><dt>{{ $t('降级重建') }}</dt><dd>{{ formatNumber(health?.traces?.degraded) }}</dd></div>
        <div><dt>{{ $t('缺少 Span') }}</dt><dd>{{ formatNumber(health?.traces?.without_spans) }}</dd></div>
        <div><dt>{{ $t('Token 不可用') }}</dt><dd>{{ formatNumber(health?.usage?.measurement_unavailable) }}</dd></div>
      </dl>
    </section>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import MonitoringTrendChart from './MonitoringTrendChart.vue'
import MonitoringSpeedChart from './MonitoringSpeedChart.vue'
import { bucketSizeLabel, granularityForBucketSeconds } from '@/utils/monitoringTrend.js'
import { formatTokensPerSecond } from '@/utils/aiUsageStatsFormat.js'
import { t } from '@/i18n'

const props = defineProps({
  summary: { type: Object, default: () => ({}) },
  trend: { type: Object, default: () => ({ items: [] }) },
  health: { type: Object, default: () => ({}) },
  /** 当前时间窗口文案（如"近 30 分钟"），由页面传入。 */
  windowLabel: { type: String, default: '' },
  /** 桶宽（秒）：后端按窗口给，1/5/15 分钟 / 小时 / 天。 */
  bucketSeconds: { type: Number, default: 0 },
})

// 桶宽是标签的唯一依据（1/5/15 分钟都叫 minute）；后端没给就退回它返回的粒度名。
const granularity = computed(() => (
  props.bucketSeconds > 0
    ? granularityForBucketSeconds(props.bucketSeconds)
    : String(props.trend?.granularity || 'day')
))
const granularityLabel = computed(() => {
  const size = bucketSizeLabel(props.bucketSeconds)
  if (!size) return props.windowLabel
  return props.windowLabel ? `${props.windowLabel} · ${size}` : size
})

const metrics = computed(() => [
  { key: 'tokens', label: 'Token', value: formatNumber(props.summary?.tokens?.billable_total), note: t('生产计费口径') },
  { key: 'calls', label: t('调用数'), value: formatNumber(props.summary?.calls?.total), note: t('全部 {0}', [formatNumber(props.summary?.all_calls)]) },
  { key: 'success', label: t('成功率'), value: formatRate(props.summary?.calls?.success_rate), note: t('{0} 次失败', [formatNumber(props.summary?.calls?.failed)]) },
  { key: 'latency', label: t('平均耗时'), value: formatDuration(props.summary?.calls?.average_duration_ms), note: t('模型调用') },
  { key: 'speed', label: t('输出速度'), value: formatSpeed(props.summary?.speed?.output_tokens_per_second), note: t('tok/s · 解码口径') },
  { key: 'gaps', label: t('观测缺口'), value: formatNumber(props.summary?.traces?.observability_gaps), note: t('{0} 个 Trace', [formatNumber(props.summary?.traces?.total)]) },
])
const healthLabel = computed(() => props.health?.status === 'healthy' ? t('健康') : t('存在缺口'))
const costStatus = computed(() => props.summary?.costs?.status || (props.summary?.costs?.available ? 'configured' : 'not_configured'))
const costLabel = computed(() => {
  if (costStatus.value === 'not_configured') return t('费用：未配置')
  if (costStatus.value === 'partially_configured') return t('费用：部分配置')
  return t('费用：${0}', [Number(props.summary?.costs?.total || 0).toFixed(6)])
})

function formatNumber(value) { return value === null || value === undefined ? '-' : Number(value).toLocaleString() }
function formatRate(value) { return value === null || value === undefined ? '-' : `${Number(value).toFixed(1)}%` }
function formatSpeed(value) { return formatTokensPerSecond(value) }
function formatDuration(value) {
  const number = Number(value || 0)
  if (!number) return '-'
  return number >= 1000 ? `${(number / 1000).toFixed(1)} s` : `${Math.round(number)} ms`
}
</script>

<style scoped>
/* 右栏标签只有 ~700px：一律用 auto-fit 网格 + 可换行，别再写死 6/5 列。 */
.monitoring-overview { min-width: 0; }
.metric-strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(132px, 1fr)); border-bottom: 1px solid #e6eaf0; }
.metric-item { min-width: 0; display: grid; gap: 3px; padding: 14px 14px; border-right: 1px solid #eaecf0; border-bottom: 1px solid #eaecf0; }
.metric-item span { color: #667085; font-size: 11px; }
.metric-item strong { color: #1d2939; font-size: 21px; line-height: 1.2; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.metric-item small { color: #98a2b3; font-size: 9px; }
.trend-section, .speed-section, .token-section, .health-section { padding: 14px 16px; border-bottom: 1px solid #e6eaf0; }
.trend-section > header, .health-section > header { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 8px; }
.speed-section > header { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 6px; }
.speed-title { min-width: 0; display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.speed-section .speed-title strong { flex: 0 0 auto; color: #1d2939; font-size: 13px; }
.speed-section .speed-title span { min-width: 0; color: #98a2b3; font-size: 10px; }
.speed-headline { flex: 0 1 auto; display: flex; align-items: center; flex-wrap: wrap; gap: 6px 14px; }
.speed-headline span { display: inline-flex; align-items: baseline; gap: 4px; color: #98a2b3; font-size: 10px; }
.speed-headline b { color: #344054; font-size: 12px; font-variant-numeric: tabular-nums; }
.token-section > header { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 8px; }
.trend-section header > div { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.trend-section header strong, .token-section header strong, .health-section header strong { color: #1d2939; font-size: 13px; }
.trend-section header span { color: #98a2b3; font-size: 10px; }
/* 粒度标签：窗口 + 桶宽（近 30 分钟 · 每 1 分钟）。 */
.trend-section header em, .speed-title em { padding: 1px 6px; border-radius: 4px; background: #f2f4f7; color: #475467; font-size: 9px; font-style: normal; }
.token-section header span { color: #027a48; font-size: 10px; }
.token-section header span.cost-not_configured { color: #b54708; }
.token-section header span.cost-partially_configured { color: #b54708; }
.health-section header span { padding: 2px 7px; border-radius: 4px; background: #fff4e8; color: #b54708; font-size: 9px; }
.health-section header span.status-healthy { background: #ecfdf3; color: #027a48; }
.token-section dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(104px, 1fr)); margin: 0; border-top: 1px solid #eaecf0; }
.token-section dl div { display: grid; gap: 4px; padding: 9px 11px; border-right: 1px solid #eaecf0; border-bottom: 1px solid #eaecf0; }
.token-section dt { color: #667085; font-size: 10px; }
.token-section dd { margin: 0; color: #344054; font-size: 12px; font-weight: 600; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.health-section dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(128px, 1fr)); margin: 0; border-top: 1px solid #eaecf0; }
.health-section dl div { display: flex; justify-content: space-between; gap: 10px; padding: 10px 11px; border-right: 1px solid #eaecf0; border-bottom: 1px solid #eaecf0; }
.health-section dt { color: #667085; font-size: 10px; }
.health-section dd { margin: 0; color: #344054; font-size: 11px; font-weight: 600; }
</style>

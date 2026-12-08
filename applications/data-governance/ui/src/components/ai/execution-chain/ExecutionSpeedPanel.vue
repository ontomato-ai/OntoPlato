<!--
  AI 执行链弹框里的「Token 输出速度」面板。

  两个视角（用户 2026-10-08 需求：要看到某段时期内 token 输出速度的变化与趋势）：

  - **按轮次**：整段会话每一轮的解码速度（数据来自执行链索引接口 `speed`，不用逐轮点开）；
  - **按调用**：当前这一轮里每次模型调用的解码速度（数据来自执行链 `token_usage`）。

  口径与对话框底部统计条、监测中心完全同源（解码速度 = 输出 token ÷（耗时 − 首 token 等待），
  按解码耗时加权，聚合走 `utils/executionSpeed.js`，不在这里另算）。

  图表同样走 ECharts（`components/common/EChart.vue`）：悬停 tooltip 带轮次/模型/首 token，
  切换「按轮次 / 按调用」时有补间动画。
-->
<template>
  <section class="speed-panel">
    <header class="speed-panel-head">
      <div class="speed-panel-title">
        <strong>{{ $t('Token 输出速度') }}</strong>
        <span>{{ $t('解码口径：输出 token ÷（调用耗时 − 首 token 等待），按解码耗时加权') }}</span>
      </div>
      <div class="speed-panel-stats">
        <span class="speed-stat">
          <em>{{ $t('本轮速度') }}</em>
          <b>{{ formatSpeed(currentSpeed?.output_tokens_per_second) }}</b>
          <i>tok/s</i>
        </span>
        <span class="speed-stat">
          <em>{{ $t('本轮首 token') }}</em>
          <b>{{ formatTtft(currentSpeed?.first_ttft_ms) }}</b>
        </span>
        <span class="speed-stat">
          <em>{{ mode === 'turn' ? $t('会话加权速度') : $t('本轮调用') }}</em>
          <b>{{ mode === 'turn' ? formatSpeed(turnAggregate.output_tokens_per_second) : formatNumber(currentSpeed?.call_count) }}</b>
          <i v-if="mode === 'turn'">tok/s</i>
          <i v-else>{{ $t('次') }}</i>
        </span>
        <span class="speed-stat">
          <em>{{ $t('本轮输出') }}</em>
          <b>{{ formatTokens(currentSpeed?.output_tokens) }}</b>
          <i>Token</i>
        </span>
        <span v-if="activeAggregate.fastest" class="speed-stat">
          <em>{{ $t('峰值') }}</em>
          <b>{{ formatSpeed(activeAggregate.fastest) }}</b>
          <i>tok/s</i>
        </span>
      </div>
      <a-segmented v-model:value="mode" :options="modeOptions" size="small" />
    </header>
    <div ref="container" class="speed-panel-chart">
      <div v-if="!activePoints.length" class="speed-panel-empty">
        <span>{{ activeEmptyText }}</span>
      </div>
      <EChart
        v-else
        :option="option"
        :height="150"
        :aria-label="$t('Token 输出速度趋势')"
      />
    </div>
  </section>
</template>

<script setup>
import { computed, ref } from 'vue'
import EChart from '@/components/common/EChart.vue'
import { formatCompactTokens, formatTokensPerSecond, formatWaitDuration } from '@/utils/aiUsageStatsFormat.js'
import {
  aggregateSpeedPoints,
  resolveCallSpeedPoints,
  resolveTurnSpeedPoints,
} from '@/utils/executionSpeed.js'
import { t } from '@/i18n'

const props = defineProps({
  /** 执行链轮次（带 `speed`），用于「按轮次」画整段会话的速度趋势。 */
  turns: { type: Array, default: () => [] },
  /** 当前轮次的 `token_usage`，用于「按调用」画本轮每次调用的速度。 */
  calls: { type: Array, default: () => [] },
  /** 当前轮次的速度汇总（执行链响应的 `speed`，权威读数）。 */
  currentSpeed: { type: Object, default: null },
})

const mode = ref('turn')
const modeOptions = computed(() => [
  { value: 'turn', label: t('按轮次') },
  { value: 'call', label: t('按调用') },
])
const turnPoints = computed(() => resolveTurnSpeedPoints(props.turns))
const callPoints = computed(() => resolveCallSpeedPoints(props.calls))
const activePoints = computed(() => (mode.value === 'turn' ? turnPoints.value : callPoints.value))
const turnAggregate = computed(() => aggregateSpeedPoints(turnPoints.value))
const activeAggregate = computed(() => (mode.value === 'turn'
  ? turnAggregate.value
  : aggregateSpeedPoints(callPoints.value)))
const activeEmptyText = computed(() => (mode.value === 'turn'
  ? t('这段会话还没有可计算的输出速度样本')
  : t('本轮没有可计算的输出速度样本')))

const container = ref(null)

const option = computed(() => {
  const data = activePoints.value
  const hasTtft = data.some(point => Number.isFinite(point.ttft))
  const speedLabel = t('输出速度 tok/s')
  const ttftLabel = t('首 token 延迟')
  return {
    animation: true,
    animationDuration: 500,
    animationEasing: 'cubicOut',
    color: ['#175cd3', '#b54708'],
    grid: { top: 24, right: hasTtft ? 44 : 18, bottom: 24, left: 40, containLabel: false },
    tooltip: {
      trigger: 'axis',
      className: 'dsh-chart-tooltip',
      axisPointer: { type: 'line', lineStyle: { color: '#cbd5e1', width: 1, type: 'dashed' } },
      backgroundColor: 'rgba(255, 255, 255, 0.98)',
      borderColor: '#e6eaf0',
      borderWidth: 1,
      padding: [8, 10],
      textStyle: { color: '#344054', fontSize: 12 },
      extraCssText: 'border-radius: 8px; box-shadow: 0 8px 20px rgb(16 24 40 / 12%);',
      formatter: params => {
        const index = params?.[0]?.dataIndex ?? 0
        const point = data[index] || {}
        const lines = [
          `<div style="margin-bottom:4px;color:#667085">${pointLabel(point)}</div>`,
          `<div>${speedLabel}：<b>${formatTokensPerSecond(point.speed)}</b></div>`,
        ]
        if (Number.isFinite(point.ttft)) {
          lines.push(`<div>${ttftLabel}：<b>${formatWaitDuration(point.ttft)}</b></div>`)
        }
        lines.push(t('<div style="color:#667085">{0}</div>', [t('输出 {0} Token', [point.outputTokens])]))
        return lines.join('')
      },
    },
    legend: {
      top: 0,
      left: 0,
      itemWidth: 8,
      itemHeight: 8,
      icon: 'circle',
      textStyle: { color: '#98a2b3', fontSize: 9 },
      data: hasTtft ? [speedLabel, ttftLabel] : [speedLabel],
    },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: data.map(point => point.label),
      axisLine: { lineStyle: { color: '#d0d5dd' } },
      axisTick: { show: false },
      axisLabel: { color: '#98a2b3', fontSize: 9, hideOverlap: true },
    },
    yAxis: [
      {
        type: 'value',
        name: 'tok/s',
        nameTextStyle: { color: '#98a2b3', fontSize: 9, align: 'right' },
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: '#eaecf0', type: 'dashed' } },
        axisLabel: { color: '#98a2b3', fontSize: 9 },
      },
      {
        type: 'value',
        show: hasTtft,
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { show: false },
        axisLabel: {
          color: '#98a2b3',
          fontSize: 9,
          formatter: value => (Number(value) >= 1000
            ? `${Math.round(Number(value) / 1000)}s`
            : `${Math.round(Number(value))}`),
        },
      },
    ],
    series: [
      {
        name: speedLabel,
        type: 'line',
        smooth: true,
        showSymbol: true,
        symbol: 'circle',
        symbolSize: 8,
        lineStyle: { width: 2 },
        emphasis: { focus: 'series', scale: 1.5 },
        areaStyle: {
          opacity: 0.9,
          color: {
            type: 'linear',
            x: 0, y: 0, x2: 0, y2: 1,
            colorStops: [
              { offset: 0, color: 'rgba(23, 92, 211, 0.20)' },
              { offset: 1, color: 'rgba(23, 92, 211, 0.02)' },
            ],
          },
        },
        // 只有两个及以上点时标峰值，单点时标注只会挡住那颗点。
        ...(data.length > 1 ? {
          markPoint: {
            symbol: 'pin',
            symbolSize: 24,
            itemStyle: { color: '#175cd3' },
            label: { color: '#fff', fontSize: 9, formatter: params => `${Math.round(Number(params.value))}` },
            data: [{ type: 'max', name: t('峰值') }],
          },
        } : {}),
        data: data.map(point => point.speed),
      },
      ...(hasTtft ? [{
        name: ttftLabel,
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        showSymbol: false,
        connectNulls: true,
        lineStyle: { width: 1.5, type: 'dashed' },
        emphasis: { focus: 'series' },
        data: data.map(point => point.ttft),
      }] : []),
    ],
    aria: { enabled: true, decal: { show: false } },
  }
})

const formatSpeed = formatTokensPerSecond
const formatTtft = formatWaitDuration
const formatTokens = formatCompactTokens
function formatNumber(value) {
  return value === null || value === undefined ? '--' : Number(value).toLocaleString()
}

function parseDate(value) {
  if (!value) return null
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

/** 轮次/调用的完整说明：轮次标签 · 模型 · 时间。 */
function pointLabel(point) {
  const parts = []
  if (point.label) parts.push(`${point.label}${point.model ? ` · ${point.model}` : ''}`)
  const date = parseDate(point.at)
  if (date) {
    const two = number => String(number).padStart(2, '0')
    parts.push(`${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())} ${two(date.getHours())}:${two(date.getMinutes())}`)
  }
  return parts.join(' · ')
}
</script>

<style scoped>
.speed-panel { display: flex; flex-direction: column; gap: 4px; padding: 8px 16px 6px; border-bottom: 1px solid #e6eaf0; background: #fff; }
.speed-panel-head { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.speed-panel-title { min-width: 0; display: flex; align-items: baseline; gap: 8px; }
.speed-panel-title strong { flex: 0 0 auto; color: #1d2939; font-size: 12px; }
.speed-panel-title span { min-width: 0; overflow: hidden; color: #98a2b3; font-size: 10px; text-overflow: ellipsis; white-space: nowrap; }
.speed-panel-stats { flex: 0 0 auto; display: flex; align-items: center; gap: 14px; }
.speed-stat { display: inline-flex; align-items: baseline; gap: 4px; color: #98a2b3; font-size: 10px; }
.speed-stat em { font-style: normal; }
.speed-stat b { color: #344054; font-size: 12px; font-variant-numeric: tabular-nums; }
.speed-stat i { font-style: normal; }
.speed-panel-chart { width: 100%; height: 150px; min-width: 0; }
.speed-panel-empty { height: 150px; display: grid; place-items: center; color: #98a2b3; font-size: 10px; }
</style>

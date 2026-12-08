<!--
  监测中心的「Token 输出速度趋势」图。

  数据来自 `/ai-monitoring/trend` 的 `output_tokens_per_second` / `average_ttft_ms`
  （口径见 `backend/services/ai_runtime/monitoring_query.py`：解码速度 = 输出 token ÷
  （调用耗时 − 首 token 等待），与对话框底部统计条、执行链弹框同源）。

  2026-10-08 改造：手绘 d3 SVG → ECharts（悬停坐标轴联动 tooltip、峰值标注、数据/粒度切换补间动画）。
  短窗口（近 15/30 分钟、近 1 小时）后端会细化到 1/5/15 分钟粒度并补齐空桶：
  没有样本的桶保留成缺口（null），不画点、也不当成 0。
-->
<template>
  <div ref="container" class="speed-chart">
    <div v-if="!speedSampleCount" class="speed-empty">
      <a-empty class="compact-empty" :description="$t('当前筛选范围暂无输出速度样本')" />
    </div>
    <EChart
      v-else
      :option="option"
      :height="220"
      :aria-label="$t('Token 输出速度与首 token 延迟趋势')"
    />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import EChart from '@/components/common/EChart.vue'
import { trendBucketDate, trendBucketLabel, trendBucketTooltip } from '@/utils/monitoringTrend.js'
import { formatTokensPerSecond, formatWaitDuration } from '@/utils/aiUsageStatsFormat.js'
import { t } from '@/i18n'

const props = defineProps({
  items: { type: Array, default: () => [] },
  granularity: { type: String, default: 'day' },
})

const container = ref(null)

// 空桶（窗口内没调用）保留成 null 点：线条在缺口处断开，看得出"这段时间没跑"，
// 而不是被连成一条平滑的假线；也绝不把"没有样本"画成"速度 0"。
const points = computed(() => props.items
  .map(item => {
    const speed = Number(item.output_tokens_per_second)
    return {
      bucket: item.date,
      speed: Number.isFinite(speed) && speed > 0 ? speed : null,
      ttft: item.average_ttft_ms === null || item.average_ttft_ms === undefined
        ? null
        : Number(item.average_ttft_ms),
      calls: Number(item.measured_calls || 0),
      windowCalls: Number(item.calls || 0),
    }
  })
  .filter(item => trendBucketDate(item.bucket)))
const speedSampleCount = computed(() => points.value.filter(point => point.speed !== null).length)

const option = computed(() => {
  const data = points.value
  const hasTtft = data.some(point => Number.isFinite(point.ttft))
  const speedLabel = t('输出速度 tok/s')
  const ttftLabel = t('首 token 延迟')
  return {
    animation: true,
    animationDuration: 600,
    animationEasing: 'cubicOut',
    color: ['#175cd3', '#b54708'],
    grid: { top: 30, right: hasTtft ? 52 : 24, bottom: 26, left: 46, containLabel: false },
    tooltip: {
      trigger: 'axis',
      className: 'dsh-chart-tooltip',
      axisPointer: { type: 'cross', crossStyle: { color: '#cbd5e1' }, label: { backgroundColor: '#475467' } },
      backgroundColor: 'rgba(255, 255, 255, 0.98)',
      borderColor: '#e6eaf0',
      borderWidth: 1,
      padding: [8, 10],
      textStyle: { color: '#344054', fontSize: 12 },
      extraCssText: 'border-radius: 8px; box-shadow: 0 8px 20px rgb(16 24 40 / 12%);',
      formatter: params => {
        const index = params?.[0]?.dataIndex ?? 0
        const point = data[index] || {}
        const head = `<div style="margin-bottom:4px;color:#667085">${trendBucketTooltip(point.bucket, props.granularity)}</div>`
        if (point.speed === null) {
          // 空桶：如实说明"这段时间没跑"，不要显示 0 tok/s。
          return [
            head,
            t('<div style="color:#98a2b3">{0}</div>', [point.windowCalls > 0 ? t('该时段有调用但无可用速度样本') : t('该时段没有模型调用')]),
          ].join('')
        }
        // 数值单独拼 <b>，不把 HTML 塞进翻译参数里（避免插值转义口径打架）。
        const lines = [
          head,
          `<div>${speedLabel}：<b>${formatTokensPerSecond(point.speed)}</b></div>`,
        ]
        if (Number.isFinite(point.ttft)) {
          lines.push(`<div>${ttftLabel}：<b>${formatWaitDuration(point.ttft)}</b></div>`)
        }
        lines.push(t('<div style="color:#667085">{0}</div>', [t('{0} 次有效采样', [point.calls])]))
        return lines.join('')
      },
    },
    legend: {
      top: 0,
      left: 0,
      itemWidth: 8,
      itemHeight: 8,
      icon: 'circle',
      textStyle: { color: '#98a2b3', fontSize: 10 },
      data: hasTtft ? [speedLabel, ttftLabel] : [speedLabel],
    },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: data.map(point => trendBucketLabel(point.bucket, props.granularity)),
      axisLine: { lineStyle: { color: '#d0d5dd' } },
      axisTick: { show: false },
      axisLabel: { color: '#98a2b3', fontSize: 10, hideOverlap: true },
    },
    yAxis: [
      {
        type: 'value',
        name: 'tok/s',
        nameTextStyle: { color: '#98a2b3', fontSize: 9, align: 'right' },
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: '#eaecf0', type: 'dashed' } },
        axisLabel: { color: '#98a2b3', fontSize: 10 },
      },
      {
        type: 'value',
        show: hasTtft,
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { show: false },
        axisLabel: {
          color: '#98a2b3',
          fontSize: 10,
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
        symbolSize: 6,
        lineStyle: { width: 2 },
        emphasis: { focus: 'series', scale: 1.6 },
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
        // 空桶（null）不连line：缺口就是"这段时间没有样本"，连起来等于编数据。
        connectNulls: false,
        markPoint: {
          symbol: 'pin',
          symbolSize: 26,
          itemStyle: { color: '#175cd3' },
          label: { color: '#fff', fontSize: 9, formatter: params => `${Math.round(Number(params.value))}` },
          data: speedSampleCount.value > 1 ? [{ type: 'max', name: t('峰值') }] : [],
        },
        data: data.map(point => point.speed),
      },
      ...(hasTtft ? [{
        name: ttftLabel,
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        showSymbol: false,
        connectNulls: false,
        lineStyle: { width: 1.5, type: 'dashed' },
        emphasis: { focus: 'series' },
        data: data.map(point => point.ttft),
      }] : []),
    ],
    aria: { enabled: true, decal: { show: false } },
  }
})
</script>

<style scoped>
.speed-chart { width: 100%; height: 220px; min-width: 0; }
.speed-empty { height: 220px; display: grid; place-items: center; }
.compact-empty :deep(.ant-empty-image) { display: none; }
</style>

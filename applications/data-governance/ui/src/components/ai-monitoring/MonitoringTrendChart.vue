<!--
  监测中心「用量趋势」图（Token + 调用数双轴）。

  2026-10-08 改造：从手绘 d3 SVG 换成 ECharts（`components/common/EChart.vue`）——
  悬停有坐标轴联动 tooltip、数据/粒度切换有补间动画、拉伸自适应。
  口径与分桶粒度不变（后端 `monitoring_query._trend_bucket`：时段 ≤3 天按小时）。
-->
<template>
  <div ref="container" class="trend-chart">
    <div v-if="!items.length" class="trend-empty">
      <a-empty class="compact-empty" :description="$t('当前筛选范围暂无趋势数据')" />
    </div>
    <EChart
      v-else
      :option="option"
      :height="250"
      :aria-label="$t('AI Token 与调用趋势')"
    />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import EChart from '@/components/common/EChart.vue'
import { trendBucketLabel, trendBucketTooltip } from '@/utils/monitoringTrend.js'
import { t } from '@/i18n'

const props = defineProps({
  items: { type: Array, default: () => [] },
  /** 分桶粒度：'day'（默认）或 'hour'（后端按筛选时段决定，见 monitoring_query._trend_bucket）。 */
  granularity: { type: String, default: 'day' },
})

const container = ref(null)

const rows = computed(() => props.items.map(item => ({
  bucket: item.date,
  tokens: Number(item.billable_total_tokens || 0),
  calls: Number(item.calls || 0),
})))

const option = computed(() => {
  const data = rows.value
  return {
    animation: true,
    animationDuration: 600,
    animationEasing: 'cubicOut',
    color: ['#175cd3', '#b54708'],
    grid: { top: 30, right: 52, bottom: 28, left: 58, containLabel: false },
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
        const row = data[index] || {}
        return [
          `<div style="margin-bottom:4px;color:#667085">${trendBucketTooltip(row.bucket, props.granularity)}</div>`,
          `<div>${t('Token')}：<b>${row.tokens.toLocaleString()}</b></div>`,
          t('<div>{0}：<b>{1}</b></div>', [t('调用数'), row.calls.toLocaleString()]),
        ].join('')
      },
    },
    legend: {
      top: 0,
      left: 0,
      itemWidth: 8,
      itemHeight: 8,
      icon: 'circle',
      textStyle: { color: '#98a2b3', fontSize: 10 },
      data: [t('Token'), t('调用数')],
    },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: data.map(row => trendBucketLabel(row.bucket, props.granularity)),
      axisLine: { lineStyle: { color: '#d0d5dd' } },
      axisTick: { show: false },
      axisLabel: { color: '#98a2b3', fontSize: 10, hideOverlap: true },
    },
    yAxis: [
      {
        type: 'value',
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: '#eaecf0', type: 'dashed' } },
        axisLabel: { color: '#98a2b3', fontSize: 10, formatter: compactNumber },
      },
      {
        type: 'value',
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { show: false },
        axisLabel: { color: '#98a2b3', fontSize: 10 },
      },
    ],
    series: [
      {
        name: t('Token'),
        type: 'line',
        smooth: true,
        showSymbol: true,
        symbol: 'circle',
        symbolSize: 5,
        lineStyle: { width: 2 },
        emphasis: { focus: 'series', scale: 1.6 },
        areaStyle: {
          opacity: 0.9,
          color: {
            type: 'linear',
            x: 0, y: 0, x2: 0, y2: 1,
            colorStops: [
              { offset: 0, color: 'rgba(23, 92, 211, 0.22)' },
              { offset: 1, color: 'rgba(23, 92, 211, 0.02)' },
            ],
          },
        },
        data: data.map(row => row.tokens),
      },
      {
        name: t('调用数'),
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        showSymbol: false,
        symbol: 'circle',
        lineStyle: { width: 1.5, type: 'dashed' },
        emphasis: { focus: 'series' },
        data: data.map(row => row.calls),
      },
    ],
    aria: { enabled: true, decal: { show: false } },
  }
})

function compactNumber(value) {
  const number = Number(value || 0)
  if (number >= 1000000) return `${(number / 1000000).toFixed(1)}m`
  if (number >= 1000) return `${(number / 1000).toFixed(1)}k`
  return `${Math.round(number)}`
}
</script>

<style scoped>
.trend-chart { width: 100%; height: 250px; min-width: 0; }
.trend-empty { height: 250px; display: grid; place-items: center; }
.compact-empty :deep(.ant-empty-image) { display: none; }
</style>

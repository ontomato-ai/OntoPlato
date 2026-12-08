<!--
  通用 ECharts 容器（平台所有数据可视化统一走它，不要再手绘 SVG）。

  为什么有这一层（而不是各图各写一遍 echarts.init）：
  - **生命周期**：init / setOption / resize / dispose 只写一次，避免图表切换后残留旧实例或内存泄漏；
  - **自适应**：`ResizeObserver` 盯容器（三栏壳、右栏标签、弹框都能自由拉伸），窗口缩放也生效；
  - **按需引入 + 懒加载**：echarts 用 `import()` 动态拉取（单独成 chunk），只有真的挂载图表时才下载，
    不让监测中心/执行链弹框的图表体积拖进应用首屏；注册的图表类型也只有 line/bar/pie 三件套；
  - **可访问性**：开启 echarts aria + 容器 `role="img"`/`aria-label`，替代原来手写 SVG 的语义。

  用法：
    <EChart :option="option" :height="250" :aria-label="t('AI Token 与调用趋势')" />
-->
<template>
  <div
    ref="host"
    class="echart-host"
    :style="hostStyle"
    role="img"
    :aria-label="ariaLabel || undefined"
    :data-chart-ready="ready ? 'true' : 'false'"
  />
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { t } from '@/i18n'

const props = defineProps({
  /** ECharts option（整体替换，不做 merge——切视角时不会残留上一个系列）。 */
  option: { type: Object, required: true },
  /** 容器高度：数字（px）或 CSS 字符串。 */
  height: { type: [Number, String], default: 250 },
  /** 无障碍标签（读屏 + 探针定位用）。 */
  ariaLabel: { type: String, default: '' },
  /** 首次渲染与数据切换动画。 */
  animation: { type: Boolean, default: true },
})

const emit = defineEmits(['ready', 'click'])

const host = ref(null)
const chart = shallowRef(null)
const ready = ref(false)
let observer = null
let disposed = false

/**
 * 高度必须带单位：`:style="{ height: 250 }"` 会写成无单位的 CSS（被浏览器忽略 → 容器高 0 →
 * canvas 拿到 0 高，图既不画也看不见，只有 tooltip 命中还在，极难排查）。这里统一补 px。
 */
const hostStyle = computed(() => ({
  height: typeof props.height === 'number' ? `${props.height}px` : String(props.height || ''),
}))

/** 懒加载 echarts（含按需注册），整个应用只注册一次。 */
let echartsPromise = null
function loadEcharts() {
  if (!echartsPromise) {
    echartsPromise = Promise.all([
      import('echarts/core'),
      import('echarts/charts'),
      import('echarts/components'),
      import('echarts/renderers'),
    ]).then(([core, charts, components, renderers]) => {
      core.use([
        charts.LineChart,
        charts.BarChart,
        charts.PieChart,
        components.GridComponent,
        components.TooltipComponent,
        components.LegendComponent,
        components.TitleComponent,
        components.AriaComponent,
        components.MarkPointComponent,
        components.MarkLineComponent,
        components.GraphicComponent,
        components.DataZoomComponent,
        components.DatasetComponent,
        renderers.CanvasRenderer,
      ])
      return core
    })
  }
  return echartsPromise
}

function render() {
  const instance = chart.value
  if (!instance) return
  // notMerge=true：视角/粒度切换时整块替换，避免旧系列与新系列叠在一起。
  instance.setOption(props.option || {}, { notMerge: true, lazyUpdate: false })
  ready.value = true
  emit('ready', instance)
}

onMounted(async () => {
  if (!host.value) return
  const core = await loadEcharts()
  if (disposed || !host.value) return
  if (host.value.clientHeight <= 0 || host.value.clientWidth <= 0) {
    // 高度/宽度为 0 时 echarts 会静默画出一张看不见的图（tooltip 还能命中，最难排查）。
    console.warn(t('[EChart] 容器尺寸为 0，图表将不可见：'), props.ariaLabel || t('(未命名图表)'))
  }
  const instance = core.init(host.value, null, { renderer: 'canvas' })
  instance.on('click', payload => emit('click', payload))
  chart.value = instance
  render()
  if (typeof ResizeObserver !== 'undefined' && host.value) {
    observer = new ResizeObserver(() => chart.value?.resize())
    observer.observe(host.value)
  }
})

onBeforeUnmount(() => {
  disposed = true
  observer?.disconnect()
  observer = null
  chart.value?.dispose()
  chart.value = null
})

watch(() => props.option, render, { deep: true })
watch(() => props.animation, value => chart.value?.setOption({ animation: value }))

defineExpose({ resize: () => chart.value?.resize(), instance: () => chart.value })
</script>

<style scoped>
.echart-host {
  width: 100%;
  min-width: 0;
}
</style>

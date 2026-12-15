<!--
  AI 对话框底部的用量统计条（对齐 deepseek-harness 的 composer stats）。

  数据来自后端 `/ai/conversations/{id}/usage-stats`
  （口径见 `backend/services/ai_runtime/conversation_usage.py`，与执行链弹框同源），
  只上屏用户一眼能看懂的读数：

  1. 上下文占用：最近一次模型调用的输入用量 / 模型上下文窗口（圆环 + 百分比）；
  2. 首 token：最新一轮最早一次模型调用的 TTFT；
  3. 输出速度：最新一轮的解码速度（输出 token /（总耗时 − 首 token 等待））。

  **不上屏**（用户 2026-09-29 明确要求）：会话累计 Token 与调用次数（去执行链弹框看）、
  平台估算、软上限、缓存命中——这些数字在对话框底部只会干扰阅读。

  整条是一个点击目标：点开 AI 执行链弹框看明细（`interactive=false` 时降级成纯读数，
  用于没有执行链弹框的宿主，如全局悬浮工作台）。
-->
<template>
  <div v-if="visible" class="ai-usage-stats">
    <a-tooltip placement="top" :overlay-style="{ maxWidth: '300px' }">
      <template #title>
        <div class="usage-tooltip">
          <div v-if="currentModel" class="usage-tooltip-row">
            <span>{{ $t('当前模型') }}</span>
            <span>{{ currentModel }}</span>
          </div>
          <div v-if="context" class="usage-tooltip-row">
            <span>{{ $t('上下文已用') }}</span>
            <span>{{ contextPercentText }}（{{ formatTokens(context.used_tokens) }} / {{ formatTokens(context.context_window_tokens) }}）</span>
          </div>
          <!-- 思考 tokens：执行链 Token 面板本来就有「推理」一行，底部只显示输入/速度
               会让「开了思考后 token 去哪了」口径不统一（用户 2026-10-27 反馈）。 -->
          <div v-if="reasoningTokens > 0" class="usage-tooltip-row">
            <span>{{ $t('思考 tokens') }}</span>
            <span>{{ formatTokens(reasoningTokens) }}</span>
          </div>
          <div v-if="modelSwitchNotice" class="usage-tooltip-row">
            <span>{{ $t('模型切换') }}</span>
            <span>{{ modelSwitchNotice }}</span>
          </div>
          <div v-if="hasTurnMetrics" class="usage-tooltip-row">
            <span>{{ $t('最新一轮') }}</span>
            <span>{{ turnMetricsText }}</span>
          </div>
          <div v-if="interactive" class="usage-tooltip-action">{{ $t('点击查看 AI 执行链明细') }}</div>
        </div>
      </template>
      <component
        :is="interactive ? 'button' : 'div'"
        class="usage-bar"
        :class="{ interactive, running }"
        :type="interactive ? 'button' : undefined"
        :aria-disabled="interactive ? undefined : 'true'"
        :aria-label="barAriaLabel"
        @click="handleOpen"
      >
        <span v-if="running" class="usage-running-dot" aria-hidden="true" />
        <span v-if="context" class="usage-item usage-context">
          <svg class="usage-ring" viewBox="0 0 14 14" width="12" height="12" aria-hidden="true">
            <circle class="usage-ring-track" cx="7" cy="7" :r="ringRadius" />
            <circle
              class="usage-ring-fill"
              cx="7"
              cy="7"
              :r="ringRadius"
              :stroke-dasharray="ringDash"
              transform="rotate(-90 7 7)"
            />
          </svg>
          <span class="usage-label">{{ $t('上下文') }}</span>
          <span class="usage-value">{{ contextPercentText }}</span>
          <span class="usage-note">{{ formatTokens(context.used_tokens) }}/{{ formatTokens(context.context_window_tokens) }}</span>
        </span>
        <span v-if="hasFirstToken" class="usage-item">
          <span class="usage-label">{{ $t('首 token') }}</span>
          <span class="usage-value">{{ formatDuration(turn.ttft_ms) }}</span>
        </span>
        <span v-if="hasOutputSpeed" class="usage-item">
          <span class="usage-label">{{ $t('输出') }}</span>
          <span class="usage-value">{{ turn.output_tokens_per_second }}</span>
          <span class="usage-note">tok/s</span>
        </span>
        <!-- 本轮实际模型 ≠ 下一轮将用的模型时补一句：运行中的 agent 在 run 启动时就固定了模型，
             芯片显示"下一轮"、这里的窗口是"本轮实际"，不解释会被读成"配置错了"（用户 2026-10-13）。 -->
        <span v-if="modelSwitchNotice" class="usage-item usage-model-switch">
          <span class="usage-note">{{ modelSwitchNotice }}</span>
        </span>
        <span v-if="!hasAnyMetric && running" class="usage-item">
          <span class="usage-value">{{ $t('本轮生成中…') }}</span>
        </span>
        <ApartmentOutlined v-if="interactive" class="usage-open-icon" aria-hidden="true" />
      </component>
    </a-tooltip>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { ApartmentOutlined } from '@ant-design/icons-vue'
import {
  formatCompactTokens,
  formatUsagePercent,
  formatWaitDuration,
  resolveRingDash,
} from '@/utils/aiUsageStatsFormat.js'
import { t } from '@/i18n'

const props = withDefaults(defineProps<{
  /** 后端会话用量投影（`/ai/conversations/{id}/usage-stats` 的 data）。 */
  stats?: Record<string, any> | null
  /** 会话是否正在执行（运行中给一个脉冲点，并沿用已有的上一轮读数）。 */
  running?: boolean
  /** 是否可点击打开执行链弹框；宿主没有弹框时置 false，退化成纯读数。 */
  interactive?: boolean
}>(), {
  stats: null,
  running: false,
  interactive: true,
})

const emit = defineEmits<{ (e: 'openExecutionChain'): void }>()

// 圆环几何与 DSH 的 ContextMeter 同款（14 viewBox / 2px 描边）。
const ringRadius = 5.5
const ringCircumference = 2 * Math.PI * ringRadius

const turn = computed<Record<string, any> | null>(() => props.stats?.turn || null)
const context = computed<Record<string, any> | null>(() => props.stats?.context || null)
const hasFirstToken = computed(() => (
  turn.value?.ttft_ms !== null && turn.value?.ttft_ms !== undefined
))
const hasOutputSpeed = computed(() => Boolean(turn.value?.output_tokens_per_second))
/**
 * 最新一轮的思考 token（provider 上报的 completion_tokens_details.reasoning_tokens）。
 *
 * 思考 token 属于**输出**侧：它不进入下一轮输入（chat_completions 不回传
 * reasoning_content），所以不能叠加到「上下文已用」；但执行链 Token 面板本来
 * 就有这一行，底部不显示会让「开了思考后 token 去哪了」对不上（用户 2026-10-27）。
 */
const reasoningTokens = computed(() => Number(turn.value?.reasoning_tokens || 0))
const hasTurnMetrics = computed(() => hasFirstToken.value || hasOutputSpeed.value)
const hasAnyMetric = computed(() => Boolean(context.value) || hasTurnMetrics.value)
const visible = computed(() => Boolean(props.running || hasAnyMetric.value))

const contextPercentText = computed(() => `${formatUsagePercent(context.value?.used_percent)}%`)
/**
 * 当前模型：取最新一轮用量里的模型名（`/usage-stats` 的 `turn.model_name`，
 * 与执行链、监测中心同源）。**这里没有连接信息**——`usage-stats` 的投影
 * （`conversation_usage.summarize_ledger_rows`）只带 `provider` / `model_name`，
 * 要显示"同名模型走的是哪条连接"得让那份投影补 `model_config_id` / `connection`，
 * 不在本组件能解决的范围（见交付说明），所以不在这里凭空拼连接名。
 */
const currentModel = computed(() => {
  // 优先最新一轮，退到会话级投影（两者都带模型名，来自同一份 ledger 汇总）。
  const source = turn.value || props.stats?.session || null
  const name = String(source?.model_name || '').trim()
  if (!name) return ''
  const provider = String(source?.provider || '').trim()
  // provider 只是路由档位（litellm 的 provider 名），模型名里已经含它就不要再叠一遍。
  if (provider && !name.toLowerCase().includes(provider.toLowerCase())) return `${provider} · ${name}`
  return name
})
const ringDash = computed(() => resolveRingDash(context.value?.used_percent, ringCircumference))

/**
 * 「本轮实际模型 · 下一轮将用的模型」：只在两者**确实不同**时出现。
 *
 * 窗口按档案里声明的 K 显示（`1000K` / `128K`，与模型卡片、芯片同口径）；
 * 拿不到 K 时退回 token 紧凑格式。
 */
const modelSwitchNotice = computed(() => {
  const payload = props.stats?.model_switch
  if (!payload || !payload.differs) return ''
  const current = payload.current || {}
  const next = payload.next || {}
  const describe = (side: Record<string, any>) => {
    const name = String(side.model_name || '').trim()
    if (!name) return ''
    const k = Number(side.context_window_k || 0)
    const windowText = k > 0 ? `${k}K` : formatCompactTokens(side.context_window_tokens)
    return windowText ? `${name}（${windowText}）` : name
  }
  const currentText = describe(current)
  const nextText = describe(next)
  if (!currentText || !nextText) return ''
  return t('本轮 {0} · 下一轮 {1}', [currentText, nextText])
})
const turnMetricsText = computed(() => {
  const parts: string[] = []
  if (hasFirstToken.value) parts.push(t('首 token {0}', [formatWaitDuration(turn.value?.ttft_ms)]))
  if (hasOutputSpeed.value) parts.push(`${turn.value?.output_tokens_per_second} tok/s`)
  return parts.join(' · ')
})
const barAriaLabel = computed(() => {
  const parts: string[] = []
  if (currentModel.value) parts.push(t('当前模型 {0}', [currentModel.value]))
  if (context.value) parts.push(t('上下文已用 {0}', [contextPercentText.value]))
  if (hasFirstToken.value) parts.push(t('首 token {0}', [formatWaitDuration(turn.value?.ttft_ms)]))
  if (hasOutputSpeed.value) parts.push(t('输出速度 {0} tok/s', [turn.value?.output_tokens_per_second]))
  if (modelSwitchNotice.value) parts.push(modelSwitchNotice.value)
  return parts.join('，') || t('AI 用量统计')
})

function handleOpen() {
  if (!props.interactive) return
  emit('openExecutionChain')
}

const formatTokens = formatCompactTokens
const formatDuration = formatWaitDuration
</script>

<style scoped>
.ai-usage-stats {
  display: flex;
  /* 相对输入框（也就是整个对话框）水平居中（用户 2026-09-29） */
  justify-content: center;
  min-width: 0;
  padding: 2px 2px 0;
  color: #a9b3c0;
  font-size: 11px;
  line-height: 16px;
}
/* 本轮/下一轮模型对照：只在两者不同时出现，弱化展示（它是解释，不是读数）。 */
.usage-model-switch {
  color: #8a93a0;
}
.usage-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 4px 10px;
  min-width: 0;
  max-width: 100%;
  padding: 2px 6px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: center;
}
.usage-bar.interactive { cursor: pointer; }
/* 悬停只给极淡的底色，不再把读数染成彩色/加粗（用户 2026-09-29） */
.usage-bar.interactive:hover { background: #f5f7fa; }
.usage-bar.interactive:focus-visible {
  outline: 2px solid #dbe4ee;
  outline-offset: 1px;
}
.usage-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  white-space: nowrap;
}
/* 整块统一用淡灰：标签、读数、单位都不加粗、不换色 */
.usage-label,
.usage-value,
.usage-note { color: inherit; font-weight: 400; }
.usage-ring { flex: 0 0 auto; }
.usage-ring-track {
  fill: none;
  stroke: #e8edf3;
  stroke-width: 2.5;
}
.usage-ring-fill {
  fill: none;
  stroke: #c3ced9;
  stroke-width: 2.5;
  stroke-linecap: round;
}
.usage-running-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: #c3ced9;
  animation: usage-running-pulse 1.4s ease-in-out infinite;
}
@keyframes usage-running-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.4; }
}
@media (prefers-reduced-motion: reduce) {
  .usage-running-dot { animation: none; }
}
.usage-open-icon {
  color: #ccd5df;
  font-size: 11px;
}

/* 悬浮明细（tooltip 内容由 antd 渲染到 body，scoped 命中不到，所以单独放 global 块）。 */
</style>

<style>
.usage-tooltip {
  display: flex;
  flex-direction: column;
  gap: 3px;
  font-size: 12px;
  line-height: 18px;
}
.usage-tooltip-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}
.usage-tooltip-action {
  margin-top: 3px;
  padding-top: 4px;
  border-top: 1px solid rgb(255 255 255 / 18%);
  color: rgb(255 255 255 / 72%);
  font-size: 11px;
}
</style>

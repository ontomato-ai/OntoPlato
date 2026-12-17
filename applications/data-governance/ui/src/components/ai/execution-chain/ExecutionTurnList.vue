<template>
  <aside class="turn-list" :aria-label="$t('执行轮次')">
    <header class="turn-list-head">
      <div>
        <strong>{{ $t('全部轮次') }}</strong>
        <span>{{ turns.length }}</span>
      </div>
    </header>
    <div class="turn-list-scroll">
      <a-skeleton v-if="loading && !turns.length" :paragraph="{ rows: 7 }" active />
      <button
        v-for="(turn, index) in turns"
        :key="turn.rootTraceId"
        type="button"
        class="turn-row"
        :class="{ active: turn.rootTraceId === selectedId }"
        @click="emit('select', turn.rootTraceId)"
      >
        <span class="turn-order">{{ turn.label || $t('第 \u007b0\u007d 轮', [turns.length - index]) }}</span>
        <span class="turn-status" :class="`status-${turn.status}`">
          <i />{{ statusLabel(turn.status) }}
        </span>
        <span class="turn-user-label">{{ $t('用户输入') }}</span>
        <p class="turn-user-message">{{ turn.userMessage || $t('未找到该轮原始消息') }}</p>
        <small>{{ turn.moduleLabel || $t('AI 对话') }} · {{ formatTime(turn.startedAt) }}</small>
        <span v-if="turn.agentCount" class="turn-agent-count">{{ $t('\u007b0\u007d 个 Agent', [turn.agentCount]) }}</span>
      </button>
      <a-empty v-if="!loading && !turns.length" :description="$t('暂无执行轮次')" />
    </div>
  </aside>
</template>

<script setup>
import { formatAppDateTime } from '@/utils/time.js'
import { t } from '@/i18n'

defineProps({
  turns: { type: Array, default: () => [] },
  selectedId: { type: String, default: '' },
  loading: { type: Boolean, default: false },
})

const emit = defineEmits(['select'])

function statusLabel(status) {
  return {
    succeeded: t('已完成'),
    completed: t('已完成'),
    running: t('执行中'),
    queued: t('排队中'),
    failed: t('失败'),
    cancelled: t('已取消'),
    timed_out: t('已超时'),
    timeout: t('已超时'),
    interrupted: t('已中断'),
    ended: t('已结束'),
  }[String(status || '').toLowerCase()] || t('等待中')
}

function formatTime(value) {
  if (!value) return t('时间未记录')
  return formatAppDateTime(value, {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}
</script>

<style scoped>
.turn-list { min-width: 0; height: 100%; display: flex; flex-direction: column; background: #f7f9fc; border-right: 1px solid #e6eaf0; }
.turn-list-head { flex: 0 0 48px; display: flex; align-items: center; padding: 0 14px; border-bottom: 1px solid #e6eaf0; }
.turn-list-head > div { display: flex; align-items: center; gap: 8px; }
.turn-list-head strong { color: #1f2937; font-size: 13px; }
.turn-list-head span { min-width: 20px; padding: 1px 6px; border-radius: 10px; background: #e8edf5; color: #667085; font-size: 11px; text-align: center; }
.turn-list-scroll { min-height: 0; flex: 1; overflow: auto; padding: 8px; }
.turn-row { position: relative; width: 100%; min-height: 116px; display: grid; grid-template-columns: minmax(0, 1fr) auto; align-content: center; gap: 5px 8px; margin: 0 0 5px; padding: 11px 10px; border: 1px solid transparent; border-radius: 6px; background: transparent; color: #475467; cursor: pointer; text-align: left; }
.turn-row:hover { background: #fff; border-color: #e3e8ef; }
.turn-row.active { background: #fff; border-color: #cfd8ea; box-shadow: 0 2px 8px rgb(30 52 84 / 6%); }
.turn-order { color: #667085; font-size: 11px; font-weight: 600; }
.turn-status { display: inline-flex; align-items: center; gap: 5px; color: #667085; font-size: 10px; }
.turn-status i { width: 6px; height: 6px; border-radius: 50%; background: #98a2b3; }
.turn-status.status-succeeded i, .turn-status.status-completed i { background: #12b76a; }
.turn-status.status-running i { background: #f79009; }
.turn-status.status-failed i, .turn-status.status-timed_out i, .turn-status.status-timeout i, .turn-status.status-interrupted i { background: #f04438; }
.turn-user-label { grid-column: 1 / -1; margin-top: 2px; color: #98a2b3; font-size: 9px; }
.turn-user-message { grid-column: 1 / -1; min-width: 0; display: -webkit-box; overflow: hidden; margin: 0; color: #344054; font-size: 11px; font-weight: 500; line-height: 1.55; white-space: pre-wrap; overflow-wrap: anywhere; -webkit-box-orient: vertical; -webkit-line-clamp: 3; }
.turn-row.active .turn-user-message { max-height: 180px; display: block; overflow: auto; -webkit-line-clamp: unset; }
.turn-row small { color: #98a2b3; font-size: 10px; }
.turn-agent-count { justify-self: end; color: #98a2b3; font-size: 10px; }
</style>

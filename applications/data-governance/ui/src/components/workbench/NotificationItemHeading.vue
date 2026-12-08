<script setup>
import { computed } from 'vue'
import { t } from '@/i18n'
import { formatAppDate, formatAppDateTime, parseAppTimestamp } from '@/utils/time.js'

const props = defineProps({
  item: { type: Object, required: true },
  compact: Boolean,
})

const status = computed(() => ({
  task_started: { label: t('任务开始') },
  task_completed: { label: t('任务完成') },
  task_failed: { label: t('任务失败'), tone: 'attention' },
  task_cancelled: { label: t('任务取消') },
}[props.item.type] || { label: t('通知') }))

const timestampLabel = computed(() => {
  const value = props.item.created_at
  const timestamp = parseAppTimestamp(value, NaN)
  if (!Number.isFinite(timestamp)) return ''
  const minutes = Math.max(0, Math.floor((Date.now() - timestamp) / 60000))
  if (!minutes) return t('刚刚')
  if (minutes < 60) return t('{0} 分钟前', [minutes])
  if (minutes < 1440) return t('{0} 小时前', [Math.floor(minutes / 60)])
  return formatAppDate(value)
})
</script>

<template>
  <span class="notification-heading" :class="{ compact }">
    <span class="notification-heading-main">
      <span class="notification-status" :class="status.tone">{{ status.label }}</span>
      <slot />
      <span v-if="!compact" class="notification-title" :title="item.title">{{ item.title }}</span>
      <span v-if="!item.is_read" class="notification-unread">
        <span v-if="compact">{{ $t('未读') }}</span>
        <span v-else class="notification-unread-dot" role="img" :aria-label="$t('未读')" />
      </span>
    </span>
    <time v-if="timestampLabel" class="notification-date" :datetime="item.created_at" :title="formatAppDateTime(item.created_at)">{{ timestampLabel }}</time>
    <span v-if="compact" class="notification-title" :title="item.title">{{ item.title }}</span>
  </span>
</template>

<style scoped>
.notification-heading,
.notification-heading-main {
  display: flex;
  align-items: center;
  min-width: 0;
  gap: 6px;
}
.notification-heading { justify-content: space-between; }
.notification-heading.compact {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 3px 6px;
}
.compact .notification-title {
  grid-column: 1 / -1;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  white-space: normal;
  overflow-wrap: anywhere;
}
.compact .notification-unread { color: #4338ca; font-size: 11px; white-space: nowrap; }
.notification-status {
  flex: none;
  border-radius: 4px;
  padding: 1px 5px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11px;
  font-weight: 400;
  white-space: nowrap;
}
.notification-status.attention { background: #fef2f2; color: #b91c1c; }
.notification-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #1e293b;
  font-size: 13px;
  font-weight: 400;
}
.notification-date {
  flex: none;
  font-size: 11px;
  color: #64748b;
  white-space: nowrap;
}
.notification-unread { flex: none; display: inline-flex; }
.notification-unread-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: #4f46e5;
}
</style>

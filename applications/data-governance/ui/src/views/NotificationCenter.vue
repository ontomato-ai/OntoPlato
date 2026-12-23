<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import api from '@/api'
import { useNotificationStore } from '@/stores/notification'
import NotificationItemHeading from '@/components/workbench/NotificationItemHeading.vue'
import { t } from '@/i18n'
import WorkbenchSegmentedTabs from '@/views/project-workbench/components/WorkbenchSegmentedTabs.vue'
import { DATA_QUALITY_ASSESSMENT_ENABLED } from '@/utils/dataQualityAssessment.js'
import { notificationModule, notificationTarget, notificationPreview } from '@/utils/notificationPresentation.js'
import { formatProjectResourceSize } from '@/utils/projectResources.js'

const props = defineProps({ embedded: Boolean, focusId: String })
const router = useRouter()
const route = useRoute()
const notificationStore = useNotificationStore()

const focusedItem = ref(null)
const focusKey = computed(() => String(props.focusId ?? route.query.notification_id ?? ''))
async function refreshFocus() {
  const id = focusKey.value
  if (!id) return
  try {
    const row = await api.notifications.detail(id)
    if (focusKey.value === id) focusedItem.value = row
  } catch (error) {
    if (focusKey.value === id) message.error(error?.message || t('读取打包通知失败'))
  }
}
watch(focusKey, () => { focusedItem.value = null; void refreshFocus() }, { immediate: true })
const filterMode = ref('all')
const filterModule = ref('all')
const showPreferences = ref(false)
const loadingPreferences = ref(false)
const savingPreferences = ref(false)
const preferencesError = ref('')
const loading = ref(false)
const downloadingAttachmentId = ref('')
const detailItem = ref(null)
const failureDetails = ref(null)
const failureLoading = ref(false)
const failureLoadError = ref(false)
let detailSequence = 0

function isPackageFailure(item) {
  return item?.related_type === 'ontology_package'
    && (item.status === 'failed' || (item.status == null && item.type === 'task_failed'))
}

function closeDetail() {
  detailSequence += 1
  detailItem.value = null
  failureDetails.value = null
  failureLoading.value = false
  failureLoadError.value = false
}

async function loadFailureDetails(item) {
  const sequence = ++detailSequence
  failureLoading.value = true
  failureLoadError.value = false
  try {
    const row = await api.notifications.detail(item.id)
    if (sequence === detailSequence) failureDetails.value = row?.failure_detail || null
  } catch {
    if (sequence === detailSequence) failureLoadError.value = true
  } finally {
    if (sequence === detailSequence) failureLoading.value = false
  }
}
let liveRefreshTimer = null

const localPreferences = ref(null)

const filterOptions = computed(() => [
  { key: 'all', label: t('全部') },
  { key: 'unread', label: t('未读') },
  { key: 'task', label: t('任务') },
])

function getChannelText(channel) {
  const channelMap = { wecom: t('企微'), email: t('邮件'), in_app: t('站内信') }
  return channelMap[channel] || channel
}

function getRelatedTypeText(relatedType) {
  const typeMap = {
    ontology: t('本体建模'),
    datasource: t('数据来源'),
    scheduled_task_run: t('定时任务'),
    system: t('系统通知'),
    sync: t('数据同步'),
    quality: t('质量评估'),
    knowledge: t('知识抽取'),
    release_batch: t('数据同步发布'),
    release_task: t('数据同步任务'),
    ontology_package: t('本体迁移包')
  }
  return typeMap[relatedType] || t('其他通知')
}

function getNotificationContextSummary(item) {
  const context = item?.context_data || {}
  const parts = []
  if (context.batch_code) parts.push(t('批次 {0}', [context.batch_code]))
  if (context.current_stage_label) parts.push(t('阶段 {0}', [context.current_stage_label]))
  const attachment = notificationAttachment(item)
  if (attachment?.filename) {
    const size = formatProjectResourceSize(attachment.bytes, 2)
    parts.push([attachment.filename, size].filter(Boolean).join(' · '))
  } else if (context.result_summary) {
    parts.push(context.result_summary)
  }
  if (context.failed_task_count) parts.push(t('失败任务 {0}', [context.failed_task_count]))
  const tableLabel = context.table_ref || context.table_name
  if (tableLabel) parts.push(t('目标表 {0}', [tableLabel]))
  if (context.source_name) parts.push(t('来源 {0}', [context.source_name]))
  if (context.change_type) parts.push(t('变更 {0}', [context.change_type]))
  if (context.target_name) parts.push(t('目标 {0}', [context.target_name]))
  if (!context.target_name && Array.isArray(context.target_names) && context.target_names.length) {
    parts.push(t('目标 {0}', [context.target_names.slice(0, 3).join('、')]))
  }
  return parts.join(' | ')
}

const filteredNotifications = computed(() => {
  let list = notificationStore.notifications

  if (filterMode.value === 'unread') {
    list = list.filter(item => !item.is_read)
  } else if (filterMode.value === 'task') {
    list = list.filter(item => item.type.startsWith('task_'))
  }

  if (filterModule.value !== 'all') {
    list = list.filter(item => notificationModule(item) === filterModule.value)
  }

  const focusId = focusKey.value
  if (!focusId) return list
  if (focusedItem.value && filterMode.value === 'all' && filterModule.value === 'all') {
    return [focusedItem.value, ...list.filter(row => String(row.id) !== focusId)]
  }
  return [...list].sort((a, b) => Number(String(b.id) === focusId) - Number(String(a.id) === focusId))
})

const moduleOptions = computed(() => [
  { value: 'all', label: t('所有模块') },
  ...[...new Set(notificationStore.notifications.map(notificationModule))]
    .map(value => ({ value, label: getRelatedTypeText(value) })),
])

function targetFor(item) {
  return notificationTarget(item, {
    hasRoute: name => router.hasRoute(name),
    qualityEnabled: DATA_QUALITY_ASSESSMENT_ENABLED,
  })
}

async function openNotification(item, target) {
  if (target) {
    try {
      await router.push(target)
    } catch {
      message.error(t('无法打开关联页面'))
      return
    }
  } else {
    closeDetail()
    detailItem.value = item
    if (isPackageFailure(item)) void loadFailureDetails(item)
  }
  if (!item.is_read) {
    await notificationStore.markAsRead(item.id).catch(() => null)
    if (focusKey.value === String(item.id)) void refreshFocus()
  }
}

const notificationCards = computed(() => filteredNotifications.value.map(item => ({
  item,
  body: notificationPreview(item.message),
  target: targetFor(item),
  source: getRelatedTypeText(item.related_type === 'ontology_package' ? item.related_type : notificationModule(item)),
  summary: getNotificationContextSummary(item),
})))

function notificationAttachment(item) {
  const attachment = item?.context_data?.attachment
  return attachment && typeof attachment === 'object' ? attachment : null
}

async function downloadNotificationAttachment(item) {
  const attachment = notificationAttachment(item)
  if (!attachment) return
  const notificationId = String(item.id || '')
  if (!notificationId || downloadingAttachmentId.value) return
  downloadingAttachmentId.value = notificationId
  try {
    const blob = await api.notifications.downloadAttachment(notificationId)
    const value = blob instanceof Blob ? blob : new Blob([blob], { type: 'application/octet-stream' })
    const url = URL.createObjectURL(value)
    const link = document.createElement('a')
    link.href = url
    link.download = String(attachment.filename || `notification-${notificationId}.bin`)
    document.body.appendChild(link)
    link.click()
    link.remove()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    notificationStore.markAsRead(notificationId)
  } catch (error) {
    let detail = error?.message || t('附件下载失败')
    try {
      const raw = error?.response?.data
      if (raw instanceof Blob) {
        const parsed = JSON.parse(await raw.text())
        detail = parsed?.message || parsed?.detail || detail
      }
    } catch {
      // Keep the transport error when the response is not a JSON blob.
    }
    message.error(detail)
  } finally {
    downloadingAttachmentId.value = ''
  }
}

async function openPreferences() {
  if (loadingPreferences.value || savingPreferences.value) return
  localPreferences.value = null
  preferencesError.value = ''
  loadingPreferences.value = true
  showPreferences.value = true
  try {
    const prefs = await notificationStore.fetchPreferences()
    if (!prefs) {
      preferencesError.value = t('通知设置加载失败，请重试')
      return
    }
    localPreferences.value = {
      enabled: prefs.enabled,
      quiet_hours_enabled: prefs.quiet_hours_enabled,
      quiet_hours_start: prefs.quiet_hours_start?.slice(0, 5),
      quiet_hours_end: prefs.quiet_hours_end?.slice(0, 5),
      max_per_hour: prefs.max_per_hour,
      max_per_day: prefs.max_per_day,
    }
  } finally {
    loadingPreferences.value = false
  }
}

function closePreferences() {
  if (!savingPreferences.value) showPreferences.value = false
}

async function savePreferences() {
  const draft = localPreferences.value
  if (!draft || savingPreferences.value) return
  preferencesError.value = ''
  if (draft.quiet_hours_enabled && (!draft.quiet_hours_start || !draft.quiet_hours_end)) {
    preferencesError.value = t('请选择免打扰时段的开始和结束时间')
    return
  }
  if (!Number.isInteger(draft.max_per_hour) || draft.max_per_hour < 1 || draft.max_per_hour > 100
      || !Number.isInteger(draft.max_per_day) || draft.max_per_day < 1 || draft.max_per_day > 500) {
    preferencesError.value = t('每小时最多 1–100 条，每天最多 1–500 条，请输入整数')
    return
  }
  savingPreferences.value = true
  try {
    await notificationStore.updatePreferences({
      ...draft,
      quiet_hours_start: draft.quiet_hours_start || null,
      quiet_hours_end: draft.quiet_hours_end || null,
    })
    showPreferences.value = false
  } catch (err) {
    preferencesError.value = err?.message || t('通知设置保存失败，请重试')
  } finally {
    savingPreferences.value = false
  }
}

async function loadData() {
  loading.value = true
  try {
    await Promise.all([
      notificationStore.fetchNotifications(),
      notificationStore.fetchStatistics()
    ])

  } catch (err) {
    console.error('Failed to load data:', err)
  } finally {
    loading.value = false
  }
}

async function refreshLivePackageJobs() {
  const hasLivePackageJob = [focusedItem.value, ...notificationStore.notifications].some((item) => {
    const jobStatus = String(item?.context_data?.job_status || '').toLowerCase()
    return item?.related_type === 'ontology_package'
      && ['pending', 'queued', 'running', 'sent'].includes(jobStatus)
  })
  if (!hasLivePackageJob) return
  await Promise.allSettled([
    refreshFocus(),
    notificationStore.fetchNotifications(),
    notificationStore.fetchStatistics(),
    notificationStore.fetchUnreadCount(),
  ])
}

onMounted(async () => {
  void loadData()
  liveRefreshTimer = window.setInterval(refreshLivePackageJobs, 5000)

  // 连接 WebSocket
  if (!props.embedded) notificationStore.connectWebSocket()
})

onUnmounted(() => {
  if (liveRefreshTimer) window.clearInterval(liveRefreshTimer)
  liveRefreshTimer = null
  if (!props.embedded) notificationStore.disconnectWebSocket()
})
</script>

<template>
  <div :class="['notification-page', { 'notification-page--embedded': embedded }]">
    <h1 v-if="!embedded" class="page-title">{{ $t('通知中心') }}</h1>
    <div class="toolbar">
      <div class="filter-group">
        <WorkbenchSegmentedTabs
          v-model="filterMode"
          :options="filterOptions"
          :aria-label="$t('通知中心')"
        />
      </div>

      <div class="toolbar-right">
        <a-select
          v-model:value="filterModule"
          class="module-filter"
          :options="moduleOptions"
          :aria-label="$t('所有模块')"
        />
        <span class="summary-text">{{ $t('共 \u007b0\u007d 条', [filteredNotifications.length]) }}</span>
        <a-button size="small" @click="notificationStore.markAllAsRead()">{{ $t('全部标记已读') }}</a-button>
        <a-button size="small" @click="openPreferences">{{ $t('通知设置') }}</a-button>
      </div>
    </div>

    <!-- 通知列表 -->
    <div
      v-if="!loading"
      class="notification-list"
    >
      <article
        v-for="{ item, body, target, source, summary } in notificationCards"
        :key="item.id"
        class="notification-card"
        :class="{ unread: !item.is_read }"
      >
        <NotificationItemHeading :item="item">
          <span v-if="item.priority && item.priority !== 'P3'" class="priority-tag" :class="item.priority.toLowerCase()">{{ item.priority }}</span>
        </NotificationItemHeading>
        <p v-if="body.preview" class="summary">{{ body.preview }}</p>
        <div class="card-footer">
          <div class="meta-row">
            <span class="plain-tag">{{ source }}</span>
            <span v-if="item.channel && item.channel !== 'in_app'" class="channel-tag">{{ getChannelText(item.channel) }}</span>
            <span v-if="summary" class="context-summary" :title="summary">{{ summary }}</span>
          </div>
          <div class="card-actions">
            <button
              v-if="notificationAttachment(item)"
              class="link-btn"
              :disabled="downloadingAttachmentId === String(item.id)"
              @click.stop="downloadNotificationAttachment(item)"
            >{{ downloadingAttachmentId === String(item.id) ? $t('下载中...') : $t('下载文件') }}</button>
            <button v-if="isPackageFailure(item)" class="link-btn" @click="openNotification(item)">{{ $t('查看详情') }}</button>
            <button v-else-if="body.expandable" class="link-btn" @click="openNotification(item)">{{ $t('查看正文') }}</button>
            <button v-if="target" class="link-btn" @click="openNotification(item, target)">{{ $t('查看关联页面') }}</button>
            <button v-if="!item.is_read" class="link-btn" @click="notificationStore.markAsRead(item.id)">{{ $t('标记已读') }}</button>
            <button class="link-btn delete" @click="notificationStore.deleteNotification(item.id)">{{ $t('删除') }}</button>
          </div>
        </div>
      </article>

      <!-- 空状态 -->
      <div
        v-if="filteredNotifications.length === 0"
        class="empty-state"
      >
        <div class="empty-icon">
          🔔
        </div>
        <p>{{ $t('暂无通知') }}</p>
      </div>
    </div>

    <a-modal
      :open="Boolean(detailItem)"
      :title="detailItem?.title"
      :footer="null"
      @cancel="closeDetail"
    >
      <div class="notification-detail-body">{{ detailItem?.message }}</div>
      <template v-if="isPackageFailure(detailItem)">
        <a-divider />
        <h4>{{ $t('失败原因') }}</h4>
        <p v-if="failureLoading" role="status">{{ $t('正在读取失败详情…') }}</p>
        <div v-else-if="failureLoadError" role="alert">
          {{ $t('失败详情读取失败') }}
          <a-button type="link" size="small" @click="loadFailureDetails(detailItem)">{{ $t('重试') }}</a-button>
        </div>
        <p v-else class="notification-detail-body">{{ failureDetails?.reason || $t('未取得具体原因，请凭通知编号联系管理员。') }}</p>
        <p v-if="failureDetails?.task_id">{{ $t('任务编号') }} <code>{{ failureDetails.task_id }}</code></p>
        <p>{{ $t('通知编号') }} <code>{{ detailItem.id }}</code></p>
      </template>
    </a-modal>

    <!-- 加载状态 -->
    <div
      v-if="loading"
      class="loading-state"
    >
      <div class="loading-spinner" />
      <p>{{ $t('加载中...') }}</p>
    </div>

    <a-modal
      :open="showPreferences"
      :title="$t('通知设置')"
      :ok-text="$t('保存')"
      :cancel-text="$t('取消')"
      :confirm-loading="savingPreferences"
      :ok-button-props="{ disabled: !localPreferences }"
      :mask-closable="false"
      :width="460"
      centered
      @ok="savePreferences"
      @cancel="closePreferences"
    >
      <a-spin :spinning="loadingPreferences">
        <div class="notification-preferences">
          <a-alert v-if="preferencesError" type="error" :message="preferencesError" show-icon />
          <a-button v-if="!localPreferences && !loadingPreferences" @click="openPreferences">{{ $t('重试') }}</a-button>
          <template v-if="localPreferences">
            <div class="preference-row">
              <span>{{ $t('启用通知') }}</span>
              <a-switch v-model:checked="localPreferences.enabled" :aria-label="$t('启用通知')" />
            </div>
            <div class="preference-row">
              <span>{{ $t('免打扰时段') }}</span>
              <a-switch v-model:checked="localPreferences.quiet_hours_enabled" :aria-label="$t('免打扰时段')" />
            </div>
            <div v-if="localPreferences.quiet_hours_enabled" class="preference-fields">
              <label>
                <span>{{ $t('开始时间') }}</span>
                <a-time-picker v-model:value="localPreferences.quiet_hours_start" value-format="HH:mm" format="HH:mm" :allow-clear="false" :placeholder="$t('开始时间')" />
              </label>
              <label>
                <span>{{ $t('结束时间') }}</span>
                <a-time-picker v-model:value="localPreferences.quiet_hours_end" value-format="HH:mm" format="HH:mm" :allow-clear="false" :placeholder="$t('结束时间')" />
              </label>
            </div>
            <div class="preference-fields">
              <label>
                <span>{{ $t('每小时最多') }}</span>
                <a-input-number v-model:value="localPreferences.max_per_hour" :min="1" :max="100" :precision="0" />
              </label>
              <label>
                <span>{{ $t('每天最多') }}</span>
                <a-input-number v-model:value="localPreferences.max_per_day" :min="1" :max="500" :precision="0" />
              </label>
            </div>
          </template>
        </div>
      </a-spin>
    </a-modal>
  </div>
</template>

<style scoped>
.notification-page {
  max-width: 1200px;
  margin: 0 auto;
  padding: 16px 24px 24px;
}

.notification-page--embedded {
  width: 100%;
  max-width: none;
  height: 100%;
  min-height: 0;
  margin: 0;
  padding: 14px 16px 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow: hidden;
}

.notification-page--embedded .toolbar {
  flex: none;
}

.notification-page--embedded .notification-list {
  min-height: 0;
  flex: 1 1 auto;
  margin-top: 0;
  overflow: auto;
}

.notification-card {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
}

.page-title {
  margin: 0 0 12px;
  font-size: 22px;
  color: #0f172a;
}

.link-btn {
  border-radius: 6px;
  font-size: 13px;
  cursor: pointer;
}

.toolbar {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 8px 12px;
}

.filter-group {
  display: flex;
  justify-content: center;
}

.toolbar-right {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  margin-inline-start: auto;
}

.module-filter {
  width: 132px;
}

.summary-text {
  white-space: nowrap;
  font-size: 12px;
  color: #64748b;
}

.notification-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 16px;
}

.notification-card {
  flex: none;
  display: grid;
  gap: 6px;
  padding: 10px 12px;
  border-radius: 8px;
}

.notification-card.unread {
  border-color: #d5ddfa;
  background: #fafbff;
}

.card-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.summary {
  margin: 0;
  font-size: 13px;
  line-height: 1.5;
  color: #475569;
  overflow-wrap: anywhere;
}

.notification-detail-body {
  max-height: min(56vh, 520px);
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  line-height: 1.65;
}

.plain-tag,
.priority-tag,
.channel-tag {
  flex: none;
  padding: 2px 7px;
  border-radius: 6px;
  font-size: 11px;
  white-space: nowrap;
}

.plain-tag {
  background: #f1f5f9;
  color: #475569;
}

.priority-tag {
  font-weight: 600;
}

.priority-tag.p1 { background: #fee2e2; color: #dc2626; }
.priority-tag.p2 { background: #fef3c7; color: #d97706; }
.priority-tag.p4 { background: #f1f5f9; color: #64748b; }

.channel-tag {
  background: #e0e7ff;
  color: #4338ca;
}

.card-actions,
.meta-row {
  display: flex;
  gap: 10px;
  align-items: center;
}

.card-footer { flex-wrap: wrap; }
.card-actions { flex: none; flex-wrap: wrap; margin-inline-start: auto; }
.meta-row { flex: 1 1 180px; min-width: 0; }
.context-summary {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #64748b;
  font-size: 12px;
}

.link-btn {
  background: transparent;
  border: none;
  color: #4F46E5;
  padding: 0;
  font-size: 13px;
}

.link-btn.delete {
  color: #dc2626;
}

/* Empty state */
.empty-state {
  text-align: center;
  padding: 60px 20px;
  color: #64748b;
}

.empty-icon {
  font-size: 48px;
  margin-bottom: 16px;
}

/* Loading state */
.loading-state {
  text-align: center;
  padding: 60px 20px;
  color: #64748b;
}

.loading-spinner {
  width: 40px;
  height: 40px;
  border: 3px solid #e2e8f0;
  border-top-color: #4F46E5;
  border-radius: 50%;
  animation: spin 1s linear infinite;
  margin: 0 auto 16px;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

.notification-preferences {
  display: grid;
  gap: 10px;
  min-height: 48px;
}

.preference-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 8px 10px;
  background: #f8fafc;
  border-radius: 6px;
}

.preference-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.preference-fields label {
  display: grid;
  gap: 4px;
  min-width: 0;
  color: #475569;
}

.preference-fields :is(.ant-picker, .ant-input-number) {
  width: 100%;
}
</style>

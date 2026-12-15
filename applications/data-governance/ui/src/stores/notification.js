import { browserStorage as localStorage } from '@/utils/browserStorage.js'
/**
 * 通知中心 Store - 对接后端 API
 */
import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { notification } from 'ant-design-vue'
import { t } from '@/i18n'
import api from '@/api'

const NOTIFICATION_WEBSOCKET_ENABLED = String(
  import.meta.env.VITE_NOTIFICATION_WEBSOCKET_ENABLED || ''
).trim().toLowerCase() === 'true'

export { normalizeNotificationListPayload } from '@/utils/notificationPayload.js'
import { normalizeNotificationListPayload } from '@/utils/notificationPayload.js'
import { allowsNotificationBanner, createNotificationArrivalTracker } from '@/utils/notificationArrivals.js'

export const useNotificationStore = defineStore('notification', () => {
  // ========== 状态 ==========
  const notifications = ref([])
  const loading = ref(false)
  const error = ref(null)
  const unreadCount = ref(0)
  const statistics = ref(null)
  const preferences = ref(null)
  const websocketConnected = ref(false)

  let socket = null
  let socketConnecting = false
  let reconnectAttempts = 0
  let connectionConsumers = 0
  let shouldReconnect = false
  let reconnectTimer = null
  let pingTimer = null
  let refreshTimer = null
  let lastFetchParams = {}
  let sessionVersion = 0
  let collectArrivals = createNotificationArrivalTracker()
  const activeBanners = new Set()

  function showArrivals(items, options) {
    const arrivals = collectArrivals(items, options)
    if (typeof document === 'undefined' || document.visibilityState !== 'visible'
        || !allowsNotificationBanner(preferences.value)) return
    for (const item of arrivals.slice(0, 3)) {
      const key = `inbox-${sessionVersion}-${item.id}`
      activeBanners.add(key)
      notification.open({
        key,
        placement: 'topRight',
        message: item.title || t('新通知'),
        class: 'global-feedback-notification',
        duration: 4.5,
        onClose: () => activeBanners.delete(key),
      })
    }
  }

  // ========== 计算属性 ==========
  const unreadNotifications = computed(() => {
    return notifications.value.filter(n => !n.is_read)
  })

  const taskNotifications = computed(() => {
    return notifications.value.filter(n => n.type && n.type.startsWith('task_'))
  })

  function normalizeNotificationItem(item) {
    const contextData = item.context_data || {
      source_module: item.source_module,
      project_id: item.project_id,
      project_name: item.project_name,
      jump_target: item.jump_target || null
    }
    return {
      ...item,
      id: item.id || item.notification_id,
      type: item.type || item.notification_type,
      message: item.message || item.message_summary || '',
      related_type: item.related_type || item.related_resource_type || item.source_module || 'system',
      related_id: item.related_id || item.related_resource_id || null,
      context_data: {
        ...contextData,
        jump_target: contextData.jump_target || item.jump_target || null
      }
    }
  }

  function upsertNotificationItem(item) {
    const normalized = normalizeNotificationItem(item)
    const index = notifications.value.findIndex(n => String(n.id) === String(normalized.id))
    if (index === -1) {
      notifications.value.unshift(normalized)
    } else {
      notifications.value[index] = {
        ...notifications.value[index],
        ...normalized
      }
    }
    unreadCount.value = notifications.value.filter(n => !n.is_read).length
    return normalized
  }

  function updateStatisticsForNewNotification(item) {
    if (!statistics.value) return
    statistics.value = {
      ...statistics.value,
      total: (statistics.value.total || 0) + 1,
      unread: (statistics.value.unread || 0) + (item.is_read ? 0 : 1),
      by_type: {
        ...(statistics.value.by_type || {}),
        [item.type]: ((statistics.value.by_type || {})[item.type] || 0) + 1
      }
    }
  }

  function updateStatisticsForRead(beforeRead) {
    if (!statistics.value || beforeRead) return
    statistics.value = {
      ...statistics.value,
      unread: Math.max((statistics.value.unread || 0) - 1, 0)
    }
  }

  function clearReconnectTimer() {
    if (reconnectTimer) {
      window.clearTimeout(reconnectTimer)
      reconnectTimer = null
    }
  }

  function clearPingTimer() {
    if (pingTimer) {
      window.clearInterval(pingTimer)
      pingTimer = null
    }
  }

  function clearRefreshTimer() {
    if (refreshTimer) {
      window.clearTimeout(refreshTimer)
      refreshTimer = null
    }
  }

  function buildWebSocketUrl() {
    const token = localStorage.getItem('accessToken')
    if (!token) return null

    const appendToken = (url) => {
      const parsed = new URL(url, window.location.origin)
      if (window.location.protocol === 'https:' && parsed.protocol === 'ws:') {
        parsed.protocol = 'wss:'
      }
      parsed.searchParams.set('token', token)
      return parsed.toString()
    }

    const configuredWsUrl = import.meta.env.VITE_WS_URL
    if (configuredWsUrl) {
      return appendToken(`${configuredWsUrl.replace(/\/$/, '')}/api/v1/ws/notifications`)
    }

    const apiBaseUrl = import.meta.env.VITE_API_BASE_URL || '/api'
    const parsedApiBase = new URL(apiBaseUrl, window.location.origin)
    const protocol = window.location.protocol === 'https:' || parsedApiBase.protocol === 'https:' ? 'wss:' : 'ws:'
    const apiPath = parsedApiBase.pathname.replace(/\/$/, '')
    return appendToken(`${protocol}//${parsedApiBase.host}${apiPath}/v1/ws/notifications`)
  }

  function startPing() {
    clearPingTimer()
    pingTimer = window.setInterval(() => {
      if (socket && socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: 'ping' }))
      }
    }, 25000)
  }

  function scheduleRefresh(expectedSessionVersion = sessionVersion) {
    clearRefreshTimer()
    refreshTimer = window.setTimeout(async () => {
      refreshTimer = null
      if (expectedSessionVersion !== sessionVersion) return
      await Promise.allSettled([
        fetchNotifications(lastFetchParams, { background: true }),
        fetchStatistics(),
        fetchUnreadCount()
      ])
    }, 300)
  }

  function handleRealtimeNotification(payload, expectedSessionVersion = sessionVersion) {
    if (expectedSessionVersion !== sessionVersion) return
    const item = upsertNotificationItem({
      id: payload.id,
      notification_id: payload.id,
      title: payload.title,
      message: payload.content,
      message_summary: payload.content,
      type: payload.notification_type,
      notification_type: payload.notification_type,
      priority: payload.priority,
      is_read: false,
      created_at: payload.timestamp,
      project_id: payload.project_id,
      project_name: payload.project_name,
      related_type: payload.related_type,
      related_id: payload.related_id,
      jump_target: payload.jump_target,
      context_data: payload.context_data || {}
    })
    showArrivals([item], { realtime: true })
    updateStatisticsForNewNotification(item)
    scheduleRefresh()
  }

  function cleanupSocketState(expectedSocket = null) {
    if (expectedSocket && socket !== expectedSocket) return
    websocketConnected.value = false
    socketConnecting = false
    clearPingTimer()
    if (socket) {
      socket.onopen = null
      socket.onmessage = null
      socket.onerror = null
      socket.onclose = null
      socket = null
    }
  }

  function openWebSocketConnection() {
    if (!NOTIFICATION_WEBSOCKET_ENABLED) return

    const connectionSessionVersion = sessionVersion
    const wsUrl = buildWebSocketUrl()
    if (!wsUrl) return

    clearReconnectTimer()
    socketConnecting = true

    let connectionSocket
    try {
      connectionSocket = new WebSocket(wsUrl)
      socket = connectionSocket
    } catch (err) {
      cleanupSocketState()
      console.error('Failed to open notification websocket:', err)
      return
    }

    connectionSocket.onopen = () => {
      if (connectionSessionVersion !== sessionVersion || socket !== connectionSocket) return
      websocketConnected.value = true
      socketConnecting = false
      reconnectAttempts = 0
      startPing()
      connectionSocket.send(JSON.stringify({
        type: 'subscribe',
        events: ['notification']
      }))
    }

    connectionSocket.onmessage = (event) => {
      if (connectionSessionVersion !== sessionVersion || socket !== connectionSocket) return
      try {
        const message = JSON.parse(event.data)
        if (message.type === 'notification' && message.data) {
          handleRealtimeNotification(message.data, connectionSessionVersion)
        }
      } catch (err) {
        console.error('Failed to parse notification websocket message:', err)
      }
    }

    connectionSocket.onerror = (err) => {
      if (connectionSessionVersion !== sessionVersion || socket !== connectionSocket) return
      console.error('Notification websocket error:', err)
    }

    connectionSocket.onclose = () => {
      if (socket !== connectionSocket) return
      cleanupSocketState(connectionSocket)
      if (!shouldReconnect || connectionConsumers <= 0) {
        return
      }
      reconnectAttempts += 1
      const delay = Math.min(1000 * (2 ** (reconnectAttempts - 1)), 10000)
      reconnectTimer = window.setTimeout(() => {
        reconnectTimer = null
        if (shouldReconnect && connectionConsumers > 0) {
          openWebSocketConnection()
        }
      }, delay)
    }
  }

  // ========== 通知 ==========

  /**
   * 获取通知列表
   */
  async function fetchNotifications(params = {}, options = {}) {
    const requestSessionVersion = sessionVersion
    const background = options.background === true
    if (!background) loading.value = true
    error.value = null
    if (requestSessionVersion === sessionVersion) lastFetchParams = { ...params }
    try {
      const response = await api.notifications.listCenterItems(params)
      if (requestSessionVersion !== sessionVersion) return notifications.value
      const payload = normalizeNotificationListPayload(response)
      const rawItems = payload.items || payload.notifications || []
      notifications.value = rawItems.map(normalizeNotificationItem)
      if (!params.offset && !params.type && params.is_read == null) showArrivals(notifications.value)
      unreadCount.value = notifications.value.filter(item => !item.is_read).length
      return notifications.value
    } catch (err) {
      if (requestSessionVersion !== sessionVersion) return notifications.value
      error.value = err.message
      console.error('Failed to fetch notifications:', err)
      throw err
    } finally {
      if (!background && requestSessionVersion === sessionVersion) loading.value = false
    }
  }

  /**
   * 标记通知已读
   */
  async function markAsRead(notificationId) {
    const requestSessionVersion = sessionVersion
    try {
      await api.notifications.markAsRead(notificationId)
      if (requestSessionVersion !== sessionVersion) return
      const index = notifications.value.findIndex(n => String(n.id) === String(notificationId))
      if (index !== -1) {
        const wasUnread = !notifications.value[index].is_read
        notifications.value[index].is_read = true
        if (unreadCount.value > 0) {
          unreadCount.value--
        }
        if (wasUnread) {
          statistics.value = statistics.value
            ? {
                ...statistics.value,
                unread: Math.max((statistics.value.unread || 0) - 1, 0)
              }
            : statistics.value
        }
      }
    } catch (err) {
      console.error('Failed to mark notification as read:', err)
      throw err
    }
  }

  /**
   * 标记所有通知已读
   */
  async function markAllAsRead() {
    const requestSessionVersion = sessionVersion
    try {
      await api.notifications.markAllAsRead()
      if (requestSessionVersion !== sessionVersion) return
      notifications.value.forEach(n => {
        n.is_read = true
      })
      unreadCount.value = 0
      if (statistics.value) {
        statistics.value = {
          ...statistics.value,
          unread: 0
        }
      }
    } catch (err) {
      console.error('Failed to mark all as read:', err)
      throw err
    }
  }

  /**
   * 获取未读通知数量
   */
  async function fetchUnreadCount() {
    const requestSessionVersion = sessionVersion
    try {
      const response = await api.notifications.getUnreadCount()
      if (requestSessionVersion !== sessionVersion) return unreadCount.value
      unreadCount.value = response?.count || 0
      return unreadCount.value
    } catch (err) {
      if (requestSessionVersion !== sessionVersion) return unreadCount.value
      console.error('Failed to fetch unread count:', err)
      return 0
    }
  }

  /**
   * 获取通知统计
   */
  async function fetchStatistics() {
    const requestSessionVersion = sessionVersion
    try {
      const response = await api.notifications.getStatistics()
      if (requestSessionVersion !== sessionVersion) return statistics.value
      statistics.value = response || null
      return statistics.value
    } catch (err) {
      if (requestSessionVersion !== sessionVersion) return statistics.value
      console.error('Failed to fetch statistics:', err)
      return null
    }
  }

  async function fetchPreferences() {
    const requestSessionVersion = sessionVersion
    try {
      const response = await api.notifications.getPreferences()
      if (requestSessionVersion !== sessionVersion) return preferences.value
      preferences.value = response || null
      return preferences.value
    } catch (err) {
      if (requestSessionVersion !== sessionVersion) return preferences.value
      console.error('Failed to fetch notification preferences:', err)
      return null
    }
  }

  async function updatePreferences(payload) {
    const requestSessionVersion = sessionVersion
    try {
      const response = await api.notifications.updatePreferences(payload)
      if (requestSessionVersion !== sessionVersion) return preferences.value
      preferences.value = response || null
      return preferences.value
    } catch (err) {
      if (requestSessionVersion !== sessionVersion) return preferences.value
      console.error('Failed to update notification preferences:', err)
      throw err
    }
  }

  async function deleteNotification(notificationId) {
    const requestSessionVersion = sessionVersion
    try {
      const target = notifications.value.find(n => String(n.id) === String(notificationId))
      await api.notifications.delete(notificationId)
      if (requestSessionVersion !== sessionVersion) return
      notifications.value = notifications.value.filter(n => String(n.id) !== String(notificationId))
      unreadCount.value = notifications.value.filter(n => !n.is_read).length
      if (statistics.value) {
        statistics.value = {
          ...statistics.value,
          total: Math.max((statistics.value.total || 0) - 1, 0),
          unread: Math.max(
            (statistics.value.unread || 0) - (!target || target.is_read ? 0 : 1),
            0
          )
        }
      }
    } catch (err) {
      console.error('Failed to delete notification:', err)
      throw err
    }
  }

  function connectWebSocket() {
    if (!NOTIFICATION_WEBSOCKET_ENABLED) {
      shouldReconnect = false
      websocketConnected.value = false
      return
    }

    connectionConsumers += 1
    shouldReconnect = true

    if (socketConnecting || (socket && socket.readyState === WebSocket.OPEN)) {
      return
    }
    openWebSocketConnection()
  }

  function disconnectWebSocket(force = false) {
    if (force) {
      connectionConsumers = 0
    } else {
      connectionConsumers = Math.max(connectionConsumers - 1, 0)
    }

    if (!force && connectionConsumers > 0) {
      return
    }

    shouldReconnect = false
    clearReconnectTimer()
    clearPingTimer()
    clearRefreshTimer()

    if (socket) {
      socket.close()
    } else {
      cleanupSocketState()
    }
  }

  // ========== 工具方法 ==========

  /**
   * 清除错误
   */
  function clearError() {
    error.value = null
  }

  /**
   * 重置状态
   */
  function reset() {
    sessionVersion += 1
    collectArrivals = createNotificationArrivalTracker()
    for (const key of activeBanners) notification.close(key)
    activeBanners.clear()
    disconnectWebSocket(true)
    notifications.value = []
    loading.value = false
    error.value = null
    unreadCount.value = 0
    statistics.value = null
    preferences.value = null
  }

  return {
    // 状态
    notifications,
    loading,
    error,
    unreadCount,
    statistics,
    preferences,
    websocketConnected,

    // 计算属性
    unreadNotifications,
    taskNotifications,

    // 方法
    fetchNotifications,
    markAsRead,
    markAllAsRead,
    fetchUnreadCount,
    fetchStatistics,
    fetchPreferences,
    updatePreferences,
    deleteNotification,
    connectWebSocket,
    disconnectWebSocket,

    // 工具
    clearError,
    reset
  }
})

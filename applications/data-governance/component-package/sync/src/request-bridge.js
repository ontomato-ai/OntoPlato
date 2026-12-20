// Drop-in replacement for the sync frontend's axios request module when the
// original Vue components run inside a platform domain component. Every call
// is forwarded to the panel-provided ops object; no network API is called here.
import { getSyncRequestOps } from './bridge.js'

export function formatApiErrorDetail(detail, fallback = '请求失败') {
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  if (!detail || typeof detail !== 'object') return fallback
  const payload = detail
  const summaryMessage = String(payload.blocker_summary?.user_message || '').trim()
  if (summaryMessage) return summaryMessage
  const messageText = String(payload.message || payload.detail || '').trim()
  const blockerReasons = Array.isArray(payload.blockers)
    ? payload.blockers.map(item => String(item?.reason || '').trim()).filter(Boolean)
    : []
  const uniqueReasons = [...new Set(blockerReasons)]
  const compactMessage = [...new Set(messageText.split('；').map(item => item.trim()).filter(Boolean))].join('；')
  const suffix = uniqueReasons.filter(reason => !compactMessage.includes(reason)).join('；')
  return [compactMessage, suffix].filter(Boolean).join('；') || fallback
}

export function buildQueryString(params) {
  if (!params) return ''
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null) continue
    if (Array.isArray(value)) {
      for (const item of value) {
        if (item === undefined || item === null) continue
        search.append(key, typeof item === 'object' ? JSON.stringify(item) : String(item))
      }
    } else if (typeof value === 'object') {
      search.append(key, JSON.stringify(value))
    } else {
      search.append(key, String(value))
    }
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

async function perform(config = {}) {
  const ops = getSyncRequestOps()
  const method = String(config.method || 'GET').toUpperCase()
  const url = String(config.url || '')
  const query = buildQueryString(config.params)
  let payload
  try {
    payload = await ops.apiRequest({ method, url, query, body: config.data })
  } catch (error) {
    const detail = error?.detail
    const wrapped = new Error(error?.message || formatApiErrorDetail(detail))
    wrapped.apiDetail = detail || null
    wrapped.status = error?.status
    throw wrapped
  }
  // Same envelope handling as the original axios response interceptor in
  // services/sync-engine/frontend/src/utils/request.ts.
  if (payload && typeof payload === 'object' && !Array.isArray(payload)
      && (Object.prototype.hasOwnProperty.call(payload, 'code') || Object.prototype.hasOwnProperty.call(payload, 'success'))) {
    if (payload.code !== 200 && payload.code !== 201 && payload.code !== 202 && payload.code !== 0 && payload.success !== true) {
      throw new Error(payload.message || payload.msg || '请求失败')
    }
    if (Object.prototype.hasOwnProperty.call(payload, 'data')) return payload.data
  }
  return payload
}

export function request(config) {
  return perform(config)
}

const service = (config) => perform(config)
service.get = (url, config = {}) => perform({ ...config, url, method: 'GET' })
service.post = (url, data, config = {}) => perform({ ...config, url, data, method: 'POST' })
service.put = (url, data, config = {}) => perform({ ...config, url, data, method: 'PUT' })
service.patch = (url, data, config = {}) => perform({ ...config, url, data, method: 'PATCH' })
service.delete = (url, config = {}) => perform({ ...config, url, method: 'DELETE' })
service.defaults = { headers: {} }

export default service
export const get = (url, config = {}) => perform({ ...config, url, method: 'GET' })
export const post = (url, data, config = {}) => perform({ ...config, url, data, method: 'POST' })
export const put = (url, data, config = {}) => perform({ ...config, url, data, method: 'PUT' })
export const patch = (url, data, config = {}) => perform({ ...config, url, data, method: 'PATCH' })
export const del = (url, config = {}) => perform({ ...config, url, method: 'DELETE' })

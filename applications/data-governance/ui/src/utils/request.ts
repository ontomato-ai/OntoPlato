import { browserStorage as localStorage } from '@/utils/browserStorage.js'
/**
 * Axios 请求封装 - 支持 Bearer Token 认证
 */

import axios from 'axios'
import type { AxiosRequestConfig, AxiosResponse } from 'axios'
import { message } from 'ant-design-vue'
import { createAuthSessionCoordinator } from './authSessionCoordinator.js'
import { applyProjectRequestContext } from './projectRequestContext.js'
// 用户 2026-10-19：成功的「写请求」统一上报给项目数据刷新中枢 —— 上传 / 增删改后，
// 左栏统计与相关资源树由中枢节流刷新，不用每个调用点各自记一遍。
import { markProjectDataDirtyFromRequest } from './projectDataRefresh.js'
import { t } from '@/i18n'


export interface AppAxiosRequestConfig extends AxiosRequestConfig {
  silentError?: boolean
  silentBusinessError?: boolean
  /** 非关键后台请求的 401 交给调用方处理，避免触发登录跳转。 */
  skipAuthErrorHandling?: boolean
  //: 超时（ECONNABORTED/ETIMEDOUT）时的提示文案；不传则用通用文案。
  //: 用于「超时但后台仍在处理」的长任务（如本体迁移包导入），避免误导成失败。
  timeoutMessage?: string
  _retry?: boolean
  projectId?: string | number | null
  /** 关闭 GET 去重/短缓存（需要绝对实时的读，比如刚写完立刻读）。 */
  noCache?: boolean
  /** GET 短缓存时长；默认 8000ms，0=只做并发去重不缓存。 */
  cacheTtlMs?: number
}

const DATA_SYNC_DISABLED_MESSAGE = t('数据同步插件未启用')
const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '/api'

/** 绝对地址的流式请求也必须走同一基址：融合部署下接口挂在应用子路径。 */
export function apiUrl(path: string): string {
  const base = API_BASE_URL.replace(/\/$/, '')
  return base + (path.startsWith('/') ? path : `/${path}`)
}

function isDataSyncDisabledMessage(value: unknown): boolean {
  return typeof value === 'string' && value.includes(DATA_SYNC_DISABLED_MESSAGE)
}

function resolveTransportErrorMessage(payload: any, fallback: string): string {
  if (typeof payload?.message === 'string' && payload.message.trim()) {
    return payload.message
  }
  const detail = payload?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (detail && typeof detail === 'object') {
    if (typeof detail?.message === 'string' && detail.message.trim()) return detail.message
    if (typeof detail?.error === 'string' && detail.error.trim()) return detail.error
    if (typeof detail?.code === 'string' && detail.code.trim()) return detail.code
  }
  if (typeof payload?.msg === 'string' && payload.msg.trim()) return payload.msg
  return fallback
}

// 创建 axios 实例
const service = axios.create({
  baseURL: API_BASE_URL,
  timeout: 30000
})

const authSessionCoordinator = createAuthSessionCoordinator({
  storage: localStorage,
  refreshSession: async (refreshToken: string) => {
    const response = await axios.post(
      `${API_BASE_URL}/v1/auth/refresh`,
      { refresh_token: refreshToken },
      { headers: { 'Content-Type': 'application/json' } }
    )
    return response.data
  },
  redirectToLogin: () => {
    if (window.location.pathname === '/login') return
    window.location.replace('/login')
  }
})

function isLoginRequest(config: AppAxiosRequestConfig): boolean {
  return String(config.url || '').includes('/v1/auth/login')
}

async function handleUnauthorized(config: AppAxiosRequestConfig, originalError: any): Promise<any> {
  if (config.skipAuthErrorHandling) return Promise.reject(originalError)
  if (isLoginRequest(config)) {
    originalError.message = resolveTransportErrorMessage(
      originalError?.response?.data,
      originalError?.message || t('登录失败'),
    )
    return Promise.reject(originalError)
  }

  if (!config._retry) {
    config._retry = true
    try {
      const accessToken = await authSessionCoordinator.refreshAccessToken()
      config.headers = config.headers || {}
      config.headers.Authorization = `Bearer ${accessToken}`
      return service(config)
    } catch (refreshError) {
      return Promise.reject(refreshError)
    }
  }

  authSessionCoordinator.expireSession()
  return Promise.reject(originalError)
}

// 请求拦截器
service.interceptors.request.use(
  (config: AppAxiosRequestConfig) => {
    // 从 localStorage 获取 token
    const token = localStorage.getItem('accessToken')
    
    // 添加认证 token
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
    
    applyProjectRequestContext(config, window.location)
    
    return config
  },
  (error) => {
    console.error(t('请求错误:'), error)
    return Promise.reject(error)
  }
)

// 响应拦截器
service.interceptors.response.use(
  (response: AxiosResponse) => {
    const res = response.data
    const config = (response.config || {}) as AppAxiosRequestConfig

    // 成功响应才上报「项目数据变脏」：失败的写请求不该触发刷新。
    const notifyProjectDataMutation = () => markProjectDataDirtyFromRequest(config)

    // 如果响应不是标准格式，直接返回
    if (!res.hasOwnProperty('code') && !res.hasOwnProperty('success')) {
      notifyProjectDataMutation()
      return res
    }
    
    // 处理错误码（201/202 也表示成功）
    if (res.code !== 200 && res.code !== 201 && res.code !== 202 && res.code !== 0 && res.success !== true) {
      const errorMsg = res.message || res.msg || t('请求失败')
      if (Number(res.code) === 401) {
        return handleUnauthorized(config, new Error(errorMsg))
      }
      if (!config.silentBusinessError && !config.silentError && !isDataSyncDisabledMessage(errorMsg)) {
        message.error(errorMsg)
      }

      return Promise.reject(new Error(errorMsg))
    }
    
    // 标准格式成功：先上报脏域，再返回 data 字段（如果存在），否则返回整个响应
    notifyProjectDataMutation()
    if (res.hasOwnProperty('data')) {
      return res.data
    }
    return res
  },
  async (error) => {
    if (error.code === 'ERR_CANCELED') return Promise.reject(error)
    const config = (error.config || {}) as AppAxiosRequestConfig

    if (error.response?.status === 401) {
      return handleUnauthorized(config, error)
    }

    // 接口失败上报：带 X-Request-ID，管理员排查时用它把前端失败与后端同一请求对齐。
    // 动态引入避免 request ↔ api 的模块初始化循环。
    if (config.url) {
      void import('@/utils/browserDiagnostics')
        .then(({ reportApiFailure }) => reportApiFailure({
          method: config.method,
          url: config.url,
          status: error.response?.status,
          requestId: error.response?.headers?.['x-request-id'],
        }))
        .catch(() => {})
    }

    console.error(t('响应错误:'), error)
    let errorMsg = t('网络错误，请稍后重试')
    
    if (error.response) {
      let fallback = errorMsg
      switch (error.response.status) {
        case 400:
          fallback = t('请求参数错误')
          break
        case 401:
          fallback = t('未授权，请重新登录')
          break
        case 403:
          fallback = t('拒绝访问')
          break
        case 404:
          fallback = t('请求的资源不存在')
          break
        case 409:
          fallback = t('资源冲突')
          break
        case 422:
          fallback = t('请求参数校验失败')
          break
        case 500:
          fallback = t('服务器内部错误')
          break
      }
      errorMsg = resolveTransportErrorMessage(error.response.data, fallback)
    } else if (error.request) {
      if (error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT' || error.name === 'TimeoutError') {
        // 用户 2026-10-20：长任务（迁移包导入）超时不等于失败 —— 后端仍在继续执行。
        // 允许调用方给出「仍在后台处理」的正确文案，避免被通用文案误导成「去任务中心查进度」。
        errorMsg = config.timeoutMessage || t('请求处理时间较长，请稍后查看任务进度')
      } else {
        errorMsg = t('无法连接到服务器')
      }
    }
    
    if (!config.silentError && !isDataSyncDisabledMessage(errorMsg)) {
      message.error(errorMsg)
    }
    error.message = errorMsg
    return Promise.reject(error)
  }
)

/**
 * GET 并发去重 + 短缓存（用户 2026-10-21："页面刷新后过一会儿卡几秒 / 很多重复请求"）。
 *
 * 大项目首屏会有多个面板/后台预热同时请求同一份元数据（layout / coverage / jobs /
 * files / conversations…），每个都 20~30s 时并发堆积会明显拖慢页面。这里在 axios 入口处：
 *  · 相同 GET（url+params）并发时只发一次，共享同一个 Promise；
 *  · 8s 内重复 GET 直接复用响应；
 *  · 任何写请求成功、或收到业务刷新事件时清空缓存，保证写后读仍是新数据；
 *  · 需要绝对实时可在调用点传 `noCache: true`。
 */
const GET_CACHE_DEFAULT_TTL_MS = 8000
const getResponseCache = new Map<string, { at: number; value: any }>()
const inflightGetRequests = new Map<string, Promise<any>>()

function getRequestCacheKey(config: AxiosRequestConfig): string {
  const params = config.params ? JSON.stringify(config.params) : ''
  // 同 URL 不同 responseType（如 blob 下载）不能共用缓存。
  return `${String(config.url || '')}?${params}#${String(config.responseType || 'json')}`
}

function clearGetResponseCache() {
  getResponseCache.clear()
}

export function invalidateRequestCache() {
  clearGetResponseCache()
}

if (typeof window !== 'undefined') {
  // AI/后台写入的刷新信号：下一次读必须重新取，不能吃 8s 缓存。
  window.addEventListener('harness:business-refresh', clearGetResponseCache)
  // 项目数据刷新中枢的聚合事件（utils/projectDataRefresh.js）
  window.addEventListener('datagov:project-data-refresh', clearGetResponseCache)
}

// The fused module boots a whole application before the first menu appears.
// Reads that no first screen needs wait for idle instead of competing with the
// render; they still run, just after the shell is on screen.
const FUSION_SHELL = true
const BOOT_DEFERRED_PATTERNS = [
  /\/v1\/notification-center\//,
  /\/v1\/notifications\/unread-count/,
  /\/v1\/notifications\/preferences/,
  /\/v1\/task-center\/panel/,
  /\/v1\/quality\/findings\/summary/,
  /\/v1\/knowledge\/(?:objects|terms|rules|relations|flows|questions|canonical-entities|extraction-jobs)/,
  /\/v1\/ontology\/workbench-check-activity/,
  /\/v1\/file-onboarding\/jobs/,
  /\/v1\/data-access\/changes/,
  /\/system\/browser-diagnostics/,
]
const bootStartedAt = typeof performance !== 'undefined' ? performance.now() : 0

function deferDuringBoot(config: AppAxiosRequestConfig): boolean {
  if (!FUSION_SHELL || (config as any).__bootDeferred) return false
  if (String(config?.method || 'get').toLowerCase() !== 'get') return false
  if (performance.now() - bootStartedAt > 3000) return false
  const url = String(config?.url || '')
  return BOOT_DEFERRED_PATTERNS.some(pattern => pattern.test(url))
}

function whenIdle(): Promise<void> {
  return new Promise<void>((resolve) => {
    const idle = (window as any).requestIdleCallback
    if (typeof idle === 'function') idle(() => resolve(), { timeout: 900 })
    else window.setTimeout(resolve, 300)
  })
}
const rawAxiosRequest = service.request.bind(service)
function cachedServiceRequest(config: AppAxiosRequestConfig): Promise<any> {
  if (deferDuringBoot(config)) {
    return whenIdle().then(() => cachedServiceRequest({ ...config, __bootDeferred: true } as AppAxiosRequestConfig))
  }
  const method = String(config?.method || 'get').toLowerCase()
  if (method !== 'get') {
    // 写成功即失效读缓存；失败也失效一次，避免写失败后仍返回旧读缓存造成"看起来成功了"。
    return rawAxiosRequest(config).finally(clearGetResponseCache)
  }
  if (config?.noCache) {
    return rawAxiosRequest(config)
  }
  const key = getRequestCacheKey(config)
  const ttl = Number.isFinite(Number(config?.cacheTtlMs))
    ? Math.max(0, Number(config.cacheTtlMs))
    : GET_CACHE_DEFAULT_TTL_MS
  if (ttl > 0) {
    const cached = getResponseCache.get(key)
    if (cached && Date.now() - cached.at < ttl) {
      return Promise.resolve(cached.value)
    }
  }
  if (inflightGetRequests.has(key)) {
    return inflightGetRequests.get(key) as Promise<any>
  }
  const requestPromise = rawAxiosRequest(config)
    .then((value) => {
      if (ttl > 0) getResponseCache.set(key, { at: Date.now(), value })
      return value
    })
    .finally(() => {
      inflightGetRequests.delete(key)
    })
  inflightGetRequests.set(key, requestPromise)
  return requestPromise
}
service.request = cachedServiceRequest as typeof service.request

/**
 * 默认导出保持"可调用 + .get/.post"两种用法，但都走缓存包装。
 * ⚠️ axios 实例本身被 bind 到原始 request，直接 `export default service` 时
 * `request({...})` 会绕过 service.request 的包装；这里显式包一层，两个入口一致。
 */
const requestClient: any = (config: AppAxiosRequestConfig) => cachedServiceRequest(config)
requestClient.request = cachedServiceRequest
requestClient.get = (url: string, config: AppAxiosRequestConfig = {}) => cachedServiceRequest({ ...config, url, method: 'get' })
requestClient.delete = (url: string, config: AppAxiosRequestConfig = {}) => cachedServiceRequest({ ...config, url, method: 'delete' })
requestClient.head = (url: string, config: AppAxiosRequestConfig = {}) => cachedServiceRequest({ ...config, url, method: 'head' })
requestClient.options = (url: string, config: AppAxiosRequestConfig = {}) => cachedServiceRequest({ ...config, url, method: 'options' })
requestClient.post = (url: string, data?: any, config: AppAxiosRequestConfig = {}) => cachedServiceRequest({ ...config, url, method: 'post', data })
requestClient.put = (url: string, data?: any, config: AppAxiosRequestConfig = {}) => cachedServiceRequest({ ...config, url, method: 'put', data })
requestClient.patch = (url: string, data?: any, config: AppAxiosRequestConfig = {}) => cachedServiceRequest({ ...config, url, method: 'patch', data })
requestClient.defaults = service.defaults
requestClient.interceptors = service.interceptors
requestClient.create = service.create.bind(service)

// 导出请求方法
export default requestClient

// 导出通用请求方法
export function request<T = any>(config: AppAxiosRequestConfig): Promise<T> {
  return cachedServiceRequest(config)
}

export function get<T = any>(url: string, config?: AppAxiosRequestConfig): Promise<T> {
  return service.get(url, config)
}

export function post<T = any>(url: string, data?: any, config?: AppAxiosRequestConfig): Promise<T> {
  return service.post(url, data, config)
}

export function put<T = any>(url: string, data?: any, config?: AppAxiosRequestConfig): Promise<T> {
  return service.put(url, data, config)
}

export function del<T = any>(url: string, config?: AppAxiosRequestConfig): Promise<T> {
  return service.delete(url, config)
}

export function patch<T = any>(url: string, data?: any, config?: AppAxiosRequestConfig): Promise<T> {
  return service.patch(url, data, config)
}

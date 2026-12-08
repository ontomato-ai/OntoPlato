/**
 * Axios 请求封装 - 支持 Bearer Token 认证
 */

import axios from 'axios'
import type { AxiosRequestConfig, AxiosResponse } from 'axios'
import { message } from 'ant-design-vue'
import {
  applyProjectRequestContext,
  applyPluginRuntimeContextHeader,
  buildPluginRuntimeContextUrl,
} from './projectRequestContext.js'

export interface AppAxiosRequestConfig extends AxiosRequestConfig {
  silentError?: boolean
  silentBusinessError?: boolean
  projectId?: string | number | null
}

export function formatApiErrorDetail(detail: unknown, fallback = '请求失败'): string {
  if (typeof detail === 'string' && detail.trim()) return detail.trim()
  if (!detail || typeof detail !== 'object') return fallback
  const payload = detail as Record<string, any>
  const summaryMessage = String(payload.blocker_summary?.user_message || '').trim()
  if (summaryMessage) return summaryMessage
  const messageText = String(payload.message || payload.detail || '').trim()
  const blockerReasons = Array.isArray(payload.blockers)
    ? payload.blockers
      .map((item: any) => String(item?.reason || '').trim())
      .filter(Boolean)
    : []
  const uniqueReasons = [...new Set(blockerReasons)]
  const compactMessage = [...new Set(messageText.split('；').map(item => item.trim()).filter(Boolean))].join('；')
  const suffix = uniqueReasons.filter(reason => !compactMessage.includes(reason)).join('；')
  return [compactMessage, suffix].filter(Boolean).join('；') || fallback
}

// 创建 axios 实例
const service = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api',
  timeout: 30000
})

// 请求拦截器
service.interceptors.request.use(
  (config: AppAxiosRequestConfig) => {
    // 从 localStorage 获取 token
    const token = sessionStorage.getItem('standaloneAccessToken') || localStorage.getItem('accessToken')
    
    // 添加认证 token
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
    
    const projectId = applyProjectRequestContext(config, window.location)
    const contextUrl = buildPluginRuntimeContextUrl(projectId, window.location)
    applyPluginRuntimeContextHeader(config.headers, contextUrl)
    
    return config
  },
  (error) => {
    console.error('请求错误:', error)
    return Promise.reject(error)
  }
)

// 响应拦截器
service.interceptors.response.use(
  (response: AxiosResponse) => {
    const res = response.data
    const config = (response.config || {}) as AppAxiosRequestConfig
    
    // 如果响应不是标准格式，直接返回
    if (!res.hasOwnProperty('code') && !res.hasOwnProperty('success')) {
      return res
    }
    
    // 处理错误码（201/202 也表示成功）
    if (res.code !== 200 && res.code !== 201 && res.code !== 202 && res.code !== 0 && res.success !== true) {
      const errorMsg = res.message || res.msg || '请求失败'
      if (!config.silentBusinessError && !config.silentError) {
        message.error(errorMsg)
      }
      
      // 401: 未授权，可能是 token 过期
      if (res.code === 401) {
        console.warn('API returned 401, will attempt token refresh')
      }
      
      return Promise.reject(new Error(errorMsg))
    }
    
    // 标准格式成功：返回 data 字段（如果存在），否则返回整个响应
    if (res.hasOwnProperty('data')) {
      return res.data
    }
    return res
  },
  async (error) => {
    const config = (error.config || {}) as AppAxiosRequestConfig
    if (!config.silentError) {
      console.error('响应错误:', error)
    }
    
    // 处理 401 错误 - 尝试刷新 token
    if (error.response?.status === 401) {
      const refreshToken = localStorage.getItem('refreshToken')
      
      if (refreshToken && !error.config._retry) {
        error.config._retry = true
        
        try {
          // 尝试刷新 token
          const refreshResponse = await axios.post(
            `${import.meta.env.VITE_API_BASE_URL || '/api'}/v1/auth/refresh`,
            { refresh_token: refreshToken },
            { headers: { 'Content-Type': 'application/json' } }
          )
          
          if (refreshResponse.data.access_token) {
            // 保存新 token
            localStorage.setItem('accessToken', refreshResponse.data.access_token)
            localStorage.setItem('refreshToken', refreshResponse.data.refresh_token)
            
            // 重试原请求
            error.config.headers.Authorization = `Bearer ${refreshResponse.data.access_token}`
            return service(error.config)
          }
        } catch (refreshError) {
          console.error('Token refresh failed:', refreshError)
          // 刷新失败时，先不立即清除登录信息
          // 可能是临时网络问题或后端服务异常
          // 保持当前登录状态，让用户继续使用
          // 只有当后续请求持续 401 时才跳转登录
        }
      }
    }
    
    let errorMsg = '网络错误，请稍后重试'
    
    if (error.response) {
      // 优先使用后端返回的 detail 字段
      const detail = error.response.data?.detail || error.response.data?.message
      const detailMessage = formatApiErrorDetail(detail, '')
      
      switch (error.response.status) {
        case 400:
          errorMsg = detailMessage || '请求参数错误'
          break
        case 401:
          errorMsg = detailMessage || '未授权，请重新登录'
          break
        case 403:
          errorMsg = detailMessage || '拒绝访问'
          break
        case 404:
          errorMsg = detailMessage || '请求的资源不存在'
          break
        case 409:
          errorMsg = detailMessage || '资源冲突'
          break
        case 422:
          errorMsg = detailMessage || '请求参数校验失败'
          break
        case 500:
          errorMsg = detailMessage || '服务器内部错误'
          break
        default:
          errorMsg = detailMessage || errorMsg
      }
    } else if (error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT') {
      errorMsg = '请求处理超时，服务器可能仍在执行，请稍后查看结果或重试'
    } else if (error.request) {
      errorMsg = '无法连接到服务器'
    }
    
    if (!config.silentError) {
      message.error(errorMsg)
    }
    error.apiDetail = error.response?.data?.detail || null
    error.message = errorMsg
    return Promise.reject(error)
  }
)

// 导出请求方法
export default service

// 导出通用请求方法
export function request<T = any>(config: AppAxiosRequestConfig): Promise<T> {
  return service(config)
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

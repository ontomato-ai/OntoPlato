# 前端 API 规范 · STANDARDS.md

||| 字段 | 内容 |
||| --- | --- |
||| **文档标题** | 前端 API 调用规范 |
||| **版本** | v1.1 |
||| **日期** | 2026-07-22 |
||| **依赖** | `frontend/src/utils/request.ts`, `frontend/src/api/index.js` |

---

## 1. 概述

本文档定义前端所有 HTTP 请求的封装规范，确保前后端联调的一致性。

### 核心原则

- **所有请求必须通过 `request.ts` 封装器**，禁止绕过
- **所有 API 方法必须定义在 `api/index.js`**，禁止在组件中硬编码 URL
- **参数使用 snake_case** 传给后端
- **异步任务必须处理进度**，不设固定超时

---

## 2. request.ts 封装规范

### 2.1 必须实现的功能

```typescript
// frontend/src/utils/request.ts

import axios from 'axios'
import { message } from 'ant-design-vue'
import { applyProjectRequestContext } from '../utils/projectRequestContext.js'

const service = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api',
  timeout: 30000
})

// ========== 请求拦截器 ==========

service.interceptors.request.use((config) => {
  // 1. 注入 Bearer Token
  const token = localStorage.getItem('accessToken')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }

  // 2. 从请求自身或当前标签页 URL 注入项目上下文
  applyProjectRequestContext(config, window.location)

  // 3. 注入请求 ID（链路追踪）
  config.headers['X-Request-ID'] = crypto.randomUUID()

  return config
})

// ========== 响应拦截器 ==========

service.interceptors.response.use(
  (response) => {
    const res = response.data

    // 兼容：无 code 字段视为成功（旧接口兼容）
    if (res.code === undefined && res.success === undefined) {
      return res
    }

    // 标准化判断：code=200 或 success=true
    const isSuccess = (res.code >= 200 && res.code < 300) || res.success === true

    if (!isSuccess) {
      const errorMsg = res.message || res.msg || '请求失败'
      message.error(errorMsg)

      // 401 → 跳转登录
      if (res.code === 401) {
        localStorage.removeItem('accessToken')
        localStorage.removeItem('refreshToken')
        localStorage.removeItem('userInfo')
        window.location.href = '/login'
      }

      return Promise.reject(new Error(errorMsg))
    }

    return res
  },

  // Axios 错误拦截
  async (error) => {
    const originalRequest = error.config

    // 401 且未重试过 → 尝试刷新 Token
    if (error.response?.status === 401 && !originalRequest._retry) {
      originalRequest._retry = true

      const refreshToken = localStorage.getItem('refreshToken')
      if (refreshToken) {
        try {
          const { data } = await axios.post(
            `${import.meta.env.VITE_API_BASE_URL || '/api'}/v1/auth/refresh`,
            { refresh_token: refreshToken },
            { headers: { 'Content-Type': 'application/json' } }
          )

          if (data.access_token) {
            localStorage.setItem('accessToken', data.access_token)
            localStorage.setItem('refreshToken', data.refresh_token)

            // 重试原请求
            originalRequest.headers.Authorization = `Bearer ${data.access_token}`
            return service(originalRequest)
          }
        } catch (refreshError) {
          // 刷新失败，跳转登录
          localStorage.removeItem('accessToken')
          localStorage.removeItem('refreshToken')
          localStorage.removeItem('userInfo')
          window.location.href = '/login'
          return Promise.reject(refreshError)
        }
      }
    }

    // 其他错误
    let errorMsg = '网络错误，请稍后重试'
    if (error.response) {
      switch (error.response.status) {
        case 400:  errorMsg = error.response.data?.message || '请求参数错误'; break
        case 401:  errorMsg = '未授权，请重新登录'; break
        case 403:  errorMsg = '拒绝访问'; break
        case 404:  errorMsg = '请求的资源不存在'; break
        case 422:  errorMsg = '数据验证失败'; break
        case 429:  errorMsg = '请求过于频繁，请稍后重试'; break
        case 500:  errorMsg = '服务器内部错误'; break
        case 502:  errorMsg = '网关错误'; break
        case 503:  errorMsg = '服务不可用'; break
        default:   errorMsg = error.response.data?.message || errorMsg
      }
    } else if (error.request) {
      errorMsg = '无法连接到服务器'
    }

    message.error(errorMsg)
    return Promise.reject(error)
  }
)

export default service

// 导出通用请求方法
export function request<T = any>(config: AxiosRequestConfig): Promise<T> {
  return service(config)
}

export function get<T = any>(url: string, config?: AxiosRequestConfig): Promise<T> {
  return service.get(url, config)
}

export function post<T = any>(url: string, data?: any, config?: AxiosRequestConfig): Promise<T> {
  return service.post(url, data, config)
}

export function put<T = any>(url: string, data?: any, config?: AxiosRequestConfig): Promise<T> {
  return service.put(url, data, config)
}

export function del<T = any>(url: string, config?: AxiosRequestConfig): Promise<T> {
  return service.delete(url, config)
}
```

项目上下文必须遵守以下规则：

- 项目上下文只由当前项目路由或显式请求参数建立，禁止持久化或读取 `localStorage.currentProjectId`。
- 项目级 API 应在 query、body 或 URL 继续传递后端契约要求的项目 ID，并在 Axios 配置中显式传入 `projectId`。
- 请求级项目来源不一致时必须在发网前报错；只有请求自身不含项目 ID 时，才允许从当前标签页 URL 兜底解析。
- 401 重试必须复用首次解析后保存在请求配置中的 `projectId`，不能重新读取共享状态推断项目。

```javascript
getOverview: (projectId) => request({
  url: '/v1/application/overview',
  method: 'GET',
  projectId,
  params: { project_id: projectId }
})
```

### 2.2 Token 刷新竞态处理

必须防止多个请求同时触发 token 刷新：

```typescript
let isRefreshing = false
let retryQueue: Array<(token: string) => void> = []

// 请求拦截器中
if (isTokenExpiringSoon() && !isRefreshing) {
  isRefreshing = true

  try {
    const { data } = await refreshToken()
    localStorage.setItem('accessToken', data.access_token)

    // 执行所有等待中的请求
    retryQueue.forEach(cb => cb(data.access_token))
    retryQueue = []
  } finally {
    isRefreshing = false
  }
}

// 如果正在刷新，把请求加入队列
if (isRefreshing) {
  return new Promise((resolve) => {
    retryQueue.push((token) => {
      originalRequest.headers.Authorization = `Bearer ${token}`
      resolve(service(originalRequest))
    })
  })
}
```

---

## 3. api/index.js 规范

### 3.1 模块组织

```javascript
// frontend/src/api/index.js

import request from '@/utils/request'

// ========== 按模块分组，每个模块一个对象 ==========

export const auth = { ... }        // 认证
export const projects = { ... }    // 项目管理
export const dataAccess = { ... }  // 数据接入
export const ontology = { ... }     // 本体建模
export const ontology = { ... }     // 本体与字段映射
export const application = { ... }  // 数据同步
export const notifications = { ... } // 通知中心
export const knowledge = { ... }   // 知识提取
export const aiRuntime = { ... }   // Harness Agent 会话
export const skills = { ... }      // Skill 文件资产
export const toolManagement = { ... } // Tool 文件资产
export const rules = { ... }      // 规则
export const dashboard = { ... }   // 仪表盘
export const quality = { ... }     // 质量
export const cdc = { ... }         // CDC
export const users = { ... }       // 用户管理
export const rbac = { ... }        // 权限
export const departments = { ... }  // 部门
export const auditLogs = { ... }   // 审计日志
export const systemSettings = { ... } // 系统设置
export const evolution = { ... }   // 任务反馈采集
export const modelLibrary = { ... } // 模型库
export const businessQuestion = { ... } // 业务问题

// ========== 默认导出（命名空间访问） ==========
export default {
  auth,
  projects,
  platform,
  dataAccess,
  modelingInputs,
  files,
  ontology,
  aiRuntime,
  aiQuickTasks,
  helpDocs,
  ontology,
  application,
  notifications,
  taskCenter,
  knowledge,
  rules,
  jsonrule,
  dashboard,
  quality,
  cdc,
  users,
  rbac,
  departments,
  auditLogs,
  systemSettings,
  skills,
  toolManagement,
  aiGovernanceDebug,
  evolution,
  modelLibrary,
  businessQuestion,
}
```

### 3.2 方法命名规范

| 操作 | 方法名 | 示例 |
| --- | --- | --- |
| 查询列表 | `list{资源名}` | `listProjects`, `listMembers` |
| 查询单个 | `get{资源名}` | `getProject`, `getTask` |
| 创建 | `create{资源名}` | `createProject`, `createTask` |
| 更新 | `update{资源名}` | `updateProject`, `updateRule` |
| 删除 | `delete{资源名}` | `deleteProject`, `deleteRule` |
| 局部更新 | `patch{资源名}` | `patchProject` |
| 执行动作 | `start{任务名}` | `startModeling`, `startTask` |
| 停止动作 | `stop{任务名}` | `stopTask` |
| 列表 + 分页 | `list{资源名}` + `params` | `listProjects({ page: 1, page_size: 20 })` |

### 3.3 方法定义模板

```javascript
// 标准 CRUD 方法
export const resources = {
  // 列表（支持分页和筛选）
  list: (params) => request({
    url: '/v1/resources',
    method: 'GET',
    params  // 传给后端：page, page_size, status 等
  }),

  // 获取单个
  get: (id) => request({
    url: `/v1/resources/${id}`,
    method: 'GET'
  }),

  // 创建
  create: (data) => request({
    url: '/v1/resources',
    method: 'POST',
    data  // body 中传参，全部使用 snake_case
  }),

  // 全量更新
  update: (id, data) => request({
    url: `/v1/resources/${id}`,
    method: 'PUT',
    data
  }),

  // 删除
  delete: (id) => request({
    url: `/v1/resources/${id}`,
    method: 'DELETE'
  }),

  // 嵌套资源
  getRelated: (resourceId, relatedId) => request({
    url: `/v1/resources/${resourceId}/related/${relatedId}`,
    method: 'GET'
  }),

  addRelated: (resourceId, data) => request({
    url: `/v1/resources/${resourceId}/related`,
    method: 'POST',
    data
  }),

  removeRelated: (resourceId, relatedId) => request({
    url: `/v1/resources/${resourceId}/related/${relatedId}`,
    method: 'DELETE'
  }),
}
```

### 3.4 参数传递规范

```javascript
// ✅ 正确：URL 参数用 params，body 参数用 data
export const projects = {
  list: (params) => request({
    url: '/v1/projects',
    method: 'GET',
    params  // query string: ?page=1&page_size=20
  }),

  get: (projectId) => request({
    url: `/v1/projects/${projectId}`,
    method: 'GET'  // projectId 在 URL 中，不是 params
  }),

  create: (data) => request({
    url: '/v1/projects',
    method: 'POST',
    data  // JSON body
  }),
}

// ✅ 正确：参数全部 snake_case
api.projects.list({
  page: 1,
  page_size: 20,
  status: 'active',
  sort_by: 'created_at',
  order: 'desc'
})

// ❌ 错误：camelCase 参数
api.projects.list({
  page: 1,
  pageSize: 20,    // ❌ camelCase
  projectId: 1     // ❌ camelCase
})
```

### 3.5 异步任务调用规范

```javascript
// ✅ 正确：启动任务后立即处理响应
export const ontology = {
  // 启动本体生成（异步，返回 task_id）
  startModeling: (projectId, datasourceIds) => request({
    url: '/v1/ontology/generate',
    method: 'POST',
    data: {
      project_id: projectId,
      datasource_ids: datasourceIds
    }
    // ❌ 不要设置 timeout
  }),

  // 查询任务状态
  getModelingStatus: (taskId) => request({
    url: `/v1/ontology/tasks/${taskId}`,
    method: 'GET'
  }),
}

// ❌ 错误：在 API 层面处理轮询
export const ontology = {
  startModeling: async (projectId, datasourceIds) => {
    const { data } = await request({ ... })
    // ❌ 不要在这里写轮询逻辑，应该在组件或 store 中处理
    while (data.status === 'running') {
      await sleep(2000)
      const status = await request({ ... })
    }
    return status
  }
}
```

---

## 4. 组件中的使用规范

### 4.1 标准调用

```vue
<script setup>
import api from '@/api'
import { ref } from 'vue'

const projects = ref([])
const loading = ref(false)

async function loadProjects() {
  loading.value = true
  try {
    // ✅ 正确：通过 api 命名空间
    const res = await api.projects.list({ page: 1, page_size: 20 })
    projects.value = res.data?.items || []
  } finally {
    loading.value = false
  }
}
</script>
```

### 4.2 异步任务 + 轮询

```vue
<script setup>
import api from '@/api'
import { ref } from 'vue'

const taskId = ref(null)
const taskStatus = ref('pending')
const progress = ref(0)

async function startModeling() {
  // 1. 启动任务
  const res = await api.ontology.startModeling(projectId.value, datasourceIds.value)
  // res.data = { task_id: "task_001", status: "running" }
  taskId.value = res.data.task_id
  taskStatus.value = res.data.status

  // 2. 启动轮询
  pollTaskStatus()
}

async function pollTaskStatus() {
  while (taskStatus.value === 'running' || taskStatus.value === 'pending') {
    await sleep(2000)

    try {
      const res = await api.ontology.getModelingStatus(taskId.value)
      taskStatus.value = res.data.status
      progress.value = res.data.progress || 0

      if (taskStatus.value === 'completed') {
        message.success('本体生成完成')
        break
      } else if (taskStatus.value === 'failed') {
        message.error(res.data.error || '任务失败')
        break
      }
    } catch (e) {
      // 超时或网络错误
      message.error('获取任务状态失败')
      break
    }
  }
}
</script>
```

### 4.3 WebSocket 监听任务进度

```vue
<script setup>
import { ref, onMounted, onUnmounted } from 'vue'
import api from '@/api'

const ws = ref(null)
const progress = ref(0)

function connectWebSocket(taskId) {
  const token = localStorage.getItem('accessToken')
  const wsUrl = `${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}/api/v1/ws/${currentProjectId.value}?token=${token}`

  ws.value = new WebSocket(wsUrl)

  ws.value.onopen = () => {
    ws.value.send(JSON.stringify({
      type: 'subscribe',
      channels: ['task_progress'],
      task_id: taskId
    }))
  }

  ws.value.onmessage = (event) => {
    const msg = JSON.parse(event.data)
    if (msg.type === 'task_progress' && msg.data?.task_id === taskId) {
      progress.value = msg.data.progress
      if (msg.data.status === 'completed') {
        message.success('任务完成')
      }
    }
  }

  ws.value.onclose = () => {
    // 断线重连
    setTimeout(() => connectWebSocket(taskId), 3000)
  }
}

onUnmounted(() => {
  ws.value?.close()
})
</script>
```

### 4.4 文件上传

```vue
<script setup>
import api from '@/api'

async function handleUpload(file) {
  // 统一使用 api.files.upload。超过 768 KiB 时由 API 层自动走
  // /v1/files/chunked/*，避免经过常见 1 MiB 网关限制。
  return api.files.upload(projectId, file, {
    module: 'data_access',
    entity_type: 'datasource',
  })
}
</script>
```

---

## 5. Store 中的使用规范

Pinia Store 是调用 API 的推荐场所，但**不要在 Store 中处理 UI 逻辑**（如 message 提示、路由跳转）。

```javascript
// frontend/src/stores/project.js
import { defineStore } from 'pinia'
import api from '@/api'

export const useProjectStore = defineStore('project', {
  state: () => ({
    projects: [],
    currentProject: null,
    loading: false,
  }),

  actions: {
    async fetchProjects(params = {}) {
      this.loading = true
      try {
        const res = await api.projects.list(params)
        this.projects = res.data?.items || []
        return this.projects
      } finally {
        this.loading = false
      }
    },

    async createProject(data) {
      const res = await api.projects.create(data)
      // 后端返回 201，res.data 包含新建的项目
      const project = res.data
      this.projects.unshift(project)
      return project
    },

    async deleteProject(id) {
      await api.projects.delete(id)
      this.projects = this.projects.filter(p => p.id !== id)
    },
  },
})
```

---

## 6. 错误处理规范

### 6.1 统一错误处理

所有 API 调用错误通过 `request.ts` 的响应拦截器统一处理，但组件中仍可进行精细化处理：

```javascript
async function deleteProject(id) {
  try {
    await api.projects.delete(id)
    // 通用错误已由 request.ts 拦截器处理
    // 但组件内可以处理业务特有的成功逻辑
    message.success('删除成功')
    await fetchProjects()  // 刷新列表
  } catch (error) {
    // 精细化处理（可选）
    // 大部分错误已由 request.ts 显示
    if (error.response?.data?.code === 409) {
      // 资源冲突（如有关联数据无法删除）
      Modal.confirm({
        title: '无法删除',
        content: '该项目存在关联数据，是否强制删除？',
      })
    }
  }
}
```

### 6.2 错误码映射

| 后端 code | 前端行为 |
| --- | --- |
| 200 | 默认成功（已在拦截器处理） |
| 201 | 默认成功 |
| 400 | 拦截器显示 message，组件可精细处理 |
| 401 | 拦截器刷新 token 或跳转登录 |
| 403 | 拦截器显示"无权限"，组件可精细处理 |
| 404 | 拦截器显示"资源不存在" |
| 409 | 组件精细处理（冲突提示） |
| 422 | 拦截器显示验证错误，组件可提取字段错误 |
| 429 | 拦截器显示"请求频繁" |
| 500/502/503 | 拦截器显示"服务器错误" |

---

## 7. 类型定义规范

使用 TypeScript 时，在 `frontend/src/api/types.ts` 中定义 API 响应类型：

```typescript
// frontend/src/api/types.ts

// ========== 通用 ==========
export interface PageResult<T> {
  total: number
  page: number
  page_size: number
  items: T[]
}

export interface ApiResponse<T> {
  code: number
  message: string
  data: T | null
  error?: {
    code: string
    field?: string
    detail?: string
  }
}

// ========== 认证 ==========
export interface LoginResponse {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
  user: UserInfo
}

export interface UserInfo {
  id: number
  username: string
  email: string
  full_name: string
  role: string
  is_active: boolean
  is_superuser: boolean
  created_at: string
}

// ========== 项目 ==========
export interface Project {
  id: number
  name: string
  description: string
  status: 'active' | 'draft' | 'archived'
  created_at: string
  updated_at: string
}

// ========== 异步任务 ==========
export interface TaskStatus {
  task_id: string
  status: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled'
  progress: number
  message?: string
  current_step?: string
  total_steps?: number
  started_at?: string
  completed_at?: string
  error?: string
}
```

---

*文档路径：`frontend/src/api/STANDARDS.md`*
*创建日期：2026-04-22*

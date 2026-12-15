import { browserStorage as localStorage } from '@/utils/browserStorage.js'
import { isStoredAccessTokenCurrent } from '@/utils/storedAccessToken.js'
import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import api from '@/api'
import { useAuthzStore } from '@/stores/authz'
import { useProjectStore } from '@/stores/project'
import { createAsyncTtlCache } from '@/utils/trailingRefreshCoordinator.js'

const AUTH_ROUTE_CACHE_TTL_MS = 30_000

export const useUserStore = defineStore('user', () => {
  const userInfo = ref(null)
  const token = ref(null)
  const refreshToken = ref(null)
  const authzStore = useAuthzStore()
  const authRouteCache = createAsyncTtlCache({ ttlMs: AUTH_ROUTE_CACHE_TTL_MS })
  const isLoggedIn = computed(() => !!token.value)
  const isSuperuser = computed(() => !!userInfo.value?.is_superuser)

  const authRouteCacheKey = () => [
    userInfo.value?.id || 'anonymous',
    userInfo.value?.token_version || 0,
    String(token.value || '').slice(-16),
  ].join(':')

  const normalizeUser = (payload) => {
    if (!payload) return null
    return {
      id: payload.id,
      username: payload.username,
      name: payload.full_name || payload.username,
      full_name: payload.full_name || payload.username,
      role: payload.role || 'viewer',
      email: payload.email,
      status: payload.status || 'active',
      must_change_password: payload.must_change_password ?? false,
      department_id: payload.department_id ?? null,
      token_version: payload.token_version ?? 1,
      last_login_at: payload.last_login_at || null,
      is_superuser: payload.is_superuser ?? false,
      avatar: null,
    }
  }

  const persistAuth = () => {
    if (refreshToken.value) {
      localStorage.setItem('refreshToken', refreshToken.value)
    } else {
      localStorage.removeItem('refreshToken')
    }
    // accessToken 最后写入，作为跨标签页认证状态已完整提交的信号。
    if (userInfo.value) {
      localStorage.setItem('userInfo', JSON.stringify(userInfo.value))
    } else {
      localStorage.removeItem('userInfo')
    }
    if (token.value) {
      localStorage.setItem('accessToken', token.value)
    } else {
      localStorage.removeItem('accessToken')
    }
  }

  const clearLocalAuth = () => {
    authRouteCache.invalidate()
    useProjectStore().reset()
    userInfo.value = null
    token.value = null
    refreshToken.value = null
    persistAuth()
    authzStore.clearSnapshot()
  }

  const applyLoginResponse = async (data) => {
    authRouteCache.invalidate()
    useProjectStore().reset()
    authzStore.clearSnapshot()
    token.value = data.access_token
    refreshToken.value = data.refresh_token
    userInfo.value = normalizeUser(data.user)
    persistAuth()
    await authzStore.loadPermissionSnapshot(true)
    authRouteCache.set(authRouteCacheKey(), true)
    return userInfo.value
  }

  /**
   * 构建 API URL - 使用环境变量或默认值
   */
  const buildApiUrl = (path) => {
    const baseUrl = import.meta.env.VITE_API_BASE_URL || '/api'
    return `${baseUrl}${path}`
  }

  /**
   * 用户登录 - 使用原始 fetch（登录时无 token，无法走 request.ts 拦截器）
   */
  const login = async (username, password) => {
    const data = await api.auth.login(username, password)
    return applyLoginResponse(data)
  }

  /**
   * 刷新访问令牌 - 使用原始 fetch（无有效 token 时调用）
   */
  const refreshAccessToken = async () => {
    if (!refreshToken.value) {
      throw new Error('No refresh token')
    }

    const res = await fetch(buildApiUrl('/v1/auth/refresh'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: refreshToken.value })
    })

    if (!res.ok) {
      // refresh token 失败，清理状态
      logout()
      throw new Error('Token refresh failed')
    }

    const data = await res.json()

    token.value = data.access_token
    refreshToken.value = data.refresh_token
    authRouteCache.invalidate()
    persistAuth()

    return token.value
  }

  /**
   * 获取当前用户信息 - 使用 api.auth.getMe()（走 request.ts 拦截器，自动处理 401）
   */
  const fetchCurrentUser = async () => {
    if (!token.value) return null

    try {
      const res = await api.auth.getMe()
      userInfo.value = normalizeUser(res)
      persistAuth()
      return userInfo.value
    } catch (error) {
      console.error('Fetch current user failed:', error)
      return null
    }
  }

  /**
   * 清空本地登录态（**不调用登出接口**）。
   * 用于服务端已经让当前 token 失效的场景，例如本人修改密码后 token_version 被 bump。
   */
  const clearSession = () => {
    clearLocalAuth()
  }

  /**
   * 更新当前用户可自助维护的资料（目前仅姓名）。
   * 成功后就地刷新 userInfo，顶栏用户名、账户页等依赖处一起更新。
   */
  const updateProfile = async (payload) => {
    const updated = await api.auth.updateProfile(payload)
    userInfo.value = normalizeUser(updated)
    persistAuth()
    return userInfo.value
  }

  /**
   * 登出 - 使用 api.auth.logout()
   */
  const logout = async () => {
    try {
      if (token.value) {
        await api.auth.logout().catch(() => {})
      }
    } finally {
      clearLocalAuth()
    }
  }

  /**
   * 初始化用户状态 - 从 localStorage 恢复
   */
  const initUser = () => {
    const storedToken = localStorage.getItem('accessToken')
    const storedRefreshToken = localStorage.getItem('refreshToken')
    const storedUserInfo = localStorage.getItem('userInfo')

    if (!storedToken) {
      if (
        token.value || refreshToken.value || userInfo.value
        || localStorage.getItem('permissionSnapshot')
        || localStorage.getItem('currentProjectId')
      ) {
        clearLocalAuth()
      }
      return
    }

    // 缓存令牌不代表已通过认证；损坏/缺失 exp 的令牌也不能恢复成登录态。
    if (!isStoredAccessTokenCurrent(storedToken)) {
      clearLocalAuth()
      return
    }
    token.value = storedToken

    const previousUserId = userInfo.value?.id
    let nextUserInfo = null
    if (storedUserInfo) {
      try {
        nextUserInfo = normalizeUser(JSON.parse(storedUserInfo))
      } catch {
        localStorage.removeItem('userInfo')
      }
    }

    if (
      previousUserId !== null
      && previousUserId !== undefined
      && String(previousUserId) !== String(nextUserInfo?.id ?? '')
    ) {
      authRouteCache.invalidate()
      useProjectStore().reset()
      authzStore.clearSnapshot()
    }

    refreshToken.value = storedRefreshToken || null
    userInfo.value = nextUserInfo
    authzStore.initAuthz(userInfo.value?.id)
  }

  /**
   * 检查登录状态并刷新用户信息
   */
  const checkAuth = async ({ force = false } = {}) => {
    if (!token.value) return false
    return authRouteCache.get(authRouteCacheKey(), async () => {
      const currentUser = await fetchCurrentUser()
      if (!currentUser) {
        authzStore.clearSnapshot()
        throw new Error('Authentication check failed')
      }
      await authzStore.loadPermissionSnapshot(true)
      return true
    }, { force })
  }

  const hasSystemPermission = (permissionCode) => authzStore.hasSystemPermission(permissionCode)
  const hasProjectPermission = (projectId, permissionCode) => authzStore.hasProjectPermission(projectId, permissionCode)
  const canModifyChangeStrategy = (projectId) => (
    isSuperuser.value ||
    authzStore.hasProjectPermission(projectId, 'project.edit') ||
    authzStore.hasProjectPermission(projectId, 'project.role.assign')
  )
  const canManageMembers = (projectId) => (
    isSuperuser.value ||
    authzStore.hasProjectPermission(projectId, 'project.member.manage')
  )
  return {
    userInfo,
    token,
    refreshToken,
    isLoggedIn,
    isSuperuser,
    login,
    logout,
    clearSession,
    updateProfile,
    initUser,
    applyLoginResponse,
    fetchCurrentUser,
    refreshAccessToken,
    checkAuth,
    hasSystemPermission,
    hasProjectPermission,
    canModifyChangeStrategy,
    canManageMembers,
  }
})


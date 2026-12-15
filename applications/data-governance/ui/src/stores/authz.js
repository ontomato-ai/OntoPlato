import { browserStorage as localStorage } from '@/utils/browserStorage.js'
import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import api from '@/api'
import { t } from '@/i18n'


function normalizeIdentity(value) {
  if (value === null || value === undefined || value === '') return null
  return String(value)
}

export const useAuthzStore = defineStore('authz', () => {
  const snapshot = ref(null)
  const initialized = ref(false)
  const loading = ref(false)
  let sessionVersion = 0
  let loadPromise = null
  let loadPromiseVersion = -1

  const currentUser = computed(() => snapshot.value?.current_user || null)
  // 唯一超管口径（与后端 AuthorizationService.has_permission 的 user.is_superuser 豁免一致）：
  // 全站权限判定统一走 isSuperuser 旁路，禁止再用 hasSystemPermission('system.user.manage') 做代理。
  const isSuperuser = computed(() => Boolean(snapshot.value?.current_user?.is_superuser))
  const systemPermissions = computed(() => new Set(snapshot.value?.system_permissions || []))
  const projectPermissions = computed(() => snapshot.value?.project_permissions || {})
  const domainPermissions = computed(() => snapshot.value?.domain_permissions || {})

  const setSnapshot = (data) => {
    snapshot.value = data || null
    initialized.value = true
    if (data) {
      localStorage.setItem('permissionSnapshot', JSON.stringify(data))
    } else {
      localStorage.removeItem('permissionSnapshot')
    }
  }

  const snapshotBelongsToUser = (expectedUserId) => {
    const expected = normalizeIdentity(expectedUserId)
    if (!expected) return true
    return normalizeIdentity(snapshot.value?.current_user?.id) === expected
  }

  const initAuthz = (expectedUserId = null) => {
    if (initialized.value) return
    const stored = localStorage.getItem('permissionSnapshot')
    if (!stored) {
      initialized.value = true
      return
    }
    try {
      snapshot.value = JSON.parse(stored)
      if (!snapshotBelongsToUser(expectedUserId)) {
        snapshot.value = null
        localStorage.removeItem('permissionSnapshot')
      }
    } catch {
      snapshot.value = null
      localStorage.removeItem('permissionSnapshot')
    } finally {
      initialized.value = true
    }
  }

  const clearSnapshot = () => {
    sessionVersion += 1
    loadPromise = null
    loadPromiseVersion = -1
    snapshot.value = null
    initialized.value = true
    loading.value = false
    localStorage.removeItem('permissionSnapshot')
  }

  const loadPermissionSnapshot = async (force = false) => {
    if (!force && snapshot.value) return snapshot.value
    if (loadPromise && loadPromiseVersion === sessionVersion) return loadPromise

    const requestSessionVersion = sessionVersion
    loading.value = true
    const requestPromise = (async () => {
      const data = await api.auth.getPermissionSnapshot()
      if (requestSessionVersion !== sessionVersion) return snapshot.value
      setSnapshot(data)
      return snapshot.value
    })().finally(() => {
      if (loadPromise !== requestPromise) return
      loadPromise = null
      loadPromiseVersion = -1
      if (requestSessionVersion === sessionVersion) loading.value = false
    })
    loadPromise = requestPromise
    loadPromiseVersion = requestSessionVersion
    return requestPromise
  }

  const ensureLoaded = async (expectedUserId = null) => {
    initAuthz(expectedUserId)
    if (snapshot.value && !snapshotBelongsToUser(expectedUserId)) {
      clearSnapshot()
    }
    // 自愈：历史快照缺 current_user（旧版本写入/结构损坏）时强制重拉，
    // 否则超管旁路（current_user.is_superuser）会失效导致按钮误禁用
    if (snapshot.value && !snapshot.value.current_user) {
      clearSnapshot()
    }
    if (!snapshot.value) {
      await loadPermissionSnapshot(true)
    }
    return snapshot.value
  }

  const hasSystemPermission = (permissionCode) => {
    if (isSuperuser.value) return true
    return systemPermissions.value.has(permissionCode)
  }

  const hasProjectPermission = (projectId, permissionCode) => {
    if (!projectId) return false
    if (isSuperuser.value) return true
    const permissions = projectPermissions.value[String(projectId)] || []
    return permissions.includes(permissionCode)
  }

  const hasDomainPermission = (domainId, permissionCode) => {
    if (!domainId) return false
    if (isSuperuser.value) return true
    const permissions = domainPermissions.value[String(domainId)] || []
    return permissions.includes(permissionCode)
  }

  const isProjectMember = (projectId) => {
    if (!projectId) return false
    const projects = snapshot.value?.memberships?.projects || []
    return projects.includes(Number(projectId)) || projects.includes(projectId)
  }

  const getCurrentProjectPermissions = (projectId = null) => {
    if (!projectId) return []
    return projectPermissions.value[String(projectId)] || []
  }

  const getProjectAccessLabel = (projectId = null) => {
    const permissions = getCurrentProjectPermissions(projectId)
    if (isSuperuser.value) return t('超级管理员')
    if (permissions.includes('project.role.assign') || permissions.includes('project.edit')) return t('项目管理员')
    if (permissions.includes('ontology.model.edit')) return t('项目建模师')
    if (permissions.includes('datasource.manage') || permissions.includes('release.target.manage')) return t('项目工程师')
    if (isProjectMember(projectId)) return t('项目成员')
    return t('只读访问')
  }

  return {
    snapshot,
    initialized,
    loading,
    currentUser,
    isSuperuser,
    systemPermissions,
    projectPermissions,
    domainPermissions,
    initAuthz,
    setSnapshot,
    clearSnapshot,
    snapshotBelongsToUser,
    loadPermissionSnapshot,
    ensureLoaded,
    hasSystemPermission,
    hasProjectPermission,
    hasDomainPermission,
    isProjectMember,
    getCurrentProjectPermissions,
    getProjectAccessLabel,
  }
})


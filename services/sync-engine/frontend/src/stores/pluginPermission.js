import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import api from '@/api'
import { resolveTargetPluginManagePermission } from '@/utils/targetPluginPermission'

// 与主应用 `frontend/src/stores/authz.js` 同一个 localStorage key（同源 iframe 共享）。
const PERMISSION_SNAPSHOT_KEY = 'permissionSnapshot'

function readCachedPermissionSnapshot() {
  try {
    const raw = localStorage.getItem(PERMISSION_SNAPSHOT_KEY)
    return raw ? JSON.parse(raw) : null
  } catch {
    return null
  }
}

export const usePluginPermissionStore = defineStore('pluginPermission', () => {
  const snapshot = ref(readCachedPermissionSnapshot())
  const loaded = ref(Boolean(snapshot.value))
  const loading = ref(false)
  const canManageTargetPlugins = computed(() => resolveTargetPluginManagePermission(snapshot.value))

  /**
   * 懒加载权限快照：
   * 1. 主应用已写入同一份 localStorage 快照（生产 iframe 路径）；
   * 2. 读不到时向主后端 `/v1/auth/permission-snapshot` 拉一次（插件 UI 单独打开时的兜底）。
   */
  async function load(force = false) {
    if (!force && loaded.value) return canManageTargetPlugins.value
    const cached = readCachedPermissionSnapshot()
    if (cached) {
      snapshot.value = cached
      loaded.value = true
      return canManageTargetPlugins.value
    }
    loading.value = true
    try {
      const data = await api.auth.getPermissionSnapshot()
      snapshot.value = data && typeof data === 'object' ? data : null
    } catch {
      snapshot.value = null
    } finally {
      loading.value = false
      loaded.value = true
    }
    return canManageTargetPlugins.value
  }

  return { snapshot, loaded, loading, canManageTargetPlugins, load }
})

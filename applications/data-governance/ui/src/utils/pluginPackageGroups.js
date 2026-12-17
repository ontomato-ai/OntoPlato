/**
 * 归一化 `GET /v1/plugins/packages` 的返回，供系统设置的插件面板使用。
 *
 * 背景（2026-10-16）：插件包版本库是新增能力，`plugin_packages`（按插件分组，带
 * `active_version` / `versions[]`）只在**新版后端**存在。前后端混版本部署（例如前端 dist
 * 已更新、后端镜像还是旧的）时，旧后端只回扁平 `packages` —— 如果前端只读 `plugin_packages`，
 * 面板会一直显示"未上传外部插件包"（功能看起来坏了）。这里在客户端按 plugin_name 归组兜底。
 */
export function resolvePluginPackageGroups(response) {
  const payload = response?.data || response || {}
  const groups = payload.plugin_packages
  if (Array.isArray(groups) && groups.length) return groups
  const flat = Array.isArray(payload.packages) ? payload.packages : []
  const byName = new Map()
  for (const record of flat) {
    const pluginName = String(record?.plugin_name || record?.name || '').trim()
    if (!pluginName) continue
    if (!byName.has(pluginName)) {
      byName.set(pluginName, {
        plugin_name: pluginName,
        display_name: record.display_name || pluginName,
        module: record.module || '',
        active_version: '',
        state_enabled: record.enabled !== false,
        versions: [],
      })
    }
    const group = byName.get(pluginName)
    const version = String(record.version || '').trim()
    const isActive = Boolean(record.is_active)
    group.versions.push({
      version,
      file_name: record.file_name || '',
      size: record.size,
      updated_at: record.updated_at || '',
      is_active: isActive,
      downloadable: record.downloadable !== false,
    })
    if (isActive) group.active_version = version
  }
  return [...byName.values()]
}

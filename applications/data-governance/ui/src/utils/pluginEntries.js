import api from '@/api'
import { ONTOLOGY_MANAGER, VIEWER_ROUTE } from './ontologyManagerEntry.js'

let pluginManifestPromise = null

export const PLUGIN_MANIFEST_INVALIDATED_EVENT = 'datagov:plugin-manifest-invalidated'

export async function loadPluginManifest(force = false) {
  if (!pluginManifestPromise || force) {
    pluginManifestPromise = api.plugins.list({ silentError: true })
      .then(res => res?.data || res || { plugins: [] })
      .catch(() => ({ plugins: [] }))
  }
  return pluginManifestPromise
}

export function invalidatePluginManifestCache({ notify = false } = {}) {
  pluginManifestPromise = null
  if (notify && typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(PLUGIN_MANIFEST_INVALIDATED_EVENT))
  }
}

export function projectPluginMenuItems(manifest) {
  const plugins = Array.isArray(manifest.plugins) ? manifest.plugins : []
  return plugins
    // 运行态（2026-10-16 合入）：`enabled` 是"保存的启用意图"，远程服务不可达时后端会置
    // `runtime_active=false` 并清空 frontend_entries——这里再兜一道，避免"服务停了菜单还在"。
    .filter(plugin => plugin.name !== ONTOLOGY_MANAGER && plugin.enabled !== false && plugin.runtime_active !== false)
    .flatMap(plugin => {
      const entries = Array.isArray(plugin.frontend_entries) ? plugin.frontend_entries : []
      return entries
        .filter(entry => entry.type === 'project_menu' && entry.key !== VIEWER_ROUTE)
        .map(entry => ({
          key: entry.key || plugin.name,
          label: entry.label || plugin.display_name || plugin.name,
          pluginName: plugin.name,
          route: entry.route,
          entry,
          plugin,
        }))
    })
}

export async function resolveRemotePluginEntry(pluginKeyOrName, force = false) {
  const manifest = await loadPluginManifest(force)
  const plugins = Array.isArray(manifest.plugins) ? manifest.plugins : []
  for (const plugin of plugins) {
    if (plugin.name === ONTOLOGY_MANAGER || plugin.enabled === false || plugin.runtime_active === false) continue
    const entries = Array.isArray(plugin.frontend_entries) ? plugin.frontend_entries : []
    const matched = entries.find(entry => (
      entry.type === 'project_menu' && entry.key !== VIEWER_ROUTE
      && (entry.key === pluginKeyOrName || plugin.name === pluginKeyOrName)
    ))
    if (matched) {
      return { plugin, entry: matched }
    }
  }
  return null
}

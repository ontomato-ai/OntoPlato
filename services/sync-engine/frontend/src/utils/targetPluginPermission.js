/**
 * 目标插件操作权限（2026-10-20 用户拍板）。
 *
 * 后端口径（`backend/app/api/plugins.py::get_target_plugin_operator`）：
 *   授权插件管理员 / 拥有 `system.setting.manage` 权限的角色可操作目标插件；
 *   项目普通成员没有该权限点，但仍可添加/管理普通目标系统——只有
 *   「上传实施目标插件 / 插件包版本管理 / 下载公共模板」三个实施工具对他们隐藏。
 *
 * data-sync 插件 UI 运行在主应用 iframe 里（同源），可直接读主应用写入的权限快照；
 * **快照缺失时不在前端制造新的阻断**（返回 true）——后端仍是权威 403，
 * 避免插件 UI 单独打开（无主应用快照）时把管理员也一起藏掉。
 */
export const TARGET_PLUGIN_OPERATE_PERMISSION = 'system.setting.manage'

export function resolveTargetPluginManagePermission(snapshot) {
  if (!snapshot || typeof snapshot !== 'object') return true
  const currentUser = snapshot.current_user
  if (currentUser && typeof currentUser === 'object' && currentUser.is_superuser) return true
  const systemPermissions = Array.isArray(snapshot.system_permissions)
    ? snapshot.system_permissions
    : []
  return systemPermissions.includes(TARGET_PLUGIN_OPERATE_PERMISSION)
}

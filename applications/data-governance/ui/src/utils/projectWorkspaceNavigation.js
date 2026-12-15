import { t } from '@/i18n'

// 透传模式已下线（2026-10-10）：项目不再有 standard / passthrough 模式之分，
// 所有项目统一进入本体工作台；历史 `ontology_mode='passthrough'` 的项目数据按标准口径打开。
export function resolveProjectEntryRoute(projectOrId) {
  const projectId = projectOrId && typeof projectOrId === 'object'
    ? projectOrId.id
    : projectOrId

  return {
    name: 'project-workbench',
    params: { projectId },
    query: { view: 'ontology' },
  }
}

export const buildProjectEntryRoute = resolveProjectEntryRoute

export function resolveProjectWorkspaceRedirect({
  project,
  routeProjectId,
  routeName,
} = {}) {
  const workspaceRoutes = new Set(['project-workbench'])
  if (!project || !workspaceRoutes.has(String(routeName || ''))) return null
  if (Number(project.id) !== Number(routeProjectId)) return null

  const target = resolveProjectEntryRoute(project)
  return target.name === routeName ? null : target
}

export function buildProjectModuleNavItems({
  knowledgeLabel = t('知识提取'),
} = {}) {
  void knowledgeLabel
  return [
    { key: 'project-workbench', label: t('本体工作台') },
    { key: 'project-remote-plugin', label: t('数据同步') },
  ]
}

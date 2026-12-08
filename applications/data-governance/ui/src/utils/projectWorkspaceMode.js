import { browserStorage } from './browserStorage.js'

const PROJECT_WORKSPACE_MODE_KEY = 'projectWorkspaceMode'

export const PROJECT_WORKSPACE_MODES = {
  classic: 'classic',
  workbench: 'workbench',
}

export function normalizeProjectWorkspaceMode(mode) {
  void mode
  return PROJECT_WORKSPACE_MODES.workbench
}

export function getProjectWorkspaceMode() {
  return PROJECT_WORKSPACE_MODES.workbench
}

export function setProjectWorkspaceMode(mode) {
  const nextMode = normalizeProjectWorkspaceMode(mode)
  if (typeof window !== 'undefined') {
    browserStorage.setItem(PROJECT_WORKSPACE_MODE_KEY, nextMode)
    window.dispatchEvent(new CustomEvent('project-workspace-mode-change', { detail: nextMode }))
  }
  return nextMode
}

export function resolveProjectWorkspaceModeFromRouteName(routeName) {
  void routeName
  return PROJECT_WORKSPACE_MODES.workbench
}

export function buildProjectEntryRoute(projectOrId) {
  return resolveProjectEntryRoute(projectOrId)
}

export function buildProjectModuleNavItems({
  workspaceMode = PROJECT_WORKSPACE_MODES.classic,
  knowledgeLabel = t('知识提取'),
} = {}) {
  void workspaceMode
  void knowledgeLabel
  return []
}
import { resolveProjectEntryRoute } from './projectWorkspaceNavigation.js'
import { t } from '@/i18n'


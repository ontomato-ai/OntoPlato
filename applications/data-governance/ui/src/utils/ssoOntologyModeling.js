const OPAQUE_CONTEXT_PATTERN = /^sso_ctx_[A-Za-z0-9_-]+$/

export function normalizeEntryContextId(value) {
  const candidate = String(Array.isArray(value) ? value[0] : value || '').trim()
  return OPAQUE_CONTEXT_PATTERN.test(candidate) ? candidate : ''
}

export function buildOntologyEntryRoute(entryContextId) {
  const contextId = normalizeEntryContextId(entryContextId)
  if (!contextId) return null
  return {
    name: 'wenshu-ontology-modeling-entry',
    query: { entry_context: contextId },
  }
}

export function buildOntologyWorkbenchRoute(context, entryContextId) {
  const contextId = normalizeEntryContextId(entryContextId)
  const projectId = Number(context?.project_id)
  if (context?.status !== 'ready' || !contextId || !Number.isInteger(projectId) || projectId <= 0) {
    return null
  }
  return {
    name: 'project-workbench',
    params: { projectId },
    query: { view: 'ontology', entry_context: contextId },
  }
}

export function resolveBindingProjectSelection(context) {
  if (context?.status !== 'disabled') return undefined
  const projectId = Number(context?.project_id)
  return Number.isInteger(projectId) && projectId > 0 ? projectId : undefined
}

export function resolveOntologyClassLocator(context, currentProjectId) {
  if (context?.status !== 'ready') return ''
  if (Number(context?.project_id) !== Number(currentProjectId)) return ''
  return String(context?.class_name || '').trim()
}

export function resolveOntologyEntryWorkbenchView(context, currentProjectId) {
  if (context?.status !== 'ready') return null
  if (Number(context?.project_id) !== Number(currentProjectId)) return null
  return {
    railTab: 'objects',
    graphView: 'relation',
  }
}


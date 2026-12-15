export function shouldBlockOntologyContextLoad({ currentProjectId, currentModel, requestedProjectId, preferredOntologyId } = {}) {
  if (!currentModel?.id) return true
  if (requestedProjectId && currentProjectId && Number(currentProjectId) !== Number(requestedProjectId)) return true
  if (preferredOntologyId && Number(currentModel.id) !== Number(preferredOntologyId)) return true
  return false
}


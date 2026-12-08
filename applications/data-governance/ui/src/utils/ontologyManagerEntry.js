export const ONTOLOGY_MANAGER = 'remote.ontology_manager'
export const VIEWER_ROUTE = 'project-ontology-manager'
export function ontologyViewerFallback(route) {
  const query = { ...route.query, view: 'ontology', tab: 'objects', panel: 'ontology.model' }
  const open = String(query.open || '').split(',').filter(key => key && key !== 'ontology.viewer').join(',')
  if (open) query.open = open
  else delete query.open
  return { name: 'project-workbench', params: { projectId: route.params.projectId }, query, replace: true }
}

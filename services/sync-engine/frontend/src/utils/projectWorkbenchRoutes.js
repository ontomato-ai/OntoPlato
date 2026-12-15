export function normalizeProjectWorkbenchRouteTarget(target = {}) {
  const routeName = String(target.route_name || target.routeName || target.name || '')
  const params = { ...(target.route_params || target.params || {}) }
  const query = { ...(target.route_query || target.query || {}) }
  const projectId = params.projectId || params.project_id || query.projectId || query.project_id

  const viewByRouteName = {
    'project-overview': 'overview',
    'project-home': 'overview',
    'project-workbench': query.view || 'overview',
    'project-ontology-modeling': 'ontology',
    'project-data-access': 'ontology',
    'project-data-access-sources': 'ontology',
    'project-knowledge': 'ontology',
    'project-knowledge-library': 'ontology',
    'project-data-application': 'sync',
    'project-application-releases': 'sync',
    'project-application-release-detail': 'sync',
    'project-application-preview': 'sync',
    'project-application-ontology-sync': 'sync',
    'project-application-namespaces': 'sync',
    'project-application-manual-export': 'sync',
    'project-application-manual-import': 'sync',
  }

  const view = viewByRouteName[routeName]
  if (!view) {
    return {
      name: routeName || 'project-workbench',
      params,
      query,
    }
  }

  return {
    name: 'project-workbench',
    params: projectId ? { ...params, projectId } : params,
    query: { ...query, view },
  }
}

export function buildWorkbenchRoute(projectId, view = 'ontology', query = {}) {
  return {
    name: 'project-workbench',
    params: { projectId },
    query: { ...query, view },
  }
}

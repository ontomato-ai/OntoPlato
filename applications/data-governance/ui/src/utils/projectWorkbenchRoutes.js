export function normalizeProjectWorkbenchRouteTarget(target = {}) {
  const routeName = String(target.route_name || target.routeName || target.name || '')
  const params = { ...(target.route_params || target.params || {}) }
  const query = { ...(target.route_query || target.query || {}) }
  const projectId = params.projectId || params.project_id || query.projectId || query.project_id

  const requestedView = String(query.view || '').trim().toLowerCase()
  const isLegacyRulesView = requestedView === 'rules'
  const viewByRouteName = {
    'project-overview': 'ontology',
    'project-home': 'ontology',
    'project-workbench': requestedView === 'overview' || isLegacyRulesView ? 'ontology' : (query.view || 'ontology'),
    'project-data-access': 'ontology',
    'project-data-access-sources': 'ontology',
    'project-remote-plugin': query.pluginKey === 'project-data-sync' ? 'sync' : undefined,
  }

  const view = viewByRouteName[routeName]
  if (!view) {
    return {
      name: routeName || 'project-workbench',
      params,
      query,
    }
  }

  const normalizedQuery = isLegacyRulesView
    ? { ...query, view: 'ontology', canvas: 'mapping' }
    : { ...query, view }

  return {
    name: 'project-workbench',
    params: projectId ? { ...params, projectId } : params,
    query: normalizedQuery,
  }
}

export function buildWorkbenchRoute(projectId, view = 'ontology', query = {}) {
  return {
    name: 'project-workbench',
    params: { projectId },
    query: { ...query, view },
  }
}

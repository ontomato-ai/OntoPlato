export function notificationModule(item) {
  return item.context_data?.source_module || item.source_module || item.related_type || 'system'
}

export function notificationTarget(item, { hasRoute, qualityEnabled }) {
  const context = item.context_data || {}
  if (item.related_type === 'quality' && !qualityEnabled) return null
  const target = item.jump_target || context.jump_target
  if (target?.route_name && hasRoute(target.route_name)) {
    return { name: target.route_name, params: target.route_params || {}, query: target.route_query || {} }
  }
  const projectId = context.project_id || item.project_id
  if (!projectId) return null
  if (item.related_type === 'quality') {
    return {
      name: 'project-workbench',
      params: { projectId },
      query: {
        view: 'ontology', tab: 'datasource',
        ...(context.datasource_id ? { datasource_id: context.datasource_id } : {}),
        ...(context.quality_run_id ? { quality_run_id: context.quality_run_id } : {}),
      },
    }
  }
  if (!['release_batch', 'release_task'].includes(item.related_type)) return null
  const isBatch = item.related_type === 'release_batch'
  const batchId = context.batch_id || (isBatch ? item.related_id : null)
  if (!batchId) return null
  const taskId = isBatch ? null : (context.task_id || item.related_id)
  return {
    name: 'project-remote-plugin',
    params: { projectId, pluginKey: 'project-data-sync' },
    query: { batchId, ...(taskId ? { taskId } : {}) },
  }
}

export function notificationPreview(message) {
  const text = String(message || '').trim()
  const preview = text.replace(/\s+/g, ' ')
  const limit = 100
  return { text, preview: preview.length > limit ? `${preview.slice(0, limit)}…` : preview, expandable: preview.length > limit || text.includes('\n') }
}

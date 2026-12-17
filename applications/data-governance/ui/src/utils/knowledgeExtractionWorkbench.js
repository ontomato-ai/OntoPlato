import { t } from '@/i18n'
export async function handleKnowledgeExtractionWorkbenchStart(payload, { aiRuntime, projectId } = {}) {
  const data = payload?.data || payload || {}
  const target = data.workbench_target || {}
  const conversationId = target.conversation_id || data.conversation_id
  const sourceExecutionContext = target.execution_context || data.execution_context || data
  const displayFiles = buildKnowledgeExecutionFiles(sourceExecutionContext)
  const executionContext = buildKnowledgeExecutionContext(data, target, projectId)
  if (!conversationId || !aiRuntime) {
    return false
  }

  if (aiRuntime.triggerExecution) {
    // Registered jobs recover their bounded evidence through job_id.
    const files = executionContext.job_id ? [] : buildKnowledgeExecutionFiles(executionContext)
    await aiRuntime.triggerExecution({
      conversationId,
      module: target.module || 'knowledge_extraction',
      action: '知识提取',
      projectId: target.project_id ?? projectId,
      executionContext,
      params: executionContext?.params || {
        job_id: data.job_id,
        datasource_id: data.datasource_id,
        document_name: data.document_name,
        document_type: data.document_type,
      },
      ...(files.length ? { files } : {}),
      ...(executionContext.job_id && displayFiles.length ? { displayFiles } : {}),
      autoOpen: true,
    })
  } else if (aiRuntime.openWorkbenchForConversation) {
    await aiRuntime.openWorkbenchForConversation(conversationId, {
      projectId: target.project_id ?? projectId,
      module: target.module || 'knowledge_extraction',
      actionLabel: t('知识提取'),
      executionContext,
    })
  } else {
    return false
  }
  return true
}

function buildKnowledgeExecutionContext(data, target, projectId) {
  const raw = target.execution_context || data.execution_context || {}
  const jobId = raw.job_id ?? data.job_id
  const sourceName = raw.source_name ?? data.source_name ?? raw.document_name ?? data.document_name ?? raw.file_name ?? data.file_name
  const sourceType = raw.source_type ?? data.source_type ?? raw.document_type ?? data.document_type
  const baseContext = {
    source: raw.source || 'page_action',
    module: raw.module || target.module || 'knowledge_extraction',
    stage: raw.stage || 'extraction',
    project_id: raw.project_id ?? target.project_id ?? projectId,
    // 后端入口给出的「提取请求」是会话首条消息的正文（buildPageActionMessage 读
    // execution_context.instruction）。不透传的话，首条消息会退化成
    // 「知识提取：<来源名>」这种没有抽取范围的占位文案。
    instruction: raw.instruction ?? data.instruction,
  }

  if (jobId !== undefined && jobId !== null && jobId !== '') {
    const params = compactObject({
      job_id: jobId,
      source_name: sourceName,
      source_type: sourceType,
    })
    return compactObject({
      ...baseContext,
      job_id: jobId,
      source_name: sourceName,
      source_type: sourceType,
      params,
    })
  }

  const selectedDatasources = buildSelectedDatasources(raw, data)
  const params = compactObject({
    datasource_id: raw.datasource_id ?? data.datasource_id,
    snapshot_id: raw.snapshot_id ?? data.snapshot_id,
    bundle_id: raw.bundle_id ?? data.bundle_id,
    document_name: raw.document_name ?? data.document_name,
    document_type: raw.document_type ?? data.document_type,
    source_name: raw.source_name ?? data.source_name,
    source_type: raw.source_type ?? data.source_type,
    file_id: raw.file_id ?? data.file_id,
    file_name: raw.file_name ?? data.file_name,
    file_path: raw.file_path ?? data.file_path,
    file_type: raw.file_type ?? data.file_type,
    file_ids: raw.file_ids ?? data.file_ids,
    file_names: raw.file_names ?? data.file_names,
    files: raw.files ?? data.files,
    knowledge_source_ids: raw.knowledge_source_ids ?? data.knowledge_source_ids,
    selected_datasources: raw.params?.selected_datasources ?? selectedDatasources,
  })
  return compactObject({
    ...baseContext,
    datasource_id: raw.datasource_id ?? data.datasource_id,
    snapshot_id: raw.snapshot_id ?? data.snapshot_id,
    bundle_id: raw.bundle_id ?? data.bundle_id,
    document_name: raw.document_name ?? data.document_name,
    document_type: raw.document_type ?? data.document_type,
    source_name: raw.source_name ?? data.source_name,
    source_type: raw.source_type ?? data.source_type,
    file_id: raw.file_id ?? data.file_id,
    file_name: raw.file_name ?? data.file_name,
    file_path: raw.file_path ?? data.file_path,
    file_type: raw.file_type ?? data.file_type,
    file_ids: raw.file_ids ?? data.file_ids,
    file_names: raw.file_names ?? data.file_names,
    files: raw.files ?? data.files,
    knowledge_source_ids: raw.knowledge_source_ids ?? data.knowledge_source_ids,
    selected_datasources: raw.selected_datasources ?? data.selected_datasources ?? selectedDatasources,
    document_metadata: raw.document_metadata ?? data.document_metadata,
    params,
  })
}

function buildSelectedDatasources(raw, data) {
  const explicit = raw.selected_datasources ?? raw.params?.selected_datasources ?? data.selected_datasources
  if (Array.isArray(explicit) && explicit.length) return explicit

  const datasourceId = raw.datasource_id ?? data.datasource_id
  const datasourceName = raw.datasource_name ?? data.datasource_name ?? raw.source_name ?? data.source_name
  if (!datasourceId || !datasourceName) return undefined
  return [{
    datasource_id: datasourceId,
    datasource_name: datasourceName,
  }]
}

function buildKnowledgeExecutionFiles(executionContext) {
  const fileCandidates = [
    executionContext?.files,
    executionContext?.params?.files,
  ]
  const files = []
  for (const candidate of fileCandidates) {
    if (!Array.isArray(candidate)) continue
    for (const item of candidate) {
      const normalized = normalizeKnowledgeExecutionFile(item)
      if (normalized) files.push(normalized)
    }
  }
  const dedupedFiles = dedupeFiles(files)
  if (dedupedFiles.length) return dedupedFiles

  const fileId = executionContext?.file_id || executionContext?.params?.file_id
  const fileName = executionContext?.file_name || executionContext?.params?.file_name
  if (!fileId || !fileName) return []
  const filePath = executionContext?.file_path || executionContext?.params?.file_path || null
  const fileType = executionContext?.file_type || executionContext?.params?.file_type || ''
  return [
    compactObject({
      file_id: fileId,
      file_name: fileName,
      file_path: filePath,
      file_type: fileType,
      download_url: `/api/v1/files/${fileId}/download`,
    }),
  ]
}

function normalizeKnowledgeExecutionFile(file) {
  const fileId = String(file?.file_id || file?.attachment_id || '').trim()
  const fileName = String(file?.file_name || file?.name || file?.filename || '').trim()
  if (!fileId || !fileName) return null
  const downloadUrl = file?.download_url || `/api/v1/files/${fileId}/download`
  return compactObject({
    ...file,
    file_id: file?.file_id || fileId,
    file_name: fileName,
    file_path: file?.file_path || null,
    file_type: file?.file_type || '',
    download_url: downloadUrl,
  })
}

function dedupeFiles(files = []) {
  const seen = new Set()
  return files.filter((file) => {
    const key = String(file?.file_id || file?.attachment_id || file?.download_url || file?.file_name || '').trim()
    if (!key || seen.has(key)) return false
    seen.add(key)
    return true
  })
}

function compactObject(value) {
  return Object.fromEntries(
    Object.entries(value || {}).filter(([, item]) => item !== undefined && item !== null),
  )
}

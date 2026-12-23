import { t } from '@/i18n'
export function buildDataAccessExecutionPayload(source, projectId) {
  return buildDatasourceHarnessPayload(source, projectId, {
    action: 'ai_recognize_schema',
    actionLabel: t('AI识别表结构与数据'),
    source: 'data_access.datasource_list',
    instruction: t('请识别选中数据来源的结构与字段语义。'),
    requestedCapability: 'recognize_datasource_schema',
  })
}

export function buildDatasourceHarnessPayload(source, projectId, options = {}) {
  const datasourceId = Number(source.id)
  const pid = Number(projectId)
  const datasourceName = source.name || `数据来源 ${source.id}`
  const datasourceType = source.type || ''
  const action = options.action || 'ai_recognize_schema'
  const actionLabel = options.actionLabel || t('AI识别表结构与数据')
  const sourceEntry = options.source || 'data_access.datasource_list'
  const instruction = options.instruction || ''
  const requestedCapability = options.requestedCapability || options.requested_capability || action

  return {
    module: 'data_access',
    action,
    actionLabel,
    instruction,
    params: {
      ...(options.params || {}),
      action_label: actionLabel,
      datasource_id: datasourceId,
      datasource_name: datasourceName,
      datasource_type: datasourceType,
    },
    executionContext: {
      source: sourceEntry,
      module: 'data_access',
      action,
      project_id: pid,
      datasource_id: datasourceId,
      datasource_name: datasourceName,
      datasource_type: datasourceType,
      action_label: actionLabel,
      requested_capability: requestedCapability,
      storage_policy: 'file_sources_persist_full_rows_database_sources_live_sample',
    },
    projectId: pid,
    autoOpen: true,
  }
}

export function buildDataAccessDocumentParsePayload(source, projectId) {
  const datasourceId = Number(source.id)
  const pid = Number(projectId)
  const datasourceName = source.name || `数据来源 ${source.id}`
  const datasourceType = source.type || 'document_source'
  const fileName = source.file_name || source.original_filename || source.rawConfig?.original_filename || source.config?.original_filename || ''

  return {
    module: 'data_access',
    action: 'parse_document_source',
    params: {
      datasource_id: datasourceId,
      datasource_name: datasourceName,
      datasource_type: datasourceType,
      file_name: fileName,
      chunk_chars: 1800,
      enrich: true,
    },
    executionContext: {
      source: 'data_access.document_source',
      module: 'data_access',
      action: 'parse_document_source',
      project_id: pid,
      datasource_id: datasourceId,
      datasource_name: datasourceName,
      datasource_type: datasourceType,
      file_name: fileName,
      chunk_chars: 1800,
      enrich: true,
    },
    projectId: pid,
    autoOpen: true,
  }
}

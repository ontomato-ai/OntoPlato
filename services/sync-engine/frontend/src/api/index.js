/**
 * 统一 API 服务模块 - 对接后端 /v1/* API
 *
 * 使用方式:
 * import api from '@/api'
 *
 * api.auth.login(username, password)
 * api.projects.list(params)
 * api.ontology.getMappingDefinitions(projectId, ontologyId)
 */

import request from '@/utils/request'
import { apiSourceRunBody } from '../utils/apiSourceRun.js'

const EXECUTION_REQUEST_TIMEOUT_MS = 345000

export const referenceRechecks = {
  list: (projectId, targetId, page, pageSize = 20) => request({ url: '/v1/application/references', params: { project_id: projectId, target_id: targetId, page, page_size: pageSize } }),
  retry: (projectId, id) => request({ url: `/v1/application/references/${id}/retry`, method: 'POST', params: { project_id: projectId } }),
}

export const scriptExecution = {
  lineageSnapshot: (projectId, checksum) => request({ url: `/v1/application/lineage/snapshots/${checksum}`, params: { project_id: projectId } }),
  retry: (projectId, id, acknowledge) => request({ url: `/v1/application/execution/runs/${id}/retry`, method: 'POST', params: { project_id: projectId }, data: { acknowledge_side_effects: acknowledge } }),
  history: (projectId, params) => request({ url: '/v1/application/execution/history', params: { project_id: projectId, ...params } }),
  compare: (projectId, before, after) => request({ url: '/v1/application/execution/versions/compare', params: { project_id: projectId, before, after } }),
  uninstall: projectId => request({ url: '/v1/application/execution/plugin', method: 'DELETE', params: { project_id: projectId } }),
  overview: projectId => request({ url: '/v1/application/execution/overview', params: { project_id: projectId }, silentError: true }),
  asset: (projectId, assetId) => request({ url: `/v1/application/execution/assets/${assetId}`, params: { project_id: projectId } }),
  configure: (projectId, enabled) => request({ url: '/v1/application/execution/plugin', method: 'PUT', params: { project_id: projectId }, data: { enabled } }),
  publishScript: (projectId, data) => request({ url: '/v1/application/execution/scripts', method: 'POST', params: { project_id: projectId }, data }),
  testRunScript: (projectId, assetId, data = {}) => request({ url: `/v1/application/execution/scripts/${assetId}/test-runs`, method: 'POST', params: { project_id: projectId }, data }),
  generateScript: (projectId, data) => request({ url: '/v1/application/execution/scripts/generate', method: 'POST', params: { project_id: projectId }, data, timeout: EXECUTION_REQUEST_TIMEOUT_MS }),
  publishDag: (projectId, data) => request({ url: '/v1/application/execution/dags', method: 'POST', params: { project_id: projectId }, data }),
  deleteDag: (projectId, dagId) => request({ url: `/v1/application/execution/dags/${dagId}`, method: 'DELETE', params: { project_id: projectId } }),
  deleteScript: (projectId, scriptId) => request({ url: `/v1/application/execution/scripts/${scriptId}`, method: 'DELETE', params: { project_id: projectId } }),
  deleteRun: (projectId, runId) => request({ url: `/v1/application/execution/runs/${runId}`, method: 'DELETE', params: { project_id: projectId } }),
  run: (projectId, id, dryRun, inputs = {}) => request({ url: `/v1/application/execution/dags/${id}/runs`, method: 'POST', params: { project_id: projectId }, data: { dry_run: dryRun, inputs } }),
  cancel: (projectId, id) => request({ url: `/v1/application/execution/runs/${id}/cancel`, method: 'POST', params: { project_id: projectId } }),
  detail: (projectId, id, nodeId) => request({ url: `/v1/application/execution/runs/${id}`, params: { project_id: projectId, node_id: nodeId } }),
  template: (projectId, target, language, targetIds = [], sourceRefs = []) => {
    const query = new URLSearchParams({ project_id: projectId })
    query.set('target_ids', JSON.stringify(targetIds))
    query.set('source_refs', JSON.stringify(sourceRefs))
    return request({ url: `/v1/application/execution/templates/${target}/${language}?${query}`, responseType: 'blob' })
  },
  schedules: projectId => request({ url: '/v1/application/execution/schedules', params: { project_id: projectId }, silentError: true }),
  scheduleFlow: (projectId, flowId, data) => request({ url: `/v1/application/execution/dags/${flowId}/schedules`, method: 'POST', params: { project_id: projectId }, data }),
  setScheduleEnabled: (projectId, scheduleId, enabled) => request({ url: `/v1/application/execution/schedules/${scheduleId}/${enabled ? 'enable' : 'disable'}`, method: 'POST', params: { project_id: projectId } }),
  runScheduleNow: (projectId, scheduleId) => request({ url: `/v1/application/execution/schedules/${scheduleId}/run-now`, method: 'POST', params: { project_id: projectId } }),
}

// ========== Auth API ==========
export const auth = {
  login: (username, password) => {
    const formData = new URLSearchParams()
    formData.append('username', username)
    formData.append('password', password)
    return request({
      url: '/v1/auth/login',
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      data: formData.toString()
    })
  },

  refresh: (refreshToken) => {
    return request({
      url: '/v1/auth/refresh',
      method: 'POST',
      data: { refresh_token: refreshToken }
    })
  },

  getMe: () => request({ url: '/v1/auth/me', method: 'GET' }),

  getPermissionSnapshot: () => request({ url: '/v1/auth/permission-snapshot', method: 'GET' }),

  logout: () => request({ url: '/v1/auth/logout', method: 'POST' }),

  getSettings: () => request({ url: '/v1/auth/settings', method: 'GET' }),

  updateSettings: (settings) => request({ url: '/v1/auth/settings', method: 'PUT', data: settings }),

  changePassword: (oldPassword, newPassword) => {
    return request({
      url: '/v1/auth/change-password',
      method: 'POST',
      data: { old_password: oldPassword, new_password: newPassword }
    })
  }
}

// ========== Projects API ==========
export const projects = {
  list: (params) => request({ url: '/v1/projects', method: 'GET', params }),

  get: (projectId) => request({ url: `/v1/projects/${projectId}`, method: 'GET' }),

  create: (data) => request({ url: '/v1/projects', method: 'POST', data }),

  update: (projectId, data) => request({ url: `/v1/projects/${projectId}`, method: 'PUT', data }),

  toggleFavorite: (projectId, isFavorite) => request({ url: `/v1/projects/${projectId}/favorite`, method: 'PUT', data: { is_favorite: isFavorite } }),

  delete: (projectId) => request({ url: `/v1/projects/${projectId}`, method: 'DELETE' }),

  getMembers: (projectId) => request({ url: `/v1/projects/${projectId}/members`, method: 'GET' }),

  addMember: (projectId, data) => request({ url: `/v1/projects/${projectId}/members`, method: 'POST', data }),

  updateMember: (projectId, memberId, data) => request({ url: `/v1/projects/${projectId}/members/${memberId}`, method: 'PUT', data }),

  removeMember: (projectId, memberId) => request({ url: `/v1/projects/${projectId}/members/${memberId}`, method: 'DELETE' }),

  getRoleBindings: (projectId) => request({ url: `/v1/projects/${projectId}/role-bindings`, method: 'GET' }),

  addRoleBinding: (projectId, data) => request({ url: `/v1/projects/${projectId}/role-bindings`, method: 'POST', data }),

  removeRoleBinding: (projectId, bindingId) => request({ url: `/v1/projects/${projectId}/role-bindings/${bindingId}`, method: 'DELETE' }),

  getDomains: (projectId) => request({ url: `/v1/projects/${projectId}/domains`, method: 'GET' }),

  getDomain: (projectId, domainId) => request({ url: `/v1/projects/${projectId}/domains/${domainId}`, method: 'GET' }),

  createDomain: (projectId, ontologyId, data) => request({ url: `/v1/ontology/${ontologyId}/domains`, method: 'POST', params: { project_id: projectId }, data }),

  updateDomain: (projectId, ontologyId, domainId, data) => request({ url: `/v1/ontology/${ontologyId}/domains/${domainId}`, method: 'PUT', params: { project_id: projectId }, data }),

  publishDomain: (projectId, domainId) => request({ url: `/v1/projects/${projectId}/domains/${domainId}/publish`, method: 'POST' }),

  deleteDomain: (projectId, ontologyId, domainId) => request({ url: `/v1/ontology/${ontologyId}/domains/${domainId}`, method: 'DELETE', params: { project_id: projectId } }),

  getDomainRoleBindings: (projectId, domainId) => request({ url: `/v1/projects/${projectId}/domains/${domainId}/role-bindings`, method: 'GET' }),

  addDomainRoleBinding: (projectId, domainId, data) => request({ url: `/v1/projects/${projectId}/domains/${domainId}/role-bindings`, method: 'POST', data }),

  removeDomainRoleBinding: (projectId, domainId, bindingId) => request({ url: `/v1/projects/${projectId}/domains/${domainId}/role-bindings/${bindingId}`, method: 'DELETE' }),

  getSyncPolicy: (projectId) => request({ url: `/v1/projects/${projectId}/sync-policy`, method: 'GET' }),

  saveSyncPolicy: (projectId, data) => request({ url: `/v1/projects/${projectId}/sync-policy`, method: 'PUT', data }),

  testSyncConnection: (projectId, data) => request({ url: `/v1/projects/${projectId}/sync-policy/test-connection`, method: 'POST', data }),
  
  getSettingsSnapshot: (projectId) => request({ url: `/v1/projects/${projectId}/settings/snapshot`, method: 'GET' }),

  getDomainTags: (projectId) => request({ url: `/v1/projects/${projectId}/domain-tags`, method: 'GET' }),

  listSettingAudits: (projectId, params) => request({ url: `/v1/projects/${projectId}/setting-audits`, method: 'GET', params })
}

// ========== Platform Overview API ==========
export const platform = {
  getOverview: (params) => request({ url: '/v1/platform/overview', method: 'GET', params })
}

// ========== Data Access API ==========
export const dataAccess = {
  // 连接器
  listConnectors: () => request({ url: '/v1/data-access/connectors', method: 'GET' }),

  fetchSchemas: (sourceId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/tables`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  previewData: (sourceId, params) => request({ url: `/v1/data-access/sources/${sourceId}/preview`, method: 'GET', params }),

  getSourceAnalysis: (sourceId) => request({
    url: `/v1/data-access/sources/${sourceId}/analysis`,
    method: 'GET',
  }),

  getLatestArtifactBundle: (sourceId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/artifact-bundles/latest`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  getArtifactBundleDetail: (sourceId, bundleId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/artifact-bundles/${bundleId}`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  listArtifactBundleItems: (sourceId, bundleId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/artifact-bundles/${bundleId}/items`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  listLogicalCandidates: (sourceId, projectId, params = {}) => request({
    url: `/v1/data-access/sources/${sourceId}/logical-candidates`,
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),

  getLogicalCandidate: (sourceId, candidateId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/logical-candidates/${candidateId}`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  listConfirmedLogicalTables: (sourceId, projectId, params = {}) => request({
    url: `/v1/data-access/sources/${sourceId}/confirmed-logical-tables`,
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),

  getConfirmedLogicalTable: (sourceId, confirmedTableId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/confirmed-logical-tables/${confirmedTableId}`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  listPhysicalAssets: (sourceId, projectId, params = {}) => request({
    url: `/v1/data-access/sources/${sourceId}/physical-assets`,
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),

  listSchemaSnapshots: (sourceId, projectId, params = {}) => request({
    url: `/v1/data-access/sources/${sourceId}/schema-snapshots`,
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),

  getReviewWorkspace: (sourceId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/review-workspace`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  listReviewTasks: (sourceId, projectId, params = {}) => request({
    url: `/v1/data-access/sources/${sourceId}/review-tasks`,
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),

  getReviewTask: (sourceId, reviewTaskId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/review-tasks/${reviewTaskId}`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  confirmLogicalCandidate: (sourceId, candidateId, data, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/logical-candidates/${candidateId}/confirm`,
    method: 'POST',
    data,
    params: { project_id: projectId },
  }),

  rejectLogicalCandidate: (sourceId, candidateId, data, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/logical-candidates/${candidateId}/reject`,
    method: 'POST',
    data,
    params: { project_id: projectId },
  }),

  resolveReviewTask: (sourceId, reviewTaskId, data, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/review-tasks/${reviewTaskId}/resolve`,
    method: 'POST',
    data,
    params: { project_id: projectId },
  }),

  assignReviewTask: (sourceId, reviewTaskId, data, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/review-tasks/${reviewTaskId}/assign`,
    method: 'POST',
    data,
    params: { project_id: projectId },
  }),

  cancelReviewTask: (sourceId, reviewTaskId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/review-tasks/${reviewTaskId}/cancel`,
    method: 'POST',
    params: { project_id: projectId },
  }),

  // 数据源
  listSources: (params, config = {}) => request({ url: '/v1/data-access/sources', method: 'GET', params, ...config }),

  getSource: (sourceId, projectId) => request({ url: `/v1/data-access/sources/${sourceId}`, method: 'GET', params: { project_id: projectId } }),

  createSource: (data, projectId) => request({ url: '/v1/data-access/sources', method: 'POST', data, params: { project_id: projectId } }),

  uploadSourceFile: (file, projectId) => {
    const formData = new FormData()
    formData.append('file', file)
    return request({
      url: '/v1/data-access/sources/upload-file',
      method: 'POST',
      data: formData,
      params: { project_id: projectId },
    })
  },

  parseUploadedSourceFile: (data, projectId) => request({
    url: '/v1/data-access/sources/parse-uploaded-file',
    method: 'POST',
    data,
    params: { project_id: projectId },
  }),

  parseDocumentSource: (sourceId, projectId, data = {}) => request({
    url: `/v1/data-access/sources/${sourceId}/documents/parse`,
    method: 'POST',
    data,
    params: { project_id: projectId },
  }),
  getDocumentSourceSummary: (sourceId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/documents/summary`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  downloadDocumentSource: (sourceId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/documents/download`,
    method: 'GET',
    params: { project_id: projectId },
    responseType: 'blob',
  }),

  downloadSourceFile: (sourceId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/file/download`,
    method: 'GET',
    params: { project_id: projectId },
    responseType: 'blob',
  }),

  updateSource: (sourceId, data, projectId) => request({ url: `/v1/data-access/sources/${sourceId}`, method: 'PUT', data, params: projectId ? { project_id: projectId } : {} }),

  deleteSource: (sourceId, projectId) => request({ url: `/v1/data-access/sources/${sourceId}`, method: 'DELETE', params: { project_id: projectId } }),

  updateSourceDomainTags: (sourceId, domainTags) => request({
    url: `/v1/data-access/sources/${sourceId}/domain-tags`,
    method: 'PUT',
    data: { domain_tags: domainTags },
  }),

  autoTagTable: (sourceId, tableId, params) => request({
    url: `/v1/data-access/sources/${sourceId}/tables/${tableId}/auto-tag`,
    method: 'POST',
    params,
  }),

  updateTableDomainTags: (sourceId, tableId, domainTags) => request({
    url: `/v1/data-access/sources/${sourceId}/tables/${tableId}/domain-tags`,
    method: 'PUT',
    data: { domain_tags: domainTags },
  }),

  refreshSchemas: (sourceId, projectId) => request({ url: `/v1/data-access/sources/${sourceId}/refresh-schemas`, method: 'POST', params: { project_id: projectId } }),

  getRefreshSchemasTaskStatus: (sourceId, taskId, projectId) => request({
    url: `/v1/data-access/sources/${sourceId}/refresh-schemas/${taskId}`,
    method: 'GET',
    params: { project_id: projectId }
  }),

}

export const files = {
  upload: (projectId, file, params = {}) => {
    const formData = new FormData()
    formData.append('file', file)
    return request({
      url: '/v1/files/upload',
      method: 'POST',
      data: formData,
      params: { project_id: projectId, ...params },
    })
  },

  list: (projectId, params = {}) => request({
    url: '/v1/files',
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),
}

// ========== Ontology API ==========
export const ontology = {
  listModels: (projectId, params, config = {}) => request({ url: '/v1/ontology/', method: 'GET', params: { project_id: projectId, ...params }, ...config }),

  listReleaseCandidates: (projectId, modelId) => request({
    url: `/v1/ontology/${modelId}/release-candidates`,
    method: 'GET',
    params: { project_id: projectId },
    timeout: 60000,
    silentError: true,
  }),

  getModel: (projectId, modelId) => request({ url: `/v1/ontology/${modelId}`, method: 'GET', params: { project_id: projectId } }),

  getStructuredGraph: (projectId, modelId) => request({
    url: `/v1/ontology/${modelId}/structured/graph`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  getReleasePackage: (projectId, modelId) => request({ url: `/v1/ontology/${modelId}/release-package`, method: 'GET', params: { project_id: projectId } }),

  ensureWorkspace: (projectId) => request({
    url: '/v1/ontology/ensure-workspace',
    method: 'POST',
    params: { project_id: projectId },
  }),

  createModel: (projectId, data) => request({ url: '/v1/ontology/generate', method: 'POST', params: { project_id: projectId }, data }),

  updateModel: (projectId, modelId, data) => request({ url: `/v1/ontology/${modelId}`, method: 'PUT', params: { project_id: projectId }, data }),

  saveLayout: (projectId, modelId, layout) => request({
    url: `/v1/ontology/${modelId}/layout`,
    method: 'PUT',
    params: { project_id: projectId },
    data: layout,
  }),

  deleteModel: (projectId, modelId) => request({ url: `/v1/ontology/${modelId}`, method: 'DELETE', params: { project_id: projectId } }),

  createModelingSession: (projectId, snapshotId, datasourceId, data = {}) => request({
    url: '/v1/ontology/modeling-sessions',
    method: 'POST',
    data: {
      project_id: projectId,
      snapshot_id: snapshotId,
      datasource_id: datasourceId,
      entry_mode: data.entry_mode || 'direct_modeling',
      knowledge_overlay_enabled: data.knowledge_overlay_enabled !== false,
    },
  }),

  getModelingSession: (projectId, sessionId) => request({
    url: `/v1/ontology/modeling-sessions/${sessionId}`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  startModelingSession: (projectId, sessionId) => request({
    url: `/v1/ontology/modeling-sessions/${sessionId}/start`,
    method: 'POST',
    params: { project_id: projectId },
  }),

  getModelingSessionRuntime: (projectId, sessionId) => request({
    url: `/v1/ontology/modeling-sessions/${sessionId}/runtime`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),

  getSidebarContext: (projectId, sessionId) => request({
    url: `/v1/ontology/modeling-sessions/${sessionId}/sidebar-context`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  searchSessionKnowledge: (projectId, sessionId, data) => request({
    url: `/v1/ontology/modeling-sessions/${sessionId}/knowledge-search`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  applySessionKnowledge: (projectId, sessionId, data) => request({
    url: `/v1/ontology/modeling-sessions/${sessionId}/knowledge-apply`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  getModelingStatus: (taskId) => request({ url: `/v1/ontology/modeling/tasks/${taskId}`, method: 'GET' }),

  listModelingTasks: (projectId) => request({ url: '/v1/ontology/modeling/tasks', method: 'GET', params: { project_id: projectId } }),

  deleteModelingTask: (taskId) => request({ url: `/v1/ontology/modeling/tasks/${taskId}`, method: 'DELETE' }),

  getModelingStatus2: (taskId) => request({ url: `/v1/ontology/modeling/status/${taskId}`, method: 'GET' }),

  cancelModeling: (taskId) => request({ url: `/v1/ontology/modeling/tasks/${taskId}/cancel`, method: 'POST' }),

  assess: (projectId, datasourceIds) => request({ url: '/v1/ontology/assess', method: 'POST', data: { project_id: projectId, datasource_ids: datasourceIds } }),

  getQualityScore: (ontologyId, projectId) => request({
    url: `/v1/ontology/${ontologyId}/quality-score`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  getWorkbenchQualitySummary: (ontologyId, projectId) => request({
    url: `/v1/ontology/${ontologyId}/workbench-quality`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  getWorkbenchCoverageSummary: (ontologyId, projectId) => request({
    url: `/v1/ontology/${ontologyId}/workbench-coverage`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  getWorkbenchQuestionSummary: (ontologyId, projectId) => request({
    url: `/v1/ontology/${ontologyId}/workbench-questions`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  getWorkbenchHistorySummary: (ontologyId, projectId, params = {}) => request({
    url: `/v1/ontology/${ontologyId}/workbench-history`,
    method: 'GET',
    params: {
      project_id: projectId,
      entity_type: params.entity_type,
      entity_key: params.entity_key,
      ...params,
    },
  }),

  getWorkbenchSyncSummary: (ontologyId, projectId) => request({
    url: `/v1/ontology/${ontologyId}/workbench-sync`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  getVersions: (projectId, modelId) => request({
    url: `/v1/ontology/${modelId}/versions`,
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
  }),

  getVersionDiff: (projectId, modelId, compareVersion, compareVersionId = null) => request({
    url: `/v1/ontology/${modelId}/diff`,
    method: 'GET',
    params: {
      project_id: projectId,
      compare_version: compareVersion,
      ...(compareVersionId ? { compare_version_id: compareVersionId } : {}),
    },
    silentError: true,
  }),

  rollbackVersion: (projectId, modelId, version, targetVersionId = null) => request({
    url: `/v1/ontology/${modelId}/rollback`,
    method: 'POST',
    params: {
      project_id: projectId,
      target_version: version,
      ...(targetVersionId ? { target_version_id: targetVersionId } : {}),
    },
  }),

  // 发布新版本（带版本号和描述）
  publishVersion: (projectId, modelId, versionData) => request({
    url: `/v1/ontology/${modelId}/publish`,
    method: 'POST',
    params: {
      project_id: projectId,
      ...(versionData.version ? { version: versionData.version } : {}),
      ...(versionData.description ? { description: versionData.description } : {}),
    },
  }),

  exportModel: (projectId, modelId, params) => request({ url: `/v1/ontology/${modelId}/export`, method: 'GET', params: { project_id: projectId, ...params } }),

  importModel: (projectId, data) => request({ url: '/v1/ontology/import', method: 'POST', params: { project_id: projectId }, data }),

  // ========== 本体类 CRUD ==========
  createClass: (projectId, ontologyId, data) => request({
    url: `/v1/ontology/${ontologyId}/classes`,
    method: 'POST',
    params: { project_id: projectId },
    data: { ontology_id: ontologyId, ...data }
  }),

  updateClass: (projectId, ontologyId, className, data) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}`,
    method: 'PUT',
    params: { project_id: projectId },
    data
  }),

  deleteClass: (projectId, ontologyId, className) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}`,
    method: 'DELETE',
    params: { project_id: projectId }
  }),

  // ========== 本体关系 CRUD ==========
  createRelation: (projectId, ontologyId, data) => request({
    url: `/v1/ontology/${ontologyId}/relations`,
    method: 'POST',
    params: { project_id: projectId },
    data: { ontology_id: ontologyId, ...data }
  }),

  updateRelation: (projectId, ontologyId, relId, data) => request({
    url: `/v1/ontology/${ontologyId}/relations/${relId}`,
    method: 'PUT',
    params: { project_id: projectId },
    data
  }),

  deleteRelation: (projectId, ontologyId, relId) => request({
    url: `/v1/ontology/${ontologyId}/relations/${relId}`,
    method: 'DELETE',
    params: { project_id: projectId }
  }),

  // ========== 本体属性 CRUD ==========
  createAttribute: (projectId, ontologyId, className, data) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/attributes`,
    method: 'POST',
    params: { project_id: projectId },
    data: { class_id: ontologyId, ...data }
  }),

  updateAttribute: (projectId, ontologyId, className, attrName, data) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/attributes/${encodeURIComponent(attrName)}`,
    method: 'PUT',
    params: { project_id: projectId },
    data
  }),

  deleteAttribute: (projectId, ontologyId, className, attrName) => request({
    url: `/v1/ontology/${ontologyId}/classes/${encodeURIComponent(className)}/attributes/${encodeURIComponent(attrName)}`,
    method: 'DELETE',
    params: { project_id: projectId }
  }),

  // ========== 本体域 CRUD ==========
  createDomain: (projectId, ontologyId, data) => request({
    url: `/v1/ontology/${ontologyId}/domains`,
    method: 'POST',
    params: { project_id: projectId },
    data
  }),

  updateDomain: (projectId, ontologyId, domainId, data) => request({
    url: `/v1/ontology/${ontologyId}/domains/${domainId}`,
    method: 'PUT',
    params: { project_id: projectId },
    data
  }),

  deleteDomain: (projectId, ontologyId, domainId) => request({
    url: `/v1/ontology/${ontologyId}/domains/${domainId}`,
    method: 'DELETE',
    params: { project_id: projectId }
  }),

  // ========== 统一映射定义 ==========
  getMappingDefinitions: (projectId, ontologyId, params = {}) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions`,
    method: 'GET',
    params: { project_id: projectId, ...params }
  }),

  saveMappingDefinitions: (projectId, ontologyId, data) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions`,
    method: 'PUT',
    params: { project_id: projectId },
    data
  }),

  getMappingRuleCanvas: (projectId, ontologyId, mappingId) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/${encodeURIComponent(mappingId)}/rule-canvas`,
    method: 'GET',
    params: { project_id: projectId }
  }),

  getMappingRuleCanvasContext: (projectId, ontologyId, mappingId) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/${encodeURIComponent(mappingId)}/rule-canvas/context`,
    method: 'GET',
    params: { project_id: projectId }
  }),

  saveMappingRuleCanvas: (projectId, ontologyId, mappingId, data) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/${encodeURIComponent(mappingId)}/rule-canvas`,
    method: 'PUT',
    params: { project_id: projectId },
    data
  }),

  validateMappingRuleCanvas: (projectId, ontologyId, mappingId, data) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/${encodeURIComponent(mappingId)}/rule-canvas/validate`,
    method: 'POST',
    params: { project_id: projectId },
    data
  }),

  getMappingRuleCanvasVersions: (projectId, ontologyId, mappingId) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/${encodeURIComponent(mappingId)}/rule-canvas/versions`,
    method: 'GET',
    params: { project_id: projectId }
  }),

  publishMappingRuleCanvas: (projectId, ontologyId, mappingId, data = {}) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/${encodeURIComponent(mappingId)}/rule-canvas/publish`,
    method: 'POST',
    params: { project_id: projectId },
    data
  }),

  compileMappingRuleCanvas: (projectId, ontologyId, mappingId, data = {}) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/${encodeURIComponent(mappingId)}/rule-canvas/compile`,
    method: 'POST',
    params: { project_id: projectId },
    data
  }),

  rollbackMappingRuleCanvas: (projectId, ontologyId, mappingId, data = {}) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/${encodeURIComponent(mappingId)}/rule-canvas/rollback`,
    method: 'POST',
    params: { project_id: projectId },
    data
  }),

  migrateMappingDefinitions: (projectId, ontologyId) => request({
    url: `/v1/ontology/${ontologyId}/mapping-definitions/migrate`,
    method: 'POST',
    params: { project_id: projectId }
  }),

}

// ========== 帮助文档 API ==========
export const helpDocs = {
  listHelpDocs: () => request({
    url: '/v1/support/help-docs',
    method: 'GET',
  }),

  getHelpDocContent: (path) => request({
    url: '/v1/support/help-docs/content',
    method: 'GET',
    params: { path },
    transformResponse: [(data) => data],
  }),
}

// ========== Data mapping and synchronization API ==========
// ========== Application API ==========
// 数据同步模块 API - 与后端 /application 路由对应
export const application = {
  // ========== 概览 ==========
  getOverview: (projectId, params = {}, config = {}) => request({
    url: '/v1/application/overview',
    method: 'GET',
    params: { project_id: projectId, ...params },
    // 概览要现取主服务运行时上下文（同步期间主服务较忙），默认 30s 会误报超时；
    // 单独放宽到 60s，轮询调用方仍可传 silentError 避免打扰用户。
    timeout: 60000,
    ...config,
    projectId,
  }),

  // 标准同步记录的最新一条（不再读已下线的 ONN 一键同步历史）。

  // ========== 发布目标 / 发布批次 ==========
  getPublishDiff: (projectId, params = {}) => request({
    url: '/v1/application/releases/publish-diff',
    method: 'GET',
    projectId,
    params: { project_id: projectId, ...params },
    silentError: true
  }),

  getTargets: (projectId, params = {}, config = {}) => request({
    url: '/v1/application/targets',
    method: 'GET',
    params: { project_id: projectId, ...params },
    ...config,
    projectId,
  }),

  getPlatformTargets: projectId => request({
    url: '/v1/application/targets/platform-datasource',
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
    projectId,
  }),

  ensurePlatformTarget: (projectId, candidateKey) => request({
    url: '/v1/application/targets/platform-auto',
    method: 'POST',
    params: { project_id: projectId, candidate_key: candidateKey },
    silentError: true,
    projectId,
  }),

  // ── API 数据源增量同步（2026-10-24：入口收进一键同步弹框的「API 数据源」TAB）──
  // 这些路由属于主后端（data-access/api-sources），远程 UI 同源经主后端代理访问。
  listApiSourceBindings: (projectId, params = {}) => request({
    url: '/v1/data-access/api-sources/bindings',
    method: 'GET',
    params: { project_id: projectId, ...params },
    silentError: true,
    projectId,
  }),
  certifyApiSourceBinding: (bindingId, data = {}) => request({
    url: `/v1/data-access/api-sources/bindings/${bindingId}/certify`,
    method: 'POST',
    data,
  }),
  listApiSourcePolicies: (projectId) => request({
    url: '/v1/data-access/api-sources/policies',
    method: 'GET',
    params: { project_id: projectId },
    silentError: true,
    projectId,
  }),
  createApiSourcePolicy: (data) => request({
    url: '/v1/data-access/api-sources/policies',
    method: 'POST',
    data,
  }),
  updateApiSourcePolicy: (policyId, data) => request({
    url: `/v1/data-access/api-sources/policies/${policyId}`,
    method: 'PATCH',
    data,
  }),
  listApiSourceDispatches: (projectId, limit = 50) => request({
    url: '/v1/data-access/api-sources/dispatches',
    method: 'GET',
    params: { project_id: projectId, limit },
    silentError: true,
    projectId,
  }),
  deleteApiSourceDispatch: (dispatchId, projectId) => request({
    url: `/v1/data-access/api-sources/dispatches/${dispatchId}`,
    method: 'DELETE',
    params: { project_id: projectId },
    projectId,
  }),
  retryApiSourceDispatch: (dispatchId, projectId) => request({
    url: `/v1/data-access/api-sources/dispatches/${dispatchId}/retry`,
    method: 'POST',
    data: { project_id: projectId },
  }),
  recoverApiSourceDispatchVersion: (dispatchId, projectId, releaseCandidateId) => request({
    url: `/v1/data-access/api-sources/dispatches/${dispatchId}/recover-release-version`,
    method: 'POST',
    data: { project_id: projectId, release_candidate_id: releaseCandidateId },
  }),
  deleteApiSourcePolicy: (policyId, projectId, force = false) => request({
    url: `/v1/data-access/api-sources/policies/${policyId}`,
    method: 'DELETE',
    params: { project_id: projectId, ...(force ? { force: true } : {}) },
    projectId,
  }),
  // 首次/临时同步：立即派发一次（不改 Cron）。服务端会创建 ReleaseBatch 并执行，
  // 因此超时放宽到 3 分钟（与普通同步创建同量级）。
  initializeDispatchTarget: (dispatchId, projectId) => request({
    url: `/v1/data-access/api-sources/dispatches/${dispatchId}/initialize-target`,
    method: 'POST', params: { project_id: projectId }, timeout: 180000, projectId,
  }),

  runApiSourcePolicyNow: (policyId, projectId, rowLimit) => request({
    url: `/v1/data-access/api-sources/policies/${policyId}/run-now`,
    method: 'POST',
    params: { project_id: projectId },
    data: apiSourceRunBody(rowLimit),
    timeout: 180000,
    projectId,
  }),

  getDriverPlugins: () => request({
    url: '/v1/application/driver-plugins',
    method: 'GET',
    silentError: true,
  }),

  getTargetPlugins: (config = {}) => request({
    url: '/v1/application/target-plugins',
    method: 'GET',
    silentError: true,
    ...config,
  }),

  // PostgreSQL / 达梦目标 SQL 导出：后端流式生成 DDL + 数据，这里以 blob 下载。
  exportTargetSql: (projectId, targetId, params = {}) => request({
    url: `/v1/application/targets/${targetId}/export-sql`,
    method: 'GET',
    params: { project_id: projectId, ...params },
    responseType: 'blob',
    timeout: 0,
    projectId,
  }),
  // 兼容旧调用方：两者指向同一后端能力。
  exportPostgresqlTargetSql: (projectId, targetId, params = {}) => request({
    url: `/v1/application/targets/${targetId}/export-sql`,
    method: 'GET',
    params: { project_id: projectId, ...params },
    responseType: 'blob',
    timeout: 0,
    projectId,
  }),

  uploadTargetPlugin: (file) => {
    const data = new FormData()
    data.append('file', file)
    return request({
      url: '/v1/plugins/target-packages/upload',
      method: 'POST',
      data,
      timeout: 120000,
    })
  },

  // 目标插件包版本管理：与 uploadTargetPlugin 同一条链（主后端超管插件接口
  // /v1/plugins/target-packages/*，再由它带内部 Token 转发给 data-sync 服务）。
  // 下载类接口返回的是 BaseResponse.data 里的 base64 内容，由页面解码后另存。
  downloadTargetPluginTemplate: () => request({
    url: '/v1/plugins/target-packages/template',
    method: 'GET',
    timeout: 120000,
  }),

  activateTargetPluginVersion: (targetType, version) => request({
    url: `/v1/plugins/target-packages/${encodeURIComponent(targetType)}/versions/${encodeURIComponent(version)}/activate`,
    method: 'POST',
    timeout: 120000,
  }),

  downloadTargetPluginVersion: (targetType, version) => request({
    url: `/v1/plugins/target-packages/${encodeURIComponent(targetType)}/versions/${encodeURIComponent(version)}/download`,
    method: 'GET',
    timeout: 120000,
  }),

  deleteTargetPluginVersion: (targetType, version) => request({
    url: `/v1/plugins/target-packages/${encodeURIComponent(targetType)}/versions/${encodeURIComponent(version)}`,
    method: 'DELETE',
  }),

  // 整包删除：移除该 target_type 的全部版本；运行中版本的单独删除由后端拒绝（前端同步禁用）。
  deleteTargetPluginPackage: (targetType) => request({
    url: `/v1/plugins/target-packages/${encodeURIComponent(targetType)}`,
    method: 'DELETE',
  }),

  enableTargetPlugin: (targetType) => request({
    url: `/v1/application/target-plugins/${encodeURIComponent(targetType)}/enable`,
    method: 'POST',
  }),

  disableTargetPlugin: (targetType) => request({
    url: `/v1/application/target-plugins/${encodeURIComponent(targetType)}/disable`,
    method: 'POST',
  }),

  createTarget: (projectId, data) => request({
    url: '/v1/application/targets',
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data
  }),

  updateTarget: (projectId, targetId, data) => request({
    url: `/v1/application/targets/${targetId}`,
    method: 'PUT',
    projectId,
    params: { project_id: projectId },
    data
  }),

  patchTarget: (projectId, targetId, data) => request({
    url: `/v1/application/targets/${targetId}`,
    method: 'PATCH',
    projectId,
    params: { project_id: projectId },
    data
  }),

  testTarget: (projectId, targetId) => request({
    url: `/v1/application/targets/${targetId}/test`,
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data: { project_id: projectId }
  }),

  // 按当前表单测试；编辑态可附 target_id，仅回落表单未填写的已保存密钥。
  testTargetPayload: (projectId, data) => request({
    url: '/v1/application/targets/test',
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data
  }),

  // 目标结构预检：只读，判断能否直接同步 / 需不需要升级（概览页与发布入口共用）。
  targetStructurePreflight: (projectId, targetId, refresh = false) => request({
    url: `/v1/application/targets/${targetId}/structure-preflight`,
    method: 'GET',
    projectId,
    params: { project_id: projectId, refresh: refresh ? 1 : 0 },
    silentError: true,
  }),

  // 结构迁移记录（含备份语句，用于回滚）。
  targetStructureMigrations: (projectId, targetId, limit = 5) => request({
    url: `/v1/application/targets/${targetId}/structure-migrations`,
    method: 'GET',
    projectId,
    params: { project_id: projectId, limit },
    silentError: true,
  }),

  // 执行 auto 项迁移；不带 confirm 时是 dry-run。
  targetStructureMigrate: (projectId, targetId, confirm = false) => request({
    url: `/v1/application/targets/${targetId}/structure-migrate`,
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data: { confirm },
  }),

  deleteTarget: (projectId, targetId, params = {}) => request({
    url: `/v1/application/targets/${targetId}`,
    method: 'DELETE',
    projectId,
    params: { project_id: projectId, ...params },
  }),

  getTargetSyncExecutionPolicy: (projectId, targetId) => request({
    url: `/v1/application/targets/${targetId}/sync-execution-policy`,
    method: 'GET',
    projectId,
    params: { project_id: projectId },
  }),

  saveTargetSyncExecutionPolicy: (projectId, targetId, policy, expectedPolicyRevision = '') => request({
    url: `/v1/application/targets/${targetId}/sync-execution-policy`,
    method: 'PUT',
    projectId,
    params: { project_id: projectId },
    data: {
      policy,
      ...(expectedPolicyRevision ? { expected_policy_revision: expectedPolicyRevision } : {}),
    },
  }),

  getTargetIndexMaintenance: (projectId, targetId) => request({
    url: `/v1/application/targets/${targetId}/index-maintenance`,
    method: 'GET',
    projectId,
    params: { project_id: projectId },
    silentError: true,
  }),

  retryTargetIndexMaintenance: (projectId, targetId) => request({
    url: `/v1/application/targets/${targetId}/index-maintenance/retry`,
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data: { project_id: projectId },
    silentError: true,
  }),

  bootstrapTargetIndexMaintenance: (projectId, targetId) => request({
    url: `/v1/application/targets/${targetId}/index-maintenance/bootstrap`,
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data: { project_id: projectId },
    silentError: true,
  }),

  getTargetIndexRecommendations: (projectId, targetId) => request({
    url: `/v1/application/targets/${targetId}/index-maintenance/recommendations`,
    method: 'GET',
    projectId,
    params: { project_id: projectId },
    silentError: true,
  }),

  diffOntologySync: (projectId, params = {}) => request({
    url: '/v1/application/ontology-sync/diff',
    method: 'POST',
    projectId,
    params: { project_id: projectId, ...params },
    silentError: true
  }),

  getReleaseBatches: (projectId, params = {}) => request({
    url: '/v1/application/releases',
    method: 'GET',
    projectId,
    params: { project_id: projectId, ...params }
  }),

  createReleaseBatch: (projectId, data) => request({
    url: '/v1/application/releases',
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data
  }),

  preflightReleaseBatch: (projectId, data = {}) => request({
    url: '/v1/application/releases/preflight',
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data,
    silentError: true,
    timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  }),

  getReleaseVersions: (projectId) => request({
    url: '/v1/application/release-versions',
    method: 'GET',
    projectId,
    params: { project_id: projectId },
    silentError: true,
  }),

  getReleaseBatch: (projectId, batchId) => request({
    url: `/v1/application/releases/${batchId}`,
    method: 'GET',
    projectId,
    params: { project_id: projectId },
    silentError: true,
    timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  }),

  getReleaseBatchProgress: (projectId, batchId) => request({
    url: `/v1/application/releases/${batchId}/progress`,
    method: 'GET',
    projectId,
    params: { project_id: projectId },
    silentError: true,
  }),

  getIdentityConflicts: (projectId, batchId, offset = 0) => request({
    url: `/v1/application/releases/${batchId}/identity-conflicts`, method: 'GET', projectId,
    params: { project_id: projectId, limit: 50, offset }, silentError: true,
  }),

  getReleaseBatchAffectedClasses: (projectId, batchId) => request({
    url: `/v1/application/releases/${batchId}/affected-classes`,
    method: 'GET',
    projectId,
    params: { project_id: projectId }
  }),

  // 「数据同步记录 → 问题清单」：本次同步被跳过的行级问题数据（分页）。
  getReleaseRowProblems: (projectId, batchId, params = {}) => request({
    url: `/v1/application/releases/${batchId}/row-problems`,
    method: 'GET',
    projectId,
    params: { project_id: projectId, ...params },
    silentError: true,
  }),

  runReleaseBatch: (projectId, batchId) => request({
    url: `/v1/application/releases/${batchId}/run`,
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data: { project_id: projectId },
    timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  }),

  // 增量同步入口：读取主后端数据变更批次，并按确认后的批次生成增量同步。
  listSourceChanges: (projectId, params = {}) => request({
    url: '/v1/data-access/changes',
    method: 'GET',
    projectId,
    params: { project_id: projectId, ...params },
    silentError: true,
  }),

  createIncrementalSync: (projectId, changeId) => request({
    url: `/v1/data-access/changes/${encodeURIComponent(changeId)}/sync`,
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    silentError: true,
    timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  }),

  retryReleaseBatch: (projectId, batchId, data = {}) => request({
    url: `/v1/application/releases/${batchId}/retry`,
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data: { project_id: projectId, retry_mode: 'failed_only', ...data },
    timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  }),

  cancelReleaseBatch: (projectId, batchId, reason = '') => request({
    url: `/v1/application/releases/${batchId}/cancel`,
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data: { project_id: projectId, reason }
  }),

  deleteReleaseBatch: (projectId, batchId) => request({
    url: `/v1/application/releases/${batchId}`,
    method: 'DELETE',
    projectId,
    params: { project_id: projectId }
  }),

  pauseReleaseBatch: (projectId, batchId) => request({
    url: `/v1/application/releases/${batchId}/pause`,
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data: { project_id: projectId },
  }),

  resumeReleaseBatch: (projectId, batchId) => request({
    url: `/v1/application/releases/${batchId}/resume`,
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data: { project_id: projectId },
  }),

  getSyncSchedulePreview: (projectId) => request({
    url: '/v1/application/sync-schedule-preview',
    method: 'GET',
    projectId,
    params: { project_id: projectId },
    silentError: true,
  }),

  getReleaseTasks: (projectId, batchId) => request({
    url: `/v1/application/releases/${batchId}/tasks`,
    method: 'GET',
    projectId,
    params: { project_id: projectId }
  }),

  getReleaseTask: (projectId, taskId) => request({
    url: `/v1/application/release-tasks/${taskId}`,
    method: 'GET',
    projectId,
    params: { project_id: projectId }
  }),

  getReleaseTaskLogs: (projectId, taskId, params = {}) => request({
    url: `/v1/application/release-tasks/${taskId}/logs`,
    method: 'GET',
    projectId,
    params: { project_id: projectId, ...params }
  }),

  createJsonRuleReleaseBatch: (projectId, params = {}) => request({
    url: '/v1/application/ontology-sync/jsonrule/run',
    method: 'POST',
    projectId,
    params: { project_id: projectId, ...params },
    timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  }),

  getSmartqaDomainStatus: (projectId) => request({
    url: '/v1/application/smartqa/domain-status',
    method: 'GET',
    projectId,
    params: { project_id: projectId },
    silentError: true,
  }),

  getNativeSemanticStatus: projectId => request({
    url: '/v1/analytics-semantics/native-status', method: 'GET', projectId,
    params: { project_id: projectId }, silentError: true,
  }),

  publishNativeSemantics: projectId => request({
    url: '/v1/analytics-semantics/publish-native', method: 'POST', projectId,
    params: { project_id: projectId }, data: { project_id: projectId },
    silentError: true, timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  }),

  createOnnSyncRun: (projectId, data = {}) => request({
    url: '/v1/application/onn-sync-runs',
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data,
    silentError: true,
    timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  }),

  prepareRebuildTarget: (projectId, targetId, candidateId) => request({
    url: `/v1/application/targets/${targetId}/prepare-rebuild`, method: 'POST', projectId,
    params: { project_id: projectId, release_candidate_id: candidateId },
    timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  }),

  preflightOnnSyncRun: (projectId, data = {}) => request({
    url: '/v1/application/onn-sync-runs/preflight',
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data,
    silentError: true,
    timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  }),

  getOnnSyncRunHistory: (projectId, params = {}) => request({
    url: '/v1/application/onn-sync-runs',
    method: 'GET',
    projectId,
    params: { project_id: projectId, ...params },
    silentError: true,
  }),

  getOnnSyncRun: (projectId, runId, { silentError = false } = {}) => request({
    url: `/v1/application/onn-sync-runs/${runId}`,
    method: 'GET',
    projectId,
    params: { project_id: projectId },
    silentError,
  }),

  getLatestOnnSyncRun: (projectId, params = {}) => request({
    url: '/v1/application/onn-sync-runs/latest',
    method: 'GET',
    projectId,
    params: { project_id: projectId, ...params },
    silentError: true,
  }),

  getOnnSyncRunProgress: (projectId, runId) => request({
    url: `/v1/application/onn-sync-runs/${runId}/progress`,
    method: 'GET',
    projectId,
    params: { project_id: projectId }
  }),

  cancelOnnSyncRun: (projectId, runId) => request({
    url: `/v1/application/onn-sync-runs/${runId}/cancel`,
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    silentError: true,
  }),

  // ========== 手动导出 MQL 文件 ==========
  manualExportGenerate: (projectId, data) => request({
    url: '/v1/application/manual-export/generate',
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data,
    silentError: true,
    timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  }),
  cancelManualExport: (projectId, recordId) => request({
    url: `/v1/application/manual-export/${recordId}/cancel`,
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    silentError: true,
  }),
  getManualExportHistory: (projectId) => request({
    url: '/v1/application/manual-export/history',
    method: 'GET',
    projectId,
    params: { project_id: projectId }
  }),

  // ========== 手动导入 MQL（代执行） ==========
  mqlImportPreview: (projectId, data) => request({
    url: '/v1/application/mql-import/preview',
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data,
    silentError: true,
    timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  }),
  mqlImportExecute: (projectId, data) => request({
    url: '/v1/application/mql-import/execute',
    method: 'POST',
    projectId,
    params: { project_id: projectId },
    data,
    silentError: true,
    timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  }),
  mqlImportRecord: (projectId, recordId) => request({
    url: `/v1/application/mql-import/records/${recordId}`,
    method: 'GET',
    projectId,
    params: { project_id: projectId },
    silentError: true,
    timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  }),
  mqlImportHistory: (projectId, params) => request({
    url: '/v1/application/mql-import/history',
    method: 'GET',
    projectId,
    params: { project_id: projectId, ...params },
    silentError: true,
    timeout: EXECUTION_REQUEST_TIMEOUT_MS,
  })
}

// ========== Notifications API ==========
export const notifications = {
  listCenterItems: (params) => request({ url: '/v1/notification-center/items', method: 'GET', params }),

  list: (params) => request({ url: '/v1/notifications', method: 'GET', params }),

  markAsRead: (notificationId) => request({ url: `/v1/notifications/${notificationId}/read`, method: 'POST' }),

  markAllAsRead: () => request({ url: '/v1/notifications/mark-all-read', method: 'POST' }),

  getUnreadCount: () => request({ url: '/v1/notifications/unread-count', method: 'GET' }),

  getStatistics: () => request({ url: '/v1/notifications/statistics', method: 'GET' }),

  getPreferences: () => request({ url: '/v1/notifications/preferences', method: 'GET' }),

  updatePreferences: (data) => request({ url: '/v1/notifications/preferences', method: 'PUT', data }),

  delete: (notificationId) => request({ url: `/v1/notifications/${notificationId}`, method: 'DELETE' })
}

// ========== Task Center API ==========
export const taskCenter = {
  getPanel: (params = {}, config = {}) => request({ url: '/v1/task-center/panel', method: 'GET', params, ...config }),

  getProjectOverview: (projectId, params = {}, config = {}) => request({
    url: '/v1/task-center/project-overview',
    method: 'GET',
    params: { project_id: projectId, ...params },
    ...config,
  }),

  listItems: (params = {}) => request({ url: '/v1/task-center/items', method: 'GET', params }),

  getItem: (taskRef, params = {}) => request({
    url: `/v1/task-center/items/${encodeURIComponent(taskRef)}`,
    method: 'GET',
    params
  }),

  getStats: (params = {}) => request({ url: '/v1/task-center/stats', method: 'GET', params }),

  retryItem: (taskRef, params = {}) => request({
    url: `/v1/task-center/items/${encodeURIComponent(taskRef)}/retry`,
    method: 'POST',
    params
  }),

  cancelItem: (taskRef, params = {}) => request({
    url: `/v1/task-center/items/${encodeURIComponent(taskRef)}/cancel`,
    method: 'POST',
    params
  }),

  deleteItem: (taskRef, params = {}) => request({
    url: `/v1/task-center/items/${encodeURIComponent(taskRef)}`,
    method: 'DELETE',
    params
  })
}

function ensureListPayload(res, key, mapper = (item) => item) {
  // res 已被响应拦截器解包为 { code: .., data: .., message: .. } 的 data 层级
  // 因此直接使用 res，不再访问 res.data
  const payload = res || {}
  const rawItems = payload.items || payload[key] || []
  const items = Array.isArray(rawItems) ? rawItems.map(mapper) : []
  return {
    ...res,
    items,   // 顶层也用映射后的数据，避免消费端误取原始数据
    total: payload.total ?? items.length,
    data: {
      ...payload,
      items,
      [key]: items,
      total: payload.total ?? items.length,
    },
  }
}

function normalizeKnowledgeObject(item) {
  const name = item.display_name || item.canonical_name || item.name || '未命名对象'
  return {
    ...item,
    name,
    object_name: name,
    object_name_en: item.english_name || '',
    type: item.object_type || 'business_object',
    source_table: item.source_summary?.source_name || item.source_summary?.source || '-',
    extraction_task_id: item.extraction_task_id ?? item.created_from_job_id ?? null,
    attributes: item.attributes || [],
  }
}

function normalizeKnowledgeTerm(item) {
  return {
    ...item,
    name: item.term || item.name || '未命名术语',
    term_name: item.term || item.name || '未命名术语',
    term_name_en: item.english_name || item.name_en || '',
    related_object: item.related_object_name || item.related_object || item.object_name || '-',
    extraction_task_id: item.extraction_task_id ?? item.created_from_job_id ?? null,
  }
}

function normalizeKnowledgeRule(item) {
  return {
    ...item,
    applicable_object: item.applicable_object_name || item.applicable_object || item.object_name || '-',
    applicable_scene: item.applicable_scope || item.applicable_scene || '-',
    condition_or_formula: item.condition_or_formula || item.condition_expression || item.business_formula || '-',
    source: item.rule_kind || item.source || '-',
    extraction_task_id: item.extraction_task_id ?? item.created_from_job_id ?? null,
  }
}

function normalizeKnowledgeRelation(item) {
  return {
    ...item,
    subject: item.subject || item.subject_name || item.subject_object_name || item.subject_object_id,
    object: item.object || item.object_name || item.object_object_name || item.object_object_id,
    source: item.subject || item.subject_name || item.subject_object_name || item.subject_object_id,
    target: item.object || item.object_name || item.object_object_name || item.object_object_id,
    label: item.predicate,
  }
}

function normalizeKnowledgeFlow(item) {
  return {
    ...item,
    flowType: item.flow_type || item.flowType || '-',
    participants: item.participants || [],
    nodes: item.nodes || [],
    edges: item.edges || [],
    extraction_task_id: item.extraction_task_id ?? item.created_from_job_id ?? null,
  }
}

function normalizeKnowledgeTask(item) {
  const resultCounts = item.result_counts_json || {}
  const logs = Array.isArray(item.logs) ? item.logs.map((log) => ({
    ...log,
    timestamp: log.timestamp || log.time || '',
    message: log.message || '',
    level: log.level || 'INFO',
  })) : []
  return {
    ...item,
    id: item.id,
    name: item.source_name || item.name || item.source_kind || '知识增强任务',
    task_name: item.source_name || item.name || '知识增强任务',
    source_type: item.source_kind || item.source_type || 'artifact_pack',
    source_name: item.source_name || item.name || '知识增强任务',
    status: item.status,
    progress: item.progress || 0,
    current_step: item.current_step || '',
    created_at: item.created_at,
    review_required: item.review_required || false,
    review_summary: item.review_summary || resultCounts.review_summary || {},
    source_summary: item.source_summary || {},
    logs,
    result_counts_json: resultCounts,
    result_json: resultCounts,
    merge_result: item.merge_result || resultCounts.merge_result || null,
  }
}

function normalizeKnowledgeOverview(payload) {
  const overview = payload?.overview || {}
  return {
    objects: overview.total_objects || 0,
    relations: overview.total_relations || 0,
    flows: overview.total_processes || 0,
    terms: overview.total_terms || 0,
    rules: overview.total_rules || 0,
    tasks: overview.total_tasks || overview.total_records || 0,
    sources: (payload?.sources || []).map((item) => ({
      name: item.name || item.source || 'unknown',
      type: item.type || item.source || 'unknown',
      color: item.color || 'default',
      count: item.count || 0,
    })),
    topObjects: payload?.top_objects || [],
    recentUpdates: payload?.recent_updates || [],
    completenessScore: payload?.completeness_score || 0,
  }
}

// ========== Modeling Inputs API ==========
export const modelingInputs = {
  list: (projectId, params = {}) => request({
    url: '/v1/modeling-inputs',
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),

  get: (projectId, snapshotId) => request({
    url: `/v1/modeling-inputs/${snapshotId}`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  listLogicalTables: (projectId, snapshotId) => request({
    url: `/v1/modeling-inputs/${snapshotId}/logical-tables`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  listSemanticHints: (projectId, snapshotId) => request({
    url: `/v1/modeling-inputs/${snapshotId}/semantic-hints`,
    method: 'GET',
    params: { project_id: projectId },
  }),
}

// ========== Knowledge API ==========
export const knowledge = {
  // 知识提取任务
  
  listObjects: (projectId, params = {}, config = {}) => request({
    url: '/v1/knowledge/objects',
    method: 'GET',
    params: { project_id: projectId, ...params },
    ...config,
  }).then((res) => ensureListPayload(res, 'objects', normalizeKnowledgeObject)),

  getObjectDetail: (projectId, objectId) => request({
    url: `/v1/knowledge/objects/${objectId}`,
    method: 'GET',
    params: { project_id: projectId },
  }).then((res) => ({
    ...normalizeKnowledgeObject(res || {}),
  })),

  createObject: (projectId, data) => request({
    url: '/v1/knowledge/objects',
    method: 'POST',
    params: { project_id: projectId },
    data,
  }).then((res) => ({
    ...normalizeKnowledgeObject(res || {}),
  })),

  listTerms: (projectId, params = {}, config = {}) => request({
    url: '/v1/knowledge/terms',
    method: 'GET',
    params: { project_id: projectId, ...params },
    ...config,
  }).then((res) => ensureListPayload(res, 'terms', normalizeKnowledgeTerm)),

  createTerm: (projectId, data) => request({
    url: '/v1/knowledge/terms',
    method: 'POST',
    params: { project_id: projectId },
    data,
  }).then((res) => ({
    ...normalizeKnowledgeTerm(res || {}),
  })),

  getTermDetail: (projectId, termId) => request({
    url: `/v1/knowledge/terms/${termId}`,
    method: 'GET',
    params: { project_id: projectId },
  }).then((res) => ({
    ...normalizeKnowledgeTerm(res || {}),
  })),

  listRules: (projectId, params = {}) => request({
    url: '/v1/knowledge/rules',
    method: 'GET',
    params: { project_id: projectId, ...params },
  }).then((res) => ensureListPayload(res, 'rules', normalizeKnowledgeRule)),

  listOntologyReferences: (projectId, ontologyId, params = {}) => request({
    url: '/v1/knowledge/ontology-references',
    method: 'GET',
    params: { project_id: projectId, ontology_id: ontologyId, ...params },
  }).then((res) => ensureListPayload(res, 'items')),

  listOntologyQuestionReferences: (projectId, ontologyId, params = {}) => request({
    url: '/v1/knowledge/ontology-question-references',
    method: 'GET',
    params: { project_id: projectId, ontology_id: ontologyId, ...params },
  }).then((res) => ensureListPayload(res, 'items')),

  listCanonicalEntities: (projectId, params = {}) => request({
    url: '/v1/knowledge/canonical-entities',
    method: 'GET',
    params: { project_id: projectId, ...params },
  }).then((res) => ensureListPayload(res, 'items')),

  createRule: (projectId, data) => request({
    url: '/v1/knowledge/rules',
    method: 'POST',
    params: { project_id: projectId },
    data,
  }).then((res) => ({
    ...normalizeKnowledgeRule(res || {}),
  })),

  getRuleDetail: (projectId, ruleId) => request({
    url: `/v1/knowledge/rules/${ruleId}`,
    method: 'GET',
    params: { project_id: projectId },
  }).then((res) => ({
    ...normalizeKnowledgeRule(res || {}),
  })),

  listRelations: (projectId, params = {}) => request({
    url: '/v1/knowledge/relations',
    method: 'GET',
    params: { project_id: projectId, ...params },
  }).then((res) => ensureListPayload(res, 'relations', normalizeKnowledgeRelation)),

  createRelation: (projectId, data) => request({
    url: '/v1/knowledge/relations',
    method: 'POST',
    params: { project_id: projectId },
    data,
  }).then((res) => ({
    ...normalizeKnowledgeRelation(res || {}),
  })),

  updateRelation: (projectId, relationId, data) => request({
    url: `/v1/knowledge/relations/${relationId}`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }).then((res) => ({
    ...normalizeKnowledgeRelation(res || {}),
  })),

  deleteRelation: (projectId, relationId) => request({
    url: `/v1/knowledge/relations/${relationId}`,
    method: 'DELETE',
    params: { project_id: projectId },
  }),

  listFlows: (projectId, params = {}) => request({
    url: '/v1/knowledge/flows',
    method: 'GET',
    params: { project_id: projectId, ...params },
  }).then((res) => ensureListPayload(res, 'flows', normalizeKnowledgeFlow)),

  createFlow: (projectId, data) => request({
    url: '/v1/knowledge/flows',
    method: 'POST',
    params: { project_id: projectId },
    data,
  }).then((res) => ({
    ...normalizeKnowledgeFlow(res || {}),
  })),

  getStats: (projectId) => request({
    url: '/v1/knowledge/overview',
    method: 'GET',
    params: { project_id: projectId },
  }).then((res) => ({
    ...normalizeKnowledgeOverview(res || {}),
  })),

  search: (projectId, query, limit = 10) => request({
    url: '/v1/knowledge/search',
    method: 'POST',
    params: { project_id: projectId },
    data: { query, limit },
  }),

  // 提取任务
  listTasks: (projectId, params = {}) => request({
    url: '/v1/knowledge/extraction-jobs',
    method: 'GET',
    params: { project_id: projectId, ...params },
    silentError: true,
  }),

  getExtractionJobs: (projectId, params = {}) => request({
    url: '/v1/knowledge/extraction-jobs',
    method: 'GET',
    params: { project_id: projectId, ...params },
  }),

  createExtractionJob: (data) => request({
    url: '/v1/knowledge/extraction-jobs',
    method: 'POST',
    data,
  }),

  getExtractionJob: (projectId, jobId) => request({
    url: `/v1/knowledge/extraction-jobs/${jobId}`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  getExtractionJobKnowledge: (projectId, jobId) => request({
    url: `/v1/knowledge/extraction-jobs/${jobId}/knowledge`,
    method: 'GET',
    params: { project_id: projectId },
  }),

  cancelExtractionJob: (projectId, jobId) => request({
    url: `/v1/knowledge/extraction-jobs/${jobId}/cancel`,
    method: 'POST',
    params: { project_id: projectId },
  }),

  retryExtractionJob: (projectId, jobId) => request({
    url: `/v1/knowledge/extraction-jobs/${jobId}/retry`,
    method: 'POST',
    params: { project_id: projectId },
  }),

  updateObject: (projectId, objectId, data) => request({
    url: `/v1/knowledge/objects/${objectId}`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }),

  deleteObject: (projectId, objectId) => request({
    url: `/v1/knowledge/objects/${objectId}`,
    method: 'DELETE',
    params: { project_id: projectId },
  }),

  updateRule: (projectId, ruleId, data) => request({
    url: `/v1/knowledge/rules/${ruleId}`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }),

  deleteRule: (projectId, ruleId) => request({
    url: `/v1/knowledge/rules/${ruleId}`,
    method: 'DELETE',
    params: { project_id: projectId },
  }),

  updateFlow: (projectId, flowId, data) => request({
    url: `/v1/knowledge/flows/${flowId}`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }),

  deleteFlow: (projectId, flowId) => request({
    url: `/v1/knowledge/flows/${flowId}`,
    method: 'DELETE',
    params: { project_id: projectId },
  }),

  updateTerm: (projectId, termId, data) => request({
    url: `/v1/knowledge/terms/${termId}`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }),

  deleteTerm: (projectId, termId) => request({
    url: `/v1/knowledge/terms/${termId}`,
    method: 'DELETE',
    params: { project_id: projectId },
  }),

  createAttribute: (projectId, objectId, data) => request({
    url: `/v1/knowledge/objects/${objectId}/attributes`,
    method: 'POST',
    params: { project_id: projectId },
    data,
  }),

  updateAttribute: (projectId, objectId, attrId, data) => request({
    url: `/v1/knowledge/objects/${objectId}/attributes/${attrId}`,
    method: 'PUT',
    params: { project_id: projectId },
    data,
  }),

  deleteAttribute: (projectId, objectId, attrId) => request({
    url: `/v1/knowledge/objects/${objectId}/attributes/${attrId}`,
    method: 'DELETE',
    params: { project_id: projectId },
  }),

  deleteExtractionJob: (projectId, jobId) => request({
    url: `/v1/knowledge/extraction-jobs/${jobId}`,
    method: 'DELETE',
    params: { project_id: projectId },
  }),
}

// ========== Rules API ==========
export const rules = {
  list: (params) => request({ url: '/v1/rules', method: 'GET', params }),

  get: (ruleId) => request({ url: `/v1/rules/${ruleId}`, method: 'GET' }),

  create: (data) => request({ url: '/v1/rules', method: 'POST', data }),

  update: (ruleId, data) => request({ url: `/v1/rules/${ruleId}`, method: 'PUT', data }),

  delete: (ruleId) => request({ url: `/v1/rules/${ruleId}`, method: 'DELETE' }),

  evaluate: (data) => request({ url: '/v1/rules/evaluate', method: 'POST', data }),

  evaluateBatch: (data) => request({ url: '/v1/rules/evaluate-batch', method: 'POST', data }),

  getTypes: () => request({ url: '/v1/rules/types', method: 'GET' }),

  getStats: () => request({ url: '/v1/rules/stats', method: 'GET' }),

  import: (data) => request({ url: '/v1/rules/import', method: 'POST', data }),

  export: (params) => request({ url: '/v1/rules/export', method: 'GET', params }),

  setActive: (ruleId, is_active) => request({
    url: `/v1/rules/${ruleId}`,
    method: 'PUT',
    data: { is_active }
  }),

  enable: (ruleId) => request({ url: `/v1/rules/${ruleId}/enable`, method: 'POST' }),

  disable: (ruleId) => request({ url: `/v1/rules/${ruleId}/disable`, method: 'POST' })
}

// ========== Dashboard API ==========
export const dashboard = {
  getStats: () => request({ url: '/v1/dashboard/stats', method: 'GET' }),

  getProjectHealth: (projectId) => request({ url: '/v1/dashboard/project-health', method: 'GET', params: { project_id: projectId } }),

  getActivities: (params) => request({ url: '/v1/dashboard/activities', method: 'GET', params }),

  getQualitySummary: () => request({ url: '/v1/dashboard/quality-summary', method: 'GET' }),

  getSyncStatus: () => request({ url: '/v1/dashboard/sync-status', method: 'GET' })
}

// ========== Quality API ==========
export const quality = {
  getTrends: (projectId, limit) => request({ url: '/v1/quality/trends', method: 'GET', params: { project_id: projectId, limit } }),

  getSuggestions: (projectId) => request({ url: '/v1/quality/suggestions', method: 'GET', params: { project_id: projectId } }),

  getDimensions: () => request({ url: '/v1/quality/dimensions', method: 'GET' }),

  getLevels: () => request({ url: '/v1/quality/levels', method: 'GET' }),

  getLatestReport: (projectId, datasourceId) =>
    request({ url: '/v1/quality/reports/latest', method: 'GET', params: { project_id: projectId, datasource_id: datasourceId } }),
}

// ========== CDC API ==========
export const cdc = {
  listTasks: (params) => request({ url: '/v1/cdc/tasks', method: 'GET', params }),

  getTask: (taskId) => request({ url: `/v1/cdc/tasks/${taskId}`, method: 'GET' }),

  createTask: (data) => request({ url: '/v1/cdc/tasks', method: 'POST', data }),

  deleteTask: (taskId) => request({ url: `/v1/cdc/tasks/${taskId}`, method: 'DELETE' }),

  startTask: (taskId) => request({ url: `/v1/cdc/tasks/${taskId}/start`, method: 'POST' }),

  pauseTask: (taskId) => request({ url: `/v1/cdc/tasks/${taskId}/pause`, method: 'POST' }),

  resumeTask: (taskId) => request({ url: `/v1/cdc/tasks/${taskId}/resume`, method: 'POST' }),

  stopTask: (taskId) => request({ url: `/v1/cdc/tasks/${taskId}/stop`, method: 'POST' }),

  getTaskStatus: (taskId) => request({ url: `/v1/cdc/tasks/${taskId}/status`, method: 'GET' })
}

// ========== RBAC API ==========
export const users = {
  list: (params) => request({ url: '/v1/users', method: 'GET', params }),
  count: (params) => request({ url: '/v1/users/count', method: 'GET', params }),
  get: (userId) => request({ url: `/v1/users/${userId}`, method: 'GET' }),
  create: (data) => request({ url: '/v1/users', method: 'POST', data }),
  update: (userId, data) => request({ url: `/v1/users/${userId}`, method: 'PUT', data }),
  delete: (userId) => request({ url: `/v1/users/${userId}`, method: 'DELETE' }),
  activate: (userId) => request({ url: `/v1/users/${userId}/activate`, method: 'POST' }),
  deactivate: (userId) => request({ url: `/v1/users/${userId}/deactivate`, method: 'POST' }),
  assignRole: (userId, data) => request({ url: `/v1/users/${userId}/roles`, method: 'POST', data }),
  removeRole: (userId, userRoleId) => request({ url: `/v1/users/${userId}/roles/${userRoleId}`, method: 'DELETE' })
}

export const rbac = {
  listPermissions: (module) => request({ url: '/v1/rbac/permissions', method: 'GET', params: { module } }),
  listPermissionModules: () => request({ url: '/v1/rbac/permissions/modules', method: 'GET' }),
  createPermission: (data) => request({ url: '/v1/rbac/permissions', method: 'POST', data }),
  updatePermission: (permId, data) => request({ url: `/v1/rbac/permissions/${permId}`, method: 'PUT', data }),
  deletePermission: (permId) => request({ url: `/v1/rbac/permissions/${permId}`, method: 'DELETE' }),
  listRoles: (level) => request({ url: '/v1/rbac/roles', method: 'GET', params: { level } }),
  getRole: (roleId) => request({ url: `/v1/rbac/roles/${roleId}`, method: 'GET' }),
  createRole: (data) => request({ url: '/v1/rbac/roles', method: 'POST', data }),
  updateRole: (roleId, data) => request({ url: `/v1/rbac/roles/${roleId}`, method: 'PUT', data }),
  deleteRole: (roleId) => request({ url: `/v1/rbac/roles/${roleId}`, method: 'DELETE' }),
  getMatrix: () => request({ url: '/v1/rbac/matrix', method: 'GET' }),
  updateMatrix: (data) => request({ url: '/v1/rbac/matrix', method: 'PUT', data })
}

export const departments = {
  getTree: () => request({ url: '/v1/departments/tree', method: 'GET' }),
  list: () => request({ url: '/v1/departments', method: 'GET' }),
  get: (deptId) => request({ url: `/v1/departments/${deptId}`, method: 'GET' }),
  create: (data) => request({ url: '/v1/departments', method: 'POST', data }),
  update: (deptId, data) => request({ url: `/v1/departments/${deptId}`, method: 'PUT', data }),
  delete: (deptId) => request({ url: `/v1/departments/${deptId}`, method: 'DELETE' })
}

export const userGroups = {
  list: () => request({ url: '/v1/user-groups', method: 'GET' }),
  create: (data) => request({ url: '/v1/user-groups', method: 'POST', data }),
  update: (groupId, data) => request({ url: `/v1/user-groups/${groupId}`, method: 'PUT', data }),
  delete: (groupId) => request({ url: `/v1/user-groups/${groupId}`, method: 'DELETE' }),
  getMembers: (groupId) => request({ url: `/v1/user-groups/${groupId}/members`, method: 'GET' }),
  addMembers: (groupId, data) => request({ url: `/v1/user-groups/${groupId}/members`, method: 'POST', data }),
  removeMember: (groupId, userId) => request({ url: `/v1/user-groups/${groupId}/members/${userId}`, method: 'DELETE' })
}

export const auditLogs = {
  list: (params) => request({ url: '/v1/audit-logs', method: 'GET', params }),
  get: (logId) => request({ url: `/v1/audit-logs/${logId}`, method: 'GET' }),
  getStats: (days) => request({ url: '/v1/audit-logs/stats/summary', method: 'GET', params: { days } })
}

export const systemSettings = {
  list: (category) => request({ url: '/v1/settings', method: 'GET', params: { category } }),
  getCategories: () => request({ url: '/v1/settings/categories', method: 'GET' }),
  get: (settingId) => request({ url: `/v1/settings/${settingId}`, method: 'GET' }),
  create: (data) => request({ url: '/v1/settings', method: 'POST', data }),
  update: (settingId, data) => request({ url: `/v1/settings/${settingId}`, method: 'PUT', data }),
  delete: (settingId) => request({ url: `/v1/settings/${settingId}`, method: 'DELETE' }),
  getNotificationConfig: () => request({ url: '/v1/settings/notifications/config', method: 'GET' }),
  updateNotificationConfig: (data) => request({ url: '/v1/settings/notifications/config', method: 'PUT', data }),
  listWebhooks: () => request({ url: '/v1/settings/webhooks', method: 'GET' }),
  createWebhook: (data) => request({ url: '/v1/settings/webhooks', method: 'POST', data }),
  updateWebhook: (webhookId, data) => request({ url: `/v1/settings/webhooks/${webhookId}`, method: 'PUT', data }),
  deleteWebhook: (webhookId) => request({ url: `/v1/settings/webhooks/${webhookId}`, method: 'DELETE' }),
  getSnapshot: () => request({ url: '/v1/system/settings/snapshot', method: 'GET' })
}

export const license = {
  getStatus: (config = {}) => request({ url: '/v1/license/status', method: 'GET', ...config }),
  getMachineCode: () => request({ url: '/v1/license/machine-code', method: 'GET' }),
  activate: (payload) => request({ url: '/v1/license/activate', method: 'POST', data: typeof payload === 'string' ? { lic: payload } : payload }),
}

export const plugins = {
  list: (config = {}) => request({ url: '/v1/plugins', method: 'GET', ...config }),
  listPackages: () => request({ url: '/v1/plugins/packages', method: 'GET' }),
  uploadPackage: (file) => {
    const formData = new FormData()
    formData.append('file', file)
    return request({
      url: '/v1/plugins/packages/upload',
      method: 'POST',
      data: formData,
    })
  },
  enable: (pluginName) => request({ url: `/v1/plugins/${encodeURIComponent(pluginName)}/enable`, method: 'POST' }),
  disable: (pluginName) => request({ url: `/v1/plugins/${encodeURIComponent(pluginName)}/disable`, method: 'POST' }),
}

export const sso = {
  consume: (ticket) => request({ url: '/v1/sso/consume', method: 'POST', data: { ticket } }),
}

const encodeSkillFilePath = (filePath) => String(filePath || '').split('/').map(encodeURIComponent).join('/')

// ========== Skills API ==========
export const skills = {
  list: (params) => request({ url: '/v1/skills', method: 'GET', params }),

  get: (skillId) => request({ url: `/v1/skills/${skillId}`, method: 'GET' }),

  getContent: (skillId) => request({ url: `/v1/skills/${skillId}/content`, method: 'GET' }),

  getFiles: (skillId, params) => request({ url: `/v1/skills/${skillId}/files`, method: 'GET', params }),

  getFileContent: (skillId, filePath, params) => request({ url: `/v1/skills/${skillId}/files/${encodeSkillFilePath(filePath)}`, method: 'GET', params }),

  updateFile: (skillId, data) => request({ url: `/v1/skills/${skillId}/files`, method: 'PUT', data }),

  getReferences: (skillId) => request({ url: `/v1/skills/${skillId}/references`, method: 'GET' }),

  getReferenceContent: (skillId, refName) => request({ url: `/v1/skills/${skillId}/references/${encodeURIComponent(refName)}`, method: 'GET' }),

  getScripts: (skillId) => request({ url: `/v1/skills/${skillId}/scripts`, method: 'GET' }),

  getScriptContent: (skillId, scriptName) => request({ url: `/v1/skills/${skillId}/scripts/${encodeURIComponent(scriptName)}`, method: 'GET' }),

  importSkill: (file, projectId) => {
    const fd = new FormData(); fd.append('file', file);
    return request({ url: '/v1/skills/import', method: 'POST', data: fd, params: projectId ? { project_id: projectId } : {} });
  },
  create: (data) => request({ url: '/v1/skills/create', method: 'POST', data }),
  delete: (skillId, params) => request({ url: `/v1/skills/${skillId}`, method: 'DELETE', params }),
  download: (skillId, params) => request({ url: `/v1/skills/${skillId}/download`, method: 'GET', params, responseType: 'blob' }),

  getPrompts: (skillId) => request({ url: `/v1/skills/${skillId}/prompts`, method: 'GET' }),
}

// ========== Tool Management API ==========
export const toolManagement = {
  list: (params) => request({ url: '/v1/tools', method: 'GET', params }),

  get: (toolKey) => request({ url: `/v1/tools/${toolKey}`, method: 'GET' }),

  listCategories: () => request({ url: '/v1/tools/categories', method: 'GET' }),

  listToolsets: () => request({ url: '/v1/tools/toolsets', method: 'GET' }),

  reload: () => request({ url: '/v1/tools/reload', method: 'POST' }),
}

// ========== AI Governance Debug API ==========
export const aiGovernanceDebug = {
  listTraces: (params) => request({ url: '/v1/ai-governance/debug-traces', method: 'GET', params }),
}

// ========== Evolution API ==========
export const evolution = {
  submitFeedback: (data) => request({ url: '/v1/evolution/feedback', method: 'POST', data }),

  listFeedbacks: (params) => request({ url: '/v1/evolution/feedbacks', method: 'GET', params }),

  collectAutoFeedback: (data) => request({ url: '/v1/evolution/feedbacks/collect-auto', method: 'POST', data }),

  listLogs: (params) => request({ url: '/v1/evolution/logs', method: 'GET', params }),

  getHealth: () => request({ url: '/v1/evolution/health', method: 'GET' }),

  getSummary: () => request({ url: '/v1/evolution/summary', method: 'GET' }),

  // 成功案例库
  listSuccessCases: (params) => request({ url: '/v1/evolution/success-cases', method: 'GET', params }),
  getSuccessCase: (caseId) => request({ url: `/v1/evolution/success-cases/${caseId}`, method: 'GET' }),
  createSuccessCase: (data) => request({ url: '/v1/evolution/success-cases', method: 'POST', data }),
  useSuccessCase: (caseId) => request({ url: `/v1/evolution/success-cases/${caseId}/use`, method: 'POST' }),

  // 失败经验库
  listFailureExperiences: (params) => request({ url: '/v1/evolution/failure-experiences', method: 'GET', params }),
  createFailureExperience: (data) => request({ url: '/v1/evolution/failure-experiences', method: 'POST', data }),
  resolveFailureExperience: (experienceId, resolutionNotes) => request({
    url: `/v1/evolution/failure-experiences/${experienceId}/resolve`,
    method: 'PUT',
    data: resolutionNotes ? { resolution_notes: resolutionNotes } : {},
  }),
  incrementFailureOccurrence: (experienceId) => request({
    url: `/v1/evolution/failure-experiences/${experienceId}/increment`,
    method: 'POST',
  }),
  getFailureStats: () => request({ url: '/v1/evolution/failure-experiences/stats', method: 'GET' }),
}

// ========== AI Execution Events ==========
export const aiExecution = {
  getEvents: (executionId) => request({ url: `/v1/ai/executions/${executionId}/events`, method: 'GET' }),
}

// ========== 模型库 API ==========
export const modelLibrary = {
  // 行业
  listIndustries: () => request({ url: '/v1/model-library/industries', method: 'GET' }),
  createIndustry: (data) => request({ url: '/v1/model-library/industries', method: 'POST', data }),
  updateIndustry: (id, data) => request({ url: `/v1/model-library/industries/${id}`, method: 'PUT', data }),
  deleteIndustry: (id) => request({ url: `/v1/model-library/industries/${id}`, method: 'DELETE' }),

  // 对象
  listObjects: (industryId) => request({ url: `/v1/model-library/industries/${industryId}/objects`, method: 'GET' }),
  createObject: (data) => request({ url: '/v1/model-library/objects', method: 'POST', data }),
  updateObject: (id, data) => request({ url: `/v1/model-library/objects/${id}`, method: 'PUT', data }),
  deleteObject: (id) => request({ url: `/v1/model-library/objects/${id}`, method: 'DELETE' }),

  // 域（通过批量更新对象实现）
  renameDomain: (industryId, oldName, newName) => request({
    url: `/v1/model-library/industries/${industryId}/rename-domain`,
    method: 'POST',
    data: { old_name: oldName, new_name: newName }
  }),

  // 属性
  listProperties: (objectId) => request({ url: `/v1/model-library/objects/${objectId}/properties`, method: 'GET' }),
  createProperty: (data) => request({ url: '/v1/model-library/properties', method: 'POST', data }),
  updateProperty: (id, data) => request({ url: `/v1/model-library/properties/${id}`, method: 'PUT', data }),
  deleteProperty: (id) => request({ url: `/v1/model-library/properties/${id}`, method: 'DELETE' }),

  // 关系
  listRelationships: (industryId) => request({ url: `/v1/model-library/industries/${industryId}/relationships`, method: 'GET' }),
  createRelation: (data) => request({ url: '/v1/model-library/relationships', method: 'POST', data }),
  updateRelation: (id, data) => request({ url: `/v1/model-library/relationships/${id}`, method: 'PUT', data }),
  deleteRelation: (id) => request({ url: `/v1/model-library/relationships/${id}`, method: 'DELETE' }),

  // AI 生成
  generate: (industryName) => request({ url: '/v1/model-library/generate', method: 'POST', data: { industry_name: industryName } }),
  getGenerateStatus: (taskId) => request({ url: `/v1/model-library/generate/${taskId}/status`, method: 'GET' }),

  // 从项目导入
  importModel: (data) => request({ url: '/v1/model-library/import', method: 'POST', data }),
}



// ========== Business Question API ==========
export const businessQuestion = {
  generate: (data) => request({ url: '/v1/knowledge/questions/generate', method: 'POST', data }),
  list: (params) => request({ url: '/v1/knowledge/questions', method: 'GET', params }),
  get: (questionId) => request({ url: `/v1/knowledge/questions/${questionId}`, method: 'GET' }),
  create: (data) => request({ url: '/v1/knowledge/questions', method: 'POST', data }),
  update: (questionId, data) => request({ url: `/v1/knowledge/questions/${questionId}`, method: 'PUT', data }),
  delete: (questionId) => request({ url: `/v1/knowledge/questions/${questionId}`, method: 'DELETE' }),
  curateSet: (questionSetRef, data) => request({ url: `/v1/knowledge/questions/sets/${questionSetRef}/curate`, method: 'POST', data }),
  setsList: (params) => request({ url: '/v1/knowledge/questions/sets', method: 'GET', params }),

  // 问题验证
  validate: (data) => request({ url: '/v1/ontology/questions/validate', method: 'POST', data }),
  listValidations: (params) => request({ url: '/v1/ontology/questions/validations', method: 'GET', params }),
  getValidation: (validationId) => request({ url: `/v1/ontology/questions/validations/${validationId}`, method: 'GET' }),
  suggestRepairs: (data) => request({ url: '/v1/ontology/questions/suggest-repairs', method: 'POST', data }),

  // 评测运行
  runEvaluation: (data) => request({ url: '/v1/evaluations/questions/run', method: 'POST', data }),
  listEvaluationRuns: (params) => request({ url: '/v1/evaluations/questions/runs', method: 'GET', params }),
  listEvaluationItems: (runId) => request({ url: `/v1/evaluations/questions/runs/${runId}/items`, method: 'GET' }),
}

export const knowledgeQuestions = businessQuestion

// ========== 透传工作台 API 已随透传模式下线删除（2026-10-10）==========
// 数据库直连 OntologyGraph 改由本体链路生成（后端 relational-jsonrule / jsonrule_format=passthrough）。

// ========== Default export ==========
export default {
  auth,
  projects,
  platform,
  dataAccess,
  modelingInputs,
  files,
  ontology,
  helpDocs,
  application,
  notifications,
  taskCenter,
  knowledge,
  rules,
  dashboard,
  quality,
  cdc,
  users,
  rbac,
  departments,
  userGroups,
  auditLogs,
  systemSettings,
  license,
  plugins,
  sso,
  skills,
  toolManagement,
  aiGovernanceDebug,
  evolution,
  modelLibrary,
  businessQuestion,
  knowledgeQuestions,
}
